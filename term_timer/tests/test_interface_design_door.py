"""Tests for the door: what is written to the terminal, and when."""
import os
import select
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Final
from unittest.mock import patch

from rich.text import Text

from term_timer.client.screen import SolveScreen
from term_timer.interface.design.screen import CODES
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.screen import pipe_broken
from term_timer.interface.design.screen import piped
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.notice import notice
from term_timer.tests.terminal import PROGRAM
from term_timer.tests.terminal import ROOT
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.terminal import Watched

PATIENCE: Final = 20


@contextmanager
def streams(
        output: StringIO, error: StringIO,
) -> Generator[Screen]:
    """
    Open a door on two streams.

    Yields:
        The door.

    """
    with patch('sys.stdout', output), patch('sys.stderr', error), \
            patch.dict(os.environ, {'COLUMNS': '40'}):
        os.environ.pop('FORCE_COLOR', None)
        yield Screen()


class TestShow(unittest.TestCase):
    """Lines, drawn or plain."""

    def test_redirected(self) -> None:
        """A file receives every line whole, without a code."""
        wide = 'x' * 300
        lines: list[Text | str] = [
            Text('[b] :x:', 'bold red'), '', wide, 'Σ  漢',
        ]
        with streams(StringIO(), Watched()) as screen:
            self.assertFalse(screen.drawing)
            screen.show(lines)
            screen.show([])
            output = sys.stdout

        assert isinstance(output, StringIO)  # ruff: ignore[assert]
        self.assertEqual(output.getvalue(), f'[b] :x:\n\n{ wide }\nΣ  漢\n')

    def test_present(self) -> None:
        """A screen is drawn when someone watches, plain text otherwise."""
        def draw(theme: TerminalTheme, width: int) -> list[Text]:
            return [Text(f'drawn { width }', theme.style('good'))]

        def plain() -> list[str]:
            return ['plain']

        for output, force, expected in (
                (StringIO(), '', 'plain\n'),
                (Watched(), '', 'drawn 40'),
                (StringIO(), '1', 'drawn 40'),
        ):
            with streams(output, StringIO()) as screen:
                if force:
                    os.environ['FORCE_COLOR'] = force
                    screen = Screen()  # ruff: ignore[redefined-for-or-with-target]
                screen.present(draw, plain)
            self.assertIn(expected, output.getvalue())
            self.assertEqual('\x1b[' in output.getvalue(), 'dr' in expected)

    def test_ask(self) -> None:
        """A question is read where someone watches, its answer after it."""
        question = notice('caution', 'Sure ? (y/N)')
        for output, error, expected in (
                (Watched(), Watched(), ('▲ Sure ? (y/N) ', '')),
                (StringIO(), Watched(), ('', '▲ Sure ? (y/N) ')),
                (StringIO(), StringIO(), ('', 'Sure ? (y/N) ')),
        ):
            with (
                    streams(output, error) as screen,
                    patch('sys.stdin', StringIO('y\nn\n')),
            ):
                self.assertEqual(screen.ask(*question), 'y')
            self.assertEqual(
                tuple(
                    CODES.sub('', stream.getvalue())
                    for stream in (output, error)
                ), expected,
            )


class TestCodes(unittest.TestCase):
    """The bell, the title and the cursor."""

    @staticmethod
    def send(screen: Screen) -> None:
        """Send one of each."""
        screen.title('Solve\x1b]0;\x07\n#7')
        screen.cursor(visible=False)
        screen.cursor(visible=True)
        screen.ring()

    def test_terminal(self) -> None:
        """A terminal receives them, whatever a title holds."""
        output, error = Watched(), Watched()
        with streams(output, error) as screen:
            self.send(screen)

        self.assertEqual(
            output.getvalue(),
            '\x1b]0;Solve ]0;  #7\x07\x1b[?25l\x1b[?25h\a',
        )
        self.assertEqual(error.getvalue(), '')

    def test_redirected(self) -> None:
        """A file receives none, the bell still being heard."""
        for error, expected in ((Watched(), '\a'), (StringIO(), '')):
            output = StringIO()
            with streams(output, error) as screen:
                self.send(screen)

            self.assertEqual(output.getvalue(), '')
            self.assertEqual(error.getvalue(), expected)

    def test_closed(self) -> None:
        """A sound at the very end of the process is no error."""
        output, error = StringIO(), Watched()
        with streams(output, error) as screen:
            output.close()
            screen.ring()

        self.assertEqual(error.getvalue(), '\a')

    def test_lines(self) -> None:
        """What is redrawn without a pinned bar goes through the door."""
        with streams(Watched(), StringIO()) as screen:
            with patch('term_timer.client.screen.SCREEN', screen):
                SolveScreen.clear_line(full=False)
                SolveScreen.clear_line(full=True)
                with SolveScreen.hidden_cursor():
                    pass
            output = sys.stdout

        assert isinstance(output, StringIO)  # ruff: ignore[assert]
        self.assertEqual(
            output.getvalue(), f'\r\r{ " " * 100 }\r\x1b[?25l\x1b[?25h',
        )

    def test_threads(self) -> None:
        """Writes of several threads never mix."""
        output = Watched()
        with streams(output, StringIO()) as screen:
            def name_the_window() -> None:
                for _ in range(200):
                    screen.title('x' * 50)

            threads = [
                threading.Thread(target=name_the_window) for _ in range(4)
            ]
            for thread in threads:
                thread.start()
            for _ in range(200):
                screen.show(['y' * 50])
            for thread in threads:
                thread.join()

        rest = output.getvalue().replace(f'\x1b]0;{ "x" * 50 }\x07', '')
        self.assertEqual(rest, ('y' * 50 + '\n') * 200)


