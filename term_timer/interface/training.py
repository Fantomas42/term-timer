"""What is displayed of a training: its cases, its cards, its attempts."""
import math
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases import get_case
from cubing_algs.cases import get_collection
from cubing_algs.cases.case import Case
from cubing_algs.transform.auf import remove_auf_moves
from cubing_algs.vcube import VCube
from fsrs import Rating
from rich import box
from rich.table import Table

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.engine.training import StepDef
from term_timer.formatter import format_alg_aufs
from term_timer.formatter import format_alg_cubing_url
from term_timer.formatter import format_alg_moves
from term_timer.formatter import format_alg_triggers
from term_timer.formatter import format_duration
from term_timer.formatter import format_fluency
from term_timer.formatter import format_fsrs_due
from term_timer.formatter import format_fsrs_state
from term_timer.formatter import format_term_timer_case_url
from term_timer.formatter import fsrs_state_label
from term_timer.fsrs.rating import BAND_AGAIN
from term_timer.fsrs.rating import BAND_EASY
from term_timer.fsrs.rating import BAND_GOOD
from term_timer.fsrs.rating import HIGH_STABILITY_FLOOR_DAYS
from term_timer.fsrs.rating import MISSED_WEIGHT
from term_timer.fsrs.rating import PAUSE_TOLERANCE
from term_timer.fsrs.rating import PAUSE_WEIGHT
from term_timer.fsrs.rating import TIME_SCALE
from term_timer.fsrs.rating import TPS_SCALE
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.fsrs.scheduler import LEARNING_STEPS
from term_timer.fsrs.scheduler import RELEARNING_STEPS
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.interface.console import console
from term_timer.methods.annotations import StepSummary
from term_timer.printer import print_cube_trainer
from term_timer.solve import Solve
from term_timer.stats import Statistics
from term_timer.triggers import DEFAULT_TRIGGERS

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation
    from fsrs import Card
    from rich.console import Console as RichConsole


def find_case(step: str, code: str) -> Case:
    """
    Find a case the daemon names.

    Args:
        step: The step trained.
        code: Code of the case.

    Returns:
        The case.

    """
    training_case = STEP_CONFIGS[step].training_case
    if training_case is not None:
        return training_case.case

    return next(
        case for case in get_collection(f'{ METHOD }/{ step }').cases.values()
        if case.code == code
    )


def speed_trend(trend: str, peak_ratio: float | None) -> str:
    """
    Format the speed trend of a case against its peak performance.

    Compares the current Ao5 to the best Ao12 ever achieved: at or
    near the peak the case is progressing or holding its best level,
    well above it the muscle memory is degrading. Display only,
    never feeds the FSRS rating or scheduling.

    Args:
        trend: ``up``, ``flat``, ``down``, or nothing when too few
            timings are available.
        peak_ratio: Ratio of the current Ao5 over the best Ao12.

    Returns:
        Rich-formatted trend marker, or empty string without a trend.

    """
    if trend == 'up':
        return '[trend-up]↗[/trend-up]'
    if trend == 'down':
        ratio = peak_ratio or 1.0
        return f'[trend-down]↘ +{ (ratio - 1) * 100:.0f}%[/trend-down]'
    if trend == 'flat':
        return '[trend-flat]→[/trend-flat]'

    return ''


