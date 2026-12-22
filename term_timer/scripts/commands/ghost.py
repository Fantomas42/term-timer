"""Ghost racing command."""
from argparse import Namespace
from typing import Any
from typing import Final

from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.race import GhostClient
from term_timer.client.request import race_request
from term_timer.client.review import print_scramble_details
from term_timer.client.review import print_scramble_review
from term_timer.client.review import read_attempts
from term_timer.constants import GHOSTS_DIRECTORY
from term_timer.formatter import format_time
from term_timer.formatter import sanitize_markup_text
from term_timer.interface.console import console
from term_timer.interface.stats import cube_name
from term_timer.protocol.frames import ErrorCode

KEY_SHORT: Final[int] = 8


def ghost_target(options: Namespace) -> dict[str, Any]:
    """
    Name the scramble to race the way the daemon takes it.

    A number is the rank of a solve among the ones the session options
    select, as in ``detail``; anything else is the beginning of a key
    that ``--summary`` shows. The rank is the handy shortcut, the key the
    permanent address.

    Returns:
        The reference, and where a rank is looked for.

    """
    reference = options.reference

    return {
        'reference': int(reference) if reference.isdecimal() else reference,
        **ghost_pool(options),
    }


def ghost_pool(options: Namespace) -> dict[str, Any]:
    """
    Tell where the reference of a race is looked for.

    Returns:
        The sessions and the cubes.

    """
    return {
        'sessions': options.include_sessions,
        'excluded': options.exclude_sessions,
        'devices': options.devices,
    }


async def ghost_attempts(daemon: Consultation, options: Namespace) -> int:
    """
    Show the attempts on a scramble, or the detail of the ones named.

    Every attempt races the same scramble, so the review closes on the
    doctor report of that scramble.

    Returns:
        Exit code (0 for success, 1 if the scramble has no attempts or
        an id names no attempt).

    """
    found = await daemon.ask(
        'ghosts.get', cube_size=options.cube, **ghost_target(options),
    )
    attempts = read_attempts(
        found['solves'], options.cube, found['key'], GHOSTS_DIRECTORY,
    )
    if not attempts:
        console.print(
            '🤔 No ghost attempts recorded yet for this scramble.',
            style='warning',
        )
        return 1

    if options.detail:
        return print_scramble_details(options, attempts)

    return print_scramble_review(
        options, attempts, f'Summary on Ghost { found["label"] }',
    )


async def ghost_summary(daemon: Consultation, options: Namespace) -> int:
    """
    Browse the ghost library: one row per raced scramble.

    Each row carries the two ways of naming the scramble: the rank of the
    solve it started from, when the selection holds it, and its key, that
    never moves. The time is the one a race on it has to beat, a scramble
    whose attempts are all DNF having none.

    Returns:
        Exit code (0 for success, 1 if no ghost scrambles exist).

    """
    answer = await daemon.ask(
        'ghosts.list', cube_size=options.cube, **ghost_pool(options),
    )
    if not answer['ghosts']:
        console.print(
            '🤔 No ghost scrambles recorded yet.', style='warning',
        )
        return 1

    console.print(
        f'[title]Ghost Library for { cube_name(options.cube) }[/title]',
    )
    for row in answer['ghosts']:
        label = f'#{ row["id"] }' if row['id'] else '---'
        console.print(
            f'[localhost]{ label:>5}[/localhost] '
            f'[comment]{ row["key"][:KEY_SHORT] }[/comment] '
            f'[time]{ format_time(row["best"]) }[/time] '
            f'[stats]{ row["attempts"]:>3} attempts[/stats] '
            f'[consign]{ sanitize_markup_text(row["scramble"]) }[/consign]',
        )

    return 0


async def ghost(options: Namespace) -> int:
    """
    Race a live solve against a recorded ghost on the same scramble.

    Returns:
        Exit code (0 for success, 1 on resolution errors).

    """
    if not options.summary and not options.reference:
        console.print(
            '🤔 Provide the id or the key of a reference solve to race.',
            style='warning',
        )
        return 1

    if not (options.summary or options.detail or options.review):
        return await GhostClient(
            options, race_request(options, **ghost_target(options)),
        ).run()

    try:
        async with Consultation('term-timer ghost') as daemon:
            if options.summary:
                return await ghost_summary(daemon, options)
            return await ghost_attempts(daemon, options)
    except ConsultationError as error:
        icon = '' if error.code == ErrorCode.NOT_FOUND else '😱 '
        console.print(f'{ icon }{ error }', style='warning', markup=False)
        return 1
