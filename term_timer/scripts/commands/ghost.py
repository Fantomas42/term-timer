"""Ghost racing command."""
from argparse import Namespace
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.race import GhostClient
from term_timer.client.request import race_request
from term_timer.client.review import ghost_subject
from term_timer.client.review import print_scramble_details
from term_timer.client.review import print_scramble_review
from term_timer.client.review import read_attempts
from term_timer.constants import GHOSTS_DIRECTORY
from term_timer.formatter import format_cube_option
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.ghosts import draw_ghosts
from term_timer.interface.screens.ghosts import plain_ghosts
from term_timer.interface.screens.notice import notice
from term_timer.protocol.frames import ErrorCode
from term_timer.scripts.commands.tools import spell_selection

if TYPE_CHECKING:
    from term_timer.annotations import GhostReport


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
        SCREEN.present(*notice(
            'none', 'No attempt recorded yet on this scramble.',
            f'term-timer ghost { options.reference }'
            f'{ format_cube_option(options.cube) }',
        ))
        return 1

    if options.detail:
        return print_scramble_details(options, attempts)

    return print_scramble_review(
        options, attempts,
        ghost_subject(found['key'], found['label'], options.cube),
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
    ghosts = cast('list[GhostReport]', answer['ghosts'])
    if not ghosts:
        SCREEN.present(*notice(
            'none', 'No ghost recorded yet.',
            f'term-timer ghost ID{ format_cube_option(options.cube) }',
        ))
        return 1

    # Every scramble is listed: only their ranks depend on the selection
    selected = (
        options.include_sessions or options.exclude_sessions
        or options.devices
    )
    note = spell_selection(options) if selected else ''
    SCREEN.present(
        partial(draw_ghosts, ghosts, options.cube, note),
        partial(plain_ghosts, ghosts, options.cube, note),
    )

    return 0


async def ghost(options: Namespace) -> int:
    """
    Race a live solve against a recorded ghost on the same scramble.

    Returns:
        Exit code (0 for success, 1 on resolution errors).

    """
    if not options.summary and not options.reference:
        SCREEN.present(*notice(
            'bad', 'Provide the id or the key of a reference solve to race.',
            f'term-timer list{ format_cube_option(options.cube) }',
        ))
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
        command = ''
        if error.code == ErrorCode.NOT_FOUND:
            # A rank is the one of a solve, a key the one of a ghost
            found_in = 'list' if options.reference.isdecimal() else 'ghost -l'
            command = (
                f'term-timer { found_in }{ format_cube_option(options.cube) }'
            )
        SCREEN.present(*notice('bad', str(error), command))
        return 1