class CaseListing:
    """The tables of the cases of a step, with their training stats."""

    def __init__(
            self, step: str, codes: list[str], trainings: Trainings,
    ) -> None:
        """
        Prepare the tables.

        Args:
            step: The step listed.
            codes: Codes of its cases to show.
            trainings: What was trained of them.

        """
        self.definition = STEP_CONFIGS[step]
        self.cases = {code: find_case(step, code) for code in codes}
        self.trainings = trainings

    def print_cases(self) -> None:
        """
        Display a table of the selected cases with their training stats.

        The listing covers the pool the session would train on, so the
        case selection options restrict it just like they restrict a
        training session.
        """
        valid_cases = self.cases

        show_fsrs = self.definition.training_case is None
        muted = '[muted]N/A[/muted]'

        if show_fsrs:
            self.summary_cases(valid_cases)

        table = Table(
            title=f'{ self.definition.label } stats',
            box=box.SIMPLE,
            pad_edge=False,
        )
        table.add_column('Case', width=35)
        table.add_column('Σ', width=3, justify='right')
        table.add_column('Last date', width=10, justify='right')
        table.add_column('Best', width=5, justify='right')
        table.add_column('Ao5', width=7, justify='right')
        table.add_column('Ao12', width=5, justify='right')
        if show_fsrs:
            table.add_column('State', width=8, justify='right')
            table.add_column('Due', width=10, justify='right')

        for code, case in sorted(valid_cases.items()):
            link = format_term_timer_case_url(case)
            if link:
                head = (
                    f'[localhost][link={ link }]{ case.pretty_name }'
                    '[/link][/localhost]'
                )
            else:
                head = case.pretty_name
            case_training = self.trainings.cases.get(code)
            timing_cells = self.timing_cells(case_training, muted)
            row = [head, *timing_cells]
            if show_fsrs:
                row += self.fsrs_cells(case_training)
            table.add_row(*row)

        console.print(table)

    def summary_cases(self, valid_cases: dict[str, Case]) -> None:
        """
        Display the card state and best time recap of the cases table.

        One row per populated FSRS card state with how many cases sit
        there, how many are past their review date and how fast they are
        at their best, then a total row over all the cases of the step.
        Best times only cover the practiced cases.
        """
        summary = self.trainings.summarize_states(
            valid_cases, datetime.now(UTC),
        )

        table = Table(
            title=f'{ self.definition.label } summary',
            box=box.SIMPLE,
            pad_edge=False,
        )
        table.add_column('State', width=12)
        table.add_column('Σ', width=3, justify='right')
        table.add_column('Overdue', width=7, justify='right')
        table.add_column('Best', width=5, justify='right')
        table.add_column('Avg', width=5, justify='right')
        table.add_column('Worst', width=5, justify='right')

        for label, row in summary.items():
            if not row.count:
                continue
            klass = label.lower()
            table.add_row(
                f'[{ klass }]{ label }[/{ klass }]',
                f'[stats]{ row.count }[/stats]',
                self.overdue_cell(row.overdue),
                *self.best_cells(
                    [best * MS_TO_NS_FACTOR for best in row.bests],
                ),
            )

        table.add_section()

        all_bests = [
            best * MS_TO_NS_FACTOR
            for row in summary.values()
            for best in row.bests
        ]
        table.add_row(
            'Total',
            f'[stats]{ len(valid_cases) }[/stats]',
            self.overdue_cell(sum(row.overdue for row in summary.values())),
            *self.best_cells(all_bests),
        )

        console.print(table)

    @staticmethod
    def overdue_cell(overdue: int) -> str:
        """
        Build the overdue cell of a summary table row.

        Returns:
            Number of cards past their review date, muted when none is
            waiting.

        """
        if not overdue:
            return '[muted]0[/muted]'

        return f'[warning]{ overdue }[/warning]'

    @staticmethod
    def best_cells(bests: list[int]) -> list[str]:
        """
        Build the best time cells of a summary table row.

        Returns:
            List of [best, average, worst] Rich strings, all muted N/A
            when none of the cases has been practiced yet.

        """
        if not bests:
            muted = '[muted]N/A[/muted]'
            return [muted, muted, muted]

        average = round(sum(bests) / len(bests))

        return [
            f'[duration]{ format_duration(min(bests)) }[/duration]',
            f'[ao5]{ format_duration(average) }[/ao5]',
            f'[cold]{ format_duration(max(bests)) }[/cold]',
        ]

    @staticmethod
    def timing_cells(
            case_training: 'CaseTraining | None',
            muted: str,
    ) -> list[str]:
        """
        Build the timing stat cells for a list_cases table row.

        Returns:
            List of [count, last_date, best, ao5, ao12, trend] Rich
            strings.

        """
        if case_training is None:
            return ['[stats]0[/stats]', muted, muted, muted, muted]

        count = len(case_training.timings)
        timings = [t * MS_TO_NS_FACTOR for t in case_training.timings]
        stats = Statistics(timings)
        last_date = datetime.fromtimestamp(
            case_training.last_date, tz=UTC,
        ).astimezone().strftime('%Y-%m-%d')

        best_str = (
            f'[duration]{ format_duration(stats.best) }[/duration]'
            if count else muted
        )
        trend_str = speed_trend(stats.speed_trend, stats.peak_ratio)
        if '↘' in trend_str:
            trend_str = '[trend-down]↘[/trend-down]'
        if count < 5:
            ao5_str = muted
        elif trend_str:
            ao5_str = (
                f'[ao5]{ format_duration(stats.ao5) }[/ao5] { trend_str }'
            )
        else:
            ao5_str = f'[ao5]{ format_duration(stats.ao5) }[/ao5]'
        ao12_str = (
            f'[ao12]{ format_duration(stats.ao12) }[/ao12]'
            if count >= 12 else muted
        )
        return [
            f'[stats]{ count }[/stats]', last_date, best_str, ao5_str,
            ao12_str,
        ]

    @staticmethod
    def fsrs_cells(case_training: 'CaseTraining | None') -> list[str]:
        """
        Build the FSRS state and due-date cells for a list_cases table row.

        Returns:
            List of [state, due] Rich strings.

        """
        card = case_training.fsrs_card if case_training else None

        return [format_fsrs_state(card), format_fsrs_due(card)]


