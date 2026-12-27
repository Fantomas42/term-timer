"""What the clients of an arena ask for, read and checked."""
from dataclasses import dataclass
from dataclasses import fields
from typing import Any
from typing import Final
from typing import cast

from cubing_algs.constants import ORIENTATION_FACE_MOVES

from term_timer.engine.events import BadInputError
from term_timer.engine.match import Ruling
from term_timer.engine.room import Kind
from term_timer.engine.room import Role
from term_timer.engine.room import Rules
from term_timer.engine.session import SessionOptions
from term_timer.methods import METHOD_ANALYSERS
from term_timer.protocol.frames import MATCH_KIND
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.identity import PublicIdentity

NAME_LENGTH: Final = 24

DEVICE_LENGTH: Final = 40

# An hour, for a rule in seconds: nobody waits for longer
LARGEST_RULE: Final = 3600


def readable(text: str, length: int) -> str:
    """
    Clean a text the others will see on their screen.

    Args:
        text: What a client says.
        length: How much of it is kept.

    Returns:
        The text, without what could drive a terminal.

    """
    return ''.join(
        letter for letter in text if letter.isprintable()
    ).strip()[:length]


@dataclass(frozen=True)
class Introduction:
    """
    What a player says of themselves in their ``hello``.

    Attributes:
        identity: Their key.
        name: What they want to be called.
        kind: Human or bot, as they say.

    """

    identity: PublicIdentity
    name: str
    kind: Kind

    @property
    def player(self) -> str:
        """Identifier of the player."""
        return self.identity.player


def read_introduction(hello: Fields) -> Introduction:
    """
    Read who a client is.

    Args:
        hello: Its first frame.

    Returns:
        Who it says it is, not proven yet.

    Raises:
        BadRequestError: Something is missing, or means nothing.

    """
    identity = Fields(hello.data.get('identity'), 'identity')
    key = PublicIdentity.read(identity.text('key'))

    asked = identity.text('name')
    name = readable(asked, NAME_LENGTH)
    if not name or len(asked) > NAME_LENGTH:
        msg = f'name has 1 to { NAME_LENGTH } characters'
        raise BadRequestError(msg)

    kind = identity.text('kind', Kind.HUMAN)
    if kind not in set(Kind):
        msg = f'Unknown kind of player { kind[:20]!r }'
        raise BadRequestError(msg)

    return Introduction(key, name, Kind(kind))


def read_rules(args: Fields) -> Rules:
    """
    Read the rules of the battles of a room.

    Args:
        args: The rules asked for, the unknown ones being ignored.

    Returns:
        The rules, the missing ones being the usual ones.

    Raises:
        BadRequestError: One of them makes no sense.

    """
    asked = {
        rule.name: args.data[rule.name]
        for rule in fields(Rules) if rule.name in args.data
    }
    try:
        rules = Rules(**asked)
    except BadInputError as error:
        raise BadRequestError(str(error)) from error

    for name in asked:
        if getattr(rules, name) > LARGEST_RULE:
            msg = f'{ name } is { LARGEST_RULE } at most'
            raise BadRequestError(msg)

    return rules


def read_role(args: Fields) -> Role:
    """
    Read what a client comes for.

    Args:
        args: The arguments of the command.

    Returns:
        Its role, a player by default.

    Raises:
        BadRequestError: It is no role.

    """
    role = args.text('role', Role.PLAYER)
    if role not in set(Role):
        msg = f'Unknown role { role[:20]!r }'
        raise BadRequestError(msg)

    return Role(role)


def read_ruling(args: Fields) -> Ruling:
    """
    Read what a host makes of a result.

    Args:
        args: The arguments of the command.

    Returns:
        The ruling.

    Raises:
        BadRequestError: It is none.

    """
    ruling = args.text('ruling')
    if ruling not in set(Ruling):
        msg = f'Unknown ruling { ruling[:20]!r }'
        raise BadRequestError(msg)

    return Ruling(ruling)


@dataclass(frozen=True)
class MatchRequest:
    """
    The session of a player, for whoever hosts it.

    Attributes:
        name: Code of the room.
        rules: What the engine needs to know.
        kind: Kind of the session.
        routine: Whether it is the step of a routine, which it never is.

    """

    name: str
    rules: SessionOptions
    kind: str = MATCH_KIND
    routine: bool = False

    @property
    def as_options(self) -> dict[str, Any]:
        """The options, the way ``session.info`` carries them."""
        return {
            'orientation': self.rules.orientation,
            'method': self.rules.method,
        }


def read_match(room: str, matches: int, args: Fields) -> MatchRequest:
    """
    Read the options of a player.

    Args:
        room: Code of the room.
        matches: How many a battle has.
        args: The arguments of the command.

    Returns:
        The session to open.

    Raises:
        BadRequestError: An option means nothing.

    """
    options = Fields(args.data.get('options'), 'options')
    usual = SessionOptions()

    method = options.text('method', usual.method)
    if method not in METHOD_ANALYSERS:
        msg = f'Unknown method { method[:20]!r }'
        raise BadRequestError(msg)

    orientation = options.text('orientation', usual.orientation)
    if orientation not in ORIENTATION_FACE_MOVES:
        msg = f'Unknown orientation { orientation[:20]!r }'
        raise BadRequestError(msg)

    return MatchRequest(room, SessionOptions(
        method=method,
        orientation=cast('Any', orientation),
        total=matches,
    ))
