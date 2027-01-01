"""Commands showing what the daemon knows of the solves."""
import asyncio
from argparse import Namespace
from collections.abc import Awaitable
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from functools import partial
from typing import Any
from typing import Final
from typing import cast

from term_timer.analysis import learn_analysis
from term_timer.annotations import CfopReport
from term_timer.annotations import DoctorReport
from term_timer.annotations import GraphReport
from term_timer.annotations import ListingReport
from term_timer.annotations import SummaryReport
from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.config import CUBE_METHOD
from term_timer.config import CUBE_ORIENTATION
from term_timer.config import STATS_DISTRIBUTION
from term_timer.config import STATS_GRAPH_SERIES
from term_timer.config import STATS_SESSION_SERIES
from term_timer.config import STATS_TRIM
from term_timer.constants import DNF
from term_timer.constants import GRAPH_CONSOLE_LIMIT
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.formatter import cube_name
from term_timer.formatter import format_cube_option
from term_timer.formatter import format_session_name
from term_timer.formatter import plural
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.cases import STEPS
from term_timer.interface.screens.cases import CfopView
from term_timer.interface.screens.cases import draw_cfop
from term_timer.interface.screens.cases import nothing_met
from term_timer.interface.screens.cases import plain_cfop
from term_timer.interface.screens.cases import steps_met
from term_timer.interface.screens.doctor import DoctorView
from term_timer.interface.screens.doctor import draw_doctor
from term_timer.interface.screens.doctor import plain_doctor
from term_timer.interface.screens.empty import draw_empty
from term_timer.interface.screens.empty import plain_empty
from term_timer.interface.screens.listing import Search
from term_timer.interface.screens.listing import draw_listing
from term_timer.interface.screens.listing import plain_listing
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import parting
from term_timer.interface.screens.sessions import draw_sessions
from term_timer.interface.screens.sessions import plain_sessions
from term_timer.interface.screens.stats import LARGE_WIDTH
from term_timer.interface.screens.stats import draw_stats
from term_timer.interface.screens.stats import plain_stats
from term_timer.interface.screens.trend import draw_trend
from term_timer.interface.screens.trend import plain_trend
from term_timer.interface.stats import StatisticsPrinter
from term_timer.interface.training import review_note
from term_timer.solve import Solve
from term_timer.stats import StatisticsTools


def nanoseconds(seconds: float | None) -> int | None:
    """
    Convert a time of the command line.

    Returns:
        The time in nanoseconds, None when it is not given.

    """
    return None if seconds is None else int(seconds * SECOND)


def selection(options: Namespace) -> dict[str, Any]:
    """
    Tell which solves the command is about.

    Returns:
        The arguments every question has in common.

    """
    return {
        'cube_size': options.cube,
        'sessions': options.include_sessions,
        'excluded': options.exclude_sessions,
        'devices': options.devices,
    }


def spell_series(series: list[tuple[str, int]]) -> list[str]:
    """
    Name averages.

    Returns:
        Their names, such as ``ao5``.

    """
    return [f'{ kind }{ size }' for kind, size in series]


def spell_selection(options: Namespace) -> str:
    """
    Tell where the solves come from.

    Returns:
        The sessions and the cubes chosen, as the options take them.

    """
    included = list(map(format_session_name, options.include_sessions))
    excluded = list(map(format_session_name, options.exclude_sessions))

    note = 'all sessions'
    if included:
        noun = 'session' if len(included) == 1 else 'sessions'
        note = f'{ noun } { ", ".join(included) }'
    elif excluded:
        note = f'all sessions but { ", ".join(excluded) }'
    if options.devices:
        note += f', on { ", ".join(options.devices) }'

    return note


def spell_filters(options: Namespace) -> list[str]:
    """
    Tell which solves are looked for.

    Returns:
        The filters given, a few words each.

    """
    said = [
        (options.with_comments, 'with a comment'),
        (options.without_comments, 'without comment'),
        (options.connected, 'connected'),
        (options.unconnected, 'unconnected'),
        (options.dnf, DNF),
        (options.plus_two, PLUS_TWO),
        (options.no_penalty, 'no penalty'),
        (options.search_comment, f'comment with "{ options.search_comment }"'),
        (
            options.search_scramble,
            f'scramble with "{ options.search_scramble }"',
        ),
    ]
    filters = [words for given, words in said if given]
    for bound, side in (
            (options.min_time, 'or more'), (options.max_time, 'or less'),
    ):
        if bound is not None:
            filters.append(f'{ bound:.10g} s { side }')

    return filters