class TestAside(unittest.TestCase):
    """What is told besides the answer."""

    def test_error_output(self) -> None:
        """It never ends in a file, and is drawn for who is watching."""
        for output, error, expected in (
                (StringIO(), Watched(), 'drawn at 40\n'),
                (Watched(), Watched(), 'drawn at 40\n'),
                (Watched(), StringIO(), 'plain\n'),
        ):
            with streams(output, error) as screen:
                screen.present(
                    lambda _theme, width: [f'drawn at { width }'],
                    lambda: ['plain'], aside=True,
                )
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(error.getvalue(), expected)


class TestWaiting(unittest.TestCase):
    """The message of a wait."""

    @staticmethod
    def fail_on_purpose() -> None:
        """
        Fail the way a question to the daemon does.

        Raises:
            KeyError: Always.

        """
        raise KeyError

    def test_erased(self) -> None:
        """The message leaves with the wait, an error included."""
        output, error = StringIO(), Watched()
        with (
                streams(output, error) as screen,
                self.assertRaises(KeyError),
                screen.waiting('Aggregating…'),
        ):
            self.assertIn('Aggregating…', error.getvalue())
            self.assertNotIn('\n', error.getvalue())
            self.fail_on_purpose()

        self.assertTrue(error.getvalue().endswith(f'\r{ " " * 14 }\r'))
        self.assertEqual(output.getvalue(), '')

    def test_shown_meanwhile(self) -> None:
        """Lines shown during the wait take its place, once."""
        both = Watched()
        with streams(both, both) as screen, screen.waiting('Wait'):
            screen.show(['answer'])

        self.assertTrue(both.getvalue().endswith('\r      \ranswer\n'))

    def test_too_long(self) -> None:
        """A message is one line, or it could not be erased."""
        error = Watched()
        with streams(StringIO(), error) as screen, screen.waiting('x' * 90):
            self.assertEqual(screen.waited, 39)

    def test_redirected(self) -> None:
        """Nobody watching, nothing is said."""
        output, error = Watched(), StringIO()
        with streams(output, error) as screen, screen.waiting('Wait'):
            pass

        self.assertEqual(output.getvalue() + error.getvalue(), '')

    def test_no_poll(self) -> None:
        """A system without poll knows no broken pipe."""
        with patch.object(select, 'poll', None, create=True):
            self.assertFalse(pipe_broken())

    def test_hung_up(self) -> None:
        """A broken pipe is an error on Linux, and hung up on macOS."""
        for event, broken in (
                (select.POLLERR, True), (select.POLLHUP, True),
                (select.POLLOUT, False),
        ):
            with (
                    self.subTest(event=event),
                    Path(os.devnull).open('w', encoding='utf-8') as output,
                    patch('sys.stdout', output),
                    patch.object(select, 'poll') as poll,
            ):
                poll.return_value.poll.return_value = [(1, event)]
                self.assertEqual(pipe_broken(), broken)
                # Without an event asked for, macOS tells nothing
                self.assertEqual(
                    poll.return_value.register.call_args.args[1],
                    select.POLLOUT,
                )

    def test_released_at_rest(self) -> None:
        """Out of a session, a cursor never hidden is not given back."""
        output = Watched()
        with streams(output, output) as screen, screen.released():
            pass
        self.assertEqual(output.getvalue(), '')


