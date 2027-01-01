"""Tests for solve diagnostics grouping."""
import unittest
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import cast

from term_timer.constants import SECOND
from term_timer.doctor import Diagnostic
from term_timer.doctor import DiagnosticCategory
from term_timer.doctor import DiagnosticSeverity
from term_timer.doctor import DoctorFinding
from term_timer.doctor import PairTimes
from term_timer.doctor import aggregate_solve_diagnostics
from term_timer.doctor import check_global_efficiency
from term_timer.doctor import check_global_execution
from term_timer.doctor import check_global_recognition
from term_timer.doctor import check_global_rotation
from term_timer.doctor import check_step_cross
from term_timer.doctor import check_step_f2l
from term_timer.doctor import check_step_oll
from term_timer.doctor import check_step_pll
from term_timer.doctor import find_slow_pairs
from term_timer.doctor import generate_solve_diagnostics
from term_timer.doctor import group_doctor_findings
from term_timer.doctor import group_solve_diagnostics
from term_timer.doctor import modal_diagnostic_severity
from term_timer.doctor import read_pair_times
from term_timer.doctor import typical_expected_value
from term_timer.methods.cfop import CFOPAnalyser
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.methods.annotations import StepSummary


def make_diagnostic(
        location: str,
        impact_seconds: float,
        command: str = '',
        **overrides: object,
) -> Diagnostic:
    """
    Build a minimal diagnostic for grouping and aggregation tests.

    Args:
        location: Where the issue occurs ('global' or step name).
        impact_seconds: Estimated potential time improvement.
        command: Command to practice this issue.
        overrides: Other diagnostic fields to override.

    Returns:
        A diagnostic with the given attributes.

    """
    diagnostic: dict[str, object] = {
        'severity': DiagnosticSeverity.MEDIUM,
        'category': DiagnosticCategory.EXECUTION_SPEED,
        'impact_seconds': impact_seconds,
        'location': location,
        'metric_name': 'tps',
        'actual_value': 1.0,
        'expected_value': 2.0,
        'description': 'Description',
        'recommendation': 'Recommendation',
        'command': command,
    }
    diagnostic.update(overrides)

    return cast('Diagnostic', diagnostic)


class GroupSolveDiagnosticsTestCase(unittest.TestCase):
    """Tests for group_solve_diagnostics."""

    def test_empty_diagnostics(self) -> None:
        """An empty diagnostic list produces no groups."""
        self.assertEqual(group_solve_diagnostics([]), [])

    def test_groups_by_location(self) -> None:
        """Diagnostics sharing a location are merged in a single group."""
        diagnostics = [
            make_diagnostic('global', 2.0),
            make_diagnostic('F2L', 1.5),
            make_diagnostic('global', 0.5),
        ]

        groups = group_solve_diagnostics(diagnostics)

        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]['location'], 'global')
        self.assertEqual(len(groups[0]['diagnostics']), 2)
        self.assertEqual(groups[1]['location'], 'F2L')
        self.assertEqual(len(groups[1]['diagnostics']), 1)

    def test_groups_sorted_by_costliest(self) -> None:
        """A group costs its costliest diagnostic, the others overlap it."""
        diagnostics = [
            make_diagnostic('global', 1.0),
            make_diagnostic('Cross', 0.8),
            make_diagnostic('Cross', 0.7),
        ]

        groups = group_solve_diagnostics(diagnostics)

        self.assertEqual(
            [group['location'] for group in groups],
            ['global', 'Cross'],
        )
        self.assertAlmostEqual(groups[0]['impact_seconds'], 1.0)
        self.assertAlmostEqual(groups[1]['impact_seconds'], 0.8)

    def test_group_command_first_non_empty(self) -> None:
        """The group command is the first non-empty diagnostic command."""
        diagnostics = [
            make_diagnostic('Cross', 1.0),
            make_diagnostic('Cross', 0.5, 'term-timer train -s cross'),
            make_diagnostic('Cross', 0.2, 'term-timer train -s cross-bis'),
        ]

        groups = group_solve_diagnostics(diagnostics)

        self.assertEqual(groups[0]['command'], 'term-timer train -s cross')

    def test_items_order_preserved_within_group(self) -> None:
        """Diagnostics keep their input order inside each group."""
        diagnostics = [
            make_diagnostic('PLL', 0.6),
            make_diagnostic('PLL', 0.3),
            make_diagnostic('PLL', 0.1),
        ]

        groups = group_solve_diagnostics(diagnostics)

        self.assertEqual(
            [
                item['impact_seconds']
                for item in groups[0]['diagnostics']
            ],
            [0.6, 0.3, 0.1],
        )


