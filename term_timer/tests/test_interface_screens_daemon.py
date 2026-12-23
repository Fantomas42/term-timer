"""Tests for the screen of the daemon."""
import re
import unittest
from typing import Any
from typing import Final

from term_timer.interface.screens.daemon import DaemonView
from term_timer.interface.screens.daemon import draw_daemon
from term_timer.interface.screens.daemon import format_age
from term_timer.interface.screens.daemon import plain_daemon
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import LONG_NAME
from term_timer.tests.test_interface_screens import THEMES
from term_timer.tests.test_interface_screens import ScreenTestCase

NOW: Final = 1_700_000_000

TOPICS: Final = [
    'cube.', 'session.opened', 'session.closed', 'session.state',
    'session.scramble', 'session.step', 'session.solve', 'daemon.stopping',
]

PARTY: Final = {'cid': 'c12', 'name': 'term-timer solve'}


def make_view(
        *, managed: bool = False, outdated: bool = False,
        **status: Any,  # ruff: ignore[any-type]
) -> DaemonView:
    """
    Make the status of a daemon, alone by default.

    Returns:
        What is known of it.

    """
    return DaemonView(
        {
            'pid': 4_011_701, 'version': '0.2.0.dev0', 'build': 'bea448250b',
            'started': NOW - 8_050, 'sessions': [], 'clients': [], **status,
        },
        managed=managed, outdated=outdated, now=NOW,
    )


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


class TestDaemonScreen(ScreenTestCase):
    """A running daemon, and who is there."""

    def draw(self, view: DaemonView) -> tuple[dict[int, str], str]:
        """
        Draw a status everywhere.

        Returns:
            The drawings by width, and the plain text.

        """
        drawings = self.draw_all(
            lambda theme, width: draw_daemon(view, theme, width),
        )
        text = '\n'.join(plain_daemon(view))
        self.assertNotRegex(text, DRAWN)

        return drawings, text

    def test_alone(self) -> None:
        """Nobody there, the tables are left out."""
        drawings, lines = self.draw(make_view())

        for text in drawings.values():
            self.assertIn('● Daemon running for 2h 14m', text)
            self.assertRegex(text, r'Pid +4011701')
            self.assertRegex(text, r'Version +0\.2\.0\.dev0')
            self.assertRegex(text, r'Build +bea448250b')
            self.assertRegex(text, r'Run by +a client')
            self.assertNotRegex(text, 'Session|Role|older')
        self.assertEqual(lines.splitlines(), [
            '# daemon, running',
            'Pid          4011701',
            'Running for  2h 14m',
            'Version      0.2.0.dev0',
            'Build        bea448250b',
            'Run by       a client',
            'Outdated     no',
            'Sessions     0',
            'Clients      0',
        ])

    def test_outdated(self) -> None:
        """A daemon that outlived an update says how to replace it."""
        drawings, lines = self.draw(make_view(managed=True, outdated=True))

        for text in drawings.values():
            self.assertRegex(text, r'Run by +systemd')
            self.assertIn('▲ It runs an older code:', text)
            self.assertIn('term-timer daemon restart', text)
        self.assertRegex(lines, r'Outdated +yes, term-timer daemon restart')

        # The frame has the colour of the state
        for outdated, name in ((True, 'caution'), (False, 'good')):
            for theme in THEMES:
                first = draw_daemon(
                    make_view(outdated=outdated), theme, 100,
                )[0]
                self.assertEqual(first.spans[0].style, theme.style(name))

    def test_parties(self) -> None:
        """Each client has its role, its age and all that it follows."""
        drawings, lines = self.draw(make_view(
            sessions=[{
                'sid': 'a', 'kind': 'solve', 'name': LONG_NAME,
                'state': 'scrambling', 'pilot': PARTY,
                'source': {**PARTY, 'device': 'GAN i4 [x]'},
            }],
            clients=[
                {
                    'cid': 'c1', 'name': '[red]cast', 'version': '0.3.0',
                    'topics': TOPICS, 'connected': NOW - 86_399,
                },
                {'cid': 'c3', 'name': 'spy', 'topics': [''],
                 'connected': NOW - 5},
                {
                    **PARTY, 'version': '0.2.0.dev0', 'topics': [],
                    'connected': NOW - 130,
                },
            ],
        ))

        for width, text in drawings.items():
            follows = ['cube.*', *TOPICS[1:]]
            for word in (
                    'SOLVE', 'scrambling', '[red]cast', '23h 59m', '2m',
                    'observer', 'pilot + cube', *follows,
            ):
                self.assertIn(word, text, width)
            # Next to the client, or under it
            self.assertEqual('Follows' in text, width >= 104, width)
            self.assertEqual('↳ cube.*' in text, width < 104, width)
            if width >= 100:
                self.assertIn('GAN i4 [x]', text)
                self.assertIn(LONG_NAME, text)

        self.assertRegex(
            lines, rf'{ LONG_NAME }  solve  scrambling  c12    GAN i4 \[x\]',
        )
        self.assertRegex(
            lines,
            r'c1   \[red\]cast +0\.3\.0 +23h 59m  observer +'
            + re.escape(' '.join(['cube.*', *TOPICS[1:]])),
        )
        self.assertRegex(lines, r'c3   spy +- +5s +observer +\*\n')
        self.assertRegex(
            lines, r'c12  term-timer solve +0\.2\.0\.dev0 +2m +pilot \+ cube'
            r' +-$',
        )

    def test_older_daemon(self) -> None:
        """A daemon that tells less is drawn all the same."""
        drawings, lines = self.draw(make_view(
            outdated=True,
            sessions=[{
                'sid': 'a', 'kind': 'arena', 'name': 'soir',
                'state': 'solving',
            }],
            clients=[PARTY],
        ))

        for text in drawings.values():
            self.assertRegex(text, r'soir +ARENA +solving +— +—')
            self.assertRegex(text, r'c12 +term-timer solve +— +— +—')
        self.assertRegex(lines, r'soir +arena +solving +- +-')
        self.assertRegex(lines, r'c12 +term-timer solve +- +- +- +-')

    def test_sources(self) -> None:
        """A cube without a name is the client giving its moves."""
        _, lines = self.draw(make_view(sessions=[{
            'sid': 'a', 'kind': 'drill', 'name': 'default',
            'state': 'solving', 'pilot': None, 'source': {'cid': 'c7'},
        }]))
        self.assertRegex(lines, r'default +drill +solving +- +c7')
