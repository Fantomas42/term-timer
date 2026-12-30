"""Tests for the screens of the dailies, of the ghosts, of their attempts."""
import asyncio
import re
from contextlib import ExitStack
from datetime import date
from datetime import timedelta
from io import StringIO
from typing import Final
from unittest.mock import patch

from rich.console import Console

from term_timer.annotations import GhostReport
from term_timer.arguments import get_parser
from term_timer.client import review as review_module
from term_timer.client.review import daily_subject
from term_timer.client.review import ghost_subject
from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.interface import stats as stats_module
from term_timer.interface.design.screen import Screen
from term_timer.interface.screens.attempts import Attempt
from term_timer.interface.screens.attempts import AttemptsView
from term_timer.interface.screens.attempts import draw_attempts
from term_timer.interface.screens.attempts import plain_attempts
from term_timer.interface.screens.daily import draw_dailies
from term_timer.interface.screens.daily import plain_dailies
from term_timer.interface.screens.ghosts import draw_ghosts
from term_timer.interface.screens.ghosts import plain_ghosts
from term_timer.scripts.commands import daily as daily_module
from term_timer.scripts.commands import ghost as ghost_module
from term_timer.solve import Solve
from term_timer.stats import DailySummary
from term_timer.tests.consultation import DirectConsultation
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import THEMES
from term_timer.tests.test_interface_screens import CommandTestCase
from term_timer.tests.test_interface_screens import ScreenTestCase
from term_timer.tests.writing import save_solves

KEY: Final = '79ea140539ce9a4d'


def rows_of(lines: list[str]) -> list[list[str]]:
    """
    Split the lines of a file into cells.

    Returns:
        The cells of each line.

    """
    return [re.split(r' {2,}', line.strip()) for line in lines]


class TestAttemptsScreen(ScreenTestCase):
    """The attempts made on a scramble."""

    @staticmethod
    def view(*times: float, flags: str = '') -> AttemptsView:
        """
        Make attempts, a time of zero being a DNF.

        Returns:
            What the screen shows.

        """
        return AttemptsView(3, [
            Attempt(
                rank, int(time * SECOND), 1_700_000_000 + 60 * rank,
                (flags if rank == len(times) else '') if time else DNF,
                f'http://localhost/{ rank }/',
            )
            for rank, time in enumerate(times, 1)
        ], 'term-timer daily -d 2026-12-21')

    def test_many(self) -> None:
        """Every attempt has its line, its signs and its bar."""
        view = self.view(20, 0, 10, 15, flags=PLUS_TWO)
        for width, text in self.draw_all(
                lambda theme, width: draw_attempts(view, theme, width),
        ).items():
            lines = [
                line.strip('│ ') for line in text.splitlines()
                if re.match(r'\W*#\d', line)
            ]
            self.assertEqual(len(lines), 4, width)
            for line, start in zip(lines, (
                    r'#1  00:20\.000  ▼ +\d{4}-', r'#2  +DNF +\d{4}-',
                    r'#3  00:10\.000  ▲ +\d{4}-',
                    r'#4  00:15\.000  \+2  \d{4}-',
            ), strict=True):
                self.assertRegex(line, start)
            bars = [line.count('━') for line in lines]
            self.assertEqual(bars[1], 0)
            self.assertAlmostEqual(bars[2], bars[0] / 2, delta=1)
            self.assertIn(
                'detail: term-timer daily -d 2026-12-21 -n 4', text,
            )

    def test_plain(self) -> None:
        """The signs are words."""
        lines = plain_attempts(self.view(20, 0, 10, 15, flags=PLUS_TWO))

        self.assertEqual(lines[0], '# attempts, 3x3x3, 4 attempts')
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(
            [[row[0], row[1], row[-1]] for row in rows_of(lines[1:])],
            [
                ['#', 'Time', 'Flag'], ['1', '00:20.000', 'worst'],
                ['2', 'DNF', '-'], ['3', '00:10.000', 'best'],
                ['4', '00:15.000', '+2'],
            ],
        )

    def test_lone(self) -> None:
        """An attempt alone, or with a DNF, is compared to nothing."""
        for times in ((12.,), (0.,), (12., 0.)):
            with self.subTest(times):
                view = self.view(*times)
                text = '\n'.join(
                    line.plain for line in draw_attempts(view, THEMES[0], 100)
                )
                self.assertNotIn('━', text)
                self.assertNotIn('▼', text)

    def test_links(self) -> None:
        """An attempt leads to its page, when it has one."""
        view = self.view(10)
        for url in ('http://localhost/1/', ''):
            shown = view._replace(attempts=[
                view.attempts[0]._replace(url=url),
            ])
            links = {
                span.style.link
                for line in draw_attempts(shown, THEMES[0], 100)
                for span in line.spans
                if not isinstance(span.style, str) and span.style.link
            }
            self.assertEqual(links, {url} if url else set())

    def test_no_command(self) -> None:
        """Without a command leading to the detail, none is told."""
        view = self.view(20, 10)._replace(command='')
        for text in self.draw_all(
                lambda theme, width: draw_attempts(view, theme, width),
        ).values():
            self.assertNotIn('detail', text)
            self.assertIn('00:10.000', text)


