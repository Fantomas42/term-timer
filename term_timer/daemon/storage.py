"""
Solves and trainings of a session on the disk.

The file is read again before every write: another session, a client
correcting a solve or the hand of the user may have written it in
between, and nothing of theirs is to be lost. Everything here blocks,
and runs in the worker thread.

The solves are handled as they are stored, not as ``Solve`` objects:
spelling them again parses every scramble of the file, four times the
cost of the write itself on a thousand solves.
"""
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from term_timer.constants import BATTLE_DIRECTORY
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import GHOSTS_DIRECTORY
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.constants import TRAININGS_DIRECTORY
from term_timer.engine.race import join_reference
from term_timer.engine.training import METHOD
from term_timer.fsrs.storage import Trainings
from term_timer.hosting.session import KeepingError
from term_timer.in_out import trainings_from_data
from term_timer.in_out import write_atomically
from term_timer.protocol.frames import MATCH_KIND
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation
    from fsrs import Card

    from term_timer.constants import SolveFlag
    from term_timer.solve import SolveData

logger = logging.getLogger(__name__)


class StorageError(KeepingError):
    """The file of a session cannot be read or written."""


def kind_directory(solves: Path, kind: str) -> Path:
    """
    Tell where the sessions of a kind are.

    Args:
        solves: Where the ones of ``solve`` are.
        kind: The kind, the one of an arena included.

    Returns:
        The directory.

    """
    if kind == Kind.DAILY:
        return solves / DAILY_DIRECTORY.name
    if kind == Kind.GHOST:
        return solves / GHOSTS_DIRECTORY.name
    if kind == MATCH_KIND:
        return solves / BATTLE_DIRECTORY.name

    return solves


