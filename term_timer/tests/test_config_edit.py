"""Tests for the sections of the configuration editor."""
import asyncio
import tempfile
import unittest
from collections.abc import Callable
from contextlib import AsyncExitStack
from functools import partial
from pathlib import Path
from typing import Any
from typing import ClassVar
from unittest.mock import patch

import rtoml
from textual.app import App
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button
from textual.widgets import Checkbox
from textual.widgets import Collapsible
from textual.widgets import Input
from textual.widgets import Select
from textual.widgets import SelectionList
from textual.widgets import Static
from textual.widgets import TabbedContent

from term_timer.config_edit.app import ConfigEditApp
from term_timer.config_edit.app import run_config_edit
from term_timer.config_edit.sections import BluetoothSection
from term_timer.config_edit.sections import ConfigSection
from term_timer.config_edit.sections import DisplaySection
from term_timer.config_edit.sections import ServerSection
from term_timer.config_edit.toolbar import ConfigToolbar

# Ceiling guarding against a section that never finishes loading,
# not an expected wait: the settle returns as soon as it is loaded.
SETTLE_TIMEOUT = 20.0

MULTI_CUBE_CONFIG: dict[str, Any] = {
    'bluetooth': {
        'default': 'weilong',
        'use_gyroscope': True,
        'rotation_threshold': 75.0,
        'cubes': {
            'gan12': {
                'name': 'GAN 12 ui FreePlay',
                'address': 'AA:BB:CC:DD:EE:FF',
            },
            'weilong': {
                'name': 'MoYu WeiLong v10 AI',
                'address': '11:22:33:44:55:77',
                'use_gyroscope': False,
                'rotation_threshold': 60.0,
            },
        },
    },
}


class BluetoothSectionApp(App[None]):
    """Editor reduced to the section under test, screen to itself."""

    @staticmethod
    def compose() -> ComposeResult:
        """
        Compose the section alone.

        Yields:
            The Bluetooth section, filling the screen.

        """
        yield BluetoothSection()