class ProgramTestCase(unittest.TestCase):
    """Real processes, in a home of their own."""

    def setUp(self) -> None:
        """Make the home."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def environment(self, **variables: str) -> dict[str, str]:
        """
        Prepare the environment of a process.

        Returns:
            The variables.

        """
        return {
            **{
                name: value for name, value in os.environ.items()
                if not name.startswith('TERM_TIMER_')
                and name != 'FORCE_COLOR'
            },
            'TERM_TIMER_HOME': str(self.home),
            'PYTHONPATH': str(ROOT),
            'PYTHONIOENCODING': 'utf-8',
            **variables,
        }

    def run_unread(self, code: str, *arguments: str) -> tuple[int, str]:
        """
        Run a program whose output nobody reads.

        Returns:
            Its exit code, and what it says on the error output.

        """
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
                [sys.executable, '-c', code, *arguments],
                stdout=writer, stderr=subprocess.PIPE, check=False,
                env=self.environment(), text=True, encoding='utf-8',
            )
        finally:
            os.close(writer)

        return result.returncode, result.stderr


class TestAtOnce(ProgramTestCase):
    """What has no end of line does not wait for the next one."""

    def test_sent(self) -> None:
        """The bell and the title leave at once, from any thread."""
        code = (
            'import threading, time\n'
            'from term_timer.interface.design.screen import SCREEN\n'
            'SCREEN.title("Solve")\n'
            'threading.Thread(target=SCREEN.ring).start()\n'
            'time.sleep(60)\n'
        )
        terminal = PseudoTerminal([], self.home, program=('-c', code))
        self.addCleanup(terminal.close)

        deadline = time.monotonic() + PATIENCE
        while terminal.output != '\x1b]0;Solve\x07\a':
            self.assertLess(
                time.monotonic(), deadline, repr(terminal.output),
            )
            time.sleep(0.01)


class TestPipe(ProgramTestCase):
    """A reader leaving before the end, as ``head`` does."""

    def test_silent(self) -> None:
        """The command ends there, whatever was still to be written."""
        endings: tuple[Callable[[Screen], object], ...] = (
            lambda _: sys.stdout.write('x'),
            lambda screen: screen.show(['x']),
            # Lost with its error, being larger than the buffer
            lambda _: sys.stdout.write('x' * 100_000),
            lambda screen: screen.show(['x' * 100_000]),
            lambda _: sys.exit(int(sys.stdout.write('x') > 1)),
        )
        for ending in endings:
            reader, writer = os.pipe()
            os.close(reader)
            with (
                    os.fdopen(writer, 'w', encoding='utf-8') as output,
                    patch('sys.stdout', output),
                    self.assertRaises(SystemExit) as leaving,
                    piped(),
            ):
                ending(Screen())
            self.assertEqual(leaving.exception.code, 1)

    def test_read(self) -> None:
        """A command read to the end keeps its exit code."""
        with redirect_stdout(StringIO()):
            with piped():
                pass
            with self.assertRaises(SystemExit) as leaving, piped():
                sys.exit(2)

        self.assertEqual(leaving.exception.code, 2)

    def test_commands(self) -> None:
        """The entry point ends in silence, its help included."""
        code = PROGRAM[-1]
        for arguments in (('scramble', '3'), ('list', '--help')):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.run_unread(code, *arguments), (1, ''))

    def test_other_pipe(self) -> None:
        """A pipe broken elsewhere is still an error."""
        with Path(os.devnull).open('w', encoding='utf-8') as output:
            for stream in (output, StringIO()):
                with (
                        redirect_stdout(stream),
                        self.assertRaises(BrokenPipeError),
                        piped(),
                ):
                    self.break_another()

    @staticmethod
    def break_another() -> None:
        """
        Fail the way a closed connection does.

        Raises:
            BrokenPipeError: Always.

        """
        raise BrokenPipeError


class TestEntryPoint(ProgramTestCase):
    """What the entry point writes by itself, redirected."""

    def scramble(self, **variables: str) -> str:
        """
        Write scrambles to a file.

        Returns:
            What the file holds.

        """
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, *PROGRAM, 'scramble'],
            capture_output=True, check=True, text=True, encoding='utf-8',
            env=self.environment(**variables),
        ).stdout

    def test_redirected(self) -> None:
        """Neither the title nor the banner end in the file."""
        output = self.scramble()

        self.assertNotIn('\x1b', output)
        self.assertNotIn('▀', output)

    def test_forced(self) -> None:
        """The screen is the usual one when colours are asked for."""
        output = self.scramble(FORCE_COLOR='1', COLUMNS='100')

        self.assertIn('▀', output)
        self.assertNotIn('\x1b]0;', output)


if __name__ == '__main__':
    unittest.main()
