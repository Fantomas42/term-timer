"""
Lint of the screens: what goes round the design system.

- no literal colour: a role or a sense of the theme;
- no name of a style the theme does not know;
- no terminal code, and no write to the terminal but through the door;
- no frame nor rule drawn by hand: the bricks have them;
- no table, panel or graph of another library.

What was there before the design system is a debt, counted by file and by
rule in debt.toml. A count can neither grow, nor shrink without being
updated there: it only goes down.
"""
import ast
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import Final
from typing import Literal
from typing import NamedTuple

import rtoml
from rich.errors import StyleSyntaxError
from rich.style import Style

from term_timer.interface.design.theme import TerminalTheme

Rule = Literal['colour', 'style', 'code', 'write', 'frame', 'import']

PACKAGE: Final = Path(__file__).parents[2]

DEBT_FILE: Final = Path(__file__).with_name('debt.toml')

# What draws nothing in the terminal, or does it with Textual
APART: Final = (
    'tests/', 'poc/', 'server/', 'browse/', 'config_edit/', 'daemon/',
    'engine/', 'protocol/',
)

RULES: Final[frozenset[Rule]] = frozenset({
    'colour', 'style', 'code', 'write', 'frame', 'import',
})


class Exemption(NamedTuple):
    """Rules a file does not follow, and why."""

    rules: frozenset[Rule]
    reason: str


# A name ending with a slash is the one of a directory
EXEMPT: Final[dict[str, Exemption]] = {
    'banner.py': Exemption(
        frozenset({'colour', 'frame'}),
        'its frieze gives a colour to each hour, whatever the theme',
    ),
    'scripts/bluetooth_info.py': Exemption(
        RULES, 'a log for developers, apart from the application',
    ),
    'methods/masks/build.py': Exemption(
        RULES, 'a tool of the repository, which no user runs',
    ),
    'interface/design/screen.py': Exemption(
        frozenset({'code', 'write'}), 'it is the door',
    ),
    'interface/design/bricks/': Exemption(
        frozenset({'frame'}), 'where frames and rules are drawn',
    ),
    'interface/design/session.py': Exemption(
        frozenset({'write'}),
        'it shows that a stray print ends above the status bar',
    ),
    'interface/design/__main__.py': Exemption(
        frozenset({'frame'}), 'it shows the colour of the rules',
    ),
}

HEXADECIMAL: Final = re.compile(r'#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6})\b')

# Escape alone is a key: a code is what follows it
CODE: Final = re.compile(r'\x1b.|[\x07\x08\r\x9b]', re.DOTALL)

FRAME: Final = re.compile(r'[\u2500-\u257f]')

# Only the closing tag cannot be mistaken for something else: [a-z] is a
# class of characters, [COUNT] an argument
CLOSING: Final = re.compile(r'\[/([^\[\]{}]*)\]')
OPENING: Final = re.compile(r'(?<!\\)\[([a-zA-Z#][^\[\]{}=/]*)\]')

FOREIGN: Final = ('rich.table', 'rich.panel', 'plotext')

# Methods of a theme, and arguments of the bricks and of Rich
STYLE_METHODS: Final = frozenset({'style', 'bar_style', 'label'})
STYLE_KEYWORDS: Final = frozenset({'style', 'colour', 'dot'})
COLOUR_KEYWORDS: Final = frozenset({'color', 'bgcolor'})

# Where a function takes the name of a style, among its arguments
STYLE_PLACES: Final = {
    'named_style': 1, 'Text': 1, 'append': 1, 'stylize': 0,
    'stylize_before': 0,
}

# Functions taking a text and its style together
PAIRED: Final = frozenset({'paint', 'assemble'})

CONSOLE_WRITES: Final = frozenset({'print', 'input', 'log', 'out', 'rule'})


@dataclass(frozen=True)
class Violation:
    """One broken rule, located in its file."""

    path: str
    line: int
    rule: Rule
    message: str

    def __str__(self) -> str:
        """
        Format the violation like a compiler message.

        Returns:
            path:line: rule: message

        """
        return f'{ self.path }:{ self.line }: { self.rule }: { self.message }'


