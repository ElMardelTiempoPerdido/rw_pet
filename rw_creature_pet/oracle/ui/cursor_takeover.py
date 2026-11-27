"""将当前窗口的一次真实命中交给通用光标接管，不影响离线仿真"""
from random import Random

from PySide6.QtCore import QObject

from ...interaction.cursor_fall import CursorFallConfig
from ...interaction.cursor_takeover import CursorTakeover


def strike_fall_config(normal, random):
    # 底座当前所在边的内法线；圆角处按主方向判断，不使用初始配置的边
    sign = (1 if normal.x > 0 else -1) if abs(normal.x) > abs(normal.y) else random.choice((-1, 1))
    sign *= .3
    return CursorFallConfig(horizontal_speed=sign, downward_speed=0., gravity=10.,
                            bounce_height=.05, rest_seconds=1.25, maximum_seconds=3.)


class OracleCursorTakeover(QObject):
    def __init__(self, capture, parent=None):
        super().__init__(parent)
        self.capture = capture
        self.worker = CursorTakeover(self)
        self.random = Random()
        self.strike = None
        self.hits = 0
        capture.drag_stopped.connect(self.worker.cancel)

    def step(self, scene):
        strike = scene.cursor_strike
        if self.strike is not strike:
            self.worker.cancel()
            self.strike, self.hits = strike, strike.hits
            return
        if strike.hits == self.hits:
            return
        self.hits = strike.hits
        if not scene.drag.active or not self.worker.available or self.worker.process is not None:
            return
        config = strike_fall_config(scene.base_normal(), self.random)
        if self.capture.detach_drag():
            self.worker.start(config)

    def close(self):
        self.worker.close()