def show_nothing(sentence: str, command: str) -> None:
    """Say that there is nothing to show, and what to do about it."""
    SCREEN.present(
        partial(draw_empty, sentence, command),
        partial(plain_empty, sentence, command),
    )


def nothing_saved(options: Namespace) -> int:
    """
    Say that no solve is concerned.

    Returns:
        The exit code.

    """
    cube = cube_name(options.cube)
    if (
            options.include_sessions or options.exclude_sessions
            or options.devices
    ):
        show_nothing(
            f'No saved solves for { cube } in { spell_selection(options) }.',
            'term-timer index',
        )
        return 1

    show_nothing(
        f'No saved solves yet for { cube }.',
        f'term-timer solve{ format_cube_option(options.cube) }',
    )

    return 1


async def show_list(daemon: Consultation, options: Namespace) -> int:
    """
    List solves.

    Returns:
        The exit code.

    """
    report = await daemon.ask(
        'solves.find',
        **selection(options),
        limit=options.count,
        sort=options.sort,
        filters={
            'with_comments': options.with_comments,
            'without_comments': options.without_comments,
            'connected': options.connected,
            'unconnected': options.unconnected,
            'dnf': options.dnf,
            'plus_two': options.plus_two,
            'no_penalty': options.no_penalty,
            'search_comment': options.search_comment or '',
            'search_scramble': options.search_scramble or '',
            'min_time': nanoseconds(options.min_time),
            'max_time': nanoseconds(options.max_time),
        },
    )
    if not report['total']:
        return nothing_saved(options)

    listing = cast('ListingReport', report)
    search = Search(
        spell_selection(options), spell_filters(options),
        options.sort, options.count,
    )
    SCREEN.present(
        partial(draw_listing, listing, search),
        partial(plain_listing, listing, search),
    )

    return 0


async def show_stats(daemon: Consultation, options: Namespace) -> int:
    """
    Show the statistics of solves.

    Returns:
        The exit code.

    """
    questions = [daemon.ask(
        'stats.get',
        **selection(options),
        trim=StatisticsTools.normalize_trim(STATS_TRIM),
        distribution=STATS_DISTRIBUTION,
        series=spell_series(STATS_SESSION_SERIES),
    )]
    if SCREEN.drawing and SCREEN.width >= LARGE_WIDTH:
        # The curve of the times, without any average
        questions.append(daemon.ask(
            'graph.get', **selection(options), series=[],
        ))
    answer, *curves = await asyncio.gather(*questions)
    if not answer['total']:
        return nothing_saved(options)

    report = cast('SummaryReport', answer)
    note = spell_selection(options)
    times = curves[0]['times'] if curves else []
    SCREEN.present(
        partial(draw_stats, report, 'Statistics', note, times),
        partial(plain_stats, 'stats', report, note),
    )

    return 0


async def show_graph(daemon: Consultation, options: Namespace) -> int:
    """
    Draw the trends of solves.

    Returns:
        The exit code.

    """
    answer = await daemon.ask(
        'graph.get',
        **selection(options),
        trim=StatisticsTools.normalize_trim(STATS_TRIM),
        series=spell_series(STATS_GRAPH_SERIES[:GRAPH_CONSOLE_LIMIT]),
    )
    if not answer['total']:
        return nothing_saved(options)

    report = cast('GraphReport', answer)
    note = spell_selection(options)
    SCREEN.present(
        partial(draw_trend, report, 'Tendencies', note),
        partial(plain_trend, 'graph', report, note),
    )

    return 0


async def show_cfop(daemon: Consultation, options: Namespace) -> int:
    """
    Show the last layer cases met.

    Returns:
        The exit code.

    """
    with SCREEN.waiting('Aggregating cases…'):
        answer = await daemon.ask(
            'cfop.get',
            **selection(options),
            orientation=CUBE_ORIENTATION,
            trim=StatisticsTools.normalize_trim(STATS_TRIM),
        )
    if not answer['total']:
        return nothing_saved(options)

    report = cast('CfopReport', answer)
    chosen = [
        step for step, only in (('oll', options.oll), ('pll', options.pll))
        if only
    ]
    view = CfopView(
        spell_selection(options), options.cube, chosen or STEPS,
        options.sort, options.order,
    )
    if not steps_met(report, view):
        show_nothing(nothing_met(view), 'term-timer solve -b')
        return 0

    SCREEN.present(
        partial(draw_cfop, report, view), partial(plain_cfop, report, view),
    )

    return 0


