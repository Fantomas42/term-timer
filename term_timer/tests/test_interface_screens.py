"""Tests for the screens of the consultations, and what they ask for."""
import asyncio
import re
import unittest
from argparse import Namespace
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from functools import partial
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import patch

from cubing_algs.algorithm import Algorithm
from rich.console import Console
from rich.style import Style
from rich.text import Text

from term_timer.annotations import CaseReport
from term_timer.annotations import CfopReport
from term_timer.annotations import SessionReport
from term_timer.arguments import get_parser
from term_timer.client.consultation import ConsultationError
from term_timer.client.summary import print_session_summary
from term_timer.client.summary import print_step_summary
from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.formatter import cube_name
from term_timer.formatter import local_date
from term_timer.formatter import plural
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.cases import CaseRow
from term_timer.interface.screens.cases import CasesReport
from term_timer.interface.screens.cases import CfopView
from term_timer.interface.screens.cases import StateRow
from term_timer.interface.screens.cases import draw_cases
from term_timer.interface.screens.cases import draw_cfop
from term_timer.interface.screens.cases import plain_cases
from term_timer.interface.screens.cases import plain_cfop
from term_timer.interface.screens.cases import sort_cases
from term_timer.interface.screens.empty import draw_empty
from term_timer.interface.screens.empty import plain_empty
from term_timer.interface.screens.listing import Search
from term_timer.interface.screens.listing import draw_listing
from term_timer.interface.screens.listing import plain_listing
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.routines import RoutineRow
from term_timer.interface.screens.routines import StepRow
from term_timer.interface.screens.routines import draw_routines
from term_timer.interface.screens.routines import draw_step
from term_timer.interface.screens.routines import plain_routines
from term_timer.interface.screens.routines import plain_step
from term_timer.interface.screens.sessions import draw_sessions
from term_timer.interface.screens.sessions import plain_sessions
from term_timer.interface.screens.stats import averages
from term_timer.interface.screens.stats import distance
from term_timer.interface.screens.stats import draw_stats
from term_timer.interface.screens.stats import facts
from term_timer.interface.screens.stats import plain_stats
from term_timer.interface.screens.trend import draw_trend
from term_timer.interface.screens.trend import plain_trend
from term_timer.protocol.frames import ErrorCode
from term_timer.scripts.commands import tools as tools_module
from term_timer.scripts.commands import trainer as trainer_module
from term_timer.solve import Solve
from term_timer.stats import SolveStatistics
from term_timer.tests.consultation import DirectConsultation
from term_timer.tests.writing import save_solves

THEMES: Final = tuple(
    TerminalTheme(name, {}) for name in ('nuit', 'dracula', 'papier')
)

WIDTHS: Final = range(50, 161)

LONG_NAME: Final = 'reprise-phase-2-second-bloc-pll-et-f2l-lents'

# What only a drawing holds
DRAWN: Final = re.compile(r'[\x1b│─╭╮╰╯●━…]')


def make_solves(*seconds: float) -> list[Solve]:
    """
    Make solves, a time of zero being a DNF.

    Returns:
        The solves, a minute apart.

    """
    return [
        Solve(
            1_700_000_000 + 60 * rank, int((time or 9) * SECOND), 'F R U',
            '' if time else DNF,
        )
        for rank, time in enumerate(seconds)
    ]


def algorithm(moves: str) -> Algorithm:
    """
    Read a scramble as it is read from a file.

    Returns:
        The scramble.

    """
    return Solve(0, SECOND, moves).scramble


def make_session(name: str, **changes: Any) -> SessionReport:  # ruff: ignore[any-type]
    """
    Make the report of a session.

    Returns:
        The report.

    """
    report: SessionReport = {
        'cube_size': 3, 'name': name, 'total': 299, 'advanced': 297,
        'last': 1_700_000_000, 'best': 10 * SECOND,
    }
    report.update(changes)  # type: ignore[typeddict-item]

    return report


class ScreenTestCase(unittest.TestCase):
    """What every screen promises."""

    def draw_all(
            self, draw: Callable[[TerminalTheme, int], list[Text]],
    ) -> dict[int, str]:
        """
        Draw a screen at every width, in the three themes.

        Returns:
            The text drawn at each width.

        """
        found = {}
        for width in WIDTHS:
            texts = set()
            for theme in THEMES:
                lines = draw(theme, width)
                self.assertLessEqual(
                    max(line.cell_len for line in lines), width,
                )
                texts.add('\n'.join(line.plain for line in lines))
            self.assertEqual(len(texts), 1)
            found[width] = texts.pop()
            self.assertNotIn('…', found[width])

        return found


