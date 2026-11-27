"""Prince 摸摸星星的生命周期、局部绘制、缓存和鼠标穿透"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from rw_creature_pet.interaction.config import InteractionConfig
from rw_creature_pet.oracle.config import OracleConfig
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.oracle.effects.petting_stars import PettingStar, PettingStars
from rw_creature_pet.oracle.graphics.petting_stars import PettingStarsRenderer
from rw_creature_pet.oracle.graphics.damage import visual_bounds
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.interaction.input import PuppetHitMap
from rw_creature_pet.shared.geometry import Vec2
from rw_creature_pet.shared.pixel_sparks import SPARK_COUNT, SPARK_FRAMES


class PettingStarsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def host(self, *, active=True, character='prince'):
        return SimpleNamespace(TICK_RATE=40, config=SimpleNamespace(body_appearance=character),
            mouse_reaction=SimpleNamespace(config=InteractionConfig(),
                petting=SimpleNamespace(active=active), pointer_pressed=False),
            drag=SimpleNamespace(controlling=False), appearance=SimpleNamespace(head=SimpleNamespace(
                position=Vec2(80.3, 80.7), previous_position=Vec2(80.3, 80.7))))

    def paint(self, state, scale=1, *, renderer=None, background=0):
        image = QImage(160*scale, 160*scale, QImage.Format.Format_RGBA8888)
        image.fill(QColor.fromRgba(background))
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            (renderer or PettingStarsRenderer()).draw(painter, state, .5)
        finally:
            painter.end()
        return np.frombuffer(image.constBits(), np.uint8).reshape(160*scale, 160*scale, 4).copy()

    def test_bounded_four_frames_fades_and_no_idle_or_cancelled_emission(self):
        host, state = self.host(active=False), PettingStars(7)
        before = state.random.getstate(), state.noise_random.getstate(), state.revision
        for _ in range(100):
            state.step(host)
        self.assertEqual(before, (state.random.getstate(), state.noise_random.getstate(), state.revision))
        host.mouse_reaction.petting.active = True
        frames, positions = set(), set()
        for _ in range(400):
            state.step(host)
            self.assertLessEqual(sum(s is not None for s in state.sparks), SPARK_COUNT)
            for center, frame, opacity in state.samples(.5):
                frames.add(frame)
                positions.add(center)
                self.assertLessEqual(opacity, 1.)
                for dx, dy in SPARK_FRAMES[frame]:
                    for x, y in ((round(center.x)+dx, round(center.y)+dy),
                                 (round(center.x)+dx+1, round(center.y)+dy+1)):
                        self.assertLessEqual(abs(x-state.center.x), 40.)
                        self.assertLessEqual(abs(y-state.center.y), 40.)
        self.assertEqual(frames, {0, 1, 2, 3})
        self.assertGreater(len(positions), 20)
        host.mouse_reaction.petting.active = False
        remaining = {id(s) for s in state.sparks if s is not None}
        for _ in range(40):
            strength = state.strength
            state.step(host)
            self.assertLessEqual(state.strength, strength)
            self.assertTrue(all(s is None or id(s) in remaining for s in state.sparks))
        self.assertFalse(state.visible)
        self.assertFalse(any(state.sparks))
        before = state.random.getstate(), state.noise_random.getstate(), state.revision
        for _ in range(100):
            state.step(host)
        self.assertEqual(before, (state.random.getstate(), state.noise_random.getstate(), state.revision))

    def test_only_prince_and_drag_stops_new_stars(self):
        for character in ('bell', 'custom'):
            state = PettingStars(7)
            for _ in range(50):
                state.step(self.host(character=character))
            self.assertFalse(state.visible)
            self.assertEqual(state.revision, 0)
        host, state = self.host(), PettingStars(9)
        for _ in range(50):
            state.step(host)
        host.drag.controlling = True
        for _ in range(40):
            state.step(host)
        self.assertFalse(state.visible)
        host.drag.controlling = False
        for _ in range(40):
            state.step(host)
        host.config.body_appearance = 'custom'
        state.step(host)
        self.assertFalse(state.visible)
        self.assertFalse(self.paint(state).any())

    def test_pixels_scale_noise_is_local_and_drawing_is_read_only(self):
        host, state = self.host(), PettingStars(13)
        for _ in range(45):
            state.step(host)
        state.sparks = [PettingStar(Vec2(x, y), 1., .5, .5)
                        for x, y in ((-30, -25), (30, -20), (-25, 30), (25, 30))]
        before = state.random.getstate(), state.noise_random.getstate(), state.revision, state.tick
        renderer = PettingStarsRenderer()
        one = self.paint(state, renderer=renderer)
        cached = renderer.image
        self.assertTrue(one.any())
        np.testing.assert_array_equal(one, self.paint(state, renderer=renderer))
        self.assertIs(cached, renderer.image)
        np.testing.assert_array_equal(np.repeat(np.repeat(one, 2, 0), 2, 1), self.paint(state, 2))
        self.assertEqual(before, (state.random.getstate(), state.noise_random.getstate(), state.revision, state.tick))
        color = 0xff123456
        background = self.paint(state, background=color)
        self.assertTrue(np.all(background[:, :, 3] == 255), '不能用斑驳遮罩擦掉桌面或身体')
        self.assertTrue(np.all(background[one[:, :, 3] == 0, :3] == (0x12, 0x34, 0x56)))
        white = QImage(96, 96, QImage.Format.Format_ARGB32_Premultiplied)
        white.fill(0xffffffff)
        with patch('rw_creature_pet.oracle.graphics.petting_stars.noise_masks',
                   return_value=((white, white, white),)*33):
            intact = self.paint(state)
        self.assertLess(np.count_nonzero(one[:, :, 3]), np.count_nonzero(intact[:, :, 3]))
        star = PettingStar(Vec2(), 1., .01, .01)
        self.assertLess(star.sample(1.)[1], .1)
        star.age = star.previous_age = .5
        self.assertEqual(star.sample(1.)[1], 1.)
        star.age = star.previous_age = .99
        self.assertLess(star.sample(1.)[1], .1)

    def test_sway_off_still_shows_stars_without_rebuilding_body_or_hit_map(self):
        scene = OracleScene(OracleConfig(body_appearance='prince', hide_cords=True,
                            halo_enabled=False, pearl_fixed_count=0, physics_backend='python'))
        scene.mouse_reaction.configure(scene, InteractionConfig(hover_probability=0,
            petting_seconds=.1, petting_sway_enabled=False))
        for i in range(60):
            pointer = scene.appearance.head.position+Vec2(-1 if i % 2 else 1, 0)
            scene.mouse_reaction.sample_input(pointer, inside=True)
            scene.step()
        state = scene.petting_stars
        self.assertTrue(scene.mouse_reaction.petting.active)
        self.assertTrue(state.visible)
        self.assertFalse(scene.appearance.petting_sway.moving)
        self.assertLess(scene.look_direction.length(), .01)
        self.assertTrue(visual_bounds(scene).contains(QRectF(state.center.x-40, state.center.y-40, 80, 80)))
        renderer, hit = OracleRenderer(), PuppetHitMap()
        image = QImage(960, 600, QImage.Format.Format_RGBA8888)
        def draw():
            painter = QPainter(image)
            try:
                renderer.draw(painter, scene, .5)
            finally:
                painter.end()
        draw()
        mask = hit.get(renderer, scene, .5)
        image_before = bytes(mask.image.constBits())
        behavior_rng = scene.behavior.random.getstate(), scene.eyes.random.getstate()
        with patch.object(renderer, 'draw_geometry', wraps=renderer.draw_geometry) as body:
            for _ in range(5):
                state.step(scene)
                draw()
                self.assertIs(hit.get(renderer, scene, .5), mask)
            self.assertEqual(body.call_count, 0)
        self.assertEqual(bytes(mask.image.constBits()), image_before)
        self.assertEqual(behavior_rng, (scene.behavior.random.getstate(), scene.eyes.random.getstate()))
        scene.reset()
        self.assertFalse(scene.petting_stars.visible)


if __name__ == '__main__':
    unittest.main()