async def show_detail(daemon: Consultation, options: Namespace) -> int:
    """
    Show solves, analysed.

    Returns:
        The exit code.

    """
    answers = await asyncio.gather(*(
        daemon.ask(
            'solves.get',
            **selection(options),
            id=solve_id,
            method=options.method,
            orientation=options.orientation,
            disable_rotations=options.disable_rotations,
        )
        for solve_id in options.solves
    ))

    for rank, (solve_id, answer) in enumerate(
            zip(options.solves, answers, strict=True),
    ):
        if not answer['total']:
            return nothing_saved(options)

        if rank:
            SCREEN.present(*parting())

        if answer['solve'] is None:
            SCREEN.present(*notice('bad', f'Invalid solve #{ solve_id }'))
            continue

        solve = Solve(
            **answer['solve'],
            session=answer['session'],
            cube_size=options.cube,
            solve_id=answer['id'],
        )
        if answer['analysis'] is not None:
            learn_analysis(solve, answer['analysis'])

        StatisticsPrinter.detail(
            solve,
            show_highlights=options.show_highlights,
            show_doctor=options.show_doctor,
            show_cube=options.show_cube,
            show_reconstruction=options.show_reconstruction,
            show_tps_graph=options.show_tps_graph,
            show_time_graph=options.show_time_graph,
            show_fluency_graph=options.show_fluency_graph,
            show_recognition_graph=options.show_recognition_graph,
        )

    return 0


def learn_report(report: dict[str, Any]) -> DoctorReport:
    """
    Read a doctor report, whose ranges travelled as lists.

    Returns:
        The report, as the doctor makes it.

    """
    for finding in report['findings']:
        if isinstance(finding['expected_value'], list):
            finding['expected_value'] = tuple(finding['expected_value'])

    return cast('DoctorReport', report)


async def show_doctor(daemon: Consultation, options: Namespace) -> int:
    """
    Diagnose the last solves, compared to the ones before if asked to.

    Returns:
        The exit code.

    """
    with SCREEN.waiting('Diagnosing solves…'):
        answer = await daemon.ask(
            'doctor.get',
            **selection(options),
            method=options.method,
            orientation=CUBE_ORIENTATION,
            window=options.count,
            trend=options.trend,
        )

    note = spell_selection(options)
    if answer['report'] is None:
        show_nothing(
            'No connected solve to diagnose for '
            f'{ cube_name(options.cube) } in { note }.',
            'term-timer solve -b',
        )
        return 1

    if options.method != CUBE_METHOD:
        note += f', method { options.method }'
    report = learn_report(answer['report'])
    former = answer['previous']
    view = DoctorView(
        report, options.cube, f'last { plural(report["total"], "solve") }',
        note, None if former is None else learn_report(former),
        options.count if options.trend else 0,
        # A daemon older than them tells neither the sessions nor the cards
        answer.get('sessions', {}), answer.get('previous_sessions', {}),
        {
            command: review_note(told, datetime.now(UTC))
            for command, told in answer.get('trainings', {}).items()
        },
    )
    SCREEN.present(
        partial(draw_doctor, view), partial(plain_doctor, 'doctor', view),
    )

    return 0


async def show_index(
        daemon: Consultation, options: Namespace,  # ruff: ignore[unused-function-parameter]
) -> int:
    """
    Show every session.

    Returns:
        The exit code.

    """
    answer = await daemon.ask('sessions.list')
    sessions = answer['sessions']
    if not sessions:
        show_nothing('No session yet.', 'term-timer solve')
        return 0

    SCREEN.present(
        partial(draw_sessions, sessions), partial(plain_sessions, sessions),
    )

    return 0


CONSULTATIONS: Final[dict[
    str, Callable[[Consultation, Namespace], Awaitable[int]],
]] = {
    'list': show_list,
    'stats': show_stats,
    'graph': show_graph,
    'cfop': show_cfop,
    'detail': show_detail,
    'doctor': show_doctor,
    'index': show_index,
}


async def tools(command: str, options: Namespace) -> int:
    """
    Ask the daemon what a command shows, and draw it.

    Args:
        command: Name of the command.
        options: Its options.

    Returns:
        Exit code (0 for success, 1 if there is nothing to show).

    """
    try:
        async with Consultation(f'term-timer { command }') as daemon:
            return await CONSULTATIONS[command](daemon, options)
    except ConsultationError as error:
        SCREEN.present(*notice('bad', str(error)))
        return 1
