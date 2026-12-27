"""A battle: its room, its matches, and who wins."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.formatter import format_duration
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.bar import progress
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.gap import gap
from term_timer.interface.design.bricks.message import LIGHTS
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.running import inspection_colour

# Columns of the bar of a scramble, in its cell
SCRAMBLE_BAR: Final = 26

# Digits read at once in a fingerprint
PRINT_GROUP: Final = 4


class Who(NamedTuple):
    """
    A player, as the others see them.

    Attributes:
        name: What they are called.
        mine: Whether it is the one in front of this screen.
        roles: What they are besides: host, bot.

    """

    name: str
    mine: bool = False
    roles: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """The player on a line of a file."""
        roles = ', '.join(self.roles)

        return f'{ self.name } ({ roles })' if roles else self.name


class Condition(NamedTuple):
    """
    Where a player stands, its sign telling it without the colour.

    Attributes:
        kind: What the light tells.
        text: The same in a few words.

    """

    kind: MessageKind
    text: str


class Seat(NamedTuple):
    """
    A player in the room.

    Attributes:
        who: The player.
        cube: Name of their cube, empty without one.
        condition: Whether they are ready.

    """

    who: Who
    cube: str
    condition: Condition


class Lobby(NamedTuple):
    """
    A room waiting for its players.

    Attributes:
        room: Its code.
        rules: What a battle is made of there.
        seats: The players.
        advice: What to do.

    """

    room: str
    rules: str
    seats: tuple[Seat, ...]
    advice: str


class Rival(NamedTuple):
    """
    Another player, during a match.

    Attributes:
        who: The player.
        condition: Where they stand, None when what follows tells it.
        done: Moves of the scramble they applied.
        total: Moves of that scramble.
        step: Last step they did, empty before the first one.
        colour: Name of the colour of that step.
        time: When it was done, or when they were.
        gap: What the player lost on them, None when it is not known.

    """

    who: Who
    condition: Condition | None = None
    done: int = 0
    total: int = 0
    step: str = ''
    colour: str = 'text'
    time: int = 0
    gap: int | None = None


class Waiting(NamedTuple):
    """
    What is waited for, the others being shown.

    Attributes:
        title: What happens.
        rivals: The other players.
        solving: Whether they solve, or still scramble.
        left: How long it may last, empty when it is not known.
        phase: What to say instead, when the title does not.

    """

    title: str
    rivals: tuple[Rival, ...]
    solving: bool
    left: str = ''
    phase: str = ''


class Mark(NamedTuple):
    """
    A part of a solve, as far as it is done.

    Attributes:
        time: When its last step was done.
        done: How many steps of it are done, 0 when it is a single one.

    """

    time: int
    done: int = 0


class Watched(NamedTuple):
    """
    A player who solves, for who only watches.

    Attributes:
        who: The player.
        marks: What they did, None for what is still to come, one for
            each column of the view.
        condition: Where they stand.
        time: Their time, 0 as long as they are not done.
        gap: What they lost on the first one, None when it is not known.

    """

    who: Who
    marks: tuple[Mark | None, ...]
    condition: Condition
    time: int = 0
    gap: int | None = None


class Clock(NamedTuple):
    """
    The time everyone shares.

    Attributes:
        motto: Words before it.
        colour: Name of its colour.
        text: The time, as it is written, empty when it is not known.

    """

    motto: str
    colour: str
    text: str


class WatchView(NamedTuple):
    """
    A match being solved, for who only watches.

    Attributes:
        title: What it is called.
        columns: The parts of a solve.
        players: The players, in the order they came.
        left: How long it may last, empty as long as nothing presses.

    """

    title: str
    columns: tuple[str, ...]
    players: tuple[Watched, ...]
    left: str = ''


class Score(NamedTuple):
    """
    What a match is worth for a player.

    Attributes:
        who: The player.
        rank: Their rank, 0 without a time that counts.
        time: Their time, 0 without one.
        behind: What they lost on the first one.
        condition: What is thought of it.

    """

    who: Who
    rank: int
    time: int
    behind: int
    condition: Condition


class Standing(NamedTuple):
    """
    Where a player stands in the battle.

    Attributes:
        who: The player.
        rank: Their rank.
        average: Their average, 0 for a DNF, None when it is too soon.
        best: Their best time, 0 without one.
        wins: Matches they won.
        times: Their time in each match, 0 for a DNF.

    """

    who: Who
    rank: int
    average: int | None
    best: int
    wins: int
    times: tuple[int, ...]


class Doubt(NamedTuple):
    """
    A result the host has to decide of.

    Attributes:
        title: The match it comes from.
        name: The player.
        time: Their time.
        reason: What is odd in it.
        ranked: Whether it counts as long as nothing is decided.

    """

    title: str
    name: str
    time: int
    reason: str
    ranked: bool


class Verdict(NamedTuple):
    """
    What came out of it for the player.

    Attributes:
        word: The word for it, empty for who only watched.
        margin: By how much, empty when it means nothing.
        colour: Name of its colour.

    """

    word: str = ''
    margin: str = ''
    colour: str = 'line'

    @property
    def text(self) -> str:
        """The whole of it."""
        return ' '.join(filter(None, (self.word, self.margin)))


class MatchView(NamedTuple):
    """
    A match that is over.

    Attributes:
        title: What it is called.
        verdict: What came out of it for the player.
        scores: The times, the fastest first.
        standings: Where the battle stands.
        rule: What the battle is won by.

    """

    title: str
    verdict: Verdict
    scores: tuple[Score, ...]
    standings: tuple[Standing, ...]
    rule: str


class BattleView(NamedTuple):
    """
    A battle that is over.

    Attributes:
        title: What it is called.
        verdict: What came out of it for the player.
        standings: Its ranking.
        trimmed: Whether the best and the worst times are left out.
        rule: What it was won by.
        winners: Names of the first ones, none without any time.
        abandoned: Whether it stopped before its last match.

    """

    title: str
    verdict: Verdict
    standings: tuple[Standing, ...]
    trimmed: bool
    rule: str
    winners: tuple[str, ...]
    abandoned: bool = False

    @property
    def outcome(self) -> str:
        """Who won and by what rule, empty without a winner."""
        if not self.winners:
            return ''
        verb = 'tie for' if self.winners[1:] else 'wins'

        return (
            f'{ ", ".join(self.winners) } { verb } the battle, '
            f'best { self.rule }'
        )

    @property
    def average_title(self) -> str:
        """Title of the column of the averages."""
        return self.rule if self.rule.startswith('Ao') else 'Average'


def spell_time(time: int) -> str:
    """
    Write a time in a cell.

    Args:
        time: Nanoseconds, 0 for a DNF.

    Returns:
        The time, without its padding.

    """
    return format_time(time).strip()


def spell_print(fingerprint: str) -> str:
    """
    Write a fingerprint the way it is read aloud.

    Args:
        fingerprint: Its digits.

    Returns:
        The digits, by groups.

    """
    return ' '.join(
        fingerprint[start:start + PRINT_GROUP]
        for start in range(0, len(fingerprint), PRINT_GROUP)
    )


def draw_who(theme: TerminalTheme, who: Who) -> Text:
    """
    Write a player, and what they are.

    Args:
        theme: The theme to take the colours from.
        who: The player.

    Returns:
        A cell.

    """
    roles = ', '.join(who.roles)

    return paint(
        theme, (who.name, 'bold text' if who.mine else 'text'),
        (f' { roles }' if roles else '', 'dim'),
    )


def draw_condition(theme: TerminalTheme, condition: Condition) -> Text:
    """
    Write where a player stands.

    Args:
        theme: The theme to take the colours from.
        condition: What to say.

    Returns:
        A cell.

    """
    return paint(theme, LIGHTS[condition.kind], (condition.text, 'text'))


# The room


def draw_invitation(
        link: str, fingerprint: str, room: str,
        theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Tell the host what to share.

    The link has no frame around it, for the mouse to take it whole.

    Args:
        link: The link leading to the room.
        fingerprint: What to compare without it.
        room: Code of the room.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return [
        *message(
            theme, 'good', f'Room { room } is open. Share this link:', width,
        ),
        Text(),
        *(
            paint(theme, (link[start:start + width], 'bold link'))
            for start in range(0, len(link), width)
        ),
        Text(),
        *message(
            theme, 'none',
            'Without the link, compare the fingerprint: '
            f'{ spell_print(fingerprint) }', width,
        ),
    ]


def plain_invitation(link: str, fingerprint: str, room: str) -> list[str]:
    """
    Write what to share for a file.

    Args:
        link: The link leading to the room.
        fingerprint: What to compare without it.
        room: Code of the room.

    Returns:
        The lines.

    """
    return [
        f'Room { room } is open. Share this link:', link,
        f'Fingerprint: { spell_print(fingerprint) }',
    ]


def draw_fingerprint(
        fingerprint: str, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Ask to compare a fingerprint, before anything is said to an arena.

    Args:
        fingerprint: Its digits.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return [
        *message(
            theme, 'caution', 'Compare the fingerprint of this arena:', width,
        ),
        Text(),
        *wrap(paint(theme, (spell_print(fingerprint), 'bold text')), width),
        Text(),
        *wrap(
            paint(theme, ('Does the host see the same one? (y/N)', 'text')),
            width,
        ),
    ]


def plain_fingerprint(fingerprint: str) -> list[str]:
    """
    Ask the same without a drawing.

    Args:
        fingerprint: Its digits.

    Returns:
        The lines.

    """
    return [
        f'Fingerprint of this arena: { spell_print(fingerprint) }',
        'Does the host see the same one? (y/N)',
    ]


def draw_lobby(
        view: Lobby, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw who is there, and who is ready.

    Args:
        view: The room.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)

    return living_frame(
        theme, paint(theme, (f'Battle { view.room }', 'bold text')),
        [
            *table(
                theme,
                [Column('Player'), Column('Cube', rank=1), Column('State')],
                [
                    [
                        draw_who(theme, seat.who),
                        paint(theme, (seat.cube, 'device')),
                        draw_condition(theme, seat.condition),
                    ]
                    for seat in view.seats
                ],
                room,
            ),
            '',
            *wrap(paint(theme, (view.advice, 'consign')), room),
        ],
        width, state=paint(theme, (view.rules, 'dim')),
    )


def draw_choice(
        names: Sequence[str], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Ask the host who to remove.

    Args:
        names: The players, in the order of the keys removing them.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    parts: list[Content | tuple[str, str]] = [
        ('Remove which player?', 'text'),
    ]
    for rank, name in enumerate(names, 1):
        parts += [
            (f'  { rank }', 'bold accent'), (hold(f' { name }'), 'text'),
        ]

    return [Text(), *wrap(paint(theme, *parts), width)]


def draw_doubt(
        view: Doubt, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Ask the host to accept a result, or to refuse it.

    Args:
        view: The result.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    standing = 'Ranked' if view.ranked else 'Not ranked'

    return [Text(), *message(
        theme, 'caution', paint(
            theme,
            (f'{ view.title }, { view.name }, ', 'text'),
            (format_duration(view.time), 'bold text'),
            (f', { view.reason }. { standing } for now: accept, or refuse?',
             'text'),
        ), width,
    )]


# A match


def draw_rivals(
        rivals: Sequence[Rival], theme: TerminalTheme, width: int, *,
        solving: bool,
) -> list[Text]:
    """
    Draw a line for each of the others.

    Args:
        rivals: The other players.
        theme: The theme to take the colours from.
        width: Columns available.
        solving: Whether they solve, or still scramble.

    Returns:
        The lines, none wider than asked.

    """
    if not solving:
        return table(
            theme, [Column('Player'), Column('Scramble')],
            [
                [
                    draw_who(theme, rival.who),
                    draw_condition(theme, rival.condition) if rival.condition
                    else progress(
                        theme, rival.done, rival.total,
                        min(SCRAMBLE_BAR, width // 2), 'applied',
                    )[0],
                ]
                for rival in rivals
            ],
            width,
        )

    return table(
        theme,
        [
            Column('Player'), Column('Last step'), Column('At', right=True),
            Column('Your gap'),
        ],
        [
            [
                draw_who(theme, rival.who),
                draw_condition(theme, rival.condition) if rival.condition
                else paint(theme, (rival.step, rival.colour)),
                # Never spelled as the running time above: the door looks
                # for that one from the bottom
                format_duration(rival.time) if rival.time else '',
                '' if rival.gap is None else gap(theme, rival.gap),
            ]
            for rival in rivals
        ],
        width,
    )


def draw_under(
        rivals: Sequence[Rival], theme: TerminalTheme, width: int, *,
        solving: bool, left: str = '',
) -> list[Text]:
    """
    Go on with the others under what a living frame holds already.

    Args:
        rivals: The other players.
        theme: The theme to take the colours from.
        width: Columns available.
        solving: Whether they solve, or still scramble.
        left: How long it may last, empty when it is not known.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    lines = living_frame(theme, '', [
        '',
        *section(theme, 'Players', room, paint(theme, (left, 'caution'))),
        *draw_rivals(rivals, theme, room, solving=solving),
    ], width)

    return lines[1:]