class ModalDiagnosticSeverityTestCase(unittest.TestCase):
    """Tests for modal_diagnostic_severity."""

    def test_most_frequent_severity_wins(self) -> None:
        """The severity firing most often is the modal one."""
        diagnostics = [
            make_diagnostic('global', 1.0,
                            severity=DiagnosticSeverity.MEDIUM),
            make_diagnostic('global', 1.0,
                            severity=DiagnosticSeverity.MEDIUM),
            make_diagnostic('global', 1.0,
                            severity=DiagnosticSeverity.CRITICAL),
        ]

        self.assertEqual(
            modal_diagnostic_severity(diagnostics),
            DiagnosticSeverity.MEDIUM,
        )

    def test_ties_resolved_by_most_severe(self) -> None:
        """On a frequency tie the most severe level wins."""
        diagnostics = [
            make_diagnostic('global', 1.0,
                            severity=DiagnosticSeverity.MEDIUM),
            make_diagnostic('global', 1.0,
                            severity=DiagnosticSeverity.HIGH),
        ]

        self.assertEqual(
            modal_diagnostic_severity(diagnostics),
            DiagnosticSeverity.HIGH,
        )


class TypicalExpectedValueTestCase(unittest.TestCase):
    """Tests for typical_expected_value."""

    def test_scalar_values_median(self) -> None:
        """Scalar expected values reduce to their median."""
        self.assertEqual(typical_expected_value([2.5, 2.5, 3.0]), 2.5)

    def test_range_values_median_by_bound(self) -> None:
        """Range expected values are medianed bound by bound."""
        self.assertEqual(
            typical_expected_value([(6.0, 8.0), (10.0, 12.0), (7.0, 9.0)]),
            (7.0, 9.0),
        )


