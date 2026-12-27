"""
The terminal client of who only watches a battle.

It has neither a cube nor a session. Everyone being told the same things,
it is a player to whom nothing is asked: the steps of all are drawn as they
come, under the time they share.
"""
import time
from argparse import Namespace
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from typing import override

from term_timer.client.arena import ArenaClient
from term_timer.client.battle import LEAVE
from term_timer.client.battle import REMOVE
from term_timer.client.battle import BattleClient
from term_timer.client.battle import BattleScreen
from term_timer.client.keyboard import Key as Typed
from term_timer.client.solve import QUIT_KEYS
from term_timer.constants import SECOND
from term_timer.engine.room import MatchPhase
from term_timer.engine.room import Role
from term_timer.interface.screens.battle import Clock
from term_timer.interface.screens.battle import Waiting
from term_timer.interface.screens.battle import draw_waiting
from term_timer.interface.screens.battle import draw_watch
from term_timer.protocol.identity import Identity

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.text import Text

    from term_timer.client.footer import Footer
    from term_timer.interface.design.bricks.keys import Key
    from term_timer.interface.design.theme import TerminalTheme
    from term_timer.interface.screens.battle import WatchView
    from term_timer.protocol.invitation import Invitation


class WatchScreen(BattleScreen):
    """The screen of a battle nobody plays in front of."""

    def __init__(self, options: Namespace, footer: 'Footer') -> None:
        """
        Prepare the screen.

        Args:
            options: The command line, for what it shows.
            footer: The keys and the status bar to pin at the bottom.

        """
        super().__init__(options, footer)

        # What everyone did so far, asked for at each drawing
        self.look: Callable[[], WatchView] | None = None

    @override
    def draw_attempt(
            self, theme: 'TerminalTheme', width: int,
    ) -> 'list[Text]':
        """
        Draw everyone solving.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        if self.look is None:
            return []

        return draw_watch(
            self.look(),
            Clock(self.motto, self.shown_style or 'timer_base', self.clock),
            theme, width,
        )


class WatchClient(BattleClient):  # ruff: ignore[too-many-public-methods]
    """
    A battle, seen by who does not play.

    They may still become its host, once every player before them is gone:
    the keys of a host are then theirs.
    """

    screen: WatchScreen

    def __init__(self, options: Namespace, invitation: 'Invitation') -> None:
        """
        Prepare a spectator.

        Their key is made for the occasion: the one of this machine may
        be playing in another terminal, and would lose its seat.

        Args:
            options: The command line, complete as the one of a solve.
            invitation: The room to watch.

        """
        super().__init__(options, Identity.generate(), invitation)

        self.footer.tell(watching=True)

    @override
    def build_screen(self) -> WatchScreen:
        """
        Prepare what draws the battle.

        Returns:
            The screen.

        """
        return WatchScreen(self.options, self.footer)

    # Coming in

    @property
    @override
    def entry(self) -> dict[str, Any]:
        """What one comes in the room with."""
        return {'role': Role.SPECTATOR}

    @override
    def announce(self) -> bool:
        """
        Say what is watched.

        Returns:
            True: there is always a room to be in.

        """
        self.screen.say(f'You watch room { self.title }.', 'good')

        return True

    @override
    async def connect_cube(self) -> None:
        """Look for no cube."""

    @override
    async def arrive(self) -> None:
        """Show where the battle stands, in the middle of a solve too."""
        await super().arrive()
        await self.follow_time()

    @override
    def concerns(self, end: dict[str, Any]) -> bool:
        """
        Tell whether a ranking missed is worth being shown.

        Args:
            end: What the arena tells of it.

        Returns:
            True, whoever it is about.

        """
        return True

    @override
    async def take_leave(self) -> None:
        """Leave the room, for its host not to be someone who is gone."""
        await super().take_leave()
        if self.board.room and self.reason in {'', 'left'}:
            await self.daemon.request('room.leave')

    # The keys

    @property
    @override
    def solving(self) -> bool:
        """Tell that nobody solves here, whatever runs."""
        return False

    @property
    @override
    def keys(self) -> 'tuple[Key, ...]':
        """What each key does where the battle stands."""
        if self.choices:
            return super().keys

        return (
            *self.judging_keys,
            *((REMOVE,) if self.can_remove else ()), LEAVE,
        )

    @override
    async def on_key(self, key: Typed) -> None:
        """
        Do what a key means: nothing but leaving, unless for a host.

        Args:
            key: The key.

        """
        if (
                self.choices or key.char in QUIT_KEYS
                or (self.away is None and key.char in self.host_keys)
        ):
            await super().on_key(key)

    # The events

    @override
    async def on_room(self, data: dict[str, Any]) -> None:
        """
        Show who is there, and run the time once they solve.

        Args:
            data: The room, or its match.

        """
        await super().on_room(data)
        await self.follow_time()

    @override
    async def on_match(self, data: dict[str, Any]) -> None:
        """
        Start a match, whatever was on the screen.

        Args:
            data: The match.

        """
        self.running = 0
        await super().on_match(data)

    async def follow_time(self) -> None:
        """Run the time the players share, as soon as they solve."""
        go = self.board.go_date()
        if go is None or self.running or self.away is not None:
            return

        since = time.time() + self.ahead - go
        self.running = time.perf_counter_ns() - round(since * SECOND)
        await self.screen.wipe()
        self.screen.look = self.look
        self.screen.start_stopwatch(self.running)

    # What is shown

    @override
    async def on_pulse(self) -> None:
        """Tell the time left, under the running time too."""
        await super().on_pulse()
        if (
                self.board.phase == MatchPhase.SOLVING
                and self.spell_left(solving=True)
        ):
            self.show(changed=True)

    @property
    def ahead(self) -> float:
        """Seconds the wall clock of the arena is ahead of this one."""
        return (
            self.daemon.ahead if isinstance(self.daemon, ArenaClient) else 0
        )

    @property
    @override
    def advice(self) -> str:
        """What happens in the room."""
        return 'It starts by itself once every player is ready.'

    @property
    @override
    def holders(self) -> list[str]:
        """Names of those holding the next match."""
        return self.board.holders

    def look(self) -> 'WatchView':
        """
        Tell what everyone did so far.

        Returns:
            The match.

        """
        return self.board.watch_view(self.spell_left(solving=True))

    @override
    def choose_board(
            self,
    ) -> 'Callable[[TerminalTheme, int], list[Text]] | None':
        """
        Choose what there is to look at.

        Returns:
            What draws it, None when the time runs, or when nothing is to
            be shown.

        """
        if (
                self.away is None and not self.board.is_waiting
                and self.board.phase in {
                    MatchPhase.SCRAMBLING, MatchPhase.INSPECTING,
                }
        ):
            return partial(
                self.draw_before,
                inspecting=self.board.phase == MatchPhase.INSPECTING,
            )
        if self.board.phase == MatchPhase.SOLVING and self.away is None:
            return None

        return super().choose_board()

    def draw_before(
            self, theme: 'TerminalTheme', width: int, *, inspecting: bool,
    ) -> 'list[Text]':
        """
        Draw everyone scrambling, then waiting for the GO.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.
            inspecting: Whether they all wait for the GO.

        Returns:
            The lines.

        """
        return draw_waiting(
            Waiting(
                self.board.title, self.rivals(solving=False), solving=False,
                left=f'GO in { self.left() }s' if inspecting
                else self.spell_left(solving=False),
                phase='scrambling',
            ), theme, width,
        )