class TestStatsScreen(ScreenTestCase):
    """The statistics of a stack of solves."""

    def check(
            self, *seconds: float, cube: int = 3,
    ) -> tuple[dict[int, str], list[str]]:
        """
        Draw statistics, every figure being at every width.

        Returns:
            The drawings by width, and the plain text.

        """
        statistics = SolveStatistics(cube, make_solves(*seconds))
        report = statistics.summary_report()
        times = statistics.stack_time
        note = f'session { LONG_NAME }'
        drawings = self.draw_all(
            lambda theme, width: draw_stats(
                report, 'Statistics', note, times, theme, width,
            ),
        )
        lines = plain_stats('stats', report, note)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(
            lines[0], f'# stats, { cube_name(cube) }, session { LONG_NAME }',
        )

        # A figure of the file is on the screen, whatever its width
        figures = {
            word for line in lines[1:] for word in line.split()
            if re.match(r'[+-]?\d', word)
        }
        for width, text in drawings.items():
            missing = {word for word in figures if word not in text}
            self.assertFalse(missing - {'0.00', '+0.00'}, width)

        return drawings, lines

    def test_many(self) -> None:
        """Everything is told, the curve on a large screen only."""
        drawings, lines = self.check(*(20 + rank % 17 for rank in range(110)))

        for width, text in drawings.items():
            for label in ('Median', 'Stdev', 'Ao100', 'MB3', 'Distribution'):
                self.assertIn(label, text)
            self.assertEqual('Last 60' in text, width >= 120)
            self.assertEqual('Shape' in text, width >= 120)
        plain = '\n'.join(lines)
        for title in ('Average', 'Extreme', 'Of three', 'Cumulated'):
            self.assertIn(title, plain)

    def test_lone_solve(self) -> None:
        """A lone solve is neither the best nor a distribution."""
        drawings, lines = self.check(12.345)

        self.assertEqual(lines[1:], ['Total  1', 'Time   00:12.345'])
        for text in drawings.values():
            self.assertIn('1 solve', text)
            self.assertNotIn('1 solves', text)
            for word in ('Extreme', 'Mean', 'Shape', 'Distribution'):
                self.assertNotIn(word, text)

    def test_only_dnf(self) -> None:
        """Without any time, no gap and no curve is made up."""
        drawings, lines = self.check(*[0] * 12)

        plain = '\n'.join(lines)
        self.assertIn('Total  0/12', plain)
        self.assertIn(DNF, plain)
        self.assertNotRegex(plain, r'[+-]\d+\.\d')
        for text in drawings.values():
            self.assertIn('12 DNF', text)
            self.assertNotIn('Last', text)

    def test_big_cube(self) -> None:
        """Two times of a 7x7x7, one being a DNF."""
        drawings, lines = self.check(4000.5, 0, cube=7)

        self.assertIn('Total  1/2', lines)
        self.assertIn('01:06:40.500', '\n'.join(lines))
        for text in drawings.values():
            self.assertIn('7x7x7', text)
            self.assertNotIn('Mean', text)

    def test_facts(self) -> None:
        """The dispersion needs two times, and can be nothing."""
        for seconds, labels in (
                ((10,), 2), ((10, 0), 2), ((10, 12), 5), ((10, 12, 0), 5),
        ):
            report = SolveStatistics(3, make_solves(*seconds)).summary_report()
            self.assertEqual(len(facts(report)), labels, seconds)

        report = SolveStatistics(3, make_solves(10, 10, 10)).summary_report()
        self.assertIn(('Stdev', '00:00.000'), facts(report))

    def test_averages(self) -> None:
        """An average that is a DNF has no distance to its best."""
        report = SolveStatistics(
            3, make_solves(10, 11, 12, 0, 0, 0),
        ).summary_report()
        average = averages(report)[0]
        self.assertEqual((average.value, average.best), (0, 11 * SECOND))
        self.assertEqual(distance(average.value, average.best), '')
        self.assertEqual(distance(12 * SECOND, 11 * SECOND), '+1.00')
        self.assertEqual(distance(11 * SECOND, 12 * SECOND), '-1.00')


class TestSessionsScreen(ScreenTestCase):
    """The table of the sessions."""

    def test_sessions(self) -> None:
        """Each cube has a frame, and every session its row."""
        sessions = [
            make_session('default', cube_size=2, total=1, advanced=0),
            make_session('soir'),
            make_session(LONG_NAME, best=0),
        ]
        drawings = self.draw_all(
            lambda theme, width: draw_sessions(sessions, theme, width),
        )
        for width, text in drawings.items():
            self.assertEqual(text.count('● Sessions'), 2)
            for word in (
                    '1 session · 1 solve', '2 sessions · 598 solves',
                    'default', 'soir', '99.33%', '0%', DNF,
                    'Connected' if width >= 80 else 'Conn.',
            ):
                self.assertIn(word, text)
            # Folded in its column, after its hyphens
            for part in LONG_NAME.split('-'):
                self.assertIn(part, text)

        lines = plain_sessions(sessions)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[-1].split()[:2], ['3x3x3', LONG_NAME])

    def test_links(self) -> None:
        """A name leads to its page, and carries no code nor tag."""
        hostile = 'a\x1b]52;c;SGk=\x1b\\ [/bold] [link=x]y[/link]'
        lines = draw_sessions([make_session(hostile)], THEMES[0], 160)
        text = '\n'.join(line.plain for line in lines)
        self.assertNotIn('\x1b', text)
        self.assertIn('[/bold] [link=x]y[/link]', text)
        self.assertNotIn('\x1b', plain_sessions([make_session(hostile)])[-1])

        links = {
            span.style.link for line in lines for span in line.spans
            if isinstance(span.style, Style) and span.style.link
        }
        self.assertEqual(len(links), 1)
        self.assertIn('%1B%5D52', links.pop())