class AggregateSolveDiagnosticsTestCase(unittest.TestCase):
    """Tests for aggregate_solve_diagnostics."""

    def test_empty_window(self) -> None:
        """An empty window produces no findings."""
        self.assertEqual(aggregate_solve_diagnostics([]), [])

    def test_single_solve_single_finding(self) -> None:
        """A lone diagnostic maps to one full-frequency finding."""
        diagnostic = make_diagnostic(
            'global', 2.0, 'term-timer train -s ll',
            actual_value=1.2,
        )

        findings = aggregate_solve_diagnostics([[diagnostic]])

        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding['location'], 'global')
        self.assertEqual(
            finding['category'], DiagnosticCategory.EXECUTION_SPEED,
        )
        self.assertEqual(finding['metric_name'], 'tps')
        self.assertEqual(finding['severity'], DiagnosticSeverity.MEDIUM)
        self.assertEqual(finding['count'], 1)
        self.assertEqual(finding['frequency'], 1.0)
        self.assertAlmostEqual(finding['impact_per_solve'], 2.0)
        self.assertEqual(finding['typical_value'], 1.2)
        self.assertEqual(finding['expected_value'], 2.0)
        self.assertEqual(finding['recommendation'], 'Recommendation')
        self.assertEqual(finding['command'], 'term-timer train -s ll')

    def test_frequency_counts_affected_solves(self) -> None:
        """Solves without the diagnostic dilute frequency and impact."""
        findings = aggregate_solve_diagnostics([
            [make_diagnostic('global', 3.0)],
            [],
            [],
        ])

        finding = findings[0]
        self.assertEqual(finding['count'], 1)
        self.assertAlmostEqual(finding['frequency'], 1 / 3)
        self.assertAlmostEqual(finding['impact_per_solve'], 1.0)

    def test_deviation_counts_every_solve(self) -> None:
        """A solve without the diagnostic costs nothing, and varies."""
        for costs, expected in (
                ((2.0,), 0.0),
                ((2.0, 2.0), 0.0),
                ((3.0, 0.0, 0.0), 3 ** 0.5),
        ):
            with self.subTest(costs):
                findings = aggregate_solve_diagnostics([
                    [make_diagnostic('global', cost)] if cost else []
                    for cost in costs
                ])
                self.assertAlmostEqual(
                    findings[0]['impact_deviation'], expected,
                )

    def test_breakdown_of_the_window(self) -> None:
        """The advice is the one of the step losing the most in all."""
        def pauses(severity: DiagnosticSeverity, **steps: float) -> Diagnostic:
            return make_diagnostic(
                'global', 1.0, 'term-timer train -s cross',
                category=DiagnosticCategory.EXECUTION_PAUSES,
                severity=severity, breakdown=steps,
            )

        # The cross comes first in two solves, the pairs in the window
        finding, = aggregate_solve_diagnostics([
            [pauses(DiagnosticSeverity.HIGH, Cross=1.0, F2L=0.5)],
            [pauses(DiagnosticSeverity.HIGH, Cross=1.0, F2L=0.5)],
            [pauses(DiagnosticSeverity.CRITICAL, F2L=5.0)],
            [],
        ])

        self.assertEqual(finding['breakdown'], {'F2L': 1.5, 'Cross': 0.5})
        self.assertEqual(list(finding['breakdown']), ['F2L', 'Cross'])
        self.assertEqual(finding['command'], 'term-timer train -s f2l')
        self.assertIn('next pair', finding['recommendation'])

    def test_location_and_category_split_findings(self) -> None:
        """Distinct locations or categories produce distinct findings."""
        findings = aggregate_solve_diagnostics([
            [
                make_diagnostic(
                    'global', 1.0,
                    category=DiagnosticCategory.EXECUTION_SPEED,
                ),
                make_diagnostic(
                    'global', 1.0,
                    category=DiagnosticCategory.EXECUTION_PAUSES,
                ),
                make_diagnostic(
                    'OLL', 1.0,
                    category=DiagnosticCategory.EXECUTION_FLUENCY,
                ),
            ],
        ])

        self.assertEqual(len(findings), 3)
        self.assertEqual(
            {
                (finding['location'], finding['category'])
                for finding in findings
            },
            {
                ('global', DiagnosticCategory.EXECUTION_SPEED),
                ('global', DiagnosticCategory.EXECUTION_PAUSES),
                ('OLL', DiagnosticCategory.EXECUTION_FLUENCY),
            },
        )

    def test_findings_sorted_by_impact_per_solve(self) -> None:
        """Findings are ranked by expected gain per solve, not frequency."""
        rare_but_heavy = [
            [make_diagnostic(
                'Cross', 4.0,
                category=DiagnosticCategory.PLANNING_CROSS,
            )],
            [make_diagnostic('global', 0.5)],
            [make_diagnostic('global', 0.5)],
            [make_diagnostic('global', 0.5)],
        ]

        findings = aggregate_solve_diagnostics(rare_but_heavy)

        self.assertEqual(
            [finding['location'] for finding in findings],
            ['Cross', 'global'],
        )
        self.assertAlmostEqual(findings[0]['impact_per_solve'], 1.0)
        self.assertAlmostEqual(findings[1]['impact_per_solve'], 0.375)
        self.assertAlmostEqual(findings[1]['frequency'], 0.75)

    def test_typical_value_is_median(self) -> None:
        """The typical value is the median of measured values."""
        findings = aggregate_solve_diagnostics([
            [make_diagnostic('global', 1.0, actual_value=1.0)],
            [make_diagnostic('global', 1.0, actual_value=1.4)],
            [make_diagnostic('global', 1.0, actual_value=9.9)],
        ])

        self.assertEqual(findings[0]['typical_value'], 1.4)

    def test_recommendation_follows_modal_severity(self) -> None:
        """The recommendation comes from the modal severity tier."""
        findings = aggregate_solve_diagnostics([
            [make_diagnostic(
                'global', 1.0,
                severity=DiagnosticSeverity.CRITICAL,
                recommendation='Critical advice',
            )],
            [make_diagnostic(
                'global', 1.0,
                severity=DiagnosticSeverity.MEDIUM,
                recommendation='Medium advice',
            )],
            [make_diagnostic(
                'global', 1.0,
                severity=DiagnosticSeverity.MEDIUM,
                recommendation='Medium advice',
            )],
        ])

        self.assertEqual(findings[0]['severity'], DiagnosticSeverity.MEDIUM)
        self.assertEqual(findings[0]['recommendation'], 'Medium advice')

    def command_of(
            self, *costs: tuple[str, float], fixed: bool = False,
    ) -> str:
        """
        Aggregate one OLL a solve.

        Args:
            costs: The case of each solve, and what it costs.
            fixed: Every solve is on the same scramble.

        Returns:
            The command of the only finding.

        """
        findings = aggregate_solve_diagnostics(
            [
                [make_diagnostic(
                    'OLL', cost,
                    f'term-timer train -s oll -c "{ case }"' if case else '',
                )]
                for case, cost in costs
            ],
            fixed_scramble=fixed,
        )
        self.assertEqual(len(findings), 1)

        return findings[0]['command']

    def test_recommendation_of_the_case_named(self) -> None:
        """The advice is about the case to train, not about another one."""
        def algorithm(case: str, cost: float, advice: str) -> Diagnostic:
            return make_diagnostic(
                'OLL', cost, f'term-timer train -s oll -c "{ case }"',
                recommendation=advice,
            )

        finding, = aggregate_solve_diagnostics([
            *[[algorithm('05', 2.0, 'Change it')]] * 3,
            *[[algorithm('51', 1.0, 'Check it')]] * 4,
        ])

        self.assertIn('"05"', finding['command'])
        self.assertEqual(finding['recommendation'], 'Change it')

    def test_command_is_the_costliest(self) -> None:
        """As many times each, the case costing the most is to train."""
        self.assertEqual(
            self.command_of(
                *[('05', 2.3 / 3)] * 3, *[('51', 5.7 / 3)] * 3,
            ),
            'term-timer train -s oll -c "51"',
        )

    def test_command_of_a_rare_case(self) -> None:
        """A case not seen enough is not named, however much it costs."""
        for costs, expected in (
                ([('05', 9.0)] * 2, 'term-timer train -s oll'),
                (
                    [*[('05', 9.0)] * 2, *[('51', 1.0)] * 3],
                    'term-timer train -s oll -c "51"',
                ),
                ([('05', 9.0), ('', 1.0)], 'term-timer train -s oll'),
                ([('', 9.0), *[('51', 1.0)] * 3],
                 'term-timer train -s oll -c "51"'),
                ([('', 9.0)] * 3, ''),
        ):
            with self.subTest(costs):
                self.assertEqual(self.command_of(*costs), expected)

    def test_command_of_a_fixed_scramble(self) -> None:
        """The case of a fixed scramble is named from the first attempt."""
        self.assertEqual(
            self.command_of(('05', 1.0), ('51', 2.0), fixed=True),
            'term-timer train -s oll -c "51"',
        )

    def test_expected_value_range_median(self) -> None:
        """Range expected values stay ranges in the finding."""
        findings = aggregate_solve_diagnostics([
            [make_diagnostic('OLL', 1.0, expected_value=(6.0, 10.0))],
            [make_diagnostic('OLL', 1.0, expected_value=(8.0, 12.0))],
        ])

        self.assertEqual(findings[0]['expected_value'], (7.0, 11.0))


