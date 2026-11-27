"""摸摸时的局部上身摆动，不改变导航位置、行动或头眼意愿"""
from math import asin, cos, pi, radians, sin
from random import Random

from ...shared.geometry import Bounds, Vec2
from ..ear_config import ear_radius


def rotate(vector, angle):
    c, s = cos(angle), sin(angle)
    return Vec2(vector.x*c-vector.y*s, vector.x*s+vector.y*c)


class PettingSway:
    PIVOT_DEPTH = 9.
    PERIOD = 4.
    ENTER_SECONDS = .5
    EXIT_SECONDS = .8
    DRAG_EXIT_SECONDS = .15

    def __init__(self):
        self.random = Random()
        self.phase = self.weight = self.angle = self.previous_angle = 0.
        self.engaged = False
        self.active_seconds = 0.

    @property
    def moving(self):
        return self.weight > 0 or self.angle != 0 or self.previous_angle != 0

    def sample(self, alpha=1.):
        return self.previous_angle+(self.angle-self.previous_angle)*alpha

    @classmethod
    def frame(cls, upper, direction, angle):
        tilted = rotate(direction, angle)
        return upper+(tilted-direction)*cls.PIVOT_DEPTH, tilted

    @classmethod
    def safe_angle(cls, scene, upper):
        # 导航走廊已经向内预留了整个人偶的半径，不能再次拿它限制肩部
        # 用真实活动带、头肩包围圆和弧线的最大位移，统一限制左右摆幅
        # 每步只检查两个锚点，不遍历布点/线缆，也不改变导航或底座
        w, inner = scene.world, scene.world.inner
        bands = {'top': Bounds(0, 0, w.width, inner.top),
                 'right': Bounds(inner.right, 0, w.width, w.height),
                 'bottom': Bounds(0, inner.bottom, w.width, w.height),
                 'left': Bounds(0, 0, inner.left, w.height)}
        edges = w.allowed_edges if scene.navigator is not None else (scene.config.base_side,)
        boxes = tuple(bands[edge] for edge in edges)
        shape = scene.config.active_custom_appearance
        shoulder_radius = max(12., (shape.shoulder_width+shape.sleeve_cuff_width)/2) if shape else 12.
        head_radius = max(12., ear_radius(shape))
        pivot = upper-scene.body.direction*cls.PIVOT_DEPTH
        limit = pi
        for point, margin in ((upper, shoulder_radius), (scene.head.position, head_radius)):
            room = max(min(point.x-b.left, b.right-point.x,
                           point.y-b.top, b.bottom-point.y)-margin for b in boxes)
            radius = max(1., (point-pivot).length())
            limit = min(limit, 2*asin(max(0., min(1., room/(2*radius)))))
        if scene.prince_posture is None:
            room = scene.arm.maximum_reach-(upper-scene.base).length()
            limit = min(limit, 2*asin(max(0., min(1., room/(2*cls.PIVOT_DEPTH)))))
        return limit

    def step(self, scene):
        config = scene.mouse_reaction.config
        dragging = scene.drag.controlling or scene.mouse_reaction.pointer_pressed
        active = (config.petting_sway_enabled and config.petting_sway_degrees > 0
                  and scene.mouse_reaction.petting.active and not dragging)
        dt = 1/scene.TICK_RATE
        # 从摸摸正式触发起计时，宽限期内连续累计；结束或拖动后不保留待播动作
        self.active_seconds = min(config.petting_sway_delay_seconds, self.active_seconds+dt) if active else 0.
        enabled = active and self.active_seconds+1e-9 >= config.petting_sway_delay_seconds
        self.previous_angle = self.angle
        if enabled and not self.engaged and self.weight == 0:
            # 独立随机源，不改变读珠、漫游或眼睛的抽签序列
            self.phase = self.random.choice((0., pi))
        self.engaged = enabled
        duration = self.ENTER_SECONDS if enabled else self.DRAG_EXIT_SECONDS if dragging else self.EXIT_SECONDS
        self.weight = max(0., min(1., self.weight+(dt/duration if enabled else -dt/duration)))
        if self.weight == 0:
            self.angle = 0.
            return
        self.phase = (self.phase+2*pi*dt*config.petting_sway_speed/self.PERIOD) % (2*pi)
        envelope = self.weight*self.weight*(3-2*self.weight)
        amplitude = min(radians(config.petting_sway_degrees)*envelope,
                        self.safe_angle(scene, scene.body.chunks[0].position))
        self.angle = amplitude*sin(self.phase)
