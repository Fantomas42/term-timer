"""
Tests for ``battle``, with real processes in a terminal.

A host, their cube and a bot go through an arena of their own, which the
host started and which leaves with them.
"""
import json
import os
import re
import signal
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import time
import unittest
from contextlib import suppress
from pathlib import Path
from typing import Any
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.transform.invert import invert_moves

from term_timer.protocol.invitation import LINK_RE
from term_timer.tests.cube import CubeFile
from term_timer.tests.relay import Relay
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import ProcessTestCase

READY: Final = 'any key Ready'

SCRAMBLE_RE: Final = re.compile(r'Scramble\s+(.*?)Applied', re.DOTALL)

MOVE_RE: Final = re.compile(r"\b[URFDLB]2?'?(?=\s|$)")


# What the command line of an arena, or of a bot, holds
ARENA: Final = b'term_timer.arena'

HOSTING: Final = (
    'host', '-i', '3', '--pause', '5', '--address', '127.0.0.1',
    '--name', 'Ann',
)


class BattleTestCase(ProcessTestCase):
    """Players whose cubes are turned by the test."""

    def battle(self, name: str, *arguments: str) -> PseudoTerminal:
        """
        Battle in a terminal, with a cube of one's own.

        Args:
            name: Whose cube it is.
            arguments: What follows the command.

        Returns:
            The terminal.

        """
        home = self.home / name
        home.mkdir()
        cube = CubeFile(home)
        self.cubes[name] = cube

        return self.open_terminal(
            'battle', *arguments, '-o', 'UF', '-b', 'auto',
            program=cube.program,
        )

    def setUp(self) -> None:
        """Start without a cube, and leave no arena behind."""
        super().setUp()
        self.cubes: dict[str, CubeFile] = {}
        self.link = ''
        self.addCleanup(self.kill_arenas)

    @property
    def programs(self) -> list[int]:
        """Processes of the arenas and of the bots of this home."""
        if not Path('/proc').is_dir():
            return self.complaining

        found = []
        for path in Path('/proc').glob('[0-9]*'):
            try:
                command = (path / 'cmdline').read_bytes()
                variables = (path / 'environ').read_bytes()
                state = (path / 'stat').read_text('utf-8').rpartition(')')[2]
            except OSError:
                continue
            if (
                    ARENA in command
                    and f'TERM_TIMER_HOME={ self.home }\0'.encode() in variables
                    and state.split()[0] != 'Z'
            ):
                found.append(int(path.name))

        return found

    @property
    def complaining(self) -> list[int]:
        """The same ones without ``/proc``: they hold their log open."""
        logs = [str(path) for path in self.home.glob('logs/arena-*.log')]
        if not logs:
            return []

        listing = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            ['lsof', '-t', *logs],  # ruff: ignore[start-process-with-partial-path]
            capture_output=True, text=True, check=False,
        )

        return [int(number) for number in listing.stdout.split()]

    def kill_arenas(self) -> None:
        """Kill what a failed test left."""
        for number in self.programs:
            with suppress(ProcessLookupError):
                os.kill(number, signal.SIGKILL)

    def assert_alone(self) -> None:
        """Check that neither an arena nor a bot is left."""
        deadline = time.monotonic() + 5
        while self.programs and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.programs, [])

    @staticmethod
    def scramble(terminal: PseudoTerminal, title: str) -> str:
        """
        Read the scramble of a match.

        Returns:
            Its moves.

        """
        terminal.wait(f'{ title }   scrambling')
        screen = terminal.wait('Apply the scramble')
        found = SCRAMBLE_RE.search(
            screen[screen.rindex(f'{ title }   scrambling'):],
        )

        return ' '.join(MOVE_RE.findall(found[1])) if found else ''

    @staticmethod
    def solution(scramble: str) -> str:
        """
        Undo a scramble.

        Returns:
            The moves.

        """
        return str(parse_moves(scramble).transform(invert_moves))

    @staticmethod
    def press(terminal: PseudoTerminal, offered: str, key: str) -> None:
        """Press a key once it is offered, no key being taken too early."""
        terminal.wait(offered)
        time.sleep(0.1)
        terminal.press(key)

    @property
    def solves(self) -> list[dict[str, Any]]:
        """The solves of battles written in this home."""
        path = self.home / 'solves' / 'battle' / '3x3x3.json'
        if not path.exists():
            return []

        return list(json.loads(path.read_text('utf-8')))

    def assert_left(self, terminal: PseudoTerminal, code: int = 0) -> None:
        """Check that a command ends by itself, its terminal given back."""
        self.assertEqual(terminal.leave(), code, terminal.text)
        self.assertTrue(terminal.clean)

    def pair(
            self, matches: int = 1, *, relayed: bool = False,
    ) -> tuple[PseudoTerminal, PseudoTerminal]:
        """
        Bring a guest to the room of a host, without its link.

        Args:
            matches: How many the battle has.
            relayed: Whether the guest is behind ``self.relay``.

        Returns:
            Their terminals.

        """
        host = self.battle('Ann', *HOSTING, '--matches', str(matches))
        host.wait(READY)
        found = LINK_RE.search(host.text)
        if found is None:
            self.fail(host.text)
        self.link = found[0]
        port = int(found['port'])
        if relayed:
            self.relay = self.enterContext(Relay(port))
            port = self.relay.port
        # The key of the host is not the one of the guest
        (self.home / 'identity.pem').rename(self.home / 'host.pem')
        guest = self.battle(
            'Bob', 'join', f'127.0.0.1:{ port }',
            found['room'].lower(), '--name', 'Bob',
        )
        guest.wait('(y/N)')
        for part in range(0, 32, 4):
            self.assertIn(found['print'][part:part + 4], guest.text)
        self.assertNotIn('Bob', host.text)
        guest.press('y\n')
        guest.wait(READY)
        host.wait('Bob')

        return host, guest