class TestListingScreen(ScreenTestCase):
    """The solves found."""

    SCRAMBLE = "R2 U' F2 D L2 B2 U R2 F2 D' B2 L' D2 F U' B R' D F2 U2"

    def solves(self) -> list[Solve]:
        """
        Make solves of every kind.

        Returns:
            The best one, a DNF, a +2, the worst one and two others.

        """
        solves = make_solves(10, 0, 20, 40, 21, 22)
        solves[2].flag = PLUS_TWO
        solves[4].comment = '[/bold] [link=x]y[/link]\nand more'
        for solve in solves:
            solve.scramble = algorithm(self.SCRAMBLE)

        return solves

    def test_kinds(self) -> None:
        """Everything is told at every width, the scramble in one piece."""
        report = SolveStatistics(3, self.solves()).listing_report(0, 'date')
        search = Search(f'session { LONG_NAME }')
        drawings = self.draw_all(
            lambda theme, width: draw_listing(report, search, theme, width),
        )
        for width, text in drawings.items():
            rows = [
                line.strip('│ ') for line in text.split('\n') if '#' in line
            ][1:]
            self.assertEqual([row.split()[:2] for row in rows], [
                ['#6', '00:22.000'], ['#5', '00:21.000'],
                ['#4', '00:40.000'], ['#3', '00:20.000'],
                ['#2', '00:09.000'], ['#1', '00:10.000'],
            ])
            for row, sign in zip(
                    rows, ('', '✎', '▼', '+2', DNF, '▲'), strict=True,
            ):
                self.assertIn(sign, row)
            self.assertIn('2023-11-1' if width >= 100 else '23-11-1', text)
            self.assertIn('6 solves', text)
            # Under its row from a width around 90 columns
            beside = self.SCRAMBLE in rows[0]
            if width >= 100 or width < 85:
                self.assertEqual(beside, width >= 100, width)
            if width >= 62:
                self.assertEqual(text.count(self.SCRAMBLE), 6, width)

    def test_plain(self) -> None:
        """A file has the words of the signs, and the comments."""
        solves = self.solves()
        solves[3].scramble = algorithm('')
        report = SolveStatistics(3, solves).listing_report(0, 'date')
        lines = plain_listing(report, Search('all sessions'))
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(lines[0], '# list, 3x3x3, all sessions, 6 solves')

        rows = [re.split(r'  +', line.strip()) for line in lines[1:]]
        self.assertEqual({len(row) for row in rows}, {6})
        self.assertEqual(
            rows[0], ['#', 'Time', 'Date', 'Flag', 'Scramble', 'Comment'],
        )
        self.assertEqual(
            [row[3] for row in rows[1:]],
            ['-', '-', 'worst', '+2', DNF, 'best'],
        )
        self.assertEqual(rows[2][5], '[/bold] [link=x]y[/link] and more')
        self.assertEqual(rows[3][4], '-')

    def test_long_scrambles(self) -> None:
        """One is folded in its column, many go under their rows."""
        for longer, beside in ((1, True), (3, False)):
            solves = make_solves(*range(20, 40))
            for solve in solves:
                solve.scramble = algorithm(self.SCRAMBLE)
            for solve in solves[:longer]:
                solve.scramble = algorithm(
                    f'{ self.SCRAMBLE } { self.SCRAMBLE }',
                )
            report = SolveStatistics(3, solves).listing_report(0, 'date')
            lines = draw_listing(report, Search(''), THEMES[0], 100)
            rows = [line.plain for line in lines if '#' in line.plain][1:]
            self.assertEqual(self.SCRAMBLE in rows[0], beside)

    def test_big_cube(self) -> None:
        """Four digits, and the scramble of a 7x7x7, whole on any screen."""
        moves = ['3Rw2', "U'", 'Fw', "3Lw'"] * 25
        solves = make_solves(*[4000] * 1200)
        for solve in solves:
            solve.scramble = algorithm(' '.join(moves))
        report = SolveStatistics(7, solves).listing_report(2, 'date')
        drawings = self.draw_all(
            lambda theme, width: draw_listing(
                report, Search('all sessions', limit=2), theme, width,
            ),
        )
        for width, text in drawings.items():
            self.assertIn('#1200', text)
            self.assertIn('last 2 of 1200', text)
            self.assertIn('01:06:40.000', text)
            for move in set(moves):
                self.assertEqual(
                    len(re.findall(rf'(?<!\S){ move }(?!\S)', text)),
                    2 * moves.count(move), width,
                )

    def test_places(self) -> None:
        """Neither a lone solve nor a DNF is the best or the worst."""
        for seconds in ((12,), (0, 0), (0,)):
            report = SolveStatistics(3, make_solves(*seconds)).listing_report(
                0, 'date',
            )
            lines = draw_listing(report, Search(''), THEMES[0], 100)
            text = '\n'.join(line.plain for line in lines)
            self.assertNotRegex(text, '[▲▼]')

    def test_links(self) -> None:
        """A number leads to its page, and carries no code nor tag."""
        hostile = 'x] [/bold]\x1bc'
        solve = make_solves(10)[0]
        solve.session = hostile
        solve.scramble = algorithm('R U \x1b]52;c;SGk=')
        solve.solve_id = 7
        report = SolveStatistics(3, [solve]).listing_report(0, 'date')
        lines = draw_listing(report, Search(hostile), THEMES[0], 160)
        text = '\n'.join(line.plain for line in lines)
        self.assertNotIn('\x1b', text)
        self.assertNotIn(
            '\x1b', '\n'.join(plain_listing(report, Search(hostile))),
        )
        links = {
            span.style.link for line in lines for span in line.spans
            if isinstance(span.style, Style) and span.style.link
        }
        self.assertEqual(links, {solve.link_term_timer})
        self.assertNotIn('\x1b', links.pop())


