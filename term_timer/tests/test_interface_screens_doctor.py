"""Tests for the screen of the doctor, and for its command."""
import re
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import patch

from term_timer.annotations import DoctorReport
from term_timer.client.consultation import ConsultationError
from term_timer.doctor import DiagnosticCategory
from term_timer.doctor import DiagnosticSeverity
from term_timer.doctor import DoctorFinding
from term_timer.interface.screens.doctor import DoctorView
from term_timer.interface.screens.doctor import draw_doctor
from term_timer.interface.screens.doctor import plain_doctor
from term_timer.interface.training import review_note
from term_timer.tests.consultation import DirectConsultation
from term_timer.tests.test_interface_doctor import make_finding
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import LONG_NAME
from term_timer.tests.test_interface_screens import THEMES
from term_timer.tests.test_interface_screens import CommandTestCase
from term_timer.tests.test_interface_screens import ScreenTestCase

RECOGNITION: Final = make_finding(
    location='PLL',
    category=DiagnosticCategory.RECOGNITION_SLOW,
    severity=DiagnosticSeverity.HIGH,
    metric_name='step_recognition_percent',
    typical_value=31.5, expected_value=(5.0, 10.0),
    frequency=1.0, impact_per_solve=1.5,
    recommendation='Read the PLL [early].',
    command='term-timer train -s pll -c "Ua"',
)

SPEED: Final = make_finding(
    category=DiagnosticCategory.EXECUTION_SPEED,
    severity=DiagnosticSeverity.MEDIUM,
    metric_name='tps', typical_value=2.1, expected_value=2.5,
    frequency=0.24, impact_per_solve=1.0,
)

RHYTHM: Final = make_finding(
    category=DiagnosticCategory.EXECUTION_FLUENCY,
    severity=DiagnosticSeverity.LOW,
    metric_name='fluency', typical_value=55.0, expected_value=(61.5, 100.0),
    frequency=0.1, impact_per_solve=0.5,
)

WASTED: Final = make_finding(
    category=DiagnosticCategory.EFFICIENCY_TRANSITIONS,
    severity=DiagnosticSeverity.HIGH,
    metric_name='transition_missed_moves', typical_value=6.0,
    expected_value=0.0, frequency=0.02, impact_per_solve=0.4,
    recommendation='Nobody reads the fourth advice.',
)

PAUSES: Final = make_finding(
    breakdown={'F2L': 1.08, 'Cross': 1.02, 'OLL': 0.54, 'PLL': 0.36},
    command='term-timer train -s f2l',
)

# The costliest first, as the doctor gives them
FINDINGS: Final = [PAUSES, RECOGNITION, SPEED, RHYTHM, WASTED]


def make_report(*findings: DoctorFinding, total: int = 50) -> DoctorReport:
    """
    Make the report of a window of solves.

    Returns:
        The report.

    """
    return {'total': total, 'findings': list(findings), 'pairs': []}


def costing(finding: DoctorFinding, seconds: float) -> DoctorFinding:
    """
    Change what a finding costs.

    Returns:
        Another finding.

    """
    return {**finding, 'impact_per_solve': seconds}


# Pauses got worse, the speed better, the rhythm is the same, the wasted
# moves are new, and something else is over
PREVIOUS: Final = make_report(
    make_finding(impact_per_solve=2.0),
    costing(RECOGNITION, 1.5), costing(SPEED, 2.0), costing(RHYTHM, 0.51),
    {**RECOGNITION, 'location': 'OLL'},
    make_finding(category=DiagnosticCategory.TIMING_DISTRIBUTION),
)


def squeeze(text: str) -> str:
    """
    Forget the frames and the folds.

    Returns:
        The words, a space apart.

    """
    return ' '.join(re.sub(r'[│─╭╮╰╯]', ' ', text).split())


