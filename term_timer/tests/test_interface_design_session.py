"""Tests for the door during a session: what is pinned, what lives."""
import asyncio
import io
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Sequence
from contextlib import contextmanager
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Final
from typing import override
from unittest.mock import MagicMock
from unittest.mock import Mock
from unittest.mock import patch

from rich.console import Console
from rich.text import Text

from term_timer.client.keyboard import Key
from term_timer.interface.design import session as demonstration
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.screen import FRAME
from term_timer.interface.design.screen import Drawing
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.screen import last_text
from term_timer.interface.design.session import Demonstration
from term_timer.interface.design.theme import TerminalTheme
from term_timer.tests.terminal import Emulator
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.terminal import Watched

BASH: Final = shutil.which('bash')

DEMONSTRATION: Final = ('-m', 'term_timer.interface.design', 'session')


class Window(Watched):
    """A terminal in memory, showing what it is written."""

    def __init__(self, rows: int = 20, columns: int = 60) -> None:
        """
        Open the window.

        Args:
            rows: Its height.
            columns: Its width.

        """
        super().__init__()
        self.emulator = Emulator(rows, columns)
        self.writes: list[str] = []

    @override
    def write(self, text: str) -> int:
        """
        Show a text.

        Returns:
            Its length.

        """
        self.writes.append(text)
        self.emulator.feed(text)
        return len(text)

    @override
    def fileno(self) -> int:
        """
        Stand for a descriptor.

        Returns:
            Any number.

        """
        return 1

    def size(self, _: int = 1) -> os.terminal_size:
        """
        Tell the size of the window.

        Returns:
            The size.

        """
        return os.terminal_size((self.emulator.columns, self.emulator.rows))

    def answer(self, screen: Screen) -> None:
        """Tell the door where the cursor is, as long as it asks."""
        screen.listened = True
        screen.refresh()
        while self.emulator.answers and screen.region:
            screen.region.locate(self.emulator.answers.pop(0))

    @property
    def lines(self) -> list[str]:
        """What is written, the history included, blank lines left out."""
        return [line for line in self.emulator.lines if line]


