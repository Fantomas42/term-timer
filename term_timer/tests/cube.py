"""A cube for the commands run as real processes, turned by the tests."""
import json
from pathlib import Path
from typing import Final

# Runs a command whose cube is the file named first: a line is moves
# with their milliseconds, `lost`, or `hold` and how it is held from there
CUBE_PROGRAM: Final = """
import asyncio
import json
import sys
import time
from pathlib import Path
from term_timer.bluetooth.gyroscope import HOLDS
from term_timer.bluetooth.replay import BaseReplayInterface
from term_timer.bluetooth.replay import parse_timed_moves
from term_timer.interface import bluetooth

path = Path(sys.argv.pop(1))

class Cube(BaseReplayInterface):
    scan_timeout = 0

    def __init__(self, queue):
        super().__init__(queue, {
            'name': 'Fake', 'hardware_version': '1',
            'software_version': '1', 'battery': 80,
        }, None)

    async def scan(self, *_):
        return None

    async def run_schedule(self):
        done = len(path.read_text('utf-8').splitlines())
        while True:
            for line in path.read_text('utf-8').splitlines()[done:]:
                done += 1
                if line == 'lost':
                    self.client.is_connected = False
                    self.handle_disconnection(self.client)
                    return
                if line.startswith('hold '):
                    await self.emit([{
                        'event': 'gyro', 'clock': time.perf_counter_ns(),
                        'timestamp': 0.0,
                        'quaternion': HOLDS[line[5:]].to_dict(),
                        'velocity': {'x': 0, 'y': 0, 'z': 0},
                    }])
                    continue
                await self.play_moves(parse_timed_moves(line))
            await asyncio.sleep(0.005)

bluetooth.BluetoothInterface = Cube
from term_timer.scripts.timer import main
sys.exit(main())
"""


class CubeFile:
    """The hand turning that cube."""

    def __init__(self, home: Path) -> None:
        """
        Prepare a cube, solved.

        Args:
            home: Where its file goes.

        """
        self.path = home / 'cube.txt'
        self.path.write_text('', encoding='utf-8')
        self.program = ('-c', CUBE_PROGRAM, str(self.path))

    def say(self, line: str) -> None:
        """Add a line for the cube to do."""
        with self.path.open('a', encoding='utf-8') as file:
            file.write(f'{ line }\n')

    def turn(self, moves: str, pace: int = 10) -> None:
        """
        Turn the cube.

        Args:
            moves: The moves, as the cube reports them.
            pace: Milliseconds between two of them.

        """
        self.say(' '.join(
            f'{ move }@{ index * pace }'
            for index, move in enumerate(moves.split())
        ))

    def hold(self, hold: str) -> None:
        """
        Turn the whole cube, whose gyroscope sees it.

        Args:
            hold: The faces above and in front then.

        """
        self.say(f'hold { hold }')

    def lose(self) -> None:
        """Take the cube out of reach."""
        self.say('lost')


def write_solves(path: Path, *solves: dict[str, object]) -> None:
    """Write a file of solves, its directory included."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(solves, indent=1), encoding='utf-8')
