"""Screen of the doctor: what a window of solves loses, and where to start."""
from collections.abc import Mapping
from math import inf
from math import sqrt
from types import MappingProxyType
from typing import Final
from typing import NamedTuple
from typing import cast

from rich.text import Text

from term_timer.annotations import DoctorReport
from term_timer.doctor import CATEGORY_LABELS
from term_timer.doctor import DoctorFinding
from term_timer.doctor import group_doctor_findings
from term_timer.formatter import cube_name
from term_timer.formatter import plural
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.finding import Severity
from term_timer.interface.design.bricks.finding import finding_place
from term_timer.interface.design.bricks.finding import severity_tag
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import spread
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.plain import plain
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.doctor import finding_breakdown
from term_timer.interface.doctor import finding_norm
from term_timer.interface.doctor import finding_value
from term_timer.interface.screens.detail import plain_blocks
from term_timer.interface.screens.findings import SENTENCE_END
from term_timer.interface.screens.findings import place_name

# Width from which what to start with has a frame of its own, on the right
LARGE_WIDTH: Final = 120

# Share of a large screen the findings take, and what they need at least to
# hold on a line each
FINDINGS_SHARE: Final = 0.6
FINDINGS_WIDTH: Final = 84

# Findings to start with
FOCUS_COUNT: Final = 3

# Standard errors a gap has to exceed, or chance alone may explain it
TREND_ERRORS: Final = 2

NO_ISSUE: Final = 'No issue detected, sane solves!'


def spell_sessions(sessions: Mapping[str, int]) -> str:
    """
    Tell how many solves each session gave.

    Returns:
        The names with their counts.

    """
    return ' · '.join(f'{ name } { count }' for name, count in sessions.items())


def cost_variance(item: DoctorFinding | None, total: int) -> float:
    """
    Tell how uncertain the cost of a finding is.

    Args:
        item: The finding, None when nothing was found.
        total: The solves diagnosed.

    Returns:
        The variance of its average cost, infinite when it is not known: a
        single solve, or a daemon older than the deviation.

    """
    if total < 2:
        return inf
    if item is None:
        return 0.0

    return float(item.get('impact_deviation', inf)) ** 2 / total


class DoctorView(NamedTuple):
    """
    A diagnosis, and what it is about.

    Attributes:
        report: The findings, the costliest first.
        cube_size: The cube.
        subject: The solves diagnosed, ``last 50 solves``.
        note: Where they come from, empty to tell nothing.
        previous: The same for the solves before, None without a trend.
        window: Solves asked for in the comparison, 0 when none was asked:
            a shorter one is then told.
        sessions: Solves each session gave, the largest first, empty when
            there is nothing to say of them.
        former_sessions: The same for the solves before.
        reviews: What the trainer says of each command, and the name of its
            colour.

    """

    report: DoctorReport
    cube_size: int
    subject: str
    note: str = ''
    previous: DoctorReport | None = None
    window: int = 0
    sessions: Mapping[str, int] = MappingProxyType({})
    former_sessions: Mapping[str, int] = MappingProxyType({})
    reviews: Mapping[str, tuple[str, str]] = MappingProxyType({})

    @property
    def mixture(self) -> str:
        """Where the solves come from, empty when it is a single session."""
        return spell_sessions(self.sessions) if len(self.sessions) > 1 else ''

    @property
    def slow_pairs(self) -> str:
        """The pairs of the F2L standing out, empty when none does."""
        # A daemon older than the pairs does not tell them
        return ' · '.join(
            f'F2L { item["pair"] } { item["phase"] } +{ item["gap"]:.2f}s'
            for item in self.report.get('pairs', [])
        )

    @property
    def priors(self) -> dict[tuple[str, str], DoctorFinding]:
        """The findings of the solves before, by place and category."""
        if self.previous is None:
            return {}

        return {
            (item['location'], item['category']): item
            for item in self.previous['findings']
        }

    @property
    def resolved(self) -> str:
        """What was found before and is not any more."""
        now = {
            (item['location'], item['category'])
            for item in self.report['findings']
        }

        return ' · '.join(
            f'{ CATEGORY_LABELS[item["category"]] } '
            f'({ place_name(item["location"]) })'
            for key, item in self.priors.items()
            if key not in now and self.moved(None, item)
        )

    @property
    def remark(self) -> str:
        """Why the trend is missing, or worth less than expected."""
        if not self.window:
            return ''
        if self.previous is None:
            return 'No previous window to compare with.'

        told = []
        if self.previous['total'] < self.window:
            told.append(
                'Trend compared against '
                f'{ plural(self.previous["total"], "solve") } only.',
            )
        if set(self.sessions) != set(self.former_sessions):
            told.append(
                'The window before has other sessions: '
                f'{ spell_sessions(self.former_sessions) }.',
            )

        return ' '.join(told)

    def moved(
            self, item: DoctorFinding | None, prior: DoctorFinding | None,
    ) -> bool:
        """
        Tell if a cost changed by more than chance alone explains.

        Args:
            item: The finding now, None when it is not there.
            prior: The same before, None when it was not there.

        Returns:
            True past the noise of both windows.

        """
        if self.previous is None:
            return False

        now = item['impact_per_solve'] if item else 0.0
        before = prior['impact_per_solve'] if prior else 0.0
        noise = sqrt(
            cost_variance(item, self.report['total'])
            + cost_variance(prior, self.previous['total']),
        )

        return abs(now - before) > TREND_ERRORS * noise

    def trend(self, item: DoctorFinding) -> tuple[str, str, str]:
        """
        Compare the cost of a finding to the one it had before.

        Args:
            item: The finding.

        Returns:
            The sign and the gap, both empty without a trend, and the name
            of their colour.

        """
        if self.previous is None:
            return '', '', 'dim'

        prior = self.priors.get((item['location'], item['category']))
        if not self.moved(item, prior):
            return '', '=', 'trend-flat'
        if prior is None:
            return '', 'new', 'trend-down'

        delta = item['impact_per_solve'] - prior['impact_per_solve']
        if delta > 0:
            return '▲ ', f'{ delta:+.2f}', 'trend-down'

        return '▼ ', f'{ delta:+.2f}', 'trend-up'


