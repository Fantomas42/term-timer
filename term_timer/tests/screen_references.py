"""
The screens as they are drawn, written in ``tests/references/``.

A file a screen and a case: the lines at three widths, then the names of
the styles of the second one. The names, not the colours: a theme changes
without changing them. The colours of a cube, which have no name, are not
told.

After a change of what is drawn, write them again, then read the diff::

    python -m term_timer.tests.screen_references
"""
import os
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from collections.abc import Callable
from datetime import date
from functools import partial
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from cubing_algs.vcube import VCube
from rich.style import Style
from rich.text import Text

from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.analysis import draw_analysis
from term_timer.interface.screens.attempts import draw_attempts
from term_timer.interface.screens.battle import Waiting
from term_timer.interface.screens.battle import draw_battle
from term_timer.interface.screens.battle import draw_choice
from term_timer.interface.screens.battle import draw_doubt
from term_timer.interface.screens.battle import draw_fingerprint
from term_timer.interface.screens.battle import draw_go
from term_timer.interface.screens.battle import draw_invitation
from term_timer.interface.screens.battle import draw_lobby
from term_timer.interface.screens.battle import draw_match
from term_timer.interface.screens.battle import draw_pause
from term_timer.interface.screens.battle import draw_under
from term_timer.interface.screens.battle import draw_waiting
from term_timer.interface.screens.battle import draw_watch
from term_timer.interface.screens.cases import CfopView
from term_timer.interface.screens.cases import draw_cases
from term_timer.interface.screens.cases import draw_cfop
from term_timer.interface.screens.cube import CubeReport
from term_timer.interface.screens.cube import draw_connected
from term_timer.interface.screens.daemon import draw_daemon
from term_timer.interface.screens.daily import draw_dailies
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.doctor import DoctorView
from term_timer.interface.screens.doctor import draw_doctor
from term_timer.interface.screens.drill import Drill
from term_timer.interface.screens.drill import Rep
from term_timer.interface.screens.drill import draw_drill
from term_timer.interface.screens.drill import draw_drill_summary
from term_timer.interface.screens.drill import draw_rep
from term_timer.interface.screens.drill import draw_rep_titles
from term_timer.interface.screens.empty import draw_empty
from term_timer.interface.screens.findings import draw_diagnostics
from term_timer.interface.screens.ghosts import draw_ghosts
from term_timer.interface.screens.listing import Search
from term_timer.interface.screens.listing import draw_listing
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.reconstruction import draw_steps
from term_timer.interface.screens.result import draw_commands
from term_timer.interface.screens.result import draw_result
from term_timer.interface.screens.routines import RoutineRow
from term_timer.interface.screens.routines import StepRow
from term_timer.interface.screens.routines import draw_routines
from term_timer.interface.screens.routines import draw_step
from term_timer.interface.screens.running import draw_inspection
from term_timer.interface.screens.running import draw_running
from term_timer.interface.screens.scramble import Applying
from term_timer.interface.screens.scramble import Numbered
from term_timer.interface.screens.scramble import Picture
from term_timer.interface.screens.scramble import draw_applying
from term_timer.interface.screens.scramble import draw_numbered
from term_timer.interface.screens.scramble import scrambling
from term_timer.interface.screens.sessions import draw_sessions
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.interface.screens.solve_graphs import draw_graphs
from term_timer.interface.screens.stats import draw_stats
from term_timer.interface.screens.summary import draw_summary
from term_timer.interface.screens.training import CaseSummary
from term_timer.interface.screens.training import Session
from term_timer.interface.screens.training import Summary
from term_timer.interface.screens.training import draw_session
from term_timer.interface.screens.training import (
    draw_summary as draw_training_summary,
)
from term_timer.interface.screens.training import draw_trained
from term_timer.interface.screens.trend import draw_trend
from term_timer.solve import Solve
from term_timer.stats import DrillStatistics
from term_timer.stats import SolveStatistics
from term_timer.tests import test_interface_screens as screens
from term_timer.tests import test_interface_screens_battle as battle
from term_timer.tests import test_interface_screens_daemon as daemon
from term_timer.tests import test_interface_screens_detail as detail
from term_timer.tests import test_interface_screens_doctor as doctor
from term_timer.tests import test_interface_screens_races as races
from term_timer.tests import test_interface_screens_result as result
from term_timer.tests import test_interface_screens_solving as solving
from term_timer.tests import test_interface_screens_training as training

Draw = Callable[[TerminalTheme, int], list[Text]]

REFERENCES: Final = Path(__file__).parent / 'references'

# One of each kind: under 80 columns, from 80, from 120
WIDTHS: Final = (60, 100, 140)

# The one whose styles are told, once being enough to read a diff
STYLED: Final = 100

COMMAND: Final = 'python -m term_timer.tests.screen_references'

