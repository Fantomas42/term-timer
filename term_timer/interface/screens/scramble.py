"""A cube scrambled, how much it is, and a scramble being applied."""
from functools import lru_cache
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.constants import FACE_ORDER
from cubing_algs.vcube import VCube
from rich.text import Text

from term_timer.formatter import format_float
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.bar import progress
from term_timer.interface.design.bricks.cube import cube
from term_timer.interface.design.bricks.frame import RULE
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.row import GUTTER
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.race import draw_target
from term_timer.interface.screens.race import spell_target
from term_timer.interface.screens.training import CaseView
from term_timer.interface.screens.training import draw_case
from term_timer.interface.screens.training import draw_title
from term_timer.interface.screens.training import plain_case

# Size of the largest cube whose six faces hold side by side in a compact
# screen
LARGEST_COMPACT: Final = 5

# What is said of a cube once scrambled, and what to do then
SOLVE_IT: Final = (
    'Cube scrambled and ready to be solved!',
    'Start solving to launch the timer.',
)


class Scrambling(NamedTuple):
    """What a scramble does to a cube."""

    # Share of the facelets moved, as 93.75%
    share: str
    edges_oriented: bool


def scrambling(scramble: Algorithm, size: int) -> Scrambling:
    """
    Measure a scramble.

    Args:
        scramble: The scramble.
        size: Size of the cube.

    Returns:
        How much of the cube it moves, and whether it leaves the edges
        oriented.

    """
    impacts = scramble.impacts(size)
    patterns = impacts.cubies_patterns

    return Scrambling(
        f'{ format_float(impacts.facelets_scrambled_percent * 100) }%',
        bool(patterns and 'EO_COMPLETE' in patterns.orientation),
    )


