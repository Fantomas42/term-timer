"""The bottom of a session: the keys it takes, and where it stands."""
from argparse import Namespace
from collections.abc import Collection
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from typing import Final

from rich.text import Text

from term_timer.constants import COMMANDS
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.keys import keys
from term_timer.interface.design.bricks.status import SessionKind
from term_timer.interface.design.bricks.status import Status
from term_timer.interface.design.bricks.status import status
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme

QUIT: Final = Key('q', 'Quit')

# Key of each command the daemon takes out of a decision
COMMAND_KEYS: Final = (
    ('attempt.start', Key('any key', 'Start')),
    ('attempt.stop', Key('any key', 'Stop')),
)

# Commands deciding of an attempt: the verdict each needs, and its label
DECISIONS: Final = (
    ('save', 'save', 'Save & next'),
    ('dnf', 'dnf', 'DNF'),
    ('plus_two', 'plus_two', '+2'),
    ('retry', 'retry', 'Retry'),
    ('discard', 'discard', 'Discard'),
    ('discard', 'quit', 'Discard & quit'),
    ('save', 'save_quit', 'Save & quit'),
)


def lost_keys(manual: str) -> tuple[Key, ...]:
    """
    Give the keys of the question asked once the cube is lost.

    Args:
        manual: The key going on without it.

    Returns:
        The keys.

    """
    return (
        Key('any key', 'Look for the cube'), Key(manual, 'Go on by hand'),
        QUIT,
    )


def decision_keys(
        verdicts: Collection[str], ratings: Collection[int],
        *,
        unrated: bool = False,
) -> list[Key]:
    """
    Give the keys deciding of an attempt.

    Args:
        verdicts: What the daemon takes for an answer.
        ratings: The ratings it takes along.
        unrated: Whether an attempt saved without one leaves its card as it
            was: saving and going on is not offered then, though any key
            still does it.

    Returns:
        The keys, with the gestures of the cube doing the same.

    """
    offered = [
        (token, label)
        # The first one goes on with the attempt as it is
        for verdict, token, label in DECISIONS[1 if unrated else 0:]
        if verdict in verdicts
    ]
    if ratings:
        offered.insert(0, ('rate', 'Rate'))
    offered.append(('help', 'Help'))

    return [
        Key(command.short or command.keyboard, label, command.cube)
        for command, label in (
            (COMMANDS[token], label) for token, label in offered
        )
    ]


def session_keys(
        accepts: Mapping[str, Collection[str]],
        ratings: Collection[int] = (),
        *,
        inspected: bool = True,
        unrated: bool = False,
) -> tuple[Key, ...]:
    """
    Give the keys a session takes where it stands.

    Args:
        accepts: Commands the daemon takes, with their verdicts.
        ratings: The ratings it takes.
        inspected: Whether an inspection follows the scramble, the time
            starting with it otherwise.
        unrated: Whether nothing but a key rates the attempt.

    Returns:
        The keys.

    """
    if 'attempt.settle' in accepts:
        return tuple(decision_keys(
            accepts['attempt.settle'], ratings, unrated=unrated,
        ))

    offered = [key for command, key in COMMAND_KEYS if command in accepts]
    if 'attempt.scrambled' in accepts:
        offered.append(Key(
            'any key', 'Scrambled' if inspected else 'Scrambled & start',
        ))
    elif 'attempt.skip' in accepts:
        offered.append(Key('any key', 'Skip'))
    # Any key stops the time, that one included
    if 'session.close' in accepts and 'attempt.stop' not in accepts:
        offered.append(QUIT)

    return tuple(offered)


class Footer:
    """
    What the last rows of the terminal tell of a session.

    It is told what changes, and drawn again only then. Nothing is drawn
    by a client which did not pin it.
    """

    def __init__(self, kind: SessionKind, options: Namespace) -> None:
        """
        Prepare what the command line tells already.

        Args:
            kind: Kind of the session.
            options: The command line.

        """
        self.state = Status(
            kind=kind,
            name='',
            size='x'.join([str(options.cube)] * 3),
            free_play=options.free_play,
            inspection=options.countdown,
            metronome=options.metronome,
        )
        self.offered: tuple[Key, ...] = ()
        # Whether the gestures of a cube answer too
        self.cubed = False
        # Whether the session waits for an answer
        self.asking = False

    def draw(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the keys and the status bar.

        Args:
            theme: The theme to take the colours from.
            width: Columns of the terminal.

        Returns:
            The lines.

        """
        return [
            *self.draw_keys(theme, width), *status(theme, self.state, width),
        ]

    def draw_keys(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the keys alone.

        Args:
            theme: The theme to take the colours from.
            width: Columns of the terminal.

        Returns:
            The lines, none when no key does anything.

        """
        if not self.offered:
            return []

        return keys(
            theme, self.offered, width,
            gestures=None if self.cubed else False,
        )

    def draw_question(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the keys of a question, for a terminal too low to pin them.

        Args:
            theme: The theme to take the colours from.
            width: Columns of the terminal.

        Returns:
            The lines, none when nothing is asked.

        """
        return self.draw_keys(theme, width) if self.asking else []

    def tell(self, **changes: Any) -> None:  # ruff: ignore[any-type]
        """
        Tell what changed of the session.

        Args:
            changes: Fields of the status bar.

        """
        state = replace(self.state, **changes)
        if state != self.state:
            self.state = state
            SCREEN.refresh()

    def offer(
            self, offered: tuple[Key, ...] = (), *,
            cubed: bool, asking: bool = False,
    ) -> None:
        """
        Offer keys, in place of the former ones.

        Args:
            offered: The keys, none while nobody reads them.
            cubed: Whether the gestures of a cube answer too.
            asking: Whether they answer a question.

        """
        self.asking = asking
        if (offered, cubed) != (self.offered, self.cubed):
            self.offered, self.cubed = offered, cubed
            SCREEN.refresh()