def make_pairs(
        count: int, *extras: float, phase: str = 'recognition',
) -> list[list[PairTimes]]:
    """
    Make solves whose pairs take a second, and more for some.

    Returns:
        The pairs of each solve, a slow solve following a fast one.

    """
    other = 'execution' if phase == 'recognition' else 'recognition'

    return [
        [
            cast('PairTimes', {
                # Each pair has its turn to be slower by chance
                phase: 1.0 + extra + speed + 0.4 * (rank == number % 4),
                other: 1.0 + speed,
            })
            for rank, extra in enumerate(extras)
        ]
        for number in range(count)
        for speed in [number % 2]
    ]


class SlowPairsTestCase(unittest.TestCase):
    """The pairs of the F2L standing out from the others."""

    def test_pair_standing_out(self) -> None:
        """A pair slower in every solve is found, with what is slow."""
        for phase in ('recognition', 'execution'):
            with self.subTest(phase):
                slow, = find_slow_pairs(
                    make_pairs(20, 0.0, 0.5, 0.0, 0.0, phase=phase),
                )
                self.assertEqual((slow['pair'], slow['phase']), (2, phase))
                self.assertAlmostEqual(slow['gap'], 0.5)

    def test_slowest_first(self) -> None:
        """Two pairs may stand out."""
        self.assertEqual(
            [
                item['pair'] for item in
                find_slow_pairs(make_pairs(20, 0.9, 1.2, 0.0, 0.0))
            ],
            [2, 1],
        )

    def test_nothing_to_tell(self) -> None:
        """A gap within the noise is not told, nor one on a few solves."""
        for solves in (
                [],
                make_pairs(20, 0.0, 0.0, 0.0, 0.0),
                make_pairs(20, 0.0, 0.05, 0.0, 0.0),
                make_pairs(9, 0.0, 0.9, 0.0, 0.0),
                # Pairs solved together leave nothing to compare
                [*make_pairs(9, 0.0, 0.9, 0.0, 0.0), *[[]] * 20],
        ):
            with self.subTest(len(solves)):
                self.assertEqual(find_slow_pairs(solves), [])

    def test_read_pair_times(self) -> None:
        """The pairs are read in seconds when the four are apart."""
        pairs = [
            {
                'type': 'substep', 'name': f'F2L { rank }',
                'recognition': rank * SECOND, 'execution': 2 * SECOND,
            }
            for rank in range(1, 5)
        ]
        whole = {
            'type': 'virtual', 'name': 'F2L',
            'recognition': SECOND, 'execution': SECOND,
        }
        for steps, expected in (
                ([whole, *pairs], [1.0, 2.0, 3.0, 4.0]),
                ([whole, *pairs[1:]], []),
        ):
            with self.subTest(len(steps)):
                times = read_pair_times(make_figures(
                    method_applied=SimpleNamespace(summary=steps),
                ))
                self.assertEqual(
                    [pair['recognition'] for pair in times], expected,
                )
        self.assertEqual(
            read_pair_times(make_figures(method_applied=None)), [],
        )


