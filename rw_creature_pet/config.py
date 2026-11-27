"""不可变应用配置；TOML 默认值与用户设置共用验证。"""
from .shared.messages import Message
from dataclasses import dataclass, field, replace
from pathlib import Path
import tomllib

from .lizard.config import DebugConfig
from .oracle.config import DISPLAY_SCALES, OracleConfig
from .oracle.internal_behavior import internal_behavior_defaults
from .overseer.config import OverseerConfig
from .shared.paths import DEFAULT_GAME_DIR
from .interaction.config import AudioConfig, InteractionConfig
from .ui_config import UiConfig


@dataclass(frozen=True, slots=True)
class DesktopConfig:
    scale: float = 1.
    autonomous: bool = True
    screen: str = ''  # 空值跟随主屏 GUI保存显示器身份
    oracle_visible: bool = True

    def __post_init__(self):
        if isinstance(self.scale, bool) or self.scale not in DISPLAY_SCALES:
            raise ValueError('desktop.scale必须为1、1.5、2、3或4')
        if type(self.autonomous) is not bool:
            raise ValueError('desktop.autonomous必须为布尔值')
        if type(self.oracle_visible) is not bool:
            raise ValueError('desktop.oracle_visible必须为布尔值')
        if not isinstance(self.screen, str):
            raise ValueError('desktop.screen必须为字符串')


@dataclass(frozen=True, slots=True)
class AppConfig:
    game_dir: Path = DEFAULT_GAME_DIR
    debug: DebugConfig = DebugConfig()
    oracle: OracleConfig = OracleConfig()
    interaction: InteractionConfig = InteractionConfig()
    audio: AudioConfig = AudioConfig()
    desktop: DesktopConfig = DesktopConfig()
    overseer: OverseerConfig = OverseerConfig()
    ui: UiConfig = field(default_factory=UiConfig)

    def __post_init__(self):
        # 载入旧设置、切换角色、导入和选择风格都经过此边界，隐藏项不能保留角色差异
        object.__setattr__(self, 'oracle', internal_behavior_defaults(self.oracle))

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        if path is None:
            return cls()
        if path.suffix.lower() == '.json':
            # 调试窗口重载配色也使用当前用户文件，共用版本校验与路径解析。
            from .settings_store import SettingsStore
            return SettingsStore(path).load()
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        config = cls.from_mapping(data)
        shape = config.oracle.custom_appearance.resolve_image_paths(path.resolve().parent)
        return replace(config, oracle=replace(config.oracle, custom_appearance=shape))

    @classmethod
    def from_mapping(cls, data) -> "AppConfig":
        if not isinstance(data, dict):
            raise ValueError('配置必须为对象')
        unknown = set(data) - {"game_dir", "debug", "oracle", "interaction", "audio", "desktop", "overseer", "ui"}
        if unknown:
            raise ValueError(Message('未知配置字段：{value0}', value0=', '.join(sorted(unknown))))
        game_dir = data.get("game_dir", str(DEFAULT_GAME_DIR))
        if not isinstance(game_dir, str) or not game_dir.strip():
            raise ValueError("game_dir必须为非空路径字符串")
        return cls(Path(game_dir), DebugConfig(**data.get("debug", {})),
                   OracleConfig.from_mapping(data.get('oracle', {})),
                   InteractionConfig(**data.get('interaction', {})),
                   AudioConfig(**data.get('audio', {})),
                   DesktopConfig(**data.get('desktop', {})),
                   OverseerConfig(**data.get('overseer', {})), UiConfig(**data.get('ui', {})))
