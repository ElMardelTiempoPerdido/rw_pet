"""真实命中与输入窗口的交接；原生移动由替身接收"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from random import Random
import unittest
from unittest.mock import PropertyMock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from rw_creature_pet.interaction.cursor_takeover import CursorTakeover
from rw_creature_pet.oracle.ui.cursor_takeover import OracleCursorTakeover, strike_fall_config
from rw_creature_pet.oracle.ui.debug_window import OracleCanvas
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.shared.geometry import Vec2
from rw_creature_pet.shared.timing import FixedStepper
from tests.oracle.test_cursor_strike import held_scene, step_event


class Capture(QObject):
    drag_stopped = Signal()

    def __init__(self, scene):
        super().__init__()
        self.scene = scene
        self.detaches = 0

    def detach_drag(self):
        self.detaches += 1
        self.scene.drag.release()
        return True


class OracleTakeoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_direction_and_tuned_path_configuration(self):
        rng = Random(123)
        self.assertEqual(strike_fall_config(Vec2(1, 0), rng).horizontal_speed, 1.)
        self.assertEqual(strike_fall_config(Vec2(-1, 0), rng).horizontal_speed, -1.)
        for normal in (Vec2(0, 1), Vec2(0, -1)):
            self.assertEqual({strike_fall_config(normal, rng).horizontal_speed for _ in range(40)}, {-1, 1})
        config = strike_fall_config(Vec2(.9, .3), rng)
        self.assertEqual((config.horizontal_speed, config.downward_speed, config.gravity,
            config.bounce_height, config.rest_seconds, config.maximum_seconds), (1, 0, 10, .1, 1.25, 3))

    def test_one_hit_detaches_once_keeps_impact_and_returns_body(self):
        scene = held_scene()
        capture = Capture(scene)
        controller = OracleCursorTakeover(capture)
        with patch.object(CursorTakeover, 'available', new_callable=PropertyMock, return_value=True), \
             patch.object(controller.worker, 'start', return_value=True) as start:
            controller.step(scene)
            while not scene.cursor_strike.hits:
                step_event(scene, 1)
                controller.step(scene)
            self.assertFalse(scene.drag.active)
            self.assertTrue(scene.drag.recovering)
            self.assertGreater(len(scene.cursor_strike.sparks), 0)
            self.assertEqual(capture.detaches, 1)
            for _ in range(5):
                controller.step(scene)
            start.assert_called_once()

    def test_release_before_hit_or_changed_scene_never_replays(self):
        scene = held_scene()
        capture = Capture(scene)
        controller = OracleCursorTakeover(capture)
        with patch.object(CursorTakeover, 'available', new_callable=PropertyMock, return_value=True), \
             patch.object(controller.worker, 'start') as start:
            controller.step(scene)
            step_event(scene, 10)
            scene.drag.release()
            step_event(scene, 100)
            controller.step(scene)
            self.assertEqual(scene.cursor_strike.hits, 0)
            other = held_scene()
            step_event(other, 100)
            self.assertGreater(other.cursor_strike.hits, 0)
            controller.step(other)
            controller.step(other)
            start.assert_not_called()

    def test_capture_cancellation_reaches_worker(self):
        capture = Capture(held_scene())
        with patch.object(CursorTakeover, 'cancel') as cancel:
            controller = OracleCursorTakeover(capture)
            capture.drag_stopped.emit()
            cancel.assert_called_once()
            controller.close()

    def test_debug_detaches_and_poll_recovers_capture_without_moving_puppet(self):
        scene = held_scene()
        canvas = OracleCanvas(scene, FixedStepper(40), OracleRenderer(None))
        self.addCleanup(canvas.close)
        stopped = []
        canvas.drag_stopped.connect(lambda: stopped.append(True))
        with patch.object(QWidget, 'mouseGrabber', return_value=canvas), \
             patch.object(canvas, 'releaseMouse') as release:
            self.assertTrue(canvas.detach_drag())
            self.assertFalse(scene.drag.active)
            self.assertTrue(canvas._cursor_detached)
            release.assert_not_called()
            with patch('rw_creature_pet.oracle.ui.debug_window.left_button_down', return_value=False):
                canvas.check_drag_button()
            release.assert_called_once()
        self.assertFalse(canvas._cursor_detached or canvas._release_watch.isActive())
        self.assertEqual(stopped, [True])


if __name__ == '__main__':
    unittest.main()
