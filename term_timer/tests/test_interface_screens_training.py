"""Tests for the screens of a training."""
import re
import unittest
from functools import partial
from typing import Final

from cubing_algs.vcube import VCube
from fsrs import Rating

from term_timer.constants import DNF
from term_timer.constants import SECOND
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.interface.design.bricks.text import HARD_SPACE
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.result import Figures
from term_timer.interface.screens.result import Record
from term_timer.interface.screens.result import Result
from term_timer.interface.screens.scramble import Applying
from term_timer.interface.screens.scramble import Picture
from term_timer.interface.screens.scramble import draw_applying
from term_timer.interface.screens.scramble import plain_applying
from term_timer.interface.screens.training import CardView
from term_timer.interface.screens.training import CaseSummary
from term_timer.interface.screens.training import CaseView
from term_timer.interface.screens.training import Rated
from term_timer.interface.screens.training import Session
from term_timer.interface.screens.training import Summary
from term_timer.interface.screens.training import Trained
from term_timer.interface.screens.training import draw_case
from term_timer.interface.screens.training import draw_session
from term_timer.interface.screens.training import draw_summary
from term_timer.interface.screens.training import draw_trained
from term_timer.interface.screens.training import penalty
from term_timer.interface.screens.training import plain_case
from term_timer.interface.screens.training import plain_session
from term_timer.interface.screens.training import plain_summary
from term_timer.interface.screens.training import plain_trained
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase
from term_timer.tests.test_interface_screens_result import words

LATE: Final = CardView(
    'Relearning', '1/2', 'overdue 73 days', 'bad', 153.3, 2.9,
)
STABLE: Final = CardView(
    'Stable', due='in 327 days', stability=326.9, difficulty=3.1,
)

CASE: Final = CaseView(
    'PLL Rb', 'R-PLL b', 'http://localhost/academy/CFOP/PLL/Rb/', 16, LATE,
    'Review · 6 due (3 relearning)', 2 * SECOND, 3 * SECOND, 0,
    ('↘ +40%', 'trend-down'), 'z2',
    "[pre-auf]U[/pre-auf] [sexy-move]R U R' U'[/sexy-move] F2", 'http://alg/',
)

BREAKDOWN: Final = RatingBreakdown(
    rating=Rating.Hard, time_s=3.63, executed_qtm=16, missed_qtm=0,
    pauses=2, tps=4.41, score=1.58, tps_ref=4.9, time_soft=5.5,
    tps_pen=0.33, pause_pen=1.25, reference_qtm=14, forced=True, floored=True,
)

RESULT: Final = Result(
    'PLL Rb #1', 3 * SECOND, delta=-SECOND,
    averages=[('ao5', 4 * SECOND), ('ao7', 0)],
    records=[Record('ao5', 4 * SECOND, 5 * SECOND)],
    figures=Figures([('13 HTM', 'htm'), ('2 pauses', 'caution')], '', ''),
)

TRAINED: Final = Trained(
    RESULT, ('↗', 'trend-up'),
    [('OLL', "R U R'"), ('PLL', "F U F' [comment]// +1 pre-AUF[/comment]")],
    Rated('Hard', LATE, STABLE, BREAKDOWN),
)


class TestCaseScreen(ScreenTestCase):
    """A case and its scramble."""

    def test_case(self) -> None:
        """Its card, its times and its solution are at every width."""
        cube = VCube()
        cube.rotate("R U R' U'")
        view = Applying(
            'PLL Rb #1', ('R', "U'", 'F2'), 'z2', 'Apply the scramble',
            Picture(cube, None, '', 'pll'), followed=True, done=1,
            applied='[text]R[/text]', case=CASE,
        )
        drawn = self.draw_all(partial(draw_applying, view, None))
        for width, text in drawn.items():
            self.assertNotIn(HARD_SPACE, text)
            found = words(text)
            for part in (
                    'PLL Rb #1 R-PLL b', 'Focus Review · 6 due (3 relearning)',
                    'Relearning 1/2', 'overdue 73 days', '153.3 days', '2.9',
                    '#16', '2.00', '3.00 ↘ +40%', 'DNF',
                    "Solution z2 U R U R' U' F2 View ↗", "Scramble z2 R U' F2",
            ):
                self.assertIn(part, found, width)

        # The cube leaves first, the card taking its place
        lower = draw_applying(view, 14, current_theme(), 100)
        self.assertLessEqual(len(lower), 14)
        self.assertIn('overdue 73 days', '\n'.join(map(str, lower)))

        lines = plain_applying(view)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        for line in (
                'State       Relearning 1/2', 'Best        2.00',
                'Ao5         3.00 down +40%', 'Ao12        DNF',
                "Solution    z2 U R U R' U' F2",
                'Page        http://localhost/academy/CFOP/PLL/Rb/',
        ):
            self.assertIn(line, lines)

    def test_new_case(self) -> None:
        """Nothing is made up of a case never trained."""
        for card, told in ((CardView(), 'New to evaluate'), (None, '')):
            view = Applying(
                'F2L 01 #1', ('R',), case=CaseView('F2L 01', card=card),
            )
            for text in self.draw_all(
                    partial(draw_applying, view, None),
            ).values():
                self.assertIn(told, text)
                self.assertIn('#1', text)
                for word in ('Best', 'Ao5', 'Due', 'Solution', 'Stability'):
                    self.assertNotIn(word, text)
                self.assertEqual('State' in text, bool(card))

    def test_bare_solution(self) -> None:
        """A solution goes without a rotation and without a page."""
        view = CASE._replace(rotation='', solution_page='')
        whole = '\n'.join(self.draw_all(
            partial(draw_case, CASE, []),
        ).values())
        bare = '\n'.join(self.draw_all(
            partial(draw_case, view, []),
        ).values())
        self.assertIn('z2', whole)
        self.assertIn('View', whole)
        self.assertNotIn('z2', bare)
        self.assertNotIn('View', bare)
        self.assertIn("R U R' U'", bare.replace(HARD_SPACE, ' '))

        unknown = plain_case(CASE._replace(solution=''))
        self.assertNotIn('Solution', dict(unknown))


