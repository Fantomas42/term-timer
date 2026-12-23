"""Screen of the daemon: how it is, and who is there."""
from collections.abc import Mapping
from typing import Any
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.detail import plain_blocks

RESTART: Final = 'term-timer daemon restart'

# Width from which what a client follows is next to it, and not under it
FOLLOWS_WIDTH: Final = 104

# Columns the free texts can be folded down to
NARROWEST_NAME: Final = 10
NARROWEST_FOLLOWS: Final = 30

KIND_COLOURS: Final = {
    'solve': 'solve',
    'daily': 'daily',
    'ghost': 'ghost',
    'train': 'trainer',
    'drill': 'driller',
}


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


class ClientRow(NamedTuple):
    """
    A client, empty where an older daemon does not tell.

    Attributes:
        cid: Its identifier.
        name: Its name.
        version: Its version.
        since: How long it has been there.
        roles: What it does in the sessions, with the name of the colour.
        follows: The topics it follows, apart from each other.

    """

    cid: str
    name: str
    version: str
    since: str
    roles: list[tuple[str, str]]
    follows: str

    @property
    def role(self) -> str:
        """Its roles, in words."""
        return ' + '.join(label for label, _ in self.roles)


class SessionRow(NamedTuple):
    """
    A session under way.

    Attributes:
        name: Its name.
        kind: What is done in it.
        state: Where the attempt is.
        pilot: The client piloting it, empty when it left.
        cube: The cube, or the client giving its moves.

    """

    name: str
    kind: str
    state: str
    pilot: str
    cube: str


class DaemonView(NamedTuple):
    """
    What a daemon says of itself, and what is known of it from outside.

    Attributes:
        status: Its answer.
        managed: Whether systemd runs it.
        outdated: Whether it runs another code than this command.
        now: The current date, in seconds.

    """

    status: Mapping[str, Any]
    managed: bool
    outdated: bool
    now: float

    @property
    def age(self) -> str:
        """How long it has been running."""
        return format_age(self.status['started'], self.now)

    @property
    def identity(self) -> list[tuple[str, str]]:
        """Which process it is, and which code it runs."""
        return [
            ('Pid', str(self.status['pid'])),
            ('Version', self.status['version']),
            ('Build', self.status['build']),
            ('Run by', 'systemd' if self.managed else 'a client'),
        ]

    @property
    def sessions(self) -> list[SessionRow]:
        """The sessions under way."""
        rows = []
        for session in self.status['sessions']:
            source = session.get('source') or {}
            rows.append(SessionRow(
                session['name'], session['kind'], session['state'],
                (session.get('pilot') or {}).get('cid', ''),
                source.get('device') or source.get('cid', ''),
            ))

        return rows

    @property
    def clients(self) -> list[ClientRow]:
        """The clients connected."""
        rows = []
        for client in self.status['clients']:
            connected = client.get('connected')
            # An older daemon does not tell who pilots either
            known = connected is not None
            rows.append(ClientRow(
                client['cid'], client['name'], client.get('version') or '',
                format_age(connected, self.now) if known else '',
                self.roles(client['cid']) if known else [],
                ' '.join(
                    f'{ prefix }*' if not prefix or prefix.endswith('.')
                    else prefix
                    for prefix in client.get('topics', [])
                ),
            ))

        return rows

    def roles(self, cid: str) -> list[tuple[str, str]]:
        """
        Tell what a client does in the sessions.

        Args:
            cid: Its identifier.

        Returns:
            Its roles, each with the name of its colour.

        """
        return [
            (label, colour)
            for part, label, colour in (
                ('pilot', 'pilot', 'good'), ('source', 'cube', 'device'),
            )
            if any(
                (session.get(part) or {}).get('cid') == cid
                for session in self.status['sessions']
            )
        ] or [('observer', 'dim')]


def cell(theme: TerminalTheme, text: str, name: str = 'text') -> Text:
    """
    Write a cell, a dash when there is nothing to tell.

    Returns:
        The text.

    """
    return paint(theme, (text, name) if text else ('—', 'dim'))


