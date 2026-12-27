"""A session of trainings: its cases, its FSRS cards and its file."""
import json
import logging
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import TYPE_CHECKING
from typing import Any

from fsrs import Rating

from term_timer.constants import DNF
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import TRAININGS_DIRECTORY
from term_timer.daemon.cases import CasePool
from term_timer.daemon.cases import open_pool
from term_timer.daemon.options import SessionRequest
from term_timer.daemon.options import TrainingOptions
from term_timer.daemon.report import find_records
from term_timer.daemon.report import record_event
from term_timer.daemon.report import statistics_report
from term_timer.daemon.storage import StorageError
from term_timer.daemon.storage import TrainingStore
from term_timer.engine.events import SCRAMBLE_TOPIC
from term_timer.engine.events import TIMER_NAME
from term_timer.engine.events import Event
from term_timer.engine.events import Result
from term_timer.engine.events import Settle
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.engine.training import TrainingEngine
from term_timer.fsrs.rating import PerformanceRater
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.fsrs.scheduler import FSRSScheduler
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Kept
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.protocol.frames import TRAIN_TOPIC
from term_timer.scrambler import trainer
from term_timer.solve import Solve
from term_timer.stats import Statistics

if TYPE_CHECKING:
    from cubing_algs.cases.case import Case
    from fsrs import Card

    from term_timer.annotations import TrainingCase

logger = logging.getLogger(__name__)


@dataclass
class TrainedAttempt:
    """
    What an attempt changes in its case, for as long as it may change.

    Attributes:
        code: Code of the case.
        date: Epoch second of the attempt.
        timing: Its time in milliseconds, None for a failure.
        former_date: Date of the case before it, None for a case that was
            not in the file.
        former: Card of the case before it.
        card: Card it gives to the case, None when it is not rated.
        rating: Rating the card was given.
        saved: Whether the file has it.

    """

    code: str
    date: int
    timing: int | None
    former_date: int | None = None
    former: 'Card | None' = None
    card: 'Card | None' = None
    rating: Rating | None = None
    saved: bool = False

    def write(self, trainings: Trainings) -> None:
        """
        Put the attempt in its case, a failure leaving no time.

        Args:
            trainings: The content of the file, changed in place.

        """
        case = trainings.cases.get(self.code)
        self.former_date = None if case is None else case.last_date

        if self.timing is not None:
            trainings.add_timing(self.code, self.timing, self.date)
        elif case is None and self.card is not None:
            trainings.cases[self.code] = CaseTraining(
                code=self.code, last_date=self.date, timings=[],
            )
        if self.card is not None:
            trainings.cases[self.code].fsrs_card = self.card

    def withdraw(self, trainings: Trainings) -> None:
        """
        Take the attempt out of its case, and nothing but it.

        Args:
            trainings: The content of the file, changed in place.

        """
        case = trainings.cases.get(self.code)
        if case is None:
            logger.warning('The case %s is gone', self.code)
            return

        if self.timing is not None:
            for index in range(len(case.timings) - 1, -1, -1):
                if case.timings[index] == self.timing:
                    last = index == len(case.timings) - 1
                    del case.timings[index]
                    if last and self.former_date is not None:
                        case.last_date = self.former_date
                    break
            else:
                logger.warning('A time of %s is gone', self.code)

        self.replace_card(case, self.former)

        if (
                not case.timings and case.fsrs_card is None
                and not case.solution
        ):
            del trainings.cases[self.code]

    def replace_card(
            self, case: CaseTraining, card: 'Card | None',
    ) -> None:
        """
        Change the card this attempt gave.

        Args:
            case: The case, as the file has it.
            card: The card it is to have.

        """
        if self.card is None:
            return

        if case.fsrs_card != self.card:
            # Another session reviewed the case on top of this attempt
            logger.warning(
                'The card of %s was reviewed meanwhile, it is left as it is',
                self.code,
            )
            return

        case.fsrs_card = card

    @property
    def as_log(self) -> str:
        """Spell what no file has."""
        return json.dumps({
            'case': self.code,
            'date': self.date,
            'timing': self.timing,
            'rating': self.rating and self.rating.name,
            'card': self.card and self.card.to_dict(),
        }, default=str)


