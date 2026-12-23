"""
Statistics of solves, computed and never drawn.

What comes out is numbers: the terminal draws them in
``term_timer.interface.stats``, the web in its own pages.
"""
from datetime import date
from functools import cached_property
from itertools import starmap
from typing import TYPE_CHECKING
from typing import Any
from typing import Self
from typing import cast

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from term_timer.annotations import ListingFilters
from term_timer.config import STATS_DISTRIBUTION
from term_timer.config import STATS_GRAPH_SERIES
from term_timer.config import STATS_SESSION_SERIES
from term_timer.config import STATS_TRIM
from term_timer.constants import DNF
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import PLUS_TWO
from term_timer.constants import PUNCHCARD_LEVELS
from term_timer.constants import SECOND
from term_timer.constants import SECOND_BINS
from term_timer.constants import TREND_AT_PEAK
from term_timer.constants import TREND_DEGRADED
from term_timer.constants import TREND_MIN_TIMINGS
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.annotations import GraphReport
    from term_timer.annotations import ListedSolve
    from term_timer.annotations import ListingReport
    from term_timer.annotations import SummaryReport


# Sentinels returned by target_to_beat_best_ao alongside a positive target
# time: no next solve can set a new best, or any next solve will
TARGET_NEVER = -2
TARGET_ALWAYS = -3