class TestDoctorScreen(ScreenTestCase):
    """The findings, and what to start with."""

    def draw(self, view: DoctorView) -> tuple[dict[int, str], list[str]]:
        """
        Draw a diagnosis everywhere.

        Returns:
            The drawings by width, and the plain text.

        """
        drawings = self.draw_all(
            lambda theme, width: draw_doctor(view, theme, width),
        )
        lines = plain_doctor('doctor', view)
        self.assertNotRegex('\n'.join(lines), DRAWN)

        return drawings, lines

    def test_trend(self) -> None:
        """Every figure is told at every width, and compared."""
        drawings, lines = self.draw(DoctorView(
            make_report(*FINDINGS), 3, 'last 50 solves',
            f'session { LONG_NAME }', PREVIOUS,
        ))
        for width, drawing in drawings.items():
            text = squeeze(drawing)
            for word in (
                    'Doctor 3x3x3', 'last 50 solves',
                    'Global 3.00s/solve', 'PLL 1.50s/solve',
                    '■■■■ critical Pauses', '■■■□ high Recognition',
                    '■■□□ medium Turning speed', '■□□□ low Turning rhythm',
                    '20.0%', '31.5%', '2.10 TPS', '55%', '6 QTM',
                    '3.00s', '1.50s', '1.00s', '0.50s', '0.40s',
                    '50%', '100%', '24%', '10%', '2%',
                    '▲ +1.00', '▼ -1.00', '=', 'new', '✦ Resolved',
            ):
                self.assertIn(word, text, width)
            # Side by side, the two frames mix their lines
            if width < 120:
                for word in (
                        '1 Pauses in Global', '2 Recognition in PLL',
                        '3 Turning speed in Global',
                        LONG_NAME, 'Recognition (OLL) · Time share (Global)',
                        'F2L 36% · Cross 34% · OLL 18% · PLL 12%',
                        'Practice slow solves.', 'Read the PLL [early].',
                        'cost per solve · share of solves · trend',
                ):
                    self.assertIn(word, text, width)
                self.assertEqual(
                    text.count('→ term-timer train -s pll -c "Ua"'), 2, width,
                )
            self.assertNotIn('Nobody reads', text)
            # A line a finding as soon as they all hold on one
            rows = [
                line for line in drawing.splitlines() if '■■■■' in line
            ]
            self.assertEqual(
                bool(re.search(r'20\.0% +norm 10%', rows[0])), width >= 84,
            )
            self.assertEqual('norm 10%) · on' in text, width < 84)
            self.assertEqual(
                bool(re.search(r'Doctor .*Focus', drawing)), width >= 120,
            )

        # Their columns are those of every table
        self.assertEqual([re.sub(r'(?<=\S) +', ' ', line) for line in lines], [
            f'# doctor, 3x3x3, session { LONG_NAME }, last 50 solves',
            'Place Severity Finding Typical Norm Cost Solves Trend',
            'Global critical Pauses 20.0% 10% 3.00s 50% +1.00s',
            'Global medium Turning speed 2.10 TPS 2.5 1.00s 24% -1.00s',
            'Global low Turning rhythm 55% 61.5% 0.50s 10% =',
            'Global high Wasted moves in transitions 6 QTM - 0.40s 2% new',
            'PLL high Recognition 31.5% 10% 1.50s 100% =',
            '',
            'Place Cost Command',
            'Global 3.00s term-timer train -s f2l',
            'PLL 1.50s term-timer train -s pll -c "Ua"',
            '',
            'Resolved: Recognition (OLL) · Time share (Global)',
            '',
            f'Focus 1: Pauses @ Global, 3.00s, { PAUSES["command"] }',
            '  F2L 36% · Cross 34% · OLL 18% · PLL 12%',
            '  Practice slow solves.',
            '  Never stop turning.',
            f'Focus 2: Recognition @ PLL, 1.50s, { RECOGNITION["command"] }',
            '  Read the PLL [early].',
            'Focus 3: Turning speed @ Global, 1.00s',
            '  Practice slow solves.',
            '  Never stop turning.',
        ])

    def test_no_trend(self) -> None:
        """Nothing is compared when nothing was before."""
        drawings, lines = self.draw(DoctorView(
            make_report(RECOGNITION), 3, '4 attempts on this scramble',
        ))
        for text in ('\n'.join(lines), *drawings.values()):
            self.assertIn('4 attempts on this scramble', text)
            self.assertNotRegex(text, r'[▲▼=]|new|[Tt]rend|Resolved')

    def test_nothing_found(self) -> None:
        """Sane solves have nothing to start with."""
        drawings, lines = self.draw(DoctorView(
            make_report(), 3, 'last 12 solves', 'all sessions',
            make_report(RECOGNITION),
        ))
        for text in ('\n'.join(lines), *drawings.values()):
            self.assertIn('No issue detected, sane solves!', text)
            self.assertIn('Recognition (PLL)', text)
            self.assertNotIn('Focus', text)
            self.assertNotIn('cost', text)

    def test_trend_over_the_noise(self) -> None:
        """A gap that chance alone may give is not told."""
        # Two standard errors of the gap: 0.2 for 50 solves and 50
        for now, before, total, expected in (
                (3.25, 3.0, 50, '+0.25'),
                (3.15, 3.0, 50, '='),
                (2.75, 3.0, 50, '-0.25'),
                (2.85, 3.0, 50, '='),
                # As wide a gap, on shorter windows
                (3.25, 3.0, 20, '='),
                # Nothing is known of the noise of a single solve
                (9.0, 3.0, 1, '='),
                # Nothing before costs nothing
                (0.15, None, 50, 'new'),
                (0.13, None, 50, '='),
        ):
            with self.subTest(now=now, before=before, total=total):
                former = (
                    [] if before is None
                    else [make_finding(impact_per_solve=before)]
                )
                item = make_finding(impact_per_solve=now)
                view = DoctorView(
                    make_report(item, total=total), 3, '', '',
                    make_report(*former, total=total),
                )
                self.assertEqual(view.trend(item)[1], expected)

    def test_resolved_over_the_noise(self) -> None:
        """What was hardly there before is not told as resolved."""
        for before, expected in ((0.15, 'Pauses (Global)'), (0.13, '')):
            with self.subTest(before):
                view = DoctorView(
                    make_report(), 3, '', '',
                    make_report(make_finding(impact_per_solve=before)),
                )
                self.assertEqual(view.resolved, expected)

    def test_trend_of_an_old_daemon(self) -> None:
        """A daemon not telling the deviation leaves the gap unknown."""
        item = make_finding(impact_per_solve=9.0)
        del item['impact_deviation']  # type: ignore[misc]
        view = DoctorView(
            make_report(item), 3, '', '', make_report(make_finding()),
        )
        self.assertEqual(view.trend(item)[1], '=')

    def test_sessions(self) -> None:
        """Solves of several sessions are told, and so is a change."""
        for now, before, mixture, remark in (
                ({'soir': 50}, {'soir': 50}, '', ''),
                (
                    {'soir [lent]': 30, 'default': 20},
                    {'default': 40, 'soir [lent]': 10},
                    'soir [lent] 30 · default 20', '',
                ),
                (
                    {'soir': 50}, {'default': 50}, '',
                    'The window before has other sessions: default 50.',
                ),
                (
                    {'soir': 49, LONG_NAME: 1}, {'default': 50},
                    f'soir 49 · { LONG_NAME } 1',
                    'The window before has other sessions: default 50.',
                ),
        ):
            with self.subTest(now=now, before=before):
                drawings, lines = self.draw(DoctorView(
                    make_report(RECOGNITION), 3, 'last 50 solves',
                    'all sessions', make_report(RECOGNITION), 50,
                    now, before,
                ))
                plain = '\n'.join(lines)
                self.assertEqual(f'Sessions: { mixture }' in lines,
                                 bool(mixture))
                self.assertEqual('Sessions' in plain, bool(mixture))
                self.assertIn(remark, plain)
                self.assertEqual('other sessions' in plain, bool(remark))
                for width, drawing in drawings.items():
                    if width < 120:
                        text = squeeze(drawing)
                        self.assertIn(mixture, text)
                        self.assertIn(remark, text)

    def test_slow_pairs(self) -> None:
        """The pairs standing out are told, and only them."""
        report = make_report(RECOGNITION)
        report['pairs'] = [
            {'pair': 2, 'phase': 'recognition', 'gap': 0.512},
            {'pair': 1, 'phase': 'execution', 'gap': 0.3},
        ]
        told = 'F2L 2 recognition +0.51s · F2L 1 execution +0.30s'
        drawings, lines = self.draw(DoctorView(report, 3, ''))
        self.assertIn(f'Slower than the other pairs: { told }', lines)
        for width, drawing in drawings.items():
            if width < 120:
                self.assertIn(
                    f'Slower than the other pairs { told }',
                    squeeze(drawing),
                )

        drawings, lines = self.draw(DoctorView(make_report(), 3, ''))
        for text in ('\n'.join(lines), *drawings.values()):
            self.assertNotIn('other pairs', text)

    def test_reviews(self) -> None:
        """What to start with tells if the trainer waits for it."""
        drawings, lines = self.draw(DoctorView(
            make_report(*FINDINGS), 3, '', reviews={
                RECOGNITION['command']: (
                    'PLL Ua, review overdue 3 days', 'bad',
                ),
                PAUSES['command']: ('', ''),
            },
        ))
        for text in ('\n'.join(lines), *drawings.values()):
            self.assertEqual(
                squeeze(text).count('PLL Ua, review overdue 3 days'), 1,
            )

    def test_review_note(self) -> None:
        """A case has its date, a step how many of its cases are due."""
        now = datetime(2027, 1, 1, 12, tzinfo=UTC)
        for case, days, overdue, expected in (
                ('Ua', -3, 9, 'PLL Ua, review overdue 3 days'),
                ('Ua', 2, 9, 'PLL Ua, review in 2 days'),
                ('Ua', 0, 9, 'PLL Ua, review due now'),
                ('Ua', None, 9, 'PLL Ua, never rated by the trainer'),
                ('', None, 12, '12 PLL cases to review'),
                ('', None, 1, '1 PLL case to review'),
                ('', None, 0, ''),
        ):
            with self.subTest(expected):
                due = (
                    None if days is None
                    else (now + timedelta(days=days)).timestamp()
                )
                self.assertEqual(
                    review_note({
                        'step': 'PLL', 'case': case, 'due': due,
                        'overdue': overdue,
                    }, now)[0],
                    expected,
                )

    def test_short_window_of_other_sessions(self) -> None:
        """Both reasons to doubt a trend are told."""
        view = DoctorView(
            make_report(), 3, '', '', make_report(total=12), 50,
            {'soir': 50}, {'default': 12},
        )
        self.assertEqual(
            view.remark,
            'Trend compared against 12 solves only. '
            'The window before has other sessions: default 12.',
        )

    def test_colours(self) -> None:
        """A cost going up is bad, and one going down is good."""
        theme = THEMES[0]
        view = DoctorView(make_report(*FINDINGS), 3, '', '', PREVIOUS)
        lines = draw_doctor(view, theme, 100)
        for words, name in (('▲ +1.00', 'bad'), ('▼ -1.00', 'good')):
            line = next(line for line in lines if words in line.plain)
            place = line.plain.index(words)
            self.assertIn(theme.style(name), [
                span.style for span in line.spans
                if span.start <= place < span.end
            ])