def draw_scrambled(
        state: VCube,
        scramble: Algorithm,
        orientation: CubeOrientation,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw a cube scrambled, and how much it is at its end.

    Args:
        state: The cube, scrambled.
        scramble: Its scramble.
        orientation: How the cube is held.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return draw_cube(
        state, scrambling(scramble, state.size), orientation, theme, width,
    )


def draw_cube(
        state: VCube,
        done: Scrambling,
        orientation: CubeOrientation,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw a cube whose scramble is measured already.

    Args:
        state: The cube, scrambled.
        done: How much it is.
        orientation: How the cube is held.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    share, edges_oriented = done
    note = paint(theme, (hold(share), 'bold scrambled'))
    if edges_oriented:
        note = paint(theme, note, ' ', ('EO', 'bold eo'))

    return cube(state, width, orientation=orientation, note=note)


def plain_cube(state: VCube) -> list[str]:
    """
    Write a cube, a column a face.

    Args:
        state: The cube.

    Returns:
        The faces, then their facelets row by row.

    """
    facelets, size = state.state, state.size
    rows = [
        [
            facelets[start + rank * size:start + (rank + 1) * size]
            for start in range(0, len(facelets), size * size)
        ]
        for rank in range(size)
    ]

    return plain_table([Column(name) for name in FACE_ORDER], rows)


class Numbered(NamedTuple):
    """
    A scramble of a series, made to be done elsewhere.

    Attributes:
        rank: Its place in the series.
        moves: The scramble.
        done: How much it scrambles the cube.
        state: The cube, scrambled, None to leave it out.

    """

    rank: int
    moves: Algorithm
    done: Scrambling
    state: VCube | None = None

    @property
    def remark(self) -> str:
        """What is told after the moves, as a comment of them."""
        share, edges_oriented = self.done
        marked = ' EO' if edges_oriented else ''

        return f'// { self.moves.metrics.htm } HTM { share }{ marked }'


def draw_numbered(
        view: Numbered, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a scramble of a series, and the cube under it.

    Args:
        view: The scramble.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    lines = wrap(paint(
        theme, (hold(f'Scramble #{ view.rank }:'), 'scramble'), ' ',
        (str(view.moves), 'bold moves'), ' ',
        (hold(view.remark), 'comment'),
    ), width)
    if view.state:
        lines += cube(view.state, width, orientation='UF')

    return lines


def plain_numbered(view: Numbered) -> list[str]:
    """
    Write a scramble for a file, which ``solve`` can read again.

    Args:
        view: The scramble.

    Returns:
        The scramble on a line, those of the cube being comments: their
        letters are those of moves.

    """
    return [
        f'Scramble #{ view.rank }: { view.moves } { view.remark }',
        *(
            f'// { line }'
            for line in (plain_cube(view.state) if view.state else ())
        ),
    ]


class Picture(NamedTuple):
    """
    A cube to show next to its scramble.

    Attributes:
        state: The cube, scrambled.
        done: How much it is, None to leave it out.
        orientation: How it is held.
        mode: Step it is drawn for, which only shows what matters of it.

    """

    state: VCube
    done: Scrambling | None
    orientation: CubeOrientation
    mode: str = ''


@lru_cache(maxsize=4)
def draw_picture(
        picture: Picture, theme: TerminalTheme, width: int,
) -> tuple[Text, ...]:
    """
    Draw a cube, once for all the moves of its scramble.

    Args:
        picture: The cube, which nothing turns any more.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, shared: the bricks copy what they lay out.

    """
    state, done, orientation, mode = picture
    if done is None:
        return tuple(cube(state, width, orientation=orientation, mode=mode))

    return tuple(draw_cube(state, done, orientation, theme, width))


@lru_cache(maxsize=4)
def draw_head(
        case: CaseView | None,
        picture: Picture | None,
        theme: TerminalTheme,
        width: int,
) -> tuple[Text, ...]:
    """
    Draw what is above a scramble, once for all its moves.

    Args:
        case: The case it leads to, None for a whole solve.
        picture: The cube, None to leave it out.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, shared.

    """
    drawn = draw_picture(picture, theme, width) if picture else ()
    if case:
        return tuple(draw_case(case, drawn, theme, width))

    return (*drawn, Text()) if drawn else ()


class Applying(NamedTuple):
    """
    A scramble to apply, and how it goes.

    Attributes:
        title: What the attempt is called.
        moves: The scramble, as the solver reads it.
        rotation: How to hold the cube first, empty for no rotation.
        advice: What to do.
        picture: The cube once scrambled, None to leave it out.
        followed: Whether a cube tells how it goes.
        done: Moves done as they should be.
        applied: What was done, with the tags of the theme.
        complete: Whether the cube is scrambled, whatever the way.
        outcome: What became of it, once nothing is applied any more.
        target: The time to beat, None when nothing is raced.
        case: The case the scramble leads to, None for a whole solve.
        sequel: What is said once the cube is scrambled, and what to do.
        correction: The rotation giving its hold back to a cube which seems
            held wrong, told instead of the advice; empty for none.
        time: Nanoseconds from its first move to its last one, 0 when it is
            not known.
        tps: Quarter turns a second over that time.

    """

    title: str
    moves: tuple[str, ...]
    rotation: str = ''
    advice: str = ''
    picture: Picture | None = None
    followed: bool = False
    done: int = 0
    applied: str = ''
    complete: bool = False
    outcome: str | None = None
    target: int | None = None
    case: CaseView | None = None
    sequel: tuple[str, str] = SOLVE_IT
    correction: str = ''
    time: int = 0
    tps: float = 0


def draw_moves(theme: TerminalTheme, view: Applying) -> Text:
    """
    Write the scramble: what is done fades, the next move stands out.

    Args:
        theme: The theme to take the colours from.
        view: The scramble.

    Returns:
        A single text, copied with ordinary spaces.

    """
    parts = [(f'{ view.rotation } ', 'bold rotation')] if view.rotation else []
    for index, move in enumerate(view.moves):
        style = 'bold moves'
        if view.followed and (view.complete or index < view.done):
            style = 'dim'
        elif view.followed and index == view.done:
            style = 'bold underline next-move'
        if index:
            parts.append((' ', 'dim'))
        parts.append((move, style))

    return paint(theme, *parts)


def draw_advice(theme: TerminalTheme, view: Applying) -> Text:
    """
    Write what to do, a cube held wrong being turned first.

    Nothing tells it from the wrong face turned, hence a question.

    Args:
        theme: The theme to take the colours from.
        view: The scramble.

    Returns:
        A single text.

    """
    if view.correction:
        return paint(
            theme, ('Cube held wrong? Undo, then turn it: ', 'caution'),
            (view.correction, 'bold caution'),
        )

    return paint(theme, (view.advice, 'consign'))


def draw_applied(  # ruff: ignore[too-many-parameters]
        applied: str, theme: TerminalTheme, width: int, *,
        rotation: str = '', complete: bool = False,
        sequel: tuple[str, str] = SOLVE_IT,
) -> list[Text]:
    """
    Write the moves applied so far, each under the one asked.

    The rotation is only recalled, no cube telling whether it was done: its
    colours, one an axis, are not those of the moves.

    Args:
        applied: The moves, with the tags of the theme.
        theme: The theme to take the colours from.
        width: Columns available.
        rotation: The one opening the scramble, empty for none.
        complete: Whether the cube is scrambled.
        sequel: What is said then, and what to do.

    Returns:
        The lines, none wider than asked.

    """
    return row(
        theme, 'Applied',
        paint(
            theme, (sequel[0], 'bold good'), (f' { sequel[1] }', 'dim'),
        ) if complete else paint(
            theme,
            *(
                (f'{ move } ', f'bold rotation_{ move[0] }')
                for move in rotation.split()
            ),
            markup(theme, applied),
        ),
        width, 'applied',
    )


def draw_outcome(theme: TerminalTheme, view: Applying, room: int) -> Text:
    """
    Tell what became of a scramble, on the right of its title.

    Args:
        theme: The theme to take the colours from.
        view: The scramble, nothing being applied any more.
        room: Columns left by the title. What was measured leaves the time
            to beat alone when both do not hold.

    Returns:
        The text.

    """
    # A scramble left aside is no race
    target = view.target if view.complete or not view.outcome else None
    told = draw_target(
        theme, target, view.outcome or '', 'good' if view.complete else 'dim',
    )
    if not (view.complete and view.time):
        return told

    measured = paint(
        theme, *(
            (hold(f' · { view.outcome }'), 'good'),
        ) if target is not None else (),
        (hold(' · '), 'dim'), (format_time(view.time), 'bold text'),
        (hold(' · '), 'dim'), (hold(f'{ view.tps:.2f} TPS'), 'tps'),
    )
    whole = Text.assemble(told, measured)

    return told if target is not None and whole.cell_len > room else whole


def draw_applying(
        view: Applying, room: int | None, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a scramble and how it goes, up to what became of it.

    Args:
        view: The scramble.
        room: Rows the drawing can take while it lives, the cube being the
            first to leave when it does not hold; None for no limit.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    if view.picture is None or view.picture.state.size <= LARGEST_COMPACT:
        width = compact(width)
    space = inner(width)
    title = (
        draw_title(theme, view.title, view.case) if view.case
        else paint(theme, (view.title, 'bold text'))
    )
    body = row(theme, 'Scramble', draw_moves(theme, view), space, 'scramble')
    if view.followed and (view.outcome is None or view.complete):
        body += draw_applied(
            view.applied, theme, space,
            rotation=view.rotation, complete=view.complete,
            sequel=view.sequel,
        )
        if not view.complete:
            body += row(
                theme, '', progress(
                    theme, view.done, len(view.moves), space - GUTTER,
                    'applied',
                )[0],
                space,
            )

    head = draw_head(view.case, view.picture, theme, space)

    if view.outcome is None:
        def draw(block: tuple[Text, ...]) -> list[Text]:
            return living_frame(
                theme, title,
                [*block, *body, draw_advice(theme, view)],
                width,
                state=draw_target(theme, view.target, 'scrambling', 'dim'),
            )

        lines = draw(head)
        if view.picture and room is not None and len(lines) > room:
            return draw(draw_head(view.case, None, theme, space))
        return lines

    return frame(
        theme, title, [*head, *body], width,
        colour='good' if view.complete else 'line',
        # The light before the title, and the spaces between both
        state=draw_outcome(theme, view, width - RULE - title.cell_len - 4),
    )


def plain_applying(view: Applying) -> list[str]:
    """
    Write a scramble for a file.

    Args:
        view: The scramble.

    Returns:
        The lines, the whole scramble being on one of them.

    """
    moves = ' '.join(view.moves)
    sheet = [
        ('Scramble', f'{ view.rotation } { moves }'.strip()),
    ]
    if view.case:
        sheet = [*plain_case(view.case), *sheet]
    if view.picture and view.picture.done:
        share, edges_oriented = view.picture.done
        sheet.append(('Scrambled', f'{ share }{ " EO" * edges_oriented }'))

    return [
        plain_heading(
            view.title, *filter(None, [spell_target(view.target)]),
        ),
        *plain_sheet(sheet),
        *(plain_cube(view.picture.state) if view.picture else []),
    ]
