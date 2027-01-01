"""Words of a finding of the doctor, shared by the terminal and the web."""
from term_timer.doctor import CATEGORY_LABELS
from term_timer.doctor import NORM_HIGH_METRICS
from term_timer.doctor import ZERO_IDEAL_CATEGORIES
from term_timer.doctor import DoctorFinding
from term_timer.formatter import format_metric


def finding_value(finding: DoctorFinding) -> str:
    """
    Write the value a finding has most of the time.

    Args:
        finding: The finding.

    Returns:
        The value, with its unit.

    """
    return format_metric(finding['metric_name'], finding['typical_value'])


def finding_norm(finding: DoctorFinding) -> str:
    """
    Write the value a finding is compared to.

    Args:
        finding: The finding.

    Returns:
        The norm, empty when the ideal is evidently zero.

    """
    if finding['category'] in ZERO_IDEAL_CATEGORIES:
        return ''

    expected = finding['expected_value']
    metric_name = finding['metric_name']
    if isinstance(expected, tuple):
        norm = expected[metric_name in NORM_HIGH_METRICS]
    else:
        norm = expected
    percent = metric_name == 'fluency' or metric_name.endswith('percent')

    return f'{ norm:g}{ "%" if percent else "" }'


def finding_breakdown(finding: DoctorFinding) -> str:
    """
    Write in which steps a finding falls.

    Args:
        finding: The finding.

    Returns:
        The share of each step, the largest first, empty when the finding
        is not split.

    """
    breakdown = finding.get('breakdown', {})
    total = sum(breakdown.values())

    return ' · '.join(
        f'{ step } { seconds / total:.0%}'
        for step, seconds in breakdown.items()
    )


def finding_title(finding: DoctorFinding) -> str:
    """
    Tell a finding in a sentence.

    Args:
        finding: The finding.

    Returns:
        Its label with its typical value, its norm if it has one, and the
        steps where it falls if it is split.

    """
    title = (
        f'{ CATEGORY_LABELS[finding["category"]] }, '
        f'typically { finding_value(finding) }'
    )
    norm = finding_norm(finding)

    if norm:
        title = f'{ title } (norm { norm })'
    breakdown = finding_breakdown(finding)

    return f'{ title }: { breakdown }' if breakdown else title
