"""Tests for the panels of browse, in the application."""
import asyncio
import functools
from collections.abc import Callable
from contextlib import AsyncExitStack
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from textual.widget import Widget
from textual.widgets import DataTable
from textual.widgets import Tree
from textual.widgets.data_table import RowKey

from term_timer.browse.app import BrowseApp
from term_timer.browse.app import run_browse
from term_timer.browse.panels.detail import DetailPanel
from term_timer.browse.panels.sessions import SessionsPanel
from term_timer.browse.panels.solves import SolvesPanel
from term_timer.in_out import load_solves
from term_timer.tests.test_server_solve import SCRAMBLE
from term_timer.tests.test_server_solve import SECOND
from term_timer.tests.test_server_solve import SolveServerTestCase

# Ceiling of a wait, never an expected delay
PATIENCE = 5.0

SOLVES = [
    {'date': 1751590000, 'time': 70 * SECOND, 'scramble': SCRAMBLE,
     'comment': 'lent'},
    {'date': 1751690000, 'time': 9 * SECOND, 'scramble': SCRAMBLE},
    {'date': 1751790000, 'time': 20 * SECOND, 'scramble': SCRAMBLE,
     'flag': '+2'},
]


class BrowseTestCase(IsolatedAsyncioTestCase, SolveServerTestCase):
    """The application, open on the sessions of a test."""

    # Files written on top of the ones of the base
    files: tuple[str, ...] = ('3x3x3',)

    def setUp(self) -> None:
        """Read the solves of the test, and no other."""
        super().setUp()
        for path in self.solves_directory.glob('*.json'):
            path.unlink()
        for name in self.files:
            self.write(self.solves_directory / f'{ name }.json', SOLVES)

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

    async def asyncSetUp(self) -> None:
        """Open the application."""
        self.app = BrowseApp()
        stack = AsyncExitStack()
        self.pilot = await stack.enter_async_context(self.app.run_test())
        self.addAsyncCleanup(stack.aclose)
        await self.pilot.pause()
        self.sessions = self.app.query_one(SessionsPanel)
        self.solves = self.app.query_one(SolvesPanel)
        self.detail = self.app.query_one(DetailPanel)

    async def wait(self, done: Callable[[], bool]) -> None:
        """Let the application work until something is done."""
        async with asyncio.timeout(PATIENCE):
            while not done():
                await self.pilot.pause()

    def has_focus(self, panel: Widget) -> bool:
        """
        Tell whether a panel is the one the keys go to.

        Returns:
            True when it is.

        """
        return self.app.focused is panel

    @property
    def order(self) -> list[str]:
        """The solves of the table, by their number."""
        table = self.solves.query_one(DataTable)
        return [
            str(table.get_row_at(row)[0]) for row in range(table.row_count)
        ]


