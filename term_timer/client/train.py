"""
The client of a training: the cases of a step, rated by FSRS.

A training is a solving session whose goal is one step. The daemon
chooses the case, rates the attempt and keeps the card; what is added
here is what a trainer says of them.
"""
import logging
import time
from argparse import Namespace
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING
from typing import Any

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases.case import Case
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from fsrs import Card
from fsrs import Rating
from fsrs import State

from term_timer.bluetooth.replay import ReplayPayload
from term_timer.client.connection import DaemonGoneError
from term_timer.client.cube import CubeSource
from term_timer.client.footer import Footer
from term_timer.client.request import complete_options
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.config import CUBE_ORIENTATION
from term_timer.constants import DNF
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.engine.training import step_is_completed
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.in_out import trainings_from_data
from term_timer.interface.cube import Orienter
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.result import Figures
from term_timer.interface.screens.result import Result
from term_timer.interface.screens.result import read_result
from term_timer.interface.screens.scramble import Picture
from term_timer.interface.screens.training import CaseView
from term_timer.interface.screens.training import Rated
from term_timer.interface.screens.training import Trained
from term_timer.interface.screens.training import draw_session
from term_timer.interface.screens.training import draw_summary
from term_timer.interface.screens.training import draw_trained
from term_timer.interface.screens.training import plain_session
from term_timer.interface.screens.training import plain_summary
from term_timer.interface.screens.training import plain_trained
from term_timer.interface.screens.training import rated_message
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.interface.training import card_view
from term_timer.interface.training import case_view
from term_timer.interface.training import executed_moves
from term_timer.interface.training import execution
from term_timer.interface.training import find_case
from term_timer.interface.training import session_view
from term_timer.interface.training import speed_trend
from term_timer.interface.training import summary_view
from term_timer.protocol.frames import TRAIN_TOPIC
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.fsrs.storage import CaseTraining

logger = logging.getLogger(__name__)


class ReplayedCube(Orienter, CubeSource):
    """
    A cube whose replay derives its moves from the case trained.

    It knows what a solver reads on the screen, and what the daemon
    watches, for the replay to be asked nothing but its pace.
    """

    def __init__(self, options: Namespace, stop: Callable[[], None]) -> None:
        """
        Prepare a cube, not connected.

        Args:
            options: The command line.
            stop: What the key ending an attempt does.

        """
        super().__init__()

        self.step = options.step
        self.orientation_faces = options.orientation
        self.stop_solve = stop
        self.scramble_oriented = Algorithm()
        self.fsrs_reference_solution = Algorithm()
        self.facelets_scrambled = ''

    def show(self, data: dict[str, Any]) -> None:
        """
        Read a scramble.

        Args:
            data: The scramble, as told by the daemon.

        """
        self.scramble_oriented = parse_moves(data['oriented'])
        self.fsrs_reference_solution = parse_moves(data['case']['solution'])
        self.facelets_scrambled = data['facelets']

    def step_is_completed(self, facelets: str) -> bool:
        """
        Check whether a cube state completes the training step.

        Args:
            facelets: The state.

        Returns:
            Whether it does.

        """
        return step_is_completed(self.step, facelets, self.orientation_faces)