class TestTrendScreen(ScreenTestCase):
    """The times and the averages following them."""

    def check(
            self, *seconds: float,
    ) -> tuple[dict[int, str], list[str]]:
        """
        Draw the trends of solves.

        Returns:
            The drawings by width, and the plain text.

        """
        report = SolveStatistics(3, make_solves(*seconds)).graph_report(
            [('ao', 5), ('ao', 12)],
        )
        drawings = self.draw_all(
            lambda theme, width: draw_trend(
                report, 'Tendencies', f'session { LONG_NAME }', theme, width,
            ),
        )
        lines = plain_trend('graph', report, f'session { LONG_NAME }')
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(
            lines[0], f'# graph, 3x3x3, session { LONG_NAME }',
        )
        self.assertEqual(lines[1].split(), ['#', 'Time', 'Ao5', 'Ao12'])
        self.assertEqual(len(lines), len(seconds) + 2)

        return drawings, lines

    def test_many(self) -> None:
        """The curves, their legend with the last values, and the axis."""
        drawings, lines = self.check(*(20 + rank % 7 for rank in range(1200)))
        last = lines[-1].split()
        for text in drawings.values():
            for name, value in zip(
                    ('Time', 'Ao5', 'Ao12'), last[1:], strict=True,
            ):
                self.assertIn(f'● { name } { value }', text)
            for word in ('last values', '1200', '1200 solves', LONG_NAME):
                self.assertIn(word, text)

    def test_few(self) -> None:
        """Two times have a trend, their averages being left out."""
        drawings, lines = self.check(10, 12)
        self.assertEqual(lines[-1].split(), ['2', '00:12.000', '-', '-'])
        for text in drawings.values():
            self.assertIn('● Time 00:12.000', text)
            self.assertNotIn('Ao5', text)

    def test_no_trend(self) -> None:
        """One time alone is told to be so, a file having it anyway."""
        for seconds in ((10,), (10, 0)):
            drawings, lines = self.check(*seconds)
            self.assertIn('00:10.000', lines[2])
            for text in drawings.values():
                self.assertIn('A trend needs two solves', text)

    def test_dnf(self) -> None:
        """An average that is a DNF is not one that is missing."""
        drawings, lines = self.check(10, 11, 12, 13, 14, 0, 0)
        self.assertEqual(lines[5].split()[1:], ['00:13.000', '-', '-'])
        self.assertEqual(lines[-1].split()[1:], [DNF, DNF, '-'])
        for text in drawings.values():
            self.assertIn(f'● Ao5 { DNF }', text)

    def test_colours(self) -> None:
        """An average has the colour it has in the statistics."""
        report = SolveStatistics(
            3, make_solves(*range(10, 30)),
        ).graph_report([('ao', 5), ('ao', 7)])
        legend = draw_trend(report, 'Tendencies', '', THEMES[0], 100)[1]
        for name, style in (('Ao5', 'ao5'), ('Ao7', 'average')):
            place = legend.plain.index(name)
            self.assertIn(THEMES[0].style(style), [
                span.style for span in legend.spans
                if span.start <= place < span.end
            ])


def make_case(case: str, **changes: Any) -> CaseReport:  # ruff: ignore[any-type]
    """
    Make the statistics of a case met.

    Returns:
        The report.

    """
    report: CaseReport = {
        'case': case, 'count': 1120, 'frequency': .1234, 'probability': .0555,
        'recognition': 1.5 * SECOND, 'execution': 3.25 * SECOND,
        'time': 4.75 * SECOND, 'ao5': int(4.5 * SECOND),
        'ao12': int(4.6 * SECOND), 'qtm': 17.42, 'tps': 2.75, 'etps': 4.02,
    }
    report.update(changes)  # type: ignore[typeddict-item]

    return report


