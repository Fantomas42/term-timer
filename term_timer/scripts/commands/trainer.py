"""Trainer command."""
from argparse import Namespace
from functools import partial

from term_timer.bluetooth.replay import load_trainer_replay
from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.request import cases_request
from term_timer.client.request import training_request
from term_timer.client.train import TrainClient
from term_timer.engine.training import METHOD
from term_timer.exceptions import ReplayError
from term_timer.in_out import trainings_from_data
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.cases import draw_cases
from term_timer.interface.screens.cases import plain_cases
from term_timer.interface.screens.notice import notice
from term_timer.interface.training import cases_report
from term_timer.protocol.frames import ErrorCode

# The replay derives its execution from the reference solution of the
# case, and those steps are scrambled without one: nothing to play.
SOLUTIONLESS_STEPS = ('cross', 'll')


def incompatible_options(options: Namespace) -> str:
    """
    Report the combination of options the session cannot honour.

    Returns:
        The reason the session cannot run, empty when it can.

    """
    if options.case_codes and options.filters:
        return '--cases and --filter cannot be used together'

    if options.replay and options.step in SOLUTIONLESS_STEPS:
        return (
            f'--replay cannot drive the { options.step } step, '
            'which is trained without a reference solution'
        )

    return ''


def spell_restrictions(options: Namespace) -> list[str]:
    """
    Tell what the cases listed are restricted to.

    Returns:
        The options given, a few words each.

    """
    said = []
    if options.case_codes:
        said.append(f'cases { ", ".join(options.case_codes) }')
    if options.filters:
        said.append(f'filter { ", ".join(options.filters) }')
    if options.states:
        said.append(f'state { ", ".join(options.states) }')
    if options.oldest > 0:
        said.append(f'{ options.oldest } least practiced')
    if options.slowest > 0:
        said.append(f'{ options.slowest } slowest')
    if options.random > 0:
        said.append(f'{ options.random } at random')

    return said


async def list_cases(options: Namespace) -> int:
    """
    List the cases a session would go through, with how they stand.

    Returns:
        Exit code (0 for success, even when no case matches).

    """
    try:
        async with Consultation('term-timer train') as daemon:
            found = await daemon.ask(
                'trainings.list', **cases_request(options),
            )
    except ConsultationError as error:
        if error.code == ErrorCode.NOT_FOUND:
            SCREEN.present(*notice('none', str(error)))
            return 0
        SCREEN.present(*notice('bad', str(error)))
        return 1

    report = cases_report(
        options.step,
        found['cases'],
        trainings_from_data(METHOD, options.step, found['trainings']),
    )
    restrictions = spell_restrictions(options)
    SCREEN.present(
        partial(draw_cases, report, restrictions),
        partial(plain_cases, report, restrictions),
    )

    return 0


async def trainer(options: Namespace) -> int:
    """
    Train the cases of a step.

    Returns:
        Exit code (0 for success).

    """
    incompatible = incompatible_options(options)
    if incompatible:
        SCREEN.present(*notice('bad', incompatible))
        return 1

    try:
        replay = load_trainer_replay(options.replay)
    except ReplayError as error:
        SCREEN.present(*notice('bad', str(error)))
        return 1

    if options.list_cases:
        return await list_cases(options)

    return await TrainClient(
        options, training_request(options), replay,
    ).run()
