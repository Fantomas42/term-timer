"""Trainer command."""
from argparse import Namespace

from term_timer.bluetooth.replay import load_trainer_replay
from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.request import cases_request
from term_timer.client.request import training_request
from term_timer.client.train import TrainClient
from term_timer.engine.training import METHOD
from term_timer.exceptions import ReplayError
from term_timer.in_out import trainings_from_data
from term_timer.interface.console import console
from term_timer.interface.training import CaseListing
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
            console.print(str(error), style='warning')
            return 0
        console.print('😱', str(error), style='warning')
        return 1

    CaseListing(
        options.step,
        found['cases'],
        trainings_from_data(METHOD, options.step, found['trainings']),
    ).print_cases()

    return 0


async def trainer(options: Namespace) -> int:
    """
    Train the cases of a step.

    Returns:
        Exit code (0 for success).

    """
    incompatible = incompatible_options(options)
    if incompatible:
        console.print('😱', incompatible, style='warning')
        return 1

    try:
        replay = load_trainer_replay(options.replay)
    except ReplayError as error:
        console.print('😱', str(error), style='warning')
        return 1

    if options.list_cases:
        return await list_cases(options)

    return await TrainClient(
        options, training_request(options), replay,
    ).run()
