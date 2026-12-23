"""
Benchmark of the daemon, end to end and between real processes.

The recorded solve of ``replay.json`` is played by a client against a
daemon of its own, in a throwaway home holding a large session, while an
observer in a third process dates what it receives. Measured at once, in
three independent runs:

- **pace**: the solve at the speed it was recorded, with a gyroscope
  talking at 50 Hz next to it. The time saved must be the recorded one;
- **rush**: solves ten times faster, one after the other, for enough
  moves to speak of a 99th centile;
- **losses**: a client killed in front of the decision, then a daemon
  killed just after a result. No solve may be missing.

The latency goes from the sending of a move to the reception of its
event by the observer. The decision is the first event the engine made
of that move: progress of the scramble, start, step or stop. Every
process reads the same monotonic clock, that Linux shares.

    python -m benchmarks.daemon_session
    python -m benchmarks.daemon_session --observers 3
    python -m benchmarks.daemon_session --queries --solves DIRECTORY
    python -m benchmarks.daemon_session --writings

``--observers`` adds clients drawing the cube, following its gyroscope
like the measured one, and makes it talk during the rush as well.
``--queries`` adds two clients asking for statistics and diagnostics
without a pause, on the sessions of ``--solves`` when it is given: they
are copied next to the one of the benchmark. ``--writings`` adds two
others: one converts a large export, page after page, and merges it with
a copy of the session, the other changes a solve of that session.

It lasts about half a minute, twice that with the questions, and exits
with 1 when a proof fails.
"""
import argparse
import asyncio
import json
import os
import shutil
import signal
import statistics
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from benchmarks.harness import ORIENTATION
from benchmarks.harness import REPLAY
from benchmarks.harness import SCRAMBLE
from benchmarks.harness import SOLUTION
from term_timer.client.connection import DaemonClient
from term_timer.client.consultation import converted_solves
from term_timer.client.launcher import DaemonLauncher
from term_timer.config import DEFAULT_CONFIG
from term_timer.protocol.discovery import DaemonLock
from term_timer.protocol.discovery import read_address
from term_timer.protocol.frames import ProtocolError

MS = 1_000_000

# Solves of the session before the benchmark: 900 KB of file, a little
# over the largest real one
HISTORY = 1200

FIRST_DATE = 1_700_000_000

# Between two changes of ``--writings``, far more than anyone asks for
EDIT_PERIOD = 0.1

RUSH_SPEED = 10

RUSH_SOLVES = 11

GYRO_PERIOD = 0.02

# The promise of the plan, from a move to its event
LATENCY_LIMIT = 5.0

# Solves of the export converted by ``--writings``, 5 MB of it
EXPORTED = 8000

# Asked without a pause, each line by a connection of its own
QUESTIONS: tuple[tuple[tuple[str, dict[str, Any]], ...], ...] = (
    (('doctor.get', {'window': 300, 'trend': True}),),
    (('stats.get', {}), ('cfop.get', {}), ('solves.find', {})),
)

# First events the engine may make of a move
DECISIONS = frozenset({
    'session.progress', 'session.state', 'session.step',
})

RECORDED_TIME = SOLUTION[-1][1] * MS

# A unit nobody installs: the daemons of the benchmark are plain processes
UNIT = 'term-timer-benchmark.service'


def build_home(root: Path, solves_directory: Path | None = None) -> Path:
    """
    Make a home with a configuration and a large session.

    Args:
        root: Where the home is made.
        solves_directory: Sessions to copy next to that one.

    Returns:
        The home.

    """
    home = Path(tempfile.mkdtemp(dir=root))
    (home / 'config.toml').write_text(DEFAULT_CONFIG, 'utf-8')
    solves = home / 'solves'
    solves.mkdir()
    for source in (
            solves_directory.glob('3x3x3*.json') if solves_directory else ()
    ):
        name = source.stem.removeprefix('3x3x3').strip('-') or 'main'
        shutil.copyfile(source, solves / f'3x3x3-{ name }.json')
    (solves / '3x3x3.json').write_text(json.dumps([
        {
            'date': FIRST_DATE + index * 60,
            'time': RECORDED_TIME + (index * 7919 % 9000) * MS,
            'scramble': SCRAMBLE,
            'timer': 'Term-Timer',
            'device': REPLAY['device']['name'],
            'moves': ' '.join(f'{ move }@{ ms }' for move, ms in SOLUTION),
        }
        for index in range(HISTORY)
    ], indent=1), 'utf-8')

    return home


