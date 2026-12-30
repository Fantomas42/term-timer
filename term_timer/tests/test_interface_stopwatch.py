"""Tests for the stopwatch interface rendering."""
import asyncio
import io
import time
import unittest
from unittest.mock import patch

import term_timer.interface.stopwatch as stopwatch_mod
from term_timer.client.screen import SolveScreen
from term_timer.constants import SECOND
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.running import Step
from term_timer.interface.stopwatch import StopWatch

# Seconds between two frames, stretched so that a test sees a wait
SLOW_REFRESH = 0.5


class LoneStopWatch(StopWatch):
    """A stopwatch without the rest of the screen."""

    attempt = 'Solve #1'
    clear_line = staticmethod(SolveScreen.clear_line)
    hidden_cursor = staticmethod(SolveScreen.hidden_cursor)


class TestFrames(unittest.TestCase):
    """The time runs without drawing its frame again."""

    def setUp(self) -> None:
        """Run a stopwatch, its sounds being heard."""
        self.watch = LoneStopWatch()
        self.watch.step_width = 5
        sounds = patch('term_timer.interface.stopwatch.SOUND_PLAYER')
        self.sounds = sounds.start()
        self.addCleanup(sounds.stop)

    def run_time(self, *frames: tuple[float, str]) -> list[str]:
        """
        Draw frames in a terminal, telling which ones draw the whole.

        Returns:
            What was called, in order.

        """
        calls: list[str] = []
        with patch('term_timer.interface.stopwatch.SCREEN') as screen:
            screen.live.side_effect = lambda *_: calls.append('live')
            screen.tick.side_effect = lambda *_: calls.append('tick')
            for seconds, style in frames:
                self.watch.print_timer(int(seconds * SECOND), style)

        return calls

    def test_ticks(self) -> None:
        """Only a colour or a step draws the frame again."""
        self.assertEqual(
            self.run_time(
                (4, 'timer_base'), (4.5, 'timer_base'), (5.1, 'timer_05'),
                (5.2, 'timer_05'),
            ),
            ['live', 'tick', 'live', 'tick'],
        )
        self.watch.add_step(Step('Cross', 5 * SECOND, 5 * SECOND, 7))
        self.assertEqual(
            self.run_time((5.3, 'timer_05'), (5.4, 'timer_05')),
            ['live', 'tick'],
        )

    def test_sounds(self) -> None:
        """A step sounds against its ghost, the last one by itself."""
        for ghost, sound in (
                (None, self.sounds.solve_step),
                (SECOND, self.sounds.solve_step_ahead),
                (SECOND - 1, self.sounds.solve_step_behind),
        ):
            self.watch.add_step(Step('Cross', SECOND, SECOND, 7, ghost))
            sound.assert_called_once_with()
        self.sounds.reset_mock()
        self.watch.add_step(Step('PLL', SECOND, SECOND, 7), last=True)
        self.assertEqual(self.sounds.mock_calls, [])

    def test_nothing_drawn(self) -> None:
        """Without a session, a file gets the steps and no time."""
        output = io.StringIO()
        with patch('sys.stdout', output):
            self.watch.print_timer(SECOND, 'timer_base')
            self.watch.print_stopped(2 * SECOND)
            self.assertEqual(output.getvalue(), '')
            self.watch.add_step(Step('Cross', SECOND, SECOND, 7))
            self.watch.print_stopped(SECOND)
        self.assertIn('Cross  00:01.000', output.getvalue())
        self.assertIsNone(SCREEN.block)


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
        watch = LoneStopWatch()
        self.addCleanup(SCREEN.live, None)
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

    def test_metronome(self) -> None:
        """A beat sounds each time its interval goes by, only if asked."""
        for metronome, beats in ((0.0, 0), (2.0, 1)):
            watch = LoneStopWatch()
            self.addCleanup(SCREEN.live, None)
            watch.metronome = metronome
            # Two seconds and a half are gone already
            watch.start_time = time.perf_counter_ns() - 5 * SECOND // 2

            async def one_frame(watch: LoneStopWatch = watch) -> None:
                running = asyncio.ensure_future(watch.stopwatch())
                await asyncio.sleep(0)
                watch.solve_completed_event.set()
                await running

            with (
                    self.subTest(metronome=metronome),
                    patch('sys.stdout', io.StringIO()),
                    patch.object(stopwatch_mod, 'SOUND_PLAYER') as player,
            ):
                asyncio.run(one_frame())
                self.assertEqual(player.metronome_tick.call_count, beats)
