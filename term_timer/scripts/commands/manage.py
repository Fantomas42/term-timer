"""Manage command."""
import asyncio
import json
from argparse import Namespace
from pathlib import Path
from random import Random
from typing import Any

from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.consultation import converted_solves
from term_timer.client.consultation import stored_solves
from term_timer.client.writing import SolveWriter
from term_timer.interface.console import console
from term_timer.interface.console import error_console
from term_timer.manage import ScrambleManager
from term_timer.manage import SolveManager


async def read_session(cube: int, session: str, name: str) -> list[Any]:
    """
    Read the solves a change is about.

    Args:
        cube: Size of the cube.
        session: Name of the session.
        name: What is asking.

    Returns:
        The solves of the session, oldest first.

    """
    async with Consultation(name) as daemon:
        return await stored_solves(
            daemon.ask, cube_size=cube,
            session='' if session == 'default' else session,
        )


def change_solves(command: str, options: Namespace) -> int:
    """
    Edit or delete solves.

    They are all read before the first change: whatever happens to the
    session next, a number keeps meaning the solve it meant.

    Args:
        command: ``edit`` or ``delete``.
        options: The parsed command options.

    Returns:
        Exit code (0 for success, 1 when a change is not written).

    """
    name = f'term-timer { command }'
    try:
        stack = asyncio.run(
            read_session(options.cube, options.session, name),
        )
    except ConsultationError as error:
        console.print(f'😱 { error }', style='warning', markup=False)
        return 1

    writer = SolveWriter(name)
    failed = False

    for solve_id in (
            options.solves if command == 'edit' else [options.solve]
    ):
        manager = SolveManager(
            writer, options.cube, options.session, solve_id, stack,
        )
        manager.display_solve()

        if command == 'delete':
            manager.delete()
        else:
            if options.flag:
                manager.update_flag(options.flag, yes=options.yes)
            if options.comment:
                manager.update_comment(options.comment, yes=options.yes)
        failed = failed or manager.failed

    return int(failed)


async def convert(
        name: str, command: str, **args: Any,  # ruff: ignore[any-type]
) -> tuple[dict[str, Any], list[Any]]:
    """
    Have the daemon convert files into solves.

    What is not a solve goes to the error output: the other one is
    redirected to a file.

    Args:
        name: What is asking.
        command: Name of the question.
        args: Which files.

    Returns:
        What the daemon says of the files, and the solves.

    """
    async with Consultation(name, notices=error_console) as daemon:
        return await converted_solves(daemon.ask, command, **args)


def import_solves(source: str) -> int:
    """
    Print the solves of an external timer export file.

    Args:
        source: Path to the export file to import.

    Returns:
        Exit code: 0 for success, 1 for invalid format.

    """
    try:
        answer, solves = asyncio.run(convert(
            'term-timer import', 'solves.import',
            path=str(Path(source).absolute()),
        ))
    except ConsultationError as error:
        error_console.print(f'😱 { error }', style='warning', markup=False)
        return 1

    if not answer['recognised']:
        console.print('Invalid export format', style='warning')
        return 1

    print(json.dumps(solves, indent=1))  # ruff: ignore[print]

    return 0


def merge_sessions(paths: list[str]) -> int:
    """
    Print the solves of several session files, sorted by date.

    Args:
        paths: The files.

    Returns:
        Exit code (0 for success).

    """
    try:
        answer, solves = asyncio.run(convert(
            'term-timer merge', 'sessions.merge',
            paths=[str(Path(path).absolute()) for path in paths],
        ))
    except ConsultationError as error:
        error_console.print(f'😱 { error }', style='warning', markup=False)
        return 1

    for rank in answer['missing']:
        console.print(
            f'Invalid solve file "{ Path(paths[rank]) }"',
            style='warning',
        )

    print(json.dumps(solves, indent=1))  # ruff: ignore[print]

    return 0


def manage(command: str, options: Namespace) -> int:
    """
    Manage solve data.

    Returns:
        Exit code (0 for success).

    """
    if command == 'import':
        return import_solves(options.source)

    if command == 'merge':
        return merge_sessions(options.sessions)

    if command == 'edit' and not options.flag and not options.comment:
        console.print(
            '🤔 Nothing to edit, use --flag or --comment at least.',
            style='warning',
        )
        return 0

    if command in {'edit', 'delete'}:
        return change_solves(command, options)

    if command == 'scramble':
        rng = Random(options.seed) if options.seed else Random()  # ruff: ignore[suspicious-non-cryptographic-random-usage]

        scramble_manager = ScrambleManager(
            cube_size=options.cube,
            scrambles=options.scrambles,
            iterations=options.iterations,
            easy_cross=options.easy_cross,
            x_cross=options.x_cross,
            edges_oriented=options.edges_oriented,
            show_cube=options.show_cube,
            linear=options.linear,
            no_color=options.no_color,
            output_format=options.format,
            seed=options.seed,
            rng=rng,
        )
        scramble_manager.run()

    return 0
