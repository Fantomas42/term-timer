"""Tests for the bricks of the terminal carrying words, and their page."""
import re
import unittest
from collections import Counter
from collections.abc import Callable
from collections.abc import Iterable
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
from unittest.mock import patch

from rich.style import Style
from rich.text import Text

from term_timer.interface.design.__main__ import main
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.keys import keys
from term_timer.interface.design.bricks.message import LIGHTS
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.row import GUTTER
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import HARD_SPACE
from term_timer.interface.design.bricks.text import UNDERLINED
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import named_style
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.catalogue import SPECIMENS
from term_timer.interface.design.catalogue import catalogue_blocks
from term_timer.interface.design.theme import TerminalTheme

THEME = TerminalTheme('nuit', {})

WIDTHS = range(50, 161)

LONG_NAME = 'reprise-phase-2-second-bloc-pll-et-f2l-lents'

# What a user can write: brackets, accents, combined and wide characters,
# emojis of several code points, no space, a line feed, a tab
CONTENTS = (
    '',
    'default',
    LONG_NAME,
    '[bold]not a tag[/bold] [x',
    'Éléphant à la fête, cafe\u0301 ' * 8,
    '漢字の練習' * 20,
    '🏆 record 👨\u200d👩\u200d👧 ▶\ufe0f ' * 12,
    'x' * 200,
    'first line\nsecond\tline\n',
)

# What a brick adds around a content, blanks included
DRAWN = re.compile(r'[\s│─╭╮╰╯●]+')

# What would break a line, or be copied by mistake
FORBIDDEN = re.compile(f'[\n\t{ HARD_SPACE }]')

THEMES = tuple(
    TerminalTheme(name, {'session': 'black on #ffd23f'})
    for name in ('nuit', 'dracula', 'papier')
)


def plain(lines: list[Text]) -> list[str]:
    """
    Read lines without their colours.

    Returns:
        The text of each line.

    """
    return [line.plain for line in lines]


def squeeze(text: str) -> str:
    """
    Keep what cannot be lost by folding, nor added by drawing.

    Returns:
        The text without blanks, rules nor sides.

    """
    return DRAWN.sub('', text)


def style_of(line: Text, word: str) -> Style:
    """
    Style a word is written in.

    Returns:
        Its styles put together.

    """
    start = line.plain.index(word)
    return Style.combine(
        span.style for span in line.spans
        if isinstance(span.style, Style) and span.start <= start < span.end
    )


class BrickTestCase(unittest.TestCase):
    """What every brick promises."""

    def assert_fits(self, lines: list[Text], width: int) -> None:
        """Fail when a line is too wide, or is not a single line."""
        wide = [line.plain for line in lines if line.cell_len > width]
        self.assertEqual(wide, [])
        self.assertNotRegex(''.join(plain(lines)), FORBIDDEN)

    def assert_whole(
            self, draw: Callable[[str, int], list[Text]],
    ) -> None:
        """Fail when a content is cut or overflows, at any width."""
        for content in CONTENTS:
            # Counted, a folded cell being mixed with its neighbours
            expected = Counter(squeeze(content))
            for width in WIDTHS:
                lines = draw(content, width)
                self.assert_fits(lines, width)
                found = Counter(squeeze(''.join(plain(lines))))
                self.assertLessEqual(expected, found, (content[:20], width))


class TestBeside(BrickTestCase):
    """Blocks sharing a width."""

    def test_layouts(self) -> None:
        """Side by side when they fit, one under the other otherwise."""
        first, second = [Text('ab'), Text('c')], [Text('xyz')] * 3
        self.assertEqual(
            plain(beside([first, [], second], 7, gap=2)),
            ['ab  xyz', 'c   xyz', '    xyz'],
        )
        self.assertEqual(
            plain(beside([first, second], 6, gap=2)),
            ['ab', 'c', '', 'xyz', 'xyz', 'xyz'],
        )
        self.assertEqual(beside([[], []], 50), [])

    def test_painted_blanks(self) -> None:
        """The blanks a block paints stay, the facelets of a cube."""
        facelets = Text.assemble((' D ', 'on red'), ('   ', 'on blue'))
        lines = beside([[facelets] * 2, [Text('xyz')]], 20, gap=2)
        self.assertEqual(plain(lines), [' D      xyz', ' D    '])
        self.assertEqual(lines[1].spans, facelets.spans)