def add_exports(home: Path) -> None:
    """
    Make the files ``--writings`` converts, the same solves in both.

    Args:
        home: The home.

    """
    moves = ' '.join(f'{ move }@{ ms }' for move, ms in SOLUTION)
    time_ms = RECORDED_TIME // MS
    dates = [index * 60 for index in range(EXPORTED)]
    (home / 'export.json').write_text(json.dumps({
        'session1': [
            [[0, time_ms], SCRAMBLE, '', date, [moves, '333']]
            for date in dates
        ],
        'properties': {'sessionData': json.dumps({'1': {'opt': {}}})},
    }), 'utf-8')
    # Not the session itself: it changes all the time
    shutil.copyfile(home / 'solves' / '3x3x3.json', home / 'history.json')
    (home / 'merged.json').write_text(json.dumps([
        {
            'date': date, 'time': RECORDED_TIME, 'scramble': SCRAMBLE,
            'moves': moves,
        }
        for date in dates
    ]), 'utf-8')


def saved_solves(home: Path) -> list[dict[str, Any]]:
    """
    Read the solves added to the history.

    Returns:
        The solves, as they are stored.

    """
    content = (home / 'solves' / '3x3x3.json').read_text('utf-8')
    solves: list[dict[str, Any]] = json.loads(content)

    return solves[HISTORY:]


def resident_memory(home: Path) -> float:
    """
    Weigh a daemon.

    Returns:
        Its resident memory, in megabytes.

    """
    address = read_address(home)
    status = Path(f'/proc/{ address.pid if address else 0 }/status')

    return next(
        int(line.split()[1]) / 1024
        for line in status.read_text('utf-8').splitlines()
        if line.startswith('VmRSS')
    )


async def open_cube(client: DaemonClient) -> str:
    """
    Open a session on a solved cube.

    Returns:
        The identifier of the session.

    """
    sid = (await client.request(
        'session.open', kind='solve',
        options={'scramble': SCRAMBLE, 'orientation': ORIENTATION},
    ))['sid']
    await client.request(
        'source.attach', device=REPLAY['device'],
        facelets=SOLVED_FACELETS_3x3x3,
    )

    return str(sid)


async def solve(client: DaemonClient, speed: float, base: int) -> None:
    """Scramble and solve the cube, at the pace of the recording."""
    turns = [
        (turn, 100)
        for move in SCRAMBLE.split()
        for turn in ([move[0]] * 2 if move.endswith('2') else [move])
    ]
    clock = base
    for move, gap in turns:
        clock += gap * MS
        await client.send(
            'cube.move', move=move, clock=clock, serial=None,
            sent=time.monotonic_ns(),
        )
        await asyncio.sleep(gap / 1000 / speed)

    clock += 1000 * MS
    started = time.monotonic()
    for move, elapsed in SOLUTION:
        await asyncio.sleep(
            max(0, started + elapsed / 1000 / speed - time.monotonic()),
        )
        await client.send(
            'cube.move', move=move, clock=clock + elapsed * MS,
            serial=None, sent=time.monotonic_ns(),
        )

    await client.wait_for('session.state', state='saving')


async def talk(client: DaemonClient) -> None:
    """Send the orientation of the cube, as a real one does."""
    while True:
        await client.send(
            'cube.gyro', quaternion=[0.1, 0.2, 0.3, 0.9], velocity=[1, 2, 3],
        )
        await asyncio.sleep(GYRO_PERIOD)


async def play(home: Path, speed: float, solves: int, *, gyro: bool) -> None:
    """Play solves in one session, and keep them all."""
    async with DaemonClient('benchmark', home=home) as client:
        await open_cube(client)
        talking = asyncio.create_task(talk(client)) if gyro else None

        for index in range(solves):
            await solve(client, speed, index * 100_000 * MS)
            await client.request(
                'attempt.settle', verdict='save',
                then='close' if index == solves - 1 else 'next',
            )
        if talking is not None:
            talking.cancel()


async def observe(home: Path) -> None:
    """Date the events, up to the end of the session (child process)."""
    moves: list[float] = []
    decisions: list[float] = []
    stops: list[float] = []

    async with DaemonClient(
            'observer', ('cube.', 'session.'), home=home,
    ) as client:
        print('ready', flush=True)  # ruff: ignore[print]
        sent = 0
        waiting = False
        while (event := await client.events.get()) is not None:
            delay = (time.monotonic_ns() - sent) / MS
            topic, data = event['topic'], event['data']
            if topic == 'cube.move':
                sent = data['sent']
                moves.append((time.monotonic_ns() - sent) / MS)
                waiting = True
            elif topic == 'session.end':
                break
            elif waiting and topic in DECISIONS:
                decisions.append(delay)
                waiting = False

            if data.get('state') == 'stop':
                stops.append(delay)

    print(json.dumps({  # ruff: ignore[print]
        'moves': moves, 'decisions': decisions, 'stops': stops,
    }))


async def attend(home: Path) -> None:
    """Follow the whole session, and nothing else (child process)."""
    async with DaemonClient(
            'crowd', ('cube.', 'session.'), home=home,
    ) as client:
        print('ready', flush=True)  # ruff: ignore[print]
        await client.wait_for('session.end')


