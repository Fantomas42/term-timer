"""Tests for the screens of the consultations, and what they ask for."""
import asyncio
import re
import unittest
from argparse import Namespace
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import Final
from unittest.mock import patch

from rich.console import Console
from rich.style import Style
from rich.text import Text

from term_timer.annotations import SessionReport
from term_timer.arguments import get_parser
from term_timer.client.summary import print_session_summary
from term_timer.client.summary import print_step_summary
from term_timer.constants import DNF
from term_timer.constants import SECOND
from term_timer.formatter import cube_name
from term_timer.formatter import plural
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.empty import draw_empty
from term_timer.interface.screens.empty import plain_empty
from term_timer.interface.screens.sessions import draw_sessions
from term_timer.interface.screens.sessions import plain_sessions
from term_timer.interface.screens.stats import averages
from term_timer.interface.screens.stats import distance
from term_timer.interface.screens.stats import draw_stats
from term_timer.interface.screens.stats import facts
from term_timer.interface.screens.stats import plain_stats
from term_timer.scripts.commands import tools as tools_module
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
    """The commands ``stats`` and ``index``."""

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
