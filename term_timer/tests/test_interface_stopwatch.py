"""Tests for the stopwatch interface rendering."""
import asyncio
import io
import time
import unittest
from unittest.mock import patch

from rich.console import Console as RichConsole

import term_timer.interface.stopwatch as stopwatch_mod
from term_timer.interface.console import Console
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.stopwatch import StopWatch
from term_timer.interface.terminal import Terminal

# Seconds between two frames, stretched so that a test sees a wait
SLOW_REFRESH = 0.5


class MottoStopWatch(StopWatch, Terminal, Console):
    """Minimal StopWatch harness with terminal helpers for rendering tests."""


class TestStopWatchMotto(unittest.TestCase):
    """Tests for the motto opening the stopwatch lines."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def build() -> MottoStopWatch:
        """
        Build a stopwatch harness with a recording console.

        Returns:
            The configured harness.

        """
        watch = MottoStopWatch()
        watch.console = RichConsole(record=True, width=120)
        watch.step_width = 0
        return watch

    def running(self, watch: MottoStopWatch) -> str:
        """
        Draw the running time.

        Returns:
            Its line.

        """
        self.addCleanup(SCREEN.live, None)
        watch.print_timer(6_410_000_000, 'timer_base')
        assert SCREEN.block is not None  # ruff: ignore[assert]
        line, = SCREEN.block(current_theme(), 120)

        return str(line)

    def test_step_renders_the_default_motto(self) -> None:
        """A completed step opens with the default motto."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_step('timer_base', 6_410_000_000, 'Cross', htm=6)

        self.assertIn('Go Go Go:', watch.console.export_text())

    def test_timer_renders_the_default_motto(self) -> None:
        """The running line opens with the default motto."""
        self.assertEqual(self.running(self.build()), 'Go Go Go: 00:06.410')

    def test_step_uses_the_overridden_motto(self) -> None:
        """A completed step follows the stopwatch motto."""
        watch = self.build()
        watch.motto = 'Chrono  :'
        with patch('sys.stdout', io.StringIO()):
            watch.print_step('timer_base', 6_410_000_000, 'Cross', htm=6)

        output = watch.console.export_text()
        self.assertIn('Chrono  :', output)
        self.assertNotIn('Go Go Go:', output)

    def test_timer_uses_the_overridden_motto(self) -> None:
        """The running line follows the stopwatch motto."""
        watch = self.build()
        watch.motto = 'Chrono  :'

        self.assertEqual(self.running(watch), 'Chrono  : 00:06.410')

    def test_motto_brackets_are_not_markup(self) -> None:
        """A motto containing brackets renders literally."""
        watch = self.build()
        watch.motto = '[GO]:'
        with patch('sys.stdout', io.StringIO()):
            watch.print_step('timer_base', 6_410_000_000, 'Cross', htm=6)

        self.assertIn('[GO]:', watch.console.export_text())
        self.assertIn('[GO]:', self.running(watch))


class TestStopWatchStop(unittest.TestCase):
    """Tests for the end of the stopwatch."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    def test_stop_is_seen_without_waiting_for_the_next_frame(self) -> None:
        """A solve completed between two frames ends the stopwatch at once."""
        watch = MottoStopWatch()
        watch.console = RichConsole(record=True, width=120)
        watch.start_time = time.perf_counter_ns()
        watch.end_time = watch.start_time + 1_000_000

        async def complete_between_frames() -> float:
            running = asyncio.ensure_future(watch.stopwatch())
            await asyncio.sleep(SLOW_REFRESH / 10)
            completed = time.monotonic()
            watch.solve_completed_event.set()
            await running
            return time.monotonic() - completed

        with patch('sys.stdout', io.StringIO()), \
                patch.object(stopwatch_mod, 'REFRESH', new=SLOW_REFRESH):
            delay = asyncio.run(complete_between_frames())

        self.assertLess(delay, SLOW_REFRESH / 10)