def make_findings() -> list[DoctorFinding]:
    """
    Build findings on two locations for grouping tests.

    Returns:
        Findings sorted by impact per solve.

    """
    return aggregate_solve_diagnostics([
        [
            make_diagnostic(
                'Cross', 2.0, 'term-timer train -s cross',
                category=DiagnosticCategory.PLANNING_CROSS,
            ),
            make_diagnostic(
                'Cross', 1.0,
                category=DiagnosticCategory.EXECUTION_FLUENCY,
            ),
            make_diagnostic('global', 2.5),
        ],
    ])


class GroupDoctorFindingsTestCase(unittest.TestCase):
    """Tests for group_doctor_findings."""

    def test_empty_findings(self) -> None:
        """An empty finding list produces no groups."""
        self.assertEqual(group_doctor_findings([]), [])

    def test_groups_by_location_sorted_by_impact(self) -> None:
        """Findings sharing a location merge, groups rank by impact."""
        groups = group_doctor_findings(make_findings())

        self.assertEqual(
            [group['location'] for group in groups],
            ['global', 'Cross'],
        )
        self.assertAlmostEqual(groups[0]['impact_per_solve'], 2.5)
        self.assertAlmostEqual(groups[1]['impact_per_solve'], 2.0)
        self.assertEqual(len(groups[1]['findings']), 2)

    def test_group_command_first_non_empty(self) -> None:
        """The group command is the first non-empty finding command."""
        groups = group_doctor_findings(make_findings())

        self.assertEqual(groups[1]['command'], 'term-timer train -s cross')


class GenerateSolveDiagnosticsMethodsTestCase(unittest.TestCase):
    """Diagnostics generation works across every analysis method."""

    scramble = "U B' U B2 D' R2 D' L2 R2 U F2 U B2 F' D2 U' R' F L' F"
    solution = """
    L'@0 R'@592 B'@842 F'@2293 U@3296 L'@3453 U'@3940 R'@4987 D@5182 R@5512
    D'@5826 R@6402 D@6710 R'@6885 D@7928 D@9204 D@9466 L'@10165 D'@10527
    L@10646 D'@11992 F'@13047 D'@13160 F@13301 D'@13484 R'@14014 D@14106
    R@14263 D@15942 F@17037 L@17216 D@17331 L'@17398 D'@17490 F'@17810
    D@18454 D@18857 L@19121 D'@19227 D'@19447 L'@19584 D'@19737 L@19829
    D'@19956 L'@20081 L@22766 R'@22768 R'@23038 L@23040 U@23413 R'@24270
    L@24278 R'@24538 L@24544 D@24848 D@25128 L@25858 R'@25860 L@26116
    R'@26118 U@26370 L@26756 R'@26758 L@26996 R'@26996
    """

    def make_solve(self, method_name: str) -> Solve:
        """
        Build a fully reconstructed solve analysed with the given method.

        Returns:
            A Solve with method_applied populated for diagnostics.

        """
        solve = Solve(
            1715018355,
            26996000000,
            self.scramble,
            moves=self.solution,
        )
        solve.method_name = method_name
        solve.orientation = 'RU'
        return solve

    def test_diagnostics_for_every_method(self) -> None:
        """generate_solve_diagnostics never raises whatever the method is."""
        for method_name in ('raw', 'lbl', 'cfop', 'cf4op'):
            with self.subTest(method=method_name):
                solve = self.make_solve(method_name)
                diagnostics = generate_solve_diagnostics(solve)
                self.assertIsInstance(diagnostics, list)


def make_step(name: str, **fields: object) -> 'StepSummary':
    """
    Build the summary of a step nothing can be said about.

    Returns:
        The step, with the given fields.

    """
    step: dict[str, object] = {
        'type': 'step', 'name': name, 'case': '', 'moves': [],
        'moves_prettified': make_moves(0),
        'total': 2 * SECOND, 'execution': SECOND, 'total_percent': 0.0,
        'step_recognition_percent': 0.0, 'aufs': [0, 0],
    }
    return cast('StepSummary', step | fields)