class TestDailiesScreen(ScreenTestCase):
    """The attendance and the last days."""

    @staticmethod
    def summary(
            first: date, count: int, today: date, *, step: int = 1,
    ) -> DailySummary:
        """
        Sum up days played regularly.

        Returns:
            The summary.

        """
        return DailySummary.from_days(3, [
            {
                'date': (first + timedelta(days=index * step)).isoformat(),
                'times': [(20 + index % 9) * SECOND] * (1 + index % 7),
            }
            for index in range(count)
        ], today)

    def test_across_years(self) -> None:
        """Nothing is lost, whatever the width, over two years."""
        summary = self.summary(date(2026, 11, 20), 60, date(2027, 1, 18))
        shown = (
            '60', 'per day', '2026-11-20', '60 days 100.00% played',
            '2026-11-20 → 2027-01-18', '2027-01-18 today',
            '00:20.000', '00:28.000', '✓ daily done', 'Attendance',
            '2027-01-05', '2027-01-18',
        )
        for width, text in self.draw_all(
                lambda theme, width: draw_dailies(summary, theme, width),
        ).items():
            for words in shown:
                self.assertIn(words, text, width)
            self.assertRegex(text, r'N +D +J ')
            # Only the last ones are listed
            self.assertNotIn('2027-01-04', text)

        lines = plain_dailies(summary)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(lines[0], '# daily, 3x3x3')
        self.assertIn('Today   done', lines)
        days = lines[lines.index('') + 2:]
        self.assertEqual(len(days), 60)
        self.assertEqual(
            rows_of(days[:1]),
            [['2026-11-20', 'Fri', '1', '00:20.000', '00:20.000']],
        )

    def test_pending(self) -> None:
        """A streak broken, and a daily still to be done."""
        first = date(2026, 5, 17)
        for today, ago, streak in (
                (date(2026, 5, 18), '1 day ago', '1 day'),
                (date(2026, 5, 20), '3 days ago', '0 days'),
        ):
            with self.subTest(today):
                summary = self.summary(first, 1, today)
                text = '\n'.join(
                    line.plain for line in draw_dailies(
                        summary, THEMES[0], 100,
                    )
                )
                self.assertIn('◌ daily pending', text)
                self.assertIn(f'2026-05-17 { ago }', text)
                self.assertRegex(text, rf'Streak  { streak }\b')
                self.assertIn('Today   pending', plain_dailies(summary))

    def test_links(self) -> None:
        """A day leads to its page."""
        summary = self.summary(date(2026, 5, 17), 1, date(2026, 5, 17))
        links = {
            span.style.link
            for line in draw_dailies(summary, THEMES[0], 140)
            for span in line.spans
            if not isinstance(span.style, str) and span.style.link
        }

        self.assertEqual(len(links), 1)
        self.assertTrue(links.pop().endswith('/daily/3/2026-05-17/'))