class TestText(BrickTestCase):
    """Colouring, cutting, folding and aligning."""

    def test_linked(self) -> None:
        """A link keeps its page and its colour, even folded."""
        url = 'http://localhost/a%5Db/'
        for line in wrap(linked(THEME, 'first second', url), 6):
            style = style_of(line, line.plain)
            self.assertEqual(style.link, url)
            self.assertEqual(style.color, THEME.style('link').color)

    def test_wrap(self) -> None:
        """Nothing is lost, whatever the width, down to one character."""
        self.assert_whole(wrap)
        for content in CONTENTS[1:-1]:
            for width in range(2, 50):
                lines = wrap(content, width)
                self.assert_fits(lines, width)
                self.assertEqual(
                    squeeze(''.join(plain(lines))), squeeze(content), width,
                )

    def test_wrap_places(self) -> None:
        """A line is folded at a space, a long name after a hyphen."""
        self.assertEqual(
            plain(wrap('see reprise-lent now', 14)),
            ['see', 'reprise-lent', 'now'],
        )
        self.assertEqual(
            plain(wrap(LONG_NAME, 20)),
            ['reprise-phase-2-', 'second-bloc-pll-et-', 'f2l-lents'],
        )
        self.assertEqual(plain(wrap('abcdef', 4)), ['abcd', 'ef'])
        self.assertEqual(plain(wrap('漢字漢', 5)), ['漢字', '漢'])

    def test_wrap_hang(self) -> None:
        """The lines that follow are indented, after a line feed too."""
        self.assertEqual(
            plain(wrap('one two three', 9, 2)), ['one two', '  three'],
        )
        self.assertEqual(plain(wrap('one\ntwo', 9, 2)), ['one', '  two'])
        self.assertEqual(plain(wrap('  one two', 5)), ['  one', 'two'])
        self.assertEqual(plain(wrap('one\n\ntwo', 9)), ['one', '', 'two'])

    def test_wrap_empty(self) -> None:
        """An empty text is an empty line."""
        self.assertEqual(plain(wrap('', 10)), [''])

    def test_wrap_keeps_the_source(self) -> None:
        """The text given is left as it was."""
        text = Text(f'a{ HARD_SPACE }b\tc')
        wrap(text, 2)

        self.assertEqual(text.plain, f'a{ HARD_SPACE }b\tc')

    def test_hold(self) -> None:
        """Words held together move together, unless they cannot fit."""
        text = f'one { hold("two three") }'

        self.assertEqual(plain(wrap(text, 10)), ['one', 'two three'])
        self.assertEqual(plain(wrap(text, 6)), ['one', 'two', 'three'])
        self.assertEqual(plain(wrap(text, 40)), ['one two three'])

    def test_style_survives_folding(self) -> None:
        """A colour follows its word on the next line."""
        lines = wrap(paint(THEME, 'one ', ('two', 'bold good')), 4)

        self.assertEqual(plain(lines), ['one', 'two'])
        self.assertEqual(
            style_of(lines[1], 'two'), named_style(THEME, 'bold good'),
        )

    def test_one_span_a_colour(self) -> None:
        """A folded line does not repeat its colour at each word."""
        source = paint(THEME, ('one two three ', 'dim'), ('four five', 'bad'))
        lines = wrap(source, 18)

        self.assertEqual(plain(lines), ['one two three four', 'five'])
        self.assertEqual(
            [(span.start, span.end) for span in lines[0].spans],
            [(0, 14), (14, 18)],
        )

    def test_brackets(self) -> None:
        """A string is never read as tags."""
        self.assertEqual(
            paint(THEME, 'a [red]b', ('[/dim]', 'dim')).plain,
            'a [red]b[/dim]',
        )

    def test_cut(self) -> None:
        """A cut text tells it is, and measures what it was asked."""
        self.assertEqual(cut('one two three', 13).plain, 'one two three')
        self.assertEqual(cut('one two three', 9).plain, 'one two…')
        self.assertEqual(cut('one\ntwo', 9).plain, 'one two')
        for content in CONTENTS:
            for width in range(3, 50):
                self.assertLessEqual(cut(content, width).cell_len, width)

    def test_named_style(self) -> None:
        """Attributes are added to the colour of a name."""
        style = named_style(THEME, 'bold text')

        self.assertTrue(style.bold)
        self.assertEqual(style.color, THEME.style('text').color)
        self.assertEqual(named_style(THEME, 'dim'), THEME.style('dim'))
        with self.assertRaises(KeyError):
            named_style(THEME, 'bold nope')

    def test_markup(self) -> None:
        """Tags take the colours of the theme, without a background."""
        text = markup(THEME, "x [sexy-move]R U R' U'[/sexy-move] [pause].")
        style = style_of(text, 'R')

        self.assertTrue(style.underline)
        self.assertIsNone(style.bgcolor)
        self.assertEqual(style.color, THEME.style('sexy-move').color)
        self.assertFalse(style_of(text, '.').underline)
        self.assertEqual(plain(wrap(text, 9)), ['x', "R U R' U'", '.'])
        self.assertEqual(markup(THEME, r':x: \[dim]').plain, ':x: [dim]')
        with self.assertRaises(KeyError):
            markup(THEME, '[nope]x[/nope]')

    def test_underlined(self) -> None:
        """Every trigger has a colour in the theme."""
        for name in UNDERLINED:
            self.assertIn(name, THEME)

    def test_align(self) -> None:
        """A line is filled on either side, its colour being left alone."""
        line = Text('漢', style='underline')

        self.assertEqual(align(line, 4).plain, '漢  ')
        self.assertEqual(align(line, 4, right=True).plain, '  漢')
        self.assertEqual(align(line, 1).plain, '漢')
        self.assertEqual(align(line, 4).spans[0].end, 1)

    def test_flow(self) -> None:
        """An item goes whole to the next line."""
        self.assertEqual(
            plain(flow(['one two', 'three', 'four'], 15)),
            ['one two   three', 'four'],
        )
        self.assertEqual(
            plain(flow(['one', 'two', 'three'], 9, gap=1, hang=2)),
            ['one two', '  three'],
        )
        self.assertEqual(flow([], 10), [])
        self.assert_whole(
            lambda content, width: flow(['first', content, 'last'], width),
        )

    def test_wrap_too_narrow(self) -> None:
        """A sign wider than the line stays whole, on a line of its own."""
        self.assertEqual(plain(wrap('漢字', 1)), ['漢', '字'])