def dotted(node: ast.AST) -> str:
    """
    Read a name with its dots.

    Returns:
        The name, empty for anything else.

    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f'{ dotted(node.value) }.{ node.attr }'

    return ''


def literals(node: ast.AST | None) -> Iterator[tuple[int, str]]:
    """
    Find the strings an argument can be worth.

    Yields:
        The line and the value of each one, those of a condition included.

    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.lineno, node.value
    elif isinstance(node, ast.IfExp):
        yield from literals(node.body)
        yield from literals(node.orelse)


def literal_colour(node: ast.expr) -> str:
    """
    Read a colour written in the code: a name, a number, three of them.

    Returns:
        The colour, empty when it is computed.

    """
    parts = node.elts if isinstance(node, ast.Tuple) else [node]
    if any(
            not isinstance(part, ast.Constant) or part.value is None
            for part in parts
    ):
        return ''

    return ast.unparse(node)


def documentation(tree: ast.Module) -> frozenset[int]:
    """
    Find the strings nobody reads at run time.

    Returns:
        The identity of the nodes of the docstrings.

    """
    return frozenset(
        id(node.value) for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    )


class ScreenLint:
    """Check the code against the rules of the design system."""

    def __init__(
            self,
            package: Path = PACKAGE,
            debt: dict[str, dict[str, int]] | None = None,
    ) -> None:
        """
        Locate the files to check.

        Args:
            package: Root of the package.
            debt: Count left in each file for each rule, the one of
                debt.toml by default.

        """
        self.package = package
        self.debt: dict[str, dict[str, int]] = (
            rtoml.load(DEBT_FILE) if debt is None else debt
        )
        # Without the choices of the user: what is checked is the code
        self.theme = TerminalTheme('', {})

    def modules(self) -> list[str]:
        """
        List the files to check.

        Returns:
            Their paths in the package, sorted.

        """
        names = (
            path.relative_to(self.package).as_posix()
            for path in self.package.rglob('*.py')
        )

        return sorted(name for name in names if not name.startswith(APART))

    @staticmethod
    def exempted(name: str) -> frozenset[Rule]:
        """
        Find the rules a file does not follow.

        Returns:
            The rules.

        """
        return frozenset().union(*(
            exemption.rules for place, exemption in EXEMPT.items()
            if name == place or (
                place.endswith('/') and name.startswith(place)
            )
        ))

    def check(self, name: str, source: str) -> list[Violation]:
        """
        Check a file, its debt being left aside.

        Args:
            name: Its path in the package.
            source: Its code.

        Returns:
            The violations, in the order of the lines.

        """
        tree = ast.parse(source)
        ignored = documentation(tree)
        exempted = self.exempted(name)
        found = {
            Violation(name, line, rule, message)
            for node in ast.walk(tree) if id(node) not in ignored
            for line, rule, message in self.errors(node)
            if rule not in exempted
        }

        return sorted(
            found, key=lambda one: (one.line, one.rule, one.message),
        )

    def errors(self, node: ast.AST) -> Iterator[tuple[int, Rule, str]]:
        """
        Check a piece of code.

        Yields:
            The line, the rule, and what is wrong.

        """
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield from self.import_errors(node)
        elif isinstance(node, ast.Attribute):
            yield from self.write_errors(node)
        elif isinstance(node, ast.Call):
            yield from self.call_errors(node)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield from self.text_errors(node.lineno, node.value)

    @staticmethod
    def import_errors(
            node: ast.Import | ast.ImportFrom,
    ) -> Iterator[tuple[int, Rule, str]]:
        """
        Check an import.

        Yields:
            The line, the rule, and what is wrong.

        """
        names = [alias.name for alias in node.names]
        if isinstance(node, ast.ImportFrom):
            if node.module == 'sys' and 'stdout' in names:
                yield node.lineno, 'write', 'sys.stdout, use the door'
            names = [f'{ node.module }.{ name }' for name in names]
        for name in names:
            for foreign in FOREIGN:
                if name == foreign or name.startswith(f'{ foreign }.'):
                    yield node.lineno, 'import', f'{ name }, use a brick'

    @staticmethod
    def write_errors(
            node: ast.Attribute,
    ) -> Iterator[tuple[int, Rule, str]]:
        """
        Check that nothing is written past the door.

        Yields:
            The line, the rule, and what is wrong.

        """
        name = dotted(node)
        if (
                node.attr == 'print'
                or name in {'sys.stdout', 'sys.__stdout__'}
                or (
                    node.attr in CONSOLE_WRITES
                    and dotted(node.value).endswith('console')
                )
        ):
            yield node.lineno, 'write', f'{ name or node.attr }, use the door'

    def call_errors(self, node: ast.Call) -> Iterator[tuple[int, Rule, str]]:
        """
        Check the names and the colours a call is given.

        Yields:
            The line, the rule, and what is wrong.

        """
        name = dotted(node.func)
        method = name.rpartition('.')[2]
        styles: list[ast.AST | None] = [
            keyword.value for keyword in node.keywords
            if keyword.arg in STYLE_KEYWORDS
        ]
        colours: list[ast.expr] = [
            keyword.value for keyword in node.keywords
            if keyword.arg in COLOUR_KEYWORDS
        ]

        if name == 'print':
            yield node.lineno, 'write', 'print, use the door'
        elif name.endswith('Color.parse'):
            colours.extend(node.args[:1])
        elif name.endswith('Style.parse') or (
                isinstance(node.func, ast.Attribute)
                and method in STYLE_METHODS
        ):
            styles.extend(node.args[:1])
        elif method in STYLE_PLACES:
            place = STYLE_PLACES[method]
            styles.extend(node.args[place:place + 1])
        elif method in PAIRED:
            styles.extend(
                part.elts[1] for part in node.args
                if isinstance(part, ast.Tuple) and len(part.elts) > 1
            )

        for colour in colours:
            if literal := literal_colour(colour):
                yield colour.lineno, 'colour', literal
        for style in styles:
            for line, text in literals(style):
                yield from self.style_errors(line, text)

    def text_errors(
            self, line: int, text: str,
    ) -> Iterator[tuple[int, Rule, str]]:
        """
        Check a string: what it draws, and the tags it holds.

        Yields:
            The line, the rule, and what is wrong.

        """
        for colour in HEXADECIMAL.findall(text):
            yield line, 'colour', colour
        for code in CODE.findall(text):
            yield line, 'code', f'{ code!r}, use the door'
        if match := FRAME.search(text):
            yield line, 'frame', f'{ match[0] }, use a brick'

        closed = CLOSING.findall(text)
        # A tag without a name closes the last one, which has to be found
        names = set(closed) - {''}
        if '' in closed:
            names.update(OPENING.findall(text))
        for name in sorted(names):
            yield from self.style_errors(line, name)

    def style_errors(
            self, line: int, text: str,
    ) -> Iterator[tuple[int, Rule, str]]:
        """
        Check a style: attributes, then a name of the theme.

        Yields:
            The line, the rule, and what is wrong.

        """
        if text in self.theme:
            return
        for word in text.split():
            if word in self.theme:
                continue
            try:
                style = Style.parse(word)
            except StyleSyntaxError:
                yield line, 'style', f'{ text }, unknown to the theme'
                return
            if style.color is not None or word == 'on':
                yield line, 'colour', text
                return

    def run(self) -> list[str]:
        """
        Check every file, and compare what is found with the debt.

        Returns:
            What has to be changed, a line each.

        """
        messages: list[str] = []
        modules = self.modules()
        for name in modules:
            source = (self.package / name).read_text(encoding='utf-8')
            violations = self.check(name, source)
            allowed: dict[Any, int] = self.debt.get(name, {})
            counts = Counter(one.rule for one in violations)
            for rule in sorted({*counts, *allowed}):
                count, former = counts[rule], allowed.get(rule, 0)
                if count > former:
                    messages.extend(
                        str(one) for one in violations if one.rule == rule
                    )
                    if former:
                        messages.append(
                            f'{ name }: { rule }: { count } instead of'
                            f' { former }, one of the lines above is new',
                        )
                elif count < former:
                    messages.append(
                        f'{ name }: { rule }: { count } left, update'
                        f' { DEBT_FILE.name } which says { former }',
                    )

        messages.extend(
            f'{ name }: no such file, remove it from { DEBT_FILE.name }'
            for name in sorted(self.debt.keys() - set(modules))
        )

        return messages
