"""The screen of the capture of the gyroscope: one thing to read at a time."""
from types import TracebackType
from typing import Final
from typing import NamedTuple
from typing import Self

from cubing_algs.parsing import parse_moves
from rich import box
from rich.align import Align
from rich.console import Console
from rich.console import Group
from rich.live import Live
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text

# Name and colour of each phase
PHASES: Final[dict[str, tuple[str, str]]] = {
    'pause': ('Pause', 'white'),
    'read': ('Lis, ne bouge pas encore', 'cyan'),
    'ready': ('Prépare-toi, cube immobile', 'yellow'),
    'scramble': ('Mélange', 'yellow'),
    'do': ('GO', 'green'),
    'hold': ('Stop, tiens le cube', 'magenta'),
    'good': ("C'est bon", 'green'),
    'bad': ('On la refait', 'red'),
    'back': ('Reviens', 'blue'),
    'lost': ('Lien perdu', 'red'),
    'end': ('Bilan', 'white'),
}

DRAWINGS: Final[dict[str, str]] = {
    'x': '┌─────┐\n│  ▲  │\n│  │  │\n│  │  │\n└─────┘',
    "x'": '┌─────┐\n│  │  │\n│  │  │\n│  ▼  │\n└─────┘',
    'y': '┌─────┐\n│     │\n│ ◀── │\n│     │\n└─────┘',
    "y'": '┌─────┐\n│     │\n│ ──▶ │\n│     │\n└─────┘',
    'z': '┌─────┐\n│ ──╮ │\n│   │ │\n│   ▼ │\n└─────┘',
    "z'": '┌─────┐\n│ ╭── │\n│ │   │\n│ ▼   │\n└─────┘',
}

DIGITS: Final[dict[str, str]] = {
    '3': '███\n  █\n███\n  █\n███',
    '2': '███\n  █\n███\n█  \n███',
    '1': ' █ \n██ \n █ \n █ \n███',
    'GO': '███ ███\n█   █ █\n█ █ █ █\n█ █ █ █\n███ ███',
}


class View(NamedTuple):
    """What there is on the screen."""

    phase: str
    head: str = ''
    say: str = ''
    notation: str = ''
    # The hold to be in, when it matters
    hold: str = ''
    note: str = ''
    big: str = ''
    keys: str = 'Espace : pause    R : refaire la précédente    Q : quitter'


def draw_rotations(notation: str) -> Text | None:
    """
    Draw the rotations of a cue made of nothing else.

    Args:
        notation: The moves.

    Returns:
        An arrow each, side by side.

    """
    moves = [str(move) for move in parse_moves(notation)]
    if not moves or any(move[0] not in 'xyz' for move in moves):
        return None

    drawings = [
        DRAWINGS[move.removesuffix('2')].splitlines() for move in moves
    ]
    lines = [
        '   '.join(rows) for rows in zip(*drawings, strict=True)
    ]
    lines.append('   '.join(
        ('½ tour' if move.endswith('2') else '¼ tour').center(7)
        for move in moves
    ))

    return Text('\n'.join(lines), no_wrap=True)


def draw(view: View, height: int) -> Panel:
    """
    Draw the screen.

    Args:
        view: What there is on it.
        height: Its rows.

    Returns:
        A frame, of the colour of the phase.

    """
    name, colour = PHASES[view.phase]
    parts = [Text(f' { name.upper() } ', style=f'bold reverse { colour }')]
    if view.hold:
        parts.append(Text(
            f' Prise : { view.hold } ', style='bold black on yellow',
        ))
    if view.say:
        parts.append(Text(view.say, style='bold', justify='center'))
    if view.notation:
        parts.append(Text(view.notation, style='bold cyan', justify='center'))
        if drawing := draw_rotations(view.notation):
            parts.append(drawing)
    if view.big:
        parts.append(Text(
            DIGITS.get(view.big, view.big), style=f'bold { colour }',
            no_wrap=True,
        ))
    if view.note:
        parts.append(Text(view.note, style=colour, justify='center'))

    return Panel(
        Align.center(
            Group(*(
                Padding(Align.center(part), (0, 0, 1, 0)) for part in parts
            )),
            vertical='middle',
        ),
        title=view.head, subtitle=view.keys, border_style=colour,
        box=box.HEAVY, height=height,
    )


class Stage:
    """The whole terminal, for as long as the session lasts."""

    def __init__(self, console: Console, *, whole: bool = True) -> None:
        """
        Prepare the screen.

        Args:
            console: Where to draw.
            whole: Whether to take the whole terminal, and give it back.

        """
        self.console = console
        self.view: View | None = None
        self.live = Live(
            console=console, screen=whole, auto_refresh=False,
        )

    def __enter__(self) -> Self:
        """
        Take the terminal.

        Returns:
            The screen.

        """
        self.live.start()

        return self

    def __exit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            trace: TracebackType | None,
    ) -> None:
        """Give the terminal back."""
        self.live.stop()

    def show(self, view: View) -> None:
        """
        Show something, unless it is there already.

        Args:
            view: What there is to show.

        """
        if view != self.view:
            self.view = view
            self.live.update(
                draw(view, self.console.height), refresh=True,
            )