class TestCfopScreen(ScreenTestCase):
    """The last layer cases met."""

    @staticmethod
    def report() -> CfopReport:
        """
        Make cases of every kind.

        Returns:
            Common and rare ones, and both skips.

        """
        # A skip still has the turn of its AUF, or nothing at all
        nothing = dict.fromkeys(
            ('recognition', 'execution', 'time', 'qtm', 'tps', 'etps'), 0,
        )
        return {
            'analysed': 300, 'mean': 15.43, 'cases': {
                'oll': [
                    make_case('27'),
                    make_case('21', count=3, ao5=None, ao12=None),
                    make_case('SKIP', count=9, ao5=0, ao12=None, **nothing),
                ],
                'pll': [
                    make_case('Aa'),
                    make_case(
                        'SKIP', recognition=.6 * SECOND, ao5=None, ao12=None,
                    ),
                ],
            },
        }

    def test_widths(self) -> None:
        """Some columns leave under 66 then 55, the averages never."""
        report = self.report()
        view = CfopView(f'session { LONG_NAME }')
        drawings = self.draw_all(
            lambda theme, width: draw_cfop(report, view, theme, width),
        )
        for width, text in drawings.items():
            for word in (
                    'OLL 2 cases', 'PLL 1 case ', 'sorted by count ↑',
                    'OLL 27', 'PLL Aa', 'Skipped', 'Ao5', 'Ao12', 'Reco',
                    'Exec', 'Time', '1120', '4.75', '4.60', 'B+', '15.43',
                    '3x3x3',
            ):
                self.assertIn(word, text, width)
            for title, least in (
                    ('Prob.', 66), ('eTPS', 66), ('QTM', 55),
                    ('╌ reco ━ exec', 120),
            ):
                self.assertEqual(title in text, width >= least, (title, width))
            self.assertEqual(text.count('Grade CFOP'), 1)
            self.assertEqual('╌━' in text, width >= 120)

    def test_plain(self) -> None:
        """Every column is there, in a single table."""
        lines = plain_cfop(
            self.report(), CfopView('all sessions', sort='ao5', order='desc'),
        )
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(
            lines[0], '# cfop, 3x3x3, all sessions, sorted by ao5 desc',
        )
        self.assertEqual(lines[1].split(), [
            'Step', 'Case', 'Count', 'Freq.', 'Prob.', 'Reco', 'Exec', 'Time',
            'Ao5', 'Ao12', 'QTM', 'TPS', 'eTPS',
        ])
        self.assertEqual(
            [line.split()[:2] for line in lines[2:-2]],
            [
                ['OLL', '27'], ['OLL', 'SKIP'], ['OLL', '21'],
                ['PLL', 'Aa'], ['PLL', 'SKIP'],
            ],
        )
        self.assertEqual(
            lines[3].split(),
            ['OLL', 'SKIP', '9', '12.34%', '5.55%', *'--------'],
        )
        self.assertIn('0.60', lines[6])
        self.assertEqual(lines[-2:], ['', 'Grade CFOP  B+ 15.43'])

    def test_order(self) -> None:
        """The cases are sorted by name, or by a figure some lack."""
        reports = [
            make_case('27', ao5=58), make_case('21', ao5=None),
            make_case('33', ao5=48),
        ]
        for sort, order, expected in (
                ('case', 'asc', ['21', '27', '33']),
                ('case', 'desc', ['33', '27', '21']),
                ('ao5', 'asc', ['21', '33', '27']),
                ('count', 'asc', ['21', '27', '33']),
        ):
            self.assertEqual(
                [
                    case['case'] for case in
                    sort_cases(reports, CfopView('', sort=sort, order=order))
                ],
                expected,
            )


class TestCasesScreen(ScreenTestCase):
    """The cases of ``train --list``."""

    DUE = datetime(2026, 12, 27, 12, tzinfo=UTC)

    def report(self) -> CasesReport:
        """
        Make cases of every kind.

        Returns:
            A case well known, one lost, one a DNF and one never trained.

        """
        known = CaseRow(
            'OLL 47', 'Anti-breakneck', 'http://localhost/47/', 118,
            1_700_000_000, 2 * SECOND, int(2.5 * SECOND), 'up',
            int(12.25 * SECOND), 'Stable', self.DUE,
        )
        return CasesReport('CFOP/OLL', [
            known,
            known._replace(
                name='OLL 49', second_name='Right Back Squeezy', trend='down',
                state='Relearning', overdue=True,
            ),
            CaseRow('OLL 50', attempts=5, last=1_700_000_000, best=0, ao5=0),
            CaseRow('OLL 51'),
        ], [
            StateRow('New', 2, 0, []),
            StateRow('Relearning', 1, 1, [2 * SECOND]),
            StateRow('Stable', 1, 0, [3 * SECOND]),
        ])

    def test_widths(self) -> None:
        """Neither a date nor a state is ever cut."""
        report = self.report()
        drawings = self.draw_all(
            lambda theme, width: draw_cases(
                report, ['filter Dot', 'state new'], theme, width,
            ),
        )
        for width, text in drawings.items():
            for word in (
                    'CFOP/OLL cards', 'CFOP/OLL cases', 'Total', '2.50',
                    '2026-12-27', 'Overdue', 'Relearning', 'Stable', 'New',
                    '12.25', '↗', '↘', DNF, '4 cases', 'filter Dot',
                    'state new',
            ):
                self.assertIn(word, text, width)
            # A name of several words is whole, folded between them
            if 'Name' in text:
                for word in ('Right', 'Back', 'Squeezy', 'Anti-breakneck'):
                    self.assertIn(word, text, width)
            if width >= 100:
                for word in ('Name', 'Count', 'Last', 'Right Back Squeezy'):
                    self.assertIn(word, text, width)

    def test_plain(self) -> None:
        """Every column is there, a trend being a word."""
        lines = plain_cases(self.report(), ['filter Dot'])
        self.assertNotRegex('\n'.join(lines), DRAWN)
        rows = [re.split(r'  +', line) for line in lines]
        self.assertEqual(lines[0], '# train, CFOP/OLL, 4 cases, filter Dot')
        self.assertEqual(rows[2], ['New', '2', '0', '-', '-', '-'])
        self.assertEqual(rows[5], ['Total', '4', '1', '2.00', '2.50', '3.00'])
        self.assertEqual(rows[7], [
            'Case', 'Name', 'Count', 'Last', 'Best', 'Ao5', 'Trend', 'Ao12',
            'State', 'Due',
        ])
        day = local_date(1_700_000_000)[:10]
        self.assertEqual(rows[8:], [
            ['OLL 47', 'Anti-breakneck', '118', day, '2.00', '2.50', 'up',
             '12.25', 'Stable', '2026-12-27'],
            ['OLL 49', 'Right Back Squeezy', '118', day, '2.00', '2.50',
             'down', '12.25', 'Relearning', 'Overdue'],
            ['OLL 50', '-', '5', day, DNF, DNF, '-', '-', 'New', '-'],
            ['OLL 51', '-', '0', '-', '-', '-', '-', '-', 'New', '-'],
        ])

    def test_without_card(self) -> None:
        """A step of a single case has neither states nor second name."""
        report = CasesReport('CFOP/Cross', [CaseRow('Cross')], [])
        drawings = self.draw_all(
            lambda theme, width: draw_cases(report, [], theme, width),
        )
        for text in (*drawings.values(), '\n'.join(plain_cases(report, []))):
            self.assertIn('Cross', text)
            for word in ('cards', 'State', 'Due'):
                self.assertNotIn(word, text)
        self.assertNotIn('Name', drawings[160])


