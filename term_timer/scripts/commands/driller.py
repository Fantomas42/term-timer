"""Driller command."""
from argparse import Namespace

from term_timer.client.drill import DrillClient
from term_timer.client.request import drill_request


async def driller(options: Namespace) -> int:
    """
    Drill an algorithm.

    Returns:
        Exit code (0 for success).

    """
    return await DrillClient(options, drill_request(options)).run()