async def ask(home: Path) -> None:
    """Ask questions until killed, one line per answer (child process)."""
    async def repeat(questions: tuple[tuple[str, dict[str, Any]], ...]) -> None:
        async with DaemonClient('curious', home=home) as client:
            while True:
                for command, args in questions:
                    started = time.monotonic()
                    await client.request(command, **args)
                    print(  # ruff: ignore[print]
                        command, (time.monotonic() - started) * 1000,
                        flush=True,
                    )

    print('ready', flush=True)  # ruff: ignore[print]
    await asyncio.gather(*(repeat(questions) for questions in QUESTIONS))


async def watch(option: str, home: Path) -> asyncio.subprocess.Process:
    """
    Start an observer, connected once this returns.

    Returns:
        Its process.

    """
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'benchmarks.daemon_session',
        option, str(home),
        stdout=subprocess.PIPE,
    )
    assert process.stdout is not None  # ruff: ignore[assert]
    await process.stdout.readline()

    return process


async def write(home: Path) -> None:
    """Convert files and change a solve until killed (child process)."""
    async def convert() -> None:
        async with DaemonClient('importer', home=home) as client:
            while True:
                for command, args in (
                        ('solves.import', {'path': str(home / 'export.json')}),
                        ('sessions.merge', {'paths': [
                            str(home / 'merged.json'),
                            str(home / 'history.json'),
                        ]}),
                ):
                    started = time.monotonic()
                    await converted_solves(client.request, command, **args)
                    report(command, started)

    async def edit() -> None:
        async with DaemonClient('editor', home=home) as client:
            while True:
                started = time.monotonic()
                await client.request(
                    'solves.edit', id=1, date=FIRST_DATE,
                    comment=str(started),
                )
                report('solves.edit', started)
                await asyncio.sleep(EDIT_PERIOD)

    def report(command: str, started: float) -> None:
        print(  # ruff: ignore[print]
            command, (time.monotonic() - started) * 1000, flush=True,
        )

    print('ready', flush=True)  # ruff: ignore[print]
    await asyncio.gather(convert(), edit())


async def measure(
        home: Path, speed: float, solves: int, options: argparse.Namespace,
        *, gyro: bool,
) -> dict[str, Any]:
    """
    Play solves against a daemon, watched by an observer.

    Returns:
        The latencies in milliseconds, and the solves saved.

    """
    launcher = DaemonLauncher(home, UNIT)
    started = time.monotonic()
    await launcher.start()
    startup = (time.monotonic() - started) * 1000

    observer = await watch('--observe', home)
    crowd = [
        await watch('--attend', home) for _ in range(options.observers)
    ]
    if options.writings:
        add_exports(home)
    others = [
        await watch(name, home) for name, wanted in (
            ('--ask', options.queries), ('--write', options.writings),
        ) if wanted
    ]

    await play(home, speed, solves, gyro=gyro or options.observers > 0)
    output, _ = await observer.communicate()
    for process in crowd:
        await process.wait()
    memory = resident_memory(home)
    answers = ''
    for process in others:
        process.kill()
        answers += (await process.communicate())[0].decode()
    await launcher.stop()

    return {
        **json.loads(output),
        'startup': startup,
        'memory': memory,
        'answers': [line.split() for line in answers.splitlines()],
        'solves': saved_solves(home),
    }


async def wait_in_front(home: Path) -> None:
    """Solve, then wait to be killed (child process)."""
    async with DaemonClient('victim', home=home) as client:
        sid = await open_cube(client)
        await solve(client, 100, 0)
        print(sid, flush=True)  # ruff: ignore[print]
        await asyncio.sleep(60)


async def lose(root: Path) -> dict[str, bool]:
    """
    Kill a client in front of its decision, then a daemon.

    Returns:
        What was proven.

    """
    home = build_home(root)
    launcher = DaemonLauncher(home, UNIT)
    await launcher.start()

    victim = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'benchmarks.daemon_session',
        '--victim', str(home),
        stdout=subprocess.PIPE,
    )
    assert victim.stdout is not None  # ruff: ignore[assert]
    sid = (await victim.stdout.readline()).decode().strip()
    written = len(saved_solves(home)) == 1
    victim.kill()
    await victim.wait()

    async with DaemonClient('survivor', home=home) as client:
        snapshot = client.welcome['sessions'][0]['snapshot']
        found = (
            snapshot['session.state']['state'] == 'saving'
            and snapshot['session.result']['time'] == RECORDED_TIME
        )
        while True:
            try:
                await client.request('session.pilot', sid=sid)
                break
            except ProtocolError:
                await asyncio.sleep(0.001)
        await client.request('attempt.settle', verdict='save', then='close')
    settled = len(saved_solves(home)) == 1

    async with DaemonClient('last', home=home) as client:
        await open_cube(client)
        await solve(client, 100, 0)
        address = read_address(home)
        os.kill(address.pid if address else 0, signal.SIGKILL)
        while await client.events.get() is not None:
            pass
    while not DaemonLock(home).free:  # ruff: ignore[async-busy-wait]
        await asyncio.sleep(0.01)
    survived = len(saved_solves(home)) == 2

    again = DaemonClient('again', home=home)
    await launcher.connect(again)
    await again.request('session.open')
    counted = (await again.wait_for('session.stats'))['count'] == HISTORY + 2
    await again.close()
    await launcher.stop(force=True)

    return {
        'solve written before the decision': written,
        'session found again after the kill': found,
        'solve settled by another client': settled,
        'solve kept by a daemon killed': survived,
        'session read by the next daemon': counted,
    }


