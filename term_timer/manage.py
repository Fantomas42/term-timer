"""Changes of the solves shown to the user, and series of scrambles."""
from datetime import datetime
from datetime import timezone
from random import Random
from typing import TYPE_CHECKING

from term_timer.client.writing import SolveWriter
from term_timer.client.writing import WritingError
from term_timer.constants import SolveFlagInput
from term_timer.formatter import format_flag
from term_timer.formatter import format_float
from term_timer.formatter import format_time
from term_timer.formatter import sanitize_markup_text
from term_timer.interface.console import console
from term_timer.printer import print_cube_scrambled
from term_timer.scrambler import scrambler
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.solve import SolveData


class SolveManager:
    """
    Shows a solve, and changes it once the user agrees.

    The solve is the one read by the command, before anything was
    written: its date goes with every change, and the daemon refuses to
    write on another one.
    """

    def __init__(
            self, writer: SolveWriter, cube: int, session: str,
            solve_id: int, stack: 'list[SolveData]',
    ) -> None:
        """
        Initialize the SolveManager with cube, session, and solve ID.

        Args:
            writer: What asks the daemon for the changes.
            cube: The cube size (e.g., 3 for 3x3x3).
            session: The name of the session containing the solve.
            solve_id: The one-based solve number to manage, 0 being the
                last one and -1 the one before.
            stack: The solves of the session.

        """
        self.writer = writer
        self.cube = cube
        self.session = '' if session == 'default' else session
        self.solve_id = solve_id
        self.stack = stack
        # Whether a change was asked for, and is not written for sure
        self.failed = False

        self.solve = self.get_solve()

    def get_solve(self) -> Solve | None:
        """
        Retrieve the solve at the specified index from the solve stack.

        Returns:
            The solve object if found, None if the solve ID is invalid.

        """
        index = self.solve_id - 1
        try:
            data = self.stack[index]
        except IndexError:
            console.print(
                f'Invalid solve #{ self.solve_id }',
                style='warning',
            )
            return None

        return Solve(
            **data,
            session=self.session,
            cube_size=self.cube,
            solve_id=index % len(self.stack) + 1,
        )

    def write(self, solve: Solve, command: str, **changes: str) -> bool:
        """
        Have the daemon change the solve, and tell when it does not.

        Args:
            solve: The solve, as it was shown.
            command: Name of the change.
            changes: What there is to write.

        Returns:
            Whether it is written.

        """
        try:
            self.writer.write(
                command,
                cube_size=self.cube,
                session=self.session,
                id=solve.solve_id,
                date=solve.date,
                **changes,
            )
        except WritingError as error:
            self.failed = True
            console.print(f'😱 { error }', style='warning', markup=False)
            return False

        return True

    def display_solve(self) -> None:
        """Display solve details before editing."""
        if self.solve is None:
            return

        date = self.solve.datetime.astimezone().strftime('%Y-%m-%d %H:%M')

        header = (
            f'[localhost][link={ self.solve.link_term_timer }]'
            f'Solve #{ self.solve_id}'
            '[/link][/localhost]'
        )

        console.print(
            header,
            f'[time]{ format_time(self.solve.time) }[/time]',
            f'[date]{ date }[/date]',
            format_flag(self.solve.flag),
        )
        if self.solve.advanced:
            console.print(self.solve.report_line)

    @staticmethod
    def confirm(text: str) -> bool:
        """
        Display solve details and prompt user for confirmation.

        Args:
            text: The confirmation question to display.

        Returns:
            True if user confirms with 'y', False otherwise.

        """
        confirm = console.input(f'[confirm]{ text } (y/N)[/confirm] ')

        return confirm == 'y'

    def update_flag(self, flag: SolveFlagInput, *, yes: bool = False) -> None:
        """
        Update the flag status of the solve with user confirmation.

        Args:
            flag: The new flag value to apply (OK, DNF, or +2).
            yes: If True, skip confirmation prompt.

        """
        if self.solve is None:
            return

        if self.solve.advanced:
            console.print(
                f'Solve #{ self.solve_id } flag cannot be edited: '
                'the recorded moves are authoritative',
                style='warning',
            )
            return

        if yes or self.confirm(
                f'Are you sure to mark this solve as "{ flag }" ?',
        ):
            if self.write(
                    self.solve, 'solves.edit',
                    flag='' if flag == 'OK' else flag,
            ):
                console.print(
                    f'Solve #{ self.solve_id } flag updated',
                    style='success',
                )
        else:
            console.print(
                f'Solve #{ self.solve_id } flag untouched',
                style='caution',
            )

    def update_comment(self, comment: str, *, yes: bool = False) -> None:
        """
        Update the comment of the solve with user confirmation.

        Args:
            comment: The new comment to apply.
            yes: If True, skip confirmation prompt.

        """
        if self.solve is None:
            return

        if yes or self.confirm(
                'Are you sure to update the comment to '
                f'"{ sanitize_markup_text(comment) }" ?',
        ):
            if self.write(self.solve, 'solves.edit', comment=comment):
                console.print(
                    f'Solve #{ self.solve_id } comment updated',
                    style='success',
                )
        else:
            console.print(
                f'Solve #{ self.solve_id } comment untouched',
                style='caution',
            )

    def delete(self) -> None:
        """Permanently delete the solve after user confirmation."""
        if self.solve is None:
            return

        if self.confirm(
                'Are you sure you want to permanently delete this solve ?',
        ):
            if self.write(self.solve, 'solves.delete'):
                console.print(
                    f'Solve #{ self.solve_id } deleted',
                    style='success',
                )
        else:
            console.print(
                f'Solve #{ self.solve_id } untouched',
                style='caution',
            )