class TrainingReporter:
    """
    Mixin displaying a case to train, then what was made of it.

    What is displayed is chosen by the attributes, set by the class using
    the mixin.
    """

    # Step trained
    definition: StepDef = STEP_CONFIGS['oll']
    show_cube: bool
    show_breakdown: bool = False

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Attributes from Orienter mixin
        orientation_faces: CubeOrientation

        # Attributes from Scrambler mixin
        counter: int
        scramble_oriented: Algorithm

        # Properties from Orienter mixin
        @property
        def cube_orientation_moves(self) -> Algorithm:
            """The cube orientation moves from the Orienter mixin."""
            ...

        def commands_line(
                self, title: str, lead: str, tokens: list[str],
        ) -> None:
            """Display a prompt, from the CommandPrompt mixin."""
            ...

    @staticmethod
    def trainer_suffix(
            filters: list[str], states: list[str], pool: dict[str, int],
    ) -> str:
        """
        Build the pool recap of the training summary.

        Args:
            filters: Families and groups the cases are taken in.
            states: States of the cards they are taken in.
            pool: How many cases there are.

        Returns:
            The restrictions applied to the pool and the case counts

        """
        restrictions: list[str] = []

        if filters:
            filter_label = ' & '.join(filters)
            filter_plural = 's' if len(filters) > 1 else ''
            restrictions.append(f'{ filter_label } filter{ filter_plural }')

        if states:
            state_label = ' & '.join(states)
            restrictions.append(f'{ state_label } state')

        if not restrictions:
            return f' ({ pool["total"] } total)'

        return (
            f' ({ ", ".join(restrictions) },'
            f' { pool["matching"] } matching,'
            f' { pool["total"] } total)'
        )

    def state_pool_drained_line(self, states: list[str]) -> None:
        """
        Display that every case left the states the session wanted.

        Args:
            states: The states.

        """
        states_label = ' & '.join(states)
        self.console.print(
            f'No case left in state "{ states_label }"'
            f' for { self.definition.label }',
            style='warning',
        )

    def trainer_line(
            self, asked: dict[str, Any], pool: dict[str, int],
            *, scheduled: bool,
    ) -> None:
        """
        Display training summary.

        Args:
            asked: The options of the session, as the daemon takes them.
            pool: How many cases it goes through.
            scheduled: Whether FSRS chooses the cases.

        """
        if self.definition.training_case is not None:
            self.console.print(
                f'Training on { self.definition.label }',
                style='trainer',
            )
            return

        n = pool['cases']
        plural = 's' if n > 1 else ''
        label = self.definition.label
        filters = [name.lower() for name in asked['filter']]
        states = [name.lower() for name in asked['state']]
        restricted = bool(filters or states)
        suffix = self.trainer_suffix(filters, states, pool)

        if asked['cases']:
            msg = (
                f'Training on { n } selected case{ plural } on { label }'
                f'{ suffix if states else "" }'
            )
        elif asked['oldest'] > 0:
            msg = (
                f'Training on the { n } least practiced'
                f' case{ plural } on { label }{ suffix }'
            )
        elif asked['slowest'] > 0:
            msg = (
                f'Training on the { n } slowest'
                f' case{ plural } on { label }{ suffix }'
            )
        elif asked['random'] == -1:
            msg = (
                f'Training on all { n } case{ plural } on { label }'
                f' in random order{ suffix if restricted else "" }'
            )
        elif asked['random'] > 0:
            msg = (
                f'Training on { n } randomly selected'
                f' case{ plural } on { label }{ suffix }'
            )
        elif scheduled:
            msg = (
                f'Training on all { n } case{ plural } on { label }'
                f' with spaced repetition{ suffix if restricted else "" }'
            )
        else:
            msg = (
                f'Training on all { n } case{ plural } on { label }'
                f'{ suffix if restricted else "" }'
            )

        if asked['free_play']:
            msg += ' (free play)'

        self.console.print(msg, style='trainer')

    def fsrs_focus_line(self, focus: dict[str, str]) -> None:
        """
        Display what the session is about.

        Args:
            focus: Its name, and its detail.

        """
        mc = 10 + len(str(self.counter))

        self.console.print(
            f'[fsrs-focus]{ "🎯Training".ljust(mc - 1) }:[/fsrs-focus] '
            f'[context]{ focus["name"] } - { focus["detail"] }[/context]',
        )

    def fsrs_case_line(  # ruff: ignore[too-many-locals]
            self, selected_case: Case, card: 'Card | None',
    ) -> None:
        """Display FSRS card state, metrics, due date and delta."""
        mc = 10 + len(str(self.counter))
        name = selected_case.name.center(mc)

        if card is None:
            self.console.print(
                f'[fsrs-case]{ name }:[/fsrs-case] '
                '[new]New case evaluation[/new]',
            )
            return

        state_label, state_klass = fsrs_state_label(card)

        if card.step is not None:
            total_steps = (
                len(RELEARNING_STEPS)
                if card.state.name == 'Relearning'
                else len(LEARNING_STEPS)
            )
            state_str = (
                f'[{ state_klass }]{ state_label }'
                f' ({ card.step + 1 }/{ total_steps })'
                f'[/{ state_klass }]'
            )
        else:
            state_str = (
                f'[{ state_klass }]{ state_label }[/{ state_klass }]'
            )

        metrics_str = ''
        if card.stability is not None:
            metrics_str = (
                f' (S:{ card.stability:.1f}d '
                f'D:{ card.difficulty:.1f})'
            )

        due = card.due.astimezone()
        now = datetime.now(UTC).astimezone()
        delta_days = (due.date() - now.date()).days

        if delta_days < 0:
            n = abs(delta_days)
            s = 's' if n > 1 else ''
            delta_str = f'{ n } day{ s } ago'
            due_str = f' [warning]overdue { delta_str }[/warning]'

        elif delta_days == 0:
            delta_minutes = int((due - now).total_seconds() / 60)
            if delta_minutes > 0:
                h, m = divmod(
                    math.ceil((due - now).total_seconds() / 60), 60,
                )
                hm = f'{ h } hours' if h > 0 else f'{ m } minutes'
                due_str = f' in { hm }'
            elif delta_minutes < 0:
                h, m = divmod(
                    math.ceil((now - due).total_seconds() / 60), 60,
                )
                hm = f'{ h } hours' if h > 0 else f'{ m } minutes'
                due_str = f' [caution]overdue { hm } ago[/caution]'
            else:
                due_str = ' [caution]due now[/caution]'

        else:
            due_str = (
                f' in { delta_days }'
                f' day{ "s" if delta_days > 1 else "" }'
            )

        self.console.print(
            f'[fsrs-case]{ name }:[/fsrs-case] '
            f'{ state_str }{ due_str }{ metrics_str }',
        )

    @staticmethod
    def format_score_bands(score: float, rating_klass: str) -> str:
        """
        Format the score positioned within a colored band scale.

        Returns a Rich-formatted string like:
            [dim]E <= 0.5 < [/dim][good]G:0.73 <= 1.0[/good]
            [dim] < H <= 1.5 < A[/dim]

        Returns:
            Rich-formatted band scale string with the current score embedded.

        """
        e = f'E <= {BAND_EASY}'
        g = f'G <= {BAND_GOOD}'
        h = f'H <= {BAND_AGAIN}'
        a = 'A'
        bands = [
            (e, 'easy'),
            (g, 'good'),
            (h, 'hard'),
            (a, 'again'),
        ]
        if score <= BAND_EASY:
            active = 'easy'
        elif score <= BAND_GOOD:
            active = 'good'
        elif score <= BAND_AGAIN:
            active = 'hard'
        else:
            active = 'again'

        parts = []
        pre: list[str] = []
        post: list[str] = []
        found = False
        for label, klass in bands:
            if klass == active:
                found = True
                if label == a:
                    active_label = f'{label}:{score:.2f}'
                else:
                    active_label = label.replace(' <', f':{score:.2f} <', 1)
                parts.append(f'[{rating_klass}]{active_label}[/{rating_klass}]')
            elif not found:
                pre.append(label)
            else:
                post.append(label)

        result = ''
        if pre:
            result += f'[dim]{" < ".join(pre)} < [/dim]'
        result += parts[0]
        if post:
            result += f'[dim] < {" < ".join(post)}[/dim]'
        return result

    @staticmethod
    def format_penalty_cell(value: float) -> str:
        """
        Format a score penalty contribution, dimmed when null.

        Returns:
            Rich-formatted signed penalty string.

        """
        if value > 0:
            return f'[caution]+{ value:.2f}[/caution]'
        return f'[success]+{ value:.2f}[/success]'

    @staticmethod
    def format_breakdown_lines(
            breakdown: RatingBreakdown,
            rating_klass: str,
    ) -> list[str]:
        """
        Format the debug lines detailing a FSRS rating breakdown.

        One line per criterion showing the raw value, the reference it
        is compared against, and its exact contribution to the final
        score, followed by the score line positioned in the bands and
        the categorical overrides (HTM forcing, high-stability floor)
        when they fired.

        Returns:
            List of Rich-formatted debug lines.

        """
        cell = TrainingReporter.format_penalty_cell
        rows = [
            (
                'TPS',
                f'{ breakdown.tps:.2f}',
                f'ref { breakdown.tps_ref }, /{ TPS_SCALE }',
                cell(breakdown.tps_pen),
            ),
            (
                'Pauses',
                str(breakdown.pauses),
                f'free { PAUSE_TOLERANCE }, x{ PAUSE_WEIGHT }',
                cell(breakdown.pause_pen),
            ),
            (
                'Missed',
                str(breakdown.missed_qtm),
                f'x{ MISSED_WEIGHT }',
                cell(breakdown.missed_pen),
            ),
            (
                'Time',
                f'{ breakdown.time_s:.2f}s',
                f'soft { breakdown.time_soft }s, /{ TIME_SCALE }',
                cell(breakdown.time_pen),
            ),
        ]

        if breakdown.forced:
            forcing_impact = '[again]Over solution -> Again[/again]'
        else:
            forcing_impact = '[success]Within solution[/success]'
        rows.append(
            (
                'QTM',
                str(breakdown.executed_qtm),
                f'solution { breakdown.reference_qtm }',
                forcing_impact,
            ),
        )

        lines = [
            f'  [consign]{ label:<7}[/consign]'
            f'{ value:<7}'
            f'[dim]{ f"({ ref })":<20}[/dim]'
            f'{ impact }'
            for label, value, ref, impact in rows
        ]

        bands = TrainingReporter.format_score_bands(
            breakdown.score, rating_klass,
        )
        score_line = (
            f'  [consign]Score  [/consign]'
            f'{ breakdown.score:<7.2f}'
            f'{ bands }'
        )
        if breakdown.floored:
            score_line += (
                ' [hard]Floored Again -> Hard'
                f' (S >= { HIGH_STABILITY_FLOOR_DAYS:.0f}d, clean)[/hard]'
            )
        lines.append(score_line)

        return lines

    @staticmethod
    def format_card_change(
            current_card: 'Card | None',
            preview_card: 'Card',
    ) -> str:
        """
        Format state transition and metric deltas for FSRS preview.

        Returns:
            Rich-formatted string with optional state change arrow and
            stability/difficulty values with signed deltas.

        """
        old_label, old_klass = (
            fsrs_state_label(current_card)
            if current_card is not None
            else ('New', 'new')
        )
        new_label, new_klass = fsrs_state_label(preview_card)
        if old_label != new_label:
            state_str = (
                f' [{ old_klass }]{ old_label }[/{ old_klass }]'
                f' -> [{ new_klass }]{ new_label }[/{ new_klass }]'
            )
        else:
            state_str = ''

        new_s = preview_card.stability
        new_d = preview_card.difficulty
        if new_s is None or new_d is None:
            return state_str

        if (
            current_card is not None
            and current_card.stability is not None
            and current_card.difficulty is not None
        ):
            ds = new_s - current_card.stability
            dd = new_d - current_card.difficulty
            s_style = 'green' if ds > 0 else 'red'
            d_style = 'red' if dd > 0 else 'green'
            s_delta = (
                (
                    f' [{ s_style }]{ "+" if ds > 0 else "" }'
                    f'{ ds:.1f}[/{ s_style }]'
                )
                if round(ds, 1) != 0 else ''
            )
            d_delta = (
                (
                    f' [{ d_style }]{ "+" if dd > 0 else "" }'
                    f'{ dd:.1f}[/{ d_style }]'
                )
                if round(dd, 1) != 0 else ''
            )
        else:
            s_delta = d_delta = ''

        metrics_str = (
            f' (S:{ new_s:.1f}d{ s_delta } D:{ new_d:.1f}{ d_delta })'
        )
        return state_str + metrics_str

    def fsrs_result_line(
            self,
            selected_case: Case,
            rating: Rating,
            old_card: 'Card | None',
            new_card: 'Card',
            breakdown: RatingBreakdown | None = None,
    ) -> None:
        """Display FSRS card evolution after a rating is applied."""
        due = new_card.due.astimezone()
        now = datetime.now(UTC).astimezone()
        delta_days = (due.date() - now.date()).days

        if delta_days == 0:
            delta_minutes = int((due - now).total_seconds() / 60)
            if delta_minutes > 0:
                mins = math.ceil((due - now).total_seconds() / 60)
                due_str = f'in { mins } minutes'
            else:
                due_str = '[caution]due now[/caution]'
        else:
            due_str = f'in { delta_days } day{ "s" if delta_days > 1 else "" }'

        card_change_str = self.format_card_change(old_card, new_card)
        rating_klass = rating.name.lower()

        suffix = ''
        if self.show_breakdown and breakdown is not None:
            suffix = '\n' + '\n'.join(
                self.format_breakdown_lines(breakdown, rating_klass),
            )

        mc = 10 + len(str(self.counter))
        name = selected_case.name.center(mc)

        self.console.print(
            f'[fsrs-result]{ name }:[/fsrs-result] '
            f'[{ rating_klass }]{ rating.name }[/{ rating_klass }],'
            f'{ card_change_str } review { due_str }{ suffix }',
        )

    def training_line(
            self,
            cube: VCube,
            selected_case: Case,
            solution: Algorithm,
            attempt: int,
            *,
            cubed: bool,
    ) -> None:
        """Display a case, its scramble, and the solution given if any."""
        link = format_term_timer_case_url(selected_case)
        name = selected_case.pretty_name

        if self.show_cube:
            print_cube_trainer(
                cube,
                self.orientation_faces,
                self.definition.printer_mode,
            )

        scramble_line = f'[moves]{ self.scramble_oriented }[/moves]'
        if self.cube_orientation_moves:
            scramble_line = (
                f'[rotation]{ self.cube_orientation_moves }[/rotation] '
                + scramble_line
            )

        if solution:
            formatted_algorithm = format_alg_triggers(
                format_alg_moves(
                    format_alg_aufs(
                        str(solution),
                        pre_auf=True,
                        post_auf=True,
                    ),
                ),
                DEFAULT_TRIGGERS,
            )

            url = format_alg_cubing_url(
                f'Solution for { selected_case.name }'.replace(' ', '%20'),
                str(self.cube_orientation_moves),
                str(solution),
            ) + '&type=alg'

            self.console.print(
                f'[solution]Solution #{ self.counter }:[/solution]',
                '[moves-solution]'
                f'[rotation]{ self.cube_orientation_moves }[/rotation] '
                f'{ formatted_algorithm }[/moves-solution] '
                f'[algcubing][link={ url }]View[/link][/algcubing]',
            )

        self.console.print(
            f'[scramble]Training #{ self.counter }:[/scramble]',
            scramble_line,
            f'[comment]// [link={ link }]{ name }[/link] '
            f'#{ attempt }[/comment]',
        )

        if cubed:
            self.console.print(
                'Apply the scramble on the cube to init the timer or',
                '[[key]q[/key]] to quit.',
                style='consign',
                end='',
            )
        else:
            self.console.print(
                'Press any key once scrambled to start/stop the timer or',
                '[[key]q[/key]] to quit.',
                style='consign',
                end='',
            )

    def rating_line(
            self,
            *,
            rated: bool,
            manual: bool,
            dnf: bool,
    ) -> None:
        """Display instructions for saving or canceling the solve."""
        controls = ['retry', 'discard', 'quit', 'save_quit', 'save']

        if dnf:
            # A DNF always rates Again, the rating keys are inoperative.
            self.commands_line(
                'DNF',
                'Press any key to save and continue',
                controls,
            )
            return

        if manual:
            self.commands_line(
                ' Rating ',
                'Rate from 1 to 4 to save and continue',
                ['rate', *controls],
            )
            return

        if rated:
            self.commands_line(
                ' Saving ',
                'Press any key to save and continue',
                ['rate', *controls],
            )
            return

        self.commands_line(
            ' Saving ',
            'Press any key to save and continue',
            controls,
        )

    @staticmethod
    def solve_stats_line(solve: Solve) -> str:
        """
        Format the stats summary line for training mode display.

        Returns:
            Rich-formatted string with HTM, TPS, fluency, missed moves,
            pauses, and rotations, or empty string if no advanced data.

        """
        if not solve.advanced:
            return ''

        htm = solve.reconstruction.metrics.htm
        metric_string = f'[htm]{ htm } HTM[/htm] '

        missed_line = ''
        if solve.all_missed_moves:
            missed_line = (
                '[exec-overhead]'
                f'{ solve.all_missed_moves } missed QTM'
                '[/exec-overhead] '
            )

        pause_line = ''
        if solve.execution_pauses:
            pause_line = (
                f'[caution]{ solve.execution_pauses } Pauses[/caution]'
            )

        rotation_line = ''
        if solve.rotations:
            rotation_line = (
                f' [caution]{ solve.rotations } Rotations[/caution]'
            )

        fluency_line = ''
        if solve.fluency > 0:
            fluency_line = f'{ format_fluency(solve.fluency) } '

        return (
            f'{ metric_string }'
            f'[tps]{ solve.tps:.2f} TPS[/tps] '
            f'{ fluency_line }{ missed_line }{ pause_line }{ rotation_line }'
        )

    @staticmethod
    def solve_algo_line(solve: Solve, step: StepSummary) -> str:
        """
        Format the algorithm line for a single step with AUF and oHTM.

        Returns:
            Rich-formatted string with executed moves and a comment showing
            AUF counts and oHTM overhead, or empty string if unavailable.

        """
        aufs = ''
        if step['aufs'][0]:
            aufs += f' +{ step["aufs"][0] } pre-AUF'
        if step['aufs'][1]:
            aufs += f' +{ step["aufs"][1] } post-AUF'

        optimal = ''
        if step['case']:
            step_code = step['name'].split(' ')[0]
            step_case = get_case(step_code, step['case'])
            optimal_htm = step_case.optimal_htm
            if optimal_htm:
                delta_htm = step['moves_prettified'].transform(
                    remove_auf_moves,
                ).metrics.htm - optimal_htm
                if delta_htm > 0:
                    optimal = f' +{ delta_htm } oHTM'

        comment = ''
        if aufs or optimal:
            comment = f' [comment]//{ aufs }{ optimal }[/comment]'

        algo_str = solve.reconstruction_step_line(step, multiple=True)
        return f'[consign]{ algo_str }[/consign]{ comment }'

    @staticmethod
    def solve_algo_lines(solve: Solve, indent_width: int = 0) -> list[str]:
        """
        Format algorithm lines for all steps with moves.

        For multi-step solves, each line is prefixed with the step name
        left-aligned and padded to indent_width so moves stay aligned.
        For single-step solves, lines have no prefix.

        Returns:
            List of Rich-formatted strings, one per step with moves.

        """
        if not solve.method_applied:
            return []

        steps = [s for s in solve.method_applied.summary if s['moves']]
        if not steps:
            return []

        multi = len(steps) > 1
        lines = []

        for step in steps:
            line = TrainingReporter.solve_algo_line(solve, step)
            if not line:
                continue
            if multi:
                step_name = step['name'].split(' ')[0]
                padding = ' ' * (indent_width - len(step_name) - 1)
                line = f'[step]{ step_name }:[/step]{ padding }{ line }'
            else:
                line = ' ' * indent_width + line
            lines.append(line)

        return lines
