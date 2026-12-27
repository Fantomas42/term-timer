"""Tests for the screens of a battle."""
import unittest
from functools import partial
from typing import Final

from term_timer.constants import SECOND
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.battle import BattleView
from term_timer.interface.screens.battle import Clock
from term_timer.interface.screens.battle import Condition
from term_timer.interface.screens.battle import Doubt
from term_timer.interface.screens.battle import Lobby
from term_timer.interface.screens.battle import Mark
from term_timer.interface.screens.battle import MatchView
from term_timer.interface.screens.battle import Rival
from term_timer.interface.screens.battle import Score
from term_timer.interface.screens.battle import Seat
from term_timer.interface.screens.battle import Standing
from term_timer.interface.screens.battle import Verdict
from term_timer.interface.screens.battle import Waiting
from term_timer.interface.screens.battle import Watched
from term_timer.interface.screens.battle import WatchView
from term_timer.interface.screens.battle import Who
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
from term_timer.interface.screens.battle import plain_battle
from term_timer.interface.screens.battle import plain_fingerprint
from term_timer.interface.screens.battle import plain_invitation
from term_timer.interface.screens.battle import plain_match
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase

FINGERPRINT: Final = '9f2c61d07be84a35c1d2f09a6b7e4418'

LINK: Final = f'tt-arena://192.168.1.20:5344/K7QM?fp={ FINGERPRINT }'

ANN: Final = Who('Ann', mine=True)
BOB: Final = Who('Bob')
BOT: Final = Who('Bot 30', roles=('bot',))

# As long as an arena takes, and nothing of a tag
LONG: Final = Who('[bold]WWWWWWWWWWWW[/bold]')

GOOD: Final = Condition('good', 'verified')

LOBBY: Final = Lobby(
    'K7QM', '5 matches, inspection 15s, pause 10s, best Ao5 wins',
    (
        Seat(
            ANN._replace(roles=('you', 'host')), 'WeiLong V10',
            Condition('good', 'ready'),
        ),
        Seat(BOB, '', Condition('none', 'no cube')),
        Seat(LONG, 'GAN 12 ui', Condition('bad', 'away')),
        Seat(BOT, 'Bot', Condition('good', 'ready')),
    ),
    'It starts by itself once everyone is ready.',
)

DOUBT: Final = Doubt(
    'Match 2', 'Bob', int(6.04 * SECOND),
    'suspect: too regular, solution of a solver', ranked=True,
)

SCRAMBLERS: Final = (
    Rival(BOB, done=7, total=20),
    Rival(LONG, Condition('bad', 'not scrambled in time')),
    Rival(BOT, Condition('good', 'scrambled')),
)

SOLVERS: Final = (
    Rival(
        BOB, step='F2L 2', colour='step-f2l-even',
        time=int(7.65 * SECOND), gap=int(-0.42 * SECOND),
    ),
    Rival(
        LONG, Condition('good', 'solved'), time=int(75.2 * SECOND),
        gap=int(1.2 * SECOND),
    ),
    Rival(BOT, Condition('wait', 'solving')),
)

WATCHED: Final = WatchView(
    'Match 3/5', ('Cross', 'F2L', 'OLL', 'PLL'),
    (
        Watched(
            BOB,
            (
                Mark(int(3.39 * SECOND)), Mark(int(16.02 * SECOND), 4),
                Mark(int(20.44 * SECOND)), Mark(int(26.1 * SECOND)),
            ),
            Condition('good', 'solved'), int(26.1 * SECOND),
        ),
        Watched(
            LONG,
            (
                Mark(int(4.02 * SECOND)), Mark(int(12.3 * SECOND), 2),
                None, None,
            ),
            Condition('wait', 'solving'), gap=int(3.28 * SECOND),
        ),
        Watched(BOT, (None,) * 4, Condition('bad', 'link lost')),
    ),
    '58s left to solve',
)

CLOCK: Final = Clock('Go Go Go:', 'timer_20', '00:28.480')

