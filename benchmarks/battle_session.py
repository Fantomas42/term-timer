"""
Battle of bots, between real processes.

An arena, a bot per process, and the host watching them: what a battle is
made of, without a cube nor a screen. Each match is printed as it ends,
then the ranking, then what was measured:

- **GO**: the arena tells it to each player on the clock of that player.
  On one machine every process reads the same clock, so that the dates
  told should be equal: the spread is the error made on the clocks;
- **time**: what the arena gives a bot, less the time it was asked for.

    python -m benchmarks.battle_session
    python -m benchmarks.battle_session --times 8 10 12 --matches 5
    python -m benchmarks.battle_session --delay 5 --jitter 30 --lopsided 20

With a delay, a jitter or a lopsided network, every bot but the first one
is behind a relay, and the spread is what such a network costs: at most
half of what the two ways differ by, whatever they take together.

It lasts about half a minute as it is, and exits with 1 when a match is
missing a bot or a time, or when the GO of two players are over 5 ms apart,
more on a network that is asked to be a bad one.
"""
# ruff: file-ignore[print]
import argparse
import asyncio
import json
import sys
from contextlib import ExitStack
from contextlib import suppress
from typing import Any

from term_timer.client.arena import ArenaClient
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation
from term_timer.tests.relay import Relay
from term_timer.tests.relay import Way

LOCALHOST = '127.0.0.1'

# Milliseconds the GO of two players may be apart, on one machine
LARGEST_SPREAD = 5.0


def spell(time: int | None) -> str:
    """
    Spell a time.

    Returns:
        Its seconds, DNF for 0, a dash without one.

    """
    if time is None:
        return '-'

    return f'{ time / SECOND:.2f}' if time else 'DNF'


class Battle:
    """The battle, as its host sees it."""

    def __init__(self, options: argparse.Namespace) -> None:
        """Prepare the battle."""
        self.options = options
        self.processes: list[asyncio.subprocess.Process] = []
        self.relays = ExitStack()
        self.names: dict[str, str] = {}
        self.targets = {f'Bot { time:g}': time for time in options.times}
        self.spreads: list[float] = []
        self.gaps: list[float] = []
        self.missing = 0

    async def launch(self, *arguments: str) -> asyncio.subprocess.Process:
        """
        Start a program of the arena.

        Returns:
            Its process.

        """
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-m', *arguments,
            stdout=asyncio.subprocess.PIPE,
            stderr=None if self.options.verbose
            else asyncio.subprocess.DEVNULL,
        )
        self.processes.append(process)

        return process

    async def run(self) -> int:
        """
        Go through the battle.

        Returns:
            The exit code.

        """
        try:
            await self.play()
        finally:
            for process in self.processes:
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.terminate()
            await asyncio.gather(
                *(process.wait() for process in self.processes),
            )
            self.relays.close()

        spread = max(self.spreads, default=0.0)
        print(f'\nGO, spread between the players: { spread:.2f} ms at most')
        print(f'Time, over the one asked for: { max(self.gaps):.2f} ms at most')

        largest = LARGEST_SPREAD + (
            self.options.jitter + self.options.lopsided
        ) / 2

        return int(bool(self.missing) or spread > largest)

    def reach(self, invitation: str) -> str:
        """
        Put a bad network in front of the arena, if one is asked for.

        Args:
            invitation: The link of the arena.

        Returns:
            The link to give to a bot.

        """
        delay, jitter, lopsided = (
            milliseconds / 1000 for milliseconds in (
                self.options.delay, self.options.jitter,
                self.options.lopsided,
            )
        )
        if not delay + jitter + lopsided:
            return invitation

        link = Invitation.read(invitation)
        relay = self.relays.enter_context(Relay(
            link.port, Way(delay + lopsided, jitter), Way(delay, jitter),
        ))

        return link._replace(port=relay.port).link

    async def play(self) -> None:
        """Open the arena, bring the bots in, and watch them."""
        arena = await self.launch(
            'term_timer.arena', '--host', LOCALHOST,
            '--address', LOCALHOST, '--port', '0',
        )
        if arena.stdout is None:
            return
        address: dict[str, Any] = json.loads(await arena.stdout.readline())

        host = ArenaClient(
            'benchmark',
            Invitation(LOCALHOST, address['port'], '', address['fingerprint']),
            Identity.generate(), player='Host', token=address['token'],
        )
        async with host:
            opened = await host.request('room.open', rules={
                'matches': self.options.matches,
                'countdown': self.options.countdown,
                'pause': 1,
            })
            print(opened['invitation'], end='\n\n')
            for rank, time in enumerate(self.options.times):
                link = opened['invitation']
                await self.launch(
                    'term_timer.arena.bot', self.reach(link) if rank else link,
                    '--time', str(time), '--spread', '0',
                )

            # A player who is not ready holds the battle: two bots would
            # start it without the others. Then the host only watches
            ready = 0
            while ready < len(self.options.times):
                state = await host.wait_for('room.state')
                self.watch('room.state', state)
                ready = sum(line['ready'] for line in state['players'])
            await host.request('room.leave')
            await host.request(
                'room.join', room=opened['room'], role='spectator',
            )

            while (event := await host.events.get()) is not None:
                self.watch(event['topic'], event['data'])
                if event['topic'] == 'room.result':
                    return

    def watch(self, topic: str, data: dict[str, Any]) -> None:
        """Print what happens, and measure it."""
        if topic == 'room.state':
            self.names |= {
                line['player']: line['name'] for line in data['players']
            }
        elif topic == 'match.start':
            print(f"Match { data['number'] } of { data['total'] }")
        elif topic == 'match.result':
            name = self.names[data['player']]
            print(
                f"  { name:<8} { spell(data['time']):>6} "
                f"{ data['cause'] }, { data['verdict'] }",
            )
            if data['time']:
                self.gaps.append(
                    data['time'] / MS_TO_NS_FACTOR
                    - self.targets[name] * 1000,
                )
            self.missing += data['verdict'] != 'verified' or not data['time']
        elif topic == 'match.end':
            self.missing += len(data['solves']) != len(self.options.times)
            starts = [solve['at'] for solve in data['solves']]
            self.spreads.append((max(starts) - min(starts)) / MS_TO_NS_FACTOR)
        elif topic == 'room.result':
            print(f"\nBattle { data['reason'] }")
            for line in data['standings']:
                print(
                    f"  { line['rank'] }. { line['name']:<8} "
                    f"average { spell(line['average']):>6} "
                    f"best { spell(line['best']):>6} "
                    f"wins { line['wins'] }",
                )


def main() -> int:
    """
    Run the battle.

    Returns:
        The exit code.

    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--times', type=float, nargs='+', default=[3.0, 4.0],
        help='seconds each bot takes, one bot per time, two at least',
    )
    parser.add_argument('--matches', type=int, default=3)
    parser.add_argument('--countdown', type=float, default=3)
    for name, sentence in (
            ('--delay', 'milliseconds each way takes'),
            ('--jitter', 'milliseconds it may take on top of them'),
            ('--lopsided', 'milliseconds the way up takes on top of it all'),
    ):
        parser.add_argument(name, type=float, default=0, help=sentence)
    parser.add_argument(
        '--verbose', action='store_true', help='show the logs',
    )
    options = parser.parse_args()
    if len(set(options.times)) < max(len(options.times), 2):
        parser.error('two different times at least')

    return asyncio.run(Battle(options).run())


if __name__ == '__main__':
    sys.exit(main())