class TrainScreen(SolveScreen):
    """What a solver sees and hears of a training."""

    noun = 'Training'

    def __init__(
            self, options: Namespace, footer: Footer | None = None,
    ) -> None:
        """
        Prepare the screen.

        Args:
            options: The command line, for what it shows.
            footer: The keys and the status bar to pin at the bottom.

        """
        super().__init__(options, footer)

        self.step = options.step
        self.definition = STEP_CONFIGS[options.step]
        self.show_solution = options.show_solution
        self.show_breakdown = options.show_breakdown
        # Whether the attempts are rated
        self.rated = False
        # Last focus shown, said again only when it changes
        self.focus = ''

        self.case = find_case(options.step, '') if (
            self.definition.training_case
        ) else None
        self.card: Card | None = None
        self.case_data: dict[str, Any] = {}
        # What the attempt deserves, as told by the daemon
        self.rating: dict[str, Any] = {}
        self.failed = False
        # Times of the case before the attempt, in milliseconds
        self.timings: list[int] = []
        # Moves of the attempt, step by step
        self.moves: list[tuple[str, str]] = []
        # The focus to tell with the next case
        self.news = ''

    @property
    def trained(self) -> Case:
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
    def attempt(self) -> str:
        """What the attempt under way is called: by its case."""
        if self.case is None:
            return super().attempt

        return f'{ self.case.name } #{ self.counter }'

    def read_case(self, data: dict[str, Any], timings: list[int]) -> None:
        """
        Learn which case is trained.

        Args:
            data: The scramble and its case, as told by the daemon.
            timings: The times of the case before the attempt.

        """
        self.case_data = data['case']
        self.timings = timings
        self.case = find_case(self.step, self.case_data['code'])
        self.card = Card.from_dict(data['card']) if data['card'] else None

    def scramble_line(self, data: dict[str, Any]) -> None:
        """
        Show a case and its scramble.

        Args:
            data: The scramble and its case, as told by the daemon.

        """
        focus = data.get('focus')
        self.news = ''
        if focus and focus['name'] != self.focus:
            self.focus = focus['name']
            self.news = f'{ focus["name"] } · { focus["detail"] }'

        super().scramble_line(data)

    def picture(self, cube: VCube) -> Picture:
        """
        Choose how to show the cube: what matters of the step only.

        Args:
            cube: The cube once scrambled.

        Returns:
            What to draw of it.

        """
        orientation = self.orientation_faces
        # What matters of the case is found by the moves leading to it
        cube = VCube(
            cube.state, size=cube.size, check=False,
            history=str(self.scramble).split(),
        ).oriented_copy(
            CUBE_ORIENTATION if orientation == 'auto' else orientation,
            full=True,
        )

        return Picture(cube, None, '', self.definition.printer_mode)

    def start_line(self, cube: VCube, case: CaseView | None = None) -> None:
        """
        Show the case to train.

        Its solution comes along when it is asked for, or while the case
        is being learnt.

        Args:
            cube: The cube once scrambled.
            case: The case as it stands, read here when it is not given.

        """
        learning = self.card is not None and self.card.state in {
            State.Learning, State.Relearning,
        }
        case = case or case_view(
            self.trained, self.case_data, self.timings,
            str(self.cube_orientation_moves),
            parse_moves(self.case_data['solution'])
            if self.show_solution or learning else None,
        )._replace(
            card=card_view(self.card) if self.rated else None,
            focus=self.news,
        )

        super().start_line(cube, case)

    def result_line(
            self,
            solve: Solve,
            stats: dict[str, Any],
            records: list[dict[str, Any]],
    ) -> None:
        """
        Show what an attempt is worth.

        Args:
            solve: The attempt.
            stats: The averages of the case, this attempt included.
            records: The records of the case it broke.

        """
        self.failed = solve.flag == DNF
        self.moves = []
        view = Trained(Result(self.attempt, solve.time, solve.flag))

        if self.failed:
            SOUND_PLAYER.solve_failed()
        else:
            SOUND_PLAYER.solve_step()
            figures = self.show_analysis(solve)
            view = Trained(
                read_result(
                    self.attempt, solve, stats, records, figures,
                )._replace(projections=()),
                trend=speed_trend(stats['trend'], stats['peak_ratio']),
                moves=self.moves,
            )
        if self.rating:
            breakdown = self.rating['breakdown'] if self.show_breakdown else {}
            view = view._replace(rated=self.rate(
                self.rating['name'], self.rating['card'],
            )._replace(
                applied=self.rating['applied'],
                breakdown=RatingBreakdown(**{
                    **breakdown, 'rating': Rating[breakdown['rating']],
                }) if breakdown else None,
            ))
        if self.asked:
            view = view._replace(question=(
                'The attempt is rated by hand:' if solve.advanced
                else 'Without a cube the attempt is rated by hand:'
            ))

        SCREEN.present(
            partial(draw_trained, view), partial(plain_trained, view),
        )

    @property
    def asked(self) -> bool:
        """Tell whether the solver has to rate the attempt."""
        return (
            self.rated and not self.failed
            and not self.rating.get('applied', False)
        )

    def analysis_line(self, solve: Solve) -> Figures | None:
        """
        Read how the case was executed, when its moves are known.

        Args:
            solve: The attempt.

        Returns:
            Its figures, its moves being noted for the result.

        """
        if not solve.method_applied:
            return None

        self.moves = executed_moves(solve)

        return Figures(execution(solve), '', '')

    def rate(self, name: str, card: Any) -> Rated:  # ruff: ignore[any-type]
        """
        Compare the card of the case to the one a rating makes.

        Args:
            name: The rating.
            card: The new card, as told by the daemon.

        Returns:
            What to show of them.

        """
        return Rated(
            name, card_view(self.card), card_view(Card.from_dict(card)),
        )

    def settle_line(self, verdicts: list[str]) -> None:
        """
        Note what can be done of the attempt, its rating first.

        Args:
            verdicts: What the daemon takes for an answer.

        """
        super().settle_line(verdicts)
        # A failure always rates Again, the rating keys are inoperative
        if self.rated and not self.failed:
            title, lead, tokens = self.save_commands
            self.commands_line(title, lead, ['rate', *tokens])


