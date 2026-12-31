"""Bottle web server for solve statistics and visualization."""
import ipaddress
import os
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from socketserver import TCPServer
from typing import Any
from typing import Literal
from typing import override
from urllib.parse import urlsplit
from wsgiref.simple_server import WSGIRequestHandler
from wsgiref.simple_server import WSGIServer

from bottle import TEMPLATE_PATH
from bottle import Bottle
from bottle import HTTPError
from bottle import HTTPResponse
from bottle import abort
from bottle import redirect
from bottle import request
from bottle import response
from bottle import static_file
from rich.text import Text

from term_timer.constants import STATIC_DIRECTORY
from term_timer.constants import TEMPLATES_DIRECTORY
from term_timer.formatter import sanitize_markup_text
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import remark
from term_timer.server.views import AcademyCaseAlgorithmsDebugView
from term_timer.server.views import AcademyCaseView
from term_timer.server.views import AcademyStepView
from term_timer.server.views import AcademyView
from term_timer.server.views import AlgorithmDetailView
from term_timer.server.views import CubeImageView
from term_timer.server.views import CubeRenderView
from term_timer.server.views import DailyDayView
from term_timer.server.views import DailyListView
from term_timer.server.views import DailySolveDeleteView
from term_timer.server.views import DailySolveDetailView
from term_timer.server.views import DailySolveUpdateCommentView
from term_timer.server.views import DailySolveUpdateFlagView
from term_timer.server.views import DesignStyleguideView
from term_timer.server.views import Error404View
from term_timer.server.views import Error500View
from term_timer.server.views import RefusalView
from term_timer.server.views import ScrambleDetailView
from term_timer.server.views import ScrambleHomeView
from term_timer.server.views import SessionDetailView
from term_timer.server.views import SessionListView
from term_timer.server.views import SolveDeleteView
from term_timer.server.views import SolveDetailView
from term_timer.server.views import SolveUpdateCommentView
from term_timer.server.views import SolveUpdateFlagView
from term_timer.server.views import TrainingForecastView
from term_timer.server.views import TrainingReviewView


