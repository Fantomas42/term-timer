"""
Type definitions for solve analysis and statistics.

This module defines TypedDict classes used for aggregation and statistical
analysis of multiple solves. These types represent the external/aggregated
view of solve data.

Type System Architecture:
------------------------
The codebase uses a two-layer type system:

1. Internal Analysis Types:
   - StepInfo: Configuration for a solving step
   - StepSummary: Detailed analysis results for a single step
   - StepConfig: Step configuration with metadata
   These types are used during the solve analysis phase and contain detailed
   information about individual solve steps.

2. Aggregation Types:
   - StepAnalysis: Simplified step data for aggregation
   - SolveAnalysis: Complete solve analysis result
   - CaseStatsAccumulator: Accumulator for building statistics
   - CaseStats: Final statistics for a case across multiple solves
   - MethodAnalysis: Aggregated analysis across all solves
   These types are used for multi-solve aggregation and statistical reporting.

Data Flow:
----------
Analyser.summary (StepSummary list)
  → analyse_solve_worker() transforms to StepAnalysis
    → SolveAnalysis returned
      → aggregate() processes multiple SolveAnalysis
        → MethodAnalysis produced
"""
from dataclasses import dataclass
from dataclasses import field
from typing import TypedDict

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases.case import Case

from term_timer.constants import SolveFlag
from term_timer.doctor import Diagnostic
from term_timer.doctor import DoctorFinding
from term_timer.doctor import PairTimes
from term_timer.doctor import SlowPair
from term_timer.solve import Solve


class StepAnalysis(TypedDict):
    """Analysis of a single step from a solve."""

    case: str
    time: int
    execution: int
    recognition: int
    qtm: int
    tps: float
    etps: float


class SolveAnalysis(TypedDict):
    """Analysis result for a single solve."""

    steps: dict[str, StepAnalysis]
    score: float
    solve: Solve | None


class CaseStatsAccumulator(TypedDict):
    """Accumulator for case statistics during aggregation."""

    recognitions: list[int]
    executions: list[int]
    times: list[int]
    qtms: list[int]
    tpss: list[float]
    etpss: list[float]
    case: Case


class CaseStats(TypedDict):
    """Statistics for a single case (e.g., OLL case, PLL case)."""

    count: int
    frequency: float
    case: Case
    recognition: float
    execution: float
    time: float
    ao5: int
    ao12: int
    qtm: float
    tps: float
    etps: float


class MethodAnalysis(TypedDict):
    """Results of method analysis across multiple solves."""

    total: int
    mean: float
    cases: dict[str, dict[str, CaseStats]]
    stack: list[Solve | None]


class DoctorAnalysis(TypedDict):
    """Doctor diagnostics collected on a single solve."""

    diagnosed: bool
    diagnostics: list[Diagnostic]
    pairs: list[PairTimes]


class DoctorReport(TypedDict):
    """Aggregated doctor findings across multiple solves."""

    total: int
    findings: list[DoctorFinding]
    pairs: list[SlowPair]


class SeriesReport(TypedDict):
    """A rolling average: where it is, and its best."""

    kind: str
    size: int
    value: int
    best: int


class DistributionReport(TypedDict):
    """How many solves fall in a slice of times, from its edge on."""

    count: int
    edge: float


class SummaryReport(TypedDict):
    """Figures of a stack of solves."""

    cube_size: int
    total: int
    dnf: int
    time: int
    mean: int
    median: int
    stdev: int
    best: int
    worst: int
    mb3: int | None
    mw3: int | None
    series: list[SeriesReport]
    distribution: list[DistributionReport]


class GraphSeriesReport(TypedDict):
    """A rolling average, solve after solve."""

    kind: str
    size: int
    values: list[int | None]


class GraphReport(TypedDict):
    """Times of a stack of solves, and the averages following them."""

    cube_size: int
    total: int
    times: list[int]
    series: list[GraphSeriesReport]


class ListedSolve(TypedDict):
    """A solve found, its moves left out."""

    rank: int
    session: str
    id: int
    date: int
    time: int
    final_time: int
    flag: SolveFlag
    scramble: str
    comment: str
    device: str


class ListingReport(TypedDict):
    """Solves found among a stack."""

    cube_size: int
    total: int
    matched: int
    best: int
    worst: int
    solves: list[ListedSolve]


class GhostReport(TypedDict):
    """A scramble of the ghost library."""

    key: str
    # Rank of the solve it started from, when it is among the ones selected
    id: int | None
    date: int
    scramble: str
    attempts: int
    # 0 when every attempt is a DNF
    best: int


class SessionReport(TypedDict):
    """What an index tells of a session."""

    cube_size: int
    name: str
    total: int
    advanced: int
    last: int
    best: int


class CaseReport(TypedDict):
    """Statistics of a case, named rather than carried."""

    case: str
    count: int
    frequency: float
    probability: float
    recognition: float
    execution: float
    time: float
    ao5: int | None
    ao12: int | None
    qtm: float
    tps: float
    etps: float


class CfopReport(TypedDict):
    """Statistics of the cases of a stack of solves, by step."""

    analysed: int
    mean: float
    cases: dict[str, list[CaseReport]]


@dataclass
class ListingFilters:
    """Filter parameters for solve listing, times in nanoseconds."""

    with_comments: bool = False
    without_comments: bool = False
    connected: bool = False
    unconnected: bool = False
    dnf: bool = False
    plus_two: bool = False
    no_penalty: bool = False
    search_comment: str | None = None
    search_scramble: str | None = None
    min_time: int | None = None
    max_time: int | None = None


@dataclass
class TrainingCase:
    """Wrapper for Case with pre-computed best setup algorithms."""

    case: Case
    best_setups: list[Algorithm]
    solution: Algorithm = field(default_factory=Algorithm)
