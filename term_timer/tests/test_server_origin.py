"""Tests for the requests sent by a page of another site."""
import unittest
from http import HTTPStatus

from term_timer.server.app import Server
from term_timer.tests.test_server_daily import DAY
from term_timer.tests.test_server_daily import DailyServerTestCase

LOCAL_HOST = 'localhost:8333'
LOCAL_ORIGIN = f'http://{ LOCAL_HOST }'
EVIL_ORIGIN = 'https://evil.example'
DELETE = f'/daily/3/{ DAY }/1/delete/'
# What the page of that solve sends: a refusal comes from the headers
SHOWN = {'date': '1790330000'}


class TestServedHost(unittest.TestCase):
    """Tests for the Host names the server answers to."""

    def test_allowed_hosts(self) -> None:
        """Localhost, an address, or the configured host name."""
        for host in (
                'localhost', 'LOCALHOST:8333', '127.0.0.1:8333',
                '[::1]:8333', '192.168.1.10:8333', 'cubes.lan:8333',
        ):
            with self.subTest(host=host):
                self.assertTrue(Server.is_served_host(host, 'cubes.lan'))

    def test_refused_hosts(self) -> None:
        """A name pointed at this computer by a foreign DNS is refused."""
        for host in (
                'rebind.evil.example:8333', 'evil.example',
                'localhost.evil.example', '',
        ):
            with self.subTest(host=host):
                self.assertFalse(Server.is_served_host(host, 'localhost'))

    def test_malformed_host(self) -> None:
        """A Host that is no host is refused, never a server error."""
        self.assertFalse(Server.is_served_host('[::1', 'localhost'))


class TestSameOrigin(unittest.TestCase):
    """Tests for the writes told sent by the pages of the server."""

    def test_same_origin(self) -> None:
        """The pages of the server, or a client without the headers."""
        for headers in (
                {'HTTP_ORIGIN': LOCAL_ORIGIN},
                {'HTTP_ORIGIN': 'HTTP://LOCALHOST:8333'},
                {'HTTP_REFERER': f'{ LOCAL_ORIGIN }/daily/3/'},
                {'HTTP_SEC_FETCH_SITE': 'same-origin'},
                {},
        ):
            with self.subTest(headers=headers):
                self.assertTrue(Server.is_same_origin(
                    {'HTTP_HOST': LOCAL_HOST, **headers},
                ))

    def test_other_origin(self) -> None:
        """Another site, another port, a hidden origin or another scheme."""
        for headers in (
                {'HTTP_ORIGIN': EVIL_ORIGIN},
                {'HTTP_ORIGIN': 'http://localhost:3000'},
                {'HTTP_ORIGIN': 'https://localhost:8333'},
                {'HTTP_ORIGIN': 'null'},
                {'HTTP_REFERER': f'{ EVIL_ORIGIN }/trap.html'},
                {'HTTP_SEC_FETCH_SITE': 'cross-site'},
                {'HTTP_SEC_FETCH_SITE': 'same-site'},
                {
                    'HTTP_ORIGIN': LOCAL_ORIGIN,
                    'HTTP_SEC_FETCH_SITE': 'cross-site',
                },
        ):
            with self.subTest(headers=headers):
                self.assertFalse(Server.is_same_origin(
                    {'HTTP_HOST': LOCAL_HOST, **headers},
                ))

    def test_malformed_origin(self) -> None:
        """An Origin that is no address is refused, never an error."""
        self.assertFalse(Server.is_same_origin(
            {'HTTP_HOST': LOCAL_HOST, 'HTTP_ORIGIN': 'http://[::1'},
        ))


class TestForeignPages(DailyServerTestCase):
    """Tests for a page of another site opened while serving."""

    def test_cross_site_writes_refused(self) -> None:
        """A hidden form of another site deletes, flags, comments nothing."""
        before = self.read_day(DAY)
        for action, form in (
                ('delete', {}),
                ('flag', {'flag': 'DNF'}),
                ('comment', {'comment': 'erased'}),
        ):
            with self.subTest(action=action):
                status, _headers, _body = self.client.post(
                    f'/daily/3/{ DAY }/1/{ action }/', {**SHOWN, **form},
                    headers={
                        'Host': LOCAL_HOST,
                        'Origin': EVIL_ORIGIN,
                        'Sec-Fetch-Site': 'cross-site',
                    },
                )

                self.assertEqual(status, HTTPStatus.FORBIDDEN)
                self.assertEqual(self.read_day(DAY), before)

    def test_session_delete_refused(self) -> None:
        """The routes of a named session are refused as well."""
        status, _headers, _body = self.client.post(
            '/3/default/1/delete/', SHOWN,
            headers={'Host': LOCAL_HOST, 'Origin': EVIL_ORIGIN},
        )

        self.assertEqual(status, HTTPStatus.FORBIDDEN)

    def test_same_origin_delete_allowed(self) -> None:
        """The delete button of the page itself still deletes."""
        status, _headers, _body = self.client.post(
            DELETE, SHOWN, headers={
                'Host': LOCAL_HOST,
                'Origin': LOCAL_ORIGIN,
                'Sec-Fetch-Site': 'same-origin',
            },
        )

        self.assertEqual(status, HTTPStatus.SEE_OTHER)
        self.assertEqual(len(self.read_day(DAY)), 2)

    def test_rebinding_host_refused(self) -> None:
        """A page read through a foreign name is refused."""
        status, _headers, _body = self.client.request(
            'GET', '/', headers={'Host': 'rebind.evil.example:8333'},
        )

        self.assertEqual(status, HTTPStatus.FORBIDDEN)

    def test_rebinding_write_refused(self) -> None:
        """A same origin write through a foreign name is refused too."""
        before = self.read_day(DAY)
        status, _headers, _body = self.client.post(
            DELETE, SHOWN, headers={
                'Host': 'rebind.evil.example:8333',
                'Origin': 'http://rebind.evil.example:8333',
            },
        )

        self.assertEqual(status, HTTPStatus.FORBIDDEN)
        self.assertEqual(self.read_day(DAY), before)

    def test_configured_host_served(self) -> None:
        """The host name given to the server is answered to."""
        client = type(self.client)(
            Server.create_app(debug=False, host='cubes.lan'),
        )
        status, _headers, _body = client.request(
            'GET', '/', headers={'Host': 'cubes.lan:8333'},
        )

        self.assertEqual(status, HTTPStatus.OK)