def draw_address(url: str, theme: TerminalTheme, width: int) -> list[Text]:
    """
    Tell where the pages are.

    Args:
        url: The address, which can be opened from there.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return message(
        theme, 'good',
        paint(
            theme, ('Term Timer server is listening on ', 'text'),
            linked(theme, url, url),
        ),
        width,
    )


class NamelessServer(WSGIServer):
    """
    A server that does not ask for the name of its address.

    The answer may take half a minute on macOS, the port being held
    meanwhile without anybody listening. No page needs that name.
    """

    @override
    def server_bind(self) -> None:
        """Hold the port, named after its address."""
        TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = self.server_address[1]
        self.setup_environ()


class RichHandler(WSGIRequestHandler):
    """Custom WSGI request handler, a line a request."""

    def log_request(self, code: int | str = '-', size: int | str = '-') -> None:
        """
        Tell a request, and whether it was served.

        Args:
            code: HTTP status code.
            size: Response size in bytes.

        """
        kind: Literal['good', 'bad'] = 'bad' if int(code) > 400 else 'good'

        SCREEN.present(*remark(
            kind,
            f'[dim]{ self.log_date_time_string() }[/dim] '
            f'[{ kind }]{ code!s }[/{ kind }] '
            f'[text]{ sanitize_markup_text(self.requestline) }[/text] '
            f'[comment]{ size!s }[/comment]',
        ))


class Server:
    """Bottle web server for solve statistics and visualization."""

    def run_server(self, host: str, port: int, *, debug: bool) -> None:
        """
        Start the web server and open browser.

        Args:
            host: Host address to bind to (e.g., 'localhost', '0.0.0.0').
            port: Port number to listen on.
            debug: Enable debug mode with auto-reload on code changes.

        """
        TEMPLATE_PATH.insert(0, TEMPLATES_DIRECTORY)

        app = self.create_app(debug=debug, host=host)

        if not os.getenv('BOTTLE_CHILD'):
            url = f'http://{ host }:{ port }/'
            SCREEN.present(
                partial(draw_address, url),
                lambda: [f'Term Timer server is listening on { url }'],
            )
            SCREEN.present(*notice('none', 'Hit Ctrl-C to quit.'))

            # Open browser in a separate thread
            def open_browser() -> None:
                webbrowser.open(url)

            if not debug:
                threading.Thread(target=open_browser, daemon=True).start()

        app.run(
            host=host,
            port=port,
            quiet=True,
            reloader=debug,
            debug=debug,
            server='wsgiref',
            server_class=NamelessServer,
            handler_class=RichHandler,
        )

    @staticmethod
    def add_daily_routes(app: Bottle, *, debug: bool) -> None:
        """
        Register the routes of the daily sessions.

        A daily session is addressed by its day, which rules out 'all':
        the days of the daily directory are never pooled together.

        Args:
            app: Bottle application to register the routes on.
            debug: Enable debug mode for detailed error pages.

        """
        day_url = r'/daily/<cube:int>/<day:re:\d{4}-\d{2}-\d{2}>/'
        solve_url = f'{ day_url }<solve:int>/'

        @app.route('/daily/<cube:int>/')  # type: ignore[untyped-decorator]
        def daily_list(cube: int) -> str:
            """
            Render the daily hub listing every daily session.

            Returns:
                Rendered HTML template.

            """
            return DailyListView(cube).as_view(debug)

        @app.route(f'{ solve_url }flag/', method='POST')  # type: ignore[untyped-decorator]
        def daily_solve_update_flag(cube: int, day: str, solve: int) -> None:
            """Handle daily solve update flag POST request."""
            DailySolveUpdateFlagView(
                cube, day, solve,
                request.POST.date,
                request.POST.flag,
            )

        @app.route(f'{ solve_url }comment/', method='POST')  # type: ignore[untyped-decorator]
        def daily_solve_update_comment(
                cube: int, day: str, solve: int,
        ) -> None:
            """Handle daily solve update comment POST request."""
            DailySolveUpdateCommentView(
                cube, day, solve,
                request.POST.date,
                request.POST.comment,
            )

        @app.route(f'{ solve_url }delete/', method='POST')  # type: ignore[untyped-decorator]
        def daily_solve_delete(cube: int, day: str, solve: int) -> None:
            """Handle daily solve delete POST request."""
            DailySolveDeleteView(
                cube, day, solve,
                request.POST.date,
            )

        @app.route(solve_url)  # type: ignore[untyped-decorator]
        def daily_solve_detail(cube: int, day: str, solve: int) -> str:
            """
            Render a daily attempt detail page with analysis.

            Returns:
                Rendered HTML template.

            """
            return DailySolveDetailView(
                cube, day, solve,
                request.GET.m,
                request.GET.o or 'auto',
            ).as_view(debug)

        @app.route(day_url)  # type: ignore[untyped-decorator]
        def daily_day(cube: int, day: str) -> str:
            """
            Render the attempts of one daily session.

            Returns:
                Rendered HTML template.

            """
            return DailyDayView(cube, day).as_view(debug)

    @staticmethod
    def add_academy_routes(app: Bottle, *, debug: bool) -> None:
        """
        Register the routes of the academy pages.

        Args:
            app: Bottle application to register the routes on.
            debug: Enable debug mode for template rendering.

        """
        @app.route('/academy/')  # type: ignore[untyped-decorator]
        def academy_overview() -> str:
            """
            Render academy overview page.

            Returns:
                Rendered HTML template.

            """
            return AcademyView(
                orientation=request.GET.o,
                mode=request.GET.m,
                cube_size=request.GET.c,
                palette=request.GET.p,
            ).as_view(debug)

        @app.route('/academy/<method>/<step>/')  # type: ignore[untyped-decorator]
        def academy_step(method: str, step: str) -> str:
            """
            Render academy step page with all cases.

            Returns:
                Rendered HTML template.

            """
            return AcademyStepView(
                method, step,
                request.GET.group,
                request.GET.family,
                request.GET.o,
                mode=request.GET.m,
                cube_size=request.GET.c,
                palette=request.GET.p,
            ).as_view(debug)

        @app.route('/academy/<method>/<step>/<case_id>/')  # type: ignore[untyped-decorator]
        def academy_case(method: str, step: str, case_id: str) -> str:
            """
            Render academy case detail page.

            Returns:
                Rendered HTML template.

            """
            return AcademyCaseView(
                method, step, case_id,
                request.GET.o,
                mode=request.GET.m,
                cube_size=request.GET.c,
                palette=request.GET.p,
            ).as_view(debug)

        @app.route('/academy/<method>/<step>/<case_id>/debug/')  # type: ignore[untyped-decorator]
        def academy_case_algorithms_debug(
                method: str, step: str, case_id: str,
        ) -> str:
            """
            Render academy case algorithms debug page.

            Returns:
                Rendered HTML template.

            """
            return AcademyCaseAlgorithmsDebugView(
                method, step, case_id,
                request.GET.o,
                mode=request.GET.m,
                cube_size=request.GET.c,
                palette=request.GET.p,
            ).as_view(debug)

    @staticmethod
    def add_training_routes(app: Bottle, *, debug: bool) -> None:
        """
        Register the routes of the training pages.

        Args:
            app: Bottle application to register the routes on.
            debug: Enable debug mode for template rendering.

        """
        @app.route('/training/')  # type: ignore[untyped-decorator]
        def training_forecast() -> str:
            """
            Render the training status and review forecast page.

            Returns:
                Rendered HTML template.

            """
            return TrainingForecastView().as_view(debug)

        @app.route('/training/<method>/<step>/review/')  # type: ignore[untyped-decorator]
        def training_review(method: str, step: str) -> str:
            """
            Render the review sheet of a step.

            Returns:
                Rendered HTML template.

            """
            return TrainingReviewView(
                method, step,
                pool=request.GET.pool,
                family=request.GET.family,
            ).as_view(debug)

    @staticmethod
    def is_local_client(environ: dict[str, Any]) -> bool:
        """
        Tell whether a request comes from this computer.

        Only the address of the socket counts: a forwarding header is
        written by the client, which could claim to be this computer.

        Args:
            environ: WSGI environment of the request.

        Returns:
            True when the client is a loopback address.

        """
        try:
            address = ipaddress.ip_address(environ.get('REMOTE_ADDR', ''))
        except ValueError:
            return False

        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            return address.ipv4_mapped.is_loopback

        return address.is_loopback

    @staticmethod
    def is_served_host(host: str, served: str) -> bool:
        """
        Tell whether the Host header of a request names this server.

        A page of another site can point its own name at this computer
        (DNS rebinding) and read every page as its own: only localhost,
        the host name given to the server and a written address are
        answered to, an address being out of reach of any DNS.

        Args:
            host: Host header of the request, port included.
            served: Host name the server was started with.

        Returns:
            True when the request is addressed to this server.

        """
        try:
            hostname = urlsplit(f'//{ host }').hostname
        except ValueError:
            return False

        if not hostname:
            return False

        if hostname in {'localhost', served.lower()}:
            return True

        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            return False

        return True

    @staticmethod
    def is_same_origin(environ: dict[str, Any]) -> bool:
        """
        Tell whether a write was sent by a page of this server.

        A browser posts a form from any site without asking (CSRF), but
        says which one: Sec-Fetch-Site, then Origin, else the Referer.
        A client sending none of them is no browser, hence no page of
        another site.

        Args:
            environ: WSGI environment of the request.

        Returns:
            True unless the request says it comes from another origin.

        """
        fetch_site = environ.get('HTTP_SEC_FETCH_SITE', '')
        if fetch_site and fetch_site not in {'same-origin', 'none'}:
            return False

        source = environ.get('HTTP_ORIGIN') or environ.get('HTTP_REFERER')
        if not source:
            return True

        try:
            parts = urlsplit(source)
        except ValueError:
            return False

        scheme = environ.get('wsgi.url_scheme', 'http')
        expected = f'{ scheme }://{ environ.get("HTTP_HOST", "") }'

        return f'{ parts.scheme }://{ parts.netloc }'.lower() == (
            expected.lower()
        )

    @staticmethod
    def add_hooks(app: Bottle, served: str = 'localhost') -> None:
        """
        Register the hooks run around every request.

        Args:
            app: Bottle application to register the hooks on.
            served: Host name the server was started with.

        """
        @app.hook('before_request')  # type: ignore[untyped-decorator]
        def refuse_foreign_pages() -> None:
            """
            Refuse a request addressed to a foreign name, and a write
            sent by a page of another site.
            """
            host = request.environ.get('HTTP_HOST')
            if host is not None and not Server.is_served_host(host, served):
                abort(403, 'This server only answers to its own name.')

            if (
                    request.method not in {'GET', 'HEAD'}
                    and not Server.is_same_origin(request.environ)
            ):
                abort(403, 'Solves are only edited from their own pages.')

        @app.hook('before_request')  # type: ignore[untyped-decorator]
        def add_trailing_slash() -> None:
            """Redirect URLs without trailing slash to version with slash."""
            path = request.environ.get('PATH_INFO', '')

            if (
                    path != '/'
                    and not path.endswith('/')
                    and '.' not in path.split('/')[-1]
            ):
                parts = request.urlparts
                new_url = parts._replace(path=parts.path + '/').geturl()
                redirect(new_url, code=301)

        @app.hook('before_request')  # type: ignore[untyped-decorator]
        def refuse_remote_writes() -> None:
            """
            Refuse the writes of a client from the network: served on
            it for a duel, the pages are read there, never edited.
            """
            if (
                    request.method not in {'GET', 'HEAD'}
                    and not Server.is_local_client(request.environ)
            ):
                abort(403, 'Solves are only edited from this computer.')

        @app.hook('after_request')  # type: ignore[untyped-decorator]
        def revalidate_pages() -> None:
            """Ask for a page again on every visit, unless it says else."""
            if 'Cache-Control' not in response.headers:
                response.set_header('Cache-Control', 'no-cache')

    @staticmethod
    def create_app(  # ruff: ignore[complex-structure]
            *, debug: bool, host: str = 'localhost',
    ) -> Bottle:
        """
        Create and configure Bottle application with all routes.

        Args:
            debug: Enable debug mode for detailed error pages.
            host: Host name the server is started with, answered to.

        Returns:
            Configured Bottle application instance with all routes,
            hooks, and error handlers registered.

        """
        app = Bottle()
        Server.add_hooks(app, host)

        @app.route('/')  # type: ignore[untyped-decorator]
        def session_list() -> str:
            """
            Render session list overview page.

            Returns:
                Rendered HTML template.

            """
            return SessionListView().as_view(debug)

        @app.route('/styleguide/')  # type: ignore[untyped-decorator]
        def styleguide() -> str:
            """
            Render the design system: theme values, contrasts, components.

            Returns:
                Rendered HTML template.

            """
            return DesignStyleguideView().as_view(debug)

        @app.route('/algorithm/<algorithm>/')  # type: ignore[untyped-decorator]
        def algorithm_detail(algorithm: str) -> str:
            """
            Render algorithm detail page with variations.

            Returns:
                Rendered HTML template.

            """
            return AlgorithmDetailView(
                algorithm,
                request.GET.o,
            ).as_view(debug)

        @app.route('/scramble/')  # type: ignore[untyped-decorator]
        def scramble_home() -> str:
            """
            Render the scramble series form, or redirect to its first one.

            Returns:
                Rendered HTML template.

            """
            return ScrambleHomeView(
                request.GET.c,
                request.GET.seed,
            ).as_view(debug)

        @app.route('/scramble/<cube:int>/<seed>/<index:int>/')  # type: ignore[untyped-decorator]
        def scramble_detail(cube: int, seed: str, index: int) -> str:
            """
            Render one scramble of a seeded series.

            Returns:
                Rendered HTML template.

            """
            parts = request.urlparts
            return ScrambleDetailView(
                cube, seed, index,
                origin=f'{ parts.scheme }://{ parts.netloc }',
            ).as_view(debug)

        @app.route('/cube/render/')  # type: ignore[untyped-decorator]
        def cube_debug() -> str:
            """
            Render cube rendering tool page with live rotation.

            Returns:
                Rendered HTML template.

            """
            return CubeRenderView(
                orientation=request.GET.o,
                mode=request.GET.m,
                cube_size=request.GET.c,
                palette=request.GET.p,
                algorithm=request.GET.algorithm,
            ).as_view(debug)

        @app.route('/cube/')  # type: ignore[untyped-decorator]
        def cube_image() -> str:
            """
            Render cube SVG image.

            Returns:
                Rendered SVG image.

            """
            return CubeImageView(
                request.GET.cube_size or request.GET.c,
                request.GET.algo,
                request.GET.case,
                request.GET.mode or request.GET.m,
                request.GET.layout or request.GET.l,
                request.GET.orientation or request.GET.o,
                request.GET.mask,
                request.GET.palette or request.GET.p,
                request.GET.image_size or request.GET.s,
                request.GET.rotation,
                request.GET.distance,
                request.GET.arrows,
            ).as_view(debug)

        Server.add_academy_routes(app, debug=debug)
        Server.add_daily_routes(app, debug=debug)
        Server.add_training_routes(app, debug=debug)

        @app.route('/<cube:int>/<session:path>/<solve:int>/flag/',
                   method='POST')  # type: ignore[untyped-decorator]
        def solve_update_flag(cube: int, session: str, solve: int) -> None:
            """Handle solve update flag POST request."""
            SolveUpdateFlagView(
                cube, session, solve,
                request.POST.date,
                request.POST.flag,
            )

        @app.route('/<cube:int>/<session:path>/<solve:int>/comment/',
                   method='POST')  # type: ignore[untyped-decorator]
        def solve_update_comment(cube: int, session: str, solve: int) -> None:
            """Handle solve update comment POST request."""
            SolveUpdateCommentView(
                cube, session, solve,
                request.POST.date,
                request.POST.comment,
            )

        @app.route('/<cube:int>/<session:path>/<solve:int>/delete/',
                   method='POST')  # type: ignore[untyped-decorator]
        def solve_delete(cube: int, session: str, solve: int) -> None:
            """Handle solve delete POST request."""
            SolveDeleteView(
                cube, session, solve,
                request.POST.date,
            )

        @app.route('/<cube:int>/<session:path>/<solve:int>/')  # type: ignore[untyped-decorator]
        def solve_detail(cube: int, session: str, solve: int) -> str:
            """
            Render solve detail page with analysis.

            Returns:
                Rendered HTML template.

            """
            return SolveDetailView(
                cube, session, solve,
                request.GET.m,
                request.GET.o or 'auto',
            ).as_view(debug)

        @app.route('/<cube:int>/<session:path>/')  # type: ignore[untyped-decorator]
        def session_detail(cube: int, session: str) -> str:
            """
            Render session detail page with statistics.

            Returns:
                Rendered HTML template.

            """
            return SessionDetailView(
                cube, session,
                request.GET.m,
                request.GET.step,
                request.GET.case_uid,
            ).listing(
                all_solves=request.GET.solves == 'all',
            ).as_view(debug)

        @app.route('/static/<filepath:path>')  # type: ignore[untyped-decorator]
        def static_serve(filepath: str) -> HTTPResponse:
            """
            Serve static files.

            Returns:
                Static file response.

            """
            static = static_file(filepath, root=STATIC_DIRECTORY)
            # A versioned URL changes with its content: kept for a year.
            # Any other is revalidated on each use, answered 304 while
            # unchanged: a regenerated stylesheet is never kept stale.
            static.set_header('Cache-Control', (
                'public, max-age=31536000, immutable'
                if request.query.v else 'no-cache'
            ))
            return static

        @app.error(404)  # type: ignore[untyped-decorator]
        def error_404(error: HTTPError) -> str:
            """
            Handle 404 Not Found errors.

            Returns:
                Rendered error page HTML.

            """
            return Error404View(error, request.path).as_view(debug)

        @app.error(HTTPStatus.CONFLICT)  # type: ignore[untyped-decorator]
        @app.error(HTTPStatus.SERVICE_UNAVAILABLE)  # type: ignore[untyped-decorator]
        def error_refusal(error: HTTPError) -> str:
            """
            Handle a change of a solve that is not written.

            Returns:
                Rendered error page HTML.

            """
            return RefusalView(
                error, request.path, request.POST.comment,
            ).as_view(debug)

        @app.error(500)  # type: ignore[untyped-decorator]
        def error_500(error: HTTPError) -> str:
            """
            Handle 500 Internal Server errors.

            Returns:
                Rendered error page HTML.

            """
            # The trace names the files and the code: this computer only.
            return Error500View(error, request.path).as_view(
                debug and Server.is_local_client(request.environ),
            )

        return app