def make_moves(htm: int) -> SimpleNamespace:
    """
    Build the moves of a step, of which only the count is read.

    Returns:
        The moves.

    """
    return SimpleNamespace(metrics=SimpleNamespace(htm=htm))


def make_figures(**fields: object) -> Solve:
    """
    Build a solve out of the figures the checks read.

    Returns:
        A solve nothing can be said about, but for the given fields.

    """
    figures: dict[str, object] = {
        'time': 20 * SECOND, 'move_speed': SECOND / 5,
        'step_missed_moves': 0, 'transition_missed_moves': 0,
        'rotations': 0, 'aufs': 0, 'tps': 5.0, 'recorded_count': 60,
        'fluency': 100, 'execution_time': 10 * SECOND,
        'execution_pauses': 4, 'execution_pause_time': 0.0,
        'step_pause_times': {},
        'recognition_percent': 0.0, 'recognition_pause_time': 5 * SECOND,
        'compute_fluency': lambda _: 100,
        'method_applied': SimpleNamespace(
            norms=CFOPAnalyser.norms, summary=[],
        ),
    }
    return cast('Solve', SimpleNamespace(**(figures | fields)))


class ThresholdsTestCase(unittest.TestCase):
    """
    The severity and the cost given on each side of every threshold.

    The figures are spelled, never read from the constants: changing one
    of those has to be seen here.
    """

    def assert_found(
            self, diagnostics: list[Diagnostic],
            *expected: tuple[DiagnosticSeverity, float],
    ) -> None:
        """Check the severity and the cost of every diagnostic."""
        self.assertEqual(
            [diagnostic['severity'] for diagnostic in diagnostics],
            [severity for severity, _ in expected],
        )
        for diagnostic, (_, impact) in zip(
                diagnostics, expected, strict=True,
        ):
            self.assertAlmostEqual(diagnostic['impact_seconds'], impact)

    def test_pauses(self) -> None:
        """
        Pauses are told past 15% of the solve, and critical past 20%.

        They cost what exceeds the 10% to reach, 2 seconds here.
        """
        for seconds, *expected in (
                (3.0,),
                (3.01, (DiagnosticSeverity.HIGH, 1.01)),
                (4.0, (DiagnosticSeverity.HIGH, 2.0)),
                (4.01, (DiagnosticSeverity.CRITICAL, 2.01)),
        ):
            with self.subTest(seconds):
                self.assert_found(
                    check_global_execution(
                        make_figures(execution_pause_time=seconds * SECOND),
                    ),
                    *expected,
                )

    def test_fluency(self) -> None:
        """
        The rhythm is uneven under 60%, and highly so under 55%.

        At 0 there was none to measure, as in two moves.
        """
        for fluency, *expected in (
                (0,),
                (60,),
                (59, (DiagnosticSeverity.MEDIUM, 0.025)),
                (55, (DiagnosticSeverity.MEDIUM, 0.125)),
                (54, (DiagnosticSeverity.HIGH, 0.15)),
        ):
            with self.subTest(fluency):
                self.assert_found(
                    check_global_execution(make_figures(fluency=fluency)),
                    *expected,
                )

    def test_aufs(self) -> None:
        """The AUFs of a solve cost past 6, those of a PLL past 4."""
        for aufs, *expected in (
                (6,),
                (7, (DiagnosticSeverity.MEDIUM, 0.2)),
        ):
            with self.subTest(aufs):
                self.assert_found(
                    check_global_rotation(make_figures(aufs=aufs)),
                    *expected,
                )
        for post, *expected in (
                (2,),
                (3, (DiagnosticSeverity.MEDIUM, 0.2)),
        ):
            with self.subTest(post=post):
                self.assert_found(
                    check_step_pll(make_figures(), make_step(
                        'PLL', case='Ua', aufs=[2, post],
                    )),
                    *expected,
                )

    def test_algorithms(self) -> None:
        """A case is long past a third more than its best, and its AUF."""
        for name, case, check, limit, best in (
                ('OLL', '27', check_step_oll, 11, 7),
                ('PLL', 'Ua', check_step_pll, 13, 9),
        ):
            for htm, *expected in (
                    (limit,),
                    (limit + 1, (
                        DiagnosticSeverity.MEDIUM,
                        (limit + 1 - best - 2) * 0.2,
                    )),
            ):
                with self.subTest(name, htm=htm):
                    self.assert_found(
                        check(make_figures(), make_step(
                            name, case=case, moves_prettified=make_moves(htm),
                        )),
                        *expected,
                    )


