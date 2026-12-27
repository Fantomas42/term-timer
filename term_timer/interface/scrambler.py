"""Display of the scramble to apply, and of how it goes."""
from functools import partial
from typing import TYPE_CHECKING

from cubing_algs.algorithm import Algorithm
from rich.text import Text

from term_timer.config import CUBE_ORIENTATION
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.scramble import SOLVE_IT
from term_timer.interface.screens.scramble import Applying
from term_timer.interface.screens.scramble import Picture
from term_timer.interface.screens.scramble import draw_applied
from term_timer.interface.screens.scramble import draw_applying
from term_timer.interface.screens.scramble import draw_picture
from term_timer.interface.screens.scramble import plain_applying
from term_timer.interface.screens.scramble import scrambling

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation
    from cubing_algs.vcube import VCube

    from term_timer.bluetooth.interface import BluetoothInterface
    from term_timer.interface.screens.training import CaseView


class Scrambler:
    """
    Mixin displaying the scramble to apply.

    It lives as long as it is applied, so that it never leaves the screen
    before, whatever becomes of the window. It joins the history then.
    """

    # What an attempt is called
    noun = 'Solve'
    # What is said of a cube once scrambled, and what to do then
    sequel = SOLVE_IT

    if TYPE_CHECKING:
        # Attributes from Orienter mixin
        orientation_faces: CubeOrientation

        # Attributes from Inspecter mixin
        inspection_length: float

        # Attributes from StopWatch mixin
        target: int | None

        # Attributes of the classes using the mixin
        show_cube: bool
        bluetooth_interface: BluetoothInterface | None

        # Properties from Orienter mixin
        @property
        def cube_orientation_moves(self) -> Algorithm:
            """The cube orientation moves from the Orienter mixin."""
            ...

    def __init__(self) -> None:
        """Start without any scramble displayed."""
        super().__init__()

        self.scramble = Algorithm()
        self.scramble_oriented = Algorithm()

        self.counter: int = 0

        self.misoriented_signaled = False

        # The scramble living on the screen
        self.applying: Applying | None = None

    @property
    def attempt(self) -> str:
        """What the attempt under way is called."""
        return f'{ self.noun } #{ self.counter }'

    @property
    def advice(self) -> str:
        """What to do in front of the scramble."""
        if self.bluetooth_interface is None:
            goal = 'inspection' if self.inspection_length else 'timer'
            return f'Press any key once scrambled to start the { goal }'

        return 'Apply the scramble to ' + (
            'start the inspection' if self.inspection_length
            else 'init the timer'
        )

    def picture(self, cube: 'VCube') -> Picture:
        """
        Choose how to show the cube.

        Args:
            cube: The cube once scrambled.

        Returns:
            What to draw of it.

        """
        orientation = self.orientation_faces

        return Picture(
            cube, scrambling(self.scramble, cube.size),
            CUBE_ORIENTATION if orientation == 'auto' else orientation,
        )

    def start_line(
            self, cube: 'VCube', case: 'CaseView | None' = None,
    ) -> None:
        """
        Display the scramble to apply.

        Args:
            cube: The cube once scrambled.
            case: The case it leads to, None for a whole solve.

        """
        picture = self.picture(cube) if self.show_cube else None
        view = Applying(
            self.attempt,
            tuple(map(str, self.scramble_oriented)),
            rotation=str(self.cube_orientation_moves),
            advice=self.advice,
            picture=picture,
            followed=self.bluetooth_interface is not None,
            target=self.target,
            case=case,
            sequel=self.sequel,
        )

        if SCREEN.region is None:
            # Nothing can live there: the scramble is told at once
            SCREEN.present(
                partial(draw_applying, view._replace(outcome=''), None),
                partial(plain_applying, view),
            )
            return

        width = SCREEN.width
        # Once all applied, not to lose the cube on the way
        lines = draw_applying(
            view._replace(applied=' '.join(view.moves)),
            None, current_theme(), width,
        )
        under = self.draw_under(current_theme(), width)
        if picture and len(lines) + len(under) > SCREEN.region.room:
            # Seen above, as much of it as there is room for
            SCREEN.show(draw_picture(picture, current_theme(), width))
            view = view._replace(picture=None)

        self.applying = view
        SCREEN.live(self.draw_scramble)

    def draw_under(  # ruff: ignore[unused-self]
            self,
            theme: TerminalTheme,  # ruff: ignore[unused-method-parameter]
            width: int,  # ruff: ignore[unused-method-parameter]
    ) -> list[Text]:
        """
        Draw what lives under a scramble for as long as it is applied.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines, none here.

        """
        return []

    def draw_scramble(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the scramble as it stands.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines, none without a scramble.

        """
        if self.applying is None:
            return []

        # Neither joins the history with it
        under = (
            self.draw_under(theme, width) if self.applying.outcome is None
            else []
        )
        room = SCREEN.region.room - len(under) if SCREEN.region else None

        return [*draw_applying(self.applying, room, theme, width), *under]

    def print_scramble_frame(self, out: str, *, is_complete: bool) -> None:
        """
        Redraw the scramble with what is applied of it.

        Args:
            out: The moves applied, with the tags of the theme.
            is_complete: Whether the scramble has been fully completed.

        """
        if self.applying is None:
            SCREEN.live(partial(
                draw_applied, out,
                rotation=str(self.cube_orientation_moves),
                complete=is_complete,
            ))
            return

        self.applying = self.applying._replace(
            applied=out, complete=is_complete,
        )
        if is_complete:
            self.close_scramble('scrambled')
        else:
            SCREEN.live(self.draw_scramble)

    def scramble_done(self) -> None:
        """Take the word of a solver no cube follows."""
        if self.applying and not self.applying.followed:
            self.applying = self.applying._replace(complete=True)
            self.close_scramble('scrambled')

    def drop_scramble(self, moves: str, rank: int) -> None:
        """
        Forget the scramble on the screen, when it is about to come again.

        Args:
            moves: The scramble coming, as the solver reads it.
            rank: The one of its attempt.

        """
        if (
                self.applying and rank == self.counter
                and moves.split() == [*self.applying.moves]
        ):
            self.applying = None

    def close_scramble(self, outcome: str = '') -> None:
        """
        Let the scramble join the history, if it still lives.

        Args:
            outcome: What became of it.

        """
        if self.applying and SCREEN.region:
            self.applying = self.applying._replace(outcome=outcome)
            SCREEN.live(self.draw_scramble)
            SCREEN.settle()
        self.applying = None