class TestFrame(BrickTestCase):
    """The frame and the section."""

    @staticmethod
    def fill(
            name: str, sides: bool | None,  # ruff: ignore[boolean-annotated-positional-parameter]
            content: str, width: int,
    ) -> list[Text]:
        """
        Draw a frame with a content in one of its places.

        Returns:
            Its lines.

        """
        texts = {
            'title': 'T', 'state': 'S', 'foot': 'F', 'body': 'B',
            name: content,
        }
        return frame(
            THEME, texts['title'], [texts['body']], width,
            state=texts['state'], foot=texts['foot'], sides=sides,
        )

    def test_wide(self) -> None:
        """The state is on the top rule, the foot on the bottom one."""
        self.assertEqual(
            plain(frame(
                THEME, 'Title', ['body'], 30, state='on', foot='end',
                sides=True,
            )),
            [
                '╭─ ● Title ───────────── on ─╮',
                '│ body                       │',
                '╰────────────────────── end ─╯',
            ],
        )

    def test_narrow(self) -> None:
        """Under 80 columns, a rule is left, and the sides leave."""
        self.assertEqual(
            plain(frame(THEME, 'Title', ['body'], 50, dot=None)),
            ['── Title ' + '─' * 41, 'body'],
        )
        self.assertEqual(
            plain(frame(THEME, 'Title', [], 50, foot='end'))[-1],
            '─' * 43 + ' end ──',
        )
        self.assertEqual(plain(frame(THEME, 'T', [], 79))[0][0], '─')
        self.assertEqual(plain(frame(THEME, 'T', [], 80))[0][0], '╭')

    def test_same_width(self) -> None:
        """Every line of a frame with sides ends at the same column."""
        for content in CONTENTS:
            for width in (50, 80, 137):
                lines = frame(
                    THEME, content, [content], width,
                    state=content, foot=content, sides=True,
                )
                self.assertEqual({line.cell_len for line in lines}, {width})

    def test_contents(self) -> None:
        """A text too long for its rule goes to the body, whole."""
        for name in ('title', 'state', 'foot', 'body'):
            with self.subTest(name=name):
                self.assert_whole(partial(self.fill, name, None))

    def test_contents_between_sides(self) -> None:
        """The same with sides, whatever the width."""
        for name in ('title', 'state', 'foot', 'body'):
            with self.subTest(name=name):
                self.assert_whole(partial(self.fill, name, True))  # ruff: ignore[boolean-positional-value-in-call]

    def test_colours(self) -> None:
        """The light is the one of the frame, unless told otherwise."""
        top = frame(THEME, 'T', [], 80, colour='good')[0]
        self.assertEqual(style_of(top, '●'), THEME.style('good'))
        self.assertEqual(style_of(top, '╭'), THEME.style('good'))

        top = frame(THEME, 'T', [], 80, dot='step-oll')[0]
        self.assertEqual(style_of(top, '●'), THEME.style('step-oll'))
        self.assertEqual(style_of(top, '╭'), THEME.style('line'))

    def test_living(self) -> None:
        """A frame still alive is open, its body where it will be closed."""
        self.assertEqual(
            plain(living_frame(THEME, 'Title', ['body'], 90, state='on')),
            ['╭─ ● Title   on', '│ body'],
        )
        self.assertEqual(
            plain(living_frame(THEME, 'Title', ['body'], 50)),
            ['── ● Title', 'body'],
        )
        for content in CONTENTS:
            for width in (50, 80, 137):
                closed = frame(THEME, 'T', [content], width, foot='F')
                self.assertEqual(
                    [line.rstrip(' │') for line in plain(closed)[1:-1]],
                    [line.rstrip(' │') for line in plain(
                        living_frame(THEME, 'T', [content], width),
                    )[1:]],
                )
        for name in ('title', 'state', 'body'):
            with self.subTest(name=name):
                self.assert_whole(partial(self.fill_living, name))

    @staticmethod
    def fill_living(name: str, content: str, width: int) -> list[Text]:
        """
        Draw a living frame with a content in one of its places.

        Returns:
            Its lines.

        """
        texts = {'title': 'T', 'state': 'S', 'body': 'B', name: content}

        return living_frame(
            THEME, texts['title'], [texts['body']], width,
            state=texts['state'],
        )

    def test_inner(self) -> None:
        """The body is measured the way it is drawn."""
        self.assertEqual(inner(100), 96)
        self.assertEqual(inner(60), 60)
        self.assertEqual(inner(60, sides=True), 56)
        self.assertEqual(inner(100, sides=False), 100)

    def test_section(self) -> None:
        """The rule goes from the title to the note."""
        self.assertEqual(
            plain(section(THEME, 'Ao', 20, '12 solves')),
            ['Ao ─────── 12 solves'],
        )
        self.assertEqual(
            plain(section(THEME, 'Ao', 20)), ['Ao ' + '─' * 17],
        )
        self.assertEqual(
            plain(section(THEME, 'Ao', 12, '1234567890')),
            ['Ao ─────────', '1234567890'],
        )
        self.assert_whole(lambda text, w: section(THEME, text, w))
        self.assert_whole(lambda text, w: section(THEME, 'T', w, text))

    def test_living_sides(self) -> None:
        """The sides asked for win over the width."""
        self.assertEqual(
            plain(living_frame(THEME, 'Title', ['body'], 50, sides=True)),
            ['╭─ ● Title', '│ body'],
        )
        self.assertEqual(
            plain(living_frame(THEME, 'Title', ['body'], 90, sides=False)),
            ['── ● Title', 'body'],
        )


