"""Tests for the settings a daemon reads again."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from term_timer import config
from term_timer import orientation
from term_timer import scrambler
from term_timer import solve
from term_timer import stats
from term_timer.daemon.settings import InvalidConfigError
from term_timer.daemon.settings import SettingsReader
from term_timer.daemon.settings import apply_module
from term_timer.daemon.settings import load_module
from term_timer.interface import stopwatch

FORMER = config.DEFAULT_CONFIG


class TestSettingsReader(unittest.TestCase):
    """What the file says is what the daemon does, once told to."""

    def setUp(self) -> None:
        """Start from the default configuration, and put it all back."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / 'config.toml'
        self.file.write_text(FORMER, 'utf-8')

        initial = {
            name: value for name, value in vars(config).items()
            if name.isupper()
        }

        def restore() -> None:
            with patch.object(config, 'CONFIG', initial['CONFIG']):
                candidate = load_module()
            vars(candidate).update(initial)
            apply_module(candidate)
            vars(config).update(initial)

        self.addCleanup(restore)

        patcher = patch('term_timer.constants.CONFIG_FILE', self.file)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.reader = SettingsReader()
        self.reader.reload()

    def change(self, *changes: tuple[str, str]) -> list[str]:
        """
        Edit the file, and read it again.

        Returns:
            The settings that changed.

        """
        content = FORMER
        for former, latter in changes:
            self.assertIn(former, content)
            content = content.replace(former, latter, 1)
        self.file.write_text(content, 'utf-8')

        return self.reader.reload()

    def test_nothing_changed(self) -> None:
        """Reading the same file changes nothing."""
        former = self.reader.current

        self.assertEqual(self.reader.reload(), [])
        self.assertEqual(self.reader.current, former)

    def test_changed(self) -> None:
        """The settings of the next sessions follow the file."""
        self.assertEqual(
            self.change(
                ('countdown = 0.0', 'countdown = 15.0'),
                ('orientation = "DF"', 'orientation = "UF"'),
                ('method = "cf4op"', 'method = "lbl"'),
                ('steps = true', ''),
                ('port = 8333', 'port = 9000'),
            ),
            [
                'cube.method', 'cube.orientation', 'server.port',
                'timer.countdown', 'timer.steps',
            ],
        )

        settings = self.reader.current
        self.assertEqual(settings.countdown, 15)
        self.assertEqual(settings.orientation, 'UF')
        self.assertEqual(settings.method, 'lbl')
        self.assertTrue(settings.show_steps)
        self.assertIn('http://localhost:9000', settings.origins)

    def test_copied_constants(self) -> None:
        """The modules of version 1 see the new values."""
        self.change(
            ('method = "cf4op"', 'method = "cfop"'),
            ('orientation = "DF"', 'orientation = "UF"'),
            ('right-handed = true', 'right-handed = false'),
            ('trim = "p5"', 'trim = "1"'),
            ('ecross-difficulty = "normal"', 'ecross-difficulty = "hard"'),
        )

        self.assertEqual(config.CUBE_METHOD, 'cfop')
        self.assertEqual(vars(solve)['CUBE_METHOD'], 'cfop')
        self.assertEqual(solve.Solve(0, 1, 'R').orientation, 'UF')
        self.assertEqual(
            vars(stopwatch)['CUBE_ORIENTATION'], 'UF',
        )
        self.assertFalse(vars(scrambler)['CUBE_RIGHT_HANDED'])
        self.assertEqual(vars(scrambler)['TRAINER_ECROSS_DIFFICULTY'], 'hard')
        self.assertEqual(vars(stats)['STATS_TRIM'], '1')
        self.assertEqual(
            orientation.PREFERRED_FACES, {'U': 3, 'L': 2, 'F': 1, 'M': 1},
        )
        self.assertEqual(str(orientation.get_orientation_moves('auto')), '')

    def test_preferred_faces(self) -> None:
        """The faces computed here are the ones version 1 computes."""
        self.assertEqual(
            orientation.PREFERRED_FACES, {'U': 3, 'R': 2, 'F': 1, 'M': 1},
        )

    def test_invalid(self) -> None:
        """A configuration that means nothing changes nothing."""
        former = self.reader.current

        for changes in (
                ('[timer]', '[timer'),
                ('countdown = 0.0', 'countdown = "soon"'),
                ('countdown = 0.0', 'countdown = -1'),
                ('steps = true', 'steps = 3'),
                ('orientation = "DF"', 'orientation = "UD"'),
                ('orientation = "DF"', 'orientation = 4'),
                ('method = "cf4op"', 'method = "magic"'),
                ('xcross-slots = ["FR"]', 'xcross-slots = ["XX"]'),
                ('ecross-difficulty = "normal"', 'ecross-difficulty = "no"'),
                ('trim = "p5"', 'trim = "often"'),
                ('port = 8333', 'port = "web"'),
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(InvalidConfigError):
                    self.change(('method = "cf4op"', 'method = "cf4op"'),
                                changes)
                self.assertIs(self.reader.current, former)
                self.assertEqual(config.CUBE_METHOD, 'cf4op')

    def test_missing_file(self) -> None:
        """A file named by the environment is never made up."""
        self.file.unlink()

        with (
                patch('term_timer.constants.CONFIG_FILE_FROM_ENV', new=True),
                self.assertRaises(InvalidConfigError),
        ):
            self.reader.reload()