class TestBattle(BattleTestCase):
    """What a battle is when nothing is lost."""

    def test_against_a_bot(self) -> None:
        """Matches follow each other, a false start included."""
        host = self.battle(
            'Ann', *HOSTING, '--matches', '2', '--bot-times', '2',
        )
        host.wait(' 2 bot')
        self.assertIn('Ann you, host', host.text)
        self.press(host, READY, ' ')

        moves = self.scramble(host, 'Match 1/2')
        self.cubes['Ann'].turn(moves)
        host.wait('look, do not turn')
        self.cubes['Ann'].turn('U')
        host.wait('You turned before the GO')
        host.wait('Turn back to the scramble')
        self.cubes['Ann'].turn("U'")
        host.wait('Go Go Go:')
        self.assertIn('x Stop, the cube is solved', host.wait('Last step'))
        self.cubes['Ann'].turn(self.solution(moves), 50)
        host.wait('Next match in')
        self.press(host, 'n Hold the next match', 'n')
        host.wait('You hold the next match')
        self.press(host, 'n Go on with the next match', 'n')

        moves = self.scramble(host, 'Match 2/2')
        self.cubes['Ann'].turn(moves)
        host.wait('Go Go Go:', count=1)
        self.cubes['Ann'].turn(self.solution(moves), 50)
        host.wait('on average')
        screen = host.wait('Press any key for a return match.')
        # The bot is known as one. The cube of Ann, turned by a program,
        # is seen as such: the host has something to judge
        self.assertEqual(screen.count('verified'), 2, screen)
        self.assertEqual(screen.count('▲ suspect: too regular'), 2, screen)
        host.wait('Match 1, Ann,')
        self.press(host, 'a Accept', 'a')
        host.wait(' of Ann in match 1.')
        self.press(host, 'Match 2, Ann,', 'r')
        host.wait('The host refused the')
        # Two matches: a single DNF is one for the battle
        host.wait('DNF', count=2)

        self.press(host, 'any key Ready', 'q')
        self.assert_left(host)
        self.assert_alone()
        key = self.home / 'identity.pem'
        self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
        # What was refused in the battle is a solve like any other here
        self.assertIn('2 solves saved', host.text)
        self.assertEqual(
            [solve.get('flag', '') for solve in self.solves], ['', ''],
        )
        self.assertEqual(
            [*(self.home / 'solves').rglob('*.json')],
            [self.home / 'solves' / 'battle' / '3x3x3.json'],
        )

    def test_two_players(self) -> None:
        """Two humans play, one stopping by hand, then the host leaves."""
        host, guest = self.pair()
        self.press(guest, READY, ' ')
        guest.wait('It starts by itself')
        self.press(host, READY, ' ')

        moves = self.scramble(host, 'Match 1/1')
        self.assertEqual(self.scramble(guest, 'Match 1/1'), moves)
        self.cubes['Ann'].turn(moves)
        host.wait('Waiting for Bob')
        host.wait('left to scramble')
        self.cubes['Bob'].turn(moves)
        for terminal in (host, guest):
            terminal.wait('Go Go Go:')
        self.cubes['Ann'].turn(self.solution(moves), 20)
        host.wait('You are the first')
        self.cubes['Bob'].turn('R')
        self.press(guest, 'x Stop', 'x')
        self.assertIn('WIN', host.wait('return match'))
        self.assertIn('stopped by hand', guest.wait('return match'))
        self.assertNotIn('a Accept', guest.text)

        host.press('q')
        self.assert_left(host)
        guest.wait('you, host')
        self.press(guest, READY, 'q')
        self.assert_left(guest)
        # Both live in this home: one solved, the other stopped
        self.assertCountEqual(
            [solve.get('flag', '') for solve in self.solves], ['', 'DNF'],
        )

    def test_ready_at_once(self) -> None:
        """However fast the host is, no bot is left behind."""
        host = self.battle(
            'Ann', *HOSTING, '--matches', '1', '--bots', '7',
        )
        self.press(host, READY, ' ')
        self.cubes['Ann'].turn(self.scramble(host, 'Match 1/1'))
        self.assertEqual(host.wait('Go Go Go:', count=1).count(' bot '), 7)

    def test_watched(self) -> None:
        """Someone watches, coming in the middle, and nothing is kept."""
        host = self.battle(
            'Ann', *HOSTING, '--matches', '2', '--bot-times', '3',
            '--free-play',
        )
        host.wait(' 3 bot')
        found = LINK_RE.search(host.text)
        if found is None:
            self.fail(host.text)
        self.press(host, READY, ' ')
        moves = self.scramble(host, 'Match 1/2')
        self.cubes['Ann'].turn(moves)
        host.wait('Go Go Go:')

        # The key of this machine is the one of Ann, whose seat is safe
        eve = self.open_terminal(
            'battle', 'watch', found[0], '--name', 'Eve',
        )
        eve.wait('You watch room')
        screen = eve.wait('● solved ')
        self.assertIn('Go Go Go:', screen)
        self.assertIn('watching', screen)
        self.assertNotIn('no cube', screen)
        self.cubes['Ann'].turn(self.solution(moves), 20)
        eve.wait('Next match in')

        moves = self.scramble(host, 'Match 2/2')
        eve.wait('Match 2/2   scrambling')
        self.cubes['Ann'].turn(moves)
        eve.wait('GO in')
        eve.wait('Go Go Go:', count=1)
        self.cubes['Ann'].turn(self.solution(moves), 20)
        eve.wait('  M2 ')
        host.wait('Eve')

        self.press(eve, 'q Leave', 'q')
        self.assert_left(eve)
        self.press(host, READY, 'q')
        self.assert_left(host)
        self.assert_alone()
        self.assertEqual(self.solves, [])
        self.assertNotIn('saved', host.text)

    def test_false_start_of_another(self) -> None:
        """The GO is put off for everyone, who is told of whom."""
        host, guest = self.pair()
        self.press(guest, READY, ' ')
        self.press(host, READY, ' ')
        moves = self.scramble(host, 'Match 1/1')
        for name in ('Ann', 'Bob'):
            self.cubes[name].turn(moves)
        for terminal in (host, guest):
            terminal.wait('look, do not turn')

        self.cubes['Bob'].turn('U')
        guest.wait('You turned before the GO')
        host.wait('Bob turned before the GO: it is put off.')
        host.wait('waiting for Bob')
        self.assertNotIn('Go Go Go:', host.text)
        self.cubes['Bob'].turn("U'")
        for terminal in (host, guest):
            terminal.wait('Go Go Go:')

        host.press(CTRL_C)
        host.leave()
        self.assertTrue(host.clean)
        guest.press(CTRL_C)
        guest.leave()
        self.assertTrue(guest.clean)

    def test_removed(self) -> None:
        """The host removes a guest, whose command ends."""
        host, guest = self.pair()
        self.press(host, 'k Remove a player', 'k')
        self.press(host, '1 Remove', '1')
        guest.wait('The host removed you from')
        self.assert_left(guest)
        host.press('q')
        self.assert_left(host)
        self.assert_alone()