class TestDefaultSession(BrowseTestCase):
    """The session without a name, opened at once."""

    async def asyncSetUp(self) -> None:
        """Wait for the last solve to be shown."""
        with patch.object(
                DetailPanel, 'display_solve', autospec=True,
        ) as self.shown:
            await super().asyncSetUp()
            await self.wait(lambda: self.shown.called)

    async def test_last_solve(self) -> None:
        """Its last solve is the one shown."""
        _, solve, number, size = self.shown.call_args.args

        self.assertEqual((solve.time, number, size), (20 * SECOND, 3, 3))
        self.assertEqual(self.order, ['#3', '#2', '#1'])

    async def test_best_and_worst(self) -> None:
        """The best and the worst times stand out."""
        times = [
            str(cell)
            for cell in self.solves.query_one(DataTable).get_column('Time')
        ]

        self.assertEqual(
            times,
            ['00:20.000', '[green]00:09.000[/green]',
             '[red]01:10.000[/red]'],
        )

    async def test_sorts(self) -> None:
        """A sort asked for twice is turned over."""
        for sort, order in (
                (self.solves.action_sort_by_time, ['#2', '#3', '#1']),
                (self.solves.action_sort_by_date, ['#1', '#2', '#3']),
        ):
            with self.subTest(sort.__name__):
                sort()
                self.assertEqual(self.order, order)
                sort()
                self.assertEqual(self.order, order[::-1])

        self.solves.action_sort_by_flag()
        self.assertEqual(self.order[-1], '#3')
        self.solves.action_sort_by_comment()
        self.assertEqual(self.order[-1], '#1')

    async def test_panels(self) -> None:
        """The panels are gone through both ways, round and round."""
        panels = [self.sessions, self.solves, self.detail]
        for action, expected in (
                (self.app.action_next_panel, [1, 2, 0]),
                (self.app.action_previous_panel, [2, 1, 0]),
        ):
            self.sessions.focus()
            await self.wait(lambda: self.app.focused is self.sessions)
            for index in expected:
                action()
                await self.wait(
                    functools.partial(self.has_focus, panels[index]),
                )

    async def test_panels_from_elsewhere(self) -> None:
        """From what is no panel, the first one comes next."""
        for action in (
                self.app.action_next_panel, self.app.action_previous_panel,
        ):
            self.solves.query_one(DataTable).focus()
            await self.pilot.pause()
            action()
            await self.wait(lambda: self.app.focused is self.sessions)

    async def test_refresh(self) -> None:
        """A session written meanwhile is found."""
        self.write(self.solves_directory / '3x3x3-soir.json', SOLVES[:1])
        self.app.action_refresh()

        self.assertIsNotNone(self.sessions.find_session_node(3, 'soir'))

    async def test_empty_session(self) -> None:
        """A session without a solve has nothing to sort nor to open."""
        self.solves.load_session(3, 'nobody')
        self.assertEqual(self.order, [])

        self.solves.auto_select_first_solve()
        for sort in (
                self.solves.action_sort_by_time,
                self.solves.action_sort_by_date,
                self.solves.action_sort_by_flag,
                self.solves.action_sort_by_comment,
        ):
            sort()
        self.assertEqual(self.solves.current_sorts, set())

        self.shown.reset_mock()
        table = self.solves.query_one(DataTable)
        self.solves.on_data_table_row_selected(
            DataTable.RowSelected(table, 0, RowKey('1')),
        )
        await self.pilot.pause()
        self.shown.assert_not_called()

    async def test_cube_selected(self) -> None:
        """A cube is no session: nothing opens."""
        tree = self.sessions.query_one(Tree)
        with patch.object(self.solves, 'load_session') as load:
            tree.select_node(tree.root.children[0])
            await self.pilot.pause()

        load.assert_not_called()


class TestOtherSessions(BrowseTestCase):
    """No session of the usual cube without a name."""

    files = ('2x2x2', '3x3x3-soir')

    async def test_first_cube_unfolded(self) -> None:
        """The first cube is unfolded, and nothing is opened."""
        first, second = self.sessions.query_one(Tree).root.children

        await self.wait(lambda: first.is_expanded)
        self.assertFalse(second.is_expanded)
        self.assertIsNone(self.sessions.find_session_node(5, 'default'))
        self.assertIsNone(self.solves.current_session)


class TestNoSession(BrowseTestCase):
    """Nobody solved anything yet."""

    files = ()

    async def test_said(self) -> None:
        """The panel says so, instead of staying empty."""
        leaf, = self.sessions.query_one(Tree).root.children

        self.assertEqual(str(leaf.label), 'No sessions found')
        self.assertIsNone(self.sessions.find_session_node(3, 'default'))


class TestRun(IsolatedAsyncioTestCase):
    """Tests for the start of the application."""

    @staticmethod
    async def test_run() -> None:
        """The application is run until it is left."""
        with patch.object(BrowseApp, 'run_async') as run_async:
            await run_browse()

        run_async.assert_awaited_once_with()
