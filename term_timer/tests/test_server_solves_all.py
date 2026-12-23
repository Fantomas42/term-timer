"""Tests for the writes made on a solve shown in « All sessions »."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bottle import HTTPError

from term_timer.server.views.daily import DailyLocation
from term_timer.server.views.daily import DailySolveDeleteView
from term_timer.server.views.daily import DailySolveDetailView
from term_timer.server.views.solves import SolveDeleteView
from term_timer.server.views.solves import SolveDetailView
from term_timer.server.views.solves import SolveLocation
from term_timer.server.views.solves import SolveUpdateCommentView
from term_timer.server.views.solves import SolveUpdateFlagView
from term_timer.tests.writing import write_in_process


class TestSolveWriteFromAllSessions(unittest.TestCase):
    """A write on the session 'all' lands in the session of the solve."""

    def setUp(self) -> None:
        """Write two sessions in a temporary folder."""
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.default = self.directory / '3x3x3.json'
        self.foo = self.directory / '3x3x3-foo.json'
        self.parasite = self.directory / '3x3x3-all.json'
        self.default.write_text(json.dumps([
            {'date': 1000, 'time': 10000000000, 'scramble': 'R U'},
        ]))
        self.foo.write_text(json.dumps([
            {'date': 2000, 'time': 20000000000, 'scramble': 'F D'},
            {'date': 3000, 'time': 30000000000, 'scramble': 'B L'},
        ]))
        directory = patch.object(SolveLocation, 'directory', self.directory)
        directory.start()
        self.addCleanup(directory.stop)
        write_in_process(self, self.directory)
        redirect = patch('term_timer.server.views.solves.redirect')
        self.redirect = redirect.start()
        self.addCleanup(redirect.stop)

    def tearDown(self) -> None:
        """Remove the temporary folder."""
        self.temp.cleanup()

    @staticmethod
    def read(path: Path) -> list[dict[str, object]]:
        """
        Read a session file.

        Returns:
            The raw solves of the file.

        """
        data: list[dict[str, object]] = json.loads(
            path.read_text(encoding='utf-8'),
        )
        return data

    def test_comment(self) -> None:
        """The comment is saved in the file of the solve's session."""
        SolveUpdateCommentView(3, 'all', 1, '1000', ' hello ')

        self.assertFalse(self.parasite.exists())
        self.assertEqual(self.read(self.default)[0]['comment'], 'hello')
        self.assertNotIn('comment', self.read(self.foo)[0])
        self.redirect.assert_called_once_with('/3/all/1/')

    def test_flag(self) -> None:
        """The flag is saved in the file of the solve's session."""
        SolveUpdateFlagView(3, 'all', 3, '3000', 'DNF')

        self.assertFalse(self.parasite.exists())
        foo = self.read(self.foo)
        self.assertNotIn('flag', foo[0])
        self.assertEqual(foo[1]['flag'], 'DNF')
        self.assertNotIn('flag', self.read(self.default)[0])
        self.redirect.assert_called_once_with('/3/all/3/')

    def test_delete(self) -> None:
        """The solve is deleted from the file of its own session."""
        SolveDeleteView(3, 'all', 2, '2000')

        self.assertFalse(self.parasite.exists())
        self.assertEqual(
            [solve['date'] for solve in self.read(self.foo)], [3000],
        )
        self.assertEqual(len(self.read(self.default)), 1)
        self.redirect.assert_called_once_with('/3/all/')

    def test_invalid_id(self) -> None:
        """An unknown solve of 'all' is a 404 and writes nothing."""
        with self.assertRaises(HTTPError) as error:
            SolveDeleteView(3, 'all', 4, '4000')

        self.assertEqual(error.exception.status_code, 404)
        self.assertFalse(self.parasite.exists())

    def test_session_unchanged(self) -> None:
        """A write on a named session still saves that session."""
        SolveUpdateCommentView(3, 'foo', 2, '3000', 'x')

        self.assertEqual(self.read(self.foo)[1]['comment'], 'x')
        self.assertFalse(self.parasite.exists())
        self.redirect.assert_called_once_with('/3/foo/2/')