def draw_places(
        view: DoctorView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the findings by place, a line each if they all fit on one.

    Returns:
        The lines, none wider than asked.

    """
    groups = group_doctor_findings(view.report['findings'])
    rows = {
        id(item): (
            severity_tag(theme, cast('Severity', str(item['severity']))),
            paint(theme, (CATEGORY_LABELS[item['category']], 'text')),
            paint(theme, (finding_value(item), 'text')),
            paint(theme, (
                f'norm { finding_norm(item) }' if finding_norm(item) else '',
                'dim',
            )),
            paint(theme, (f'{ item["impact_per_solve"]:.2f}s', 'bold text')),
            paint(theme, (f'{ item["frequency"]:.0%}', 'dim')),
            trend_text(view, item, theme),
        )
        for group in groups for item in group['findings']
    }
    sizes = [
        max(cell.cell_len for cell in column)
        for column in zip(*rows.values(), strict=True)
    ]
    used = [index for index, size in enumerate(sizes) if size]
    single = sum(sizes) + len(used) - 1 <= width

    lines: list[Text] = []
    for group in groups:
        if lines:
            lines.append(Text())
        lines.extend(finding_place(
            theme, place_name(group['location']),
            f'{ group["impact_per_solve"]:.2f}s/solve',
            width, group['command'],
        ))
        for item in group['findings']:
            row = rows[id(item)]
            if single:
                line = Text(' ').join(
                    # The value, the cost and the frequency are numbers
                    align(row[index], sizes[index], right=index in {2, 4, 5})
                    for index in used
                )
                line.rstrip()
                lines.append(line)
                continue
            severity, label, value, norm, cost, frequency, trend = row
            lines.extend(spread(
                Text.assemble(severity, ' ', label), cost, width, 2,
            ))
            lines.extend(spread(
                paint(
                    theme, '  ', value,
                    *((' (', 'dim'), norm, (')', 'dim')) if norm else (),
                    (' · on ', 'dim'), frequency, (' of solves', 'dim'),
                ),
                trend, width, 2,
            ))

    return lines


def trend_text(
        view: DoctorView, item: DoctorFinding, theme: TerminalTheme,
) -> Text:
    """
    Colour the trend of a finding.

    Returns:
        The text, empty without a trend.

    """
    sign, gap, name = view.trend(item)

    return paint(theme, (f'{ sign }{ gap }', name))


def draw_focus(
        view: DoctorView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what to start with: the costliest findings, and what to do.

    Returns:
        The lines, none wider than asked.

    """
    lines: list[Text] = []
    for rank, item in enumerate(view.report['findings'][:FOCUS_COUNT], 1):
        if lines:
            lines.append(Text())
        lines.extend(spread(
            paint(
                theme, (f'{ rank } ', 'bold accent'),
                (CATEGORY_LABELS[item['category']], 'bold text'),
                (' in ', 'dim'), (place_name(item['location']), 'bold examen'),
            ),
            paint(theme, (
                f'{ item["impact_per_solve"]:.2f}s/solve', 'bold text',
            )),
            width, 2,
        ))
        if finding_breakdown(item):
            lines.extend(wrap(
                paint(theme, '  ', (finding_breakdown(item), 'text')),
                width, 2,
            ))
        for advice in SENTENCE_END.split(item['recommendation']):
            lines.extend(wrap(paint(theme, '  ', (advice, 'dim')), width, 2))
        if item['command']:
            lines.extend(wrap(
                paint(
                    theme, ('  → ', 'accent'), (item['command'], 'link'),
                ),
                width, 4,
            ))
        review, colour = view.reviews.get(item['command'], ('', ''))
        if review:
            lines.extend(wrap(
                paint(theme, '    ', (review, colour)), width, 4,
            ))

    return lines


def draw_doctor(
        view: DoctorView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a diagnosis, then what to start with.

    Args:
        view: The diagnosis.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    findings = view.report['findings']
    large = width >= LARGE_WIDTH and bool(findings)
    left = max(int(width * FINDINGS_SHARE), FINDINGS_WIDTH) if large else width
    sides = width >= STANDARD_WIDTH
    room = inner(left, sides=sides)

    body = (
        draw_places(view, theme, room) if findings
        else message(theme, 'good', paint(theme, (NO_ISSUE, 'text')), room)
    )
    if view.slow_pairs:
        body += [Text(), *wrap(
            paint(
                theme, ('Slower than the other pairs ', 'dim'),
                (view.slow_pairs, 'text'),
            ),
            room, 2,
        )]
    if view.mixture:
        body += [Text(), *wrap(
            paint(theme, ('Sessions ', 'dim'), (view.mixture, 'text')),
            room, 2,
        )]
    if view.resolved:
        body += [Text(), *wrap(
            paint(theme, ('✦ Resolved ', 'good'), (view.resolved, 'text')),
            room, 2,
        )]
    if view.remark:
        body += [Text(), *message(
            theme, 'none' if view.previous is None else 'caution',
            paint(theme, (view.remark, 'text')), room,
        )]

    right = width - left - 1 if large else width
    focus = draw_focus(view, theme, inner(right, sides=sides))
    if large:
        height = max(len(body), len(focus))
        body += [Text()] * (height - len(body))
        focus += [Text()] * (height - len(focus))

    told = [
        *([view.note] if view.note else []),
        *(['cost per solve', 'share of solves'] if findings else []),
        *(['trend'] if findings and view.previous is not None else []),
    ]
    frames = [frame(
        theme,
        paint(
            theme, ('Doctor', 'bold text'),
            (f' { cube_name(view.cube_size) }', 'dim'),
        ),
        body, left,
        state=paint(theme, (view.subject, 'dim')),
        foot=paint(theme, (' · '.join(told), 'dim')),
        dot='caution' if findings else 'good',
        sides=sides,
    )]
    if focus:
        frames.append(frame(
            theme, paint(theme, ('Focus', 'bold text')), focus, right,
            colour='accent', sides=sides,
        ))

    if large:
        return beside(frames, width, gap=1)

    return [line for lines in frames for line in lines]


def plain_doctor(command: str, view: DoctorView) -> list[str]:
    """
    Write a diagnosis for a file.

    Args:
        command: What was run, or what the diagnosis closes.
        view: The diagnosis.

    Returns:
        A line a finding, then a line a place, then what to start with.

    """
    findings = view.report['findings']
    groups = group_doctor_findings(findings)
    details = [cube_name(view.cube_size), view.subject]
    if view.note:
        details.insert(1, view.note)

    def compared(item: DoctorFinding) -> str:
        _, gap, _ = view.trend(item)

        return f'{ gap }s' if gap[-1:].isdigit() else gap

    trend = view.previous is not None
    found = plain_table(
        [
            Column('Place'), Column('Severity'), Column('Finding'),
            Column('Typical', right=True), Column('Norm', right=True),
            Column('Cost', right=True), Column('Solves', right=True),
            *([Column('Trend', right=True)] if trend else []),
        ],
        [
            [
                place_name(group['location']), str(item['severity']),
                CATEGORY_LABELS[item['category']], finding_value(item),
                finding_norm(item), f'{ item["impact_per_solve"]:.2f}s',
                f'{ item["frequency"]:.0%}',
                *([compared(item)] if trend else []),
            ]
            for group in groups for item in group['findings']
        ],
    )
    places = plain_table(
        [Column('Place'), Column('Cost', right=True), Column('Command')],
        [
            [
                place_name(group['location']),
                f'{ group["impact_per_solve"]:.2f}s', group['command'],
            ]
            for group in groups
        ],
    )
    focus: list[str] = []
    for rank, item in enumerate(findings[:FOCUS_COUNT], 1):
        title = CATEGORY_LABELS[item['category']]
        place = place_name(item['location'])
        run = f', { item["command"] }' if item['command'] else ''
        focus.append(plain(
            f'Focus { rank }: { title } @ { place }, '
            f'{ item["impact_per_solve"]:.2f}s{ run }',
        ))
        if finding_breakdown(item):
            focus.append(f'  { finding_breakdown(item) }')
        focus.extend(
            f'  { plain(advice) }'
            for advice in SENTENCE_END.split(item['recommendation'])
        )
        review, _ = view.reviews.get(item['command'], ('', ''))
        if review:
            focus.append(f'  { review }')

    return [
        plain_heading(command, *details),
        *plain_blocks(
            found if findings else [NO_ISSUE],
            places if findings else [],
            (
                [f'Slower than the other pairs: { view.slow_pairs }']
                if view.slow_pairs else []
            ),
            [f'Sessions: { view.mixture }'] if view.mixture else [],
            [f'Resolved: { view.resolved }'] if view.resolved else [],
            [view.remark] if view.remark else [],
            focus,
        ),
    ]