class TestRoutinesScreen(ScreenTestCase):
    """The routines."""

    def test_routines(self) -> None:
        """A comment is folded, whatever it holds."""
        comment = 'Slow [bold] practice\nto lock the rhythm in first, ' * 4
        routines = [
            RoutineRow('daily', 5, ''), RoutineRow(LONG_NAME, 12, comment),
        ]
        place = '/home/someone/.term_timer/routines'
        drawings = self.draw_all(
            lambda theme, width: draw_routines(routines, place, theme, width),
        )
        for width, text in drawings.items():
            for word in (
                    'Routines', place, 'daily', '12', '[bold]',
                    '2 routines', 'term-timer routine NAME',
                    *LONG_NAME.split('-'),
            ):
                self.assertIn(word, text, width)
            self.assertEqual(text.count('rhythm'), 4)

        lines = plain_routines(routines, place)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(lines[0], f'# routine, { place }')
        self.assertEqual(lines[2].split(), ['daily', '5', '-'])
        self.assertEqual(lines[3].count('[bold]'), 4)

    def test_steps(self) -> None:
        """A step tells its place, and all of what it is about."""
        for step, words, line in (
                (
                    StepRow(1, 2, 'drill', "R U [R'] U'", 6),
                    ('Step 1/2  DRILL', "[R']", '6 times'),
                    ["Step 1/2 drill R U [R'] U', 6 times"],
                ),
                (
                    StepRow(2, 2, 'solve', LONG_NAME, 1),
                    ('Step 2/2  SOLVE', *LONG_NAME.split('-'), '1 time'),
                    ['', f'Step 2/2 solve { LONG_NAME }, 1 time'],
                ),
                (StepRow(3, 3, 'nap'), ('Step 3/3  NAP',), [
                    '', 'Step 3/3 nap',
                ]),
        ):
            with self.subTest(step.kind):
                for width, text in self.draw_all(partial(
                        draw_step, step,
                )).items():
                    for word in words:
                        self.assertIn(word, text, width)
                self.assertEqual(plain_step(step), line)


class TestEmptyScreen(ScreenTestCase):
    """A history without anything."""

    def test_empty(self) -> None:
        """The command to run is never folded."""
        sentence = f'No saved solves for 3x3x3 in session { LONG_NAME }.'
        drawings = self.draw_all(
            lambda theme, width: draw_empty(
                sentence, 'term-timer solve', theme, width,
            ),
        )
        for text in drawings.values():
            self.assertIn('term-timer solve', text)
        self.assertEqual(
            plain_empty('No session yet.', 'term-timer solve'),
            ['No session yet. term-timer solve'],
        )

    def test_notice(self) -> None:
        """A sentence is written as it is, its light in no file."""
        draw, write = notice('bad', f'Unreadable [x]: { LONG_NAME } twice')
        for text in self.draw_all(draw).values():
            self.assertTrue(text.startswith('✕ Unreadable [x]:'))
        self.assertEqual(write(), [f'Unreadable [x]: { LONG_NAME } twice'])

    def test_plural(self) -> None:
        """Only one is singular."""
        self.assertEqual(
            [plural(count, 'solve') for count in (0, 1, 2)],
            ['0 solves', '1 solve', '2 solves'],
        )


