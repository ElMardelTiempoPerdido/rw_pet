"""监视者外发光的颜色、缓存、边界及关闭后的画面恢复"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from rw_creature_pet.overseer.config import OverseerConfig, OverseerSlot
from rw_creature_pet.overseer.group import OverseerGroup
from rw_creature_pet.overseer.model import Anchor, Edge
from rw_creature_pet.overseer.graphics.render import OverseerRenderer
from rw_creature_pet.shared.geometry import Bounds
from rw_creature_pet.shared.glow import GlowLayer, GlowStyle


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(bytes(image.constBits()), dtype=np.uint8).reshape(image.height(), image.width(), 4)


def model_at(appearance='standard', edge=Edge.BOTTOM):
    config = OverseerConfig(observation_probability=0., slots=(OverseerSlot(appearance=appearance),))
    model = OverseerGroup(config, Bounds(20, 20, 300, 300), seed=73).entries[1].model
    model.show(anchor=Anchor(edge, .5))
    for _ in range(65):
        model.step()
    return model


def render(renderer, model, glow=None, scale=1.):
    image = QImage(round(320*scale), round(320*scale), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        renderer.draw(painter, model, pixel_mode='adaptive', glow=glow)
    finally:
        painter.end()
    return image


class OverseerGlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_both_appearances_keep_solid_colors_and_restore_when_disabled(self):
        for appearance in ('standard', 'friend'):
            renderer, model = OverseerRenderer(), model_at(appearance)
            with patch.object(GlowLayer, 'prepare', side_effect=AssertionError('disabled')):
                before = pixels(render(renderer, model))
            after = pixels(render(renderer, model, GlowStyle('#ff0000', 6., .8)))
            solid, empty = before[:, :, 3] == 255, before[:, :, 3] == 0
            self.assertTrue(np.array_equal(before[solid], after[solid]))
            added = empty & (after[:, :, 3] > 0)
            self.assertGreater(added.sum(), 50)
            self.assertTrue(np.all(after[:, :, :3][added] == (255, 0, 0)))
            self.assertTrue(np.array_equal(before, pixels(render(renderer, model))))

    def test_opacity_reuses_mask_and_blur_color_and_radius_rebuild_only_blur(self):
        renderer, model = OverseerRenderer(), model_at()
        style = GlowStyle('#ffffff', 6., 1.)
        full = pixels(render(renderer, model, style))
        image, mask, blur = renderer.image, renderer._glow_source, renderer.glow.image
        faded = pixels(render(renderer, model, replace(style, opacity=.2)))
        self.assertIs(image, renderer.image)
        self.assertIs(mask, renderer._glow_source)
        self.assertIs(blur, renderer.glow.image)
        self.assertLess(faded[:, :, 3].sum(), full[:, :, 3].sum())
        render(renderer, model, replace(style, color='#00ff00', radius=24.))
        self.assertIs(image, renderer.image)
        self.assertIs(mask, renderer._glow_source)
        self.assertGreater(renderer.glow.image.width(), blur.width())

    def test_four_edges_and_scales_keep_glow_inside_workarea(self):
        for appearance in ('standard', 'friend'):
            for edge in Edge:
                model = model_at(appearance, edge)
                for scale in (1., 1.5, 2., 4.):
                    p = pixels(render(OverseerRenderer(), model, GlowStyle('#ffffff', 24., 1.), scale))
                    low, high = round(20*scale), round(300*scale)
                    self.assertFalse(p[:low].any() or p[high:].any() or p[:, :low].any() or p[:, high:].any())
                    self.assertTrue(p.any())

    def test_glow_mask_uses_entity_pass_and_keeps_observation_effects_in_display_pass(self):
        from rw_creature_pet.overseer.graphics import render as graphics
        for appearance in ('standard', 'friend'):
            renderer, model = OverseerRenderer(), model_at(appearance)
            with patch.object(renderer, '_lens', wraps=renderer._lens) as lens, \
                 patch.object(graphics, 'draw_friend_light', wraps=graphics.draw_friend_light) as light, \
                 patch.object(graphics, 'draw_friend_pixels', wraps=graphics.draw_friend_pixels) as stars:
                render(renderer, model, GlowStyle('#ffffff', 6., .4))
            self.assertEqual(lens.call_count, int(appearance == 'standard'))
            self.assertEqual(light.call_count, int(appearance == 'friend'))
            self.assertEqual(stars.call_count, int(appearance == 'friend'))


if __name__ == '__main__':
    unittest.main()