class TestSheet(BrickTestCase):
    """The sheet."""

    pairs = (('A', '1'), ('Bb', '22'), ('C', '3'))

    def test_columns(self) -> None:
        """The pairs are read down, in as many columns as possible."""
        self.assertEqual(
            plain(sheet(THEME, self.pairs, 15)),
            ['A   1    C   3', 'Bb  22'],
        )
        self.assertEqual(
            plain(sheet(THEME, self.pairs, 50)), ['A   1    Bb  22   C   3'],
        )
        self.assertEqual(
            plain(sheet(THEME, self.pairs, 50, columns=1)),
            ['A   1', 'Bb  22', 'C   3'],
        )

    def test_contents(self) -> None:
        """A long value is folded under itself, a long label is kept."""
        self.assertEqual(
            plain(sheet(THEME, [('Name', 'one two')], 12)),
            ['Name  one', '      two'],
        )
        self.assertEqual(sheet(THEME, [], 50), [])
        self.assert_whole(
            lambda text, w: sheet(THEME, [('A', text), ('B', '1')], w),
        )
        self.assert_whole(
            lambda text, w: sheet(THEME, [(text, '1'), ('B', '1')], w),
        )


class TestTable(BrickTestCase):
    """The table."""

    columns = (
        Column('Name', fold=8),
        Column('Total', right=True),
        Column('Share', right=True, rank=1),
        Column('Rate', right=True, rank=2),
    )
    rows = (('reprise-lent', '12', '1.5%', '4.2'),)

    @staticmethod
    def fill(columns: list[Column], content: str, width: int) -> list[Text]:
        """
        Draw a table of two columns with a content in the first one.

        Returns:
            Its lines.

        """
        rows = [['default', '1'], [content, '1197']]
        return table(THEME, columns, rows, width)

    def draw(self, width: int) -> list[str]:
        """
        Draw the table of the class.

        Returns:
            Its lines.

        """
        return plain(table(THEME, self.columns, self.rows, width))

    def test_order(self) -> None:
        """Gaps, then folds down to the floor, then columns by rank."""
        self.assertEqual(self.draw(80), [
            'Name          Total  Share  Rate',
            '────────────────────────────────',
            'reprise-lent     12   1.5%   4.2',
        ])
        self.assertEqual(self.draw(29), [
            'Name         Total Share Rate',
            '─────────────────────────────',
            'reprise-lent    12  1.5%  4.2',
        ])
        self.assertEqual(self.draw(25), [
            'Name     Total Share Rate',
            '─────────────────────────',
            'reprise-    12  1.5%  4.2',
            'lent',
        ])
        self.assertEqual(self.draw(24)[0], 'Name         Total Share')
        self.assertEqual(self.draw(19)[0], 'Name          Total')
        self.assertEqual(self.draw(15)[0], 'Name      Total')

    def test_same_rank(self) -> None:
        """Columns of the same rank leave together."""
        columns = [Column('A'), Column('Bbbb', rank=1), Column('C', rank=1)]

        self.assertEqual(
            plain(table(THEME, columns, [['1', '2', '3']], 7))[0], 'A',
        )

    def test_empty(self) -> None:
        """Without a row, the titles are left."""
        self.assertEqual(
            plain(table(THEME, [Column('A'), Column('Bb')], [], 50)),
            ['A  Bb', '─────'],
        )

    def test_missing_cell(self) -> None:
        """A row that does not match the columns is an error."""
        with self.assertRaises(ValueError):
            table(THEME, [Column('A'), Column('B')], [['1']], 50)

    def test_under(self) -> None:
        """A line under a row takes the whole width, indented."""
        lines = plain(table(
            THEME, [Column('A')], [['1'], Under('one two three', 2)], 9,
        ))

        self.assertEqual(lines, ['A', '─', '1', '  one two', '  three'])

    def test_contents(self) -> None:
        """No cell, title or line is cut, even without a column to fold."""
        for fold in (0, 14):
            columns = [Column('Name', fold=fold), Column('N', right=True)]
            self.assert_whole(partial(self.fill, columns))
        self.assert_whole(lambda text, w: table(
            THEME, [Column(text), Column('N')], [['a', '1']], w,
        ))
        self.assert_whole(lambda text, w: table(
            THEME, [Column('N')], [['1'], Under(text, 4)], w,
        ))

    def test_wide_cells(self) -> None:
        """Several cells wider than the screen share it."""
        for width in WIDTHS:
            lines = table(
                THEME, [Column('A', fold=20), Column('B'), Column('C')],
                [['x' * 90, '漢' * 60, 'z' * 30]], width,
            )
            self.assert_fits(lines, width)
            text = ''.join(plain(lines))
            self.assertEqual(text.count('x'), 90)
            self.assertEqual(text.count('漢'), 60)
            self.assertEqual(text.count('z'), 30)


