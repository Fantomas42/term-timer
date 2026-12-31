"""Tests for a computation of the daemon, without the process it runs in."""
import multiprocessing
import os
import tempfile
import unittest
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import MagicMock
from unittest.mock import patch

from term_timer import aggregator
from term_timer.daemon import calculator
from term_timer.daemon.calculator import ANSWER
from term_timer.daemon.calculator import BUG
from term_timer.daemon.calculator import HELPERS
from term_timer.daemon.calculator import NICENESS
from term_timer.daemon.calculator import Calculation
from term_timer.daemon.calculator import Calculator
from term_timer.daemon.calculator import compute
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.queries import Query
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

NOWHERE = Path('nowhere')


class FakeProcess:
    """A process that starts, and does what the test wants."""

    def __init__(self, sender: Connection) -> None:
        """
        Hold the pipe as a helper does, long after the process ended.

        Args:
            sender: Where the answer would go.

        """
        self.pid: int | None = None
        self.held = os.dup(sender.fileno())
        self.sentinel, self.life = os.pipe()
        self.starting = MagicMock()
        self.kill = MagicMock()
        self.join = MagicMock()

    def start(self) -> None:
        """Start, and end at once without an answer."""
        self.starting()
        os.close(self.life)

    def close(self) -> None:
        """Give everything back."""
        os.close(self.held)
        os.close(self.sentinel)


class FakeContext:
    """A way to make processes, the last one being kept."""

    def __init__(self) -> None:
        """Start without a process."""
        self.starting = MagicMock()
        self.process: FakeProcess | None = None

    @staticmethod
    def Pipe(*, duplex: bool) -> tuple[Connection, Connection]:  # ruff: ignore[non-lowercase-function-name]
        """
        Make a pipe.

        Returns:
            Its two ends.

        """
        return multiprocessing.Pipe(duplex=duplex)

    def Process(self, *, args: tuple[Any, ...], **_: object) -> FakeProcess:  # ruff: ignore[non-lowercase-function-name]
        """
        Make a process.

        Returns:
            The process.

        """
        self.process = FakeProcess(args[0])
        self.process.starting = self.starting
        return self.process


