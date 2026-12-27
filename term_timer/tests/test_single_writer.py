"""
The daemon is the only one to write the solves and the trainings.

Every module that writes a file is listed here with what it writes. A
new one has to be added on purpose, and never for a session file: ask
the daemon for it, with a command of its own.
"""
import ast
import unittest
from pathlib import Path
from typing import Final

import term_timer

ROOT: Final = Path(term_timer.__file__).parent

# What writes a file whatever its name, or changes the ones there are
WRITERS: Final = frozenset({
    'write_text', 'write_bytes', 'write_atomically', 'mkstemp',
    'NamedTemporaryFile', 'TemporaryFile', 'unlink', 'rename', 'renames',
    'rmtree', 'rmdir', 'touch', 'symlink_to', 'hardlink_to', 'truncate',
    'copyfile', 'copytree', 'copy2', 'mkdir', 'makedirs',
})

# Modules of the daemon writing the data of the user
DATA: Final = {
    'daemon/storage.py': 'solves and trainings',
}

# The others, none of which touches a solve nor a training
OTHERS: Final = {
    'in_out.py': 'write_atomically itself',
    'constants.py': 'the directories, made when missing',
    'daemon/server.py': 'the directories of the races',
    'config.py': 'the first configuration',
    'config_edit/toolbar.py': 'the configuration',
    'logger.py': 'the log',
    'daemon/logs.py': 'the log of the daemon',
    'arena/door.py': 'its key, for the time Python takes to read it',
    'client/arena_launcher.py': 'the log of the arena',
    'protocol/identity.py': 'the key of the player, once',
    'panic.py': 'the log, on a freeze',
    'protocol/discovery.py': 'the address of the daemon, and its lock',
    'client/launcher.py': 'what a daemon that fails says',
    'scripts/bluetooth_info.py': 'a replay, where the user says',
    'methods/masks/build.py': 'the cases, in the repository',
    'server/design/__main__.py': 'the stylesheet, in the repository',
}


def writes(node: ast.AST) -> bool:
    """
    Tell whether a piece of code writes a file.

    Args:
        node: A piece of a module.

    Returns:
        True for a function that only writes, for one opening a file to
        write, for one dumping into a file, and for a log.

    """
    if isinstance(node, ast.Attribute | ast.Constant):
        return 'logging.FileHandler' in {
            ast.unparse(node), getattr(node, 'value', None),
        }
    if not isinstance(node, ast.Call):
        return False

    function = node.func
    name = (
        function.attr if isinstance(function, ast.Attribute)
        else function.id if isinstance(function, ast.Name) else ''
    )
    if name in WRITERS or name == 'dump':
        return True
    # The one of a text takes two arguments, the one of a path one
    if name == 'replace' and len(node.args) == 1 and not node.keywords:
        return True

    said = [
        value.value for value in (
            *node.args, *(keyword.value for keyword in node.keywords),
        )
        if isinstance(value, ast.Constant) and isinstance(value.value, str)
    ]

    return name == 'open' and any(
        set(text) <= set('rwxabt+') and set(text) & set('wxa+')
        for text in said
    )


def writing_modules() -> set[str]:
    """
    Look for the modules that write a file.

    Returns:
        Their paths, from the package.

    """
    found = set()
    for path in ROOT.rglob('*.py'):
        relative = path.relative_to(ROOT)
        if relative.parts[0] in {'tests', 'poc'}:
            continue
        tree = ast.parse(path.read_text('utf-8'))
        if any(writes(node) for node in ast.walk(tree)):
            found.add(relative.as_posix())

    return found


class TestSingleWriter(unittest.TestCase):
    """Nobody writes behind the back of the daemon."""

    def test_modules(self) -> None:
        """The modules that write are the ones listed, each for a reason."""
        self.assertEqual(writing_modules(), {*DATA, *OTHERS})

    def test_data(self) -> None:
        """What writes the data belongs to the daemon."""
        for name in DATA:
            self.assertEqual(Path(name).parts[0], 'daemon')

    def test_users_of_the_stores(self) -> None:
        """Only the daemon knows how to write a session or a training."""
        for path in ROOT.rglob('*.py'):
            relative = path.relative_to(ROOT)
            if relative.parts[0] in {'tests', 'poc', 'daemon'}:
                continue
            with self.subTest(module=relative.as_posix()):
                self.assertNotIn(
                    'term_timer.daemon.storage', path.read_text('utf-8'),
                )

    def test_calls_found(self) -> None:
        """The calls this test looks for are recognised."""
        for code, expected in (
                ("path.write_text('x')", True),
                ("path.open('w')", True),
                ("path.open('w+', encoding='utf-8')", True),
                ("open(path, mode='a')", True),
                ('path.replace(target)', True),
                ('json.dump(data, file)', True),
                ("path.open('r', encoding='utf-8')", False),
                ("path.open(encoding='utf-8')", False),
                ("text.replace('a', 'b')", False),
                ('json.dumps(data)', False),
                ('webbrowser.open(url)', False),
        ):
            with self.subTest(code=code):
                tree = ast.parse(code)
                self.assertEqual(
                    any(writes(node) for node in ast.walk(tree)), expected,
                )