def footer(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Draw a line of keys, and a bar as wide as the terminal.

    Returns:
        The lines.

    """
    return [
        Text('q Quit', theme.style('dim')),
        Text('BAR'.ljust(width - 1) + '|', theme.bar_fill),
    ]


def block(*lines: str) -> Drawing:
    """
    Make a living block.

    Returns:
        What draws it.

    """
    return lambda _theme, _width: [Text(line) for line in lines]


def solve(state: str, rows: int = 10) -> Drawing:
    """
    Make a living frame.

    Returns:
        What draws it.

    """
    return lambda theme, width: living_frame(
        theme, 'Solve', [f'row { row }' for row in range(rows - 1)],
        width, state=state,
    )


@contextmanager
def opened(
        window: Window, draw: Drawing = footer,
) -> Generator[Screen]:
    """
    Open a session in a window.

    Yields:
        The door.

    """
    with (
            patch(
                'term_timer.interface.design.screen.os.get_terminal_size',
                window.size,
            ),
            redirect_stdout(window), redirect_stderr(window),
    ):
        screen = Screen(Console(
            highlighter=None, force_terminal=True, color_system='truecolor',
        ))
        with screen.session(draw):
            yield screen


class TestPinned(unittest.TestCase):
    """The footer stays, everything else scrolls."""

    def test_lines(self) -> None:
        """Three hundred lines end in the history, whole and in order."""
        window = Window()
        window.write('$ solve\n')
        wanted = [f'line { index } { "x" * (index % 90) }|'
                  for index in range(300)]
        with opened(window) as screen:
            self.assertTrue(screen.pinned)
            self.assertEqual(window.emulator.visible[0], '$ solve')
            for index, line in enumerate(wanted):
                if index % 3 == 0:
                    screen.show([line])
                elif index % 3 == 1:
                    print(line)  # ruff: ignore[print]
                else:
                    print(line, file=sys.stderr)  # ruff: ignore[print]
                self.assertEqual(
                    [row[:3] for row in window.emulator.visible[-2:]],
                    ['q Q', 'BAR'],
                )
            self.assertFalse(window.emulator.cursor)

        self.assertEqual(
            ''.join(window.lines), ''.join(['$ solve', *wanted]),
        )
        self.assertTrue(window.emulator.cursor)
        self.assertTrue(window.emulator.wrap)
        self.assertEqual(window.emulator.bottom, 19)

    def test_changes(self) -> None:
        """A frame is one write of what changed, and nothing otherwise."""
        window = Window()
        with opened(window) as screen:
            screen.live(block('time 1', 'still'))
            window.writes.clear()
            screen.live(block('time 1', 'still'))
            screen.refresh()
            self.assertEqual(window.writes, [])

            screen.live(block('time 2', 'still'))
            self.assertEqual(len(window.writes), 1)
            self.assertTrue(window.writes[0].startswith(FRAME))
            self.assertNotIn('still', window.writes[0])
            self.assertLess(len(window.writes[0]), 90)

    def test_painted_during_a_write(self) -> None:
        """What is painted while lines are shown is not mixed with them."""
        window = Window()
        numbers = count()
        with opened(window) as screen:
            screen.live(lambda _, width: [
                Text(f'time { next(numbers) } in { width }'),
            ])
            screen.show(['one'])
            window.answer(screen)
            # The size changes, the signal being still on its way
            window.emulator.resize(20, 50)
            screen.show(['two', 'three'])
            screen.show(['four'])
            seen = window.lines
            self.assertEqual(seen[:4], ['one', 'two', 'three', 'four'])
            self.assertRegex(seen[4], r'^time \d+ in 50$')
            self.assertEqual(seen[5], 'q Quit')
            self.assertRegex(seen[6], r'^BAR +\|$')
            self.assertEqual(len(seen), 7)

    def test_threads(self) -> None:
        """A thread showing lines does not wait for one drawing, forever."""
        window = Window()
        with opened(window) as screen:
            def show() -> None:
                for index in range(1500):
                    screen.show([f'line { index }'])

            def draw() -> None:
                for index in range(1500):
                    screen.live(block(f'time { index }'))

            threads = [
                threading.Thread(target=work, daemon=True)
                for work in (show, draw)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(15)
            stuck = any(thread.is_alive() for thread in threads)
            if stuck:
                # Giving the terminal back would wait too
                screen.region = None
            self.assertFalse(stuck)
            screen.live(None)

        self.assertEqual(
            window.lines, [f'line { index }' for index in range(1500)],
        )

    def test_writing_drawing(self) -> None:
        """A drawing writes nothing: it is told, rather than looping."""
        def draw(_theme: TerminalTheme, _width: int) -> list[Text]:
            print('stray')  # ruff: ignore[print]
            return []

        window = Window()
        with (
                self.assertRaisesRegex(RuntimeError, 'drawing'),
                opened(window) as screen,
        ):
            screen.live(draw)

        self.assertEqual(window.lines, [])

    def test_controls(self) -> None:
        """A tab and a page break do not move what lives."""
        window = Window()
        with opened(window) as screen:
            screen.live(block('time'))
            for index in range(30):
                print(f'{ index }\ta\x0bb\x0cc' + '\t' * 7 + 'end')  # ruff: ignore[print]
            text = '\n'.join(window.lines)
            self.assertEqual(text.count('end'), 30)
            self.assertEqual(text.count('time'), 1)
            self.assertEqual(text.count('BAR'), 1)

    def test_footer(self) -> None:
        """The footer takes and leaves rows, no line being lost."""
        window = Window()
        rows = 1

        def keys(theme: TerminalTheme, width: int) -> list[Text]:
            return [Text(f'key { row }') for row in range(rows)] \
                + footer(theme, width)

        with opened(window, keys) as screen:
            for index in range(40):
                rows = 1 + index % 4
                screen.refresh()
                screen.show([f'line { index }'])
                self.assertEqual(
                    '\n'.join(window.emulator.visible).count('key'), rows,
                )

        self.assertEqual(
            window.lines, [f'line { index }' for index in range(40)],
        )

    def test_low(self) -> None:
        """Nothing is pinned under ten rows, and it comes back."""
        window = Window(rows=9)
        with opened(window) as screen:
            screen.live(solve('running', 3))
            for index in range(20):
                screen.show([f'line { index }'])
            self.assertFalse(screen.pinned)
            self.assertNotIn('BAR', '\n'.join(window.lines))

            window.emulator.resize(12, 60)
            screen.refresh()
            self.assertTrue(screen.pinned)
            screen.settle()

        self.assertEqual(window.lines, [
            *(f'line { index }' for index in range(20)),
            '── ● Solve   running', 'row 0', 'row 1',
        ])

    def test_redirected(self) -> None:
        """A file receives the lines, and a block once it is settled."""
        output = io.StringIO()
        with redirect_stdout(output):
            screen = Screen()
            with screen.session(footer):
                self.assertFalse(screen.pinned)
                screen.refresh()
                screen.live(block('time 1'))
                screen.live(block('time 2'))
                screen.show(['above'])
                screen.settle()
                screen.settle()
                screen.live(block('drawn'))
                screen.settle(lambda: ['plain'])

        self.assertEqual(output.getvalue(), 'above\ntime 2\nplain\n')

    def test_answer_nobody_waits_for(self) -> None:
        """A place told without being asked for changes nothing."""
        window = Window()
        with opened(window) as screen:
            region = screen.region
            assert region is not None  # ruff: ignore[assert]
            region.asked = None
            before = region.free
            region.locate(3)
            self.assertEqual(region.free, before)
            self.assertTrue(region.writable())
            self.assertEqual(region.fileno(), window.fileno())


class TestLiving(unittest.TestCase):
    """The block written over in place."""

    def test_settled(self) -> None:
        """It stays under the lines, changes its height, then stays."""
        window = Window()
        with opened(window) as screen:
            for turn in range(12):
                for height in (3, 8, 5):
                    screen.live(solve('running', height))
                    screen.show([f'line { turn } { height }'])
                    text = '\n'.join(window.lines)
                    self.assertEqual(text.count('running'), 1)
                    self.assertEqual(text.count('row'), turn + height - 1)
                screen.live(block('row ended'))
                screen.settle()
            screen.live(block('erased'))
            screen.live(None)

        self.assertEqual(window.lines, [
            line for turn in range(12) for line in (
                f'line { turn } 3', f'line { turn } 8', f'line { turn } 5',
                'row ended',
            )
        ])

    def test_higher_than_the_terminal(self) -> None:
        """Its start joins the history once, and does not move any more."""
        window = Window(rows=12)
        rows = [f'row { index }' for index in range(30)]
        with opened(window) as screen:
            for state in ('a', 'b', 'c'):
                screen.live(block(*rows, state))
                print('question', end='')  # ruff: ignore[print]
            self.assertEqual(window.lines[-3], 'c')
            screen.settle()

        self.assertEqual(window.lines, [*rows, 'c', 'question' * 3])

    def test_too_wide(self) -> None:
        """A line too wide is cut while it lives, whole once settled."""
        window = Window()
        with opened(window) as screen:
            screen.live(block('x' * 80, 'next'))
            self.assertEqual(window.lines[:2], ['x' * 60, 'next'])
            screen.settle()

        self.assertEqual(window.lines, ['x' * 60, 'x' * 20, 'next'])

    def test_tick(self) -> None:
        """The time moves on, alone: its block is not even asked for."""
        window = Window()
        time = ['00:01.0']
        drawn = count()

        def draw(_theme: TerminalTheme, _width: int) -> list[Text]:
            next(drawn)
            return [Text('step 00:01.0'), Text(f'Go { time[0] } on')]

        with opened(window) as screen:
            screen.live(draw, time[0])
            former = next(drawn)
            for time[0] in ('00:01.1', '00:01.2'):
                window.writes.clear()
                screen.tick(time[0])
            self.assertEqual(next(drawn), former + 1)
            self.assertNotIn('step', ''.join(window.writes))
            self.assertEqual(
                window.emulator.visible[:2],
                ['step 00:01.0', 'Go 00:01.2 on'],
            )
            # A longer time, a block without it, or another window
            for time[0], shown in (
                    ('01:00:01.2', '01:00:01.2'), ('01:00:01.3', '01:00:01.3'),
            ):
                screen.tick(time[0])
                self.assertEqual(window.emulator.visible[1], f'Go { shown } on')
            window.emulator.resize(12, 40)
            time[0] = '01:00:01.4'
            screen.tick(time[0])
            self.assertIn('Go 01:00:01.4 on', window.lines)
            screen.settle()
            screen.live(block('nothing'))
            screen.tick('01:00:01.5')
            self.assertNotIn('01:00:01.5', ''.join(window.lines))

    def test_left_alive(self) -> None:
        """What still lives at the end is kept, a failure included."""
        window = Window()
        with self.assertRaises(ZeroDivisionError), opened(window) as screen:
            screen.live(block('time 1'))
            screen.live(lambda _, width: [Text(str(width // 0))])

        self.assertEqual(window.lines, ['time 1'])


class TestResized(unittest.TestCase):
    """The window changes its size, before saying so."""

    def play(
            self, sizes: Sequence[tuple[int, int]], rows: int = 10,
    ) -> Window:
        """
        Let lines and solves come while the size changes.

        Args:
            sizes: The heights and the widths, one after the other.
            rows: Height of the solves.

        Returns:
            The window, the session being over.

        """
        window = Window(30, 100)
        # Where the cursor is at the opening is only sure at the bottom
        window.write('before\n' * 30)
        number = 0
        with opened(window) as screen:
            for turn, size in enumerate([(30, 100)] * 4 + [*sizes]):
                screen.live(solve(f'running { turn }', rows))
                window.emulator.resize(*size)
                if turn % 2:
                    screen.live(solve(f'running { turn }', rows))
                assert screen.region is not None  # ruff: ignore[assert]
                screen.region.update(footer=True, moved=True)
                self.assertEqual(
                    '\n'.join(window.lines).count('BAR'),
                    int(size[0] >= 10), size,
                )
                for _ in range(3):
                    number += 1
                    screen.show([f'line { number }'])
                screen.live(solve(f'ended { turn }', rows))
                screen.settle()

        self.assertEqual(
            re.findall(r'line \d+', '\n'.join(window.lines)),
            [f'line { index }' for index in range(1, number + 1)],
        )
        self.assertNotIn('BAR', '\n'.join(window.lines))

        return window

    def test_dragged(self) -> None:
        """A corner dragged leaves no piece of a frame, nor of the bar."""
        there = [(30 - step, 100 - 3 * step) for step in range(14)]
        window = self.play([*there, *reversed(there)])

        text = '\n'.join(window.lines)
        self.assertNotIn('running', text)
        self.assertEqual(text.count('ended'), 32)
        self.assertEqual(text.count('row 5'), 32)

    def test_jumps(self) -> None:
        """No line is lost, whatever the terminal had to push away."""
        self.play([
            (30, 50), (30, 140), (14, 60), (40, 100), (8, 100), (30, 100),
            (20, 60), (40, 140), (14, 100), (5, 50), (30, 100),
        ])

    def test_opened_at_the_top(self) -> None:
        """The terminal tells where the session starts, once listened to."""
        for sizes in (
                [(30, 90)], [(30, 99 - step) for step in range(12)],
                [(29 - step, 100) for step in range(8)], [(30, 110)],
        ):
            window = Window(30, 100)
            window.write('$ solve\n')
            with opened(window) as screen:
                screen.live(solve('running', 12))
                window.answer(screen)
                for size in sizes:
                    window.emulator.resize(*size)
                    screen.live(solve('running', 12))
                text = '\n'.join(window.lines)
                self.assertEqual(text.count('running'), 1, sizes)
                self.assertEqual(text.count('$ solve'), 1, sizes)
                screen.live(None)

            self.assertEqual(window.lines, ['$ solve'])

    def test_place_asked_again(self) -> None:
        """An answer come too late is not believed."""
        window = Window(30, 100)
        with opened(window) as screen:
            screen.live(solve('running'))
            region = screen.region
            assert region is not None  # ruff: ignore[assert]
            screen.listened = True
            screen.refresh()
            window.emulator.answers.clear()
            screen.show(['one', 'two', 'three'])
            region.locate(1)
            self.assertFalse(region.located)
            window.answer(screen)
            self.assertTrue(region.located)
            self.assertEqual(region.free, 25)

    def test_nobody_listens(self) -> None:
        """Nothing is asked when the answer would be typed in the shell."""
        window = Window()
        with opened(window) as screen:
            screen.live(solve('running'))
            screen.show(['one'])
        self.assertEqual(window.emulator.answers, [])

    def test_back_to_its_size(self) -> None:
        """A region forgotten is taken again, the size being the same."""
        window = Window()
        window.write('before\n' * 20)
        with opened(window) as screen:
            screen.live(solve('running'))
            window.emulator.resize(20, 50)
            window.emulator.resize(20, 60)
            assert screen.region is not None  # ruff: ignore[assert]
            screen.region.update(footer=True, moved=True)
            for index in range(30):
                screen.show([f'line { index }'])
            self.assertEqual('\n'.join(window.lines).count('BAR'), 1)
            self.assertEqual('\n'.join(window.lines).count('running'), 1)


class TestStray(unittest.TestCase):
    """What does not end its line, or does not go through the door."""

    def test_partial(self) -> None:
        """A question is seen at once, above what lives."""
        window = Window()
        with opened(window) as screen:
            screen.live(block('time'))
            print('Sure? ', end='')  # ruff: ignore[print]
            self.assertEqual(window.lines[:2], ['Sure?', 'time'])
            print('yes')  # ruff: ignore[print]
            self.assertEqual(window.lines[:2], ['Sure? yes', 'time'])

    def test_waiting(self) -> None:
        """The message of a wait leaves with it."""
        window = Window()
        with opened(window) as screen:
            with screen.waiting('Aggregating…'):
                self.assertEqual(window.lines[0], '◌ Aggregating…')
                screen.show(['answer'])
                self.assertEqual(window.lines[0], 'answer')
            self.assertEqual(len(window.lines), 3)

        self.assertEqual(window.lines, ['answer'])

    def test_written_over(self) -> None:
        """Only what is seen of a line is kept."""
        for tail, expected in (
                ('a\rbc', 'bc'), ('abc\rd', 'abc\rd'), ('abc\r   \r', ''),
                ('\x1b[1mabc\x1b[0m\r   \rd', 'd'), ('  ', ''),
        ):
            self.assertEqual(last_text(tail).strip(' \r'), expected, tail)

    def test_codes(self) -> None:
        """The bell and the title leave at once, the cursor stays hidden."""
        window = Window()
        with opened(window) as screen:
            window.writes.clear()
            screen.ring()
            screen.title('Solve')
            screen.cursor(visible=True)
            self.assertEqual(window.writes, ['\a', '\x1b]0;Solve\x07'])

    def test_given_back(self) -> None:
        """A region given back is written through, and is not taken twice."""
        window = Window()
        with opened(window) as screen:
            region = screen.region
            assert region is not None  # ruff: ignore[assert]
            screen.live(block('time'))
            with screen.released():
                self.assertEqual(window.lines, [])
                self.assertTrue(window.emulator.cursor)
                self.assertEqual(window.emulator.bottom, 19)
                print('shell')  # ruff: ignore[print]
            self.assertEqual(window.lines[:2], ['shell', 'time'])

            region.take()
            region.release()
            window.writes.clear()
            region.release()
            screen.refresh()
            self.assertEqual(window.writes, [])

        self.assertIsNone(screen.region)
        self.assertEqual(window.lines, ['shell', 'time'])

    def test_window_closed(self) -> None:
        """A terminal gone does not end the session."""
        window = Window()
        with opened(window) as screen:
            with (
                    patch.object(window, 'write', side_effect=OSError),
                    patch(
                        'term_timer.interface.design.screen.discard',
                    ) as discard,
            ):
                screen.show(['nowhere'])
            discard.assert_called_once_with(window)
            screen.show(['somewhere'])

        self.assertIn('somewhere', window.lines)

    def test_hidden_cursor(self) -> None:
        """A shell finds its cursor, hidden by an older display."""
        with redirect_stdout(Watched()) as output:
            screen = Screen()
            screen.cursor(visible=False)
            with screen.released():
                self.assertTrue(output.getvalue().endswith('h'))
            self.assertTrue(output.getvalue().endswith('l'))


class DemonstrationTestCase(unittest.TestCase):
    """The demonstration, in a terminal of its own."""

    def start(
            self, *options: str, program: tuple[str, ...] = DEMONSTRATION,
    ) -> PseudoTerminal:
        """
        Start it.

        Returns:
            Its terminal.

        """
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        terminal = PseudoTerminal(
            [*options], Path(home.name), program=program,
        )
        self.addCleanup(terminal.close)

        return terminal

    def check_given_back(self, terminal: PseudoTerminal) -> None:
        """Check that nothing is left of the footer nor of the region."""
        self.assertNotIn('SOLVE', terminal.text)
        self.assertTrue(terminal.clean)
        self.assertEqual(
            terminal.emulator.bottom, terminal.emulator.rows - 1,
        )
        numbers = re.findall(r'^L(\d+)', terminal.text, re.MULTILINE)
        self.assertEqual(
            [int(number) for number in numbers],
            list(range(1, len(numbers) + 1)),
        )


class TestScript(unittest.TestCase):
    """The demonstration, out of a terminal."""

    @staticmethod
    def play(keyboard: MagicMock, *, crash: bool = False) -> tuple[int, str]:
        """
        Play it as fast as it goes.

        Returns:
            Its exit code, and what it showed.

        """
        shown: list[str] = []
        door = MagicMock(pinned=False)
        door.show.side_effect = shown.extend
        with (
                patch.object(demonstration, 'SCREEN', door),
                patch.object(demonstration, 'Keyboard', keyboard),
                patch.object(demonstration, 'REFRESH', 0),
                # A system without a signal for the window closed
                patch.object(
                    demonstration, 'signal', SimpleNamespace(SIGINT=2),
                ),
                patch.object(
                    asyncio.SelectorEventLoop, 'add_signal_handler',
                    create=True,
                ),
        ):
            code = asyncio.run(
                Demonstration(0, 0, 0, crash=crash).run(),
            )

        return code, '\n'.join(shown)

    def test_whole(self) -> None:
        """It goes to its end, and says that the cube left."""
        code, shown = self.play(MagicMock())

        self.assertEqual(code, 0)
        self.assertIn('The cube is gone', shown)
        self.assertIn('R50 result', shown)
        self.assertNotIn('Stopped.', shown)

    def test_crash(self) -> None:
        """It fails when it is asked to."""
        with self.assertRaisesRegex(RuntimeError, 'crash asked for'):
            self.play(MagicMock(
                return_value=MagicMock(__exit__=Mock(return_value=False)),
            ), crash=True)

    def test_keys(self) -> None:
        """Only its key stops it."""
        for char, stopped in (('x', False), ('q', True)):
            def press(
                    typed: Callable[[Key], None], _: object, char: str = char,
            ) -> MagicMock:
                typed(Key(char, 0))
                return MagicMock(__exit__=Mock(return_value=False))

            with self.subTest(char):
                _, shown = self.play(MagicMock(side_effect=press))
                self.assertEqual('Stopped.' in shown, stopped)


class TestEnds(DemonstrationTestCase):
    """The terminal is given back whatever happens."""

    def test_signals(self) -> None:
        """Ctrl+C, a termination and a window closed."""
        endings: tuple[Callable[[PseudoTerminal], None], ...] = (
            lambda terminal: terminal.press('\x03'),
            lambda terminal: terminal.signal(signal.SIGTERM),
            lambda terminal: terminal.signal(signal.SIGHUP),
            lambda terminal: terminal.press('q'),
        )
        terminals = [self.start('--pause', '0.2') for _ in endings]
        for terminal, end in zip(terminals, endings, strict=True):
            terminal.wait('L030')
            end(terminal)
            terminal.wait('Stopped.')
            self.assertEqual(terminal.leave(), 0)
            self.check_given_back(terminal)

    def test_window_closed(self) -> None:
        """Nothing is left to write when the process exits."""
        terminal = self.start('--pause', '0.2')
        terminal.wait('L030')
        terminal.hang_up()
        self.assertEqual(terminal.process.wait(10), 0)

    def test_failure(self) -> None:
        """The whole trace is written, once the terminal is given back."""
        terminal = self.start('--pause', '0.05', '--crash')
        self.assertEqual(terminal.leave(), 1)
        self.assertIn('Traceback (most recent call last)', terminal.text)
        self.assertIn('RuntimeError: crash asked for', terminal.text)
        self.check_given_back(terminal)

    def test_resized(self) -> None:
        """The signal alone is enough to draw a screen at rest again."""
        terminal = self.start('--pause', '0', '--lines', '0')
        terminal.wait('R50')
        terminal.wait('Save & quit')
        terminal.resize(30, 80)
        deadline = time.monotonic() + 10
        while (
                not terminal.lines[-1].endswith('gyro')
                or len(terminal.lines[-1]) != 79
        ):
            self.assertLess(time.monotonic(), deadline, terminal.text)
            time.sleep(0.01)
        self.assertEqual(terminal.text.count('SOLVE'), 1)

    @unittest.skipUnless(BASH, 'it takes a shell to suspend a program')
    def test_suspended(self) -> None:
        """A shell finds its terminal on Ctrl+Z, the session on ``fg``."""
        shell = (
            'import os, sys;'
            f'os.execv({ BASH !r}, ["bash", "--norc", "--noprofile", "-i"])'
        )
        terminal = self.start(program=('-c', shell))
        terminal.press("PS1='ready> '\r")
        terminal.wait('ready> ', count=2)
        terminal.press(
            f'{ sys.executable } { " ".join(DEMONSTRATION) } --pause 0.3\r',
        )
        for turn in (1, 2):
            terminal.wait(f'L{ turn * 40 - 10:03}')
            prompts = terminal.text.count('ready>')
            terminal.press('\x1a')
            terminal.wait('ready>', count=prompts + 1)
            self.assertNotIn('SOLVE', terminal.text)
            self.assertTrue(terminal.emulator.cursor)
            terminal.press('stty -a | grep -o " echo "; echo found\r')
            terminal.wait('found', count=turn * 2)
            self.assertEqual(terminal.text.count('\n echo'), turn)
            terminal.press('fg\r')
            terminal.wait('SOLVE')
        terminal.press('q')
        terminal.wait('Stopped.')
        self.assertNotIn('SOLVE', terminal.text)


if __name__ == '__main__':
    unittest.main()
