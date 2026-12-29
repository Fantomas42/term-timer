"""
Drills of the daemon against the ones of the former driller.

``replays/former_driller.json`` was made with the driller of version 1,
before it was removed: scripted moves and keys on a frozen clock, with the
states, the reps, the sounds and the screen they led to. The daemon has
to measure the very same reps, and its client to say the same of them.
"""
import asyncio
import json
import re
import unittest
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from typing import Final
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.client import drill as client_module
from term_timer.client.drill import DrillClient
from term_timer.client.request import drill_request
from term_timer.daemon.drill import DrillSession
from term_timer.daemon.options import read_request
from term_timer.daemon.settings import Settings
from term_timer.hosting.session import Party
from term_timer.interface.design.screen import SCREEN
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.transform import drop_rotations

FROZEN = Path(__file__).with_name('replays') / 'former_driller.json'

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op', orientation='UF',
    origins=frozenset(),
)

TERM = Party('c1', 'term')

MS = 1_000_000

HEADER: Final = re.compile(
    r'Drilling: (?P<algorithm>.+) \((?P<htm>\d+) HTM\)'
    r'(?: x(?P<times>\d+))?(?: \| (?P<limit>\S+))?',
)

# A rep, or a line of the summary
FIGURES: Final = re.compile(
    r'(?:Rep )?(#\d+|Mean|Best|Worst) *: (\S+) (\S+) TPS'
    r'(?: (\d+%) Fluency)?(?: ([-+]\S+))?',
)


class Replay:
    """A scripted drill, played on the daemon."""

    def __init__(self, scenario: dict[str, Any]) -> None:
        """
        Prepare the session.

        Args:
            scenario: What was frozen.

        """
        self.scenario = scenario
        self.options = Namespace(
            **scenario['options'], metronome=0.0, bluetooth=None,
        )
        self.told: list[tuple[str, dict[str, Any]]] = []
        self.worker = ThreadPoolExecutor(1)
        self.session = DrillSession(
            'a1',
            read_request(
                Fields(drill_request(self.options)), SETTINGS, Kind.DRILL,
            ),
            worker=self.worker,
            publish=lambda _, topic, data, __: self.told.append(
                (topic, data),
            ),
        )

    def of(self, topic: str) -> list[dict[str, Any]]:
        """
        Find the events of a topic.

        Args:
            topic: The topic.

        Returns:
            Their data, oldest first.

        """
        return [data for name, data in self.told if name == topic]

    async def play(self) -> None:
        """Play the script."""
        session = self.session
        await session.open(TERM)
        if self.scenario['cubed']:
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)

        for given in self.scenario['inputs']:
            if isinstance(given, str):
                move, _, date = given.partition('@')
                await session.feed(
                    TERM.cid,
                    'cube.rotation' if move[0] in 'xyz' else 'cube.move',
                    Fields({'move': move, 'clock': int(date) * MS}),
                )
            else:
                await self.press(given)

        if not session.engine.ended:
            await session.close()
        self.worker.shutdown()

    async def press(self, given: dict[str, Any]) -> None:
        """
        Do what the client does of a key, or of an inspection over.

        Args:
            given: The key and its date.

        """
        engine = self.session.engine
        clock = given['at'] * MS

        if engine.state == 'solving':
            await self.session.act(lambda: engine.stop(TERM.cid, clock))
        elif given['key'] in {'q', '\x1b'}:
            await self.session.close()
        else:
            await self.session.act(lambda: engine.start(TERM.cid, clock))

    async def show(self) -> list[str]:
        """
        Have the client draw what was told.

        Returns:
            The lines of a file, whatever parts their columns.

        """
        client = DrillClient(self.options, drill_request(self.options))
        client.info = self.of('session.info')[-1]
        client.snapshot = {'session.info': client.info}

        with (
                SCREEN.console.capture() as capture,
                patch.object(client.screen, 'clear_line'),
                patch.object(client.screen, 'start_stopwatch'),
                patch.object(client, 'inspect'),
        ):
            client.announce()
            await client.connect_cube()
            for topic, data in self.told:
                if topic in client.handlers:
                    await client.handlers[topic](data)
            await client.summarize()

        return [
            ' '.join(line.split())
            for line in capture.get().split('\n') if line
        ]

    def states(self) -> list[str]:
        """
        List the states of the session, as the former driller had them.

        Returns:
            The states, without what is new.

        """
        states = [data['state'] for data in self.of('session.state')]
        if not self.scenario['cubed']:
            # A rep by hand waits for its key in a state of its own
            return [state for state in states if state != 'scrambled']
        if states[2:3] == ['scrambled']:
            # The cube came after the session: ready by hand, then on it
            del states[2]

        return states


