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
from rich.markup import escape

from term_timer.bluetooth.replay import ReplayPayload
from term_timer.client.connection import DaemonGoneError
from term_timer.client.cube import CubeSource
from term_timer.client.footer import Footer
from term_timer.client.request import complete_options
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.constants import DNF
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.engine.training import step_is_completed
from term_timer.formatter import format_time
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.in_out import trainings_from_data
from term_timer.interface.cube import Orienter
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.interface.stats import TrainerStatisticsReporter
from term_timer.interface.training import TrainingReporter
from term_timer.interface.training import find_case
from term_timer.interface.training import speed_trend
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


class TrainScreen(TrainingReporter, SolveScreen):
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

    def scramble_line(self, data: dict[str, Any]) -> None:
        """
        Show a case and its scramble.

        Args:
            data: The scramble and its case, as told by the daemon.

        """
        self.counter = data['index']
        focus = data.get('focus')
        if focus and focus['name'] != self.focus:
            self.focus = focus['name']
            self.fsrs_focus_line(focus)
        if self.rated:
            self.fsrs_case_line(self.trained, self.card)

        super().scramble_line(data)

    def read_case(self, data: dict[str, Any]) -> None:
        """
        Learn which case is trained.

        Args:
            data: The scramble and its case, as told by the daemon.

        """
        self.case_data = data['case']
        self.case = find_case(self.step, self.case_data['code'])
        self.card = Card.from_dict(data['card']) if data['card'] else None

    def start_line(self, cube: VCube) -> None:
        """
        Show the case to train.

        Its solution comes along when it is asked for, or while the case
        is being learnt.

        Args:
            cube: The cube once scrambled.

        """
        # What matters of the case is found by the moves leading to it
        cube = VCube(
            cube.state, size=cube.size, check=False,
            history=str(self.scramble).split(),
        )

        learning = self.card is not None and self.card.state in {
            State.Learning, State.Relearning,
        }

        self.training_line(
            cube,
            self.trained,
            parse_moves(
                self.case_data['solution'] if self.show_solution or learning
                else '',
            ),
            self.case_data['attempt'],
        )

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
        duration = (
            f'[duration]Duration #{ self.counter }:[/duration] '
            f'[time]{ format_time(solve.time) }[/time] '
        )

        if self.failed:
            SOUND_PLAYER.solve_failed()
            self.console.print(f'{ duration }[dnf]DNF[/dnf]')
        else:
            SOUND_PLAYER.solve_step()
            self.show_analysis(solve)
            self.console.print(
                duration + (
                    '' if stats['delta'] is None else self.series_line(
                        stats['delta'],
                        [
                            (row['kind'], row['size'], row['value'])
                            for row in stats['series']
                        ],
                        suffix=speed_trend(
                            stats['trend'], stats['peak_ratio'],
                        ),
                    )
                ),
            )
            for record in records:
                self.print_record(
                    record['kind'], record['value'], record['previous'],
                )

        if self.rating:
            self.preview_line()

    def analysis_line(self, solve: Solve) -> None:
        """
        Show how the case was executed, when its moves are known.

        Args:
            solve: The attempt.

        """
        if not solve.method_applied:
            return

        label = f'Executed #{ self.counter }:'
        self.console.print(
            f'[analysis]{ label }[/analysis]', self.solve_stats_line(solve),
        )
        for line in self.solve_algo_lines(solve, len(label) + 1):
            self.console.print(line)

    def preview_line(self) -> None:
        """Show the rating the attempt deserves, and the card it makes."""
        breakdown = self.rating['breakdown']

        self.fsrs_result_line(
            self.trained,
            Rating[self.rating['name']],
            self.card,
            Card.from_dict(self.rating['card']),
            breakdown and RatingBreakdown(**{
                **breakdown, 'rating': Rating[breakdown['rating']],
            }),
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


class TrainClient(SolveClient):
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
        self.trained: list[tuple[str, Case, int]] = []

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
        self.screen.trainer_line(
            self.request, self.info['pool'],
            scheduled=(
                self.screen.rated
                and not self.request['cases']
                and not self.request['random']
            ),
        )

        return True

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
            self.trained.append((case.code, case, solve.time))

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
        self.screen.read_case(data)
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
        if self.given and data['card']:
            self.screen.fsrs_result_line(
                self.screen.trained, Rating[data['rating']],
                self.screen.card, Card.from_dict(data['card']),
            )
        elif self.leaving:
            self.screen.verdict_line('saved', 'good')
        SOUND_PLAYER.save_confirmed()

    @property
    def retried_message(self) -> str:
        """What is said of an attempt made again."""
        return (
            'discarded, retrying case '
            + escape(self.screen.trained.pretty_name)
        )

    @property
    def discarded_message(self) -> str:
        """What is said of an attempt taken back."""
        return 'discarded'

    def exhausted(self) -> None:
        """Say that no case is left in the states asked for."""
        self.screen.state_pool_drained_line(
            [name.lower() for name in self.request['state']],
        )

    # Once it is over

    async def summarize(self) -> None:
        """Say what the session was worth."""
        await self.screen.wipe()
        if len(self.trained) < 2 or (
                self.chained and not self.options.show_stats
        ):
            return

        TrainerStatisticsReporter(
            self.trained, await self.read_cases(),
        ).print_summary()

    async def read_cases(self) -> 'dict[str, CaseTraining]':
        """
        Ask for the cards as they are after the session.

        Returns:
            The cases trained, none when they are out of reach.

        """
        if not self.sid:
            return {}

        try:
            found = await self.daemon.request(
                'trainings.list',
                step=self.request['step'],
                cases=sorted({code for code, *_ in self.trained}),
            )
        except (DaemonGoneError, ProtocolError) as error:
            logger.warning('No card: %s', error)
            return {}

        return trainings_from_data(
            METHOD, self.request['step'], found['trainings'],
        ).cases
