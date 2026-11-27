"""击落鼠标的角色触发参数；当前仅播放动作和特效，不接管系统输入"""
from dataclasses import dataclass

from .behavior_config import validate_number


@dataclass(frozen=True, slots=True)
class CursorStrikeConfig:
    enabled: bool = False
    hold_seconds: float = 8.
    interval_seconds: float = 3.
    probability: float = .25

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError('oracle.cursor_strike.enabled must be a boolean')
        for name, limits in (('hold_seconds', (0., 300.)),
                             ('interval_seconds', (.1, 300.)), ('probability', (0., 1.))):
            validate_number('oracle.cursor_strike.'+name, getattr(self, name), *limits)