class TestDoctorCommand(CommandTestCase):
    """The command ``doctor``."""

    def ask(
            self, answer: dict[str, Any] | Exception, *arguments: str,
            width: int = 0,
    ) -> tuple[int, str]:
        """
        Run the command, the daemon giving a set answer.

        Returns:
            Its exit code and its output.

        """
        with patch.object(
                DirectConsultation, 'ask',
                AsyncMock(side_effect=[answer]),
        ) as asked:
            result = self.run_tool('doctor', *arguments, width=width)
        self.question = asked.await_args

        return result

    def test_window(self) -> None:
        """A window before that is missing or too short is told."""
        for previous, options, sentence in (
                (None, (), ''),
                (None, ('-t',), 'No previous window to compare with.'),
                (
                    make_report(total=12), ('-t',),
                    'Trend compared against 12 solves only.',
                ),
                (
                    make_report(total=1), ('-t',),
                    'Trend compared against 1 solve only.',
                ),
                (make_report(total=50), ('-t',), ''),
        ):
            for width in (0, 100):
                with self.subTest(previous=previous, width=width):
                    code, output = self.ask(
                        {
                            'report': make_report(RECOGNITION),
                            'previous': previous,
                            'sessions': {'default': 50},
                            'previous_sessions': {'default': 50},
                        },
                        '-n', '50', *options, width=width,
                    )
                    self.assertEqual(code, 0)
                    self.assertIn('last 50 solves', output)
                    self.assertIn(sentence, output)
                    self.assertEqual(
                        bool(sentence),
                        'compare with' in output or 'only.' in output,
                    )

    def test_selection(self) -> None:
        """What was asked for is asked to the daemon, and recalled."""
        # As it comes from the socket, a range being a list
        report = make_report(
            make_finding(**{**RECOGNITION, 'expected_value': [5.0, 10.0]}),
            total=1,
        )
        code, output = self.ask(
            {'report': report, 'previous': None},
            '-n', '7', '-m', 'lbl', '-u', 'soir', '-d', 'GAN',
        )
        self.assertEqual(code, 0)
        self.assertTrue(output.startswith(
            '# doctor, 3x3x3, session soir, on GAN, method lbl, '
            'last 1 solve\n',
        ), output)
        self.assertRegex(output, r'31\.5% +10%')
        assert self.question is not None  # ruff: ignore[assert]
        asked = self.question.kwargs
        self.assertEqual(
            (
                asked['window'], asked['trend'], asked['method'],
                asked['sessions'], asked['devices'],
            ),
            (7, False, 'lbl', ['soir'], ['GAN']),
        )

    def test_nothing(self) -> None:
        """Without a connected solve, what to run is told."""
        code, output = self.ask(
            {'report': None, 'previous': None}, '-u', '[/x]',
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            output,
            'No connected solve to diagnose for 3x3x3 in session [/x]. '
            'term-timer solve -b\n',
        )

    def test_failure(self) -> None:
        """A daemon giving no answer is told, whatever it says."""
        for width, expected in ((0, 'Gone [/b]\n'), (80, '✕ Gone [/b]\n')):
            code, output = self.ask(
                ConsultationError('Gone [/b]'), width=width,
            )
            self.assertEqual((code, output), (1, expected))
