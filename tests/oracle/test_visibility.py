"""人偶隐藏的更新边界、独立监视者和全局设置同步"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import PropertyMock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from rw_creature_pet.config import AppConfig, DesktopConfig
from rw_creature_pet.interaction.voice import VoiceCue
from rw_creature_pet.oracle.ui.desktop import OracleDesktopWindow
from rw_creature_pet.oracle.cursor_strike_config import CursorStrikeConfig
from rw_creature_pet.interaction.cursor_takeover import CursorTakeover
from rw_creature_pet.overseer.model import Anchor, Edge
from rw_creature_pet.presets.fields import scope_for
from rw_creature_pet.presets.registry import FieldScope
from rw_creature_pet.settings_store import SettingsStore
from rw_creature_pet.shared.geometry import Vec2
from tests.oracle.character_fixture import geometry_assets, isolate_characters
from tests.oracle.test_desktop import FakeScreen


class OracleVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        isolate_characters(self, self.root)
        (self.root/'game/RainWorld_Data').mkdir(parents=True)
        (self.root/'game/RainWorld_Data/resources.assets').write_bytes(b'fixture')
        self.config = AppConfig(game_dir=self.root/'game')
        self.store = SettingsStore(self.root/'settings.json')
        self.assets = geometry_assets()
        self.windows = []

    def tearDown(self):
        for w in self.windows:
            w.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def window(self, config=None):
        with patch('rw_creature_pet.oracle.ui.desktop.QSystemTrayIcon.isSystemTrayAvailable', return_value=True):
            w = OracleDesktopWindow(config or self.config, assets=self.assets, config_store=self.store)
        w.timer.stop()
        self.windows.append(w)
        w.bind_screen(FakeScreen(QRect(0, 0, 1280, 720)))
        return w

    def tick(self, w):
        with patch('rw_creature_pet.oracle.ui.desktop.perf_counter', return_value=w.last_time+.025):
            w.advance()

    def test_default_validation_roundtrip_and_local_scope(self):
        self.assertTrue(AppConfig.from_mapping({}).desktop.oracle_visible)
        for value in (0, 1, 'false', None):
            with self.assertRaises(ValueError):
                DesktopConfig(oracle_visible=value)
        config = replace(self.config, desktop=replace(self.config.desktop, oracle_visible=False))
        self.store.save(config)
        self.assertFalse(self.store.load().desktop.oracle_visible)
        self.assertEqual(scope_for('desktop.oracle_visible'), FieldScope.LOCAL)

    def test_strike_uses_live_window_handoff_and_hide_cancels_takeover(self):
        from rw_creature_pet.oracle.config import DragReactionConfig
        config = replace(self.config, oracle=replace(self.config.oracle,
            drag_reactions=DragReactionConfig(enabled=False),
            cursor_strike=CursorStrikeConfig(True, .1, 1., 1.)))
        w = self.window(config)
        scene = w.motion.scene
        scene.drag.set_enabled(True)
        self.assertTrue(scene.drag.press(scene.head.position, lambda _: True))
        w.drag_input.adapter = scene.drag
        w.drag_input._captured = True
        with patch.object(CursorTakeover, 'available', new_callable=PropertyMock, return_value=True), \
             patch.object(w.cursor_takeover.worker, 'start', return_value=True) as start, \
             patch.object(w.drag_input, 'releaseMouse') as release:
            for _ in range(75):
                w.step_oracle()
                if start.called:
                    break
            start.assert_called_once()
            self.assertEqual(scene.cursor_strike.hits, 1)
            self.assertFalse(scene.drag.active)
            self.assertTrue(w.drag_input._detached)
            release.assert_not_called()
            stopped = []
            w.drag_input.drag_stopped.connect(lambda: stopped.append(True))
            w.set_oracle_visible(False)
            self.assertEqual(stopped, [True])
            self.assertFalse(w.drag_input._captured or w.drag_input._detached)

    def test_hidden_ticks_and_paints_do_no_oracle_work_but_overseer_continues(self):
        w = self.window()
        scene = w.motion.scene
        layer = w.overseers.layers[1]
        layer.events.preview(layer.model.bounds, Anchor(Edge.BOTTOM, .85))
        w.oracle_visible_action.trigger()
        self.app.processEvents()
        ticks, revision = scene.ticks, layer.model.revision
        with ExitStack() as stack:
            for owner, name in ((w.motion, 'step'), (w.window_tracker, 'poll'),
                                (w.renderer, 'draw'), (w.drag_hit, 'contains'),
                                (w.drag_hit, 'remember_displayed'), (w.voice_player, 'sync')):
                stack.enter_context(patch.object(owner, name, side_effect=AssertionError(name)))
            stack.enter_context(patch.object(type(scene), 'pearl_visual_revision',
                                            new_callable=PropertyMock, side_effect=AssertionError('pearl revision')))
            for _ in range(12):
                self.tick(w)
            image = w.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            self.assertFalse(any(bytes(image.constBits())[3::4]))
        self.assertEqual(scene.ticks, ticks)
        self.assertGreater(layer.model.revision, revision)
        self.assertTrue(layer.isVisible())
        self.assertTrue(w.frame_bounds().isEmpty())
        self.assertFalse(w.drag_input.isVisible())
        context = w.overseer_spawn_context(Vec2())
        self.assertEqual(context.obstacles, ())
        self.assertIsNone(context.puppet)
        self.assertFalse(w.clock.paused)
        w.set_oracle_visible(True)
        self.tick(w)
        self.assertIs(w.motion.scene, scene)
        self.assertLessEqual(scene.ticks-ticks, 2)
        self.assertGreater(scene.ticks, ticks)
        self.assertTrue(w.overseer_spawn_context(Vec2()).obstacles)

    def test_toggle_available_without_overseer_and_hidden_startup_resize(self):
        config = replace(self.config, desktop=replace(self.config.desktop, oracle_visible=False),
                         overseer=replace(self.config.overseer, slots=(), enabled=False))
        w = self.window(config)
        self.assertIs(w.menu.actions()[1], w.oracle_visible_action)
        self.assertTrue(w.oracle_visible_action.isEnabled())
        self.assertFalse(w.oracle_visible_action.isChecked())
        self.assertFalse(w.overseers.layers)
        self.assertFalse(w.drag_input.isVisible())
        self.tick(w)
        self.assertEqual(w.motion.scene.ticks, 0)
        w.bind_screen(FakeScreen(QRect(-1600, 30, 1600, 900)))
        self.tick(w)
        self.assertEqual(w.motion.scene.ticks, 0)
        self.assertTrue(w.frame_bounds().isEmpty())
        w.oracle_visible_action.trigger()
        self.assertTrue(self.store.load().desktop.oracle_visible)
        self.tick(w)
        self.assertGreater(w.motion.scene.ticks, 0)
        self.assertTrue(w.motion.scene.navigator.region.contains(w.motion.scene.body.chunks[0].position))

    def test_hide_cancels_drag_gesture_voice_and_petting_without_changing_preferences(self):
        w = self.window()
        scene = w.motion.scene
        w.drag_action.setChecked(True)
        self.assertTrue(scene.drag.press(scene.body.chunks[0].position, lambda point: True))
        scene.drag_reactions.voice.request(VoiceCue('test', 2., 'drag'))
        scene.mouse_reaction.petting.active = True
        with patch.object(w.voice_player, 'stop', wraps=w.voice_player.stop) as stop:
            w.set_oracle_visible(False)
            stop.assert_called()
        self.assertFalse(scene.drag.controller.active)
        self.assertFalse(scene.drag_reactions.active)
        self.assertIsNone(scene.drag_reactions.voice.take_pending())
        self.assertFalse(scene.mouse_reaction.petting.active)
        self.assertFalse(w.drag_input._release_watch.isActive())
        self.assertTrue(w.current_settings().interaction.drag_enabled)
        w.set_oracle_visible(True)
        self.assertIsNone(scene.drag_reactions.voice.take_pending())

    def test_settings_and_tray_sync_preserve_unrelated_draft_and_scene(self):
        w = self.window()
        d = w.ensure_settings_dialog()
        control = d.controls['desktop.oracle_visible']
        self.assertTrue(d.pages['general'].isAncestorOf(control))
        self.assertTrue(control.isEnabled())
        # 禁止自动保存，验证托盘同步不会丢失尚未提交的其他字段
        with d.preset_workflow.suspended():
            d.controls['audio.volume'].setValue(37)
        scene = w.motion.scene
        w.set_oracle_visible(False)
        self.assertFalse(control.isChecked())
        self.assertFalse(d.original.desktop.oracle_visible)
        self.assertFalse(d.candidate().desktop.oracle_visible)
        self.assertEqual(d.controls['audio.volume'].value(), 37)
        with d.preset_workflow.suspended():
            control.setChecked(True)
        candidate = d.candidate()
        self.assertTrue(candidate.desktop.oracle_visible)
        w.apply_settings(candidate, self.assets)
        self.assertTrue(w.oracle_visible_action.isChecked())
        self.assertTrue(self.store.load().desktop.oracle_visible)
        self.assertIs(w.motion.scene, scene)

    def test_failed_settings_save_does_not_hide_or_rebuild(self):
        w = self.window()
        scene = w.motion.scene
        candidate = replace(w.current_settings(), desktop=replace(w.config.desktop, oracle_visible=False))
        with patch.object(self.store, 'save', side_effect=OSError('test')):
            with self.assertRaises(OSError):
                w.apply_settings(candidate, self.assets)
        self.assertTrue(w.config.desktop.oracle_visible)
        self.assertTrue(w.oracle_visible_action.isChecked())
        self.assertIs(w.motion.scene, scene)

    def test_toolbar_and_pause_remain_independent_and_debug_stops(self):
        w = self.window()
        w.open_debug()
        debug = w.debug_window
        w.set_oracle_visible(False)
        self.assertFalse(debug.timer.isActive())
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(w.debug_window)
        w.open_debug()
        self.assertIsNone(w.debug_window)
        w.set_toolbar_visible(True)
        self.assertTrue(w.action_toolbar.buttons['overseer'].isEnabled())
        self.assertFalse(w.action_toolbar.buttons['drift'].isEnabled())
        w.set_paused(True)
        w.set_oracle_visible(True)
        self.assertTrue(w.clock.paused)
        self.assertTrue(w.pause_action.isChecked())
        w.set_paused(False)
        self.assertTrue(w.action_toolbar.buttons['drift'].isEnabled())

    def test_prince_hidden_state_stays_frozen_and_restores_same_support(self):
        config = replace(self.config, oracle=replace(self.config.oracle, body_appearance='prince'))
        w = self.window(config)
        scene = w.motion.scene
        support = scene.prince_tentacles
        w.set_oracle_visible(False)
        with patch.object(support, 'step', side_effect=AssertionError('tentacles')):
            for _ in range(8):
                self.tick(w)
        self.assertEqual(scene.ticks, 0)
        w.set_oracle_visible(True)
        self.assertIs(w.motion.scene.prince_tentacles, support)
        self.tick(w)
        self.assertGreater(scene.ticks, 0)


if __name__ == '__main__':
    unittest.main()
