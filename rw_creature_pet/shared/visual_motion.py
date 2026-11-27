"""共享视觉插值，只在仿真步更新随机目标"""
from dataclasses import dataclass


def lerp(a, b, t):
    return a+(b-a)*t


@dataclass(slots=True)
class Motion:
    value: float
    previous: float
    start: float
    goal: float
    progress: float = 1.
    speed: float = 0.

    @classmethod
    def at(cls, value):
        return cls(value, value, value, value)

    def step(self, rng, probability, *, rotation=False):
        self.previous = self.value
        if self.progress >= 1 and rng.random() < probability:
            self.start = self.value
            self.goal = (self.value+rng.uniform(-.8, .8)*rng.random()**2 if rotation
                         else rng.random())
            self.progress = 0.
            self.speed = .02/max(.02, abs(self.goal-self.start))
        self.progress = min(1., self.progress+self.speed)
        self.value = lerp(self.start, self.goal, self.progress**2*(3-2*self.progress))

    def sample(self, alpha):
        return lerp(self.previous, self.value, alpha)
