"""Battle command."""
from argparse import Namespace
from functools import partial

from term_timer.client.arena import ArenaUnreachableError
from term_timer.client.arena import ask_fingerprint
from term_timer.client.arena_launcher import ArenaLauncher
from term_timer.client.battle import BattleClient
from term_timer.client.battle import Hosting
from term_timer.client.request import complete_options
from term_timer.client.watch import WatchClient
from term_timer.constants import IDENTITY_FILE
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.battle import draw_fingerprint
from term_timer.interface.screens.battle import plain_fingerprint
from term_timer.interface.screens.notice import notice
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.identity import Identity
from term_timer.protocol.identity import IdentityError
from term_timer.protocol.invitation import PRINT_LENGTH
from term_timer.protocol.invitation import Invitation


def refuse(sentence: str, kind: MessageKind = 'bad') -> int:
    """
    Say why there is no battle.

    Args:
        sentence: The reason.
        kind: What its light tells.

    Returns:
        The exit code of the command.

    """
    SCREEN.present(*notice(kind, sentence), aside=True)

    return 1


async def find_room(where: list[str]) -> Invitation | None:
    """
    Read where the room is, its arena being recognised by the player.

    Without a link nothing tells the arena from another program: as with
    SSH, its fingerprint is compared before anything is said to it.

    Args:
        where: A link, or an address and the code of a room.

    Returns:
        The invitation, None when the player does not recognise it.

    Raises:
        BadRequestError: It leads nowhere.

    """
    if len(where) == 1:
        return Invitation.read(where[0])
    if len(where) > 2:
        msg = 'A link, or an address and the code of a room'
        raise BadRequestError(msg)

    # Checked before the arena is looked for
    invitation = Invitation.locate(*where)
    fingerprint = await ask_fingerprint(invitation.address, invitation.port)
    shown = fingerprint[:PRINT_LENGTH]
    answer = SCREEN.ask(
        partial(draw_fingerprint, shown), partial(plain_fingerprint, shown),
    )
    if answer.strip().lower() not in {'y', 'yes'}:
        return None

    return invitation._replace(fingerprint=fingerprint)


async def prepare(
        options: Namespace, identity: Identity,
) -> BattleClient | None:
    """
    Prepare the client of a host or of a guest.

    Args:
        options: The command line.
        identity: Who plays.

    Returns:
        The client, None when the player does not recognise the arena.

    """
    invitation, hosting = None, None
    if options.action == 'host':
        launcher = ArenaLauncher(options.address)
        hosting = Hosting(
            launcher,
            {
                'matches': options.matches,
                'countdown': options.inspection,
                'pause': options.pause,
            },
            launcher.choose_bots(
                options.bots, options.average, options.bot_times,
            ),
        )
    else:
        invitation = await find_room(options.where)
        if invitation is None:
            return None

    complete = complete_options(options, options.method)
    complete.show_steps = True

    return BattleClient(complete, identity, invitation, hosting)


async def prepare_spectator(options: Namespace) -> BattleClient | None:
    """
    Prepare the client of who only watches.

    Args:
        options: The command line.

    Returns:
        The client, None when the user does not recognise the arena.

    """
    invitation = await find_room(options.where)
    if invitation is None:
        return None

    return WatchClient(
        complete_options(options, options.method), invitation,
    )


async def battle(options: Namespace) -> int:
    """
    Host a battle, join one, or watch it.

    Returns:
        Exit code (0 for success).

    """
    watching = options.action == 'watch'
    if options.bluetooth is None and not watching:
        return refuse('A battle is played on a Bluetooth cube.')

    try:
        client = await (
            prepare_spectator(options) if watching
            else prepare(options, Identity.keep(IDENTITY_FILE))
        )
    except (ArenaUnreachableError, BadRequestError, IdentityError) as error:
        return refuse(str(error))
    if client is None:
        return refuse('Nothing was said to this arena.', 'none')

    return await client.run()
