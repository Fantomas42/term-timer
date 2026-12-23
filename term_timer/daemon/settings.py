"""
Settings of the daemon, read again without stopping it.

The modules of version 1 copy the constants of ``term_timer.config``
when they are imported, for the life of their process. A daemon lives
for weeks: reading its settings again computes those constants a second
time, by running the very code of the configuration, then replaces them
wherever they were copied.
"""
import importlib.util
import logging
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from types import ModuleType
from typing import Any
from typing import Final

from cubing_algs.constants import ORIENTATION_FACE_MOVES

from term_timer import config
from term_timer import orientation
from term_timer.constants import CONFIG_FILE
from term_timer.methods import METHOD_ANALYSERS
from term_timer.stats import StatisticsTools

logger = logging.getLogger(__name__)

PACKAGE: Final = 'term_timer.'

# Copied nowhere the daemon goes: it never talks to a cube, and the
# class of a cube read again is not the one the others know
UNTOUCHED: Final = frozenset({'BLUETOOTH_CUBES', 'BLUETOOTH_DEFAULT'})

DIFFICULTIES: Final = frozenset({'easy', 'normal', 'hard'})

SLOTS: Final = frozenset({'FR', 'FL', 'BR', 'BL'})

# What a section left out of the file is worth, version 1 having no
# usable value there
DEFAULT_ORIENTATION: Final = 'DF'

DEFAULT_METHOD: Final = 'cf4op'


class InvalidConfigError(Exception):
    """The configuration cannot be read, the former one is kept."""


@dataclass(frozen=True)
class Settings:
    """
    What the configuration says to a session just opened.

    A session under way keeps the ones it was opened with.

    Attributes:
        countdown: Length of the inspection, in seconds.
        show_steps: Whether the steps are announced as they are done.
        method: Method the solves are analysed with.
        orientation: How the cube is held.
        origins: Pages allowed to connect, the ones of the web server.

    """

    countdown: float
    show_steps: bool
    method: str
    orientation: str
    origins: frozenset[str]


def check(condition: object, name: str, value: object) -> None:
    """
    Refuse a setting whose value means nothing.

    Args:
        condition: What makes it right.
        name: Name of the setting.
        value: What it is worth.

    Raises:
        InvalidConfigError: The condition is false.

    """
    if not condition:
        msg = f'{ name } cannot be { value!r }'
        raise InvalidConfigError(msg)


def read_settings(module: ModuleType) -> Settings:
    """
    Check the constants of a configuration, and keep what is needed.

    Args:
        module: The configuration, as a module.

    Returns:
        The settings of the sessions to come.

    """
    countdown = module.TIMER_CONFIG.get('countdown', 0.0)
    check(
        isinstance(countdown, int | float) and 0 <= countdown <= 3600,
        'timer.countdown', countdown,
    )

    steps = module.TIMER_CONFIG.get('steps', True)
    check(isinstance(steps, bool), 'timer.steps', steps)

    method = module.CUBE_METHOD or DEFAULT_METHOD
    check(method in METHOD_ANALYSERS, 'cube.method', method)

    faces = module.CUBE_ORIENTATION or DEFAULT_ORIENTATION
    check(faces in ORIENTATION_FACE_MOVES, 'cube.orientation', faces)

    for name in ('ECROSS', 'XCROSS'):
        difficulty = getattr(module, f'TRAINER_{ name }_DIFFICULTY')
        check(
            difficulty in DIFFICULTIES,
            f'trainer.{ name.lower() }-difficulty', difficulty,
        )

    slots = module.TRAINER_XCROSS_SLOTS
    check(slots and SLOTS.issuperset(slots), 'trainer.xcross-slots', slots)

    projections = module.STATS_AO_PROJECTIONS
    check(
        all(isinstance(size, int) and size > 2 for size in projections),
        'statistics.ao_projections', projections,
    )

    # Raises on a trim it cannot read
    StatisticsTools.trim_count(module.STATS_TRIM, 5)

    port = int(module.SERVER_CONFIG.get('port', 8333))
    domain = str(module.SERVER_CONFIG.get('domain', 'localhost'))

    return Settings(
        countdown=countdown,
        show_steps=steps,
        method=method,
        orientation=faces,
        origins=frozenset(
            f'http://{ host }:{ port }'
            for host in (domain, 'localhost', '127.0.0.1')
        ),
    )


