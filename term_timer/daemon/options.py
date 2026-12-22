"""What a client asks for when it opens a session."""
import re
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from datetime import date
from random import Random
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.exceptions import CubingAlgsError
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.engine.session import SessionOptions
from term_timer.methods import METHOD_ANALYSERS
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.scrambler import scrambler

if TYPE_CHECKING:
    from term_timer.daemon.settings import Settings
    from term_timer.solve import SolveData

# A name becomes a file: nothing hidden, nothing out of the directory
SESSION_NAME_RE: Final = re.compile(
    r'(?!\.)[^/\\\x00-\x1f\x7f\ud800-\udfff]{0,100}',
)

CUBE_SIZES: Final = (2, 7)

MAX_ITERATIONS: Final = 1000

MAX_COUNTDOWN: Final = 3600

DATE_RE: Final = re.compile(r'\d{4}-\d{2}-\d{2}', re.ASCII)


@dataclass(frozen=True)
class DrawOptions:
    """
    How the scrambles of a session are drawn.

    Attributes:
        scramble: The scramble imposed on every attempt.
        scrambles: The scrambles to go through, once each.
        seed: Seed of the draw, for the same scrambles every time.
        iterations: Length of the scrambles, 0 for a random state.
        easy_cross: Whether the cross is easy.
        x_cross: Whether the cross comes with a pair.
        edges_oriented: Whether the edges are oriented already.

    """

    scramble: str = ''
    scrambles: tuple[str, ...] = ()
    seed: str = ''
    iterations: int = 0
    easy_cross: bool = False
    x_cross: bool = False
    edges_oriented: bool = False

    @property
    def suffixes(self) -> list[str]:
        """Parts these scrambles add to a session name, as version 1."""
        if self.scramble or self.scrambles:
            return []

        parts = [f'seed-{ self.seed }'] if self.seed else []

        if self.easy_cross:
            parts.append('easy-cross')
        elif self.x_cross:
            parts.append('x-cross')
        elif self.edges_oriented:
            parts.append('edges-oriented')
        elif self.iterations:
            parts.append(f'iterations-{ self.iterations }')

        return parts


@dataclass(frozen=True)
class Race:
    """
    What the attempts of a race have in common.

    Attributes:
        scramble: The scramble of all of them.
        label: How the reference is called, empty without one.
        reference: The solve racing first, None when there is none.

    """

    scramble: str
    label: str = ''
    reference: 'SolveData | None' = None


@dataclass(frozen=True)
class SessionRequest:
    """
    A session to open, its options completed and checked.

    Attributes:
        name: Name of the session, empty for the default one.
        asked: Name the client gave, before it was completed.
        rules: What the engine needs to know.
        draw: How the scrambles are drawn.
        kind: Kind of the session.
        routine: Whether it is the step of a routine.
        target: What is raced, as the client named it.
        race: What is raced, once it is found.

    """

    name: str
    asked: str
    rules: SessionOptions
    draw: DrawOptions
    kind: Kind = Kind.SOLVE
    routine: bool = False
    target: dict[str, Any] = field(default_factory=dict)
    race: Race | None = None

    def racing(self, name: str, race: Race) -> 'SessionRequest':
        """
        Complete a race, once its scramble is known.

        Args:
            name: Name of the session.
            race: What is raced.

        Returns:
            The session to open.

        """
        return replace(
            self, name=name, race=race,
            draw=DrawOptions(scramble=race.scramble),
        )

    @property
    def as_options(self) -> dict[str, Any]:
        """Spell the options the way ``session.info`` carries them."""
        rules, draw = self.rules, self.draw

        options: dict[str, Any] = {
            'solves': rules.solves,
            'countdown': rules.countdown,
            'method': rules.method,
            'orientation': rules.orientation,
            'show_steps': rules.show_steps,
        }
        if self.routine:
            options['routine'] = True
        if self.kind is not Kind.SOLVE:
            return {**options, **self.target}

        if self.asked:
            options['session'] = self.asked
        options.update({
            name: value for name in (
                'scramble', 'seed', 'iterations',
                'easy_cross', 'x_cross', 'edges_oriented',
            ) if (value := getattr(draw, name))
        })

        return options


def session_name(name: str) -> str:
    """
    Refuse a name that cannot be the one of a file.

    Args:
        name: The whole name.

    Returns:
        The same name.

    Raises:
        BadRequestError: It reaches out of the directory, or is hidden.

    """
    if not SESSION_NAME_RE.fullmatch(name):
        msg = f'No session can be named { name[:120]!r }'
        raise BadRequestError(msg)

    return name


def check_scramble(scramble: str, cube_size: int) -> None:
    """
    Refuse a scramble the cube cannot be given.

    Args:
        scramble: The scramble.
        cube_size: Size of the cube.

    Raises:
        BadRequestError: It is misspelled, or for another cube.

    """
    try:
        VCube(size=cube_size).rotate(
            parse_moves(scramble, trust_input=False),
        )
    except CubingAlgsError as error:
        msg = f'Impossible scramble { scramble[:40]!r }: { error }'
        raise BadRequestError(msg) from error


def read_day(options: Fields) -> str:
    """
    Read the day of a daily.

    Args:
        options: What the client sent.

    Returns:
        The day, ``YYYY-MM-DD``, the one of now when it is left out: a
        daemon lives longer than a day.

    Raises:
        BadRequestError: It is no day.

    """
    day = options.text('date', '')
    if not day:
        return date.today().isoformat()  # noqa: DTZ011

    msg = f'date is a day, YYYY-MM-DD: { day[:20]!r }'
    if not DATE_RE.fullmatch(day):
        raise BadRequestError(msg)
    try:
        date.fromisoformat(day)
    except ValueError as error:
        raise BadRequestError(msg) from error

    return day


