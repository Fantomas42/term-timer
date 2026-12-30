"""A session carries the name of its file, on every screen."""
import functools
import html
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from textual.widgets import Static
from textual.widgets import Tree

from term_timer.browse.app import BrowseApp
from term_timer.browse.models import discover_cube_groups
from term_timer.browse.models import discover_sessions
from term_timer.browse.panels.sessions import SessionsPanel
from term_timer.browse.panels.solves import SolvesPanel
from term_timer.in_out import load_all_solves
from term_timer.in_out import load_solves
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import plain_detail
from term_timer.interface.screens.sessions import plain_sessions
from term_timer.tests.test_server_solve import SCRAMBLE
from term_timer.tests.test_server_solve import SECOND
from term_timer.tests.test_server_solve import SolveServerTestCase

NAMES = (
    'reprise-lent', 'MiXeD-Name', 'seed-42', 'easy-cross', '[b]x[bold]',
)


class SessionNamesTestCase(SolveServerTestCase):
    """The files of a few sessions, and the one without a name."""

    def setUp(self) -> None:
        """Write a solve in each session."""
        super().setUp()
        for index, name in enumerate(('', *NAMES)):
            suffix = f'-{ name }' if name else ''
            self.write(
                self.solves_directory / f'3x3x3{ suffix }.json',
                [{'date': 1751590000 + index, 'time': 20 * SECOND,
                  'scramble': SCRAMBLE}],
            )


class TestTerminalNames(SessionNamesTestCase):
    """The names written by index and detail."""

    def test_index(self) -> None:
        """Each row starts with the name of the file."""
        rows = [
            line.split()[1]
            for line in plain_sessions([
                {'cube_size': 3, 'name': name, 'total': 1, 'advanced': 0,
                 'last': 1700000000, 'best': 10 * SECOND}
                for name in ('default', *NAMES)
            ])
            if '00:10' in line
        ]
        self.assertEqual(rows, ['default', *NAMES])

    def test_detail(self) -> None:
        """The name shown is the one -u takes."""
        for name in ('default', *NAMES):
            with self.subTest(name=name):
                solve = load_all_solves(
                    3, [name], [], [], directory=self.solves_directory,
                )[0]
                shown = next(
                    line.split(maxsplit=1)[1]
                    for line in plain_detail(solve, DetailView())
                    if line.startswith('Session')
                )
                self.assertEqual(shown, name)


class TestWebNames(SessionNamesTestCase):
    """The names written by the pages of the web server."""

    def test_dashboard(self) -> None:
        """Each session is listed under the name of its file."""
        body = html.unescape(self.page('/'))
        for name in ('default', *NAMES):
            with self.subTest(name=name):
                self.assertIn(f'/">{ name }</a>', body)

    def test_session(self) -> None:
        """The title of a session is the name of its file."""
        self.assertIn(
            '<title>reprise-lent 3x3x3', self.page('/3/reprise-lent/'),
        )

    def test_all_sessions(self) -> None:
        """The whole of the sessions is no session: it keeps its words."""
        self.assertIn(
            'aria-current="page">All sessions</li>', self.page('/3/all/'),
        )

    def test_solve(self) -> None:
        """A solve gives the name of its session."""
        self.assertIn(
            '<a href="/3/reprise-lent/">reprise-lent</a>',
            self.page('/3/reprise-lent/1/'),
        )


class TestBrowseNames(IsolatedAsyncioTestCase, SessionNamesTestCase):
    """The names written by browse."""

    def setUp(self) -> None:
        """Read the solves of the test."""
        super().setUp()
        load = functools.partial(
            load_solves, directory=self.solves_directory,
        )
        for target, value in (
                ('models.SOLVES_DIRECTORY', self.solves_directory),
                ('models.load_solves', load),
                ('panels.solves.load_solves', load),
        ):
            patcher = patch(f'term_timer.browse.{ target }', value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_panels(self) -> None:
        """The tree and the header of the solves name the file."""
        app = BrowseApp()
        async with app.run_test() as pilot:
            await pilot.pause()
            cube = app.query_one(SessionsPanel).query_one(Tree).root.children[0]
            self.assertEqual(
                {str(node.label) for node in cube.children},
                {f'{ name } (1)' for name in ('default', *NAMES)}
                | {'test (3)'},
            )

            panel = app.query_one(SolvesPanel)
            for name in NAMES:
                panel.load_session(3, name)
                await pilot.pause()
                self.assertEqual(
                    str(panel.query_one(Static).render()),
                    f'Solves: 3x3x3 - { name } (1 solves)',
                )

    def test_files_left_out(self) -> None:
        """An empty session, or a file of something else, is not shown."""
        for name in ('2x2x2', '2x2x2-empty', 'axbxc', 'notes'):
            (self.solves_directory / f'{ name }.json').write_text(
                '[]', 'utf-8',
            )

        self.assertEqual(discover_sessions(2), [])
        self.assertEqual(
            [group.cube_size for group in discover_cube_groups()], [3],
        )

    def test_no_default_session(self) -> None:
        """A cube may only have sessions with a name."""
        self.write(
            self.solves_directory / '4x4x4-soir.json',
            [{'date': 1, 'time': SECOND, 'scramble': 'R'}],
        )
        self.assertEqual(
            [session.session_name for session in discover_sessions(4)],
            ['soir'],
        )
