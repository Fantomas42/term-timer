"""Steps of a routine, from their description to what runs them."""
from argparse import Namespace
from random import Random
from typing import Any
from typing import TypedDict

from term_timer.config import CUBE_METHOD
from term_timer.config import CUBE_ORIENTATION
from term_timer.config import DISPLAY_CONFIG
from term_timer.config import TIMER_CONFIG
from term_timer.config import TRAINER_STEP
from term_timer.driller import Driller
from term_timer.interface.stats import DrillStatisticsReporter
from term_timer.interface.stats import TrainerStatisticsReporter
from term_timer.trainer import Trainer


class SessionConfig(TypedDict, total=False):
    """Typed shape of a single routine session config dict."""

    type: str
    count: int
    # train fields
    step: str
    cases: list[str]
    oldest: int
    slowest: int
    random: int
    new_cases_limit: int
    filters: list[str]
    states: list[str]
    show_solution: bool
    show_breakdown: bool
    # solve fields
    cube: int
    session: str
    iterations: int
    easy_cross: bool
    x_cross: bool
    edges_oriented: bool
    scramble: str
    show_highlights: bool
    show_doctor: bool
    show_reconstruction: bool
    show_tps_graph: bool
    show_time_graph: bool
    show_fluency_graph: bool
    show_recognition_graph: bool
    show_steps: bool
    method: str
    countdown: int
    # drill fields
    algorithm: str
    duration: int
    # daily fields
    date: str
    # ghost fields
    reference: str
    # shared
    free_play: bool
    show_cube: bool
    orientation: str
    metronome: float
    show_stats: bool


def display_flag(
        session_config: SessionConfig,
        key: str,
        config_key: str,
        config: dict[str, Any] | None = None,
) -> bool:
    """
    Resolve a display toggle of a session, falling back on the config.

    A routine step says what it wants to see; what it says nothing about
    is displayed the way the configuration displays it everywhere else.

    Most of those toggles live in the display section, which is why it
    backs them when none is named; ``steps`` lives in the timer one, and
    names its section itself.

    Args:
        session_config: The session the toggle is read from.
        key: The session key naming the toggle.
        config_key: The configuration key backing it.
        config: The configuration section that key is read from,
            defaulting to the display one.

    Returns:
        Whether that display is on for the session.

    """
    section = DISPLAY_CONFIG if config is None else config

    return bool(
        session_config.get(key, section.get(config_key, True)),
    )


def step_options(session_config: SessionConfig) -> Namespace:
    """
    Spell a step solved with the daemon as its command line would be.

    A Namespace, and not named parameters: the clients are written
    against the parsed command line, and a step runs the very ones the
    commands run.

    Args:
        session_config: The step.

    Returns:
        The options of the command, the ones the step says nothing about
        being those of the configuration.

    """
    count = session_config.get('count', 0)

    return Namespace(
        cube=session_config.get('cube', 3),
        replay='',
        solves=count,
        attempts=count,
        free_play=session_config.get('free_play', False),
        show_highlights=display_flag(
            session_config, 'show_highlights', 'highlights',
        ),
        show_doctor=display_flag(session_config, 'show_doctor', 'doctor'),
        show_cube=display_flag(session_config, 'show_cube', 'scramble'),
        show_reconstruction=display_flag(
            session_config, 'show_reconstruction', 'reconstruction',
        ),
        show_tps_graph=display_flag(
            session_config, 'show_tps_graph', 'tps_graph',
        ),
        show_time_graph=display_flag(
            session_config, 'show_time_graph', 'time_graph',
        ),
        show_fluency_graph=display_flag(
            session_config, 'show_fluency_graph', 'fluency_graph',
        ),
        show_recognition_graph=display_flag(
            session_config, 'show_recognition_graph', 'recognition_graph',
        ),
        show_steps=display_flag(
            session_config, 'show_steps', 'steps', TIMER_CONFIG,
        ),
        show_stats=session_config.get('show_stats', False),
        method=session_config.get('method', CUBE_METHOD),
        orientation=session_config.get('orientation', CUBE_ORIENTATION),
        countdown=session_config.get(
            'countdown', TIMER_CONFIG.get('countdown', 0),
        ),
        metronome=session_config.get(
            'metronome', TIMER_CONFIG.get('metronome', 0.0),
        ),
        scramble=session_config.get('scramble', ''),
        seed='',
        iterations=session_config.get('iterations', 0),
        easy_cross=session_config.get('easy_cross', False),
        x_cross=session_config.get('x_cross', False),
        edges_oriented=session_config.get('edges_oriented', False),
    )


def build_train_instance(session_config: SessionConfig) -> Trainer:
    """
    Build a Trainer from a routine session config dict.

    Returns:
        Configured Trainer instance.

    """
    instance = Trainer(
        step=session_config.get('step', TRAINER_STEP or 'oll'),
        case_codes=session_config.get('cases', []),
        oldest=session_config.get('oldest', 0),
        slowest=session_config.get('slowest', 0),
        random=int(session_config.get('random', 0)),
        filters=session_config.get('filters', []),
        states=session_config.get('states', []),
        free_play=session_config.get('free_play', False),
        show_solution=session_config.get('show_solution', False),
        show_breakdown=session_config.get('show_breakdown', False),
        show_cube=session_config.get(
            'show_cube', DISPLAY_CONFIG.get('scramble', True),
        ),
        orientation=session_config.get('orientation', CUBE_ORIENTATION),
        metronome=session_config.get(
            'metronome', TIMER_CONFIG.get('metronome', 0.0),
        ),
        new_cases_limit=session_config.get('new_cases_limit', 5),
        rng=Random(),  # noqa: S311
    )
    instance.trainer_line()
    return instance


def build_drill_instance(session_config: SessionConfig) -> Driller:
    """
    Build a Driller from a routine session config dict.

    Returns:
        Configured Driller instance.

    """
    return Driller(
        algorithm=session_config.get('algorithm', ''),
        times=session_config.get('count', 0),
        duration=session_config.get('duration', 0),
        orientation=session_config.get('orientation', CUBE_ORIENTATION),
        countdown=session_config.get(
            'countdown', TIMER_CONFIG.get('countdown', 0),
        ),
        metronome=session_config.get(
            'metronome', TIMER_CONFIG.get('metronome', 0.0),
        ),
    )


def show_instance_stats(instance: Trainer | Driller) -> None:
    """Display end-of-session statistics for train and drill instances."""
    if isinstance(instance, Trainer) and len(instance.session_data) >= 2:
        TrainerStatisticsReporter(
            instance.session_data,
            instance.trainings.cases,
        ).print_summary()
    elif isinstance(instance, Driller) and len(instance.rep_times) >= 2:
        DrillStatisticsReporter(
            instance.rep_times,
            instance.rep_tps,
            instance.rep_fluencies,
            qtm=instance.algorithm.metrics.qtm,
        ).print_summary()


async def run_session(
        instance: Trainer | Driller,
        count: int,
        *,
        show_stats: bool = False,
) -> None:
    """
    Run start() in a loop until count is reached or user quits a step.

    Errors propagate: the runner holds no policy of its own, the caller
    chaining the sessions decides what a failing one costs.
    """
    solves_done = 0

    while 42:
        done = await instance.start()

        if done:
            solves_done += 1
            if count and solves_done >= count:
                break
        else:
            break

    if show_stats:
        show_instance_stats(instance)
