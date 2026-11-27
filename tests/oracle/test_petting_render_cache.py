"""摸摸使用已显示的精确轮廓，不在物理步里重复构建整个人偶"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import replace
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from rw_creature_pet.oracle.config import OracleConfig
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.interaction.input import PuppetHitMap
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.shared.geometry import Vec2


class PettingRenderCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def scene(self):
        return OracleScene(OracleConfig(physics_backend='python', hide_cords=True,
                                       halo_enabled=False))

    def paint(self, renderer, scene, alpha=.5, *, arm_only=False, direct=False):
        image = QImage(960, 600, QImage.Format.Format_RGBA8888)
        image.fill(0)
        painter = QPainter(image)
        try:
            if arm_only and direct:
                turns = tuple(a+(b-a)*alpha for a, b in zip(
                    scene.appearance.previous_cog_turns, scene.appearance.cog_turns))
                renderer._paint_arm(painter, scene, renderer.arm_frames(scene, alpha),
                                    scene.base_normal(alpha), turns)
            elif arm_only:
                renderer.draw_arm(painter, scene, alpha)
            else:
                renderer.draw(painter, scene, alpha)
        finally:
            painter.end()
        return bytes(image.constBits())

    def test_physics_steps_reuse_visible_pixels_until_next_paint(self):
        scene, renderer, hit = self.scene(), OracleRenderer(), PuppetHitMap()
        self.paint(renderer, scene)
        displayed = hit.remember_displayed(renderer, scene, .5)
        center = scene.appearance.head.sample(.5)
        points = [center+Vec2(x, y) for y in range(-12, 13, 2) for x in range(-12, 13, 2)]
        expected = [displayed.contains(p) for p in points]
        self.assertIn(True, expected)
        self.assertIn(False, expected)
        scene.start_lap()
        with patch.object(hit, 'get', wraps=hit.get) as get:
            for _ in range(6):
                scene.step()
                self.assertEqual([hit.contains(renderer, scene, p, displayed=True) for p in points], expected)
            self.assertEqual(get.call_count, 0, '物理更新不能抢先重新绘制轮廓')
        with patch.object(renderer, 'draw_body', wraps=renderer.draw_body) as draw:
            self.paint(renderer, scene)
            self.assertEqual(draw.call_count, 1)
            updated = hit.remember_displayed(renderer, scene, .5)
            self.assertIsNot(updated, displayed)
            self.assertEqual(draw.call_count, 1, '绘制后命中图应共享当前身体几何')
        for p in points:
            self.assertEqual(hit.contains(renderer, scene, p, displayed=True), updated.contains(p))

    def test_visible_mask_invalidates_for_density_colors_and_reset(self):
        scene, renderer, hit = self.scene(), OracleRenderer(), PuppetHitMap()
        for scale in (1., 2., 4.):
            hit.remember_displayed(renderer, scene, raster_scale=scale)
            renderer.colors = replace(renderer.colors, skin='#123456' if scale == 2 else '#abcdef')
            with patch.object(hit, 'get', wraps=hit.get) as get:
                hit.contains(renderer, scene, scene.appearance.head.position, raster_scale=scale, displayed=True)
                self.assertEqual(get.call_count, 1)
            hit.remember_displayed(renderer, scene, raster_scale=scale)
            scene.reset()
            with patch.object(hit, 'get', wraps=hit.get) as get:
                hit.contains(renderer, scene, scene.appearance.head.position, raster_scale=scale, displayed=True)
                self.assertEqual(get.call_count, 1)
        hit.remember_displayed(renderer, scene, raster_scale=1.)
        with patch.object(hit, 'get', wraps=hit.get) as get:
            hit.contains(renderer, scene, scene.appearance.head.position, raster_scale=2., displayed=True)
            self.assertEqual(get.call_count, 1)

    def test_remote_cursor_skips_raster_and_cold_hit_remains_exact(self):
        scene, renderer, hit = self.scene(), OracleRenderer(), PuppetHitMap()
        with patch.object(hit, 'get', wraps=hit.get) as get:
            for p in (None, Vec2(-500, -500), scene.arm.joints[0].position):
                self.assertFalse(hit.contains(renderer, scene, p, displayed=True))
            self.assertFalse(hit.needs_displayed)
            self.assertEqual(get.call_count, 0)
            p = scene.appearance.head.position
            self.assertTrue(hit.contains(renderer, scene, p, displayed=True))
            self.assertEqual(get.call_count, 1)
            self.assertTrue(hit.needs_displayed)

    def test_skipped_visible_capture_does_not_keep_a_stale_pose_after_movement(self):
        scene, renderer, hit = self.scene(), OracleRenderer(), PuppetHitMap()
        hit.remember_displayed(renderer, scene)
        scene.start_lap()
        for _ in range(20):
            scene.step()
        self.paint(renderer, scene)
        hit.forget_displayed()
        with patch.object(hit, 'get', wraps=hit.get) as get:
            p = scene.appearance.head.position
            self.assertTrue(hit.contains(renderer, scene, p, displayed=True))
            self.assertEqual(get.call_count, 1)
            self.assertTrue(hit.needs_displayed)

    def test_disabled_drag_still_captures_nearby_petting_without_intercepting_clicks(self):
        from rw_creature_pet.oracle.ui.desktop import OracleDesktopWindow
        scene = self.scene()
        window = SimpleNamespace(_closing=False, clock=SimpleNamespace(paused=False, alpha=.5),
            _screen_valid=True, debug_window=None, renderer=OracleRenderer(),
            config=SimpleNamespace(desktop=SimpleNamespace(oracle_visible=True)),
            motion=SimpleNamespace(scene=scene, viewport=SimpleNamespace(requested_scale=1.5)),
            drag_action=Mock(), drag_input=Mock(), drag_hit=Mock(needs_displayed=True))
        window.drag_action.isChecked.return_value = False
        OracleDesktopWindow.sync_drag_input(window)
        window.drag_hit.remember_displayed.assert_called_once_with(
            window.renderer, scene, .5, raster_scale=1.5)
        window.drag_input.sync.assert_not_called()
        window.drag_input.suspend.assert_called_once()
        window.drag_hit.reset_mock()
        window.drag_hit.needs_displayed = False
        OracleDesktopWindow.sync_drag_input(window)
        window.drag_hit.remember_displayed.assert_not_called()
        window.drag_hit.forget_displayed.assert_called_once()
        window.drag_action.isChecked.return_value = True
        OracleDesktopWindow.sync_drag_input(window)
        window.drag_input.sync.assert_called_once_with(scene.drag,
            window.drag_hit.remember_displayed.return_value, window.motion.viewport)

    def test_arm_cache_reuses_static_parts_and_updates_when_they_change(self):
        scene, renderer = self.scene(), OracleRenderer()
        with patch.object(renderer, '_paint_arm', wraps=renderer._paint_arm) as paint:
            expected = self.paint(renderer, scene, arm_only=True)
            for _ in range(3):
                scene.appearance.head.position += Vec2(1, 0)
                scene.appearance.revision += 1
                self.assertEqual(self.paint(renderer, scene, arm_only=True), expected)
            self.assertEqual(paint.call_count, 1)
            scene.appearance.cog_turns[0] += .1
            self.paint(renderer, scene, arm_only=True)
            self.assertEqual(paint.call_count, 2)
            renderer.colors = replace(renderer.colors, arm='#123456')
            self.paint(renderer, scene, arm_only=True)
            self.assertEqual(paint.call_count, 3)
            scene.arm.joints[1].position += Vec2(1, 0)
            self.paint(renderer, scene, arm_only=True)
            self.assertEqual(paint.call_count, 4)
        for alpha in (0., .5, 1.):
            self.assertEqual(self.paint(renderer, scene, alpha, arm_only=True),
                             self.paint(renderer, scene, alpha, arm_only=True, direct=True))

    def test_rounded_paths_are_bounded_shared_and_not_mutable_by_callers(self):
        renderer = OracleRenderer()
        cache = renderer._rounded_strip_coverage
        cache.cache_clear()
        edges = tuple((Vec2(-3, y), Vec2(3, y)) for y in (0, 10, 20))
        first = renderer.rounded_strip_path(edges, 1.)
        original = first.boundingRect()
        first.translate(100, 100)
        second = renderer.rounded_strip_path(edges, 1.)
        self.assertEqual(second.boundingRect(), original)
        self.assertEqual(cache.cache_info().misses, 1)
        self.assertEqual(cache.cache_info().hits, 1)
        for i in range(80):
            renderer.rounded_strip_path(edges, i*.01)
        self.assertLessEqual(cache.cache_info().currsize, 64)


if __name__ == '__main__':
    unittest.main()