MATCH: Final = MatchView(
    'Match 2/5', Verdict('LOSS', 'by 0.42', 'bad'),
    (
        Score(BOB, 1, int(26.1 * SECOND), 0, GOOD),
        Score(ANN, 2, int(26.52 * SECOND), int(0.42 * SECOND), GOOD),
        Score(
            LONG, 0, int(20 * SECOND), 0,
            Condition('bad', 'refused: a move is missing'),
        ),
        Score(BOT, 0, 0, 0, Condition('bad', 'stopped by hand')),
    ),
    (
        Standing(
            BOB, 1, int(26.1 * SECOND), int(26.1 * SECOND), 1,
            (0, int(26.1 * SECOND)),
        ),
        Standing(
            ANN, 2, int(27.1 * SECOND), int(26.52 * SECOND), 1,
            (int(27.68 * SECOND), int(26.52 * SECOND)),
        ),
        Standing(LONG, 3, None, 0, 0, (0, 0)),
    ),
    'Ao5',
)

BATTLE: Final = BattleView(
    'Battle K7QM', Verdict('WIN', 'by 1.05 on Ao5', 'good'),
    (
        Standing(
            ANN, 1, int(26.6 * SECOND), int(24.1 * SECOND), 3,
            tuple(int(time * SECOND) for time in (27.7, 26.5, 24.1, 30, 25.6)),
        ),
        Standing(
            BOB, 2, int(27.65 * SECOND), int(26.1 * SECOND), 2,
            tuple(int(time * SECOND) for time in (26.1, 28, 28.6, 0, 26.35)),
        ),
        Standing(LONG, 3, None, 0, 0, (0,) * 5),
    ),
    trimmed=True, rule='Ao5', winners=('Ann',),
)


