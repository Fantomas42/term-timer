"""Daily scramble command."""
from argparse import Namespace

from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.consultation import stored_solves
from term_timer.client.race import DailyClient
from term_timer.client.request import parse_date
from term_timer.client.request import race_request
from term_timer.client.review import print_scramble_details
from term_timer.client.review import print_scramble_review
from term_timer.client.review import read_attempts
from term_timer.constants import DAILY_DIRECTORY
from term_timer.interface.console import console
from term_timer.interface.stats import DailySummaryReporter
from term_timer.interface.stats import cube_name
from term_timer.protocol.frames import Kind


async def daily_attempts(
        daemon: Consultation, options: Namespace, day: str,
) -> int:
    """
    Show the attempts of a day, or the detail of the ones named.

    Every attempt of the day shares the daily scramble, so the review
    closes on the doctor report of that scramble.

    Returns:
        Exit code (0 for success, 1 if no solves found or an id names
        no attempt).

    """
    attempts = read_attempts(
        await stored_solves(
            daemon.ask, kind=Kind.DAILY,
            cube_size=options.cube, session=day,
        ),
        options.cube, day, DAILY_DIRECTORY,
    )
    if not attempts:
        console.print(
            f'🤔 No solves recorded for daily { day }.', style='warning',
        )
        return 1

    if options.detail:
        return print_scramble_details(options, attempts)

    return print_scramble_review(
        options, attempts,
        f'Daily summary for { day } on { cube_name(options.cube) }',
    )


async def daily_summary(daemon: Consultation, cube: int) -> int:
    """
    Show the participation summary across all daily sessions.

    Returns:
        Exit code (0 for success, 1 if no solves found).

    """
    answer = await daemon.ask('dailies.list', cube_size=cube)
    if not answer['total']:
        console.print('🤔 No daily solves recorded yet.', style='warning')
        return 1

    summary = DailySummaryReporter.from_days(cube, answer['days'])
    summary.print_summary()
    console.print()
    summary.punchcard()
    summary.days_table()

    return 0


async def daily(options: Namespace) -> int:
    """
    Run the daily scramble session, or read what was done of it.

    The day is the one the command was typed on: a session going past
    midnight goes on with its scramble.

    Returns:
        Exit code (0 for success).

    """
    day = parse_date(options.date).isoformat()

    if not (options.summary or options.detail or options.review):
        return await DailyClient(
            options, race_request(options, date=day),
        ).run()

    try:
        async with Consultation('term-timer daily') as daemon:
            if options.summary:
                return await daily_summary(daemon, options.cube)
            return await daily_attempts(daemon, options, day)
    except ConsultationError as error:
        console.print(f'😱 { error }', style='warning', markup=False)
        return 1
