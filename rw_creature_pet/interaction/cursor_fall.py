"""屏幕高度归一化的光标下落轨迹，不读取或修改系统输入"""
from dataclasses import dataclass
from math import isfinite, sqrt

from ..shared.geometry import Bounds, Vec2


@dataclass(frozen=True, slots=True)
class CursorFallConfig:
    horizontal_speed: float = 0.1  # 屏幕高度 / 秒，左右运动也采用同一长度单位
    downward_speed: float = 0.12  # 屏幕高度 / 秒
    gravity: float = 10  # 屏幕高度 / 秒²
    rest_seconds: float = 3
    maximum_seconds: float = 5.0
    bounce_height: float = 0.1  # 首次落地后反弹的最高点，占屏幕高度的比例；0 关闭

    def __post_init__(self):
        ranges = {'horizontal_speed': (-1, 1), 'downward_speed': (-1., 2.),
                  'gravity': (.1, 10.), 'rest_seconds': (0., 3.), 'maximum_seconds': (.1, 5.),
                  'bounce_height': (0., .2)}
        for name, (low, high) in ranges.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
                raise ValueError(f'{name} must be finite and in [{low}, {high}]')


class CursorFallPath:
    """解析式按真实秒采样，帧率和系统 DPI 均不参与速度计算"""
    def __init__(self, screen: Bounds, work: Bounds, start: Vec2, config=CursorFallConfig()):
        for box in (screen, work):
            if (not all(isfinite(n) for n in (box.left, box.top, box.right, box.bottom))
                    or box.right-box.left < 2 or box.bottom-box.top < 2):
                raise ValueError('Screen and work area must be finite nonempty rectangles')
        if not screen.contains(Vec2(work.left, work.top)) or not screen.contains(Vec2(work.right, work.bottom)):
            raise ValueError('Work area must be inside its screen')
        if not all(isfinite(n) for n in (start.x, start.y)):
            raise ValueError('Cursor position must be finite')
        if not (work.left <= start.x < work.right and work.top <= start.y <= work.bottom-1):
            raise ValueError('Place the cursor inside the work area')
        self.screen, self.work, self.start, self.config = screen, work, start, config
        self.height = screen.bottom-screen.top
        self.floor = work.bottom-1  # Win32 RECT 的 right/bottom 不包含在矩形内
        distance = (self.floor-start.y)/self.height
        v, g = config.downward_speed, config.gravity
        self.landing_seconds = (sqrt(v*v+2*g*distance)-v)/g
        # 按目标高度反推向上的初速度，反弹沿用同一重力，第二次触地后停止
        self.bounce_height = min(config.bounce_height, (self.floor-work.top)/self.height)
        self.bounce_velocity = sqrt(2*g*self.bounce_height)
        self.bounce_seconds = 2*self.bounce_velocity/g
        self.settled_seconds = self.landing_seconds+self.bounce_seconds
        self.duration = min(config.maximum_seconds, self.settled_seconds+config.rest_seconds)

    def sample(self, elapsed: float) -> Vec2:
        if not isfinite(elapsed) or elapsed < 0:
            raise ValueError('Elapsed time must be finite and nonnegative')
        t = min(elapsed, self.duration, self.settled_seconds)
        c = self.config
        if t < self.landing_seconds:
            y = self.start.y+self.height*(c.downward_speed*t+.5*c.gravity*t*t)
        elif t < self.settled_seconds:
            bounce_t = t-self.landing_seconds
            y = self.floor+self.height*(-self.bounce_velocity*bounce_t+.5*c.gravity*bounce_t*bounce_t)
        else:
            y = self.floor
        return Vec2(max(self.work.left, min(self.work.right-1,
                                           self.start.x+c.horizontal_speed*self.height*t)),
                    max(self.work.top, min(self.floor, y)))


def absolute_mouse_position(point: Vec2, desktop: Bounds) -> tuple[int, int]:
    """屏幕物理像素中心映射到 SendInput 的 0..65535 虚拟桌面坐标"""
    width, height = desktop.right-desktop.left, desktop.bottom-desktop.top
    if width <= 0 or height <= 0:
        raise ValueError('Virtual desktop must be nonempty')
    def convert(value, origin, extent):
        return max(0, min(65535, int((round(value)-origin+.5)*65536/extent)))
    return convert(point.x, desktop.left, width), convert(point.y, desktop.top, height)


class CursorMoveFilter:
    """仅过滤移动；鼠标其他事件立即终止接管并放行，不吞掉按键配对"""
    MOVE = 0x0200

    def __init__(self, tag: int, deadline: float):
        self.tag, self.deadline = tag, deadline
        self.active = True
        self.reason = ''
        self.blocked_moves = self.own_moves = 0

    def stop(self, reason):
        self.active = False
        if not self.reason:
            self.reason = reason

    def suppress(self, code: int, message: int, tag: int, now: float) -> bool:
        if code < 0 or not self.active:
            return False
        if now >= self.deadline:
            self.stop('timeout')
            return False
        if message != self.MOVE:
            self.stop('mouse_button_or_wheel')
            return False
        if tag == self.tag:
            self.own_moves += 1
            return False
        self.blocked_moves += 1
        return True
