"""A training file holding one case for every state of a card."""
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final

from fsrs import Card
from fsrs import State

from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings

LEARNING: Final = '01'
RELEARNING: Final = '02'
REVIEW: Final = '03'
STABLE: Final = '04'
# Not of the family of the others
SQUARE: Final = '05'
CARDLESS: Final = '06'


def make_card(state: State, due: timedelta) -> Card:
    """
    Make a card.

    Args:
        state: Its state.
        due: When it is due, from now.

    Returns:
        The card.

    """
    now = datetime.now(tz=UTC)

    return Card(
        state=state,
        step=None if state is State.Review else 0,
        stability=4.0, difficulty=5.0,
        due=now + due, last_review=now - timedelta(days=4),
    )


def make_trainings() -> Trainings:
    """
    Make the trainings of a step, the cases not listed being new.

    Returns:
        The trainings, of the OLL.

    """
    late, ahead = -timedelta(minutes=5), timedelta(days=3)
    cards = {
        LEARNING: make_card(State.Learning, late),
        RELEARNING: make_card(State.Relearning, late),
        REVIEW: make_card(State.Review, late),
        STABLE: make_card(State.Review, ahead),
        SQUARE: make_card(State.Learning, late),
        CARDLESS: None,
    }

    return Trainings(method='CFOP', step='OLL', cases={
        code: CaseTraining(
            code=code, last_date=int(datetime.now(tz=UTC).timestamp()),
            timings=[2000], fsrs_card=card,
        )
        for code, card in cards.items()
    })