class ScrambleManager:
    """
    Generates and displays multiple cube scrambles for practice sessions.

    This class creates random scrambles for speedcubing practice outside of
    the timer, with optional cube visualization and scramble analysis.
    """

    def __init__(  # noqa: PLR0913
            self, *,
            cube_size: int,
            scrambles: int,
            iterations: int,
            easy_cross: bool,
            x_cross: bool,
            edges_oriented: bool,
            show_cube: bool,
            linear: bool,
            no_color: bool,
            output_format: str,
            seed: str,
            rng: Random,
    ) -> None:
        """
        Initialize the ScrambleManager with scramble generation parameters.

        Args:
            cube_size: The cube size (e.g., 3 for 3x3x3).
            scrambles: The number of scrambles to generate.
            iterations: The number of random moves per scramble (0 for auto).
            easy_cross: Whether to generate scrambles with easy crosses.
            x_cross: Whether to generate scrambles with x-cross.
            edges_oriented: Whether to generate scrambles with edges oriented.
            show_cube: Whether to display visual cube representations.
            linear: Wether to display the cube in linear.
            no_color: Do not use color to display the cube.
            output_format: Output format ('terminal' or 'markdown').
            seed: Seed used for the RNG.
            rng: Random number generator.

        """
        self.cube_size = cube_size
        self.scrambles = scrambles
        self.iterations = iterations
        self.easy_cross = easy_cross
        self.x_cross = x_cross
        self.edges_oriented = edges_oriented
        self.show_cube = show_cube
        self.linear = linear
        self.no_color = no_color
        self.output_format = output_format
        self.seed = seed
        self.rng = rng

    def run(self) -> None:
        """
        Generate and display the configured number of scrambles.

        Routes to the appropriate output method based on format setting.
        """
        if self.output_format == 'markdown':
            self.run_markdown()
        else:
            self.run_terminal()

    def run_terminal(self) -> None:
        """
        Generate and display scrambles in terminal format.

        For each scramble, displays the move sequence and optionally shows
        the cube visualization with scrambled percentage (3x3x3 only).
        """
        for counter in range(self.scrambles):
            scramble, cube = scrambler(
                cube_size=self.cube_size,
                iterations=self.iterations,
                easy_cross=self.easy_cross,
                x_cross=self.x_cross,
                edges_oriented=self.edges_oriented,
                rng=self.rng,
            )
            scramble_line = (
                f'[scramble]Scramble #{ counter + 1 }:[/scramble] '
                f'[moves]{ scramble }[/moves] '
                f'[comment]// { scramble.metrics.htm } HTM[/comment]'
            )

            if not self.show_cube:
                scrambled_percent = (
                    scramble.impacts(
                        self.cube_size,
                    ).facelets_scrambled_percent * 100
                )
                scramble_line += (
                    f' [comment]{ format_float(scrambled_percent) }%[/comment]'
                )
                if self.edges_oriented:
                    scramble_line += (
                        ' [comment]EO[/comment]'
                    )

            console.print(scramble_line)

            if self.show_cube:
                print_cube_scrambled(cube, 'UF', scramble)

    def run_markdown(self) -> None:
        """
        Generate and display scrambles in markdown format.

        Produces a formatted markdown document with metadata header,
        scramble sequences, HTM counts, and optional emoji cube visualizations.
        """
        output_lines: list[str] = []

        # Document header
        output_lines.extend(('# Scrambles', ''))

        # Metadata section
        now = datetime.now(timezone.utc).astimezone()  # noqa: UP017
        timestamp = now.strftime('%Y-%m-%d %H:%M:%S')

        cube_size_str = (
            f'**Cube Size:** '
            f'{ self.cube_size }x{ self.cube_size }x{ self.cube_size }'
        )
        output_lines.extend((
            f'**Generated:** { timestamp }',
            cube_size_str,
            f'**Count:** { self.scrambles }',
        ))
        params = []

        if self.seed:
            params.append(f'- Seed: { self.seed }')

        if self.iterations:
            params.append(f'- Iterations: { self.iterations }')

        if self.easy_cross:
            params.append('- Easy Cross: Yes')
        elif self.x_cross:
            params.append('- X-Cross: Yes')
        elif self.edges_oriented:
            params.append('- Edges Oriented: Yes')

        if params:
            output_lines.extend(['**Customization:**', *params])

        output_lines.extend(('', '---', ''))

        # Generate scrambles
        for counter in range(self.scrambles):
            scramble, cube = scrambler(
                cube_size=self.cube_size,
                iterations=self.iterations,
                easy_cross=self.easy_cross,
                x_cross=self.x_cross,
                edges_oriented=self.edges_oriented,
                rng=self.rng,
            )

            # Scramble header and details
            output_lines.extend((
                f'## Scramble #{ counter + 1 }',
                '',
                f'**Moves:** { scramble }',
                f'**HTM:** { scramble.metrics.htm }',
            ))

            scrambled_percent = (
                scramble.impacts(
                    self.cube_size,
                ).facelets_scrambled_percent * 100
            )
            scrambled_str = (
                f'**Scrambled:** { format_float(scrambled_percent) }%'
            )
            output_lines.extend((scrambled_str, ''))

            # Cube visualization if requested
            if self.show_cube:
                output_lines.append('### Cube Visualization')

                cube_display = cube.display(
                    orientation='UF',
                    facelet='no-color' if self.no_color else 'emoji',
                    layout='linear' if self.linear else '',
                )
                output_lines.extend((
                    '```',
                    cube_display.rstrip('\n'),
                    '```',
                    '',
                ))

            output_lines.append('---')
            if counter < self.scrambles - 1:
                output_lines.append('')

        # Print the complete markdown document
        print('\n'.join(output_lines))  # noqa: T201