class TestSolveDeleteLast(unittest.TestCase):
    """Deleting the last solve never lands on an empty page, a 404."""

    def setUp(self) -> None:
        """Write a session and a daily day of one solve each."""
        self.temp = tempfile.TemporaryDirectory()
        self.solves = Path(self.temp.name) / 'solves'
        self.daily = self.solves / 'daily'
        self.solves.mkdir()
        self.daily.mkdir()
        solve = [{'date': 1000, 'time': 10000000000, 'scramble': 'R U'}]
        (self.solves / '3x3x3-foo.json').write_text(json.dumps(solve))
        self.day = self.daily / '3x3x3-2026-11-20.json'
        self.day.write_text(json.dumps(solve))
        for location, folder in (
                (SolveLocation, self.solves), (DailyLocation, self.daily),
        ):
            directory = patch.object(location, 'directory', folder)
            directory.start()
            self.addCleanup(directory.stop)
        write_in_process(self, self.solves)
        redirect = patch('term_timer.server.views.solves.redirect')
        self.redirect = redirect.start()
        self.addCleanup(redirect.stop)

    def tearDown(self) -> None:
        """Remove the temporary folder."""
        self.temp.cleanup()

    def test_session(self) -> None:
        """The last solve of a session lands on the home page."""
        SolveDeleteView(3, 'foo', 1, '1000')

        self.redirect.assert_called_once_with('/')

    def test_all_sessions_left(self) -> None:
        """On 'all', a session emptied with others left stays on 'all'."""
        (self.solves / '3x3x3.json').write_text(json.dumps([
            {'date': 2000, 'time': 20000000000, 'scramble': 'F D'},
        ]))

        SolveDeleteView(3, 'all', 1, '1000')

        self.redirect.assert_called_once_with('/3/all/')

    def test_all_sessions_last(self) -> None:
        """On 'all', the very last solve of the cube lands on home."""
        SolveDeleteView(3, 'all', 1, '1000')

        self.redirect.assert_called_once_with('/')

    def test_daily(self) -> None:
        """The last attempt of a day lands on the daily hub of the cube."""
        DailySolveDeleteView(3, '2026-11-20', 1, '1000')

        self.redirect.assert_called_once_with('/daily/3/')

    def test_daily_attempts_left(self) -> None:
        """A day with attempts left stays on the page of that day."""
        self.day.write_text(json.dumps([
            {'date': 1000, 'time': 10000000000, 'scramble': 'R U'},
            {'date': 2000, 'time': 20000000000, 'scramble': 'F D'},
        ]))

        DailySolveDeleteView(3, '2026-11-20', 1, '1000')

        self.redirect.assert_called_once_with('/daily/3/2026-11-20/')


class TestSolveIdBounds(unittest.TestCase):
    """A solve number below 1 is a 404, never a negative Python index."""

    def setUp(self) -> None:
        """Write a session and a daily day of three solves each."""
        self.temp = tempfile.TemporaryDirectory()
        self.solves = Path(self.temp.name) / 'solves'
        self.daily = self.solves / 'daily'
        self.solves.mkdir()
        self.daily.mkdir()
        self.content = json.dumps([
            {'date': 1000, 'time': 10000000000, 'scramble': 'R U'},
            {'date': 2000, 'time': 20000000000, 'scramble': 'F D'},
            {'date': 3000, 'time': 30000000000, 'scramble': 'B L'},
        ])
        self.foo = self.solves / '3x3x3-foo.json'
        self.foo.write_text(self.content)
        self.day = self.daily / '3x3x3-2026-11-20.json'
        self.day.write_text(self.content)
        for location, folder in (
                (SolveLocation, self.solves), (DailyLocation, self.daily),
        ):
            directory = patch.object(location, 'directory', folder)
            directory.start()
            self.addCleanup(directory.stop)
        write_in_process(self, self.solves)
        redirect = patch('term_timer.server.views.solves.redirect')
        self.redirect = redirect.start()
        self.addCleanup(redirect.stop)

    def tearDown(self) -> None:
        """Remove the temporary folder."""
        self.temp.cleanup()

    def assert_not_found(self, error: HTTPError) -> None:
        """Check a 404 that wrote nothing and redirected nowhere."""
        self.assertEqual(error.status_code, 404)
        self.assertEqual(self.foo.read_text(), self.content)
        self.assertEqual(self.day.read_text(), self.content)
        self.redirect.assert_not_called()

    def test_delete(self) -> None:
        """Deleting the solve 0 or -1 is a 404 and keeps the file."""
        for solve_id in (0, -1):
            for session in ('foo', 'all'):
                with self.subTest(solve_id=solve_id, session=session), \
                        self.assertRaises(HTTPError) as error:
                    SolveDeleteView(3, session, solve_id, '3000')
                self.assert_not_found(error.exception)

    def test_flag(self) -> None:
        """Flagging the solve 0 or -1 is a 404 and keeps the file."""
        for solve_id in (0, -1):
            with self.subTest(solve_id=solve_id), \
                    self.assertRaises(HTTPError) as error:
                SolveUpdateFlagView(3, 'foo', solve_id, '3000', 'DNF')
            self.assert_not_found(error.exception)

    def test_comment(self) -> None:
        """Commenting the solve 0 or -1 is a 404 and keeps the file."""
        for solve_id in (0, -1):
            with self.subTest(solve_id=solve_id), \
                    self.assertRaises(HTTPError) as error:
                SolveUpdateCommentView(3, 'foo', solve_id, '3000', 'x')
            self.assert_not_found(error.exception)

    def test_detail(self) -> None:
        """The page of the solve 0 or -1 is a 404."""
        for solve_id in (0, -1):
            with self.subTest(solve_id=solve_id), \
                    self.assertRaises(HTTPError) as error:
                SolveDetailView(3, 'foo', solve_id, '', '')
            self.assert_not_found(error.exception)

    def test_daily(self) -> None:
        """The daily views share the bound: 0 is a 404 there too."""
        with self.assertRaises(HTTPError) as error:
            DailySolveDeleteView(3, '2026-11-20', 0, '3000')
        self.assert_not_found(error.exception)

        with self.assertRaises(HTTPError) as error:
            DailySolveDetailView(3, '2026-11-20', 0, '', '')
        self.assert_not_found(error.exception)