def flatten(section: dict[str, Any], prefix: str = '') -> Iterator[
        tuple[str, Any]]:
    """
    Name every setting of a configuration by its path.

    Args:
        section: A table of the configuration.
        prefix: Path of the table, with its last dot.

    Yields:
        The path and the value of each setting.

    """
    for name, value in section.items():
        if isinstance(value, dict):
            yield from flatten(value, f'{ prefix }{ name }.')
        else:
            yield f'{ prefix }{ name }', value


def load_module() -> ModuleType:
    """
    Read the configuration again, next to the one in use.

    Returns:
        The module of the configuration, as it would be at the start of
        a new process.

    Raises:
        InvalidConfigError: The file cannot be read.

    """
    name = f'{ config.__name__ }_candidate'
    spec = importlib.util.spec_from_file_location(name, config.__file__)

    if spec is None or spec.loader is None:  # pragma: no cover
        msg = 'The code of the configuration is missing'
        raise InvalidConfigError(msg)

    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as error:
        msg = f'{ CONFIG_FILE }: { error }'
        raise InvalidConfigError(msg) from error
    finally:
        del sys.modules[name]

    return module


def apply_module(candidate: ModuleType) -> None:
    """
    Replace the constants of the configuration wherever they are copied.

    Args:
        candidate: The configuration to use from now on.

    """
    replace_constants({
        name: getattr(candidate, name) for name in constants()
    })


def constants() -> dict[str, Any]:
    """
    Gather the constants of the configuration in use.

    Returns:
        Their values, by name.

    """
    return {
        name: value for name, value in vars(config).items()
        if name.isupper() and name not in UNTOUCHED
    }


def replace_constants(values: dict[str, Any]) -> None:
    """
    Replace constants of the configuration wherever they are copied.

    Args:
        values: The new values, by name.

    """
    loaded = [
        module for name, module in sys.modules.copy().items()
        if name.startswith(PACKAGE) and module is not None
    ]

    for name, replacement in values.items():
        value = getattr(config, name)
        if replacement == value:
            continue

        for module in loaded:
            if vars(module).get(name) is value:
                setattr(module, name, replacement)

    # The two values computed from a constant when it is imported
    hand = 'R' if config.CUBE_RIGHT_HANDED else 'L'
    orientation.PREFERRED_FACES.clear()
    orientation.PREFERRED_FACES.update({'U': 3, hand: 2, 'F': 1, 'M': 1})
    orientation.get_orientation_moves.cache_clear()


class SettingsReader:
    """The settings in use, and the way to read them again."""

    def __init__(self) -> None:
        """Take the configuration the process started with."""
        self.current = self.checked(config)

    def reload(self) -> list[str]:
        """
        Read the configuration again.

        Returns:
            The names of the settings that changed.

        """
        candidate = load_module()
        settings = self.checked(candidate)

        former = dict(flatten(config.CONFIG))
        latter = dict(flatten(candidate.CONFIG))

        apply_module(candidate)
        self.current = settings

        changed = sorted(
            name for name in former.keys() | latter.keys()
            if former.get(name) != latter.get(name)
        )
        logger.info('Configuration read again, changed: %s', changed)

        return changed

    @staticmethod
    def checked(module: ModuleType) -> Settings:
        """
        Check a configuration.

        Args:
            module: The configuration, as a module.

        Returns:
            Its settings.

        Raises:
            InvalidConfigError: One of them means nothing.

        """
        try:
            return read_settings(module)
        except (TypeError, ValueError, AttributeError) as error:
            msg = f'{ CONFIG_FILE }: { error }'
            raise InvalidConfigError(msg) from error
