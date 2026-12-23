"""Questions answered in the process of the tests, without a daemon."""
import json
from pathlib import Path
from typing import Any
from typing import Self

from term_timer.client.consultation import ConsultationError
from term_timer.daemon.calculator import ANSWER
from term_timer.daemon.calculator import spell_answer
from term_timer.daemon.queries import read_query
from term_timer.protocol.frames import Fields
from term_timer.tests.test_daemon_server import SETTINGS


class DirectConsultation:
    """A consultation whose daemon is a function call away."""

    def __init__(self, directory: Path) -> None:
        """
        Prepare to answer.

        Args:
            directory: Where the session files are.

        """
        self.directory = directory

    def __call__(self, _name: str) -> Self:
        """
        Pass for the class of the real ones.

        Returns:
            Itself.

        """
        return self

    async def __aenter__(self) -> Self:
        """
        Open nothing.

        Returns:
            Itself.

        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close nothing."""

    async def ask(
            self, command: str, **args: Any,  # ruff: ignore[any-type]
    ) -> dict[str, Any]:
        """
        Answer a question, or raise like a real consultation.

        Returns:
            The answer.

        """
        # As it comes from the socket
        query = read_query(
            command, Fields(json.loads(json.dumps(args))), SETTINGS,
        )
        kind, text = spell_answer(query, self.directory)
        if kind != ANSWER:
            refusal = ConsultationError(text)
            refusal.code = kind
            raise refusal

        answer: dict[str, Any] = json.loads(text)

        return answer