class CommandTestCase(unittest.TestCase):
    """What is written, to a terminal of a given width or to a file."""

    def setUp(self) -> None:
        """Prepare an empty directory of solves."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    @staticmethod
    def written(
            target: str, action: Callable[[], object], width: int = 0,
    ) -> str:
        """
        Read what an action shows through a door.

        Args:
            target: Where the door is looked for.
            action: What is run.
            width: Columns of the terminal, 0 for a file.

        Returns:
            The output.

        """
        output = StringIO()
        screen = Screen(Console(
            file=output, force_terminal=bool(width), width=width or 80,
            color_system=None,
        ))
        with patch(target, screen):
            action()

        return output.getvalue()

    def run_tool(self, *arguments: str, width: int = 0) -> tuple[int, str]:
        """
        Run a consultation.

        Returns:
            Its exit code and its output.

        """
        self.asked: list[str] = []
        asked = self.asked

        class Recorded(DirectConsultation):
            """A consultation remembering its questions."""

            async def ask(
                    self, command: str, **args: Any,  # ruff: ignore[any-type]
            ) -> dict[str, Any]:
                """
                Answer a question.

                Returns:
                    The answer.

                """
                asked.append(command)
                return await super().ask(command, **args)

        options = get_parser().parse_args(arguments)
        codes: list[int] = []
        with patch.object(
                tools_module, 'Consultation', Recorded(self.directory),
        ):
            output = self.written(
                'term_timer.scripts.commands.tools.SCREEN',
                lambda: codes.append(
                    asyncio.run(tools_module.tools(arguments[0], options)),
                ),
                width,
            )

        return codes[0], output


class TestCommands(CommandTestCase):
    """The commands ``stats``, ``list``, ``graph`` and ``index``."""

    def test_stats(self) -> None:
        """The times are only asked for when they are drawn."""
        save_solves(3, 'soir', make_solves(10, 12, 0, 14), self.directory)

        for width, questions in (
                (0, ['stats.get']), (119, ['stats.get']),
                (120, ['stats.get', 'graph.get']),
        ):
            code, output = self.run_tool('stats', '-u', 'soir', width=width)
            self.assertEqual(code, 0)
            self.assertEqual(self.asked, questions)
            self.assertIn('session soir', output)
            self.assertEqual('Last 4' in output, width == 120)

    def save_kinds(self) -> None:
        """Save solves every filter tells apart."""
        solves = make_solves(10, 0, 20, 30, 40)
        solves[0].comment = 'lucky [PLL] skip'
        solves[2].flag = PLUS_TWO
        solves[3].device = 'GAN'
        solves[4].scramble = algorithm('F2 D2 L')
        save_solves(3, 'soir', solves, self.directory)

    def test_filters(self) -> None:
        """Each filter is applied, and recalled."""
        self.save_kinds()
        for arguments, ranks, words in (
                (('--with-comments',), '1', ['with a comment']),
                (('--without-comments',), '5432', ['without comment']),
                (('--connected',), '4', ['connected']),
                (('--unconnected',), '5321', ['unconnected']),
                (('--dnf',), '2', [DNF]),
                (('--plus-two',), '3', [PLUS_TWO]),
                (('--no-penalty',), '541', ['no penalty']),
                (('--search-comment', '[pll]'), '1',
                 ['comment with "[pll]"']),
                (('--search-scramble', 'd2 l'), '5',
                 ['scramble with "d2 l"']),
                (('--min-time', '30'), '54', ['30 s or more']),
                (('--max-time', '20.5'), '321', ['20.5 s or less']),
                (('--no-penalty', '--min-time', '0', '--max-time', '30'),
                 '41', ['no penalty', '0 s or more', '30 s or less']),
        ):
            with self.subTest(arguments=arguments):
                code, output = self.run_tool('list', *arguments)
                heading, _, *rows = output.splitlines()
                self.assertEqual(code, 0)
                self.assertEqual(
                    heading,
                    f'# list, 3x3x3, all sessions, { ", ".join(words) }, '
                    f'{ len(ranks) } matching of 5',
                )
                self.assertEqual(''.join(row.split()[0] for row in rows), ranks)

                code, output = self.run_tool('list', *arguments, width=140)
                self.assertEqual(code, 0)
                self.assertIn(
                    ' · '.join((
                        f'{ len(ranks) } matching of 5', *words,
                        'all sessions ─╯',
                    )),
                    output,
                )

    def test_no_match(self) -> None:
        """The filters are recalled when nothing matches them."""
        self.save_kinds()
        for width in (0, 160):
            code, output = self.run_tool(
                'list', '--dnf', '--search-comment', '[/x]', '-u', 'soir',
                width=width,
            )
            self.assertEqual(code, 0)
            self.assertIn(
                f'No solves match the filters: { DNF }, comment with "[/x]" '
                '(session soir).', output,
            )

    def test_counts(self) -> None:
        """The solves listed are told apart from those found."""
        self.save_kinds()
        for arguments, ranks, count in (
                ((), '54321', '5 solves'),
                (('2',), '54', 'last 2 of 5'),
                (('9',), '54321', '5 solves'),
                (('-2',), '21', 'first 2 of 5'),
                (('-s', 'time'), '13452', '5 solves by time'),
                (('2', '-s', 'time'), '13', 'fastest 2 of 5'),
                (('-2', '-s', 'time'), '52', 'slowest 2 of 5'),
                (('1', '--unconnected'), '5', 'last 1 of 4 matching'),
        ):
            with self.subTest(arguments=arguments):
                _, output = self.run_tool('list', *arguments)
                heading, _, *rows = output.splitlines()
                self.assertTrue(heading.endswith(f', { count }'), heading)
                self.assertEqual(''.join(row.split()[0] for row in rows), ranks)

    def test_graph(self) -> None:
        """The trends are drawn on a terminal, and written in a file."""
        self.save_kinds()
        code, output = self.run_tool('graph', width=100)
        self.assertEqual(code, 0)
        self.assertIn('all sessions · 5 solves', output)
        code, output = self.run_tool('graph', '-u', 'soir')
        self.assertEqual(code, 0)
        self.assertIn('# graph, 3x3x3, session soir\n', output)
        self.assertEqual(len(output.splitlines()), 7)

    def test_names_of_the_file(self) -> None:
        """A name written by ``index`` is one ``-u`` takes."""
        solves = make_solves(10, 11, 12)
        for name, solve in zip(
                ('', 'reprise-lent', 'easy cross'), solves, strict=True,
        ):
            save_solves(3, name, [solve], self.directory)

        code, output = self.run_tool('index')
        self.assertEqual(code, 0)
        for name in ('default', 'reprise-lent', 'easy cross'):
            self.assertIn(f'3x3x3  { name } ', output)
            code, stats = self.run_tool('stats', '-u', name)
            self.assertEqual(code, 0, name)
            self.assertIn('Total  1\n', stats)

    def test_nothing(self) -> None:
        """Every command says what to do, with its former exit code."""
        for width in (0, 100):
            for arguments, expected, words in (
                    (('index',), 0, ('No session yet.', 'solve')),
                    (('stats',), 1, ('yet for 3x3x3', 'timer solve')),
                    (('graph', '-c', '7'), 1, ('7x7x7', 'solve -c 7')),
                    (('list', '-u', 'x', '-d', 'y'), 1,
                     ('in session x, on y.', 'timer index')),
                    (('cfop', '-x', 'x', 'default'), 1,
                     ('in all sessions but x, default.', 'timer index')),
                    (('detail', '1', '-u', 'x', 'y'), 1,
                     ('in sessions x, y.', 'timer index')),
            ):
                with self.subTest(arguments=arguments, width=width):
                    code, output = self.run_tool(*arguments, width=width)
                    self.assertEqual(code, expected)
                    for word in words:
                        self.assertIn(word, output)

    def test_cfop(self) -> None:
        """Both steps by default, those asked for, or none analysed."""
        save_solves(3, 'soir', make_solves(10, 11), self.directory)
        report = {
            'total': 2, 'analysed': 2, 'mean': 15.43,
            'cases': {'oll': [make_case('27')], 'pll': [make_case('Aa')]},
        }
        code, output = self.run_tool('cfop', '-u', 'soir')
        self.assertEqual(code, 0)
        self.assertEqual(
            output,
            'No analysed solve for 3x3x3 in session soir. '
            'term-timer solve -b\n',
        )

        for arguments, expected in (
                ((), (True, True)),
                (('--oll',), (True, False)),
                (('--pll',), (False, True)),
                (('--oll', '--pll'), (True, True)),
        ):
            with self.subTest(arguments), \
                    patch.object(
                        DirectConsultation, 'ask',
                        AsyncMock(return_value=report),
                    ):
                code, output = self.run_tool('cfop', *arguments)
                self.assertEqual(code, 0)
                self.assertEqual(
                    ('OLL   27' in output, 'PLL   Aa' in output), expected,
                )
                self.assertIn('Grade CFOP  B+ 15.43', output)

    def test_train_list(self) -> None:
        """The cases are listed with what restricts them, or an error."""
        found = {
            'cases': ['27'],
            'trainings': {
                '27': {'last_date': 1_700_000_000, 'timings': [2000]},
            },
        }
        nothing = ConsultationError('No case in state "new"')
        nothing.code = ErrorCode.NOT_FOUND
        for error, options, expected, words in (
                (None, ('-t', '3', '-e', 'new'), 0,
                 ('# train, CFOP/OLL, 1 case, state new, 3 slowest', '2.00')),
                (None, ('-c', '27'), 0, ('1 case, cases 27',)),
                (None, ('-d', '-i', 'Dot', 'OCLL'), 0,
                 ('1 case, filter Dot, OCLL, 5 least practiced',)),
                (None, ('-n', '4'), 0, ('1 case, 4 at random',)),
                (None, ('-n',), 0, ('1 case\n',)),
                (nothing, (), 0, ('No case in state "new"\n',)),
                (ConsultationError('Gone'), (), 1, ('Gone\n',)),
                (None, ('-c', '27', '-i', 'Dot'), 1, ('cannot be used',)),
        ):
            parsed = get_parser().parse_args(
                ['train', '-l', '-s', 'oll', *options],
            )
            codes: list[int] = []
            with self.subTest(options=options, error=error), patch.object(
                    trainer_module, 'Consultation',
                    DirectConsultation(self.directory),
            ), patch.object(
                DirectConsultation, 'ask',
                AsyncMock(return_value=found, side_effect=error),
            ):
                output = self.written(
                    'term_timer.scripts.commands.trainer.SCREEN',
                    lambda parsed=parsed, codes=codes: codes.append(  # type: ignore[misc]
                        asyncio.run(trainer_module.trainer(parsed)),
                    ),
                )
                self.assertEqual(codes, [expected])
                for word in words:
                    self.assertIn(word, output)


class TestSummaries(CommandTestCase):
    """The end of a session, and of a step of a routine."""

    options = Namespace(
        cube=3, free_play=False, show_doctor=False, show_stats=True,
        method='cfop',
    )

    def summary(self, action: Callable[[], object]) -> str:
        """
        Read a summary on a large terminal.

        Returns:
            The output.

        """
        return self.written(
            'term_timer.interface.stats.SCREEN', action, 140,
        )

    def test_session(self) -> None:
        """The session comes first, then the round, each with its curve."""
        output = self.summary(lambda: print_session_summary(
            self.options, 'soir', make_solves(10, 11), make_solves(12, 13),
        ))
        self.assertLess(
            output.index('Session 3x3x3'),
            output.index('Current round 3x3x3'),
        )
        self.assertIn('soir · 4 solves', output)
        self.assertIn('soir · 2 solves', output)
        self.assertIn('Last 4', output)
        self.assertIn('Last 2', output)

    def test_free_play(self) -> None:
        """A free play has no session to name."""
        options = Namespace(**{**vars(self.options), 'free_play': True})
        output = self.summary(lambda: print_session_summary(
            options, '', make_solves(10, 11), [],
        ))
        self.assertIn('Free play round 3x3x3', output)
        self.assertIn('─ 2 solves ─', output)

    def test_step(self) -> None:
        """A step tells its solves when it wants to, and has several."""
        for shown, seconds, told in (
                (True, (10, 11), True), (True, (10,), False),
                (False, (10, 11), False),
        ):
            options = Namespace(**{**vars(self.options), 'show_stats': shown})
            output = self.summary(lambda options=options, seconds=seconds: (  # type: ignore[misc]
                print_step_summary(options, 'soir', make_solves(*seconds))
            ))
            self.assertEqual('soir · 2 solves' in output, told)
