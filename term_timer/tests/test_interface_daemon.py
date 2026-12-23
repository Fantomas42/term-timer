"""Tests for the drawing of the status of the daemon."""
import io
import time
import unittest
from typing import Any

from rich.console import Console
from rich.theme import Theme

from term_timer.interface.console import theme
from term_timer.interface.daemon import DaemonReporter
from term_timer.interface.daemon import daemon_line
from term_timer.interface.daemon import format_age

CAST = {
    'cid': 'c1', 'name': '[red]cast', 'version': '0.3.0',
    'topics': ['cube.', 'session.state'],
}
TERM = {'cid': 'c2', 'name': 'term-timer', 'version': '0.2.0', 'topics': []}
PARTY = {'cid': 'c2', 'name': 'term-timer'}


class TestFormatAge(unittest.TestCase):
    """The time since a date."""

    def test_format_age(self) -> None:
        """The two largest units are enough."""
        for seconds, expected in (
                (-5, '0s'),
                (0, '0s'),
                (59, '59s'),
                (60, '1m'),
                (3_599, '59m'),
                (3_600, '1h 0m'),
                (86_399, '23h 59m'),
                (86_400, '1d 0h'),
                (183_600, '2d 3h'),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(format_age(1_000, 1_000 + seconds), expected)


class TestDaemonLine(unittest.TestCase):
    """The light before a message."""

    def test_colors(self) -> None:
        """The light is not the same once the daemon is stopped."""
        for running, style in ((True, 'session'), (False, 'warning')):
            with self.subTest(running=running):
                line = daemon_line('Done.', running=running)
                self.assertEqual(line.plain, '● Done.')
                self.assertEqual(line.spans[0].style, style)


class TestDaemonReporter(unittest.TestCase):
    """The panel of a running daemon."""

    @staticmethod
    def draw(
            *, managed: bool = False, outdated: bool = False,
            width: int = 120, **status: Any,  # ruff: ignore[any-type]
    ) -> str:
        """
        Draw a status.

        Returns:
            What is printed.

        """
        output = io.StringIO()
        Console(file=output, width=width, theme=Theme(theme)).print(
            DaemonReporter(
                {
                    'pid': 12, 'version': '2', 'build': 'b',
                    'started': time.time() - 8_050,
                    'sessions': [], 'clients': [], **status,
                },
                managed=managed, outdated=outdated,
            ).panel,
        )

        return output.getvalue()

    def test_alone(self) -> None:
        """Nobody there, the tables are left out."""
        output = self.draw()

        self.assertIn('running for 2h 14m', output)
        self.assertIn('pid 12', output)
        self.assertIn('started by a client', output)
        for absent in ('Session', 'Client', 'older'):
            self.assertNotIn(absent, output)

    def test_outdated(self) -> None:
        """A daemon that outlived an update says how to replace it."""
        output = self.draw(managed=True, outdated=True)

        self.assertIn('run by systemd', output)
        self.assertIn('daemon restart', output)

    def test_parties(self) -> None:
        """Each client has its role, its age and what it follows."""
        connected = time.time() - 130
        output = self.draw(
            sessions=[{
                'sid': 'a', 'kind': 'solve', 'name': 'soir',
                'state': 'scrambled', 'pilot': PARTY,
                'source': {**PARTY, 'device': 'GAN i4'},
            }],
            clients=[
                {**CAST, 'connected': connected},
                {**TERM, 'connected': connected},
            ],
        )

        self.assertRegex(output, r'soir +SOLVE +scrambled +c2 +GAN i4')
        self.assertRegex(
            output,
            r'c1 +\[red\]cast +0\.3\.0 +2m +observer +cube\.\* session\.state',
        )
        self.assertRegex(
            output, r'c2 +term-timer +0\.2\.0 +2m +pilot \+ cube +—',
        )

    def test_older_daemon(self) -> None:
        """A daemon that tells less is drawn all the same."""
        output = self.draw(
            outdated=True,
            sessions=[{
                'sid': 'a', 'kind': 'arena', 'name': 'soir',
                'state': 'solving',
            }],
            clients=[PARTY],
        )

        self.assertRegex(output, r'soir +ARENA +solving +— +—')
        self.assertRegex(output, r'c2 +term-timer +— +— +— +—')

    def test_narrow(self) -> None:
        """What is followed is cut first, on one line per client."""
        output = self.draw(width=80, clients=[
            {**CAST, 'connected': 0, 'topics': ['cube.move'] * 20},
        ])

        self.assertIn('…', output)
        self.assertEqual(output.count('cube.move '), output.split(
            '[red]cast')[1].split('\n')[0].count('cube.move '))
        self.assertTrue(all(len(line) <= 80 for line in output.split('\n')))

    def test_wide(self) -> None:
        """A client following a lot does not stretch the panel."""
        output = self.draw(width=300, clients=[
            {**CAST, 'connected': 0, 'topics': ['cube.move'] * 20},
        ])

        self.assertIn('cube.move cube.move cube.move c…', output)
        self.assertTrue(all(len(line) < 100 for line in output.split('\n')))
