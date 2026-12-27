"""
Tests for the documents of the protocol, against the code.

The contract, its guide, the page written for the agents and the
examples are read by people who do not have the code at hand: a name
gone from the daemon must not stay in there, nor one of the daemon be
missing.

Only the names of the messages are compared, never their fields.
"""
import re
import unittest
from pathlib import Path
from typing import Final
from unittest.mock import Mock

from term_timer.arena.server import Arena
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.server import Daemon
from term_timer.engine.events import IMPOSSIBLE
from term_timer.engine.events import Reason
from term_timer.engine.room import COUNTDOWN_TOPIC
from term_timer.engine.room import MATCH_RESULT_TOPIC
from term_timer.engine.room import MATCH_RULING_TOPIC
from term_timer.engine.room import ROOM_STICKY_TOPICS
from term_timer.protocol.frames import CLOCK_TOPIC
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import STICKY_TOPICS
from term_timer.protocol.frames import TELL_TOPIC
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ErrorCode
from term_timer.tests.terminal import ROOT
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import ProcessTestCase

DOCUMENTS: Final = ROOT / 'docs' / 'protocol'

CONTRACT: Final = DOCUMENTS / 'PROTOCOL_V2.md'

GUIDES: Final = (DOCUMENTS / 'README.md', DOCUMENTS / 'AGENTS.md')

EXAMPLES: Final = DOCUMENTS / 'examples'

# What only the arena has
ARENA_PLANES: Final = ('arena.', 'clock.', 'room.', 'match.')

ARENA_TOPICS: Final = frozenset({'session.countdown'})

HEADING: Final = re.compile(r'^#{1,6} ', re.MULTILINE)

NAME: Final = re.compile(r'`([a-z]+\.[a-z]+)`')

# A link to somewhere else than the web, or than the page itself
LINK: Final = re.compile(r'\]\((?!https?://|#)([^)#]+)[^)]*\)')

# The planes of the topics and of the commands, and a name of theirs
# wherever it is written, a block of code included
PLANES: Final = (
    'session', 'source', 'attempt', 'sessions', 'solves', 'stats',
    'graph', 'cfop', 'doctor', 'dailies', 'ghosts', 'trainings',
    'daemon', 'cube', 'arena', 'clock', 'room', 'match',
)

MENTION: Final = re.compile(
    rf'(?<![\w./-])((?:{ "|".join(PLANES) })\.[a-z]+)(?![\w/(])',
)

# The parts of the contract describing the events
EVENTS: Final = (
    '### `cube.*` — what the hardware produces',
    '### `session.*` — what the server decides',
    '### `daemon.*` — the daemon itself',
    '### `room.*` and `match.*` — the arena',
)

# Spelled like a message, and none
FILES: Final = frozenset({'daemon.json'})


def section(title: str) -> str:
    """
    Read a part of the contract, its own parts left out.

    Args:
        title: Its heading, as it is written.

    Returns:
        The text up to the next heading, whatever its level.

    Raises:
        AssertionError: There is no such part.

    """
    _, found, rest = CONTRACT.read_text('utf-8').partition(f'\n{ title }\n')
    if not found:
        msg = f'No { title !r} in the contract'
        raise AssertionError(msg)

    return HEADING.split(rest, maxsplit=1)[0]


def rows(text: str) -> list[list[str]]:
    """
    Read the tables of a text.

    Args:
        text: The text.

    Returns:
        The cells of each line, the headings included.

    """
    return [
        [cell.strip() for cell in line.strip('|').split('|')]
        for line in text.splitlines() if line.startswith('|')
    ]


def names(title: str) -> set[str]:
    """
    Read the messages a part of the contract describes.

    Args:
        title: Its heading.

    Returns:
        The names in the first column of its tables.

    """
    return {
        name for row in rows(section(title))
        for name in NAME.findall(row[0])
    }


