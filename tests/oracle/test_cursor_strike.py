"""击落鼠标的计时、互斥、取消、身体约束及只读特效"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import asdict, replace
from math import atan2, isfinite
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from rw_creature_pet.config import AppConfig
from rw_creature_pet.oracle.config import OracleConfig, DragReactionConfig
from rw_creature_pet.oracle.cursor_strike_config import CursorStrikeConfig
from rw_creature_pet.oracle.graphics.cursor_strike import CursorStrikeRenderer
from rw_creature_pet.oracle.graphics.damage import point_bounds, visual_bounds
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.interaction.input import PuppetHitMap
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.oracle.ui.desktop import OracleDesktopMotion, OracleDesktopViewport
from rw_creature_pet.presets.fields import scope_for
from rw_creature_pet.presets.profile import apply_profile
from rw_creature_pet.presets.profile_library import ProfileLibrary
from rw_creature_pet.shared.geometry import Vec2
from rw_creature_pet.shared.raster import pixel_density


def held_scene(**options):
    config = OracleConfig(hide_cords=True, halo_enabled=False, pearl_fixed_count=0,
        physics_backend='python', drag_reactions=DragReactionConfig(enabled=False),
        cursor_strike=CursorStrikeConfig(enabled=True, hold_seconds=.1, interval_seconds=.5, probability=1.))
    scene = OracleScene(replace(config, **options))
    scene.drag.set_enabled(True)
    scene.drag.press(scene.head.position, lambda _: True)
    return scene


def step_event(scene, count):
    for _ in range(count):
        scene.cursor_strike.step(scene)


class CursorStrikeTests(unittest.TestCase):
    def test_config_old_defaults_validation_and_profile_roundtrip(self):
        self.assertFalse(OracleConfig.from_mapping({}).cursor_strike.enabled)
        self.assertEqual(AppConfig.load(Path('config.toml')).oracle.cursor_strike, CursorStrikeConfig())
        for name, values in (('enabled', (1, 'true', None)),
                ('hold_seconds', (-1, 301, True, float('nan'))),
                ('interval_seconds', (0, 301, '3', float('inf'))),
                ('probability', (-.1, 1.1, True, None))):
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises((ValueError, TypeError)):
                    CursorStrikeConfig(**{name: value})
        config = AppConfig(oracle=replace(OracleConfig(), cursor_strike=CursorStrikeConfig(True, 5., 2., .75)))
        for name in asdict(config.oracle.cursor_strike):
            self.assertEqual(scope_for('oracle.cursor_strike.'+name).value, 'profile')
        with tempfile.TemporaryDirectory() as temp:
            entry = ProfileLibrary(Path(temp)).export(config, 'Strike')
            restored = apply_profile(AppConfig(), entry, entry.path.parent)
            self.assertEqual(restored.oracle.cursor_strike, config.oracle.cursor_strike)

    def test_hold_threshold_interval_and_no_late_trigger_after_release(self):
        s = held_scene(cursor_strike=CursorStrikeConfig(True, .5, .25, .000001))
        e = s.cursor_strike
        step_event(s, 19)
        self.assertEqual(e.attempts, 0)
        step_event(s, 1)
        self.assertEqual(e.attempts, 1)
        step_event(s, 9)
        self.assertEqual(e.attempts, 1)
        step_event(s, 1)
        self.assertEqual(e.attempts, 2)
        s.drag.release()
        step_event(s, 80)
        self.assertEqual(e.attempts, 2)
        s.drag.press(s.head.position, lambda _: True)
        step_event(s, 19)
        self.assertEqual(e.attempts, 2, '重新抓起必须重新累计持续时间')

    def test_single_hit_tracks_pointer_during_charge_then_freezes_particles(self):
        s = held_scene()
        e = s.cursor_strike
        step_event(s, 4)
        self.assertEqual(e.state, 'pointing')
        s.drag.move(Vec2(450, 260))
        step_event(s, 36)
        self.assertEqual(e.state, 'charging')
        self.assertEqual(e.position, Vec2(450, 260))
        self.assertAlmostEqual(e.charge, .5)
        step_event(s, 20)
        self.assertEqual(e.state, 'impact')
        self.assertEqual(e.hits, 1)
        self.assertEqual(len(e.sparks), 20)
        s.drag.move(Vec2(600, 320))
        step_event(s, 4)
        self.assertEqual(e.hit_position, Vec2(450, 260))
        self.assertEqual(e.hits, 1)
        step_event(s, 24)
        self.assertFalse(e.busy)
        step_event(s, 10)
        self.assertEqual(e.starts, 1, '命中后等待下次抽取，不能每帧触发')
        step_event(s, 10)
        self.assertEqual(e.starts, 2)

    def test_gesture_projection_arbitration_and_independent_channels(self):
        s = held_scene()
        r, e = s.drag_reactions, s.cursor_strike
        r.start_gesture('flutter', s)
        step_event(s, 4)
        self.assertFalse(e.busy)
        r.gesture = None
        s.projection.state = 'showing'
        step_event(s, 20)
        self.assertFalse(e.busy)
        s.projection.state = 'idle'
        step_event(s, 20)
        self.assertTrue(e.busy, '关闭旧拖动动作总开关仍能触发独立的击落事件')
        r.start_gesture('flutter', s)
        self.assertIsNone(r.gesture)
        r.active = True
        s.projection.available = True
        self.assertFalse(s.projection.try_start(s))
        # 新事件只占用手臂，不接管表情、语音的状态
        s.eyes.set_expression('round')
        voice_state = (r.voice.request_count, r.voice.remaining)
        step_event(s, 10)
        self.assertEqual(s.eyes.expression, 'round')
        self.assertEqual((r.voice.request_count, r.voice.remaining), voice_state)

    def test_release_cancels_charge_cancel_clears_hit_and_disabled_never_starts(self):
        for cancel in (False, True):
            s = held_scene()
            step_event(s, 40)
            self.assertTrue(s.cursor_strike.visible)
            s.drag.release(cancel=cancel)
            self.assertFalse(s.cursor_strike.visible)
            step_event(s, 200)
            self.assertEqual(s.cursor_strike.hits, 0)
            self.assertFalse(s.cursor_strike.busy)
        s = held_scene()
        step_event(s, 60)
        self.assertTrue(s.cursor_strike.visible)
        s.drag.release()
        step_event(s, 30)
        self.assertFalse(s.cursor_strike.visible)
        self.assertEqual(s.cursor_strike.hits, 1)
        for options in (dict(cursor_strike=CursorStrikeConfig()),
                        dict(cursor_strike=CursorStrikeConfig(True, 0., .1, 0.)),
                        dict(body_appearance='prince')):
            s = held_scene(**options)
            step_event(s, 200)
            self.assertFalse(s.cursor_strike.busy)
            self.assertEqual(s.cursor_strike.starts, 0)
        s = held_scene()
        step_event(s, 60)
        s.drag.release(cancel=True)
        self.assertFalse(s.cursor_strike.visible)

    def test_disabling_or_workspace_rebuild_clears_active_event(self):
        s = held_scene()
        step_event(s, 40)
        s.config = replace(s.config, cursor_strike=replace(s.config.cursor_strike, enabled=False))
        step_event(s, 1)
        self.assertFalse(s.cursor_strike.busy)
        s = held_scene()
        step_event(s, 40)
        after = OracleDesktopMotion(s.config, OracleDesktopViewport(0, 0, 1280, 800), s).scene
        self.assertFalse(after.cursor_strike.busy)
        self.assertFalse(after.cursor_strike.held)
        self.assertEqual(after.cursor_strike.random.getstate(), s.cursor_strike.random.getstate())
        s.config = replace(s.config, body_appearance='prince')
        s.sync_character()
        self.assertFalse(s.cursor_strike.busy)
        self.assertFalse(s.drag.active)

    def test_full_scene_single_hand_keeps_reach_and_angle_limits(self):
        for point in (Vec2(800, 280), Vec2(100, 280), Vec2(480, 10), Vec2(480, 580)):
            s = held_scene(cursor_strike=CursorStrikeConfig(True, .1, 3., 1.))
            s.drag.move(point)
            for tick in range(65):
                s.step()
                e, app = s.cursor_strike, s.appearance
                weights = [s.drag_reactions.hand_weight(i) for i in range(2)]
                self.assertLessEqual(sum(w > 0 for w in weights), 1)
                for i, hand in enumerate(app.hands):
                    shoulder = hand.shoulder(app.upper, app.direction, i)
                    anchor, reach = hand.reach_limit(app.upper, shoulder)
                    self.assertTrue(isfinite(hand.position.x+hand.position.y))
                    self.assertLessEqual((hand.position-anchor).length(), reach+1e-7)
                    if weights[i] > .999:
                        out = Vec2(-app.direction.y, app.direction.x)*(-1 if i == 0 else 1)
                        delta = hand.position-shoulder
                        angle = atan2(delta.x*app.direction.x+delta.y*app.direction.y,
                                      delta.x*out.x+delta.y*out.y)
                        self.assertGreaterEqual(angle, hand.SWING_MIN-1e-7)
                        self.assertLessEqual(angle, hand.SWING_MAX+1e-7)
            self.assertEqual(e.hits, 1)


class CursorStrikeRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_effects_are_outside_hit_mask_and_do_not_invalidate_body_cache(self):
        s, renderer, hit = held_scene(), OracleRenderer(), PuppetHitMap()
        s.drag.move(Vec2(480, 300))
        step_event(s, 40)
        effect = s.cursor_strike
        mask = hit.get(renderer, s)
        self.assertFalse(mask.contains(effect.position))
        for scale in (1., 1.5, 2., 4.):
            image = QImage(round(960*scale), round(600*scale), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            painter.scale(scale, scale)
            renderer.draw(painter, s)
            cache = renderer._body_frame
            renderer.draw(painter, s, .5)
            painter.end()
            self.assertIs(renderer._body_frame, cache)
            self.assertEqual(renderer._cursor_strike_renderer.key[-1],
                             pixel_density(s.config.pixel_mode, scale, s.config.coarse_pixels_4x))
            self.assertGreater(image.pixelColor(round(effect.position.x*scale), round(effect.position.y*scale)).alpha(), 0)
            self.assertIs(hit.get(renderer, s), mask)
        self.assertTrue(visual_bounds(s).contains(QPointF(480, 300)))

    def test_nearest_scaling_preserves_soft_light_and_solid_sparks_with_cached_frame(self):
        s, renderer = held_scene(), CursorStrikeRenderer()
        s.drag.move(Vec2(140, 110))
        step_event(s, 40)

        def render(scale):
            image = QImage(320*scale, 240*scale, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            painter.scale(scale, scale)
            # 调用者的抗锯齿偏好不能改变像素画布的最近邻合成
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.draw(painter, s.cursor_strike, 1., density=1.)
            self.assertTrue(painter.testRenderHint(QPainter.RenderHint.Antialiasing))
            painter.end()
            return image

        for phase in ('charge', 'impact'):
            image = render(1)
            cached = renderer.image
            enlarged = render(4)
            self.assertIs(renderer.image, cached, '放大镜应复用同一逻辑网格的特效图')
            self.assertEqual(enlarged, image.scaled(1280, 960, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                    Qt.TransformationMode.FastTransformation))
            rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
            alphas = set(bytes(rgba.constBits())[3::4])
            if phase == 'charge':
                self.assertGreater(len(alphas), 8, '蓄光保留连续渐变，不应变成二值色块')
                step_event(s, 26)
            else:
                self.assertEqual(alphas, {0, 255}, '火花应是清晰的白色像素三角形')
        s.drag.release(cancel=True)
        render(1)
        self.assertIsNone(renderer.image)

    def test_render_bounds_cover_light_sparks_and_clear_after_event(self):
        s = held_scene()
        renderer = CursorStrikeRenderer()
        s.drag.move(Vec2(480, 300))
        e = s.cursor_strike
        for tick in range(100):
            e.step(s)
            if tick == 60:
                s.drag.release()
            if not e.visible:
                continue
            bounds = point_bounds(e.bounds_points(), 2.)
            image = QImage(960, 600, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            renderer.draw(painter, e, .5)
            painter.end()
            # alpha 包围盒含插值前后两帧和火花三角形，桌面不会残留旧像素
            from PIL import Image
            rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
            box = Image.frombytes('RGBA', (960, 600), bytes(rgba.constBits())).getchannel('A').getbbox()
            if box:
                self.assertLessEqual(bounds.left(), box[0])
                self.assertLessEqual(bounds.top(), box[1])
                self.assertGreaterEqual(bounds.right(), box[2])
                self.assertGreaterEqual(bounds.bottom(), box[3])
        self.assertFalse(e.visible)
        revision = e.revision
        step_event(s, 80)
        self.assertEqual(e.revision, revision, '结束后不能为不可见特效持续重绘')


if __name__ == '__main__':
    unittest.main()