def draw_sessions(
        rows: list[SessionRow], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the sessions under way.

    Returns:
        The lines, none wider than asked.

    """
    return table(
        theme,
        [
            Column('Session', fold=NARROWEST_NAME), Column('Kind'),
            Column('State'), Column('Pilot'),
            Column('Cube', fold=NARROWEST_NAME),
        ],
        [
            [
                cell(theme, row.name, 'bold text'),
                cell(
                    theme, row.kind.upper(),
                    KIND_COLOURS.get(row.kind, 'text'),
                ),
                cell(theme, row.state, 'step'),
                cell(theme, row.pilot),
                cell(theme, row.cube, 'device'),
            ]
            for row in rows
        ],
        width,
    )


def draw_clients(
        clients: list[ClientRow], theme: TerminalTheme, width: int,
        *, wide: bool,
) -> list[Text]:
    """
    Draw the clients, what each one follows being next to it or under it.

    Returns:
        The lines, none wider than asked.

    """
    columns = [
        Column('Id'), Column('Client', fold=NARROWEST_NAME),
        Column('Version'), Column('Since'), Column('Role'),
        *([Column('Follows', fold=NARROWEST_FOLLOWS)] if wide else []),
    ]
    rows: list[list[Content] | Under] = []
    for client in clients:
        role = Text(' + ').join(
            paint(theme, part) for part in client.roles
        )
        rows.append([
            cell(theme, client.cid, 'dim'),
            cell(theme, client.name, 'bold text'),
            cell(theme, client.version),
            cell(theme, hold(client.since)),
            role or cell(theme, ''),
            *([cell(theme, client.follows, 'dim')] if wide else []),
        ])
        if client.follows and not wide:
            rows.append(Under(
                paint(theme, ('↳ ', 'faint'), (client.follows, 'dim')), 4,
            ))

    return table(theme, columns, rows, width)


def draw_daemon(
        view: DaemonView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a running daemon, in the colour of its state.

    Args:
        view: What is known of it.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    colour = 'caution' if view.outdated else 'good'
    room = inner(width)

    body = sheet(
        theme,
        [
            (label, paint(theme, (value, 'text')))
            for label, value in view.identity
        ],
        room,
    )
    if view.sessions:
        body += [Text(), *draw_sessions(view.sessions, theme, room)]
    if view.clients:
        body += [Text(), *draw_clients(
            view.clients, theme, room, wide=width >= FOLLOWS_WIDTH,
        )]
    if view.outdated:
        body += [Text(), *message(
            theme, 'caution',
            paint(
                theme, ('It runs an older code: ', 'caution'),
                (hold(RESTART), 'link'),
            ),
            room,
        )]

    return frame(
        theme,
        paint(
            theme, ('Daemon', 'bold text'), (' running for ', 'dim'),
            (view.age, colour),
        ),
        body, width, colour=colour,
    )


def plain_daemon(view: DaemonView) -> list[str]:
    """
    Write a running daemon for a file.

    Args:
        view: What is known of it.

    Returns:
        Its identity, then a line a session, then a line a client.

    """
    pid, *identity = view.identity
    sessions = plain_table(
        [
            Column('Session'), Column('Kind'), Column('State'),
            Column('Pilot'), Column('Cube'),
        ],
        view.sessions,
    )
    clients = plain_table(
        [
            Column('Id'), Column('Client'), Column('Version'),
            Column('Since'), Column('Role'), Column('Follows'),
        ],
        [
            [
                client.cid, client.name, client.version, client.since,
                client.role, client.follows,
            ]
            for client in view.clients
        ],
    )

    return [
        plain_heading('daemon', 'running'),
        *plain_blocks(
            plain_sheet([
                pid, ('Running for', view.age), *identity,
                ('Outdated', f'yes, { RESTART }' if view.outdated else 'no'),
                ('Sessions', str(len(view.sessions))),
                ('Clients', str(len(view.clients))),
            ]),
            sessions if view.sessions else [],
            clients if view.clients else [],
        ),
    ]
