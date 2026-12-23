"""Daily scramble command."""
from argparse import Namespace
from functools import partial

from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.consultation import stored_solves
from term_timer.client.race import DailyClient
from term_timer.client.request import parse_date
from term_timer.client.request import race_request
from term_timer.client.review import daily_subject
from term_timer.client.review import print_scramble_details
from term_timer.client.review import print_scramble_review
from term_timer.client.review import read_attempts
from term_timer.constants import DAILY_DIRECTORY
from term_timer.formatter import format_cube_option
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.daily import draw_dailies
from term_timer.interface.screens.daily import plain_dailies
from term_timer.interface.screens.notice import notice
from term_timer.protocol.frames import Kind
from term_timer.stats import DailySummary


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
    subject = daily_subject(day, options.cube)
    if not attempts:
        SCREEN.present(*notice(
            'none', f'No solve recorded for daily { day }.', subject.command,
        ))
        return 1

    if options.detail:
        return print_scramble_details(options, attempts)

    return print_scramble_review(options, attempts, subject)


async def daily_summary(daemon: Consultation, cube: int) -> int:
    """
    Show the participation summary across all daily sessions.

    Returns:
        Exit code (0 for success, 1 if no solves found).

    """
    answer = await daemon.ask('dailies.list', cube_size=cube)
    summary = DailySummary.from_days(cube, answer['days'])
    if not summary.played_days:
        # A day whose attempts are all DNF is not a day played
        SCREEN.present(*notice(
            'none', 'No daily solved yet.',
            f'term-timer daily{ format_cube_option(cube) }',
        ))
        return 0 if answer['total'] else 1

    SCREEN.present(
        partial(draw_dailies, summary), partial(plain_dailies, summary),
    )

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
        SCREEN.present(*notice('bad', str(error)))
        return 1