class ChecksTestCase(unittest.TestCase):
    """What each check says around its thresholds."""

    def severities(
            self, diagnostics: list[Diagnostic], category: DiagnosticCategory,
    ) -> list[DiagnosticSeverity]:
        """
        Give the severities found, all being of one category.

        Returns:
            The severities.

        """
        for diagnostic in diagnostics:
            self.assertEqual(diagnostic['category'], category)
            self.assertGreater(diagnostic['impact_seconds'], 0)
        return [diagnostic['severity'] for diagnostic in diagnostics]

    def test_rotations(self) -> None:
        """Rotations are too many past 4, and far too many past 8."""
        for rotations, expected in (
                (4, []),
                (5, [DiagnosticSeverity.MEDIUM]),
                (9, [DiagnosticSeverity.HIGH]),
        ):
            with self.subTest(rotations):
                self.assertEqual(
                    self.severities(
                        check_global_rotation(
                            make_figures(rotations=rotations),
                        ),
                        DiagnosticCategory.ROTATIONS_EXCESSIVE,
                    ),
                    expected,
                )

    def test_pauses_by_step(self) -> None:
        """What to do of the pauses depends on the step losing the most."""
        for lost, steps, command in (
                (
                    {'Cross': 1.5, 'F2L 1': 1.0, 'F2L 2+3': 1.0, 'OLL': 0.0},
                    ['F2L', 'Cross'], 'term-timer train -s f2l',
                ),
                (
                    {'XCross': 2.0, 'F2L 2': 1.0, 'PLL': 0.5},
                    ['Cross', 'F2L', 'PLL'], 'term-timer train -s cross',
                ),
                ({'OLL': 3.5}, ['OLL'], 'term-timer train -s oll'),
                ({'PLL': 3.5}, ['PLL'], 'term-timer train -s pll'),
                # The steps of another method have no trainer
                ({'SL': 2.0, 'FL': 1.5}, ['SL', 'FL'], ''),
        ):
            with self.subTest(steps):
                found, = check_global_execution(make_figures(
                    execution_pause_time=3.5 * SECOND,
                    step_pause_times={
                        name: seconds * SECOND
                        for name, seconds in lost.items()
                    },
                ))
                self.assertEqual(list(found['breakdown']), steps)
                self.assertAlmostEqual(
                    sum(found['breakdown'].values()), sum(lost.values()),
                )
                self.assertEqual(found['command'], command)
                self.assertIn(
                    f'above all in { steps[0] }', found['description'],
                )

    def test_aufs(self) -> None:
        """The AUFs are too many past 6."""
        for aufs, expected in ((6, []), (7, [DiagnosticSeverity.MEDIUM])):
            with self.subTest(aufs):
                self.assertEqual(
                    self.severities(
                        check_global_rotation(make_figures(aufs=aufs)),
                        DiagnosticCategory.AUFS_EXCESSIVE,
                    ),
                    expected,
                )

    def test_transitions(self) -> None:
        """The moves lost between the steps are too many past 5."""
        for missed, expected in ((5, []), (6, [DiagnosticSeverity.HIGH])):
            with self.subTest(missed):
                found = self.severities(
                    check_global_efficiency(
                        make_figures(transition_missed_moves=missed),
                    ),
                    DiagnosticCategory.EFFICIENCY_TRANSITIONS,
                )
                self.assertEqual(
                    [severity for severity in found
                     if severity == DiagnosticSeverity.HIGH],
                    expected,
                )

    def test_recognition(self) -> None:
        """The recognition is slow past 25%, and critical past 40%."""
        for percent, expected in (
                (25.0, []),
                (26.0, [DiagnosticSeverity.HIGH]),
                (41.0, [DiagnosticSeverity.CRITICAL]),
        ):
            with self.subTest(percent):
                self.assertEqual(
                    self.severities(
                        check_global_recognition(
                            make_figures(recognition_percent=percent),
                        ),
                        DiagnosticCategory.RECOGNITION_SLOW,
                    ),
                    expected,
                )

    def test_recognition_without_a_norm(self) -> None:
        """A method saying nothing of the recognition is not judged."""
        method = SimpleNamespace(norms={}, summary=[])

        self.assertEqual(
            check_global_recognition(
                make_figures(recognition_percent=90, method_applied=method),
            ),
            [],
        )

    def test_cross_moves(self) -> None:
        """A cross is long past 8 moves, and too long past 10."""
        for htm, expected in (
                (8, []),
                (9, [DiagnosticSeverity.MEDIUM]),
                (11, [DiagnosticSeverity.HIGH]),
        ):
            with self.subTest(htm):
                step = make_step('Cross', moves_prettified=make_moves(htm))
                self.assertEqual(
                    self.severities(
                        check_step_cross(make_figures(), step),
                        DiagnosticCategory.PLANNING_CROSS,
                    ),
                    expected,
                )

    def test_extended_cross(self) -> None:
        """A cross taking a pair along has the moves of both."""
        step = make_step('XCross', moves_prettified=make_moves(11))

        self.assertEqual(check_step_cross(make_figures(), step), [])

    def test_last_layer_recognition(self) -> None:
        """A PLL read for too long is told, with the case to train."""
        found = check_step_pll(
            make_figures(),
            make_step('PLL', case='Ua', step_recognition_percent=11.0),
        )

        self.assertEqual(
            self.severities(found, DiagnosticCategory.RECOGNITION_SLOW),
            [DiagnosticSeverity.HIGH],
        )
        self.assertEqual(
            found[0]['command'], 'term-timer train -s pll -c "Ua"',
        )

    def test_last_layer_moves(self) -> None:
        """A case done in twice its moves is told."""
        for name, case, check in (
                ('OLL', '27', check_step_oll), ('PLL', 'Ua', check_step_pll),
        ):
            with self.subTest(name):
                step = make_step(
                    name, case=case, moves_prettified=make_moves(30),
                )
                self.assertEqual(
                    self.severities(
                        check(make_figures(), step),
                        DiagnosticCategory.EFFICIENCY_ALGORITHMS,
                    ),
                    [DiagnosticSeverity.MEDIUM],
                )

    def test_moves_of_the_main_algorithm(self) -> None:
        """
        The algorithm is to change when it is long without a mistake.

        The main one of OLL 05 has 13 moves and the best 7, the one of PLL T
        14 and 10. An AUF may be added.
        """
        for name, case, check, cleans, others in (
                ('OLL', '05', check_step_oll, (13, 15), (12, 16)),
                ('PLL', 'T', check_step_pll, (16,), (17,)),
        ):
            for htm in cleans + others:
                with self.subTest(name, htm=htm):
                    found, = check(make_figures(), make_step(
                        name, case=case, moves_prettified=make_moves(htm),
                    ))
                    self.assertEqual(
                        'main algorithm' in found['recommendation'],
                        htm in cleans,
                    )
                    self.assertEqual(
                        'reconstruction' in found['recommendation'],
                        htm in others,
                    )

    def test_advice_without_the_case(self) -> None:
        """No advice points at a case the command may not name."""
        for name, case, check in (
                ('OLL', '27', check_step_oll), ('PLL', 'Ua', check_step_pll),
        ):
            with self.subTest(name):
                found, = check(make_figures(), make_step(
                    name, case=case, total_percent=50.0,
                ))
                self.assertNotIn('this case', found['recommendation'])

    def test_last_layer_unknown_case(self) -> None:
        """The moves of a case nobody recognised are not judged."""
        for name, check in (('OLL', check_step_oll), ('PLL', check_step_pll)):
            with self.subTest(name):
                step = make_step(name, moves_prettified=make_moves(30))
                self.assertEqual(check(make_figures(), step), [])

    def test_last_layer_aufs(self) -> None:
        """Both AUFs of a PLL count together."""
        step = make_step('PLL', case='Ua', aufs=[2, 3])

        self.assertEqual(
            self.severities(
                check_step_pll(make_figures(), step),
                DiagnosticCategory.AUFS_EXCESSIVE,
            ),
            [DiagnosticSeverity.MEDIUM],
        )

    def test_skipped(self) -> None:
        """A step nobody had to do is not judged."""
        for name, check in (
                ('Cross', check_step_cross),
                ('OLL', check_step_oll),
                ('PLL', check_step_pll),
        ):
            with self.subTest(name):
                step = make_step(
                    name, type='skipped', total_percent=90.0,
                    moves_prettified=make_moves(30),
                )
                self.assertEqual(check(make_figures(), step), [])

    def test_without_a_method(self) -> None:
        """A solve nobody analysed is not judged."""
        solve = make_figures(method_applied=None, recognition_percent=90.0)
        step = make_step('PLL', total_percent=90.0)

        self.assertEqual(check_global_recognition(solve), [])
        for check in (
                check_step_cross, check_step_f2l,
                check_step_oll, check_step_pll,
        ):
            with self.subTest(check.__name__):
                self.assertEqual(check(solve, step), [])