class TestCompute(unittest.TestCase):
    """What the process of a question does."""

    def setUp(self) -> None:
        """Keep the process of the tests as it is."""
        self.system = MagicMock()
        for target, value in (
                ('os', self.system),
                ('multiprocessing', self.system),
                ('replace_constants', self.system.replace_constants),
        ):
            patcher = patch.object(calculator, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        helpers = patch.object(aggregator, 'PROCESSES', 99)
        helpers.start()
        self.addCleanup(helpers.stop)

        self.receiver, self.sender = multiprocessing.Pipe(duplex=False)
        self.addCleanup(self.receiver.close)
        self.addCleanup(self.sender.close)

    def ask(self, *, sparing: bool = False) -> None:
        """Compute an answer that is known."""
        with patch.dict(QUERIES, known=lambda *_: {'total': 3}):
            compute(
                self.sender, Query('known', {}, {'TRIM': 2}), NOWHERE,
                {'TRIM': 1, 'METHOD': 'cfop'}, sparing=sparing,
            )

    def test_answer(self) -> None:
        """It answers with the settings of whoever asks."""
        self.ask()

        self.assertEqual(self.receiver.recv(), (ANSWER, '{"total":3}'))
        self.system.replace_constants.assert_called_once_with(
            {'TRIM': 2, 'METHOD': 'cfop'},
        )
        self.assertEqual(aggregator.PROCESSES, 99)

    def test_politeness(self) -> None:
        """It comes last, and leaves with its helpers."""
        self.ask(sparing=True)

        self.system.setpgid.assert_called_once_with(0, 0)
        self.system.nice.assert_called_once_with(NICENESS)
        self.assertEqual(aggregator.PROCESSES, HELPERS)

    def test_other_systems(self) -> None:
        """A system without groups of processes answers as well."""
        del self.system.setpgid
        self.ask()

        self.system.nice.assert_not_called()
        self.assertEqual(self.receiver.recv()[0], ANSWER)

    def test_nobody_listens(self) -> None:
        """Whoever asked can be gone, it is no error."""
        self.receiver.close()
        self.ask()

    def test_bug(self) -> None:
        """A bug comes back with its trace."""
        def fail(*_: object) -> None:
            msg = 'boom'
            raise ValueError(msg)

        with patch.dict(QUERIES, broken=fail):
            compute(
                self.sender, Query('broken', {}, {}), NOWHERE, {},
                sparing=False,
            )

        code, text = self.receiver.recv()
        self.assertEqual(code, BUG)
        self.assertIn('ValueError: boom', text)


class TestCalculation(unittest.TestCase):
    """A question given to a process."""

    def setUp(self) -> None:
        """Prepare a question."""
        self.context = FakeContext()
        self.calculation = Calculation(
            cast('Any', self.context), Query('known', {}, {}), NOWHERE,
            sparing=False,
        )

    def fail_to_run(self) -> ProtocolError:
        """
        Run the question, that has no answer.

        Returns:
            Why it has none.

        """
        with self.assertRaises(ProtocolError) as refusal:
            self.calculation.run()
        if self.context.process is not None:
            self.context.process.close()

        return refusal.exception

    def test_given_up_before(self) -> None:
        """Given up before its turn, it starts no process."""
        self.calculation.give_up()

        self.assertEqual(self.fail_to_run().code, ErrorCode.INTERNAL)
        self.assertIsNone(self.context.process)

    def test_given_up_as_it_starts(self) -> None:
        """Given up while starting, its process does not go on."""
        self.context.starting.side_effect = self.calculation.give_up
        with patch.object(
                self.calculation, 'kill', wraps=self.calculation.kill,
        ) as kill, self.assertNoLogs(calculator.logger):
            self.fail_to_run()

        # By whoever gave up, too early, then as it started, then at its end
        self.assertEqual(kill.call_count, 3)

    def test_died(self) -> None:
        """Dead without a word, its helpers holding the pipe, it is told."""
        with self.assertLogs(calculator.logger, 'ERROR'):
            error = self.fail_to_run()

        self.assertEqual(error.code, ErrorCode.INTERNAL)
        self.assertEqual(str(error), 'The computation died')
        self.assertIsNone(self.calculation.process)

    @unittest.skipUnless(hasattr(os, 'killpg'), 'needs groups of processes')
    def test_killed_once_over(self) -> None:
        """A group already over is refused by macOS, and is no error."""
        process = MagicMock(pid=12)
        self.calculation.process = process
        for error in (ProcessLookupError, PermissionError):
            with (
                    self.subTest(error=error),
                    patch.object(os, 'killpg', side_effect=error),
            ):
                process.kill.reset_mock()
                self.calculation.kill()
                process.kill.assert_called_once_with()

    def test_killed_without_groups(self) -> None:
        """Without groups of processes, the process alone is killed."""
        process = MagicMock(pid=12)
        self.calculation.process = process
        with patch.object(calculator, 'os', SimpleNamespace()):
            self.calculation.kill()

        process.kill.assert_called_once_with()


class TestCalculator(unittest.TestCase):
    """Whoever answers the questions."""

    def setUp(self) -> None:
        """Prepare to answer."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.calculator = Calculator(Path(directory.name))
        self.addCleanup(self.calculator.waiters.shutdown)

    def test_nothing_to_warm_up(self) -> None:
        """Without a server of processes there is nothing to load."""
        self.calculator.context = multiprocessing.get_context('spawn')
        with patch.object(self.calculator.waiters, 'submit') as submit:
            self.calculator.warm_up()

        submit.assert_not_called()

    def test_closed_while_computing(self) -> None:
        """What is under way does not outlive the daemon."""
        calculation = MagicMock()
        self.calculator.calculations.add(calculation)
        self.calculator.close()

        calculation.give_up.assert_called_once_with()
