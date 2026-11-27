"""击落参数的表单转换、风格隔离、能力限制和翻译"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLabel

from rw_creature_pet.config import AppConfig
from rw_creature_pet.i18n import language_manager, tr
from rw_creature_pet.oracle.ui.settings import OracleSettingsDialog
from rw_creature_pet.presets.behavior_styles import DIMENSION_PATHS
from rw_creature_pet.settings_store import SettingsStore
from tests.oracle.character_fixture import geometry_assets, isolate_characters

PREFIX = 'oracle.cursor_strike.'


class CursorStrikeSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        isolate_characters(self, self.root)
        self.enterContext(patch('rw_creature_pet.presets.library.default_appearance_directory',
                                return_value=self.root/'appearances'))
        game = self.root/'game'
        (game/'RainWorld_Data').mkdir(parents=True)
        (game/'RainWorld_Data/resources.assets').touch()
        self.d = OracleSettingsDialog(AppConfig(game_dir=game), SettingsStore(self.root/'settings.json'),
                                      assets=geometry_assets())
        self.d.preset_workflow.set_autosave(False)
        self.enterContext(patch.object(self.d, 'space_assessment', return_value=None))

    def tearDown(self):
        self.d.shutdown()
        self.d.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        language_manager().set_language('zh')

    def test_settings_are_independent_of_style_and_percent_roundtrips(self):
        d, c = self.d, self.d.controls
        group = d.behavior_styles.groups['drag_reactions']
        self.assertFalse(c[PREFIX+'hold_seconds'].isEnabled())
        c[PREFIX+'enabled'].setChecked(True)
        c[PREFIX+'hold_seconds'].setValue(4.5)
        c[PREFIX+'interval_seconds'].setValue(2.5)
        c[PREFIX+'probability'].setValue(77.5)
        value = d.candidate().oracle.cursor_strike
        self.assertEqual((value.hold_seconds, value.interval_seconds, value.probability), (4.5, 2.5, .775))
        self.assertFalse(any(p.startswith(PREFIX) for paths in DIMENSION_PATHS.values() for p in paths))
        for name in ('enabled', 'hold_seconds', 'interval_seconds', 'probability'):
            self.assertFalse(group.content.isAncestorOf(c[PREFIX+name]))
        for style in d.behavior_styles.library.for_dimension('drag_reactions'):
            group.selector.setCurrentIndex(group.selector.findData(style.id))
            group.selector.activated.emit(group.selector.currentIndex())
            self.assertEqual(d.candidate().oracle.cursor_strike, value)
        c['oracle.drag_reactions.enabled'].setChecked(False)
        self.assertTrue(c[PREFIX+'hold_seconds'].isEnabled())
        c['oracle.body_appearance'].setValue('prince')
        d.sync_dependencies()
        self.assertFalse(c[PREFIX+'enabled'].isEnabled())
        self.assertEqual(d.candidate().oracle.cursor_strike, value, '不可用时仍保留已配置值')
        c['oracle.body_appearance'].setValue('bell')
        d.sync_dependencies()
        self.assertTrue(c[PREFIX+'hold_seconds'].isEnabled())

    def test_english_labels_and_tip(self):
        language_manager().set_language('en')
        self.app.processEvents()
        labels = [w.text() for w in self.d.findChildren(QLabel)]
        self.assertIn(tr('击落鼠标抽取间隔'), labels)
        self.assertEqual(self.d.controls[PREFIX+'enabled'].text(), tr('开启击落鼠标事件'))
        self.assertEqual(self.d.controls[PREFIX+'hold_seconds'].toolTip(),
                         tr('持续拖动达到此时间后，人偶可能会击落鼠标'))


if __name__ == '__main__':
    unittest.main()