class BluetoothSectionTestCase(unittest.IsolatedAsyncioTestCase):
    """Base driving the editor on a given configuration."""

    config: ClassVar[dict[str, Any]] = MULTI_CUBE_CONFIG

    async def asyncSetUp(self) -> None:
        """Open the editor on the Bluetooth section."""
        patcher = patch(
            'term_timer.config_edit.sections.CONFIG',
            self.config,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.app = BluetoothSectionApp()

        stack = AsyncExitStack()
        self.pilot = await stack.enter_async_context(self.app.run_test())
        self.addAsyncCleanup(stack.aclose)

        self.section = self.app.query_one(BluetoothSection)

        await self.settle()

    async def settle(self) -> None:
        """
        Let the editor answer, instead of guessing how long it takes.

        The section loads itself on a timer and only drops its loading
        flag once the cards are mounted, so waiting on that flag returns
        as soon as the screen is the one the test is about.
        """
        async with asyncio.timeout(SETTLE_TIMEOUT):
            while self.section.is_loading:
                await self.pilot.pause()

    @property
    def saved(self) -> dict[str, Any]:
        """The Bluetooth table the editor would write."""
        return dict(self.section.get_config_data()['bluetooth'])


class TestBluetoothSectionCubes(BluetoothSectionTestCase):
    """Tests for editing the list of cubes."""

    async def test_every_cube_is_loaded(self) -> None:
        """Each configured cube gets its own card."""
        self.assertEqual(
            [card.label_value for card in self.section.cards],
            ['gan12', 'weilong'],
        )

    async def test_saving_round_trips_the_cubes(self) -> None:
        """Saving without touching anything gives the configuration back."""
        self.assertEqual(
            self.saved['cubes'],
            MULTI_CUBE_CONFIG['bluetooth']['cubes'],
        )

    async def test_inherited_settings_stay_out_of_the_file(self) -> None:
        """A cube overriding nothing writes no override."""
        self.assertNotIn('use_gyroscope', self.saved['cubes']['gan12'])
        self.assertNotIn('rotation_threshold', self.saved['cubes']['gan12'])

    async def test_default_cube_is_kept(self) -> None:
        """The designated cube survives a load and a save."""
        self.assertEqual(self.saved['default'], 'weilong')

    async def test_adding_a_cube(self) -> None:
        """A cube added and named is written out."""
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()

        card = self.section.cards[-1]
        card.query_one('.cube-label', Input).value = 'newcube'
        card.query_one('.cube-address', Input).value = '99:88:77:66:55:44'
        await self.pilot.pause()

        self.assertEqual(
            self.saved['cubes']['newcube'],
            {'address': '99:88:77:66:55:44'},
        )

    async def test_empty_fields_write_no_key(self) -> None:
        """A field left empty stays out of the file, never an empty value."""
        card = self.section.cards[0]
        card.query_one('.cube-address', Input).value = ''
        await self.pilot.pause()

        self.assertEqual(
            self.saved['cubes']['gan12'],
            {'name': 'GAN 12 ui FreePlay'},
        )

    async def test_renaming_the_default_cube_keeps_it(self) -> None:
        """The designated cube stays designated once relabelled."""
        card = self.section.cards[1]
        card.query_one('.cube-label', Input).value = 'moyu'
        await self.pilot.pause()

        self.assertEqual(self.saved['default'], 'moyu')

    async def test_renaming_the_default_cube_too_early(self) -> None:
        """A choice told late, under its former label, changes nothing."""
        select = self.section.query_one('#default', Select)
        select.post_message(Select.Changed(select, 'weilong'))
        card = self.section.cards[1]
        card.query_one('.cube-label', Input).value = 'moyu'
        await self.pilot.pause()

        self.assertEqual(self.saved['default'], 'moyu')

    async def test_renaming_another_cube_keeps_the_default(self) -> None:
        """Relabelling a cube leaves the designated one alone."""
        card = self.section.cards[0]
        card.query_one('.cube-label', Input).value = 'gan'
        await self.pilot.pause()

        self.assertEqual(self.saved['default'], 'weilong')

    async def test_an_unnamed_cube_is_dropped(self) -> None:
        """A cube left without a label reaches nothing, so it is dropped."""
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()

        self.assertEqual(list(self.saved['cubes']), ['gan12', 'weilong'])

    async def test_removing_a_cube(self) -> None:
        """A removed cube leaves the configuration."""
        self.section.cards[0].query_one('.cube-remove', Button).press()
        await self.pilot.pause()

        self.assertEqual(list(self.saved['cubes']), ['weilong'])

    async def test_removing_the_default_cube_clears_it(self) -> None:
        """Removing the designated cube leaves the choice to the scan."""
        self.section.cards[1].query_one('.cube-remove', Button).press()
        await self.pilot.pause()

        self.assertEqual(self.saved['default'], '')


class TestBluetoothSectionReset(BluetoothSectionTestCase):
    """Tests for the cubes coming back as they were."""

    async def test_reset(self) -> None:
        """The cards are the ones of the file, the default one included."""
        former = self.saved
        self.section.cards[0].query_one('.cube-label', Input).value = 'other'
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()
        self.assertNotEqual(self.saved, former)

        for _ in range(2):
            self.section.load_config()
            await self.pilot.pause()

            self.assertEqual(len(self.section.cards), len(former['cubes']))
            self.assertEqual(self.saved, former)

    async def test_adding_after_a_removal(self) -> None:
        """A cube can be added once another one is gone."""
        count = len(self.section.cards)
        self.section.cards[0].query_one('.cube-remove', Button).press()
        await self.pilot.pause()
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()

        self.assertEqual(len(self.section.cards), count)


class TestBluetoothSectionFolding(BluetoothSectionTestCase):
    """Tests for the cards folding the cubes they edit."""

    @property
    def titles(self) -> list[str]:
        """The line each card shows while folded."""
        return [
            card.query_one(Collapsible).title
            for card in self.section.cards
        ]

    async def test_configured_cubes_are_folded(self) -> None:
        """An already configured cube opens folded."""
        self.assertEqual(
            [
                card.query_one(Collapsible).collapsed
                for card in self.section.cards
            ],
            [True, True],
        )

    async def test_folded_card_names_its_cube(self) -> None:
        """A folded card tells which cube it holds."""
        self.assertEqual(
            self.titles,
            [
                'gan12 - GAN 12 ui FreePlay - AA:BB:CC:DD:EE:FF',
                'weilong - MoYu WeiLong v10 AI - 11:22:33:44:55:77',
            ],
        )

    async def test_folded_cubes_share_the_screen(self) -> None:
        """Every cube stays visible at once, none pushed off screen."""
        heights = [card.region.height for card in self.section.cards]

        self.assertLess(sum(heights), self.section.container_size.height)

    async def test_expanded_fields_are_not_clipped(self) -> None:
        """A row is as tall as its widgets, help lines included."""
        card = self.section.cards[0]
        card.query_one(Collapsible).collapsed = False
        await self.pilot.pause()

        for container in card.query('.field-container').results(Vertical):
            self.assertGreaterEqual(
                container.region.height,
                sum(child.region.height for child in container.children),
            )

    async def test_added_cube_opens_alone(self) -> None:
        """The cube being added is the one worth showing expanded."""
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()

        self.assertEqual(
            [
                card.query_one(Collapsible).collapsed
                for card in self.section.cards
            ],
            [True, True, False],
        )
        self.assertEqual(self.titles[-1], 'New cube')

    async def test_title_follows_the_fields(self) -> None:
        """Naming a cube names its card right away."""
        self.section.query_one('.cube-add', Button).press()
        await self.pilot.pause()

        card = self.section.cards[-1]
        card.query_one('.cube-label', Input).value = 'aichuan'
        card.query_one('.cube-name', Input).value = 'MoYu AI'
        await self.pilot.pause()

        self.assertEqual(self.titles[-1], 'aichuan - MoYu AI')


class TestConfigEditApp(unittest.IsolatedAsyncioTestCase):
    """Tests for the editor hosting the sections it is made of."""

    async def test_bluetooth_tab_shows_its_section(self) -> None:
        """The section the other tests drive alone is on the Bluetooth tab."""
        app = ConfigEditApp()

        async with app.run_test() as pilot:
            app.query_one(TabbedContent).active = 'bluetooth-tab'
            await pilot.pause()

            section = app.query_one(BluetoothSection)

            self.assertTrue(section.is_on_screen)


class TestEditing(unittest.IsolatedAsyncioTestCase):
    """Tests for the whole editor, writing in a throwaway file."""

    async def asyncSetUp(self) -> None:
        """Open the editor on a configuration of its own."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config_file = Path(directory.name) / 'config.toml'

        for target, value in (
                ('sections.CONFIG', {'timer': {'motto': 'Hop'}}),
                ('toolbar.CONFIG_FILE', self.config_file),
        ):
            patcher = patch(f'term_timer.config_edit.{ target }', value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.app = ConfigEditApp()
        stack = AsyncExitStack()
        self.pilot = await stack.enter_async_context(self.app.run_test())
        self.addAsyncCleanup(stack.aclose)
        await self.wait(
            lambda: not any(
                section.is_loading
                for section in self.app.query(ConfigSection)
            ),
        )

    async def wait(self, done: Callable[[], bool]) -> None:
        """Let the editor work until something is done."""
        async with asyncio.timeout(SETTLE_TIMEOUT):
            while not done():
                await self.pilot.pause()

    async def change(self, motto: str) -> None:
        """Type another motto."""
        self.app.query_one('#motto', Input).value = motto
        await self.wait(lambda: self.app.has_unsaved_changes)

    @property
    def status(self) -> str:
        """What the toolbar says."""
        toolbar = self.app.query_one(ConfigToolbar)
        return str(toolbar.query_one('.status-message', Static).render())

    async def test_save(self) -> None:
        """Every section is written, and nothing is left to save."""
        await self.change('Zou')
        self.assertIn('unsaved', self.app.sub_title)

        await self.pilot.press('ctrl+s')
        await self.wait(lambda: not self.app.has_unsaved_changes)

        written = rtoml.load(self.config_file)
        self.assertEqual(written['timer']['motto'], 'Zou')
        self.assertEqual(
            set(written),
            {'timer', 'cube', 'trainer', 'display', 'bluetooth',
             'statistics', 'server'},
        )
        self.assertNotIn('unsaved', self.app.sub_title)
        self.assertIn('saved successfully', self.status)

    async def test_save_button(self) -> None:
        """The button does what the key does."""
        self.app.query_one('#save-btn', Button).press()
        await self.wait(self.config_file.exists)

        self.assertIn('saved successfully', self.status)

    async def test_reset(self) -> None:
        """The former values come back, nothing being written."""
        motto = self.app.query_one('#motto', Input)
        for reset in (
                self.app.action_reset,
                self.app.query_one('#reset-btn', Button).press,
        ):
            await self.change('Zou')
            reset()
            await self.wait(lambda: motto.value == 'Hop')
            self.assertIn('reset', self.status)
        self.assertFalse(self.config_file.exists())

    async def test_every_field_is_a_change(self) -> None:
        """A box ticked or an item chosen has to be saved too."""
        slots = self.app.query_one('#xcross-slots', SelectionList)
        for change in (
                self.app.query_one('#steps', Checkbox).toggle,
                slots.select_all,
        ):
            self.app.mark_saved()
            change()
            await self.wait(lambda: self.app.has_unsaved_changes)

    async def test_port_out_of_range(self) -> None:
        """A port nobody can listen to is the default one."""
        section = self.app.query_one(ServerSection)
        for typed, port in (('80', 8333), ('9000', 9000), ('', 8333)):
            with self.subTest(typed):
                section.query_one('#port', Input).value = typed
                self.assertEqual(
                    section.get_config_data()['server']['port'], port,
                )

    async def test_cancel(self) -> None:
        """Leaving writes nothing, whatever was changed."""
        for changed, leave in (
                (False, self.app.action_cancel),
                (True, self.app.action_cancel),
                (True, self.app.query_one('#cancel-btn', Button).press),
        ):
            self.app.has_unsaved_changes = changed
            with patch.object(self.app, 'exit') as left:
                leave()
                await self.wait(partial(getattr, left, 'called'))
        self.assertFalse(self.config_file.exists())


class TestLonelyToolbar(unittest.IsolatedAsyncioTestCase):
    """Tests for the toolbar and a section out of the editor."""

    @staticmethod
    async def test_nothing_to_save() -> None:
        """An application that is no editor is left alone."""
        app = BluetoothSectionApp()
        async with app.run_test():
            toolbar = ConfigToolbar()
            await app.mount(toolbar)
            with patch.object(ConfigToolbar, 'write_config_file') as write:
                toolbar.save_config()
                toolbar.reset_config()
                # Nor is a button of someone else one of the toolbar
                toolbar.on_button_pressed(Button.Pressed(Button('?')))

        write.assert_not_called()

    def test_section_without_settings(self) -> None:
        """A section has nothing to give until it says so."""
        section = ConfigSection()
        section.load_config()

        self.assertEqual(section.get_config_data(), {})


class TestRun(unittest.IsolatedAsyncioTestCase):
    """Tests for the start of the editor."""

    @staticmethod
    async def test_run() -> None:
        """The editor is run until it is left."""
        with patch.object(ConfigEditApp, 'run_async') as run_async:
            await run_config_edit()

        run_async.assert_awaited_once_with()


class TestDisplaySectionTheme(unittest.IsolatedAsyncioTestCase):
    """Tests for choosing the theme of the terminal."""

    async def edit(self, display: dict[str, Any], choice: str = '') -> Any:  # ruff: ignore[any-type]
        """
        Open the editor on a configuration, and choose a theme.

        Returns:
            The theme the editor would write.

        """
        app = ConfigEditApp()
        with patch(
            'term_timer.config_edit.sections.CONFIG', {'display': display},
        ):
            async with app.run_test() as pilot:
                section = app.query_one(DisplaySection)
                async with asyncio.timeout(SETTLE_TIMEOUT):
                    while section.is_loading:
                        await pilot.pause()
                if choice:
                    section.query_one('#theme', Select).value = choice
                    await pilot.pause()
                    self.assertTrue(app.has_unsaved_changes)

                return section.get_config_data()['display']['theme']

    async def test_configured(self) -> None:
        """The theme of the file is the one selected."""
        self.assertEqual(await self.edit({'theme': 'papier'}), 'papier')

    async def test_chosen(self) -> None:
        """Another theme can be chosen."""
        self.assertEqual(await self.edit({}, 'dracula'), 'dracula')

    async def test_missing_or_unknown(self) -> None:
        """No theme, or one that does not exist, is the default one."""
        self.assertEqual(await self.edit({}), 'nuit')
        self.assertEqual(await self.edit({'theme': 'solarized'}), 'nuit')


class TestWriteConfigFile(unittest.TestCase):
    """Tests for writing the edited configuration back to the file."""

    def setUp(self) -> None:
        """Point the toolbar at a throwaway configuration file."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        self.config_file = Path(directory.name) / 'config.toml'

        patcher = patch(
            'term_timer.config_edit.toolbar.CONFIG_FILE',
            self.config_file,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, content: str) -> None:
        """Install a configuration file to be edited."""
        self.config_file.write_text(content, encoding='utf-8')

    @property
    def written(self) -> dict[str, Any]:
        """The configuration as it stands on disk."""
        return rtoml.load(self.config_file)

    def test_sections_are_written(self) -> None:
        """The edited sections land in the file."""
        ConfigToolbar.write_config_file({'timer': {'sound': 'audio'}})

        self.assertEqual(self.written['timer']['sound'], 'audio')

    def test_missing_file_is_created(self) -> None:
        """Saving without a configuration file writes a new one."""
        ConfigToolbar.write_config_file({'timer': {'countdown': 3.0}})

        self.assertEqual(self.written, {'timer': {'countdown': 3.0}})

    def test_unknown_sections_survive(self) -> None:
        """A section the editor ignores, like the theme, is kept."""
        self.write(
            '[ui]\n'
            'timer_base = "bold #FF0000"\n',
        )

        ConfigToolbar.write_config_file({'timer': {'sound': 'audio'}})

        self.assertEqual(self.written['ui']['timer_base'], 'bold #FF0000')

    def test_unknown_keys_survive(self) -> None:
        """A key the editor ignores inside an edited section is kept."""
        self.write(
            '[timer]\n'
            'sound = "beep"\n'
            'experimental = true\n',
        )

        ConfigToolbar.write_config_file({'timer': {'sound': 'audio'}})

        self.assertEqual(
            self.written['timer'],
            {'sound': 'audio', 'experimental': True},
        )

    def test_removed_cube_is_forgotten(self) -> None:
        """A table the editor owns is replaced, not merged."""
        self.write(
            '[bluetooth]\n'
            'default = ""\n'
            '\n'
            '[bluetooth.cubes.gan12]\n'
            'name = "GAN 12 ui FreePlay"\n'
            '\n'
            '[bluetooth.cubes.weilong]\n'
            'name = "MoYu WeiLong v10 AI"\n',
        )

        ConfigToolbar.write_config_file(
            {
                'bluetooth': {
                    'default': '',
                    'cubes': {'gan12': {'name': 'GAN 12 ui FreePlay'}},
                },
            },
        )

        self.assertEqual(list(self.written['bluetooth']['cubes']), ['gan12'])