def draw_waiting(
        view: Waiting, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the others, nothing being left to do.

    Args:
        view: What is waited for.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)

    return living_frame(
        theme, paint(theme, (view.title, 'bold text')),
        draw_rivals(view.rivals, theme, inner(width), solving=view.solving),
        width, state=paint(
            theme, (view.left, 'caution') if view.left else (view.phase, 'dim'),
        ),
    )


def draw_mark(theme: TerminalTheme, mark: Mark | None) -> Content:
    """
    Write when a part of a solve was done.

    Args:
        theme: The theme to take the colours from.
        mark: The part, None when nothing of it is.

    Returns:
        A cell.

    """
    if mark is None:
        return paint(theme, ('—', 'dim'))

    return paint(
        theme, (hold(f'({ mark.done }) ') if mark.done else '', 'dim'),
        (format_duration(mark.time), 'text'),
    )


def draw_watch(
        view: WatchView, clock: Clock, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw everyone solving, and the time they all share.

    Args:
        view: The match.
        clock: The time that runs.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    last = len(view.columns)

    return living_frame(
        theme, paint(theme, (view.title, 'bold text')),
        [
            *table(
                theme,
                [
                    Column('Player'),
                    # The first parts leave first: they are the oldest
                    *(
                        Column(name, right=True, rank=last - index)
                        for index, name in enumerate(view.columns)
                    ),
                    Column('State'), Column('Gap'),
                ],
                [
                    [
                        draw_who(theme, player.who),
                        *(draw_mark(theme, mark) for mark in player.marks),
                        paint(
                            theme, draw_condition(theme, player.condition),
                            # Never spelled as the running time below
                            f' { format_duration(player.time) }'
                            if player.time else '',
                        ),
                        paint(theme, ('—', 'dim')) if player.gap is None
                        else gap(theme, player.gap),
                    ]
                    for player in view.players
                ],
                inner(width),
            ),
            *(('', paint(
                theme, (clock.motto, f'bold { clock.colour }'),
                ' ' if clock.motto else '', (hold(clock.text), 'bold text'),
            )) if clock.text else ()),
        ],
        width, state=paint(
            theme, (view.left, 'caution') if view.left else ('solving', 'dim'),
        ),
    )


def draw_go(  # ruff: ignore[too-many-parameters]
        left: float,
        length: float,
        clock: str,
        theme: TerminalTheme,
        width: int,
        *,
        held: str = '',
) -> list[Text]:
    """
    Count down to the GO, the same for everyone.

    Args:
        left: Seconds left.
        length: Seconds it lasts.
        clock: What is left, as it is written.
        theme: The theme to take the colours from.
        width: Columns available.
        held: What puts it off, empty as long as it runs.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    colour = 'caution' if held else inspection_colour(left)

    return living_frame(
        theme, paint(theme, ('Inspection', 'bold text')),
        [
            *row(
                theme, 'GO in',
                paint(
                    theme, (clock, f'bold { colour }'),
                    ('  on hold' if held else '', 'dim'),
                ),
                room, 'inspection',
            ),
            bar(theme, min(left / length, 1) if length else 0, room, colour),
        ],
        width, colour=colour,
        state=paint(theme, (held or 'look, do not turn', 'dim')),
    )


def draw_pause(
        left: float, length: float, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Count down to the next match.

    Args:
        left: Seconds left.
        length: Seconds it lasts.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)

    return living_frame(
        theme, paint(theme, ('Pause', 'bold text')),
        [
            paint(
                theme, ('Next match in ', 'text'),
                (hold(f'{ left:g}s'), 'bold accent'),
            ),
            bar(theme, min(left / length, 1) if length else 0, room, 'accent'),
        ],
        width, colour='accent',
        state=paint(theme, ('catch your breath', 'dim')),
    )


# What came out of it


def standing_columns(average: str = 'Average') -> list[Column]:
    """
    Name what a battle is told by.

    Args:
        average: What the average is called.

    Returns:
        The columns, without the matches.

    """
    return [
        Column('#', right=True), Column('Player'),
        Column(average, right=True), Column('Best', right=True),
        Column('Won', right=True),
    ]


def standing_cells(theme: TerminalTheme, line: Standing) -> list[Content]:
    """
    Write where a player stands.

    Args:
        theme: The theme to take the colours from.
        line: The player.

    Returns:
        The cells, without the matches.

    """
    return [
        str(line.rank),
        draw_who(theme, line.who),
        paint(theme, ('—', 'dim')) if line.average is None else paint(
            theme, (spell_time(line.average), 'bold text'),
        ),
        spell_time(line.best) if line.best else paint(theme, ('—', 'dim')),
        str(line.wins),
    ]


def left_out(times: Sequence[int], *, trimmed: bool) -> set[int]:
    """
    Tell which matches do not count in an average.

    Args:
        times: The time of each match, 0 for a DNF.
        trimmed: Whether the best and the worst ones are left out.

    Returns:
        Their places.

    """
    if not trimmed or not times:
        return set()

    order = sorted(
        range(len(times)), key=lambda index: times[index] or float('inf'),
    )

    return {order[0], order[-1]}


def match_times(line: Standing, *, trimmed: bool) -> list[tuple[str, bool]]:
    """
    Write the time of each match.

    Args:
        line: The player.
        trimmed: Whether the best and the worst ones are left out.

    Returns:
        Each one, and whether it counts.

    """
    aside = left_out(line.times, trimmed=trimmed)
    texts = [
        format_duration(time) if time else 'DNF' for time in line.times
    ]

    return [
        (f'({ text })', False) if index in aside else (text, True)
        for index, text in enumerate(texts)
    ]


def draw_match(
        view: MatchView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the times of a match, and what they make of the battle.

    Args:
        view: The match.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)

    return frame(
        theme, paint(theme, (view.title, 'bold text')),
        [
            *table(
                theme,
                [
                    Column('#', right=True), Column('Player'),
                    Column('Time', right=True),
                    Column('Gap', right=True, rank=1),
                    Column('Verdict', fold=12),
                ],
                [
                    [
                        str(score.rank or '—'),
                        draw_who(theme, score.who),
                        paint(theme, (
                            spell_time(score.time),
                            'bold text' if score.rank else 'bold bad',
                        )),
                        f'+{ format_duration(score.behind) }'
                        if score.behind else '',
                        draw_condition(theme, score.condition),
                    ]
                    for score in view.scores
                ],
                room,
            ),
            '',
            *section(
                theme, 'Battle', room,
                paint(theme, (f'best { view.rule } wins', 'dim')),
            ),
            *table(
                theme, standing_columns(),
                [standing_cells(theme, line) for line in view.standings],
                room,
            ),
        ],
        width, colour=view.verdict.colour,
        state=paint(theme, (
            view.verdict.text, f'bold { view.verdict.colour }',
        )) if view.verdict.word else '',
    )


def plain_match(view: MatchView) -> list[str]:
    """
    Write a match for a file.

    Args:
        view: The match.

    Returns:
        The times, then the battle.

    """
    return [
        plain_heading(*filter(None, (view.title, view.verdict.text))),
        *plain_table(
            [
                Column('#'), Column('Player'), Column('Time', right=True),
                Column('Gap', right=True), Column('Verdict'),
            ],
            [
                [
                    str(score.rank or ''), score.who.text,
                    spell_time(score.time),
                    f'+{ format_duration(score.behind) }'
                    if score.behind else '',
                    score.condition.text,
                ]
                for score in view.scores
            ],
        ),
        '',
        f'Battle, best { view.rule } wins',
        *plain_standings(view.standings),
    ]


def plain_standings(
        standings: Sequence[Standing], *, whole: bool = False,
        trimmed: bool = False, average: str = 'Average',
) -> list[str]:
    """
    Write where a battle stands for a file.

    Args:
        standings: The players, the first one first.
        whole: Whether the times of the matches follow.
        trimmed: Whether the best and the worst ones are left out.
        average: What the average is called.

    Returns:
        A line a player, under the titles.

    """
    played = max((len(line.times) for line in standings), default=0)

    return plain_table(
        [
            *standing_columns(average),
            *(
                Column(f'M{ match }', right=True)
                for match in range(1, played + 1) if whole
            ),
        ],
        [
            [
                str(line.rank), line.who.text,
                '' if line.average is None else spell_time(line.average),
                spell_time(line.best) if line.best else '', str(line.wins),
                *(
                    text for text, _ in match_times(line, trimmed=trimmed)
                    if whole
                ),
            ]
            for line in standings
        ],
    )


def draw_battle(
        view: BattleView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw who won a battle, and its ranking.

    Args:
        view: The battle.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    played = max((len(line.times) for line in view.standings), default=0)
    times = [
        [
            paint(theme, (text, 'text' if counts else 'dim'))
            for text, counts in match_times(line, trimmed=view.trimmed)
        ]
        for line in view.standings
    ]
    titles = [f'M{ match }' for match in range(1, played + 1)]

    ranking = table(
        theme,
        [
            *standing_columns(view.average_title),
            *(Column(title, right=True, rank=1) for title in titles),
        ],
        [
            [*standing_cells(theme, line), *cells]
            for line, cells in zip(view.standings, times, strict=True)
        ],
        room,
    )
    body: list[Content] = [*ranking]
    if view.outcome:
        body = [
            *wrap(paint(theme, (f'🏆 { view.outcome }', 'bold text')), room),
            '', *body,
        ]
    if titles and titles[-1] not in ranking[0].plain:
        # Out of room there, they go on under the table
        body.append(Text())
        for line, cells in zip(view.standings, times, strict=True):
            body += row(
                theme, line.who.name, Text('  ').join(cells), room,
            )

    notes = [
        *(('stopped before its last match',) if view.abandoned else ()),
        *((
            f'{ view.rule }: best and worst times left out',
        ) if view.trimmed else ()),
    ]
    verdict = view.verdict

    return frame(
        theme, paint(theme, (view.title, 'bold text')), body, width,
        colour=verdict.colour,
        state=paint(
            theme, (verdict.word, f'bold { verdict.colour }'),
            (f' { verdict.margin }' if verdict.margin else '', 'text'),
        ) if verdict.word else '',
        foot=paint(theme, (', '.join(notes), 'dim')),
    )


def plain_battle(view: BattleView) -> list[str]:
    """
    Write the ranking of a battle for a file.

    Args:
        view: The battle.

    Returns:
        The lines.

    """
    return [
        plain_heading(*filter(None, (
            view.title, view.verdict.text,
            'abandoned' if view.abandoned else '',
        ))),
        *filter(None, (view.outcome,)),
        *plain_standings(
            view.standings, whole=True, trimmed=view.trimmed,
            average=view.average_title,
        ),
    ]