class SolveStore:
    """
    File of a session, or its memory in free play.

    Nothing of a free play is written, and its averages only know the
    solves made since it was opened, as in version 1.
    """

    def __init__(  # ruff: ignore[too-many-parameters]
            self,
            cube_size: int,
            session: str,
            method: str = 'cf4op',
            orientation: 'CubeOrientation' = 'DF',
            *,
            free_play: bool = False,
            directory: Path = SOLVES_DIRECTORY,
    ) -> None:
        """
        Aim at the file of a session, not read yet.

        Args:
            cube_size: Size of the cube.
            session: Name of the session, empty for the default one.
            method: Method the solves are analysed with.
            orientation: How the cube is held.
            free_play: Whether nothing is written.
            directory: Where the session files are.

        """
        self.cube_size = cube_size
        self.session = '' if session == 'default' else session
        self.method = method
        self.orientation = orientation
        self.free_play = free_play
        self.directory = directory
        # Last known content, all there is in free play
        self.known: list[SolveData] = []

    @property
    def path(self) -> Path:
        """File of the session."""
        size = self.cube_size
        suffix = f'-{ self.session }' if self.session else ''

        return self.directory / f'{ size }x{ size }x{ size }{ suffix }.json'

    def solves(self) -> list[Solve]:
        """
        Make objects of the last known content.

        Returns:
            The solves, oldest first.

        """
        solves = []
        for index, data in enumerate(self.known):
            solve = Solve(
                **data,
                session=self.session,
                cube_size=self.cube_size,
                solve_id=index + 1,
                directory=self.directory,
            )
            solve.method_name = self.method
            solve.orientation = self.orientation
            solves.append(solve)

        return solves

    def load(self) -> None:
        """Read the file, there being none in free play."""
        if not self.free_play:
            self.read()

    def read(self) -> None:
        """
        Read the file, free play or not.

        Raises:
            StorageError: The file is there, and is not one of solves.

        """
        former = self.known
        try:
            self.known = json.loads(self.path.read_text(encoding='utf-8'))
            self.solves()
        except FileNotFoundError:
            self.known = []
        except (OSError, ValueError, TypeError) as error:
            self.known = former
            msg = f'{ self.path.name } cannot be read: { error }'
            raise StorageError(msg) from error

    def save(self, content: list['SolveData']) -> None:
        """
        Write the file.

        Args:
            content: The solves, oldest first.

        Raises:
            StorageError: Nothing could be written, the file is intact.

        """
        if not self.free_play:
            try:
                write_atomically(self.path, json.dumps(content, indent=1))
            except OSError as error:
                msg = f'{ self.path.name } cannot be written: { error }'
                raise StorageError(msg) from error

        self.known = content

    def find(self, data: 'SolveData') -> int | None:
        """
        Look for a solve in what was just read.

        Args:
            data: The solve looked for.

        Returns:
            Its position, None when someone removed it.

        """
        for index in range(len(self.known) - 1, -1, -1):
            other = self.known[index]
            if (
                    other['date'] == data['date']
                    and other['time'] == data['time']
                    and other['scramble'] == data['scramble']
            ):
                return index

        logger.warning(
            'Solve of %d is gone from %s', data['date'], self.path.name,
        )

        return None

    def designated(self, number: int, date: int) -> int:
        """
        Find the solve a client wants to write on, reading the file.

        A deletion shifts the solves after it: the number only holds
        with the date of the solve the client saw.

        Args:
            number: Its rank in the file, from 1.
            date: Its date.

        Returns:
            Its position.

        Raises:
            ProtocolError: It is not there, or not there any more.

        """
        self.load()
        if not 1 <= number <= len(self.known):
            msg = f'No solve #{ number } in { self.path.name }'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)

        # Read the way the clients do, a date may be stored as a float
        if int(self.known[number - 1]['date']) != date:
            msg = f'Solve #{ number } of { self.path.name } is another one'
            raise ProtocolError(ErrorCode.CONFLICT, msg)

        return number - 1

    def edit(
            self, number: int, date: int, *,
            flag: 'SolveFlag | None' = None,
            comment: str | None = None,
    ) -> int:
        """
        Write the flag or the comment of a solve.

        Args:
            number: Its rank in the file, from 1.
            date: Its date.
            flag: Its flag, None to leave it.
            comment: Its comment, None to leave it.

        Returns:
            How many solves the file has.

        Raises:
            ProtocolError: It is not the solve designated, or its flag
                is the one of its moves.

        """
        index = self.designated(number, date)
        corrected = self.known[index].copy()

        if flag is not None:
            if corrected.get('moves'):
                msg = 'The recorded moves are authoritative on the flag'
                raise ProtocolError(ErrorCode.NOT_ALLOWED, msg)
            corrected['flag'] = flag
        if comment is not None:
            corrected['comment'] = comment

        self.replace(index, corrected)

        return len(self.known)

    def delete(self, number: int, date: int) -> int:
        """
        Remove a solve for good.

        Args:
            number: Its rank in the file, from 1.
            date: Its date.

        Returns:
            How many solves are left.

        """
        index = self.designated(number, date)
        self.save([*self.known[:index], *self.known[index + 1:]])

        return len(self.known)

    def replace(self, index: int, data: 'SolveData') -> None:
        """
        Write a solve in the place of its former version.

        Args:
            index: Its position in what was just read.
            data: The solve.

        """
        self.save([
            *self.known[:index],
            # Spelled again, for its fields to be in the order of the
            # others
            Solve(**data).as_save,
            *self.known[index + 1:],
        ])

    def add(self, data: 'SolveData') -> None:
        """
        Write a new solve.

        Args:
            data: The solve, going last.

        """
        self.load()
        self.save([*self.known, data])

    def receive(self, data: 'SolveData') -> int:
        """
        Write a solve made elsewhere, unless it is there already.

        A client that heard no answer sends it again. Its date may then
        be another one, but no two solves have the same moves.

        Args:
            data: The solve, going last.

        Returns:
            How many solves the file has.

        Raises:
            StorageError: Nothing could be written.

        """
        self.load()
        if not any(
                all(
                    solve.get(name) == data.get(name)
                    for name in ('time', 'scramble', 'moves')
                )
                for solve in self.known
        ):
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                msg = f'{ self.directory } cannot be made: { error }'
                raise StorageError(msg) from error
            self.save([*self.known, data])

        return len(self.known)

    def correct(self, data: 'SolveData', flag: 'SolveFlag') -> None:
        """
        Write the flag a solve was given.

        Its flag only: someone may have commented it meanwhile.

        Args:
            data: The solve, as it was written.
            flag: Its flag.

        """
        self.load()
        index = self.find(data)
        if index is None:
            return

        corrected = self.known[index].copy()
        corrected['flag'] = flag
        self.replace(index, corrected)

    def withdraw(self, data: 'SolveData') -> None:
        """
        Take a solve back.

        Args:
            data: The solve, as it was written.

        """
        self.load()
        index = self.find(data)
        if index is None:
            return

        self.save([*self.known[:index], *self.known[index + 1:]])

    def forget(self, data: 'SolveData') -> None:
        """
        Take a solve no file has out of the memory.

        Args:
            data: The solve.

        """
        self.known = [solve for solve in self.known if solve is not data]


