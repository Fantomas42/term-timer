"""Tests for the utility pages: errors and the cube renderer."""
import hashlib
import html
import json
import os
import re
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from traceback import FrameSummary
from unittest.mock import patch

from bottle import TEMPLATE_PATH
from bottle import Bottle
from bottle import HTTPError

from term_timer.constants import TEMPLATES_DIRECTORY
from term_timer.server.app import Server
from term_timer.server.filters import StaticAssets
from term_timer.server.modes import get_mode_groups
from term_timer.server.views import Error404View
from term_timer.server.views import Error500View
from term_timer.tests.test_server_scramble import WSGIClient


def failing_app(*, debug: bool) -> Bottle:
    """
    Build the application with a route that always fails.

    Returns:
        The application, /boom/ raising a ZeroDivisionError.

    """
    app = Server.create_app(debug=debug)

    @app.route('/boom/')  # type: ignore[untyped-decorator]
    def boom() -> str:
        return str(1 // 0)

    return app


class UtilitiesTestCase(unittest.TestCase):
    """Register the templates once."""

    @classmethod
    def setUpClass(cls) -> None:
        """Register the templates."""
        if str(TEMPLATES_DIRECTORY) not in map(str, TEMPLATE_PATH):
            TEMPLATE_PATH.insert(0, TEMPLATES_DIRECTORY)


class TestError404(UtilitiesTestCase):
    """Tests for the 404 page."""

    def test_page(self) -> None:
        """The page scrambles a cube with the lost path."""
        client = WSGIClient(Server.create_app(debug=False))
        status, _headers, body = client.get('/nowhere/')
        scramble = Error404View(HTTPError(404), '/nowhere/').get_scramble()

        self.assertEqual(status, HTTPStatus.NOT_FOUND)
        self.assertIn('This page is scrambled', body)
        self.assertIn(f'href="/algorithm/{ scramble }/"', html.unescape(body))
        self.assertIn('class="error-way"', body)
        self.assertIn('data-lookup', body)

    def test_scramble_follows_the_path(self) -> None:
        """The same path gives the same cube, another path another."""
        first = Error404View(HTTPError(404), '/a/').get_scramble()
        again = Error404View(HTTPError(404), '/a/').get_scramble()
        other = Error404View(HTTPError(404), '/b/').get_scramble()

        self.assertEqual(first, again)
        self.assertNotEqual(first, other)

    def test_path_is_escaped(self) -> None:
        """A path carrying markup is shown as text."""
        client = WSGIClient(Server.create_app(debug=False))
        body = client.get('/<script>x</script>/')[2]

        self.assertNotIn('<script>x</script>', body)
        self.assertIn('&lt;script&gt;', body)

    def test_fallback_when_the_page_fails(self) -> None:
        """A broken skeleton still answers a bare page with the status."""
        client = WSGIClient(Server.create_app(debug=False))
        with (
            patch(
                'term_timer.server.views.base.Navigation.items',
                side_effect=RuntimeError('broken'),
            ),
            self.assertLogs('term_timer.server.views.errors', 'ERROR'),
        ):
            status, _headers, body = client.get('/nowhere/')

        self.assertEqual(status, HTTPStatus.NOT_FOUND)
        self.assertIn('<h1>404 Not Found</h1>', body)
        self.assertIn('href="/"', body)


class TestError500(UtilitiesTestCase):
    """Tests for the 500 page."""

    def test_traceback_hidden_without_debug(self) -> None:
        """Without debug mode, the page tells where the error went."""
        client = WSGIClient(failing_app(debug=False))
        with self.assertLogs('term_timer.server.views.errors', 'ERROR') as logs:
            status, _headers, body = client.get('/boom/')

        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertIn('Something broke', body)
        self.assertIn('TERM_TIMER_DEBUG=1', body)
        self.assertNotIn('ZeroDivisionError', body)
        self.assertNotIn('error-frame', body)
        self.assertIn('ZeroDivisionError', logs.output[0])

    def test_traceback_shown_in_debug(self) -> None:
        """In debug mode, the frames are listed, ours put forward."""
        client = WSGIClient(failing_app(debug=True))
        with self.assertLogs('term_timer.server.views.errors', 'ERROR'):
            status, _headers, body = client.get('/boom/')

        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertIn('ZeroDivisionError', body)
        self.assertIn('data-own', body)
        self.assertIn('term_timer/tests/test_server_utilities.py', body)
        self.assertIn('data-copy-label="traceback"', body)
        self.assertNotIn('TERM_TIMER_DEBUG=1', body)

    def test_traceback_hidden_from_a_remote_client(self) -> None:
        """Even in debug mode, a peer never reads the frames."""
        client = WSGIClient(failing_app(debug=True))
        with self.assertLogs('term_timer.server.views.errors', 'ERROR'):
            status, _headers, body = client.get(
                '/boom/', remote='192.168.1.20',
            )

        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertIn('Something broke', body)
        self.assertNotIn('ZeroDivisionError', body)
        self.assertNotIn('error-frame', body)

    def test_frame_of_own_file(self) -> None:
        """A frame of term-timer is named from its package."""
        frame = Error500View.frame_of(FrameSummary(
            '/home/u/term_timer/term_timer/server/app.py', 12, 'route',
            line='return view()',
        ))

        self.assertEqual(frame, {
            'file': 'term_timer/server/app.py',
            'line': 12,
            'function': 'route',
            'code': 'return view()',
            'own': True,
        })

    def test_frame_of_library_file(self) -> None:
        """A library frame is named from site-packages, never own."""
        frame = Error500View.frame_of(FrameSummary(
            '/v/lib/python3.12/site-packages/term_timer/x.py', 3, 'f',
            line='',
        ))

        self.assertEqual(frame['file'], 'term_timer/x.py')
        self.assertFalse(frame['own'])

        stdlib = Error500View.frame_of(FrameSummary(
            '/usr/lib/python3.12/json/decoder.py', 3, 'decode', line='',
        ))
        self.assertEqual(stdlib['file'], 'decoder.py')
        self.assertFalse(stdlib['own'])

    def test_without_exception(self) -> None:
        """An error raised by no exception has no frame, nor a log."""
        view = Error500View(HTTPError(500, 'Broken'))

        self.assertEqual(view.frames(), [])
        with self.assertNoLogs('term_timer.server.views.errors', 'ERROR'):
            self.assertIsNotNone(view.get_context())


class TestCubeRender(UtilitiesTestCase):
    """Tests for the cube renderer page."""

    def test_page_sheet_holds_every_mode(self) -> None:
        """The contact sheet shows the algorithm in every mode."""
        client = WSGIClient(Server.create_app(debug=False))
        status, _headers, body = client.get(
            '/cube/render/', "algorithm=R+U+R'+U'&m=oll",
        )
        modes = [mode for _group, keys in get_mode_groups() for mode in keys]

        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(body.count('class="cube-render-mode"'), len(modes))
        self.assertEqual(body.count('aria-current="true"'), 1)
        self.assertIn('data-cube-render', body)
        self.assertIn('value="R U R&#39; U&#39;"', body)

    def test_modes_grouped(self) -> None:
        """A group left without any mode goes, an unknown mode stays."""
        with patch(
                'term_timer.server.modes.MODE_CONFIGS', {'oll': 1, 'new': 2},
        ):
            self.assertEqual(
                get_mode_groups(),
                [('Last Layer', ['oll']), ('Other', ['new'])],
            )
        with patch('term_timer.server.modes.MODE_CONFIGS', {'oll': 1}):
            self.assertEqual(get_mode_groups(), [('Last Layer', ['oll'])])


class TestCubeBadParameters(UtilitiesTestCase):
    """A parameter typed by hand is refused, never a server error."""

    def setUp(self) -> None:
        """Build the application."""
        self.client = WSGIClient(Server.create_app(debug=False))

    def test_cube_image(self) -> None:
        """Every invalid parameter of the cube image answers 400."""
        for query in (
                'c=abc', 'c=1', 'c=99', 's=abc', 'o=XY',
                'distance=abc', 'distance=1.5', 'arrows=zz', 'mask=nope',
                'algo=R+QQ', 'case=R+QQ',
        ):
            with self.subTest(query=query):
                status = self.client.get('/cube/', query)[0]
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_cube_image_valid(self) -> None:
        """The largest cube the image draws still answers."""
        status, headers, _body = self.client.get('/cube/', 'c=20&algo=R')

        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(headers['Content-Type'], 'image/svg+xml')

    def test_cube_render(self) -> None:
        """A cube size that is not a number answers 400."""
        status = self.client.get('/cube/render/', 'c=abc')[0]

        self.assertEqual(status, HTTPStatus.BAD_REQUEST)


class TestCaching(UtilitiesTestCase):
    """Pages and static files are revalidated, never served stale."""

    def setUp(self) -> None:
        """Build the application."""
        self.client = WSGIClient(Server.create_app(debug=False))

    def test_page_is_revalidated(self) -> None:
        """A page is asked again on every visit."""
        headers = self.client.get('/scramble/')[1]

        self.assertEqual(headers['Cache-Control'], 'no-cache')

    def test_static_file_is_revalidated(self) -> None:
        """A stylesheet regenerated is fetched again, not kept stale."""
        status, headers, _body = self.client.get('/static/css/theme.css')

        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(headers['Cache-Control'], 'no-cache')
        self.assertIn('Last-Modified', headers)

    def test_cube_image_keeps_its_own_policy(self) -> None:
        """A cube image, the same for a URL, stays cached a while."""
        headers = self.client.get('/cube/', 'c=3&algo=R')[1]

        self.assertEqual(headers['Cache-Control'], 'public, max-age=300')

    def test_versioned_static_file_is_immutable(self) -> None:
        """A versioned URL changes with its content: kept for a year."""
        headers = self.client.get('/static/css/theme.css', 'v=0123')[1]

        self.assertEqual(
            headers['Cache-Control'], 'public, max-age=31536000, immutable',
        )

    def test_page_links_versioned_assets(self) -> None:
        """Every static file of a page is versioned, but the fonts."""
        body = self.client.get('/scramble/3/abc/1/')[2]
        links = re.findall(r'(?:href|src)="(/static/[^"]*)"', body)

        self.assertTrue(links)
        for link in links:
            with self.subTest(link=link):
                self.assertEqual(
                    '?v=' in link, not link.startswith('/static/fonts/'),
                )

    def test_import_map_precedes_the_modules(self) -> None:
        """A module imported by another resolves to its versioned URL."""
        body = self.client.get('/scramble/3/abc/1/')[2]
        start = body.index('<script type="importmap">')
        imports = json.loads(
            body[start:].split('>', 1)[1].split('</script>', 1)[0],
        )['imports']

        self.assertLess(start, body.index('<script type="module"'))
        self.assertEqual(
            imports['/static/js/ui.js'],
            StaticAssets().url('/static/js/ui.js'),
        )
        self.assertIn(
            f'src="{ imports["/static/js/ui.js"] }"', body,
        )


class TestStaticAssets(unittest.TestCase):
    """The version of a static file is the fingerprint of its content."""

    def setUp(self) -> None:
        """Build a static folder holding one stylesheet and one module."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'js' / 'Chart.js').mkdir(parents=True)
        self.sheet = self.root / 'a.css'
        self.sheet.write_text('body {}', encoding='utf-8')
        (self.root / 'js' / 'ui.js').write_text('', encoding='utf-8')
        (self.root / 'js' / 'Chart.js' / 'chart.min.js').write_text(
            '', encoding='utf-8',
        )
        self.assets = StaticAssets(self.root)

    def test_url_carries_the_content_fingerprint(self) -> None:
        """The version is the start of the SHA-256 of the file."""
        digest = hashlib.sha256(b'body {}').hexdigest()[:12]

        self.assertEqual(
            self.assets.url('/static/a.css'), f'/static/a.css?v={ digest }',
        )

    def test_version_follows_a_change(self) -> None:
        """A file rewritten gets a new version without a restart."""
        before = self.assets.url('/static/a.css')
        self.sheet.write_text('body { color: red }', encoding='utf-8')
        stat = self.sheet.stat()
        os.utime(self.sheet, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))

        self.assertNotEqual(self.assets.url('/static/a.css'), before)

    def test_missing_file_is_left_unversioned(self) -> None:
        """An unknown file keeps its URL, answered 404 as before."""
        self.assertEqual(
            self.assets.url('/static/none.css'), '/static/none.css',
        )

    def test_import_map_lists_the_modules(self) -> None:
        """Each module is mapped to its versioned URL, not a library."""
        self.assertEqual(self.assets.import_map(), {'imports': {
            '/static/js/ui.js': self.assets.url('/static/js/ui.js'),
        }})