@unittest.skipUnless(DOCUMENTS.is_dir(), 'Installed without its documents')
class TestContract(unittest.TestCase):
    """The names of the contract are the ones of the daemon."""

    def test_commands(self) -> None:
        """Every command is described, and exists."""
        described = set().union(*(names(title) for title in (
            '### Sessions', '### Queries', '### Writings',
            '### Conversions', '### The daemon',
        )))

        # The commands are bound when the daemon is built, which opens
        # nothing before it starts
        daemon = Daemon(Mock())
        self.addCleanup(daemon.worker.shutdown)
        self.assertEqual(described, {*daemon.commands, *QUERIES})

    def test_arena_commands(self) -> None:
        """Every command of an arena is described, and exists."""
        arena = Arena()
        self.addCleanup(arena.worker.shutdown)
        # Refused on purpose, or shared with the daemon
        self.assertEqual(
            names('### The arena'),
            {name for name in arena.commands if name.startswith('room.')},
        )
        self.assertLessEqual(
            {name for name in arena.commands if not name.startswith('room.')},
            names('### Sessions'),
        )
        self.assertEqual(names('#### Telling the time'), {TELL_TOPIC})

    def test_arena_topics(self) -> None:
        """Every event of an arena is described, and the states marked."""
        table = rows(section('### `room.*` and `match.*` — the arena'))
        described = {
            name for row in table for name in NAME.findall(row[0])
        }
        self.assertEqual(described, {
            CLOCK_TOPIC, COUNTDOWN_TOPIC, MATCH_RESULT_TOPIC,
            MATCH_RULING_TOPIC,
            *ROOM_STICKY_TOPICS,
        })
        self.assertEqual(
            {
                name for row in table if row[1] == '●'
                for name in NAME.findall(row[0])
            },
            ROOM_STICKY_TOPICS,
        )

    def test_errors(self) -> None:
        """Every error code is described, and exists."""
        described = {
            code for row in rows(section('### Errors'))
            for code in re.findall(r'`([a-z_]+)`', row[0])
        }
        self.assertEqual(
            described - {'code'},
            {str(code) for code in ErrorCode},
        )

    def test_close_codes(self) -> None:
        """Every reason to close is described, and exists."""
        described = {
            int(code) for code in re.findall(
                r'^\| `(4\d{3})` \|', section('## Losing someone'),
                re.MULTILINE,
            )
        }
        self.assertEqual(
            described,
            {int(code) for code in CloseCode},
        )

    def test_cube_topics(self) -> None:
        """What a source may send is described, and taken."""
        self.assertEqual(
            names('### `cube.*` — what the hardware produces'), CUBE_TOPICS,
        )

    def test_sticky_topics(self) -> None:
        """The topics marked are the ones a snapshot carries."""
        marked = {
            name for title in (
                '### `cube.*` — what the hardware produces',
                '### `session.*` — what the server decides',
            )
            for row in rows(section(title)) if row[1] == '●'
            for name in NAME.findall(row[0])
        }
        self.assertEqual(marked, STICKY_TOPICS)

    def test_prefixes(self) -> None:
        """No topic is the prefix of another, the arena included."""
        topics = set().union(*(names(title) for title in EVENTS))
        self.assertEqual(
            [
                (topic, other) for topic in topics for other in topics
                if topic != other and other.startswith(topic)
            ],
            [],
        )

    def test_arena_names(self) -> None:
        """What the arena adds is on its own planes, one name aside."""
        described = set().union(*(names(title) for title in (
            '### The arena', '#### Telling the time',
            '### `room.*` and `match.*` — the arena',
        )))
        self.assertEqual(
            {
                name for name in described
                if not name.startswith(ARENA_PLANES)
            },
            ARENA_TOPICS,
        )

    def test_reasons(self) -> None:
        """What the engine finds is what the arena refuses, or suspects."""
        table = rows(section('### Verdicts'))
        for verdict, reasons in (
                ('refused', IMPOSSIBLE), ('suspect', {*Reason} - IMPOSSIBLE),
        ):
            with self.subTest(verdict):
                self.assertEqual(
                    {
                        row[0].strip('`') for row in table
                        if row[1] == f'`{ verdict }`'
                    },
                    {str(reason) for reason in reasons},
                )


@unittest.skipUnless(DOCUMENTS.is_dir(), 'Installed without its documents')
class TestGuides(unittest.TestCase):
    """The pages around the contract say nothing it does not."""

    def test_names(self) -> None:
        """A message named somewhere is described in the contract."""
        described = {
            name for row in rows(CONTRACT.read_text('utf-8'))
            for name in NAME.findall(row[0])
            if not name.startswith(ARENA_PLANES)
        } - ARENA_TOPICS
        pages = (*GUIDES, *sorted(EXAMPLES.glob('*.py')))

        for page in pages:
            with self.subTest(page=page.name):
                named = set(MENTION.findall(page.read_text('utf-8')))
                self.assertTrue(named)
                self.assertLessEqual(named - FILES, described)

    def test_links(self) -> None:
        """A link inside the repository leads to a file."""
        for page in (CONTRACT, *GUIDES):
            for link in LINK.findall(page.read_text('utf-8')):
                with self.subTest(page=page.name, link=link):
                    self.assertTrue((page.parent / link).exists())

    def test_agents_alone(self) -> None:
        """The page of the agents is copied elsewhere: no local link."""
        text = (DOCUMENTS / 'AGENTS.md').read_text('utf-8')
        self.assertEqual(LINK.findall(text), [])


