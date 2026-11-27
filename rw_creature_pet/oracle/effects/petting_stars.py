"""Prince 摸摸时的局部星星，只读头部位置，不参与身体物理或行为抽签"""
from dataclasses import dataclass
from random import Random

from ...shared.geometry import Vec2
from ...shared.pixel_sparks import FADE_TICKS, RAY_SIGNAL_RANGE, SPARK_COUNT, SPARK_LIFETIME, SPARK_WAIT
from ...shared.visual_motion import Motion


def smooth(value):
    value = max(0., min(1., value))
    return value*value*(3-2*value)


@dataclass(slots=True)
class PettingStar:
    offset: Vec2
    lifetime: float
    age: float = 0.
    previous_age: float = 0.

    def sample(self, alpha):
        age = self.previous_age+(self.age-self.previous_age)*alpha
        progress = max(0., min(1., age/self.lifetime))
        return min(3, int(progress*4)), smooth(progress/.15)*smooth((1-progress)/.2)


class PettingStars:
    HALF_SIZE = 30.
    # 包括星星最大两像素半径、像素本身宽度和世界坐标取整误差
    OFFSET_LIMIT = HALF_SIZE-3.5

    def __init__(self, seed=None):
        self.random = Random(seed)
        self.noise_random = Random(None if seed is None else seed ^ 0x51A1)
        self.noise_offset = (self.noise_random.randrange(256), self.noise_random.randrange(256))
        self.revision = self.tick = 0
        self.strength = self.previous_strength = 0.
        self.center = self.previous_center = Vec2()
        self.signal = Motion.at(.5)
        self.sparks = [None]*SPARK_COUNT
        self.waits = [0.]*SPARK_COUNT

    @property
    def visible(self):
        return max(self.strength, self.previous_strength) > 0

    def clear(self):
        if not self.visible:
            return
        self.strength = self.previous_strength = 0.
        self.sparks = [None]*SPARK_COUNT
        self.signal = Motion.at(.5)
        self.tick = 0
        self.revision += 1

    def step(self, scene):
        if scene.config.body_appearance != 'prince':
            self.clear()
            return
        reaction = scene.mouse_reaction
        emitting = (reaction.config.petting_enabled and reaction.petting.active
                    and not scene.drag.controlling and not reaction.pointer_pressed)
        if not emitting and not self.visible:
            return
        if emitting and not self.visible:
            self.waits = [self.random.uniform(0., .6) for _ in self.sparks]
        head = scene.appearance.head
        self.center, self.previous_center = head.position, head.previous_position
        self.previous_strength = self.strength
        self.strength = max(0., min(1., self.strength+(1 if emitting else -1)/FADE_TICKS))
        if self.strength < 1e-9:
            self.strength = 0.
        self.revision += 1
        if not self.visible:
            self.sparks = [None]*SPARK_COUNT
            self.signal = Motion.at(.5)
            self.tick = 0
            return
        self.tick += 1
        self.signal.step(self.noise_random, 1/18)
        dt = 1/scene.TICK_RATE
        for i, spark in enumerate(self.sparks):
            if spark is not None:
                spark.previous_age = spark.age
                spark.age += dt
                if spark.age >= spark.lifetime:
                    self.sparks[i] = None
                    self.waits[i] = self.random.uniform(*SPARK_WAIT)
            elif emitting:
                self.waits[i] -= dt
                if self.waits[i] <= 0:
                    limit = self.OFFSET_LIMIT
                    self.sparks[i] = PettingStar(Vec2(self.random.uniform(-limit, limit),
                                                     self.random.uniform(-limit, limit)),
                                                 self.random.uniform(*SPARK_LIFETIME))

    def strength_at(self, alpha):
        return self.previous_strength+(self.strength-self.previous_strength)*alpha

    def signal_strength(self, alpha):
        low, high = RAY_SIGNAL_RANGE
        return max(0., min(1., low+(high-low)*self.signal.sample(alpha)))

    def samples(self, alpha):
        center = self.previous_center.lerp(self.center, alpha)
        strength = smooth(self.strength_at(alpha))
        for spark in self.sparks:
            if spark is not None:
                frame, opacity = spark.sample(alpha)
                yield center+spark.offset, frame, opacity*strength
