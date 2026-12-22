"""
An analysed solve as plain data, and back.

The daemon analyses a solve and spells what it found; a client learns
it, and draws the solve without analysing anything again. The names are
the ones of ``Solve``, what is spelled being its properties.
"""
from typing import Any
from typing import Final
from typing import cast

from cubing_algs.parsing import parse_moves

from term_timer.methods.annotations import AufCounts
from term_timer.methods.annotations import StepSummary
from term_timer.solve import Solve

# Properties of a solve that are a number
FIGURES: Final = (
    'score',
    'tps',
    'fluency',
    'aufs',
    'rotations',
    'move_speed',
    'recognition_time',
    'execution_time',
    'recognition_percent',
    'execution_percent',
    'all_missed_moves',
    'execution_missed_moves',
    'transition_missed_moves',
    'execution_pauses',
)

# Fields of a step that are moves, dated in milliseconds
STEP_MOVES: Final = (
    'moves',
    'moves_reoriented',
    'moves_humanized',
    'moves_prettified',
)


def spell_step(step: StepSummary, overhead: int) -> dict[str, Any]:
    """
    Spell a step.

    Args:
        step: The step.
        overhead: Quarter turns lost in the transition leading to it.

    Returns:
        The same fields, the moves as text.

    """
    return {
        **step,
        **{name: str(step[name]) for name in STEP_MOVES},  # type: ignore[literal-required]
        'aufs': list(step['aufs']),
        'transition_overhead': overhead,
    }


def learn_step(data: dict[str, Any]) -> StepSummary:
    """
    Read a step.

    Args:
        data: The step, as it was spelled.

    Returns:
        The step, as an analyser makes it.

    """
    return cast('StepSummary', {
        **{
            name: value for name, value in data.items()
            if name != 'transition_overhead'
        },
        **{name: parse_moves(data[name]) for name in STEP_MOVES},
        'aufs': AufCounts(*data['aufs']),
    })


def spell_analysis(solve: Solve) -> dict[str, Any] | None:
    """
    Analyse a solve, and spell everything there is to know of it.

    Args:
        solve: The solve, told how to be analysed.

    Returns:
        The analysis, None for a solve without its moves.

    """
    method = solve.method_applied
    if method is None:
        return None

    return {
        'method': solve.method_name,
        'orientation': solve.orientation_faces,
        'orientation_moves': str(solve.orientation_moves),
        'reconstruction': str(solve.reconstruction),
        'method_score': method.score,
        **{name: getattr(solve, name) for name in FIGURES},
        'metrics': solve.metrics,
        'steps': [
            spell_step(step, solve.transition_overheads.get(index, 0))
            for index, step in enumerate(method.summary)
        ],
        'highlights': solve.highlight_texts,
        'diagnostics': solve.diagnostic_items,
    }


def learn_analysis(solve: Solve, data: dict[str, Any]) -> None:
    """
    Give a solve the analysis made of it somewhere else.

    Every property the analysis tells is set, and is never computed.

    Args:
        solve: The solve, not analysed.
        data: The analysis, as it was spelled.

    """
    solve.method_name = data['method']

    vars(solve).update(
        {name: data[name] for name in FIGURES},
        orientation_faces=data['orientation'],
        orientation_moves=parse_moves(data['orientation_moves']),
        reconstruction=parse_moves(data['reconstruction']),
        metrics=data['metrics'],
        method_applied=solve.method_analyser.told(
            [learn_step(step) for step in data['steps']],
            data['method_score'],
        ),
        transition_overheads={
            index: step['transition_overhead']
            for index, step in enumerate(data['steps'])
            if step['transition_overhead']
        },
        highlight_texts=data['highlights'],
        diagnostic_items=data['diagnostics'],
    )
