"""摸摸摆动的对称节奏、腰部支点、行动隔离和绘制命中一致性"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import replace
from math import degrees, radians
import unittest

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from rw_creature_pet.interaction.config import InteractionConfig
from rw_creature_pet.oracle.config import OracleConfig
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.oracle.graphics.appearance import rotate
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.interaction.input import PuppetHitMap
from rw_creature_pet.oracle.motion.petting_sway import PettingSway
from rw_creature_pet.shared.geometry import Vec2


class PettingSwayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def scene(self, **kwargs):
        scene = OracleScene(OracleConfig(physics_backend='python', hide_cords=True,
                                        halo_enabled=False, **kwargs))
        scene.mouse_reaction.configure(scene, InteractionConfig(
            hover_probability=0, petting_seconds=.1, petting_grace_seconds=.4,
            petting_sway_enabled=True))
        for _ in range(400):
            scene.step()
        scene.appearance.petting_sway.random.seed(8)
        return scene

    def stroke(self, scene, ticks=1):
        for _ in range(ticks):
            self.tick = getattr(self, 'tick', 0)+1
            delta = Vec2(2 if self.tick % 2 else -2, 0)
            scene.mouse_reaction.sample_input(scene.appearance.head.position+delta,
                                              inside=True, motion_pointer=delta)
            scene.step()

    def test_period_symmetric_endpoints_speed_and_bounds(self):
        s = self.scene()
        s.mouse_reaction.petting.active = True
        for speed in (.25, 1., 2.):
            s.mouse_reaction.config = replace(s.mouse_reaction.config, petting_sway_speed=speed)
            sway = PettingSway()
            sway.random.seed(1)
            for _ in range(25):
                sway.step(s)
            period = round(40*PettingSway.PERIOD/speed)
            angles = []
            for _ in range(period*2):
                sway.step(s)
                angles.append(sway.angle)
            self.assertAlmostEqual(max(angles), radians(8), delta=.0005)
            self.assertAlmostEqual(min(angles), -radians(8), delta=.0005)
            self.assertLess(max(abs(a-b) for a, b in zip(angles, angles[period:])), 1e-10)
            changes = [(abs(a), abs(a-b)) for a, b in zip(angles, angles[1:])]
            near_end = max(v for a, v in changes if a > radians(7.9))
            near_middle = max(v for a, v in changes if a < radians(1))
            self.assertLess(near_end, near_middle*.3)

    def test_waist_stays_and_motion_head_eyes_are_independent(self):
        s = self.scene()
        baseline = tuple(c.position for c in s.body.chunks)
        target = s.target
        rng = s.eyes.random.getstate(), s.behavior.random.getstate()
        self.stroke(s, 35)
        angles, head_x = [], []
        for _ in range(160):
            self.stroke(s)
            app = s.appearance
            angles.append(degrees(app.petting_sway.angle))
            head_x.append(app.head.position.x)
            old_pivot = app.base_upper-app.base_direction*PettingSway.PIVOT_DEPTH
            new_pivot = app.upper-app.direction*PettingSway.PIVOT_DEPTH
            self.assertLess((old_pivot-new_pivot).length(), 1e-8)
            self.assertAlmostEqual((app.head.position-app.upper).length(),
                                   (s.head.position-app.base_upper).length(), places=8)
            self.assertLess((app.body_frame(s)[0]-app.upper).length(), 1e-8)
            self.assertTrue(s.body_region.contains(app.upper))
        self.assertGreater(max(angles), 7.9)
        self.assertLess(min(angles), -7.9)
        self.assertGreater(max(head_x)-min(head_x), 3.)
        self.assertEqual(tuple(c.position for c in s.body.chunks), baseline)
        self.assertEqual(s.target, target)
        self.assertEqual(rng, (s.eyes.random.getstate(), s.behavior.random.getstate()))
        self.assertTrue(s.eyes.forced_closed)
        self.assertFalse(s.appearance.sleeping)
        s.mouse_reaction.configure(s, replace(s.mouse_reaction.config, petting_sway_enabled=False))
        self.stroke(s, 40)
        self.assertTrue(s.mouse_reaction.petting.active)
        self.assertTrue(s.eyes.forced_closed)
        self.assertEqual(s.appearance.petting_sway.angle, 0)

    def test_grace_release_drag_and_sleep(self):
        s = self.scene()
        self.stroke(s, 45)
        sway = s.appearance.petting_sway
        random = sway.random.getstate()
        s.mouse_reaction.sample_input(None, inside=False)
        for _ in range(10):
            s.step()
        self.assertTrue(s.mouse_reaction.petting.active)
        self.assertEqual(sway.weight, 1)
        self.stroke(s, 10)
        self.assertEqual(sway.random.getstate(), random)
        s.mouse_reaction.sample_input(None, inside=False)
        for _ in range(16):
            s.step()
        self.assertFalse(s.mouse_reaction.petting.active)
        self.assertGreater(sway.weight, 0)
        for _ in range(800):
            s.step()
        self.assertFalse(sway.moving)
        self.assertTrue(s.appearance.sleeping)
        self.stroke(s, 45)
        s.drag.set_enabled(True)
        self.assertTrue(s.drag.press(s.appearance.head.position, lambda _: True))
        for _ in range(8):
            s.step()
        self.assertFalse(sway.moving)
        self.assertFalse(s.mouse_reaction.petting.active)

    def test_local_tilt_keeps_lower_gown_and_drift_direction(self):
        s = self.scene()
        app = s.appearance
        # 转为横躺的基准，上身摆动仍绕局部腰部，不朝屏幕竖直方向回正
        for axis in (Vec2(0, -1), Vec2(1, 0), Vec2(0, 1)):
            app.base_direction = axis
            app.base_upper = Vec2(200, 200)
            app.petting_sway.angle = 0
            before = app.cloth_goals()
            app.petting_sway.angle = radians(15)
            after = app.cloth_goals()
            moved_top = False
            for (_, y), p, q in zip(app._cloth_local, before, after):
                if y <= -PettingSway.PIVOT_DEPTH:
                    self.assertLess((p-q).length(), 1e-8)
                if y >= 0 and (p-q).length() > 1:
                    moved_top = True
            self.assertTrue(moved_top)
            upper, direction = PettingSway.frame(app.base_upper, axis, radians(15))
            self.assertEqual(direction, rotate(axis, radians(15)))

    def test_safety_and_render_hit_map_follow_at_fractional_scales(self):
        s = self.scene()
        app = s.appearance
        renderer, hit = OracleRenderer(), PuppetHitMap()
        self.stroke(s, 39)
        for alpha in (0., .5, 1.):
            for scale in (1., 1.5, 2., 4.):
                mask = hit.get(renderer, s, alpha, raster_scale=scale)
                self.assertTrue(mask.contains(app.head.sample(alpha)))
                image = QImage(960, 720, QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(0)
                painter = QPainter(image)
                try:
                    renderer.draw_geometry(painter, s, alpha, arm=False, cords=False, pearl=False, halo=False)
                finally:
                    painter.end()
                head = app.head.sample(alpha)
                self.assertGreater(image.pixelColor(round(head.x), round(head.y)).alpha(), 0)
        s.mouse_reaction.config = replace(s.mouse_reaction.config, petting_sway_degrees=20)
        box = s.body_region.boxes[0]
        upper = Vec2((box.left+box.right)/2, s.world.inner.top-12.2)
        delta = upper-s.body.chunks[0].position
        s.body.chunks[0].position = upper
        s.head.position += delta
        limit = PettingSway.safe_angle(s, s.body.chunks[0].position)
        self.assertLess(limit, radians(2))
        for _ in range(180):
            app.petting_sway.step(s)
            self.assertLessEqual(abs(app.petting_sway.angle), limit+1e-10)
            upper, _ = PettingSway.frame(s.body.chunks[0].position, Vec2(0, -1), app.petting_sway.angle)
            self.assertLessEqual(upper.y+12, s.world.inner.top+1e-8)

    def test_invalid_config_and_legacy_defaults(self):
        self.assertFalse(InteractionConfig().petting_sway_enabled)
        self.assertEqual(InteractionConfig().petting_sway_delay_seconds, 0.)
        for key, values in {
                'petting_sway_enabled': (0, 1, 'true', None),
                'petting_sway_delay_seconds': (-1, 61, True, float('nan'), float('inf')),
                'petting_sway_degrees': (-1, 21, True, float('nan'), float('inf')),
                'petting_sway_speed': (0, .24, 2.1, True, float('nan'))}.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    InteractionConfig(**{key: value})

    def test_delay_starts_after_petting_activates_without_delaying_head_or_eyes(self):
        s = self.scene()
        s.mouse_reaction.configure(s, replace(s.mouse_reaction.config, petting_sway_delay_seconds=.5))
        sway = s.appearance.petting_sway
        for _ in range(3):
            self.stroke(s)
            self.assertFalse(s.mouse_reaction.petting.active)
            self.assertEqual(sway.active_seconds, 0)
        while not s.mouse_reaction.petting.active:
            self.stroke(s)
        self.assertTrue(s.eyes.forced_closed)
        self.assertEqual(sway.angle, 0)
        self.assertAlmostEqual(sway.active_seconds, 1/s.TICK_RATE)
        for _ in range(18):
            self.stroke(s)
            self.assertFalse(sway.moving)
        self.stroke(s)
        self.assertTrue(sway.moving)
        self.assertAlmostEqual(sway.active_seconds, .5)

    def test_delay_survives_grace_but_cancels_and_restarts_with_next_petting(self):
        s = self.scene()
        s.mouse_reaction.configure(s, replace(s.mouse_reaction.config, petting_sway_delay_seconds=1.))
        sway = s.appearance.petting_sway
        self.stroke(s, 12)
        elapsed = sway.active_seconds
        s.mouse_reaction.sample_input(None)
        for _ in range(5):
            s.step()
        self.assertTrue(s.mouse_reaction.petting.active)
        self.assertAlmostEqual(sway.active_seconds, elapsed+5/s.TICK_RATE)
        self.stroke(s, 4)
        self.assertGreater(sway.active_seconds, elapsed)
        # 延迟期间松开摸摸，不应在原定时间补播晃动
        s.mouse_reaction.sample_input(None)
        for _ in range(60):
            s.step()
        self.assertFalse(s.mouse_reaction.petting.active)
        self.assertEqual(sway.active_seconds, 0)
        self.assertFalse(sway.moving)
        self.stroke(s, 6)
        self.assertTrue(s.mouse_reaction.petting.active)
        self.assertLess(sway.active_seconds, .2)
        s.mouse_reaction.sample_input(s.appearance.head.position, pressed=True)
        s.step()
        self.assertEqual(sway.active_seconds, 0)
        self.assertFalse(sway.moving)

    def test_current_navigation_reading_and_drift_continue(self):
        from rw_creature_pet.oracle.behavior.controller import Activity
        s = self.scene()
        self.assertTrue(s.roam())
        route, target = s.navigator.route, s.target
        self.stroke(s, 40)
        self.assertTrue(s.mouse_reaction.petting.active)
        self.assertTrue(s.appearance.petting_sway.moving)
        self.assertIs(s.navigator.route, route)
        self.assertEqual(s.target, target)
        for _ in range(1800):
            self.stroke(s)
            if s.arrived:
                break
        self.assertTrue(s.arrived)
        self.assertTrue(s.observe_pearl('recall'))
        self.stroke(s, 50)
        self.assertIn(s.behavior.state, (Activity.NOTICE, Activity.RECALL, Activity.OBSERVE))
        self.assertTrue(s.appearance.petting_sway.moving)
        s.drift()
        s.behavior.drift_next_move = 10000
        # 正在漫游的侧躺人偶不因摸摸主动回到直立
        upper = s.body.chunks[0].position
        axis = Vec2(1, 0)
        s.body.chunks[1].position = upper-axis*s.body.connection_length
        for c in s.body.chunks:
            c.previous_position, c.velocity = c.position, Vec2()
        self.stroke(s, 40)
        self.assertTrue(s.behavior.drift_active)
        self.assertGreater(s.body.direction.x, .7)
        self.assertTrue(s.appearance.petting_sway.moving)

    def test_prince_lower_spine_and_head_stay_connected_and_drag_takes_over(self):
        s = self.scene(body_appearance='prince', pearl_fixed_count=0)
        self.stroke(s, 45)
        app = s.appearance
        self.assertTrue(app.petting_sway.moving)
        frame = app.prince_frame()
        unposed = s.prince_posture.frame(app.base_upper, app.base_direction)
        self.assertLess((frame.points[0]-unposed.points[0]).length(), 1e-8)
        self.assertLess((frame.points[-1]-app.head.position).length(), 1e-8)
        self.assertGreater((frame.points[-1]-unposed.points[-1]).length(), .1)
        self.assertTrue(PuppetHitMap().contains(OracleRenderer(), s, app.head.position))
        s.drag.configure(replace(s.mouse_reaction.config, drag_enabled=True, drag_responsiveness=1))
        self.assertTrue(s.drag.press(app.head.position, lambda _: True))
        s.drag.move(app.head.position+Vec2(15, 8))
        for _ in range(12):
            s.step()
        self.assertFalse(app.petting_sway.moving)
        self.assertFalse(s.mouse_reaction.petting.active)

    def test_prince_visible_hit_starts_delayed_sway_and_replaces_mouse_attention(self):
        for scale in (1., 2.):
            s = self.scene(body_appearance='prince', pearl_fixed_count=0)
            reaction = s.mouse_reaction
            reaction.configure(s, replace(reaction.config, hover_probability=1.,
                hover_dwell_seconds=.1, petting_seconds=.2, petting_sway_delay_seconds=.3))
            reaction.sample_input(s.body.chunks[0].position+Vec2(20, 0))
            for _ in range(8):
                s.step()
            self.assertTrue(reaction.attention.active)
            renderer, hit = OracleRenderer(), PuppetHitMap()
            image = QImage(960, 600, QImage.Format.Format_ARGB32_Premultiplied)

            def paint():
                image.fill(0)
                painter = QPainter(image)
                try:
                    painter.scale(scale, scale)
                    renderer.draw(painter, s, .5, raster_scale=scale)
                finally:
                    painter.end()
                hit.remember_displayed(renderer, s, .5, raster_scale=scale)

            paint()
            angles, delayed, hits = [], False, 0
            for tick in range(100):
                pointer = s.appearance.head.sample(.5)+Vec2(-1 if tick % 2 else 1, 0)
                inside = hit.contains(renderer, s, pointer, raster_scale=scale, displayed=True)
                hits += bool(inside)
                reaction.sample_input(pointer, inside=inside, motion_pointer=pointer)
                s.step()
                if reaction.petting.active:
                    self.assertFalse(reaction.attention.active)
                    self.assertFalse(s.eyes.forced_closed, 'Prince 没有眼睛，不接入闭眼动画')
                    if s.appearance.petting_sway.active_seconds < .3-1e-9:
                        delayed = True
                        self.assertFalse(s.appearance.petting_sway.moving)
                    angles.append(s.appearance.petting_sway.angle)
                if tick % 4 != 2:
                    paint()
            self.assertGreater(hits, 90)
            self.assertTrue(delayed)
            self.assertTrue(reaction.petting.active)
            self.assertGreater(max(angles)-min(angles), radians(4))
            self.assertLess(s.look_direction.length(), .01)
            self.assertAlmostEqual(s.prince_posture.low_look, 0., delta=.001,
                                   msg='摸摸不应额外驱动 Prince 的头颈下压和躯干俯身')
            ordinary = Vec2(.3, -.2)
            self.assertEqual(reaction.desired_look(s, ordinary), ordinary,
                             '原有活动的视线仍然有效，摸摸不强制回正或低头')
            reaction.sample_input(None)
            for _ in range(80):
                s.step()
            self.assertFalse(reaction.petting.active)
            self.assertFalse(s.appearance.petting_sway.moving)


if __name__ == '__main__':
    unittest.main()