class TestReturns(BattleTestCase):
    """Nobody loses the battle for having been lost."""

    def test_connection_cut(self) -> None:
        """A guest comes back alone, before the GO and after it."""
        host, guest = self.pair(2, relayed=True)
        self.relay.cut()
        guest.wait('The connection is lost.')
        guest.wait('Coming back to')
        guest.wait('You are back in')
        self.press(guest, READY, ' ')
        guest.wait('It starts by itself')
        self.press(host, READY, ' ')

        moves = self.scramble(host, 'Match 1/2').split()
        self.scramble(guest, 'Match 1/2')
        self.cubes['Ann'].turn(' '.join(moves))
        self.cubes['Bob'].turn(' '.join(moves[:5]))
        # Not how many: opposite faces in a row are not counted as they come
        host.wait('Bob     ━')
        self.relay.cut()
        guest.wait('You are back in', count=2)
        self.cubes['Bob'].turn(' '.join(moves[5:]))
        for terminal in (host, guest):
            terminal.wait('Go Go Go:')

        self.relay.cut()
        guest.wait('You are back in', count=3)
        guest.wait('DNF, link lost')
        self.cubes['Ann'].turn(self.solution(' '.join(moves)), 20)
        for terminal in (host, guest):
            terminal.wait('Match 2/2   scrambling')

        moves = self.scramble(host, 'Match 2/2').split()
        self.cubes['Ann'].turn(' '.join(moves))
        self.cubes['Bob'].turn(self.scramble(guest, 'Match 2/2'))
        for terminal in (host, guest):
            terminal.wait('Go Go Go:', count=1)
        for name in ('Ann', 'Bob'):
            self.cubes[name].turn(self.solution(' '.join(moves)), 20)
        for terminal in (host, guest):
            terminal.wait('Press any key for a return match.')

        for terminal in (host, guest):
            self.press(terminal, READY, 'q')
            self.assert_left(terminal)

    def test_guest_killed(self) -> None:
        """The seat of a guest is theirs, whatever process they are."""
        host, guest = self.pair()
        self.press(guest, READY, ' ')
        self.press(host, READY, ' ')
        self.scramble(host, 'Match 1/1')
        guest.kill()
        host.wait('Bob     ✕ away')

        guest = self.battle('Bob again', 'join', self.link, '--name', 'Bob')
        guest.wait('You took your seat in')
        moves = self.scramble(guest, 'Match 1/1')
        for name in ('Ann', 'Bob again'):
            self.cubes[name].turn(moves)
        for terminal in (host, guest):
            terminal.wait('Go Go Go:')
        self.cubes['Bob again'].turn(self.solution(moves), 20)
        self.cubes['Ann'].turn(self.solution(moves), 80)
        guest.wait('WIN')
        host.wait('LOSS')
        # Written during the battle, without waiting for its end
        deadline = time.monotonic() + 10
        while len(self.solves) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(
            [solve.get('flag', '') for solve in self.solves], ['', ''],
        )

    def test_host_killed(self) -> None:
        """The battle goes on without its host, who is still the host."""
        host, guest = self.pair()
        host.kill()
        guest.wait('away')

        (self.home / 'identity.pem').rename(self.home / 'guest.pem')
        (self.home / 'host.pem').rename(self.home / 'identity.pem')
        host = self.battle('Ann again', 'join', self.link, '--name', 'Ann')
        host.wait('Ann you, host')
        self.press(host, 'k Remove a player', 'q')
        self.assert_left(host)
        guest.wait('Bob you, host')

    def test_leave_meanwhile(self) -> None:
        """A player does not have to wait for a network that is gone."""
        _, guest = self.pair(relayed=True)
        self.relay.silence()
        self.relay.cut()
        guest.wait('Coming back to')
        self.press(guest, 'q Leave', 'q')
        self.assert_left(guest)