ATTRIBUTES: Final = ('bold', 'dim', 'italic', 'underline', 'strike', 'reverse')

# Where the settings of the user, or of the machine, would come from
FOREIGN: Final = re.compile(r'TERM_TIMER_|CUBING_ALGS_|NO_COLOR$')


class NamedTheme(TerminalTheme):
    """A theme whose styles remember what they were asked as."""

    def style(self, name: str) -> Style:
        """
        Style of a name in a screen.

        Returns:
            The style, and its name.

        """
        return super().style(name) + Style(meta={'name': name})

    def bar_style(self, name: str) -> Style:
        """
        Style of a plain text in the status bar.

        Returns:
            The style, and its name.

        """
        return super().bar_style(name) + Style(meta={'name': name})

    def label(self, name: str) -> Style:
        """
        Style of a tag of the status bar.

        Returns:
            The style, and its name.

        """
        return super().label(name) + Style(meta={'name': f'tag { name }'})


def spell_style(style: Style) -> str:
    """
    Name a style as a screen asks for it.

    Returns:
        Its attributes and its name, empty when it was not named.

    """
    name = style.meta.get('name', '')
    if not name:
        return ''

    return ' '.join((
        *(word for word in ATTRIBUTES if getattr(style, word)), name,
    ))


def spell_styles(line: Text) -> str:
    """
    Tell how each part of a line is written.

    Returns:
        The name of each style, its text between brackets, rules shortened.

    """
    names = [
        spell_style(sum((
            span.style for span in line.spans
            if isinstance(span.style, Style)
            and span.start <= place < span.end
        ), Style.null()))
        for place in range(len(line.plain))
    ]
    parts = []
    for name, places in groupby(range(len(names)), key=names.__getitem__):
        text = ''.join(line.plain[place] for place in places).strip()
        if name and text:
            parts.append(f'{ name }[{ re.sub(r"([─━])\1+", r"\1", text) }]')

    return ' '.join(parts)


def spell_screen(draw: Draw) -> str:
    """
    Write a screen as its reference.

    Args:
        draw: Its drawing.

    Returns:
        The lines at each width, then their styles.

    """
    theme = NamedTheme('nuit', {})
    lines = []
    for width in WIDTHS:
        lines.append(f'=== { width } columns')
        lines.extend(line.plain.rstrip() for line in draw(theme, width))
    lines.append(f'=== styles, { STYLED } columns')
    lines.extend(
        f'{ rank:3} { spell_styles(line) }'.rstrip()
        for rank, line in enumerate(draw(theme, STYLED), 1)
    )

    return '\n'.join(lines) + '\n'


def solve_cases() -> dict[str, Draw]:
    """
    Take the screens telling a solve already done.

    Returns:
        The drawings, by the name of their file.

    """
    solve = detail.sample('whole')
    short = detail.sample('short')
    moved = Solve(
        1_700_000_000, 12 * SECOND, 'R U', PLUS_TWO,
        moves="U'@0 F@300 F'@600 R'@1200",
    )

    return {
        'analysis-whole': partial(draw_analysis, solve, DetailView()),
        'detail-whole': partial(draw_detail, solve, DetailView()),
        'detail-without-moves': partial(
            draw_detail, screens.make_solves(20)[0], DetailView(),
        ),
        'findings-diagnostics': partial(
            draw_diagnostics, solve.diagnostic_items,
        ),
        'reconstruction-whole': partial(draw_steps, solve),
        'reconstruction-skipped': partial(draw_steps, short),
        'solve_graphs-all': partial(draw_graphs, solve, GraphsView()),
        'summary-plus-two': partial(draw_summary, 'Solve #7', moved),
    }


