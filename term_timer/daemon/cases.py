"""The cases a training session goes through."""
from operator import itemgetter
from random import Random
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases import get_collection
from cubing_algs.cases.case import Case
from cubing_algs.parsing import parse_moves

from term_timer.annotations import TrainingCase
from term_timer.daemon.options import TrainingOptions
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.exceptions import EmptyCasePoolError
from term_timer.exceptions import InvalidCaseError
from term_timer.formatter import fsrs_state_label
from term_timer.fsrs.storage import Trainings
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError
from term_timer.stats import Statistics

# Easiest setups of a case, one of them being drawn at each attempt
SETUPS: Final = 5


class CasePool:
    """
    Cases of a step, restricted the way a session was asked to.

    The restrictions reading the training file are made once, when the
    session opens. The one on the state of the cards is made again before
    each attempt, a state changing with the reviews and with the time.
    """

    def __init__(
            self, options: TrainingOptions, trainings: Trainings, rng: Random,
    ) -> None:
        """
        Choose the cases.

        Args:
            options: What was asked.
            trainings: What the training file of the step holds.
            rng: Source of the random choices.

        """
        self.options = options
        self.definition = STEP_CONFIGS[options.step]
        self.trainings = trainings
        self.rng = rng
        self.filters = [name.lower() for name in options.filters]
        self.states = [name.lower() for name in options.states]

        self.total_cases = 0
        self.filtered_cases = 0
        self.cases = self.get_cases()

    @property
    def probabilities(self) -> dict[str, float]:
        """How often each case of the pool comes in a solve."""
        return {tc.case.code: tc.case.probability for tc in self.cases}

    @property
    def as_info(self) -> dict[str, int]:
        """Count the cases, the way ``session.info`` tells them."""
        return {
            'cases': len(self.cases),
            'matching': self.filtered_cases,
            'total': self.total_cases,
        }

    def select_oldest_cases(
            self,
            valid_cases: dict[str, Case],
            count: int,
    ) -> list[str]:
        """
        Select cases by least recent practice date.

        Cases with no training data are prioritized as most urgent.

        Args:
            valid_cases: Dictionary of valid cases for the step
            count: Number of cases to select

        Returns:
            List of case codes sorted by practice urgency

        """
        case_dates: list[tuple[str, int]] = []

        for case_code in valid_cases:
            if case_code in self.trainings.cases:
                case_dates.append(
                    (
                        case_code,
                        self.trainings.cases[case_code].last_date,
                    ),
                )
            else:
                case_dates.append((case_code, 0))

        sorted_cases = sorted(case_dates, key=itemgetter(1))

        return [code for code, _ in sorted_cases[:count]]

    def select_slowest_cases(
            self,
            valid_cases: dict[str, Case],
            count: int,
    ) -> list[str]:
        """
        Select cases with worst average of 12.

        Cases with fewer than 12 attempts are prioritized as needing
        more practice.

        Args:
            valid_cases: Dictionary of valid cases for the step
            count: Number of cases to select

        Returns:
            List of case codes sorted by performance need

        """
        case_ao12s: list[tuple[str, int, bool]] = []

        for case_code in valid_cases:
            if case_code in self.trainings.cases:
                case_training = self.trainings.cases[case_code]
                stats = Statistics(case_training.timings)
                ao12 = stats.ao12
                has_enough = len(case_training.timings) >= 12

                if ao12 == -1:
                    case_ao12s.append((case_code, 999_999_999, False))
                else:
                    case_ao12s.append((case_code, ao12, has_enough))
            else:
                case_ao12s.append((case_code, 999_999_999, False))

        sorted_cases = sorted(
            case_ao12s,
            key=lambda x: (x[2], -x[1]),
        )

        return [code for code, _, _ in sorted_cases[:count]]

    def select_random_cases(
            self,
            valid_cases: dict[str, Case],
            count: int,
    ) -> list[str]:
        """
        Select cases randomly.

        Args:
            valid_cases: Dictionary of valid cases for the step
            count: Number of cases to select

        Returns:
            List of randomly selected case codes

        """
        codes = list(valid_cases.keys())
        self.rng.shuffle(codes)
        return codes[:count]

    def case_state(self, case_code: str) -> str:
        """
        Resolve the FSRS card state of a case, as a lowercased label.

        Args:
            case_code: Code of the case to inspect

        Returns:
            State label of the case, new when it has no card yet

        """
        case_training = self.trainings.cases.get(case_code)

        if case_training is None or case_training.fsrs_card is None:
            return 'new'

        return fsrs_state_label(case_training.fsrs_card)[1]

    def select_state_cases(
            self,
            valid_cases: dict[str, Case],
            case_codes: list[str],
    ) -> list[str]:
        """
        Select cases whose FSRS card sits in one of the wanted states.

        Unknown case codes are kept untouched, so that they are reported
        as unknown rather than as filtered out by their state.

        Args:
            valid_cases: Dictionary of valid cases for the step
            case_codes: Case codes to filter

        Returns:
            List of case codes matching the wanted states

        Raises:
            EmptyCasePoolError: If no case matches the wanted states.

        """
        selected = [
            code for code in case_codes
            if code not in valid_cases
            or self.case_state(code) in self.states
        ]

        if not selected:
            states_label = ' & '.join(self.states)
            error_string = (
                f'No case in state "{ states_label }"'
                f' for { self.definition.label }.'
            )
            raise EmptyCasePoolError(error_string)

        return selected

    def refresh_state_pool(self) -> bool:
        """
        Drop from the pool the cases whose card left the wanted states.

        The state labels are time dependent — a Stable card becomes a
        Review one when its due date passes — so the pool is re-read
        before serving a case rather than after a rating. The current
        pool is filtered, never rebuilt from the collection: a case that
        left never comes back, and the family, oldest and slowest
        restrictions still hold.

        Returns:
            True when the pool still holds at least one case.

        """
        if not self.states:
            return True

        self.cases = [
            tc for tc in self.cases
            if self.case_state(tc.case.code) in self.states
        ]

        return bool(self.cases)

    def filter_valid_cases(
            self,
            valid_cases: dict[str, Case],
    ) -> dict[str, Case]:
        """
        Restrict the valid cases to the wanted families and groups.

        Args:
            valid_cases: Dictionary of valid cases for the step

        Returns:
            Dictionary of the cases matching the wanted filters

        Raises:
            EmptyCasePoolError: If no case matches the wanted filters.

        """
        if not self.filters:
            return valid_cases

        filtered = {
            code: case for code, case in valid_cases.items()
            if (case.family or '').lower() in self.filters
            or any(g.lower() in self.filters for g in (case.groups or []))
        }

        if not filtered:
            filters_label = ' & '.join(self.filters)
            error_string = (
                f'No case matching filter "{ filters_label }"'
                f' for { self.definition.label }.'
            )
            raise EmptyCasePoolError(error_string)

        return filtered

    def select_case_codes(self, valid_cases: dict[str, Case]) -> list[str]:
        """
        Resolve the case codes to train from the selection options.

        The card states restrict the pool the oldest, slowest and random
        selections are drawn from.

        Args:
            valid_cases: Dictionary of valid cases for the step

        Returns:
            List of the case codes to train

        """
        case_codes = list(self.options.cases or valid_cases)

        if self.states:
            case_codes = self.select_state_cases(valid_cases, case_codes)

        pool = {
            code: valid_cases[code]
            for code in case_codes
            if code in valid_cases
        }
        self.filtered_cases = len(pool)

        if self.options.oldest > 0:
            return self.select_oldest_cases(pool, self.options.oldest)

        if self.options.slowest > 0:
            return self.select_slowest_cases(pool, self.options.slowest)

        if self.options.random != 0:
            count = (
                len(pool) if self.options.random == -1
                else self.options.random
            )
            return self.select_random_cases(pool, count)

        return case_codes

    def get_cases(self) -> list[TrainingCase]:
        """
        Build list of trained cases.

        Returns:
            List of validated cases to use in training.

        Raises:
            InvalidCaseError: If selected case is not valid for the step.

        """
        if self.definition.training_case is not None:
            return [self.definition.training_case]

        cases = get_collection(f'{ METHOD }/{ self.options.step }').cases
        valid_cases: dict[str, Case] = {
            v.code: v for v in cases.values()
            if v.setup_algorithms
        }
        self.total_cases = len(valid_cases)

        valid_cases = self.filter_valid_cases(valid_cases)
        case_codes = self.select_case_codes(valid_cases)

        def setup_sorter(algorithm: Algorithm) -> tuple[float, float]:
            ergonomics = algorithm.ergonomics
            return (
                ergonomics.estimated_execution_time,
                -ergonomics.ergonomic_score,
            )

        selected_cases = []
        for case_code in case_codes:
            if case_code not in valid_cases:
                error_string = (
                    f'Invalid case "{ case_code }"'
                    f' for { self.definition.label }: '
                    'Case is unknown.'
                )
                raise InvalidCaseError(error_string)
            valid_case = valid_cases[case_code]

            setups = [
                setup
                for setup in valid_case.setup_algorithms
                if not setup.has_internal_rotations and not setup.has_rotations
            ]

            if not setups:
                error_string = (
                    f'Invalid case "{ case_code }"'
                    f' for { self.definition.label }: '
                    'No available setup algorithm.'
                )
                raise InvalidCaseError(error_string)

            best_setups = sorted(
                setups,
                key=setup_sorter,
                reverse=False,
            )[:SETUPS]

            solution = self.resolve_solution(valid_case)

            selected_cases.append(
                TrainingCase(valid_case, best_setups, solution),
            )

        return selected_cases

    def resolve_solution(self, case: Case) -> Algorithm:
        """
        Resolve the solution to train for a case.

        A user can store a preferred solution per case in the training
        file under the ``solution`` key. When present, it is parsed and
        used as-is, with no verification that it solves the case or that
        it is a valid algorithm; an invalid value is the user's
        responsibility.

        Returns:
            The custom solution when one is defined, otherwise the
            cubing_algs main algorithm of the case.

        """
        case_training = self.trainings.cases.get(case.code)
        if case_training is not None and case_training.solution:
            return parse_moves(
                case_training.solution,
                trust_input=True,
            )

        return case.main_algorithm


def open_pool(
        options: TrainingOptions, trainings: Trainings,
        rng: Random | None = None,
) -> CasePool:
    """
    Choose the cases, the way a client is told when there is none.

    Args:
        options: What was asked.
        trainings: What the training file of the step holds.
        rng: Source of the random choices, the seed asked for otherwise.

    Returns:
        The cases.

    Raises:
        ProtocolError: No case matches, or one cannot be trained.

    """
    try:
        return CasePool(
            options, trainings,
            rng or Random(options.seed or None),  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        )
    except EmptyCasePoolError as error:
        raise ProtocolError(ErrorCode.NOT_FOUND, str(error)) from error
    except InvalidCaseError as error:
        raise ProtocolError(ErrorCode.NOT_ALLOWED, str(error)) from error