def centile(values: list[float], rank: float) -> float:
    """
    Read a centile.

    Returns:
        The value under which that share of the values are.

    """
    ordered = sorted(values)

    return ordered[min(int(len(ordered) * rank), len(ordered) - 1)]


def show(name: str, values: list[float]) -> None:
    """Print the spread of a latency."""
    print(  # ruff: ignore[print]
        f'  { name.ljust(22) } { len(values):5d}'
        f'   p50 { statistics.median(values):6.2f}'
        f'   p99 { centile(values, 0.99):6.2f}'
        f'   max { max(values):6.2f} ms',
    )


async def run(options: argparse.Namespace) -> bool:
    """
    Run everything at once, and print what comes out.

    Args:
        options: Who watches the solves, and who asks questions.

    Returns:
        True when every proof holds.

    """
    proofs: dict[str, bool] = {}

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        paced = measure(
            build_home(root, options.solves), 1, 1, options, gyro=True,
        )
        rushed = measure(
            build_home(root, options.solves), RUSH_SPEED, RUSH_SOLVES,
            options, gyro=False,
        )
        if options.queries or options.writings:
            # One daemon computing at a time, as on a real machine
            pace, rush = await paced, await rushed
            losses = await lose(root)
        else:
            pace, rush, losses = await asyncio.gather(
                paced, rushed, lose(root),
            )

    expected = {
        'time': RECORDED_TIME,
        'scramble': SCRAMBLE,
        'moves': ' '.join(f'{ move }@{ ms }' for move, ms in SOLUTION),
    }
    for name, result, count in (
            ('pace', pace, 1), ('rush', rush, RUSH_SOLVES),
    ):
        print(  # ruff: ignore[print]
            f'{ name }: daemon up in { result["startup"]:.0f} ms, '
            f'{ result["memory"]:.0f} MB',
        )
        show('move to its event', result['moves'])
        show('move to its decision', result['decisions'])
        show('last move to the stop', result['stops'])
        for command in sorted({name for name, _ in result['answers']}):
            show(command, [
                float(delay) for name, delay in result['answers']
                if name == command
            ])

        proofs[f'{ name }: { count } solve(s) as recorded'] = (
            len(result['solves']) == count and all(
                {key: solve[key] for key in expected} == expected
                and 'flag' not in solve for solve in result['solves']
            )
        )
        proofs[f'{ name }: p99 under { LATENCY_LIMIT } ms'] = max(
            centile(result['moves'], 0.99),
            centile(result['decisions'], 0.99),
        ) < LATENCY_LIMIT

    proofs.update(losses)
    for name, proven in proofs.items():
        print('✅' if proven else '❌', name)  # ruff: ignore[print]

    return all(proofs.values())


def main() -> int:
    """
    Run the benchmark, or one of its child processes.

    Returns:
        The exit code.

    """
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    parser.add_argument(
        '-o', '--observers', type=int, default=0,
        help='Clients watching each solve, the measured one aside.',
    )
    parser.add_argument(
        '-q', '--queries', action='store_true',
        help='Ask for statistics and diagnostics without a pause.',
    )
    parser.add_argument(
        '-s', '--solves', type=Path,
        help='Directory of sessions the questions are about.',
    )
    parser.add_argument(
        '-w', '--writings', action='store_true',
        help='Convert files and change a solve without a pause.',
    )
    parser.add_argument('--ask', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--attend', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--observe', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--victim', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--write', type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()

    if options.observe:
        asyncio.run(observe(options.observe))
        return 0
    if options.ask:
        asyncio.run(ask(options.ask))
        return 0
    if options.write:
        asyncio.run(write(options.write))
        return 0
    if options.attend:
        asyncio.run(attend(options.attend))
        return 0
    if options.victim:
        asyncio.run(wait_in_front(options.victim))
        return 0

    return 0 if asyncio.run(run(options)) else 1


if __name__ == '__main__':
    sys.exit(main())