def consultation_cases() -> dict[str, Draw]:
    """
    Take the screens of the consultations.

    Returns:
        The drawings, by the name of their file.

    """
    solves = screens.make_solves(*(20 + rank % 17 for rank in range(110)))
    few = screens.make_solves(10, 0, 12)
    sessions = [
        screens.make_session('default', cube_size=2, total=1, advanced=0),
        screens.make_session('soir'),
        screens.make_session(screens.LONG_NAME, best=0),
    ]
    trend = SolveStatistics(3, solves).graph_report([('ao', 5), ('ao', 12)])
    listing = SolveStatistics(
        3, screens.TestListingScreen().solves(),
    ).listing_report(0, 'date')
    dailies = races.TestDailiesScreen.summary(
        date(2026, 11, 20), 60, date(2027, 1, 18),
    )

    def stats(stack: list[Solve]) -> Draw:
        statistics = SolveStatistics(3, stack)
        return partial(
            draw_stats, statistics.summary_report(), 'Statistics',
            'session soir', statistics.stack_time,
        )

    return {
        'attempts-many': partial(
            draw_attempts,
            races.TestAttemptsScreen.view(20, 0, 10, 15, flags=PLUS_TWO),
        ),
        'cases-cfop': partial(
            draw_cfop, screens.TestCfopScreen.report(),
            CfopView('session soir'),
        ),
        'cases-cards': partial(
            draw_cases, screens.TestCasesScreen().report(), ['filter Dot'],
        ),
        'daemon-outdated': partial(
            draw_daemon, daemon.make_view(managed=True, outdated=True),
        ),
        'daily-two-years': partial(draw_dailies, dailies),
        'doctor-trend': partial(draw_doctor, DoctorView(
            doctor.make_report(*doctor.FINDINGS), 3, 'last 50 solves',
            'all sessions', doctor.PREVIOUS, 50,
            {'soir': 35, 'default': 15}, {'default': 50},
            {
                doctor.PAUSES['command']: (
                    '12 F2L cases to review', 'caution',
                ),
                doctor.RECOGNITION['command']: (
                    'PLL Ua, review in 2 days', 'text',
                ),
            },
        )),
        'doctor-sane': partial(draw_doctor, DoctorView(
            doctor.make_report(), 3, 'last 12 solves', 'all sessions',
        )),
        'empty-solves': partial(
            draw_empty, 'No saved solves for 3x3x3.', 'term-timer solve',
        ),
        'ghosts-library': partial(
            draw_ghosts, races.TestGhostsScreen.GHOSTS, 3, 'session soir',
        ),
        'listing-kinds': partial(
            draw_listing, listing, Search('session soir'),
        ),
        'notice-bad': notice('bad', 'Unreadable file', 'term-timer list')[0],
        'routines-list': partial(
            draw_routines,
            [
                RoutineRow('daily', 5, ''),
                RoutineRow('evening', 12, 'Slow practice\nto lock the rhythm'),
            ],
            '/home/someone/.term_timer/routines',
        ),
        'routines-step': partial(
            draw_step, StepRow(1, 2, 'drill', "R U R' U'", 6),
        ),
        'sessions-two-cubes': partial(draw_sessions, sessions),
        'stats-many': stats(solves),
        'stats-few': stats(few),
        'trend-many': partial(
            draw_trend, trend, 'Tendencies', 'session soir',
        ),
    }


def attempt_cases() -> dict[str, Draw]:
    """
    Take the screens of an attempt, from its scramble to its result.

    Returns:
        The drawings, by the name of their file.

    """
    applying = Applying(
        'Solve #1', solving.MOVES * 5, 'z2', 'Apply the scramble',
        solving.picture(), followed=True, done=2,
        applied='[text]R U[/text] [bold caution]F ▲[/bold caution]',
    )
    scramble = Solve(0, SECOND, "F R U R' U' F' " * 4).scramble
    cube = VCube()
    cube.rotate(scramble)
    running = solving.TestRunning()
    raced = result.FULL._replace(
        records=(), projections=(), target=28 * SECOND,
    )

    return {
        'cube-connected': partial(
            draw_connected,
            CubeReport('GAN12 v1.2', 14, charging=True, gyroscope=True),
        ),
        'scramble-applying': partial(draw_applying, applying, None),
        'scramble-held-wrong': partial(
            draw_applying,
            applying._replace(
                done=0, applied='[bold bad]B[/bold bad]', correction='y',
            ), None,
        ),
        'scramble-applied': partial(
            draw_applying,
            applying._replace(complete=True, outcome='scrambled'), None,
        ),
        'scramble-numbered': partial(draw_numbered, Numbered(
            12, scramble, scrambling(scramble, 3), cube,
        )),
        'running-inspection': partial(draw_inspection, 7.5, 15, '07.50'),
        'running-solving': partial(draw_running, running.view()),
        'running-solved': partial(draw_running, running.view(total=10)),
        'race-solving': partial(
            draw_running, running.view(1, 9.5, 11, target=11),
        ),
        'race-won': partial(
            draw_running, running.view(1, 9.5, 11, total=10, target=11),
        ),
        'result-records': partial(draw_result, result.FULL),
        'result-dnf': partial(draw_result, result.FULL._replace(
            flag=DNF, delta=None, records=(),
        )),
        'result-race': partial(draw_result, raced),
        'result-commands': partial(
            draw_commands, 'Commands #7', result.TestCommandsScreen.TOKENS,
            cubed=True,
        ),
    }


