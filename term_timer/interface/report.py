"""Lines displayed before and after a solve."""
from functools import partial
from typing import TYPE_CHECKING

from term_timer.formatter import format_time
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.analysis import draw_analysis
from term_timer.interface.screens.analysis import plain_analysis
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.printer import print_cube_scrambled
from term_timer.stats import TARGET_ALWAYS

if TYPE_CHECKING:
    from cubing_algs.algorithm import Algorithm
    from cubing_algs.annotations import CubeOrientation
    from cubing_algs.vcube import VCube
    from rich.console import Console as RichConsole

    from term_timer.bluetooth.interface import BluetoothInterface
    from term_timer.solve import Solve


class SolveReporter:
    """
    Mixin displaying a scramble, then the analysis of its solve.

    What is displayed is chosen by the ``show_*`` attributes, set by the
    class using the mixin.
    """

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Attributes from Orienter mixin
        orientation_faces: CubeOrientation

        # Attributes from Scrambler mixin
        counter: int
        scramble: Algorithm
        scramble_oriented: Algorithm

        # Attributes from Inspecter mixin
        countdown: int

        # Attributes from Bluetooth mixin
        bluetooth_interface: BluetoothInterface | None

        # Attributes of the classes using the mixin
        free_play: bool
        show_cube: bool
        show_reconstruction: bool
        show_highlights: bool
        show_doctor: bool
        show_time_graph: bool
        show_tps_graph: bool
        show_fluency_graph: bool
        show_recognition_graph: bool

        # Properties from Orienter mixin
        @property
        def cube_orientation_moves(self) -> Algorithm:
            """The cube orientation moves from the Orienter mixin."""
            ...

    def start_line(self, cube: 'VCube') -> None:
        """Display scramble information and instructions to start solve."""
        if self.show_cube:
            print_cube_scrambled(cube, self.orientation_faces, self.scramble)

        scramble_line = f'[scramble]Scramble #{ self.counter }:[/scramble] '
        if self.cube_orientation_moves:
            scramble_line += (
                f'[rotation]{ self.cube_orientation_moves }[/rotation] '
            )
        scramble_line += f'[moves]{ self.scramble_oriented }[/moves]'

        self.console.print(scramble_line)

        if self.bluetooth_interface:
            if self.countdown:
                self.console.print(
                    'Apply the scramble on the cube to start the inspection or',
                    '[[key]q[/key]] to quit.',
                    style='consign',
                    end='',
                )
            else:
                self.console.print(
                    'Apply the scramble on the cube to init the timer or',
                    '[[key]q[/key]] to quit.',
                    style='consign',
                    end='',
                )
        elif self.countdown:
            self.console.print(
                'Press any key once scrambled to start the inspection or',
                '[[key]q[/key]] to quit.',
                style='consign',
                end='',
            )
        else:
            self.console.print(
                'Press any key once scrambled to start/stop the timer or',
                '[[key]q[/key]] to quit.',
                style='consign',
                end='',
            )

    def analysis_line(self, solve: 'Solve') -> None:
        """
        Display the analysis of a solve whose moves are known.

        Args:
            solve: The solve, its method and orientation set.

        """
        view = DetailView(
            reconstruction=self.show_reconstruction,
            graphs=GraphsView(
                time=self.show_time_graph,
                tps=self.show_tps_graph,
                fluency=self.show_fluency_graph,
                recognition=self.show_recognition_graph,
            ),
            highlights=self.show_highlights,
            doctor=self.show_doctor,
        )
        SCREEN.present(
            partial(draw_analysis, solve, view),
            partial(plain_analysis, solve, view),
        )

        link = (
            solve.link_term_timer
            if not self.free_play
            else solve.link_alg_cubing
        )
        self.console.print(
            f'[localhost][link={ link }]'
            f'Analysis #{ self.counter }:[/link][/localhost] '
            f'{ solve.report_line }',
        )

    def print_projections(
            self, rows: list[tuple[int, int, int, int]],
    ) -> None:
        """
        Display what the next solve can do to the averages.

        Args:
            rows: Size of each average, the range it can reach, and the
                time to beat for a new best.

        """
        width = max(len(f'Ao{ limit }') for limit, *_ in rows)
        for limit, bpa, wpa, target in rows:
            style = f'ao{ limit }' if limit in {5, 12, 100, 1000} else 'result'
            label = f'Ao{ limit }'.ljust(width)
            low = format_time(bpa).strip()
            high = format_time(wpa).strip()
            line = (
                f'[estimate]Estimate #{ self.counter + 1 }:[/estimate] '
                f'[{ style }]{ label }[/{ style }] '
                f'[result]\\[{ low } - { high }][/result]'
            )
            if target == TARGET_ALWAYS:
                line += ' [record]PB any[/record]'
            elif target >= 0:
                line += f' [best]PB ≤ { format_time(target).strip() }[/best]'
            self.console.print(line)