class TestBattleScreens(ScreenTestCase):
    """What is drawn of a battle, at every width."""

    def test_invitation(self) -> None:
        """The link is whole, as is the fingerprint."""
        shared = (LINK, FINGERPRINT, 'K7QM')
        for text in self.draw_all(
                partial(draw_invitation, *shared),
        ).values():
            self.assertIn(LINK, text.replace('\n', ''))
            self.assertIn('4418', text)
        self.assertIn(LINK, plain_invitation(*shared))

    def test_watch(self) -> None:
        """The latest steps stay when room is short, and one clock runs."""
        for width, text in self.draw_all(
                partial(draw_watch, WATCHED, CLOCK),
        ).items():
            self.assertIn('solved 26.10', text)
            self.assertIn('▼ +3.28', text)
            self.assertEqual(text.count('00:'), 1)
            self.assertIn('PLL' if width >= 80 else 'State', text)
        # Without a time, nothing is written in its place
        text = '\n'.join(line.plain for line in draw_watch(
            WATCHED, CLOCK._replace(text=''), current_theme(), 100,
        ))
        self.assertNotIn('Go', text)

    def test_fingerprint(self) -> None:
        """What is to be compared is there, and a question."""
        for text in self.draw_all(
                partial(draw_fingerprint, FINGERPRINT),
        ).values():
            self.assertIn('9f2c', text)
            self.assertIn('(y/N)', text)
        self.assertIn('9f2c', '\n'.join(plain_fingerprint(FINGERPRINT)))

    def test_lobby(self) -> None:
        """Everyone is there, a name being never read as a tag."""
        for text in self.draw_all(partial(draw_lobby, LOBBY)).values():
            for word in (
                    'K7QM', 'Ann', LONG.name, 'no cube', 'away', 'ready.',
            ):
                self.assertIn(word, text)

    def test_choice(self) -> None:
        """A player has a key each."""
        names = [f'Player number { rank }' for rank in range(1, 9)]
        for text in self.draw_all(partial(draw_choice, names)).values():
            self.assertIn('Remove which player?', text)
            self.assertIn('number 8', text.replace('\n', ' '))

    def test_doubt(self) -> None:
        """A result to judge says whose, how fast, and why."""
        for ranked, word in ((True, 'Ranked'), (False, 'Not ranked')):
            view = Doubt(
                'Match 2', LONG.name, int(26.1 * SECOND),
                'suspect: too regular', ranked=ranked,
            )
            for text in self.draw_all(partial(draw_doubt, view)).values():
                flat = ' '.join(text.split())
                for part in (LONG.name, '26.10', word, 'accept, or refuse?'):
                    self.assertIn(part, flat)

    def test_under(self) -> None:
        """The others are told, whatever they do."""
        for rivals, solving, words in (
                (SCRAMBLERS, False, ('7/20', 'scrambled', '12s left')),
                (SOLVERS, True, ('F2L 2', '7.65', '-0.42', 'solving')),
        ):
            for draw in (
                    partial(
                        draw_under, rivals, solving=solving, left='12s left',
                    ),
                    partial(draw_waiting, Waiting(
                        'You are the first', rivals, solving, '12s left',
                    )),
            ):
                for width, text in self.draw_all(draw).items():
                    with self.subTest(solving=solving, width=width):
                        for word in words:
                            self.assertIn(word, text)

    def test_time_of_the_others(self) -> None:
        """No time of the others is spelled as the one which runs."""
        for text in self.draw_all(
                partial(draw_under, SOLVERS, solving=True),
        ).values():
            self.assertNotRegex(text, r'\d\d:\d\d\.\d{3}')

    def test_go(self) -> None:
        """The countdown forbids to turn, and tells who puts it off."""
        for text in self.draw_all(
                partial(draw_go, 6.2, 15, '06.20'),
        ).values():
            self.assertIn('do not turn', text)
            self.assertIn('06.20', text)
        for text in self.draw_all(
                partial(draw_go, 6.2, 15, '06.20', held='waiting for Bob'),
        ).values():
            self.assertIn('waiting for Bob', text)

    def test_match(self) -> None:
        """A match gives every time and every verdict."""
        words = (
            'LOSS', 'by 0.42', '26.100', '26.520', 'stopped by hand',
            'a move is missing', 'best Ao5 wins',
        )
        plain = '\n'.join(plain_match(MATCH))
        self.assertNotRegex(plain, DRAWN)
        for text in (
                plain, *self.draw_all(partial(draw_match, MATCH)).values(),
        ):
            joined = ' '.join(text.replace('│', ' ').split())
            for word in words:
                self.assertIn(word, joined)

    def test_battle(self) -> None:
        """A battle gives its averages, whatever the width."""
        plain = '\n'.join(plain_battle(BATTLE))
        self.assertNotRegex(plain, DRAWN)
        for text in (
                plain, *self.draw_all(partial(draw_battle, BATTLE)).values(),
        ):
            joined = ' '.join(text.replace('│', ' ').split())
            for word in (
                    'WIN', '26.600', '27.650', LONG.name, 'Ao5',
                    'Ann wins the battle, best Ao5',
            ):
                self.assertIn(word, joined)
        for text in self.draw_all(partial(draw_battle, BATTLE)).values():
            self.assertIn('Ao5: best and worst times left out', text)

    def test_battle_width(self) -> None:
        """The end of a battle is as wide as its matches, no more."""
        for matches in (5, 12):
            view = BATTLE._replace(standings=tuple(
                line._replace(times=(int(27.7 * SECOND),) * matches)
                for line in BATTLE.standings
            ))
            lines = draw_battle(view, current_theme(), 190)
            self.assertEqual(max(line.cell_len for line in lines), 100)

    def test_winners(self) -> None:
        """The cup goes to the winner, to several, or to nobody."""
        for winners, expected in (
                (('Ann',), '🏆 Ann wins the battle, best Ao5'),
                (('Ann', 'Bob'), '🏆 Ann, Bob tie for the battle, best Ao5'),
                ((), ''),
        ):
            view = BATTLE._replace(winners=winners)
            drawn = self.draw_all(partial(draw_battle, view)).values()
            with self.subTest(winners=winners):
                for text in drawn:
                    if expected:
                        self.assertIn(expected, text)
                    else:
                        self.assertNotIn('🏆', text)
                # A sign is a word in a file
                self.assertNotIn('🏆', '\n'.join(plain_battle(view)))

    def test_pause(self) -> None:
        """The pause tells how long it lasts."""
        for text in self.draw_all(partial(draw_pause, 7, 10)).values():
            self.assertIn('Pause', text)
            self.assertIn('Next match in 7s', text)

    def test_abandoned(self) -> None:
        """A battle nobody finished says so."""
        view = BATTLE._replace(abandoned=True, verdict=Verdict())
        self.assertIn('abandoned', '\n'.join(plain_battle(view)))
        for text in self.draw_all(partial(draw_battle, view)).values():
            self.assertIn('stopped before its last match', text)


if __name__ == '__main__':
    unittest.main()