def battle_cases() -> dict[str, Draw]:
    """
    Take the screens of a battle.

    Returns:
        The drawings, by the name of their file.

    """
    return {
        'battle-invitation': partial(
            draw_invitation, battle.LINK, battle.FINGERPRINT, 'K7QM',
        ),
        'battle-fingerprint': partial(draw_fingerprint, battle.FINGERPRINT),
        'battle-lobby': partial(draw_lobby, battle.LOBBY),
        'battle-choice': partial(draw_choice, ['Bob', 'Bot 30']),
        'battle-doubt': partial(draw_doubt, battle.DOUBT),
        'battle-scrambling': partial(
            draw_under, battle.SCRAMBLERS, solving=False,
            left='12s left to scramble',
        ),
        'battle-go': partial(draw_go, 6.2, 15, '06.20'),
        'battle-held': partial(
            draw_go, 6.2, 15, '06.20', held='waiting for Bob, 42s left',
        ),
        'battle-waiting': partial(draw_waiting, Waiting(
            'You are the first, 00:26.520', battle.SOLVERS, solving=True,
            left='58s left to solve',
        )),
        'battle-watch': partial(draw_watch, battle.WATCHED, battle.CLOCK),
        'battle-pause': partial(draw_pause, 7, 10),
        'battle-match': partial(draw_match, battle.MATCH),
        'battle-end': partial(draw_battle, battle.BATTLE),
    }


def practice_cases() -> dict[str, Draw]:
    """
    Take the screens of a training and of a drill.

    Returns:
        The drawings, by the name of their file.

    """
    cube = VCube()
    cube.rotate("R U R' U'")
    algorithm = "R U R' U'"
    reps = [
        Rep(1, SECOND, 4, 100, None, SECOND),
        Rep(2, 2 * SECOND, 2, 61, SECOND, SECOND),
        Rep(3, SECOND // 2, 8, 0, -SECOND, SECOND),
    ]

    def draw_reps(theme: TerminalTheme, width: int) -> list[Text]:
        return [
            *draw_rep_titles(theme, width),
            *(line for rep in reps for line in draw_rep(rep, theme, width)),
        ]

    return {
        'drill-limits': partial(
            draw_drill, Drill(algorithm, 4, 12, 90, cubed=True),
        ),
        'drill-reps': draw_reps,
        'drill-summary': partial(draw_drill_summary, DrillStatistics(
            [2 * SECOND, SECOND, 3 * SECOND], [4.0, 8.0, 2.0], [80, 60, 70],
            qtm=8,
        ), algorithm),
        'training-session': partial(draw_session, Session(
            'CFOP/PLL', [('Pool', '3 cases, 21 in all'), ('Filter', 'dot')],
            free_play=True,
        )),
        'training-case': partial(draw_applying, Applying(
            'PLL Rb #1', ('R', "U'", 'F2'), 'z2', 'Apply the scramble',
            Picture(cube, None, '', 'pll'), followed=True, done=1,
            applied='[text]R[/text]', case=training.CASE,
        ), None),
        'training-trained': partial(draw_trained, training.TRAINED),
        'training-by-hand': partial(draw_trained, training.TRAINED._replace(
            rated=None, question='Rate it:',
        )),
        'training-summary': partial(draw_training_summary, Summary(
            'CFOP/PLL', 3, 10 * SECOND, 3 * SECOND, 2 * SECOND, 4 * SECOND,
            [
                CaseSummary(
                    'PLL Rb', 'R-PLL b', 'http://x/', 2, 3 * SECOND,
                    2 * SECOND, training.STABLE,
                ),
                CaseSummary('PLL E', '', '', 1, 4 * SECOND, 4 * SECOND, None),
            ], 1,
        )),
    }


def write_here(directory: Path) -> None:
    """Write every reference, with the settings of this process."""
    cases = {
        **solve_cases(), **consultation_cases(), **attempt_cases(),
        **battle_cases(),
        **practice_cases(),
    }
    for name, draw in cases.items():
        (directory / f'{ name }.txt').write_text(
            spell_screen(draw), encoding='utf-8',
        )


def write_apart(directory: Path) -> None:
    """Write every reference in a process knowing no setting of the user."""
    with TemporaryDirectory() as home:
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-m', __spec__.name, str(directory)],
            env={
                **{
                    name: value for name, value in os.environ.items()
                    if not FOREIGN.match(name)
                },
                'TERM_TIMER_HOME': home, 'TZ': 'UTC',
                # A cube is drawn in letters where colours are missing
                'COLORTERM': 'truecolor',
            },
            check=True, timeout=60,
        )


def main() -> None:
    """Write the references again, those of no case being removed."""
    if len(sys.argv) > 1:
        write_here(Path(sys.argv[1]))
        return

    REFERENCES.mkdir(exist_ok=True)
    with TemporaryDirectory() as made:
        write_apart(Path(made))
        written = {
            path.name: path.read_bytes() for path in Path(made).iterdir()
        }
    for path in REFERENCES.glob('*.txt'):
        if path.name not in written:
            path.unlink()
    for name, content in written.items():
        (REFERENCES / name).write_bytes(content)


if __name__ == '__main__':
    main()
