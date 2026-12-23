"""How the daemon is, drawn from what it says of itself."""
import time
from itertools import starmap
from typing import Any
from typing import Final

from rich import box
from rich.console import Group
from rich.console import RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

RUNNING: Final = 'session'
OUTDATED: Final = 'caution'
STOPPED: Final = 'warning'

# What an older daemon does not tell, or what there is none of
NOTHING: Final = '—'

# Columns left to what a client follows, some follow a dozen topics
FOLLOWS_WIDTH: Final = 32

KIND_STYLES: Final = {
    'solve': 'duration',
    'daily': 'daily',
    'ghost': 'ghost',
    'train': 'trainer',
    'drill': 'driller',
}


def daemon_line(message: str, *, running: bool) -> Text:
    """
    Write a line about the daemon, after a light telling its state.

    Args:
        message: What there is to say.
        running: Whether the daemon runs.

    Returns:
        The line.

    """
    return Text.assemble(('● ', RUNNING if running else STOPPED), message)


def format_age(date: float, now: float) -> str:
    """
    Write the time spent since a date, in its two largest units.

    Args:
        date: The date, in seconds.
        now: The current one.

    Returns:
        The age, never negative: the clock may have been set back.

    """
    seconds = max(0, int(now - date))
    minutes, hours, days = seconds // 60, seconds // 3600, seconds // 86400

    if days:
        return f'{ days }d { hours % 24 }h'
    if hours:
        return f'{ hours }h { minutes % 60 }m'
    if minutes:
        return f'{ minutes }m'

    return f'{ seconds }s'


class DaemonReporter:
    """Drawing of the status of a running daemon."""

    def __init__(
            self, status: dict[str, Any], *, managed: bool, outdated: bool,
    ) -> None:
        """
        Prepare the drawing.

        Args:
            status: What the daemon says of itself.
            managed: Whether systemd runs it.
            outdated: Whether it runs another code than this command.

        """
        self.status = status
        self.managed = managed
        self.outdated = outdated
        self.now = time.time()

    @property
    def panel(self) -> Panel:
        """The whole status, framed in the color of the daemon."""
        style = OUTDATED if self.outdated else RUNNING
        age = format_age(self.status['started'], self.now)

        parts: list[RenderableType] = [self.identity]
        if self.status['sessions']:
            parts += ['', self.sessions]
        if self.status['clients']:
            parts += ['', self.clients]
        if self.outdated:
            parts += ['', Text.assemble(
                ('It runs an older code: ', OUTDATED),
                ('term-timer daemon restart', 'title'),
            )]

        return Panel(
            Group(*parts),
            box=box.ROUNDED,
            title=Text.assemble(
                ('● ', style), ('Daemon running for ', 'title'), (age, style),
            ),
            title_align='left',
            border_style=style,
            padding=(1, 2),
            expand=False,
        )

    @property
    def identity(self) -> Text:
        """Which process it is, and which code it runs."""
        return Text.assemble(
            ('pid ', 'detail'), str(self.status['pid']),
            ('  ·  version ', 'detail'), self.status['version'],
            (f' ({ self.status["build"] })', 'detail'),
            ('  ·  ', 'detail'),
            'run by systemd' if self.managed else 'started by a client',
        )

    @staticmethod
    def table(*titles: str) -> Table:
        """
        Prepare a table, its titles over a thin line.

        Args:
            titles: Titles of the columns.

        Returns:
            The table, still empty.

        """
        table = Table(
            box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False,
            header_style='detail', border_style='muted',
        )
        for title in titles:
            table.add_column(title)

        return table

    @property
    def sessions(self) -> Table:
        """The sessions under way, and who takes part in them."""
        table = self.table('Session', 'Kind', 'State', 'Pilot', 'Cube')
        for session in self.status['sessions']:
            kind = session['kind']
            pilot = session.get('pilot') or {}
            source = session.get('source') or {}
            table.add_row(
                Text(session['name'], 'title'),
                Text(f' { kind.upper() } ', KIND_STYLES.get(kind, 'title')),
                Text(session['state'], 'step'),
                Text(pilot.get('cid', NOTHING)),
                Text(source.get('device') or source.get('cid', NOTHING)),
            )

        return table

    @property
    def clients(self) -> Table:
        """The clients connected, and what each one is there for."""
        table = self.table(
            'Id', 'Client', 'Version', 'Since', 'Role', 'Follows',
        )
        table.columns[-1].max_width = FOLLOWS_WIDTH
        for client in self.status['clients']:
            connected = client.get('connected')
            table.add_row(
                Text(client['cid'], 'detail'),
                Text(client['name'], 'title'),
                Text(client.get('version') or NOTHING),
                Text(
                    NOTHING if connected is None
                    else format_age(connected, self.now),
                ),
                # An older daemon does not tell who pilots
                Text(NOTHING) if connected is None
                else self.role(client['cid']),
                self.topics(client.get('topics', [])),
            )

        return table

    def role(self, cid: str) -> Text:
        """
        Tell what a client does in the sessions.

        Args:
            cid: Its identifier.

        Returns:
            Its roles, an observer having none.

        """
        roles = [
            (label, style)
            for part, label, style in (
                ('pilot', 'pilot', 'session'), ('source', 'cube', 'step'),
            )
            if any(
                (session.get(part) or {}).get('cid') == cid
                for session in self.status['sessions']
            )
        ]
        if not roles:
            return Text('observer', 'detail')

        return Text(' + ', 'detail').join(starmap(Text, roles))

    @staticmethod
    def topics(prefixes: list[str]) -> Text:
        """
        Write what a client follows, on a single line.

        Args:
            prefixes: Prefixes of the topics.

        Returns:
            The prefixes, cut when they do not fit in the column.

        """
        names = [
            f'{ prefix }*' if not prefix or prefix.endswith('.') else prefix
            for prefix in prefixes
        ]

        return Text(
            ' '.join(names) or NOTHING, 'detail',
            no_wrap=True, overflow='ellipsis',
        )