class TestTrainedScreen(ScreenTestCase):
    """What an attempt on a case is worth."""

    def test_full(self) -> None:
        """Nothing is lost, whatever the width."""
        drawn = self.draw_all(partial(draw_trained, TRAINED))
        for width, text in drawn.items():
            self.assertNotIn(HARD_SPACE, text)
            found = words(text)
            for part in (
                    'Hard', 'Duration 00:03.000 -1.00 Ao5 00:04.000',
                    'Ao7 DNF', '↗', 'Best Ao5 00:04.000 -1.00',
                    'Executed 13 HTM 2 pauses', "OLL R U R'",
                    "PLL F U F' // +1 pre-AUF",
                    'Relearning → Stable', 'review in 327 days',
                    'stability 326.9 days +173.6', 'difficulty 3.1 +0.2',
                    'ref 4.9, /1.5 +0.33', 'over solution → Again',
                    'Score 1.58', '●', 'Floored Again → Hard',
            ):
                self.assertIn(part, found, width)

        lines = plain_trained(TRAINED)
        plain = '\n'.join(lines)
        self.assertNotRegex(plain, DRAWN)
        self.assertEqual(lines[0], '# PLL Rb #1, result')
        self.assertRegex(plain, r'Trend +up\n')
        self.assertRegex(plain, r'Rating +Hard, Relearning → Stable, review')
        self.assertRegex(plain, r'\nTPS +4\.41 +ref 4\.9, /1\.5 +\+0\.33')
        self.assertIn('Floored Again', plain)

    def test_by_hand(self) -> None:
        """The four ratings are offered, a failure having none."""
        asked = TRAINED._replace(rated=None, question='Rate it:')
        for text in self.draw_all(partial(draw_trained, asked)).values():
            self.assertIn('to rate', text)
            self.assertIn('Rate it:', text)
            for name in ('1 Again', '2 Hard', '3 Good', '4 Easy'):
                self.assertIn(name, text)

        failed = Trained(
            Result('PLL Rb #1', 3 * SECOND, DNF), rated=Rated(
                'Again', CardView(), CardView('Learning', due='in 2 minutes'),
            ),
        )
        for text in self.draw_all(partial(draw_trained, failed)).values():
            self.assertRegex(text.split('\n')[0], DNF)
            self.assertIn('New → Learning', text)
            self.assertNotIn('Card', text)

    def test_penalties(self) -> None:
        """Nothing is never less than nothing."""
        for value, told in (
                (0.33, ('+0.33', 'caution')), (0.0, ('+0.00', 'good')),
                (-0.0, ('+0.00', 'good')), (-0.1, ('-0.10', 'good')),
        ):
            with self.subTest(value=value):
                self.assertEqual(penalty(value), told)

    def test_not_rated(self) -> None:
        """An attempt neither rated nor to rate tells how fast it was."""
        view = TRAINED._replace(rated=None, trend=('', ''))
        for width, text in self.draw_all(
                partial(draw_trained, view),
        ).items():
            with self.subTest(width=width):
                self.assertNotIn('Hard', text)
                self.assertNotIn('to rate', text)

        lines = plain_trained(
            view._replace(result=RESULT._replace(figures=None)),
        )
        self.assertNotIn('Trend', '\n'.join(lines))
        self.assertNotIn('Executed', '\n'.join(lines))


class TestSessionScreens(ScreenTestCase):
    """How a session opens and ends."""

    def test_session(self) -> None:
        """What is trained, and what restricts it."""
        view = Session(
            'CFOP/PLL', [('Pool', '3 cases, 21 in all'), ('Filter', 'dot')],
            free_play=True,
        )
        for text in self.draw_all(partial(draw_session, view)).values():
            for part in ('CFOP/PLL', '3 cases, 21 in all', 'free play'):
                self.assertIn(part, text)
        self.assertEqual(plain_session(view), [
            '# train, CFOP/PLL, free play',
            'Pool    3 cases, 21 in all', 'Filter  dot',
        ])

    def test_summary(self) -> None:
        """A table tells the cases, when there are several."""
        cases = [
            CaseSummary(
                'PLL Rb', 'R-PLL b', 'http://x/', 2, 3 * SECOND, 2 * SECOND,
                STABLE,
            ),
            CaseSummary('PLL E', '', '', 1, 4 * SECOND, 4 * SECOND, None),
        ]
        for shown, updated in ((cases, 1), (cases[:1], 0)):
            view = Summary(
                'CFOP/PLL', 3, 10 * SECOND, 3 * SECOND, 2 * SECOND,
                4 * SECOND, shown, updated,
            )
            several = len(shown) > 1
            for text in self.draw_all(partial(draw_summary, view)).values():
                self.assertIn('00:10.000', text)
                self.assertEqual('1 card updated' in text, several)
                self.assertEqual('in 327 days' in text, several)
                self.assertEqual(
                    bool(re.search(r'PLL E .*New +—', text)), several,
                )
            plain = '\n'.join(plain_summary(view))
            self.assertNotRegex(plain, DRAWN)
            self.assertEqual('R-PLL b' in plain, several)
            self.assertEqual('Cards updated' in plain, several)


if __name__ == '__main__':
    unittest.main()
