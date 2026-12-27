"""
A bad network between a player and an arena.

It passes on what it is given, late, in fits and starts, or not at all.
It runs in a thread of its own: a test waiting for a terminal holds
nothing back.
"""
import asyncio
import random
import threading
from collections.abc import Callable
from types import TracebackType
from typing import Final
from typing import NamedTuple
from typing import Self

LOCALHOST: Final = '127.0.0.1'

PIECE: Final = 65536

# What a test waits for the thread at most
PATIENCE: Final = 5.0


class Way(NamedTuple):
    """
    One direction of the network.

    Attributes:
        delay: Seconds anything takes at least.
        jitter: Seconds it may take on top of them.

    """

    delay: float = 0.0
    jitter: float = 0.0


PERFECT: Final = Way()


class Relay:
    """An address which leads to another one, more or less well."""

    def __init__(
            self, target: int, up: Way = PERFECT, down: Way = PERFECT,
    ) -> None:
        """
        Prepare a relay.

        Args:
            target: Port of the arena, on this machine.
            up: The way from the player to the arena.
            down: The way back.

        """
        self.target = target
        self.up = up
        self.down = down
        self.random = random.Random(5344)  # ruff: ignore[suspicious-non-cryptographic-random-usage]

        self.port = 0
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever)
        self.server: asyncio.Server | None = None
        self.passing = asyncio.Event()
        self.writers: set[asyncio.StreamWriter] = set()
        self.tasks: set[asyncio.Task[None]] = set()

    def __enter__(self) -> Self:
        """
        Listen.

        Returns:
            The relay, its port being known.

        """
        self.thread.start()
        self.passing.set()
        asyncio.run_coroutine_threadsafe(
            self.listen(), self.loop,
        ).result(PATIENCE)

        return self

    def __exit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            trace: TracebackType | None,
    ) -> None:
        """Leave nothing behind."""
        asyncio.run_coroutine_threadsafe(
            self.stop(), self.loop,
        ).result(PATIENCE)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(PATIENCE)
        self.loop.close()

    # What happens to the network

    def cut(self) -> None:
        """Break the connections under way, new ones being possible."""
        self.do(self.abort)

    def silence(self) -> None:
        """Pull the cable out: nothing passes, and nobody is told."""
        self.do(self.passing.clear)

    def restore(self) -> None:
        """Put the cable back, what was waiting being passed on."""
        self.do(self.passing.set)

    def do(self, action: Callable[[], None]) -> None:
        """Do something in the thread, and wait for it to be done."""
        done = threading.Event()
        self.loop.call_soon_threadsafe(action)
        self.loop.call_soon_threadsafe(done.set)
        done.wait(PATIENCE)

    # In the thread

    async def listen(self) -> None:
        """Open the door."""
        self.server = await asyncio.start_server(self.link, LOCALHOST, 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Close everything."""
        if self.server is not None:
            self.server.close()
        self.abort()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def abort(self) -> None:
        """Break every connection, on both sides."""
        for writer in self.writers:
            writer.transport.abort()

    async def link(
            self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    ) -> None:
        """Bring a connection to the arena."""
        self.keep(asyncio.current_task())
        self.writers.add(writer)
        await self.passing.wait()
        try:
            there, back = await asyncio.open_connection(
                LOCALHOST, self.target,
            )
        except OSError:
            writer.transport.abort()
            return

        self.writers.add(back)
        ways = [
            asyncio.create_task(self.carry(reader, back, self.up)),
            asyncio.create_task(self.carry(there, writer, self.down)),
        ]
        for way in ways:
            self.keep(way)
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
        for end in (writer, back):
            end.close()
            self.writers.discard(end)

    def keep(self, task: 'asyncio.Task[None] | None') -> None:
        """Remember a task, as long as it runs."""
        if task is not None:
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def carry(
            self, reader: asyncio.StreamReader,
            writer: asyncio.StreamWriter, way: Way,
    ) -> None:
        """Pass on what comes, in its order, when its time has come."""
        pieces: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()
        taking = asyncio.create_task(self.take(reader, pieces, way))
        try:
            while True:
                date, piece = await pieces.get()
                if not piece:
                    return
                await asyncio.sleep(date - self.loop.time())
                await self.passing.wait()
                writer.write(piece)
        finally:
            taking.cancel()

    async def take(
            self, reader: asyncio.StreamReader,
            pieces: 'asyncio.Queue[tuple[float, bytes]]', way: Way,
    ) -> None:
        """Read what comes, and date its arrival."""
        date = 0.0
        while True:
            try:
                piece = await reader.read(PIECE)
            except OSError:
                piece = b''
            # A piece never overtakes the one before it
            date = max(date, self.loop.time() + way.delay + (
                self.random.uniform(0, way.jitter)
            ))
            pieces.put_nowait((date, piece))
            if not piece:
                return
