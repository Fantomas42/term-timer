"""The clients of a server, each at its own pace."""
import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Coroutine
from collections.abc import Hashable
from typing import Any
from typing import Final

from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed

from term_timer.hosting.session import Party
from term_timer.logger import spawn
from term_timer.protocol.frames import CloseCode

logger = logging.getLogger(__name__)

# Frames waiting for a client: over ten seconds of a solve with its
# gyroscope, for a client that reads nothing at all
QUEUE_SIZE: Final = 1024

# Seconds left to a client to answer a goodbye
CLOSE_DELAY: Final = 1.0

CLOSE_REASONS: Final = {
    CloseCode.BAD_HELLO: 'A valid hello is expected first',
    CloseCode.REFUSED: 'Wrong token',
    CloseCode.REMOVED: 'Removed by the host',
    CloseCode.TOO_SLOW: 'Too slow',
    CloseCode.REPLACED: 'Back on another connection',
    CloseCode.STOPPING: 'The server stops',
    CloseCode.BAD_VERSION: 'This version of the protocol is not spoken',
}


class Client:
    """
    A client past its ``hello``, and the frames waiting for it.

    Telling it something never waits: its frames are queued, and sent by
    a task of its own. A client that does not read is disconnected, and
    never slows the others down.
    """

    def __init__(
            self,
            connection: ServerConnection,
            party: Party,
            topics: tuple[str, ...],
            size: int = QUEUE_SIZE,
            version: str = '',
    ) -> None:
        """
        Welcome a client.

        Args:
            connection: Its connection.
            party: Its identifier and its name.
            topics: Prefixes of the topics it follows.
            size: Frames it may be late by.
            version: Its version, empty when it does not say.

        """
        self.connection = connection
        self.party = party
        self.topics = topics
        self.size = size
        self.version = version
        self.connected = time.time()

        self.queue: OrderedDict[Hashable, str] = OrderedDict()
        self.count = 0
        self.gone = False
        self.ready = asyncio.Event()
        self.empty = asyncio.Event()
        self.empty.set()
        self.sender = spawn(self.send(), f'send-{ party.cid }')
        self.closing: asyncio.Task[None] | None = None
        self.questions: set[asyncio.Task[None]] = set()

    @property
    def summary(self) -> dict[str, Any]:
        """What there is to know of the client."""
        return {
            **self.party._asdict(),
            'version': self.version,
            'connected': self.connected,
            'topics': list(self.topics),
        }

    def follows(self, topic: str) -> bool:
        """
        Tell whether the client asked for a topic.

        Args:
            topic: The topic.

        Returns:
            True when it starts like one of those it named.

        """
        return topic.startswith(self.topics)

    def tell(self, text: str, merge: Hashable = None) -> None:
        """
        Queue a frame.

        Args:
            text: The frame.
            merge: What the frame is the last value of. A former value
                still waiting is dropped, and this one takes its turn
                after everything told before it.

        """
        if self.gone:
            return

        key = merge
        if key is None:
            self.count += 1
            key = self.count
        else:
            self.queue.pop(key, None)

        if len(self.queue) >= self.size:
            logger.warning('Client %s is too slow', self.party)
            self.dismiss(CloseCode.TOO_SLOW)
            return

        self.queue[key] = text
        self.empty.clear()
        self.ready.set()

    async def send(self) -> None:
        """Send what waits, one frame after the other."""
        try:
            while 42:
                await self.ready.wait()
                await self.send_queue()
        except ConnectionClosed:
            self.gone = True
            self.empty.set()

    async def send_queue(self) -> None:
        """Send the frames queued, those queued meanwhile included."""
        while self.queue:
            _, text = self.queue.popitem(last=False)
            await self.connection.send(text)
        self.ready.clear()
        self.empty.set()

    def dismiss(self, code: CloseCode) -> None:
        """
        Close the connection, dropping what still waits.

        Args:
            code: Why.

        """
        if self.gone:
            return

        self.gone = True
        self.queue.clear()
        self.sender.cancel()
        self.empty.set()
        self.closing = spawn(self.close(code), f'close-{ self.party.cid }')

    async def close(self, code: CloseCode) -> None:
        """
        Close the connection, politely if the client still reads.

        Args:
            code: Why.

        """
        try:
            async with asyncio.timeout(CLOSE_DELAY):
                await self.connection.close(code, CLOSE_REASONS[code])
        except TimeoutError:
            # It does not read the goodbye either, and as long as it is
            # there it holds its place in its sessions
            self.connection.transport.abort()

    async def flush(self, delay: float) -> None:
        """
        Wait for all that was told to be sent.

        Args:
            delay: Seconds left to the client.

        """
        try:
            async with asyncio.timeout(delay):
                await self.empty.wait()
        except TimeoutError:
            logger.warning('Client %s does not read', self.party)

    def waits_for(
            self, answer: Coroutine[Any, Any, None], name: str,
    ) -> None:
        """
        Answer the client later, as long as it is there.

        Args:
            answer: What computes the answer, and sends it.
            name: Name of the question.

        """
        task = spawn(answer, f'{ name }-{ self.party.cid }')
        self.questions.add(task)
        task.add_done_callback(self.questions.discard)

    def give_up(self) -> None:
        """Stop computing for the client."""
        for task in self.questions:
            task.cancel()

    def forget(self) -> None:
        """Stop sending, the connection being over."""
        self.gone = True
        self.give_up()
        self.queue.clear()
        self.sender.cancel()
        self.empty.set()