class TestAccidents(BattleTestCase):
    """What a battle is when something is missing."""

    def test_arena_killed(self) -> None:
        """An arena that dies ends the command, and says so."""
        host = self.battle('Ann', *HOSTING)
        host.wait(READY)
        self.kill_arenas()
        host.wait('The arena is gone.')
        self.assert_left(host, 1)

    def test_cube_lost(self) -> None:
        """A cube lost in the room is looked for again."""
        host = self.battle('Ann', *HOSTING, '--bot-times', '30')
        host.wait(READY)
        self.cubes['Ann'].lose()
        host.wait('The cube is gone.')
        self.press(host, 'any key Look for the cube', ' ')
        self.press(host, READY, ' ')
        self.scramble(host, 'Match 1/5')
        host.press(CTRL_C)
        host.leave()
        self.assertTrue(host.clean)
        self.assert_alone()

    def test_cube_lost_in_a_match(self) -> None:
        """Before the GO a cube is waited for, after it the match is lost."""
        host = self.battle(
            'Ann', *HOSTING, '--matches', '2', '--bot-times', '2',
        )
        host.wait(' 2 bot')
        self.press(host, READY, ' ')
        moves = self.scramble(host, 'Match 1/2')
        self.cubes['Ann'].turn(moves)
        host.wait('look, do not turn')
        self.cubes['Ann'].lose()
        host.wait('The cube is gone.')
        self.press(host, 'any key Look for the cube', ' ')
        host.wait('Fake v1 connected', count=2)
        # Another cube, for what is known of it: solved
        self.cubes['Ann'].turn(self.scramble(host, 'Match 1/2'))
        host.wait('Go Go Go:')

        self.cubes['Ann'].lose()
        host.wait('The cube is gone.', count=2)
        self.press(host, 'any key Look for the cube', ' ')
        moves = self.scramble(host, 'Match 2/2')
        self.assertIn('link lost', host.text)
        self.cubes['Ann'].turn(moves)
        host.wait('Last step')
        self.cubes['Ann'].turn(self.solution(moves), 20)
        host.wait('Press any key for a return match.')
        self.press(host, READY, 'q')
        self.assert_left(host)

    def test_refusals(self) -> None:
        """Nothing is started for who cannot play."""
        for arguments, sentence in (
                (('host', '-b', 'off'), 'on a Bluetooth cube'),
                (('join', 'nowhere', '-b', 'auto'), 'Not an invitation'),
                (
                    ('join', '127.0.0.1:1', 'K7QM', '-b', 'auto'),
                    'No arena at 127.0.0.1:1',
                ),
        ):
            with self.subTest(arguments):
                terminal = self.open_terminal('battle', *arguments)
                terminal.wait(sentence)
                self.assert_left(terminal, 1)
        self.assertEqual(self.programs, [])


if __name__ == '__main__':
    unittest.main()