class TestSessionBricks(BrickTestCase):
    """The labelled line, the message and the keys."""

    def test_row(self) -> None:
        """The value is folded under itself."""
        self.assertEqual(
            plain(row(THEME, 'Scramble', 'R U F', GUTTER + 3)),
            ['Scramble    R U', '            F'],
        )
        self.assertEqual(plain(row(THEME, '', 'x', 50)), ['            x'])
        self.assertEqual(
            plain(row(THEME, 'A rather long one', 'x', 50)),
            ['A rather long one', '            x'],
        )
        self.assert_whole(lambda text, w: row(THEME, 'Label', text, w))
        self.assert_whole(lambda text, w: row(THEME, text, 'value', w))

    def test_message(self) -> None:
        """Each kind has a sign of its own, the sentence hanging from it."""
        self.assertEqual(
            plain(message(THEME, 'bad', 'one two', 6)), ['✕ one', '  two'],
        )
        self.assertEqual(
            len({light for light, _ in LIGHTS.values()}), len(LIGHTS),
        )
        for kind in LIGHTS:
            self.assert_whole(partial(message, THEME, kind))

    def test_keys(self) -> None:
        """The gesture is shown from 80 columns, a key is never split."""
        offered = [
            Key('any key', 'Save & next', 'U R'), Key('q', 'Save & quit', 'D'),
        ]

        self.assertEqual(
            plain(keys(THEME, offered, 80)),
            ['any key ↺UR Save & next   q ↺D Save & quit'],
        )
        self.assertEqual(
            plain(keys(THEME, offered, 79)),
            ['any key Save & next   q Save & quit'],
        )
        self.assertEqual(
            plain(keys(THEME, offered, 80, gestures=False)),
            plain(keys(THEME, offered, 79)),
        )
        self.assertEqual(
            plain(keys(THEME, offered, 30, gestures=True)),
            ['any key ↺UR Save & next', 'q ↺D Save & quit'],
        )
        for width in WIDTHS:
            self.assert_fits(keys(THEME, offered * 6, width), width)