def turn_inputs(inputs: list[Any]) -> list[Any]:
    """
    Name the moves done after a ``y`` as a cube does.

    The former driller went on with the faces of before the rotation, which
    was its mistake: the face on the right is then the one that was behind.

    Args:
        inputs: The script, as it was frozen.

    Returns:
        The same moves of the solver, told by a real cube.

    """
    turned = False
    told = []
    for given in inputs:
        if isinstance(given, str):
            told.append(
                given.replace('R', 'B') if turned else given,
            )
            turned = turned or given.startswith('y')
        else:
            told.append(given)

    return told


def share_of_moves(scenario: dict[str, Any]) -> float:
    """
    Tell how much of an algorithm is moves, its rotations being none.

    The former driller counted them in its speed, which was a mistake.

    Args:
        scenario: What was frozen.

    Returns:
        What its speeds are to be multiplied by, 1 without a rotation.

    """
    algorithm = parse_moves(scenario['options']['algorithm'])

    return len(drop_rotations(algorithm)) / len(algorithm)


def expected_drills(scenario: dict[str, Any]) -> list[dict[str, Any]]:
    """
    List the reps of the former driller, their speed without rotations.

    Args:
        scenario: What was frozen.

    Returns:
        The reps.

    """
    share = share_of_moves(scenario)

    return [
        {**drill, 'tps': drill['tps'] * share}
        for drill in scenario['drills']
    ]


def expected_states(scenario: dict[str, Any]) -> list[str]:
    """
    List the states of the former driller, without what is gone.

    A rep started by the cube went through an inspection over at once.
    A session left during an inspection, or by a wrong move, crossed one
    more state on its way out.

    Args:
        scenario: What was frozen.

    Returns:
        The states.

    """
    states = list(scenario['states'])
    if scenario['cubed'] and scenario['options']['countdown']:
        del states[3:5]
    if states[-1] == 'inspected' or (
            states.count('stop') > len(scenario['drills'])
    ):
        del states[-1]

    return states


def expected_screen(scenario: dict[str, Any]) -> list[str]:
    """
    Write the screen of the former driller as the client does now.

    Every figure is the one of the time, but for the speed of an algorithm
    with rotations: only the words around them have changed, with the columns
    saying what they are without.

    Args:
        scenario: What was frozen.

    Returns:
        The lines, an empty one being left out.

    """
    algorithm = scenario['options']['algorithm']
    share = share_of_moves(scenario)
    lines = []
    for line in scenario['screen']:
        if found := HEADER.fullmatch(line):
            lines += [
                f'# drill, { found["algorithm"] }, { found["htm"] } HTM',
                f'Reps { found["times"] or "no limit" }',
                f'Time limit { found["limit"] or "none" }',
            ]
        elif found := FIGURES.fullmatch(line):
            name, time, tps, fluency, delta = found.groups()
            figures = f'{ float(tps) * share:.2f} { fluency or "-" }'
            if not name.startswith('#'):
                if name == 'Mean':
                    lines.append('Rep Time TPS Fluency')
                lines.append(f'{ name } { time } { figures }')
                continue
            if name == '#001':
                lines.append('Rep Time Delta TPS Fluency')
            # The same time twice had no difference, as the first rep
            delta = delta or ('-' if name == '#001' else '0.00')
            lines.append(f'{ name } { time } { delta } { figures }')
        elif line == 'Drill summary':
            lines.append(f'# drill, { algorithm }, summary')
        else:
            # A total, its label padded up to the colon, or the wrong move
            lines.append(re.sub(r' +: ', ' ', line).removeprefix(
                '😵 ',
            ).replace(' - expected', ' expected'))

    return lines


class TestFormerDriller(unittest.TestCase):
    """The daemon drills as version 1 did."""

    maxDiff = None

    def test_same_drills(self) -> None:
        """Reps, states and screens are the same."""
        frozen = json.loads(FROZEN.read_text('utf-8'))
        self.assertEqual(len(frozen), 26)

        for name, scenario in frozen.items():
            with self.subTest(name):
                if scenario['code']:
                    self.refuse(scenario)
                else:
                    self.compare(scenario)

    def refuse(self, scenario: dict[str, Any]) -> None:
        """
        Check that an algorithm is refused with the same words.

        Args:
            scenario: What was frozen.

        """
        with self.assertRaises(BadRequestError) as refusal:
            Replay(scenario)
        self.assertEqual(
            [f'😱 { refusal.exception }'], scenario['screen'],
        )

    def compare(self, scenario: dict[str, Any]) -> None:
        """
        Compare a drill to the frozen one.

        Args:
            scenario: What was frozen.

        """
        replay = Replay({
            **scenario, 'inputs': turn_inputs(scenario['inputs']),
        })
        asyncio.run(replay.play())

        self.assertEqual(replay.of('session.drill'), expected_drills(scenario))
        self.assertEqual(replay.states(), expected_states(scenario))

        with patch.object(client_module, 'SOUND_PLAYER') as sounds:
            self.assertEqual(
                asyncio.run(replay.show()), expected_screen(scenario),
            )
        self.assertEqual(
            sounds.solve_step.call_count, len(scenario['drills']),
        )


if __name__ == '__main__':
    unittest.main()
