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


def finding_title(finding: DoctorFinding) -> str:
    """
    Tell a finding in a sentence.

    Args:
        finding: The finding.

    Returns:
        Its label with its typical value, and its norm if it has one.

    """
    title = (
        f'{ CATEGORY_LABELS[finding["category"]] }, '
        f'typically { finding_value(finding) }'
    )
    norm = finding_norm(finding)

    return f'{ title } (norm { norm })' if norm else title