class RaceStore(SolveStore):
    """
    File of the attempts on one scramble.

    A free play is not written either, but it races the attempts that
    are: they are read once, when it opens.
    """

    # The solve the race started from, None for a scramble of the day
    reference: 'SolveData | None' = None

    opened = False

    def load(self) -> None:
        """Read the file, the reference taking its place in it."""
        if self.free_play and self.opened:
            return

        self.read()
        self.opened = True
        if self.reference is not None:
            self.known = join_reference(self.known, self.reference)


class TrainingStore:
    """
    Training file of a step, or its memory in free play.

    The file is read again before every write: another session, or the
    hand of the user choosing a solution, may have changed it in between.
    A free play reads it once, for its averages, and writes nothing.
    """

    def __init__(
            self, step: str, *,
            free_play: bool = False,
            directory: Path = TRAININGS_DIRECTORY,
    ) -> None:
        """
        Aim at the file of a step, not read yet.

        Args:
            step: The step trained.
            free_play: Whether nothing is written.
            directory: Where the training files are.

        """
        self.step = step.upper()
        self.free_play = free_play
        self.path = directory / METHOD / f'{ self.step }.json'
        # Last known content, all there is in free play
        self.known = Trainings(method=METHOD, step=self.step, cases={})
        self.opened = False

    def load(self) -> None:
        """
        Read the file.

        Raises:
            StorageError: The file is there, and is not one of trainings.

        """
        if self.free_play and self.opened:
            return

        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            self.known = trainings_from_data(METHOD, self.step, raw)
        except FileNotFoundError:
            self.known = Trainings(method=METHOD, step=self.step, cases={})
        except (
                OSError, ValueError, KeyError, TypeError, AttributeError,
        ) as error:
            msg = f'{ self.path.name } cannot be read: { error!r }'
            raise StorageError(msg) from error

        self.opened = True

    def save(self, trainings: Trainings) -> None:
        """
        Write the file.

        Args:
            trainings: What it is to hold.

        Raises:
            StorageError: Nothing could be written, the file is intact.

        """
        if not self.free_play:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                write_atomically(self.path, json.dumps(
                    trainings.as_save(), indent=1, sort_keys=True,
                ))
            except OSError as error:
                msg = f'{ self.path.name } cannot be written: { error }'
                raise StorageError(msg) from error

        self.known = trainings

    def card(self, code: str) -> 'Card | None':
        """
        Look for the card of a case.

        Args:
            code: Code of the case.

        Returns:
            The card, None for a case never rated.

        """
        case = self.known.cases.get(code)

        return None if case is None else case.fsrs_card

    def timings(self, code: str) -> list[int]:
        """
        Look for the times of a case.

        Args:
            code: Code of the case.

        Returns:
            The times in milliseconds, oldest first.

        """
        case = self.known.cases.get(code)

        return [] if case is None else case.timings