class TrainingSession(HostedSession):  # ruff: ignore[too-many-public-methods]
    """A session whose attempts are made on the cases of a step."""

    engine: TrainingEngine

    def __init__(
            self,
            sid: str,
            request: SessionRequest,
            *,
            directory: Path = TRAININGS_DIRECTORY,
            **hosting: Any,  # ruff: ignore[any-type]
    ) -> None:
        """
        Prepare a session, not opened yet.

        Args:
            sid: Identifier of the session.
            request: What the client asked for.
            directory: Where the training files are.
            hosting: What every session is hosted with.

        """
        self.options = request.training or TrainingOptions('oll')
        self.definition = STEP_CONFIGS[self.options.step]

        free_play = request.rules.free_play
        self.rated = (
            self.options.fsrs
            and self.definition.training_case is None
            and not free_play
        )
        self.scheduled = (
            self.rated
            and not self.options.cases
            and not self.options.random
        )

        super().__init__(sid, request, **hosting)

        self.store = TrainingStore(
            self.options.step, free_play=free_play, directory=directory,
        )
        self.rng = Random(self.options.seed or None)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        self.scheduler = FSRSScheduler()
        self.rater = PerformanceRater()
        # Cases never seen this session made a card for
        self.introduced = 0

        self.pool: CasePool | None = None
        self.case: Case | None = None
        self.new_case = False
        self.attempt: TrainedAttempt | None = None
        # Rating the attempt under way deserves, and the card it makes
        self.preview: tuple[Rating, Card] | None = None

    def build_engine(self) -> TrainingEngine:
        """
        Build the rules of the session.

        Returns:
            The engine, not opened yet.

        """
        return TrainingEngine(
            self.request.rules, self.options.step, rated=self.rated,
        )

    @property
    def cases(self) -> CasePool:
        """
        Cases the session goes through, once it is open.

        Raises:
            RuntimeError: It is not.

        """
        if self.pool is None:
            msg = 'The session is not open'
            raise RuntimeError(msg)

        return self.pool

    @property
    def trained(self) -> 'Case':
        """
        Case under way.

        Raises:
            RuntimeError: There is none.

        """
        if self.case is None:
            msg = 'No case is trained'
            raise RuntimeError(msg)

        return self.case

    @property
    def details(self) -> dict[str, Any]:
        """How many cases the session goes through."""
        return {'pool': self.cases.as_info}

    @property
    def new_cases_left(self) -> int:
        """Cases never seen the session may still introduce."""
        return max(0, self.options.new_cases - self.introduced)

    @property
    def cards(self) -> 'dict[str, Card]':
        """
        Cards of the cases of the pool, by case code.

        The ones out of the pool are left out, so that the focus, the
        mastery and the choice of the case all reason about the cases the
        session can actually serve.
        """
        probabilities = self.cases.probabilities

        return {
            code: case.fsrs_card
            for code, case in self.store.known.cases.items()
            if case.fsrs_card is not None and code in probabilities
        }

    async def draw(self) -> list[Event]:
        """
        Choose the next case.

        Returns:
            The events of the next attempt, or of the end of the session
            when no case is left.

        """
        drawn = await self.work(self.choose)
        if drawn is None:
            return self.engine.prepare(None)

        self.case, scramble, self.engine.solution = drawn

        return self.engine.prepare(scramble)

    def tell(self, *events: Event, origin: str = '') -> None:
        """
        Tell events to the clients, a scramble along with its case.

        Args:
            events: The events, in order.
            origin: The client they come from, which knows them already.

        """
        super().tell(*(
            Event(event.topic, self.present_case(event.data))
            if event.topic == SCRAMBLE_TOPIC else event
            for event in events
        ), origin=origin)

    def present_case(self, data: dict[str, Any]) -> dict[str, Any]:
        """
        Say what is trained.

        Args:
            data: The scramble, with the solution of the case.

        Returns:
            The same, the case being described.

        """
        case = self.trained
        card = self.store.card(case.code) if self.rated else None
        described = {
            **data,
            'case': {
                'code': case.code,
                'name': case.pretty_name,
                'family': case.family,
                **data['case'],
                'attempt': len(self.store.timings(case.code)) + 1,
            },
            'card': card and card.to_dict(),
        }
        if self.scheduled:
            described['focus'] = self.focus

        return described

    @property
    def focus(self) -> dict[str, str]:
        """What the session is about, for the cards of its pool."""
        cards, probabilities = self.cards, self.cases.probabilities
        name, detail = self.scheduler.compute_session_focus(
            cards, probabilities, self.new_cases_left,
        )
        mastered, total = FSRSScheduler.compute_mastery(cards, probabilities)
        if mastered > 0:
            detail = f'{ detail } · { mastered }/{ total } mastered'

        return {'name': name, 'detail': detail}

    # In the worker thread

    def load(self) -> None:
        """Read the trainings, and choose the cases among them."""
        self.store.load()
        self.pool = open_pool(self.options, self.store.known, self.rng)

    def choose(self) -> 'tuple[Case, Any, Any] | None':
        """
        Choose the next case, and its scramble.

        Returns:
            The case, its scramble and its solution, None when no case is
            left in the wanted states.

        """
        try:
            self.store.load()
        except StorageError:
            # What was read last is enough to go on
            logger.exception('Session %s cannot read', self.sid)

        self.cases.trainings = self.store.known
        if not self.cases.refresh_state_pool() or not self.cases.cases:
            return None

        self.new_case = False
        chosen: TrainingCase | None = None
        if self.scheduled:
            cards = self.cards
            code = self.scheduler.select_next_case(
                cards, self.cases.probabilities,
                new_cases_limit=self.new_cases_left,
            )
            self.new_case = code not in cards
            chosen = next(
                (tc for tc in self.cases.cases if tc.case.code == code), None,
            )

        return trainer(
            self.options.step,
            self.cases.cases,
            self.rng,
            self.engine.orientation_moves,
            selected_case=chosen,
        )

    def build_solve(self, result: Result) -> Solve:
        """
        Make a solve of an attempt, for its figures.

        Args:
            result: What the attempt is worth.

        Returns:
            The solve, analysed with the method trained.

        """
        solve = Solve(
            self.date,
            result.time,
            result.scramble,
            flag=result.flag,
            timer=TIMER_NAME,
            device=result.device,
            session='training',
            solve_id=result.counter,
            cube_size=3,
            moves=result.timed_moves,
        )
        solve.method_name = METHOD.lower()

        return solve

    @property
    def manual(self) -> bool:
        """
        Whether the attempt under way is rated by the solver.

        What was not made on a cube says nothing but its time.
        """
        return (
            self.options.rating == 'manual'
            or not self.engine.current.cubed
        )

    def rate(
            self, solve: Solve, former: 'Card | None',
    ) -> tuple[Rating, RatingBreakdown | None] | None:
        """
        Rate an attempt from what was seen of it.

        Args:
            solve: The attempt.
            former: Card of its case.

        Returns:
            The rating and what it is made of, a failure being Again
            whatever was done, None when nothing was seen.

        """
        if not self.rated:
            return None
        if solve.flag == DNF:
            return Rating.Again, None
        if not solve.advanced:
            return None

        breakdown = self.rater.rate_with_details(
            solve,
            self.options.step,
            self.engine.reference,
            None if former is None else former.stability,
        )

        return breakdown.rating, breakdown

    def keep(self, result: Result) -> Kept:
        """
        Write an attempt that just stopped, with the rating it deserves.

        A disk refusing it does not stop the session: the result is told
        as not saved, and the decision tries again.

        Args:
            result: What the attempt is worth.

        Returns:
            The records and the averages it makes, the rating to come and
            the attempt itself when there is no decision to wait for.

        """
        code = self.trained.code
        failed = result.flag == DNF
        solve = self.build_solve(result)
        try:
            self.store.load()
            readable = True
        except StorageError:
            logger.exception('Session %s cannot read', self.sid)
            readable = False

        former = self.store.card(code)
        rating = self.rate(solve, former)
        self.attempt = attempt = TrainedAttempt(
            code, self.date,
            None if failed else int(result.time / MS_TO_NS_FACTOR),
            former=former,
        )
        # Fuzz is drawn at each review: the card shown is the one kept
        self.preview = None
        details: dict[str, Any] = {}
        if rating is not None:
            card = self.scheduler.update_card(former, rating[0])
            applied = failed or not self.manual
            self.preview = (rating[0], card)
            if applied:
                attempt.rating, attempt.card = self.preview
            details = {'rating': {
                'name': rating[0].name,
                'applied': applied,
                'card': card.to_dict(),
                'breakdown': rating[1] and {
                    **rating[1]._asdict(), 'rating': rating[1].rating.name,
                },
            }}

        timings = [*self.store.timings(code)]
        if not failed or attempt.card is not None:
            self.write(attempt, readable=readable)

        extras = []
        if not failed:
            latter = Statistics.from_milliseconds(self.store.timings(code))
            extras = [
                record_event('case', record, result.counter, case=code)
                for record in find_records(
                    Statistics.from_milliseconds(timings), latter,
                )
            ]
        extras.append(Event(STATS_TOPIC, self.stats()))

        if not self.engine.deciding:
            extras.append(self.trained_event(solve, result.counter))
            self.attempt = None

        return Kept(extras, saved=attempt.saved, details=details)

    def write(self, attempt: TrainedAttempt, *, readable: bool) -> None:
        """
        Write an attempt, or keep it in memory for the decision to.

        Args:
            attempt: The attempt.
            readable: Whether the file was read: one that was not is
                never written over.

        """
        trainings = deepcopy(self.store.known)
        attempt.write(trainings)
        if readable:
            try:
                self.store.save(trainings)
            except StorageError:
                logger.exception('Session %s cannot write', self.sid)
            else:
                attempt.saved = not self.store.free_play
                return

        self.log_lost()
        self.store.known = trainings

    def settle(self, settlement: Settle) -> list[Event]:
        """
        Write a decision.

        Args:
            settlement: The decision, and what it is about.

        Returns:
            The averages when it changes them, and the settled attempt.

        Raises:
            RuntimeError: Nothing was kept before.

        """
        attempt = self.attempt
        if attempt is None:
            msg = 'Nothing to decide of'
            raise RuntimeError(msg)

        if settlement.withdrawn:
            self.take_back(attempt)
            self.attempt = None
            return [Event(STATS_TOPIC, self.stats())]

        self.confirm(attempt, settlement.rating)
        self.attempt = None
        if self.new_case and self.store.card(attempt.code) is not None:
            # A case left without a card is still a new one
            self.introduced += 1

        return [self.trained_event(
            self.build_solve(settlement.result), settlement.result.counter,
            attempt.rating,
        )]

    def take_back(self, attempt: TrainedAttempt) -> None:
        """
        Take an attempt back.

        Args:
            attempt: The attempt.

        """
        if attempt.saved:
            self.store.load()

        trainings = deepcopy(self.store.known)
        attempt.withdraw(trainings)
        if attempt.saved:
            self.store.save(trainings)
        else:
            self.store.known = trainings

    def confirm(self, attempt: TrainedAttempt, given: int) -> None:
        """
        Write what the decision changes of an attempt.

        Args:
            attempt: The attempt.
            given: The rating of the solver, 0 without one.

        """
        if attempt.saved and (not given or given == attempt.rating):
            return

        self.store.load()
        trainings = deepcopy(self.store.known)
        case = trainings.cases.get(attempt.code)
        current = None if case is None else case.fsrs_card

        if attempt.card is not None and attempt.saved:
            # The rating given replaces the one it was written with
            if current == attempt.card:
                current = attempt.former
            else:
                logger.warning(
                    'The card of %s was reviewed meanwhile, '
                    'the rating is left out', attempt.code,
                )
                return

        rating = Rating(given) if given else attempt.rating
        card = None
        if rating is not None:
            previewed, card = self.preview or (None, None)
            if rating != previewed or current != attempt.former:
                card = self.scheduler.update_card(current, rating)

        if not attempt.saved:
            attempt.card = card
            attempt.write(trainings)
        elif case is not None:
            case.fsrs_card = card
        else:
            logger.warning('The case %s is gone', attempt.code)
            return

        self.store.save(trainings)
        attempt.card, attempt.rating = card, rating
        attempt.saved = True

    def trained_event(
            self, solve: Solve, counter: int, rating: Rating | None = None,
    ) -> Event:
        """
        Spell the attempt nothing can change any more.

        Args:
            solve: The attempt.
            counter: Its rank in the session.
            rating: The rating given, None without one.

        Returns:
            The event, with the card as the file has it.

        """
        case = self.trained
        card = self.store.card(case.code)

        return Event(TRAIN_TOPIC, {
            'step': self.definition.label,
            'family': case.family,
            'case': case.code,
            'name': case.pretty_name,
            'algorithm': str(solve.reconstruction),
            'time': solve.time,
            'dnf': solve.flag == DNF,
            'counter': counter,
            'free_play': self.store.free_play,
            'rating': '' if rating is None else rating.name,
            'state': '' if card is None else card.state.name,
            'due': None if card is None else card.due.timestamp(),
            'card': card and card.to_dict(),
        })

    def stats(self) -> dict[str, Any]:
        """
        Compute the averages of the case under way.

        Returns:
            The payload of ``session.stats``, with how the case goes
            compared to its best level.

        """
        stats = Statistics.from_milliseconds(
            [] if self.case is None else self.store.timings(self.case.code),
        )

        return {
            **statistics_report(stats),
            'trend': stats.speed_trend,
            'peak_ratio': stats.peak_ratio,
        }

    def log_lost(self) -> None:
        """Write an attempt no file has in the log."""
        if self.attempt is not None and not (
                self.attempt.saved or self.store.free_play
        ):
            logger.error(
                'Not saved in %s: %s', self.store.path, self.attempt.as_log,
            )