class TrainClient(SolveClient):  # ruff: ignore[too-many-public-methods]
    """A training session, seen from a terminal."""

    kind = Kind.TRAIN
    screen: TrainScreen

    def __init__(
            self,
            options: Namespace,
            request: dict[str, Any],
            replay: ReplayPayload | None = None,
            cube: CubeSource | None = None,
    ) -> None:
        """
        Prepare a training, nothing being started yet.

        Args:
            options: The command line.
            request: Options of the session, as the daemon takes them.
            replay: What to play instead of a cube.
            cube: The cube of the routine this session is a step of.

        """
        super().__init__(
            complete_options(options, METHOD.lower()), request, replay,
            cube=cube,
        )

        self.screen.rated = (
            request['fsrs']
            and not request['free_play']
            and STEP_CONFIGS[request['step']].training_case is None
        )
        # The rating the attempt was given here
        self.given = 0
        # Times of the cases trained, in nanoseconds
        self.trained: list[tuple[Case, int]] = []
        # Cases whose card was reviewed
        self.reviewed: set[str] = set()
        # Times of every case of the step, in milliseconds
        self.timings: dict[str, list[int]] = {}

        self.handlers[TRAIN_TOPIC] = self.on_train

    def build_screen(self) -> TrainScreen:
        """
        Prepare what draws the session.

        Returns:
            The screen.

        """
        return TrainScreen(self.options, self.footer)

    @property
    def title(self) -> str:
        """What the session is called in the status bar."""
        return f'{ METHOD }/{ self.request["step"].upper() }'

    def build_cube(self) -> CubeSource:
        """
        Prepare the cube of a session that is no step of a routine.

        Returns:
            The cube, not connected.

        """
        return ReplayedCube(self.options, self.stop_replayed)

    def stop_replayed(self) -> None:
        """Stop an attempt that fails, as the key of a solver does."""
        self.put(partial(
            self.ask, 'attempt.stop', clock=time.perf_counter_ns(),
        ))

    def announce(self) -> bool:
        """
        Say what is trained.

        Returns:
            Whether it can go on.

        """
        self.read_info()
        view = session_view(
            self.request['step'], self.request, self.info['pool'],
            scheduled=(
                self.screen.rated
                and not self.request['cases']
                and not self.request['random']
            ),
        )
        self.screen.write_lines(
            partial(draw_session, view), partial(plain_session, view),
        )

        return True

    async def arrive(self) -> None:
        """Learn the times of the cases, then join the session."""
        await self.learn()
        await super().arrive()

    async def learn(self) -> None:
        """Read the times of every case, for those before the attempts."""
        self.timings = {
            code: case.timings
            for code, case in (await self.read_cases()).items()
        }

    async def recall(self, case: dict[str, Any]) -> list[int]:
        """
        Find the times of a case before an attempt.

        The rank of the attempt tells how many there are: those after them
        are of an attempt taken back, or of this very one, saved already.

        Args:
            case: The case, as told by the daemon.

        Returns:
            The times in milliseconds, none when some are missing.

        """
        code, count = case['code'], case['attempt'] - 1
        if (
                len(self.timings.get(code, [])) < count
                and not self.options.free_play
        ):
            # The case is trained elsewhere at the same time
            await self.learn()

        timings = self.timings.get(code, [])

        return timings[:count] if len(timings) >= count else []

    def build_solve(  # ruff: ignore[unused-self]
            self, data: dict[str, Any], rank: int,
    ) -> Solve:
        """
        Make a solve of an attempt.

        Args:
            data: The attempt, spelled as a solve.
            rank: Its rank in the session.

        Returns:
            The solve, analysed as the daemon does to rate it.

        """
        solve = Solve(
            **data,
            session='training',
            cube_size=DEFAULT_CUBE_SIZE,
            solve_id=rank,
        )
        solve.method_name = METHOD.lower()

        return solve

    @property
    def unrated(self) -> bool:
        """Tell whether nothing rates the attempt, but the one who made it."""
        return bool(self.ratings) and not self.screen.rating.get(
            'applied', False,
        )

    @property
    def lacking(self) -> bool:
        """
        Tell whether the attempt should be in its file, and is not.

        A failure that is not rated leaves nothing to write.
        """
        return super().lacking and bool(
            self.screen.rating or not self.screen.failed,
        )

    def count(self, solve: Solve) -> None:
        """
        Count an attempt nothing can change any more.

        Args:
            solve: The attempt.

        """
        if solve.flag != DNF:
            case = self.screen.trained
            self.trained.append((case, solve.time))
            self.timings[case.code] = [
                *self.screen.timings, solve.time // MS_TO_NS_FACTOR,
            ]

    def rate(self, char: str) -> dict[str, int]:
        """
        Read a rating in the key deciding of an attempt.

        Args:
            char: The key pressed.

        Returns:
            What to add to the decision.

        """
        self.given = next(
            (rating for rating in self.ratings if str(rating) == char), 0,
        )

        return {'rating': self.given} if self.given else {}

    # The events

    async def on_scramble(self, data: dict[str, Any]) -> None:
        """
        Note the case, shown once its scramble can be applied.

        Args:
            data: The scramble.

        """
        await super().on_scramble(data)
        self.screen.read_case(data, await self.recall(data['case']))
        if isinstance(self.cube, ReplayedCube):
            self.cube.show(data)

    async def on_state(self, data: dict[str, Any]) -> None:
        """
        Show the state the attempt enters.

        Args:
            data: The state.

        """
        self.ratings = data.get('ratings', [])
        self.given = 0
        await super().on_state(data)

    async def on_result(self, data: dict[str, Any]) -> None:
        """
        Note what the attempt is worth, shown with its averages.

        Args:
            data: The result.

        """
        self.screen.rating = data.get('rating', {})
        await super().on_result(data)

    async def on_train(self, data: dict[str, Any]) -> None:
        """
        Note an attempt nothing can change any more.

        Args:
            data: The attempt, its rating and its card.

        """
        # Free play and failures not rated are settled at their stop
        decided = self.state == 'saving'
        if self.pending is not None and not self.shown:
            await self.show_result()

        solve, self.pending = self.pending, None
        self.attempts += 1
        self.scrambles_used += 1
        if solve is None:
            return

        self.count(solve)
        if not decided:
            return

        await self.screen.wipe()
        if data['rating']:
            self.reviewed.add(data['case'])
        if self.given and data['card']:
            self.screen.verdict_line(
                rated_message(self.screen.rate(data['rating'], data['card'])),
                'good',
            )
        elif self.screen.failed:
            self.screen.verdict_line('saved as DNF', 'bad')
        else:
            self.screen.verdict_line(
                'saved, not rated' if self.screen.asked else 'saved', 'good',
            )
        SOUND_PLAYER.save_confirmed()

    @property
    def retried_message(self) -> str:
        """What is said of an attempt made again."""
        return 'discarded, the same case comes back'

    @property
    def discarded_message(self) -> str:
        """What is said of an attempt taken back."""
        return 'discarded'

    def exhausted(self) -> None:
        """Say that no case is left in the states asked for."""
        states = ' & '.join(name.lower() for name in self.request['state'])
        self.screen.say(
            f'No case left in state "{ states }"'
            f' for { self.screen.definition.label }.', 'caution',
        )

    # Once it is over

    async def summarize(self) -> None:
        """Say what the session was worth."""
        await self.screen.wipe()
        if len(self.trained) < 2 or (
                self.chained and not self.options.show_stats
        ):
            return

        view = summary_view(
            self.screen.definition.label, self.trained,
            {
                code: case.fsrs_card
                for code, case in (await self.read_cases()).items()
            },
            len(self.reviewed),
        )
        self.screen.write_lines(
            partial(draw_summary, view), partial(plain_summary, view),
        )

    async def read_cases(self) -> 'dict[str, CaseTraining]':
        """
        Ask how the cases of the step stand.

        Returns:
            The cases of its file, none when they are out of reach.

        """
        if not self.sid:
            return {}

        try:
            found = await self.daemon.request(
                'trainings.list', step=self.request['step'],
            )
        except (DaemonGoneError, ProtocolError) as error:
            logger.warning('No training: %s', error)
            return {}

        return trainings_from_data(
            METHOD, self.request['step'], found['trainings'],
        ).cases