class TestGhostsScreen(ScreenTestCase):
    """The ghost library."""

    GHOSTS: Final[tuple[GhostReport, ...]] = (
        {
            'key': KEY, 'id': 500, 'date': 1, 'best': 26 * SECOND,
            'attempts': 4,
            'scramble': "F R' F' U' D2 B' L F U' F L' U F2 U' F2 B2 L2 D2",
        },
        {
            'key': '70a24605fcc37a21', 'id': None, 'date': 2, 'best': 0,
            'attempts': 12, 'scramble': "R U R' U'",
        },
    )

    def test_library(self) -> None:
        """The scramble goes next to its row, or under it, but whole."""
        places = set()
        for width, text in self.draw_all(
                lambda theme, width: draw_ghosts(
                    self.GHOSTS, 3, 'session a', theme, width,
                ),
        ).items():
            flat = re.sub(r'[\s│]+', ' ', text)
            for words in (
                    '#500 79ea1405 00:26.000 4 ', '— 70a24605 DNF 12 ',
                    self.GHOSTS[0]['scramble'], '2 scrambles',
                    '# in session a', 'term-timer ghost KEY',
            ):
                self.assertIn(words, flat, width)
            self.assertNotIn(KEY, text)
            places.add('Scramble' in text)
        self.assertEqual(places, {True, False})

    def test_plain(self) -> None:
        """A file has the whole keys."""
        lines = plain_ghosts(self.GHOSTS, 3, '')

        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(lines[0], '# ghosts, 3x3x3')
        self.assertEqual(rows_of(lines[1:]), [
            ['#', 'Key', 'To beat', 'Attempts', 'Scramble'],
            ['500', KEY, '00:26.000', '4', self.GHOSTS[0]['scramble']],
            ['-', '70a24605fcc37a21', 'DNF', '12', "R U R' U'"],
        ])
        self.assertEqual(
            plain_ghosts(self.GHOSTS, 2, 'session a')[0],
            '# ghosts, 2x2x2, # in session a',
        )

    def test_no_scramble(self) -> None:
        """A ghost whose scramble is not known has no line under it."""
        first, second = self.GHOSTS
        ghosts: list[GhostReport] = [first, {**second, 'scramble': ''}]
        narrow = min(self.draw_all(
            lambda theme, width: draw_ghosts(ghosts, 3, '', theme, width),
        ).items())[1].splitlines()
        whole = min(self.draw_all(
            lambda theme, width: draw_ghosts(
                self.GHOSTS, 3, '', theme, width,
            ),
        ).items())[1].splitlines()

        self.assertEqual(len(narrow), len(whole) - 1)


class TestSubjects(ScreenTestCase):
    """What a scramble is called."""

    def test_daily(self) -> None:
        """The command says the cube when it is not the usual one."""
        self.assertEqual(daily_subject('2026-12-21', 3), (
            'Daily 2026-12-21', 'daily 2026-12-21',
            'term-timer daily -d 2026-12-21',
        ))
        self.assertEqual(
            daily_subject('2026-12-21', 2).command,
            'term-timer daily -d 2026-12-21 -c 2',
        )

    def test_ghost(self) -> None:
        """A file has the whole key, once."""
        self.assertEqual(ghost_subject(KEY, '#500', 3), (
            'Ghost #500', f'ghost { KEY } (#500)',
            'term-timer ghost 79ea1405',
        ))
        self.assertEqual(
            ghost_subject(KEY, KEY[:8], 3)[:2],
            ('Ghost 79ea1405', f'ghost { KEY }'),
        )