@unittest.skipUnless(DOCUMENTS.is_dir(), 'Installed without its documents')
class TestExamples(ProcessTestCase):
    """The examples work, against a real daemon."""

    def example(self, name: str, *arguments: str) -> PseudoTerminal:
        """
        Run an example the way a contributor does.

        Python is isolated: what is next to the example, or in the
        environment, is out of its reach.

        Returns:
            Its terminal.

        """
        terminal = PseudoTerminal(
            list(arguments), self.home,
            program=('-I', str(EXAMPLES / name)),
        )
        self.addCleanup(terminal.close)

        return terminal

    def solve(self, *arguments: str) -> PseudoTerminal:
        """
        Go through a solve, up to its time.

        Returns:
            The terminal.

        """
        terminal = self.example('pilot.py', *arguments)
        terminal.wait('Scramble: ')
        for prompt in ('then press Enter', 'to start', 'to stop'):
            terminal.wait(prompt)
            terminal.press('\n')
        terminal.wait('Time: ')

        return terminal

    @property
    def files(self) -> list[Path]:
        """Files of solves written."""
        return [
            path for path in (self.home / 'solves').rglob('*')
            if path.is_file()
        ]

    def test_alone(self) -> None:
        """An example is read alone, and copied alone."""
        for path in EXAMPLES.glob('*.py'):
            with self.subTest(example=path.name):
                self.assertNotIn('import term_timer', path.read_text('utf-8'))
                self.assertNotIn('from term_timer', path.read_text('utf-8'))

    def test_free_play(self) -> None:
        """A free play goes to its end, and leaves no file."""
        self.command('daemon', 'start')
        terminal = self.solve()
        terminal.wait('End of the session, completed')
        self.assertEqual(terminal.leave(), 0, terminal.text)
        self.assertEqual(self.files, [])

    def test_save_then_ask(self) -> None:
        """A solve kept is written, and counts in the figures."""
        self.command('daemon', 'start')
        terminal = self.example('ask.py')
        terminal.wait('No solve')
        self.assertEqual(terminal.leave(), 0)

        terminal = self.solve('--save')
        terminal.wait('save, dnf, plus_two, discard, retry? [save]')
        terminal.press('dnf\n')
        terminal.wait('End of the session, completed')
        self.assertEqual(terminal.leave(), 0, terminal.text)
        self.assertEqual(
            [path.name for path in self.files], ['3x3x3-example.json'],
        )

        terminal = self.example('ask.py', 'example')
        terminal.wait('Solves    : 1, 1 DNF')
        terminal.wait('Mean      : DNF')
        terminal.wait('Best three: not enough solves')
        self.assertEqual(terminal.leave(), 0, terminal.text)

    def test_refused(self) -> None:
        """What the daemon refuses is said."""
        self.command('daemon', 'start')
        terminal = self.example('ask.py', '../elsewhere')
        terminal.wait('bad_request: ')
        self.assertEqual(terminal.leave(), 1)

    def test_no_daemon(self) -> None:
        """Without a daemon, who needs one says how to start it."""
        for name in ('ask.py', 'pilot.py'):
            with self.subTest(example=name):
                terminal = self.example(name)
                terminal.wait('term-timer daemon start')
                self.assertEqual(terminal.leave(), 1)

    def test_interrupted(self) -> None:
        """A pilot leaving on purpose closes its session."""
        self.command('daemon', 'start')
        terminal = self.example('pilot.py')
        terminal.wait('then press Enter')
        terminal.press(CTRL_C)
        terminal.wait('End of the session, closed')
        self.assertEqual(terminal.leave(), 0, terminal.text)

    def test_observe(self) -> None:
        """An observer waits, sees a solve, and survives the daemon."""
        observer = self.example('observe.py')
        observer.wait('Waiting for the daemon')
        self.command('daemon', 'start')
        observer.wait('Connected')

        self.solve().wait('End of the session')
        observer.wait('solve: solving')
        observer.wait('solve #1 of example: ')
        observer.wait('end of the session, completed')

        self.kill_daemon()
        observer.wait('The daemon is gone')
        self.command('daemon', 'start')
        observer.wait('Connected', count=2)

        observer.press(CTRL_C)
        self.assertEqual(observer.leave(), 0, observer.text)
        self.assertNotIn('Traceback', observer.text)

    def test_observe_late(self) -> None:
        """An observer arriving late is told how things stand."""
        self.command('daemon', 'start')
        pilot = self.example('pilot.py')
        pilot.wait('then press Enter')
        observer = self.example('observe.py')
        observer.wait('solve: scrambling')
