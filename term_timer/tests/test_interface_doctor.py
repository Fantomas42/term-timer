"""Tests for the words of a finding of the doctor."""
import unittest
from typing import cast

from term_timer.doctor import DiagnosticCategory
from term_timer.doctor import DiagnosticSeverity
from term_timer.doctor import DoctorFinding
from term_timer.interface.doctor import finding_title


def make_finding(**overrides: object) -> DoctorFinding:
    """
    Build a minimal doctor finding.

    Args:
        overrides: Finding fields to override.

    Returns:
        A finding with the given attributes.

    """
    finding: dict[str, object] = {
        'location': 'global',
        'category': DiagnosticCategory.EXECUTION_PAUSES,
        'metric_name': 'execution_pause_percent',
        'severity': DiagnosticSeverity.CRITICAL,
        'count': 5,
        'frequency': 0.5,
        'impact_per_solve': 3.0,
        'impact_deviation': 0.5,
        'typical_value': 20.0,
        'expected_value': (10.0, 15.0),
        'recommendation': 'Practice slow solves. Never stop turning.',
        'command': '',
    }
    finding.update(overrides)

    return cast('DoctorFinding', finding)


class TestFindingTitle(unittest.TestCase):
    """A finding in a sentence, on the web as in the terminal."""

    def test_title(self) -> None:
        """The norm is the bound to reach, and is told with its unit."""
        for overrides, expected in (
                ({}, 'Pauses, typically 20.0% (norm 10%)'),
                (
                    {'breakdown': {'F2L': 1.5, 'Cross': 0.5}},
                    (
                        'Pauses, typically 20.0% (norm 10%): '
                        'F2L 75% · Cross 25%'
                    ),
                ),
                (
                    {
                        'category': DiagnosticCategory.RECOGNITION_SLOW,
                        'metric_name': 'step_recognition_percent',
                        'typical_value': 31.0,
                        'expected_value': (5.0, 10.0),
                    },
                    'Recognition, typically 31.0% (norm 10%)',
                ),
                (
                    {
                        'category': DiagnosticCategory.EXECUTION_SPEED,
                        'metric_name': 'tps',
                        'typical_value': 2.1,
                        'expected_value': 2.5,
                    },
                    'Turning speed, typically 2.10 TPS (norm 2.5)',
                ),
                (
                    {
                        'category': DiagnosticCategory.AUFS_EXCESSIVE,
                        'metric_name': 'aufs',
                        'typical_value': 7.0,
                        'expected_value': (0.0, 6.0),
                    },
                    'AUF adjustments, typically 7 QTM',
                ),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(
                    finding_title(make_finding(**overrides)), expected,
                )