class StatisticsTools:
    """
    Provides core statistical calculation tools for timed sessions.

    This class handles the fundamental calculations for time statistics
    including mean of N (mo), average of N (ao), and best results.
    """

    def __init__(self, stack_time: list[int]) -> None:
        """
        Initialize the statistics tools with a stack of times.

        Args:
            stack_time: List of time objects to analyze.

        """
        self.stack_time = stack_time
        self.stack_time_sorted = sorted(
            [s for s in self.stack_time if s],
        )

    @staticmethod
    def mo(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the mean of N (moN) for the last N times.

        A DNF time (0) in the window makes the whole moN a DNF,
        following WCA semantics.

        Args:
            limit: Number of most recent times to include.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Mean time in milliseconds, 0 if the window contains a DNF,
            or -1 if insufficient data.

        """
        if limit > len(stack_elapsed):
            return -1

        last_of = stack_elapsed[-limit:]
        if 0 in last_of:
            return 0

        return int(np.mean(last_of))

    @staticmethod
    def mb(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the mean of the N fastest times (mbN).

        DNF times (0) are the worst possible results and never rank among
        the fastest, so they are excluded before averaging; a session made
        entirely of DNFs has no valid best and is itself a DNF.

        Args:
            limit: Number of fastest times to include.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Mean of the N best times in milliseconds, 0 if every time is a
            DNF, or -1 if insufficient data.

        """
        if limit > len(stack_elapsed):
            return -1

        valid = sorted(time for time in stack_elapsed if time)
        if not valid:
            return 0

        return int(np.mean(valid[:limit]))

    @staticmethod
    def mw(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the mean of the N slowest times (mwN).

        DNF times (0) carry no real duration and are excluded before
        averaging; a session made entirely of DNFs has no valid worst and
        is itself a DNF.

        Args:
            limit: Number of slowest times to include.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Mean of the N worst times in milliseconds, 0 if every time is a
            DNF, or -1 if insufficient data.

        """
        if limit > len(stack_elapsed):
            return -1

        valid = sorted(time for time in stack_elapsed if time)
        if not valid:
            return 0

        return int(np.mean(valid[-limit:]))

    @staticmethod
    def trim_count(spec: str, limit: int) -> int:
        """
        Compute how many solves to drop from each end of a window.

        Supports three trim modes:

        - ``pN`` trims ``ceil(limit * N / 100)`` per side (percentage,
          WCA = 5)
        - ``m`` trims ``limit // 2`` per side (median)
        - a bare integer trims that many solves per side (fixed count)

        The trim steps back by one when both sides together would consume
        the whole window; a final clamp keeps at least one solve for
        degenerate configurations.

        Args:
            spec: Trim specification (``pN``, ``m`` or an integer string).
            limit: Window size.

        Returns:
            Number of solves to drop from each end of the window.

        """
        if spec.startswith('p'):
            count = int(np.ceil(limit * int(spec[1:]) / 100))
        elif spec == 'm':
            count = limit // 2
        else:
            count = int(spec)

        if 2 * count == limit:
            count = max(count - 1, 0)

        return min(count, (limit - 1) // 2)

    @staticmethod
    def normalize_trim(spec: str) -> str:
        """
        Validate and normalise a trim specification string.

        Accepts trim specs — ``pN`` (percentage), ``m`` (median) or a bare
        integer (fixed count) — and falls back to the WCA default ``p5``
        for anything unrecognised.

        Args:
            spec: Raw trim specification to validate.

        Returns:
            A valid trim specification string.

        """
        spec = spec.strip()
        if spec == 'm':
            return spec
        if spec.startswith('p') and spec[1:].isdigit():
            return spec
        if spec.isdigit():
            return spec

        return 'p5'

    @staticmethod
    def ao(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the average of N (aoN) excluding best/worst times.

        Trims the top and bottom of the window before averaging, using the
        configured trim mode (default WCA 5% per side); see ``trim_count``.

        DNF times (0) count as the worst times and are trimmed first;
        if the window contains more DNFs than the trim cap, the whole
        aoN is a DNF, following WCA semantics.

        Args:
            limit: Number of most recent times to include.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Average time in milliseconds, 0 if the window contains too
            many DNFs, or -1 if insufficient data.

        """
        if limit > len(stack_elapsed):
            return -1

        cap = StatisticsTools.trim_count(STATS_TRIM, limit)

        last_of = stack_elapsed[-limit:]

        dnfs = last_of.count(0)
        if dnfs > cap:
            return 0

        last_of = [time for time in last_of if time]
        for _ in range(cap - dnfs):
            last_of.remove(max(last_of))
        for _ in range(cap):
            last_of.remove(min(last_of))

        return int(np.mean(last_of))

    def best_mo(self, limit: int) -> int:
        """
        Find the best mean of N across all rolling windows.

        Iterates through all possible consecutive time windows to find
        the minimum mean time. Windows containing a DNF are skipped.

        Args:
            limit: Window size for calculating mean.

        Returns:
            Best mean time in milliseconds, 0 if no valid windows, or -1
            if there are fewer times than the window size.

        """
        if limit > len(self.stack_time):
            return -1

        windows = sliding_window_view(
            np.asarray(self.stack_time, dtype=np.float64),
            limit,
        )

        # A DNF (0) anywhere in a window invalidates it
        valid = ~(windows == 0).any(axis=1)
        if not valid.any():
            return 0

        return int(windows[valid].mean(axis=1).min())

    def best_ao(self, limit: int) -> int:
        """
        Find the best average of N across all rolling windows.

        Iterates through all possible consecutive time windows to find
        the minimum average time. Windows counting as DNF are skipped.

        Args:
            limit: Window size for calculating average.

        Returns:
            Best average time in milliseconds, 0 if no valid windows, or
            -1 if there are fewer times than the window size.

        """
        if limit > len(self.stack_time):
            return -1

        cap = self.trim_count(STATS_TRIM, limit)

        # DNF (0) maps to +inf so it sorts as a worst time and is trimmed
        # from the top first, mirroring the WCA semantics
        arr = np.asarray(self.stack_time, dtype=np.float64)
        arr = np.where(arr == 0, np.inf, arr)

        windows = np.sort(sliding_window_view(arr, limit), axis=1)
        trimmed = windows[:, cap:limit - cap]

        # A window with more DNFs than the trim cap keeps an inf and is
        # itself a DNF, so it is excluded from the best average
        valid = np.isfinite(trimmed).all(axis=1)
        if not valid.any():
            return 0

        return int(trimmed[valid].mean(axis=1).min())

    @staticmethod
    def bpa(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the best possible average on the next solve (BPA).

        Returns the aoN you would obtain if the next solve were perfect.
        The window is the last ``limit - 1`` real solves plus a synthetic
        perfect solve (0 ms, the best possible time), trimmed with the same
        caps as ``ao``.

        DNF times (0) count as the worst and are trimmed first; if the
        existing window already holds more DNFs than the trim cap, even a
        perfect solve cannot save it and the BPA is a DNF.

        Args:
            limit: Window size of the average being projected.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Best possible average in milliseconds, 0 if the window is a DNF,
            or -1 if there are fewer than ``limit - 1`` times.

        """
        if limit - 1 > len(stack_elapsed):
            return -1

        cap = StatisticsTools.trim_count(STATS_TRIM, limit)

        window = stack_elapsed[len(stack_elapsed) - (limit - 1):]
        if window.count(0) > cap:
            return 0

        # DNF (0) maps to +inf to sort and trim as the worst; the perfect
        # next solve enters as a genuine 0 ms, the absolute best time
        arr = np.asarray(window, dtype=np.float64)
        arr = np.where(arr == 0, np.inf, arr)
        arr = np.sort(np.append(arr, 0.0))

        return int(arr[cap:limit - cap].mean())

    @staticmethod
    def wpa(limit: int, stack_elapsed: list[int]) -> int:
        """
        Calculate the worst possible average on the next solve (WPA).

        Returns the aoN you would obtain if the next solve were a DNF.
        The window is the last ``limit - 1`` real solves plus a synthetic
        DNF, trimmed with the same caps as ``ao``.

        The synthetic DNF counts as the worst time and is trimmed first; if
        adding it pushes the DNF count beyond the trim cap, the WPA is a DNF.

        Args:
            limit: Window size of the average being projected.
            stack_elapsed: List of times in milliseconds.

        Returns:
            Worst possible average in milliseconds, 0 if the window is a DNF,
            or -1 if there are fewer than ``limit - 1`` times.

        """
        if limit - 1 > len(stack_elapsed):
            return -1

        cap = StatisticsTools.trim_count(STATS_TRIM, limit)

        window = stack_elapsed[len(stack_elapsed) - (limit - 1):]
        if window.count(0) + 1 > cap:
            return 0

        # DNF (0) and the synthetic DNF next solve map to +inf, sorting and
        # trimming as the worst times
        arr = np.asarray(window, dtype=np.float64)
        arr = np.where(arr == 0, np.inf, arr)
        arr = np.sort(np.append(arr, np.inf))

        return int(arr[cap:limit - cap].mean())

    def target_to_beat_best_ao(self, limit: int) -> int:
        """
        Time to hit on the next solve to set a new best average of N.

        Answers: how fast must the next solve be so the resulting aoN ties
        or beats the session's current best aoN? The projected window is the
        last ``limit - 1`` real solves plus the upcoming solve, trimmed with
        the same caps as ``ao``.

        Returns:
            A positive target time in milliseconds (solve that or faster to
            set a new best); ``TARGET_ALWAYS`` if any time would do it (no
            valid best yet); ``TARGET_NEVER`` if no time can (the target
            would be unreachable or the projected window is a DNF); or -1 if
            there are fewer than ``limit`` times.

        """
        if limit > len(self.stack_time):
            return -1

        cap = StatisticsTools.trim_count(STATS_TRIM, limit)
        neff = limit - 2 * cap

        # The next solve is a real time; the carried part is the last
        # limit - 1 solves. Too many DNFs there force the next aoN to a DNF.
        window = self.stack_time[len(self.stack_time) - (limit - 1):]
        if window.count(0) > cap:
            return TARGET_NEVER

        # No valid best average yet (every past window was a DNF): the next
        # solve sets the first one, whatever its time
        best = self.best_ao(limit)
        if best == 0:
            return TARGET_ALWAYS

        # Sort the carried solves, DNF (0) -> +inf at the worst end. The next
        # solve lands in the kept band between lower and upper; outside it the
        # trimmed average saturates, which the two sentinels capture.
        arr = sorted(np.inf if time == 0 else float(time) for time in window)
        lower = arr[cap - 1] if cap else 0.0
        upper = arr[limit - 1 - cap] if cap else np.inf
        kept_sum = sum(arr[cap:limit - 1 - cap])

        target = best * neff - kept_sum
        if target <= 0 or target < lower:
            return TARGET_NEVER
        if upper < target:
            return TARGET_ALWAYS

        return int(target)


class Statistics(StatisticsTools):  # ruff: ignore[too-many-public-methods]
    """
    Computes comprehensive statistics for timed sessions.

    Extends StatisticsTools with cached properties for commonly used
    statistics like best/worst times, averages, and distribution analysis.
    """

    @classmethod
    def from_milliseconds(cls, timings: list[int]) -> 'Statistics':
        """
        Build statistics from training timings stored in milliseconds.

        Args:
            timings: Timings in milliseconds, as training files keep them.

        Returns:
            Statistics over the timings converted to nanoseconds.

        """
        return cls([timing * MS_TO_NS_FACTOR for timing in timings])

    @cached_property
    def peak_ratio(self) -> float | None:
        """
        Compare the current Ao5 to the best Ao12 ever achieved.

        Returns:
            Ratio of the current Ao5 over the best Ao12, or None when
            fewer than TREND_MIN_TIMINGS timings are available or either
            average is ruined.

        """
        if len(self.stack_time) < TREND_MIN_TIMINGS:
            return None

        ao5 = self.ao5
        peak = self.best_ao12
        if ao5 <= 0 or peak <= 0:
            return None

        return ao5 / peak

    @cached_property
    def speed_trend(self) -> str:
        """
        Classify the speed trend against the peak performance.

        At or near the peak the times are progressing or holding their
        best level, well above it the muscle memory is degrading.
        Display only, never feeds the FSRS rating or scheduling.

        Returns:
            ``'up'``, ``'flat'`` or ``'down'``, or an empty string when
            no ratio is available.

        """
        ratio = self.peak_ratio
        if ratio is None:
            return ''
        if ratio <= TREND_AT_PEAK:
            return 'up'
        if ratio >= TREND_DEGRADED:
            return 'down'
        return 'flat'

    @cached_property
    def mb3(self) -> int:
        """
        Calculate mean of the 3 fastest times.

        Returns:
            Mean of 3 best times in milliseconds, or -1 if insufficient data.

        """
        return self.mb(3, self.stack_time)

    @cached_property
    def mw3(self) -> int:
        """
        Calculate mean of the 3 slowest times.

        Returns:
            Mean of 3 worst times in milliseconds, or -1 if insufficient data.

        """
        return self.mw(3, self.stack_time)

    @cached_property
    def mb10(self) -> int:
        """
        Calculate mean of the 10 fastest times.

        Returns:
            Mean of 10 best times in milliseconds, or -1 if insufficient
            data.

        """
        return self.mb(10, self.stack_time)

    @cached_property
    def mw10(self) -> int:
        """
        Calculate mean of the 10 slowest times.

        Returns:
            Mean of 10 worst times in milliseconds, or -1 if insufficient
            data.

        """
        return self.mw(10, self.stack_time)

    @cached_property
    def mo3(self) -> int:
        """
        Calculate mean of last 3 times.

        Returns:
            Mean of 3 in milliseconds, or -1 if insufficient data.

        """
        return self.mo(3, self.stack_time)

    @cached_property
    def ao5(self) -> int:
        """
        Calculate average of last 5 times.

        Returns:
            Average of 5 in milliseconds, or -1 if insufficient data.

        """
        return self.ao(5, self.stack_time)

    @cached_property
    def ao12(self) -> int:
        """
        Calculate average of last 12 times.

        Returns:
            Average of 12 in milliseconds, or -1 if insufficient data.

        """
        return self.ao(12, self.stack_time)

    @cached_property
    def ao100(self) -> int:
        """
        Calculate average of last 100 times.

        Returns:
            Average of 100 in milliseconds, or -1 if insufficient data.

        """
        return self.ao(100, self.stack_time)

    @cached_property
    def ao1000(self) -> int:
        """
        Calculate average of last 1000 times.

        Returns:
            Average of 1000 in milliseconds, or -1 if insufficient data.

        """
        return self.ao(1000, self.stack_time)

    @cached_property
    def best_mo3(self) -> int:
        """
        Find best mean of 3 across all windows.

        Returns:
            Best mo3 in milliseconds, or 0 if no valid windows.

        """
        return self.best_mo(3)

    @cached_property
    def best_ao5(self) -> int:
        """
        Find best average of 5 across all windows.

        Returns:
            Best ao5 in milliseconds, or 0 if no valid windows.

        """
        return self.best_ao(5)

    @cached_property
    def best_ao12(self) -> int:
        """
        Find best average of 12 across all windows.

        Returns:
            Best ao12 in milliseconds, or 0 if no valid windows.

        """
        return self.best_ao(12)

    @cached_property
    def best_ao100(self) -> int:
        """
        Find best average of 100 across all windows.

        Returns:
            Best ao100 in milliseconds, or 0 if no valid windows.

        """
        return self.best_ao(100)

    @cached_property
    def best_ao1000(self) -> int:
        """
        Find best average of 1000 across all windows.

        Returns:
            Best ao1000 in milliseconds, or 0 if no valid windows.

        """
        return self.best_ao(1000)

    @cached_property
    def bpa5(self) -> int:
        """
        Best possible average of 5 on the next solve.

        Returns:
            Best possible ao5 in milliseconds, 0 if a DNF, or -1 if
            insufficient data.

        """
        return self.bpa(5, self.stack_time)

    @cached_property
    def wpa5(self) -> int:
        """
        Worst possible average of 5 on the next solve.

        Returns:
            Worst possible ao5 in milliseconds, 0 if a DNF, or -1 if
            insufficient data.

        """
        return self.wpa(5, self.stack_time)

    @cached_property
    def bpa12(self) -> int:
        """
        Best possible average of 12 on the next solve.

        Returns:
            Best possible ao12 in milliseconds, 0 if a DNF, or -1 if
            insufficient data.

        """
        return self.bpa(12, self.stack_time)

    @cached_property
    def wpa12(self) -> int:
        """
        Worst possible average of 12 on the next solve.

        Returns:
            Worst possible ao12 in milliseconds, 0 if a DNF, or -1 if
            insufficient data.

        """
        return self.wpa(12, self.stack_time)

    @cached_property
    def ao5_target(self) -> int:
        """
        Time to hit on the next solve to set a new best ao5.

        Returns:
            Target time in milliseconds, ``TARGET_ALWAYS``, ``TARGET_NEVER``,
            or -1 if insufficient data.

        """
        return self.target_to_beat_best_ao(5)

    @cached_property
    def ao12_target(self) -> int:
        """
        Time to hit on the next solve to set a new best ao12.

        Returns:
            Target time in milliseconds, ``TARGET_ALWAYS``, ``TARGET_NEVER``,
            or -1 if insufficient data.

        """
        return self.target_to_beat_best_ao(12)

    @cached_property
    def best(self) -> int:
        """
        The fastest time.

        Returns:
            Best time in milliseconds, or 0 if no data.

        """
        if self.stack_time_sorted:
            return self.stack_time_sorted[0]
        return 0

    @cached_property
    def worst(self) -> int:
        """
        The slowest time.

        Returns:
            Worst time in milliseconds, or 0 if no data.

        """
        if self.stack_time_sorted:
            return self.stack_time_sorted[-1]
        return 0

    @cached_property
    def mean(self) -> int:
        """
        Calculate mean time across all times, excluding DNFs.

        Returns:
            Mean time in milliseconds, or 0 if no valid times.

        """
        if self.stack_time_sorted:
            return int(np.mean(self.stack_time_sorted))
        return 0

    @cached_property
    def median(self) -> int:
        """
        Calculate median time across all times, excluding DNFs.

        Returns:
            Median time in milliseconds, or 0 if no valid times.

        """
        if self.stack_time_sorted:
            return int(np.median(self.stack_time_sorted))
        return 0

    @cached_property
    def stdev(self) -> int:
        """
        Calculate standard deviation of times, excluding DNFs.

        Returns:
            Standard deviation in milliseconds, or 0 if no valid times.

        """
        if self.stack_time_sorted:
            return int(np.std(self.stack_time_sorted))
        return 0

    @cached_property
    def delta(self) -> int:
        """
        Calculate time difference between last two times.

        Returns:
            Time delta in milliseconds (positive if slower, negative if
            faster).

        """
        if len(self.stack_time) > 1:
            return (
                self.stack_time[-1]
                - self.stack_time[-2]
            )

        return 0

    @cached_property
    def total(self) -> int:
        """
        Total number of times in the session.

        Returns:
            Count of times.

        """
        return len(self.stack_time)

    @cached_property
    def total_time(self) -> int:
        """
        Calculate cumulative time spent solving.

        Returns:
            Total time in milliseconds.

        """
        return sum(self.stack_time)

    @cached_property
    def repartition(self) -> list[tuple[int, float]]:
        """
        Compute time distribution histogram for times.

        Creates histogram bins based on the time range and returns count
        and edge value for each non-empty bin.

        Returns:
            List of tuples containing (count, bin_edge) for distribution
            visualization.

        """
        gap = (self.worst - self.best) / SECOND

        best_bin: float = STATS_DISTRIBUTION
        if not best_bin:
            for second in SECOND_BINS:
                if gap / 10 < second:
                    best_bin = second
                    break

        values = [st / SECOND for st in self.stack_time_sorted]
        if not values:
            return []

        min_val = (np.min(values) // best_bin) * best_bin
        max_val = ((np.max(values) // best_bin) + 1) * best_bin

        bin_count = round(float(max_val - min_val) / best_bin) + 1
        bins = np.linspace(min_val, max_val, bin_count)

        (histo, bin_edges) = np.histogram(values, bins=bins)

        return [
            (int(value), float(edge))
            for value, edge in zip(histo, bin_edges, strict=False)
            if value
        ]


class SolveStatistics(Statistics):
    """
    Computes the statistics of a stack of solves.

    Its reports are plain data, spelled the way the daemon answers with
    them: whoever draws them may be in another process.
    """

    def __init__(self, cube_size: int, stack: list[Solve]) -> None:
        """
        Initialize the statistics.

        Args:
            cube_size: Dimension of the cube (e.g., 3 for 3x3x3).
            stack: List of Solve objects to analyze.

        """
        self.cube_size = cube_size
        self.cube_name = f'{ cube_size }x{ cube_size }x{ cube_size }'

        self.stack = stack
        super().__init__([s.final_time for s in stack])

    @cached_property
    def delta(self) -> int:
        """
        Override calculate time difference between last two solves,
        excluding penality.

        Returns:
            Time delta in milliseconds (positive if slower, negative if
            faster).

        """
        if len(self.stack) > 1:
            return (
                self.stack[-1].time
                - self.stack[-2].time
            )

        return 0

    @cached_property
    def total_time(self) -> int:
        """
        Override calculate cumulative time spent solving, counting
        the real time of DNF solves.

        Returns:
            Total time in milliseconds.

        """
        return sum(s.final_time or s.time for s in self.stack)

    @cached_property
    def advanced_solves(self) -> float:
        """
        Calculate ratio of advanced solves with method analysis.

        Returns:
            Proportion of advanced solves (0.0 to 1.0).

        """
        return sum(1 for s in self.stack if s.advanced) / self.total

    @cached_property
    def commented_solves(self) -> float:
        """
        Calculate ratio of commented solves.

        Returns:
            Proportion of commented solves (0.0 to 1.0).

        """
        return sum(1 for s in self.stack if s.comment) / self.total

    @cached_property
    def unfinished_solves(self) -> float:
        """
        Calculate ratio of DNF solves.

        Returns:
            Proportion of solves with a DNF flag (0.0 to 1.0).

        """
        return sum(1 for s in self.stack if s.flag == DNF) / self.total

    @cached_property
    def penalized_solves(self) -> float:
        """
        Calculate ratio of +2 solves.

        Returns:
            Proportion of solves with a +2 flag (0.0 to 1.0).

        """
        return sum(1 for s in self.stack if s.flag == PLUS_TWO) / self.total

    @cached_property
    def score(self) -> float:
        """
        Calculate average score across all analysable solves.

        Returns:
            Mean score value across all analysable solves, 0.0 when none
            is analysable. DNF solves are excluded: their method score is
            derived from an unsolved cube and would skew the mean.

        """
        scores = [
            cast('float', s.score) for s in self.stack if s.analysable
        ]

        if not scores:
            return 0.0

        return sum(scores) / len(scores)

    def summary_report(self) -> 'SummaryReport':
        """
        Sum the solves up.

        Returns:
            The figures of the ``stats`` command, durations in
            nanoseconds. An average the solves are too few for is None,
            and one counting as a DNF is 0.

        """
        return {
            'cube_size': self.cube_size,
            'total': self.total,
            'dnf': sum(1 for s in self.stack if s.flag == DNF),
            'time': self.total_time,
            'mean': self.mean,
            'median': self.median,
            'stdev': self.stdev,
            'best': self.best,
            'worst': self.worst,
            'mb3': self.known(self.mb3),
            'mw3': self.known(self.mw3),
            'series': [
                {
                    'kind': kind,
                    'size': size,
                    'value': getattr(self, kind)(size, self.stack_time),
                    'best': getattr(self, f'best_{ kind }')(size),
                }
                for kind, size in STATS_SESSION_SERIES
                if self.total >= size
            ],
            'distribution': [
                {'count': count, 'edge': edge}
                for count, edge in self.repartition
            ],
        }

    @staticmethod
    def known(value: int) -> int | None:
        """
        Spell a value marked as missing with a negative number.

        Returns:
            The value, None when the solves are too few for it.

        """
        return value if value >= 0 else None

    def graph_report(
            self, series: list[tuple[str, int]] | None = None,
    ) -> 'GraphReport':
        """
        Follow the times and their rolling averages, solve after solve.

        Args:
            series: The averages followed, the configured ones by
                default.

        Returns:
            One value per solve and per line, 0 for a DNF and None where
            the solves are too few.

        """
        if series is None:
            series = STATS_GRAPH_SERIES

        return {
            'cube_size': self.cube_size,
            'total': self.total,
            'times': self.stack_time,
            'series': [
                {
                    'kind': kind,
                    'size': size,
                    'values': [
                        self.known(
                            getattr(self, kind)(
                                size, self.stack_time[:count],
                            ),
                        )
                        for count in range(1, self.total + 1)
                    ],
                }
                for kind, size in series
            ],
        }

    def listing_report(
            self, limit: int, sorting: str,
            filters: ListingFilters | None = None,
    ) -> 'ListingReport':
        """
        Look for solves, the last one first.

        Args:
            limit: Number of solves kept (positive for the first ones,
                negative for the last ones, 0 for all).
            sorting: ``time`` for the fastest first, DNF at the end,
                anything else for the order of the dates.
            filters: Which solves are looked for, all by default.

        Returns:
            The solves found, each with its rank among all of them.

        """
        if filters is None:
            filters = ListingFilters()

        found = [
            (rank, solve)
            for rank, solve in reversed(list(enumerate(self.stack, 1)))
            if self.matches_filters(solve, filters)
        ]
        matched = len(found)

        if sorting == 'time':
            found.sort(
                key=lambda x: (x[1].final_time == 0, x[1].final_time),
            )

        if limit > 0:
            found = found[:limit]
        elif limit < 0:
            found = found[limit:]

        return {
            'cube_size': self.cube_size,
            'total': self.total,
            'matched': matched,
            'best': self.best,
            'worst': self.worst,
            'solves': list(starmap(self.listed, found)),
        }

    @staticmethod
    def listed(rank: int, solve: Solve) -> 'ListedSolve':
        """
        Spell a solve for a list, without its moves.

        Args:
            rank: Its rank among the solves looked through, from 1.
            solve: The solve.

        Returns:
            What a list shows of it.

        """
        return {
            'rank': rank,
            'session': solve.session,
            'id': solve.solve_id,
            'date': solve.date,
            'time': solve.time,
            'final_time': solve.final_time,
            'flag': solve.flag,
            'scramble': str(solve.scramble),
            'comment': solve.comment,
            'device': solve.device,
        }

    @staticmethod
    def matches_filters(solve: Solve, filters: ListingFilters) -> bool:  # ruff: ignore[complex-structure, too-many-return-statements, too-many-branches]
        """
        Check if a solve matches the specified filters.

        Args:
            solve: The solve to check.
            filters: The filter criteria to apply.

        Returns:
            True if the solve matches all filters, False otherwise.

        """
        if filters.with_comments and not solve.comment:
            return False
        if filters.without_comments and solve.comment:
            return False

        if filters.connected and not solve.device:
            return False
        if filters.unconnected and solve.device:
            return False

        if filters.dnf and solve.flag != DNF:
            return False
        if filters.plus_two and solve.flag != PLUS_TWO:
            return False
        if filters.no_penalty and solve.flag:
            return False

        if filters.search_comment:
            if not solve.comment:
                return False
            if filters.search_comment.lower() not in solve.comment.lower():
                return False

        if filters.search_scramble:
            scramble_str = str(solve.scramble)
            if filters.search_scramble.lower() not in scramble_str.lower():
                return False

        if filters.min_time is not None and solve.time < filters.min_time:
            return False

        return filters.max_time is None or solve.time <= filters.max_time


class DailySummary:  # ruff: ignore[too-many-public-methods]
    """
    Computes the participation summary of daily sessions.

    Daily solves are grouped by the day of their session instead of being
    pooled together: a daily session replays a single scramble all day
    long, so solve based averages spanning several days carry no meaning.
    The summary exposes attendance, streaks and values measured per day,
    followed over time, never pooled across days.
    """

    def __init__(self, cube_size: int, stack: list[Solve],
                 today: date | None = None) -> None:
        """
        Initialize the daily summary.

        Args:
            cube_size: Dimension of the cube (e.g., 3 for 3x3x3).
            stack: List of Solve objects from every daily session.
            today: Reference day used for the participation span and the
                current streak, defaulting to the current date.

        """
        self.cube_size = cube_size
        self.cube_name = f'{ cube_size }x{ cube_size }x{ cube_size }'

        self.stack = stack
        self.today = today or date.today()  # ruff: ignore[call-date-today]

    @classmethod
    def from_days(cls, cube_size: int, days: list[dict[str, Any]],
                  today: date | None = None) -> Self:
        """
        Build the summary of days whose times are known already.

        Args:
            cube_size: Dimension of the cube.
            days: The ``date`` of each day and its final ``times``.
            today: Reference day, defaulting to the current date.

        Returns:
            The summary.

        """
        summary = cls(cube_size, [], today)
        # What is cached is what the solves would have given
        summary.sessions = {
            date.fromisoformat(day['date']): day['times'] for day in days
        }

        return summary

    @cached_property
    def sessions(self) -> dict[date, list[int]]:
        """
        Group the final times by the day of their daily session.

        Sessions not named after a date are skipped: a daily session file
        is always named after the day it belongs to. Unlike days, a day
        made only of DNF solves is kept, its session existing all the
        same.

        Returns:
            Mapping of session date to its final times in attempt order,
            oldest day first.

        """
        grouped: dict[date, list[int]] = {}

        for solve in self.stack:
            try:
                day = date.fromisoformat(solve.session)
            except ValueError:
                continue

            grouped.setdefault(day, []).append(solve.final_time)

        return dict(sorted(grouped.items()))

    @cached_property
    def days(self) -> dict[date, Statistics]:
        """
        Compute the statistics of every played day.

        Days made only of DNF solves are skipped, the daily never having
        been solved.

        Returns:
            Mapping of session date to its Statistics, oldest first.

        """
        days = {
            day: Statistics(times)
            for day, times in self.sessions.items()
        }

        return {day: stats for day, stats in days.items() if stats.best}

    @cached_property
    def played_days(self) -> list[date]:
        """
        List the days holding at least one daily solve.

        Returns:
            Sorted list of played dates, oldest first.

        """
        return list(self.days)

    @cached_property
    def span(self) -> int:
        """
        Count the days elapsed since the first daily, today included.

        Returns:
            Number of days in the participation window, 0 without solves.

        """
        if not self.played_days:
            return 0

        return (self.today - self.played_days[0]).days + 1

    @cached_property
    def participation(self) -> float:
        """
        Calculate the ratio of played days over the whole span.

        Returns:
            Proportion of played days (0.0 to 1.0).

        """
        if not self.span:
            return 0.0

        return len(self.played_days) / self.span

    @cached_property
    def total_solves(self) -> int:
        """
        Count the solves held by the played days.

        The stack is not measured directly: it also carries the solves of
        the sessions dropped by days, which no other figure counts.

        Returns:
            Number of solves, retries and DNF included.

        """
        return sum(stats.total for stats in self.days.values())

    @cached_property
    def solves_per_day(self) -> float:
        """
        Calculate the mean number of solves on a played day.

        Returns:
            Mean count of solves per played day.

        """
        if not self.played_days:
            return 0.0

        return self.total_solves / len(self.played_days)

    @cached_property
    def streaks(self) -> list[list[date]]:
        """
        Split the played days into blocks of consecutive days.

        Returns:
            List of streaks, in chronological order.

        """
        blocks: list[list[date]] = []

        for day in self.played_days:
            if blocks and (day - blocks[-1][-1]).days == 1:
                blocks[-1].append(day)
            else:
                blocks.append([day])

        return blocks

    @cached_property
    def longest_streak(self) -> list[date]:
        """
        The longest block of consecutive played days.

        The most recent block wins a tie, being the more motivating one.

        Returns:
            Days of the longest streak, empty without solves.

        """
        longest: list[date] = []

        for streak in self.streaks:
            if len(streak) >= len(longest):
                longest = streak

        return longest

    @cached_property
    def current_streak(self) -> list[date]:
        """
        The ongoing block of consecutive played days.

        A streak stays alive while its last day is today or yesterday, so
        that it does not collapse before the daily of the day is played.

        Returns:
            Days of the current streak, empty when it is broken.

        """
        if not self.streaks:
            return []

        last = self.streaks[-1]
        if (self.today - last[-1]).days <= 1:
            return last

        return []

    @cached_property
    def days_since_last(self) -> int:
        """
        Count the days elapsed since the last played daily.

        Returns:
            Number of days, 0 when the daily of the day is played.

        """
        if not self.played_days:
            return 0

        return (self.today - self.played_days[-1]).days

    @cached_property
    def daily_done(self) -> bool:
        """
        Tell whether the daily of the day is solved.

        A day played but never solved is not a played day, as in days:
        it reads as pending, the daily still being open.

        Returns:
            True when today holds at least one solved attempt.

        """
        return self.today in self.days

    @cached_property
    def best_day(self) -> tuple[date, int] | None:
        """
        The day of the fastest daily solve.

        Returns:
            Date and time of the fastest solve, None without played day.

        """
        if not self.played_days:
            return None

        day = min(self.played_days, key=lambda d: self.days[d].best)

        return (day, self.days[day].best)

    @cached_property
    def worst_day(self) -> tuple[date, int] | None:
        """
        The day holding the slowest of the daily best times.

        A day is represented by its best time, as in best_day: ranking on
        the slowest attempt would only expose the worst retry ever made,
        which says nothing of how the day went.

        Returns:
            Date and best time of the slowest day, None without played
            day.

        """
        if not self.played_days:
            return None

        day = max(self.played_days, key=lambda d: self.days[d].best)

        return (day, self.days[day].best)

    @cached_property
    def first_attempts(self) -> dict[date, int]:
        """
        Collect the first attempt of every played day.

        The first attempt is the cold one, made before the scramble is
        known: the closest a daily gets to a competition solve.

        Returns:
            Mapping of played day to its first final time, 0 for a DNF.

        """
        return {
            day: stats.stack_time[0]
            for day, stats in self.days.items()
        }

    @cached_property
    def warmup_gains(self) -> dict[date, int]:
        """
        Measure what the retries of each day gained over its first try.

        The gain is the first attempt minus the best of the day: how
        much learning the scramble was worth. Days opened by a DNF have
        no cold time to start from and are skipped.

        Returns:
            Mapping of played day to its gain, 0 when the first attempt
            stayed the best.

        """
        return {
            day: first - self.days[day].best
            for day, first in self.first_attempts.items()
            if first
        }

    @cached_property
    def records(self) -> list[tuple[date, int]]:
        """
        List the days that beat the best time of every day before them.

        Returns:
            Staircase of the daily personal best, oldest record first.

        """
        records: list[tuple[date, int]] = []

        for day, stats in self.days.items():
            if not records or stats.best < records[-1][1]:
                records.append((day, stats.best))

        return records

    def day_number(self, day: date) -> int | None:
        """
        Give the rank of a day among the played days.

        Returns:
            One-based rank of the day, None when it was never solved.

        """
        if day not in self.days:
            return None

        return self.played_days.index(day) + 1

    def punchcard_level(self, day: date) -> int:
        """
        Rank a played day on its number of attempts.

        Levels are absolute thresholds, not a distribution of the history:
        a day keeps its color whatever the other days hold.

        Args:
            day: Played day to rank.

        Returns:
            Index in PUNCHCARD_STYLES, 0 being the fewest attempts.

        """
        total = self.days[day].total

        return max(
            index
            for index, floor in enumerate(PUNCHCARD_LEVELS)
            if total >= floor
        )


class DrillStatistics(Statistics):
    """Computes statistics for a drill session."""

    def __init__(
            self,
            rep_times: list[int],
            rep_tps: list[float],
            rep_fluencies: list[int],
            qtm: int = 0,
    ) -> None:
        """Initialize drill statistics from per-rep collected data."""
        super().__init__(rep_times)
        self.rep_tps = rep_tps
        self.rep_fluencies = [f for f in rep_fluencies if f > 0]
        self.qtm = qtm

    @cached_property
    def total_moves(self) -> int:
        """Total moves performed across all reps."""
        return self.qtm * self.total

    @cached_property
    def best_tps(self) -> float:
        """The best (highest) TPS across all reps."""
        return max(self.rep_tps) if self.rep_tps else 0.0

    @cached_property
    def worst_tps(self) -> float:
        """The worst (lowest) TPS across all reps."""
        return min(self.rep_tps) if self.rep_tps else 0.0

    @cached_property
    def mean_tps(self) -> float:
        """The mean TPS across all reps."""
        return float(np.mean(self.rep_tps)) if self.rep_tps else 0.0

    @cached_property
    def best_fluency(self) -> int:
        """The best (highest) fluency across all reps."""
        return max(self.rep_fluencies) if self.rep_fluencies else 0

    @cached_property
    def worst_fluency(self) -> int:
        """The worst (lowest) fluency across all reps."""
        return min(self.rep_fluencies) if self.rep_fluencies else 0

    @cached_property
    def mean_fluency(self) -> int:
        """The mean fluency across all reps."""
        return int(np.mean(self.rep_fluencies)) if self.rep_fluencies else 0