class TestRaceCommands(CommandTestCase):
    """The consultations of ``daily`` and of ``ghost``."""

    DAY: Final = '2026-12-21'

    def run_race(self, *arguments: str, width: int = 0) -> tuple[int, str]:
        """
        Run a command.

        Returns:
            Its exit code and its output.

        """
        options = get_parser().parse_args(arguments)
        options.show_time_graph = True
        module, command = {
            'daily': (daily_module, daily_module.daily),
            'ghost': (ghost_module, ghost_module.ghost),
        }[arguments[0]]

        output = StringIO()
        screen = Screen(Console(
            file=output, force_terminal=bool(width), width=width or 80,
            color_system=None,
        ))
        with ExitStack() as patches:
            for target in (module, review_module, stats_module):
                patches.enter_context(patch.object(target, 'SCREEN', screen))
            patches.enter_context(patch.object(
                module, 'Consultation', DirectConsultation(self.directory),
            ))
            code = asyncio.run(command(options))

        return code, output.getvalue()

    def save(self, kind: str, name: str, *seconds: float) -> None:
        """Store attempts, a time of zero being a DNF."""
        directory = self.directory / kind
        directory.mkdir(exist_ok=True)
        save_solves(3, name, [
            Solve(
                1_700_000_000 + 60 * rank, int((time or 9) * SECOND), 'F R U',
                '' if time else DNF,
            )
            for rank, time in enumerate(seconds)
        ], directory=directory)

    def test_nothing(self) -> None:
        """A sentence, and the command to run."""
        for arguments, said in (
                (('daily', '-l'), 'No daily solved yet. term-timer daily'),
                (
                    ('daily', '-r', '-d', self.DAY, '-c', '2'),
                    (
                        f'No solve recorded for daily { self.DAY }. '
                        f'term-timer daily -d { self.DAY } -c 2'
                    ),
                ),
                (('ghost', '-l'), 'No ghost recorded yet. term-timer ghost ID'),
                (('ghost', '1', '-r'), 'Invalid solve #1 term-timer list'),
                (
                    ('ghost', 'ffff', '-r'),
                    'Invalid scramble key ffff term-timer ghost -l',
                ),
        ):
            with self.subTest(arguments):
                self.assertEqual(
                    self.run_race(*arguments), (1, f'{ said }\n'),
                )

    def test_only_dnf(self) -> None:
        """A daily never solved is no day played, and no error."""
        self.save('daily', self.DAY, 0)

        self.assertEqual(
            self.run_race('daily', '-l'),
            (0, 'No daily solved yet. term-timer daily\n'),
        )

    def test_review(self) -> None:
        """The parts of a review follow each other, told as attempts."""
        self.save('daily', self.DAY, 20, 30)
        self.save('ghosts', KEY, 20, 30)
        for arguments, title, name in (
                (
                    ('daily', '-r', '-d', self.DAY),
                    f'Daily { self.DAY } 3x3x3', f'daily { self.DAY }',
                ),
                (
                    ('ghost', KEY[:4], '-r'),
                    'Ghost 79ea1405 3x3x3', f'ghost { KEY }',
                ),
        ):
            with self.subTest(name):
                code, text = self.run_race(*arguments, width=100)
                self.assertEqual(code, 0)
                self.assertEqual(
                    re.findall(r'╭─ ● (.*?) ─', text),
                    [title, 'Attempts', 'Tendency 3x3x3'],
                )
                self.assertEqual(text.count('2 attempts ─╯'), 2)
                self.assertNotIn('solves', text)

                code, text = self.run_race(*arguments)
                self.assertEqual(code, 0)
                self.assertNotRegex(text, DRAWN)
                self.assertEqual(re.findall(r'^#.*,.*$', text, re.MULTILINE), [
                    f'# { name }, 3x3x3, one scramble',
                    '# attempts, 3x3x3, 2 attempts', '# tendency, 3x3x3',
                ])
                self.assertEqual(text.count('\n\n# '), 2)
                self.assertNotIn('\n\n\n', text)

    def test_lone_attempt(self) -> None:
        """A single attempt has no trend, and nothing is left blank."""
        self.save('daily', self.DAY, 20)
        code, text = self.run_race('daily', '-r', '-d', self.DAY)

        self.assertEqual(code, 0)
        self.assertNotIn('tendency', text)
        self.assertFalse(text.endswith('\n\n'))

    def test_unknown_attempt(self) -> None:
        """A wrong number among others takes nothing from them."""
        self.save('daily', self.DAY, 20, 30)
        code, text = self.run_race(
            'daily', '-d', self.DAY, '-n', '1', '9', '2',
        )

        self.assertEqual(code, 1)
        self.assertEqual(
            re.findall(r'^# detail.*|^Invalid.*', text, re.MULTILINE),
            [
                '# detail, 3x3x3, #1', 'Invalid solve #9',
                '# detail, 3x3x3, #2',
            ],
        )

    def test_selection(self) -> None:
        """The library tells where its ranks come from, if it was asked."""
        self.save('ghosts', KEY, 20)

        self.assertIn(
            '# ghosts, 3x3x3\n', self.run_race('ghost', '-l')[1],
        )
        self.assertIn(
            '# ghosts, 3x3x3, # in session a\n',
            self.run_race('ghost', '-l', '-u', 'a')[1],
        )