def read_reference(options: Fields) -> int | str:
    """
    Read what names the scramble of a race.

    Args:
        options: What the client sent.

    Returns:
        The rank of a solve when it is a number, the beginning of the key
        of a scramble when it is a text.

    """
    if isinstance(options.data.get('reference'), str):
        return options.text('reference')

    return options.integer('reference')


def read_target(kind: Kind, options: Fields) -> dict[str, Any]:
    """
    Read what is raced.

    Args:
        kind: Kind of the session.
        options: What the client sent.

    Returns:
        The options naming it, the empty ones left out.

    """
    if kind is Kind.DAILY:
        return {'date': read_day(options)}
    if kind is Kind.GHOST:
        return {
            'reference': read_reference(options),
            **{
                name: names for name in ('sessions', 'excluded', 'devices')
                if (names := options.texts(name))
            },
        }

    return {}


def daily_scramble(cube_size: int, day: str) -> str:
    """
    Draw the scramble of a day, always the same one. It may take a while.

    Args:
        cube_size: Size of the cube.
        day: The day, ``YYYY-MM-DD``.

    Returns:
        The scramble.

    """
    scramble, _cube = scrambler(
        cube_size, 0, rng=Random(day),  # noqa: S311
    )

    return str(scramble)


def read_request(
        options: Fields, settings: 'Settings', kind: Kind = Kind.SOLVE,
) -> SessionRequest:
    """
    Read the options of a session.

    Args:
        options: What the client sent.
        settings: Configuration standing for what it left out.
        kind: Kind of the session.

    Returns:
        The session to open, what it races being named only.

    Raises:
        BadRequestError: An option means nothing.

    """
    cube_size = options.integer('cube_size', DEFAULT_CUBE_SIZE, *CUBE_SIZES)

    method = options.text('method', settings.method)
    if method not in METHOD_ANALYSERS:
        msg = f'Unknown method { method!r }'
        raise BadRequestError(msg)

    orientation = options.text('orientation', settings.orientation)
    if orientation not in ORIENTATION_FACE_MOVES:
        msg = f'Unknown orientation { orientation!r }'
        raise BadRequestError(msg)

    countdown = options.number('countdown', settings.countdown)
    if countdown > MAX_COUNTDOWN:
        msg = 'countdown is out of bounds'
        raise BadRequestError(msg)

    draw = (
        read_draw(options, cube_size) if kind is Kind.SOLVE
        else DrawOptions()
    )
    asked = options.text('session', '') if kind is Kind.SOLVE else ''
    parts = [asked, *draw.suffixes]
    name = session_name('-'.join(part for part in parts if part))

    return SessionRequest(
        name='' if name == 'default' else name,
        asked=asked,
        rules=SessionOptions(
            cube_size=cube_size,
            free_play=options.flag('free_play'),
            solves=options.integer('solves', 0, 0),
            countdown=countdown,
            method=method,
            orientation=orientation,
            show_steps=options.flag(
                'show_steps', default=settings.show_steps,
            ),
            retry=kind is Kind.SOLVE and (
                bool(draw.scrambles) or not draw.scramble
            ),
            total=len(draw.scrambles),
        ),
        draw=draw,
        kind=kind,
        routine=options.flag('routine'),
        target=read_target(kind, options),
    )


def read_draw(options: Fields, cube_size: int) -> DrawOptions:
    """
    Read how the scrambles are drawn.

    Args:
        options: What the client sent.
        cube_size: Size of the cube.

    Returns:
        The way to draw them, the scrambles given being checked.

    """
    # A seed is a text on the command line of version 1
    seed = options.data.get('seed', '')
    if isinstance(seed, int) and not isinstance(seed, bool):
        seed = str(seed)

    draw = DrawOptions(
        scramble=options.text('scramble', '').strip(),
        scrambles=tuple(options.texts('scrambles')),
        seed=Fields({'seed': seed}).text('seed'),
        iterations=options.integer('iterations', 0, 0, MAX_ITERATIONS),
        easy_cross=options.flag('easy_cross'),
        x_cross=options.flag('x_cross'),
        edges_oriented=options.flag('edges_oriented'),
    )
    for scramble in filter(None, (draw.scramble, *draw.scrambles)):
        check_scramble(scramble, cube_size)

    return draw


class ScrambleDrawer:
    """Source of the scrambles of a session."""

    def __init__(self, request: SessionRequest) -> None:
        """
        Prepare the draw.

        Args:
            request: The session.

        """
        self.cube_size = request.rules.cube_size
        self.options = request.draw
        self.orientation_moves = parse_moves(
            ORIENTATION_FACE_MOVES[request.rules.orientation],
        )
        self.remaining = list(request.draw.scrambles)
        self.rng = Random(request.draw.seed or None)  # noqa: S311

    def draw(self) -> Algorithm | None:
        """
        Draw the next scramble. It may take a while.

        Returns:
            The scramble, None at the end of a list.

        """
        options = self.options

        if options.scrambles:
            if not self.remaining:
                return None
            return parse_moves(self.remaining.pop(0))

        scramble, _cube = scrambler(
            self.cube_size,
            options.iterations,
            easy_cross=options.easy_cross,
            x_cross=options.x_cross,
            edges_oriented=options.edges_oriented,
            rng=self.rng,
            raw_scramble=options.scramble,
            orientation_moves=self.orientation_moves,
        )

        return scramble
