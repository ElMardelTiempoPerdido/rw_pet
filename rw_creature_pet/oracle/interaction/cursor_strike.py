"""40 Hz 击落鼠标演出：持续拖动抽签、单手指向、收缩蓄光和一次火花

仅输出视觉状态和命中序号，不导入系统光标 API
"""
from dataclasses import dataclass
from math import atan2, cos, pi, sin, sqrt
from random import Random

from ...shared.geometry import Vec2


def smooth(value):
    value = max(0., min(1., value))
    return value*value*(3-2*value)


@dataclass(frozen=True, slots=True)
class StrikeSpark:
    velocity: Vec2
    lifetime: float


class OracleCursorStrike:
    DT = 1/40
    POINT_SECONDS = .4
    CHARGE_SECONDS = 1.  # 原作 killFac 每步增加 .025
    LOWER_SECONDS = .35
    EFFECT_SCALE = 2.  # 蓄光尺寸，独立于火花缩放
    SPARK_SCALE = 1.  # 火花扩散和三角形尺寸，不改变动作节奏
    MAX_RADIUS = 80.
    SPARK_COUNT = 20

    def __init__(self, seed=932):
        self.random = Random(seed)
        self.visual_random = Random(seed+1)
        self.state = 'idle'
        self.held = False
        self.held_seconds = self.wait = self.elapsed = self.weight = 0.
        self.position = self.previous_position = self.hit_position = Vec2()
        self.charge = self.previous_charge = 0.
        self.impact_age = self.previous_impact_age = 0.
        self.sparks = ()
        self.hand_index = 0
        self.revision = self.starts = self.hits = self.attempts = 0

    @property
    def busy(self):
        return self.state != 'idle'

    @property
    def visible(self):
        return self.charge > 0 or self.previous_charge > 0 or bool(self.sparks)

    def begin(self):
        self.stop(cancel=True)
        self.held = True

    def stop(self, *, cancel=False):
        self.held = False
        self.held_seconds = self.wait = 0.
        if cancel:
            changed = self.busy or self.visible
            self.state = 'idle'
            self.weight = 0.
            self.sparks = ()
        else:
            changed = self.charge > 0 or self.previous_charge > 0
            if self.busy:
                self.state = 'ending'
        self.charge = self.previous_charge = 0.
        if changed:
            self.revision += 1

    def hands_available(self, scene):
        return (not scene.drag_reactions.gesturing and not scene.projection.busy
                and all(h.reach_weight <= .01 for h in scene.appearance.hands))

    def _start(self, scene):
        self.position = self.previous_position = scene.drag.controller.pointer
        app = scene.appearance
        self.hand_index = min(range(2), key=lambda i: (
            app.hands[i].shoulder(app.upper, app.direction, i)-self.position).length())
        self.elapsed = self.weight = 0.
        self.state = 'pointing'
        self.starts += 1
        self.revision += 1

    def _hit(self):
        # 命中只发生一次，位置冻结在该物理帧的光标处；火花不追随后续鼠标移动
        self.hit_position = self.position
        self.hits += 1
        self.impact_age = self.previous_impact_age = 0.
        self.charge = self.previous_charge = 0.
        self.state = 'impact'
        particles = []
        for _ in range(self.SPARK_COUNT):
            angle = self.visual_random.uniform(0., 2*pi)
            speed = self.visual_random.uniform(30., 105.)
            particles.append(StrikeSpark(Vec2(cos(angle), sin(angle))*speed,
                                         self.visual_random.uniform(.3, .65)))
        self.sparks = tuple(particles)

    def step(self, scene):
        config = scene.config.cursor_strike
        if not config.enabled or not scene.config.character.has_hands:
            if self.held or self.busy:
                self.stop(cancel=True)
            return
        if not scene.drag.active and self.held:
            self.stop()
        if self.held:
            self.held_seconds += self.DT
        self.previous_position = self.position
        self.previous_charge = self.charge
        self.previous_impact_age = self.impact_age
        if self.busy:
            if self.state in ('pointing', 'charging'):
                self.position = scene.drag.controller.pointer
                self.elapsed += self.DT
                self.weight = smooth(self.elapsed/self.POINT_SECONDS)
                if self.elapsed >= self.POINT_SECONDS:
                    self.state = 'charging'
                    self.charge = min(1., (self.elapsed-self.POINT_SECONDS)/self.CHARGE_SECONDS)
                if self.elapsed+1e-9 >= self.POINT_SECONDS+self.CHARGE_SECONDS:
                    self._hit()
            elif self.state in ('impact', 'ending'):
                self.impact_age += self.DT
                self.weight = max(0., self.weight-self.DT/self.LOWER_SECONDS)
                if self.sparks and self.impact_age > max(p.lifetime for p in self.sparks):
                    self.sparks = ()
                if not self.sparks and self.weight == 0:
                    self.state = 'idle'
                    self.wait = config.interval_seconds
            self.revision += 1
            return
        if not self.held or self.held_seconds+1e-9 < config.hold_seconds:
            return
        self.wait = max(0., self.wait-self.DT)
        if self.wait > 1e-9:
            return
        self.wait = config.interval_seconds
        # 忙碌时跳过此次机会，不攒请求；持续时间仍从这次按下开始累计
        if not self.hands_available(scene) or config.probability <= 0:
            return
        self.attempts += 1
        if self.random.random() < config.probability:
            self._start(scene)

    def hand_weight(self, index):
        return self.weight if index == self.hand_index else 0.

    def hand_targets(self, appearance):
        targets = [None, None]
        i, up = self.hand_index, appearance.direction
        hand = appearance.hands[i]
        shoulder = hand.shoulder(appearance.upper, up, i)
        out = Vec2(-up.y, up.x)*(-1 if i == 0 else 1)
        ray = self.position-shoulder
        angle = atan2(ray.x*up.x+ray.y*up.y, ray.x*out.x+ray.y*out.y)
        angle = max(hand.SWING_MIN+3*pi/180, min(hand.SWING_MAX-3*pi/180, angle))
        targets[i] = shoulder+(out*cos(angle)+up*sin(angle))*hand.SWING_TARGET_REACH
        return targets

    def charge_sample(self, alpha):
        progress = self.previous_charge+(self.charge-self.previous_charge)*alpha
        center = self.previous_position.lerp(self.position, alpha)
        return center, (self.MAX_RADIUS*(1-sqrt(progress))+1.)*self.EFFECT_SCALE, progress**3

    def spark_triangles(self, alpha):
        age = self.previous_impact_age+(self.impact_age-self.previous_impact_age)*alpha
        for spark in self.sparks:
            if age >= spark.lifetime:
                continue
            # 原版 Spark 用前后轨迹构造尖尾三角形；末尾 10% 生命周期缩短尾部
            def at(t):
                offset = spark.velocity*(t/(1+2*t))+Vec2(0, 45*t*t)
                return self.hit_position+offset*self.SPARK_SCALE
            head = at(age)
            delta = head-at(max(0., age-3*self.DT))
            length = delta.length()
            direction = (delta*(1/length) if length > 1e-9 else
                         spark.velocity*(1/spark.velocity.length()))
            tail_length = max(length, 9*self.SPARK_SCALE)*min(1., (1-age/spark.lifetime)/.1)
            normal = Vec2(-direction.y, direction.x)*self.SPARK_SCALE
            yield head+normal, head-normal, head-direction*tail_length

    def bounds_points(self):
        if self.charge > 0 or self.previous_charge > 0:
            for alpha in (0., 1.):
                center, radius, _ = self.charge_sample(alpha)
                yield center-Vec2(radius, radius)
                yield center+Vec2(radius, radius)
        if self.sparks:
            for alpha in (0., 1.):
                for vertices in self.spark_triangles(alpha):
                    yield from vertices