class CataloguePages(BrickTestCase):
    """
    Every brick at every width, in a theme.

    A page is drawn once for all it is checked for, and the widths are
    shared between tests run side by side.
    """

    theme = THEME

    def assert_pages(self, widths: Iterable[int]) -> None:
        """Fail when a brick overflows or cuts anything."""
        for width in widths:
            head, *blocks = catalogue_blocks(self.theme, width)
            self.assert_fits(head, width)
            for specimen, lines in zip(SPECIMENS, blocks, strict=True):
                with self.subTest(brick=specimen.title, width=width):
                    self.assert_fits(lines, width)
                    # Only the first one shows a text cut, and the last one
                    # cuts a name
                    if specimen not in {SPECIMENS[0], SPECIMENS[-1]}:
                        text = ''.join(plain(lines))
                        self.assertNotIn('…', text.replace('FB22…', ''))


class TestCatalogueNuit(CataloguePages):
    """The pages of the default theme."""

    theme = THEMES[0]

    def test_narrow(self) -> None:
        """Every brick holds, frames without their sides."""
        self.assert_pages(WIDTHS[:30])

    def test_standard(self) -> None:
        """Every brick holds from 80 columns."""
        self.assert_pages(WIDTHS[30:70])

    def test_wide(self) -> None:
        """Every brick holds from 120 columns."""
        self.assert_pages(WIDTHS[70:])


class TestCatalogueDracula(TestCatalogueNuit):
    """The pages of the second theme."""

    theme = THEMES[1]


class TestCataloguePapier(TestCatalogueNuit):
    """The pages of the light theme."""

    theme = THEMES[2]


class TestCatalogue(BrickTestCase):
    """The page showing every brick."""

    @patch('cubing_algs.display.vcube.USE_COLORS', new=True)
    def test_backgrounds(self) -> None:
        """Only the cube and the status bar paint a background."""
        painting = set()
        for theme in THEMES:
            for specimen in SPECIMENS:
                for line in specimen.draw(theme, 100):
                    for span in line.spans:
                        assert isinstance(span.style, Style)  # ruff: ignore[assert]
                        if span.style.bgcolor is not None:
                            painting.add(specimen.title)

        self.assertEqual(painting, {'Cube', 'Status bar'})

    def test_command(self) -> None:
        """The page is written at the width asked, in the theme asked."""
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(
                main(['catalogue', '--width', '60', '--theme', 'papier']), 0,
            )

        lines = output.getvalue().splitlines()
        self.assertEqual(lines[0], 'Papier · 60 columns')
        for specimen in SPECIMENS:
            self.assertTrue(
                any(line.startswith(f'{ specimen.title } ─')
                    for line in lines),
            )

    def test_too_narrow(self) -> None:
        """A width under the one of the bricks is refused."""
        with (
            redirect_stderr(StringIO()) as error,
            self.assertRaises(SystemExit),
        ):
            main(['catalogue', '--width', '20'])

        self.assertIn('50', error.getvalue())
