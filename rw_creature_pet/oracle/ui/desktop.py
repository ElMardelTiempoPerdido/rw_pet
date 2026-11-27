"""桌面接入：所选屏幕工作区，物理像素倍率，透明穿透，托盘入口"""
from dataclasses import dataclass, replace
from math import isfinite
from time import perf_counter

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QActionGroup, QCursor, QIcon, QPainter, QScreen
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget
from shiboken6 import isValid

from ...shared.desktop import configure_desktop_overlay
from ...shared.screens import preferred_screen
from ...shared.paths import PACKAGE_ROOT
from ...interaction.desktop import DragInputWindow, mouse_button_down
from ...interaction.config import AudioConfig
from ...interaction.windows import desktop_window_tracker
from ...overseer.ui.desktop import OverseerDesktopGroup
from ...overseer.events import EventPhase
from ..audio.assets import make_voice_player
from ..audio.playback import prepared_voice_error, sync_oracle_voice
from ..interaction.input import PuppetHitMap
from ...shared.geometry import Vec2
from ...shared.glow import GlowStyle
from ..scene import OracleScene, RailSide
from ..config import DISPLAY_SCALES
from ..space import ALL_EDGES, SpaceAssessment, minimum_world_size
from ..motion.navigation import CurveRoute
from ..graphics.render import OracleRenderer
from ..graphics.damage import visual_bounds
from .overseer import overseer_bounds, puppet_position, spawn_context
from .cursor_takeover import OracleCursorTakeover
from ...shared.timing import FixedStepper
from ...shared.messages import Message
from ...ui_config import UiConfig
from ...i18n import language_manager, tr


@dataclass(frozen=True, slots=True)
class OracleDesktopViewport:
    """
    场景单位通过倍率换成屏幕物理像素
    """
    x: float
    y: float
    width: float
    height: float
    dpr: float = 1.
    requested_scale: float = 1.
    arm_scale: float = .60
    edge_fraction: float = .20
    allowed_edges: tuple[str, ...] = ALL_EDGES

    def __post_init__(self):
        if not all(isfinite(v) for v in (self.x, self.y, self.width, self.height, self.dpr, self.requested_scale)):
            raise ValueError('桌面坐标和缩放必须为有限数值')
        if self.width <= 0 or self.height <= 0 or self.dpr <= 0:
            raise ValueError('桌面工作区和dpi倍率必须大于零')
        if self.requested_scale not in DISPLAY_SCALES:
            raise ValueError('缩放仅支持1×、1.5×、2×、3×、4×')

    @property
    def physical_scale(self):
        # 启动或显示器变化时临时保护
        w, h = minimum_world_size(self.arm_scale, self.edge_fraction, self.allowed_edges)
        return min(self.requested_scale, self.width*self.dpr/w, self.height*self.dpr/h)

    def with_settings(self, config):
        return replace(self, arm_scale=config.arm_scale, edge_fraction=config.edge_fraction,
                       allowed_edges=config.allowed_edges)

    @property
    def assessment(self):
        return SpaceAssessment(self.width*self.dpr/self.requested_scale,
                               self.height*self.dpr/self.requested_scale,
                               self.arm_scale, self.edge_fraction, self.allowed_edges)

    @property
    def scale(self):
        return self.physical_scale/self.dpr

    @property
    def world_size(self):
        return Vec2(self.width/self.scale, self.height/self.scale)

    def to_global(self, point):
        return Vec2(self.x, self.y)+point*self.scale

    def to_world(self, point):
        return (point-Vec2(self.x, self.y))*(1/self.scale)

    def physical_to_world(self, point, work_area):
        # win32与qt均映射到同一工作区
        # 直接在物理像素间换算，避免混合dpi二次缩放
        return (point-Vec2(work_area.left, work_area.top))*(1/self.physical_scale)


def current_anchor(scene):
    """把正在滑动的底座映射到当前边及边内比例"""
    p, w = scene.base, scene.world
    side = min(((p.y, RailSide.TOP), (w.width-p.x, RailSide.RIGHT),
                (w.height-p.y, RailSide.BOTTOM), (p.x, RailSide.LEFT)),
               key=lambda item: item[0] if item[1].value in w.allowed_edges else float('inf'))[1]
    horizontal = side in (RailSide.TOP, RailSide.BOTTOM)
    along = p.x if horizontal else p.y
    length = w.width if horizontal else w.height
    fraction = (along-w.rail_inset)/(length-2*w.rail_inset)
    return side, max(0., min(1., fraction))


class OracleDesktopMotion:
    def __init__(self, config, viewport, previous=None, *, preserve_options=True, preserve_anchor=True):
        viewport = viewport.with_settings(config)
        self.viewport = viewport
        size = viewport.world_size
        settings = replace(config, world_width=size.x, world_height=size.y, sliding_base=True)
        if previous is not None:
            side, fraction = current_anchor(previous)
            # 缩放/重建保留当前边
            # 被禁用回到启动边
            if preserve_anchor and side.value in settings.allowed_edges:
                settings = replace(settings, base_side=side.value, base_fraction=fraction)
            if preserve_options:
                settings = replace(settings,
                               pearl_matrix_enabled=previous.pearl_matrix_enabled,
                               pearl_orbits_enabled=previous.pearl_orbits_enabled,
                               halo_enabled=previous.config.halo_enabled,
                               halo_arcs_enabled=previous.config.halo_arcs_enabled,
                               halo_arc_max_count=previous.config.halo_arc_max_count,
                               pixel_mode=previous.config.pixel_mode,
                               coarse_pixels_4x=previous.config.coarse_pixels_4x,
                               pearl_matrix_count=previous.config.pearl_matrix_count,
                               pearl_inner_count=previous.config.pearl_inner_count,
                               pearl_outer_count=previous.config.pearl_outer_count,
                               pearl_fixed_enabled=previous.config.pearl_fixed_enabled,
                               pearl_fixed_count=previous.config.pearl_fixed_count,
                               pearl_satellite_count=previous.config.pearl_satellite_count)
        self.scene = OracleScene(settings)
        if previous is not None:
            # 原路径/速度不能沿用到变形后的非凸活动带
            # 身体、底座、头颈及次级外观整组重建，第一帧的previous/current一致，避免跨屏拉线
            old = previous.world
            for pearl, prior in zip(self.scene.fixed_pearls.roots, previous.fixed_pearls.roots):
                p = prior.home
                home = pearl.nearby_home(Vec2(p.x/old.width*size.x, p.y/old.height*size.y),
                    self.scene.body.chunks[0].position, pearl.region, settings.pearl_follow_width, settings.pearl_follow_height)
                pearl.home = pearl.target = pearl.position = pearl.previous_position = home
                pearl.route = CurveRoute([], home)
                pearl.glyph_id, pearl.color_slot = prior.glyph_id, prior.color_slot
            self.scene.fixed_pearls.sync_positions()
            self.scene.behavior.random.setstate(previous.behavior.random.getstate())
            self.scene.behavior.pace_random.setstate(previous.behavior.pace_random.getstate())
            self.scene.behavior.detail_random.setstate(previous.behavior.detail_random.getstate())
            self.scene.behavior.timing_random.setstate(previous.behavior.timing_random.getstate())
            self.scene.behavior.pearl_random.setstate(previous.behavior.pearl_random.getstate())
            self.scene.behavior.fixed_random.setstate(previous.behavior.fixed_random.getstate())
            self.scene.behavior.playback_random.setstate(previous.behavior.playback_random.getstate())
            self.scene.behavior.reading_timing_random.setstate(previous.behavior.reading_timing_random.getstate())
            self.scene.behavior.reading_wait = previous.behavior.reading_wait
            self.scene.behavior.reading_return_pending = previous.behavior.reading_return_pending or previous.behavior.looking
            self.scene.pearl_playback_curve = previous.pearl_playback_curve
            self.scene.behavior.last_matrix_slot = previous.behavior.last_matrix_slot
            self.scene.behavior.last_fixed_index = previous.behavior.last_fixed_index
            self.scene.eyes.random.setstate(previous.eyes.random.getstate())
            for name in ('random', 'timing_random'):
                getattr(self.scene.drag_expressions, name).setstate(getattr(previous.drag_expressions, name).getstate())
            self.scene.window_reaction.attention.random.setstate(previous.window_reaction.attention.random.getstate())
            self.scene.mouse_reaction.configure(self.scene, previous.mouse_reaction.config)
            self.scene.mouse_reaction.attention.random.setstate(previous.mouse_reaction.attention.random.getstate())
            self.scene.mouse_reaction.avoidance.random.setstate(previous.mouse_reaction.avoidance.random.getstate())
            for name in ('random', 'eye_random', 'eye_timing_random', 'voice_random'):
                getattr(self.scene.drag_reactions, name).setstate(getattr(previous.drag_reactions, name).getstate())
            self.scene.halo.random.setstate(previous.halo.random.getstate())
            self.scene.halo_arcs.inherit_cooldown(previous.halo_arcs)
            self.scene.projection.inherit_cooldown(previous.projection)
            for name in ('random', 'visual_random'):
                getattr(self.scene.cursor_strike, name).setstate(getattr(previous.cursor_strike, name).getstate())
            self.scene.projection.available = previous.projection.available
            self.scene.behavior.completed_cycles = previous.behavior.completed_cycles
            self.scene.behavior.cross_cooldown = previous.behavior.cross_cooldown
            self.scene.behavior.drift_cooldown = previous.behavior.drift_cooldown
        autonomous = True if previous is None else (
            previous.drag.resume_autonomy if previous.drag.controlling else previous.behavior.enabled)
        self.scene.behavior.movement_enabled = True if previous is None else previous.behavior.movement_enabled
        self.scene.set_autonomous(autonomous)
        if previous is not None and not previous.behavior.movement_enabled:
            anchor = previous.behavior.reading_motion.anchor
            if anchor is not None:
                anchor = self.scene.project_target(Vec2(anchor.x/old.width*size.x, anchor.y/old.height*size.y))
                self.scene.behavior.reading_motion.anchor = anchor
                if previous.behavior.looking:
                    self.scene._move_to(anchor, speed=settings.float_speed*.7)

    def step(self):
        self.scene.step()


class OracleDesktopWindow(QWidget):
    RENDER_HZ = 30

    def __init__(self, config, scale=1., config_path=None, *, renderer=None, config_store=None, assets=None):
        super().__init__()
        if scale not in DISPLAY_SCALES:
            raise ValueError('缩放仅支持1×、1.5×、2×、3×、4×')
        if not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError('系统托盘不可用，无法提供桌宠退出入口')
        self.config, self.config_path = config, config_path
        language_manager().set_language(config.ui.language)
        self.config_store = config_store
        self.settings_dialog = None
        self._space_notices = set()
        if assets is None and renderer is None:
            from ..assets import prepare_oracle_assets
            assets = prepare_oracle_assets(config)
        self.prepared_resources = assets
        if assets is not None:
            from ...interaction.audio import VoicePlayer
            renderer = assets.renderer
            self.voice_player = VoicePlayer(assets.voice_paths, config.audio, self,
                                             asset_error=prepared_voice_error(assets, config.oracle.voice))
        else:
            self.voice_player = make_voice_player(config, config_path, self, initialize=renderer is None)
        self.requested_scale = scale
        self.asset_message = assets.message if assets is not None else ''
        self.renderer = renderer
        configure_desktop_overlay(self)
        self.setWindowTitle('桌宠')
        self.clock = FixedStepper(40)
        self.motion = None
        self.screen = None
        self._screen_connections = []
        self._signature = None
        self._last_revision = None
        self._painted_bounds = QRect()
        self._next_render_time = 0.
        self.last_time = perf_counter()
        self._closing = False
        self._oracle_visibility = None
        self._screen_valid = False
        self.debug_window = None
        self.action_toolbar = None
        self.drag_input = DragInputWindow(self)
        self.cursor_takeover = OracleCursorTakeover(self.drag_input, self)
        self.drag_hit = PuppetHitMap()
        self.window_tracker = desktop_window_tracker(QApplication.platformName())
        self._next_window_poll = 0.
        self.overseers = OverseerDesktopGroup(self, config.overseer, renderer.atlas)
        self.rebuild_timer = QTimer(self)
        self.rebuild_timer.setSingleShot(True)
        self.rebuild_timer.setInterval(100)
        self.rebuild_timer.timeout.connect(self.rebuild)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.advance)
        self.create_tray()
        language_manager().changed.connect(self.retranslate)
        self.retranslate()
        app = QApplication.instance()
        # 调试窗口是普通顶层窗口，关闭它应回到桌宠，而非退出整个进程。
        app.setQuitOnLastWindowClosed(False)
        app.primaryScreenChanged.connect(self.select_screen)
        app.screenAdded.connect(self.select_screen)
        app.screenRemoved.connect(self.screen_removed)
        app.aboutToQuit.connect(self.cleanup)
        self.select_screen()
        self.tray.show()
        self.timer.start(16)

    def create_tray(self):
        from .character_menu import CharacterMenu
        self.tray = QSystemTrayIcon(self)
        icon_path = PACKAGE_ROOT/'ico'/'bell_icon_16.png'
        self.tray.setIcon(QIcon(str(icon_path)))
        self.menu = QMenu(self)
        self.character_menu = CharacterMenu(self)
        self.menu.addMenu(self.character_menu)
        self.oracle_visible_action = self.menu.addAction('显示迭代器人偶')
        self.oracle_visible_action.setCheckable(True)
        self.oracle_visible_action.setChecked(self.config.desktop.oracle_visible)
        self.oracle_visible_action.toggled.connect(self.set_oracle_visible)
        self.pause_action = self.menu.addAction('暂停桌宠')
        self.pause_action.setCheckable(True)
        self.pause_action.toggled.connect(self.set_paused)
        self.drag_action = self.menu.addAction('启用鼠标拖动')
        self.drag_action.setCheckable(True)
        self.drag_action.setChecked(self.config.interaction.drag_enabled)
        self.drag_action.toggled.connect(self.set_drag_enabled)
        sizes = self.menu.addMenu('桌宠缩放')
        self.sizes_menu = sizes
        group = QActionGroup(sizes)
        self.scale_actions = {}
        for factor in DISPLAY_SCALES:
            action = sizes.addAction(f'{factor:g}×')
            action.setCheckable(True)
            action.setChecked(factor == self.requested_scale)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, value=factor: self.change_scale(value))
            self.scale_actions[factor] = action
        self.menu.addSeparator()
        self.settings_action = self.menu.addAction('打开设置菜单', self.open_settings)
        self.toolbar_action = self.menu.addAction('打开工具栏')
        self.toolbar_action.setCheckable(True)
        self.toolbar_action.toggled.connect(self.set_toolbar_visible)
        self.reset_action = self.menu.addAction('重置桌宠位置', self.reset_position)
        self.language_menu = self.menu.addMenu('语言/language')
        group = QActionGroup(self.language_menu)
        self.language_actions = {}
        for code, label in (('zh', '中文'), ('en', 'English')):
            action = self.language_menu.addAction(label)
            action.setCheckable(True)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, value=code: self.change_language(value))
            self.language_actions[code] = action
        self.menu.addSeparator()
        self.exit_action = self.menu.addAction('退出', self.quit_pet)
        self.tray.setContextMenu(self.menu)
        self.tray.messageClicked.connect(self.open_settings)

    def retranslate(self):
        self.setWindowTitle(tr('桌宠'))
        for action, source in ((self.pause_action, '继续桌宠' if self.pause_action.isChecked() else '暂停桌宠'),
                               (self.oracle_visible_action, '显示迭代器人偶'),
                               (self.drag_action, '启用鼠标拖动'), (self.settings_action, '打开设置菜单'),
                               (self.toolbar_action, '打开工具栏'), (self.reset_action, '重置桌宠位置'),
                               (self.exit_action, '退出')):
            action.setText(tr(source))
        self.sizes_menu.setTitle(tr('桌宠缩放'))
        self.character_menu.setTitle(tr('切换角色'))
        for code, action in self.language_actions.items():
            action.setChecked(code == language_manager().language)
        actual = self.motion.viewport.physical_scale if self.motion else self.requested_scale
        self.tray.setToolTip(tr('当前{scale:g}×', scale=actual))
        if self.action_toolbar is not None:
            self.action_toolbar.retranslate()
            screen = self.ensure_screen()
            if screen is not None and self._screen_valid:
                self.action_toolbar.fit_workarea(screen.availableGeometry())

    def change_language(self, language):
        if language == self.config.ui.language:
            return
        from ...settings_store import SettingsStore, absolute_paths
        manager = language_manager()
        previous = manager.language
        try:
            # 检查资源并刷新文字；保存失败时回滚语言，不触碰人偶仿真。
            manager.set_language(language)
            store = self.config_store or SettingsStore()
            config = absolute_paths(replace(self.current_settings(), ui=UiConfig(language)), self.config_path)
            store.save(config)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            manager.set_language(previous)
            self.retranslate()
            self.tray.showMessage(tr('设置尚未保存'), tr('语言切换失败：{error}', error=exc),
                                  QSystemTrayIcon.MessageIcon.Warning)
            return
        self.config_store = store
        self.config, self.config_path = config, store.path

    def disconnect_screen(self):
        for signal, slot in self._screen_connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._screen_connections.clear()

    def ensure_screen(self):
        """QScreen 的 Qt 生命周期独立于 Python 引用，使用前重新获取失效对象"""
        if self.screen is None or not isValid(self.screen):
            self.select_screen()
        return self.screen if self.screen is not None and isValid(self.screen) else None

    def screen_destroyed(self, *args):
        self.screen = None
        self._screen_connections.clear()
        self._screen_valid = False
        # 等 Qt 完成设备列表更新后再绑定，不在 destroyed 回调内读取旧对象
        if not self._closing:
            QTimer.singleShot(0, self, self.select_screen)

    def select_screen(self, *args, excluded=None):
        if self._closing:
            return
        app = QApplication.instance()
        screens = [s for s in app.screens() if s is not excluded and isValid(s)]
        screen = preferred_screen(screens, app.primaryScreen(), self.config.desktop.screen)
        if screen is not self.screen or self.motion is None or not self._screen_valid:
            self.bind_screen(screen)

    def screen_removed(self, screen):
        # screenRemoved 期间对象尚可能在枚举结果中；不再读取它的元数据。
        self.select_screen(excluded=screen)

    def bind_screen(self, screen):
        if self._closing:
            return
        self.disconnect_screen()
        self.screen = screen
        self.rebuild_timer.stop()
        if screen is not None:
            for name in ('availableGeometryChanged', 'geometryChanged',
                         'logicalDotsPerInchChanged', 'physicalDotsPerInchChanged'):
                signal = getattr(screen, name)
                signal.connect(self.schedule_rebuild)
                self._screen_connections.append((signal, self.schedule_rebuild))
            screen.destroyed.connect(self.screen_destroyed)
            self._screen_connections.append((screen.destroyed, self.screen_destroyed))
            handle = self.windowHandle()
            if handle is not None and isinstance(screen, QScreen):
                handle.setScreen(screen)
        self.rebuild()

    def schedule_rebuild(self, *args):
        if not self._closing:
            self.rebuild_timer.start()

    def rebuild(self, *, reset=False):
        if self._closing:
            return
        screen = self.screen
        try:
            rect = screen.availableGeometry() if screen is not None else None
            dpr = screen.devicePixelRatio() if screen is not None else 1.
        except RuntimeError:  # 热拔插期间 QScreen 可能已被 Qt 销毁。
            rect = None
        if rect is None or rect.isEmpty():
            self.drag_input.suspend()
            self.overseers.suspend()
            self._screen_valid = False
            self._signature = None
            self.sync_pause()
            self.hide()
            return
        viewport = OracleDesktopViewport(rect.x(), rect.y(), rect.width(), rect.height(), dpr,
                                          self.requested_scale).with_settings(self.config.oracle)
        self._screen_valid = True
        # 保存设置时可能已用新工作区预建场景；窗口和监视者仍须先移动。
        self.setGeometry(rect)
        if viewport != self._signature or reset:
            self.voice_player.stop()
            self.drag_input.suspend()
            previous = self.motion.scene if self.motion is not None and not reset else None
            # 仅工作区原点平移时移动窗口，不重置相同大小/DPI 的仿真。
            old = self._signature
            same_world = (not reset and old is not None and old.width == viewport.width
                          and old.height == viewport.height and old.dpr == viewport.dpr
                          and old.requested_scale == viewport.requested_scale)
            if same_world:
                self.motion.scene.window_reaction.cancel(self.motion.scene)
                self.motion.scene.mouse_reaction.cancel(self.motion.scene)
                self.motion.viewport = viewport
            else:
                settings = self.config.oracle
                self.motion = OracleDesktopMotion(settings, viewport, previous)
                self.motion.scene.pearl_playback_curve = self.renderer.playback_curve
                self.motion.scene.projection.available = bool(self.renderer.projection_images)
                if previous is None:
                    self.motion.scene.set_autonomous_movement(self.config.desktop.autonomous)
                pass
            self.motion.scene.drag.configure(replace(self.config.interaction, drag_enabled=self.drag_action.isChecked()))
            self.motion.scene.mouse_reaction.configure(self.motion.scene, self.config.interaction)
            if self.config.desktop.oracle_visible:
                sync_oracle_voice(self.voice_player, self.motion.scene, paused=self.clock.paused)
            self._signature = viewport
            self.clock.accumulator = 0.
            self.last_time = perf_counter()
            self._last_revision = None
            self._next_render_time = 0.
            self.update()
            self.sync_overseer(reset=reset)
        self.sync_oracle_visibility()
        self.sync_pause()
        if self.action_toolbar is not None and self.action_toolbar.isVisible():
            self.action_toolbar.fit_workarea(rect)
        if self.settings_dialog is not None and self.settings_dialog.isVisible():
            self.settings_dialog.fit_workarea(rect)
        actual = self.motion.viewport.physical_scale
        self.tray.setToolTip(tr('当前{scale:g}×', scale=actual))
        QTimer.singleShot(0, self, self.notify_space)
        if self.debug_window is None:
            self.show()

    def notify_space(self):
        if self._closing or self.motion is None or not self._screen_valid:
            return
        viewport = self.motion.viewport
        info = viewport.assessment
        if info.baseline_fits and info.valid:
            return
        key = (round(info.width, 2), round(info.height, 2), viewport.requested_scale, info.edges)
        if key in self._space_notices:
            return
        self._space_notices.add(key)
        from .space import space_description
        message = space_description(info, viewport.requested_scale)
        if not info.valid:
            message += '\n'+tr('已临时缩小至 {scale:.2f}×，保存的倍率不变', scale=viewport.physical_scale)
        self.tray.showMessage(tr('桌宠移动空间提示'), message+'\n'+tr('点击通知可打开设置'),
                              QSystemTrayIcon.MessageIcon.Information)

    def event(self, event):
        if (event.type() == QEvent.Type.DevicePixelRatioChange
                and hasattr(self, 'rebuild_timer')):
            self.schedule_rebuild()
        return super().event(event)

    def change_scale(self, scale):
        if scale not in DISPLAY_SCALES:
            raise ValueError('缩放仅支持1×、1.5×、2×、3×、4×')
        if self.motion is not None:
            viewport = replace(self.motion.viewport, requested_scale=scale).with_settings(self.config.oracle)
            if not viewport.assessment.valid:
                for value, action in self.scale_actions.items():
                    action.setChecked(value == self.requested_scale)
                self.open_settings()
                self.settings_dialog.controls['desktop.scale'].setCurrentIndex(DISPLAY_SCALES.index(scale))
                self.settings_dialog.show_space_settings()
                return
        self.requested_scale = scale
        if scale in self.scale_actions:
            self.scale_actions[scale].setChecked(True)
        self.rebuild()
        self.persist_settings()

    def reset_position(self):
        self.rebuild(reset=True)

    def sync_overseer(self, *, reset=False):
        layer = self.overseers
        layer.configure(self.config.overseer, self.renderer.atlas, self.config.oracle.pixel_mode,
                        self.config.oracle.coarse_pixels_4x, glow=GlowStyle.from_config(self.config.oracle))
        if self.motion is not None and self.debug_window is None:
            layer.bind(self.motion.viewport, overseer_bounds(self.motion.scene),
                       self.motion.scene.config.allowed_edges, reset=reset)
        layer.refresh(self.clock.alpha, allowed=self._screen_valid and self.debug_window is None)

    def overseer_spawn_context(self, mouse=None):
        return spawn_context(self.motion.scene, self.overseers.mouse_world() if mouse is None else mouse,
                             puppet_visible=self.config.desktop.oracle_visible)

    def step_scene(self):
        if self.config.desktop.oracle_visible:
            self.step_oracle()
        layer = self.overseers
        layer.step(self.overseer_spawn_context,
                   puppet=puppet_position(self.motion.scene)
                   if self.config.desktop.oracle_visible and layer.group.active else None)

    def step_oracle(self):
        reaction = self.motion.scene.mouse_reaction
        scene, viewport = self.motion.scene, self.motion.viewport
        pointer = motion_pointer = None
        inside = pressed = False
        if reaction.wants_pointer and not scene.drag.controlling:
            raw = QCursor.pos()
            pointer = viewport.to_world(Vec2(raw.x(), raw.y()))
            motion_pointer = Vec2(raw.x(), raw.y()) * (1/viewport.scale)
            pressed = mouse_button_down()
            if reaction.config.petting_enabled and not pressed:
                inside = self.drag_hit.contains(self.renderer, scene, pointer,
                                                raster_scale=viewport.requested_scale, displayed=True)
        reaction.sample_input(pointer, inside=inside, motion_pointer=motion_pointer, pressed=pressed)
        self.motion.step()
        self.cursor_takeover.step(scene)

    def current_settings(self):
        scene = self.motion.scene if self.motion is not None else None
        autonomous = self.config.desktop.autonomous if scene is None else scene.behavior.movement_enabled
        return replace(self.config,
            desktop=replace(self.config.desktop, scale=self.requested_scale, autonomous=autonomous),
            interaction=replace(self.config.interaction, drag_enabled=self.drag_action.isChecked()),
            audio=AudioConfig(self.voice_player.enabled, self.voice_player.volume))

    def ensure_settings_dialog(self):
        screen = self.ensure_screen()
        workarea = screen.availableGeometry() if screen is not None else None
        if self.settings_dialog is None:
            from ..assets import OracleAssets
            from .settings import OracleSettingsDialog
            from .character_menu import runtime_character
            from ...settings_store import SettingsStore, absolute_paths
            if self.config_store is None:
                self.config_store = SettingsStore()
            config = absolute_paths(self.current_settings(), self.config_path)
            assets = self.prepared_resources or OracleAssets(
                self.renderer, self.asset_message, self.voice_player.clips, self.voice_player.asset_error)
            dialog = OracleSettingsDialog(config, self.config_store, assets=assets, commit=self.apply_settings,
                                          initialization=runtime_character(config, self.config_store),
                                          resource_commit=self.refresh_resource_assets)
            self.settings_dialog = dialog
            dialog.finished.connect(self.settings_closed)
            if workarea is not None and not workarea.isEmpty():
                dialog.fit_workarea(workarea)
        return self.settings_dialog

    def open_settings(self):
        self.ensure_settings_dialog()
        self.settings_dialog.showNormal()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def settings_closed(self, *args):
        dialog, self.settings_dialog = self.settings_dialog, None
        if dialog is not None:
            dialog.deleteLater()

    def persist_settings(self):
        if self.config_store is None:
            return
        from ...settings_store import absolute_paths
        config = absolute_paths(self.current_settings(), self.config_path)
        try:
            self.config_store.save(config)
        except (OSError, ValueError, TypeError) as exc:
            self.tray.showMessage(tr('设置尚未保存'), tr('{error}', error=exc),
                                  QSystemTrayIcon.MessageIcon.Warning)
        else:
            self.config, self.config_path = config, self.config_store.path

    def configure_voice(self, **changes):
        self.voice_player.configure(**changes)
        self.persist_settings()

    def refresh_resource_assets(self, assets):
        """重新检查后替换运行素材，不写配置，也不重置移动和角色行为"""
        self.prepared_resources = assets
        self.renderer, self.asset_message = assets.renderer, assets.message
        self.renderer.colors = self.config.oracle.active_colors
        self.voice_player.stop()
        self.voice_player.clips = dict(assets.voice_paths)
        self.voice_player.asset_error = self.voice_player.error = prepared_voice_error(assets, self.config.oracle.voice)
        if self.motion is not None:
            self.motion.scene.pearl_playback_curve = self.renderer.playback_curve
            self.motion.scene.projection.available = bool(self.renderer.projection_images)
        self._last_revision = None
        self._next_render_time = 0.
        self.sync_pause()
        self.update()

    def apply_settings(self, config, assets):
        """先准备新场景、写入配置，再公布运行状态；写入失败不改变当前桌宠。"""
        current = self.current_settings()
        if (replace(config, overseer=current.overseer,
                    desktop=replace(config.desktop, oracle_visible=current.desktop.oracle_visible)) == current
                and assets.renderer is self.renderer):
            # 监视者或人偶显示开关不重建仿真，不改变原有行动与位置
            self.config_store.save(config)
            self.config, self.config_path = config, self.config_store.path
            self.sync_oracle_visibility()
            self.sync_overseer()
            return
        motion = None
        screen_changed = config.desktop.screen != current.desktop.screen
        target_screen = self.ensure_screen()
        viewport = None
        if screen_changed:
            app = QApplication.instance()
            target_screen = preferred_screen(app.screens(), app.primaryScreen(), config.desktop.screen)
        if target_screen is not None:
            rect = target_screen.availableGeometry()
            if not rect.isEmpty():
                viewport = OracleDesktopViewport(rect.x(), rect.y(), rect.width(), rect.height(),
                                                 target_screen.devicePixelRatio(), config.desktop.scale)
        if viewport is not None:
            viewport = viewport.with_settings(config.oracle)
            if not viewport.assessment.valid:
                raise ValueError('场景空间不足，请扩大活动带/缩小机械臂/降低缩放')
        visual = {name: getattr(config.oracle, name)
                  for name in ('glow_enabled', 'glow_color', 'glow_radius', 'glow_opacity', 'hide_cords', 'outfit',
                               'body_appearance', 'custom_appearance', 'colors', 'custom_colors', 'coarse_pixels_4x',
                               'outfit_settings', 'prince_colors', 'prince_neck_width')}
        previous_with_visual = replace(current.oracle, **visual)
        if viewport is not None and (screen_changed or config.oracle != previous_with_visual
                                     or config.desktop.scale != self.requested_scale):
            # 显式修改启动百分比时立即采用新启动位置，其他重建保留当前边内位置
            motion = OracleDesktopMotion(config.oracle, viewport, self.motion.scene if self.motion else None,
                                         preserve_options=False,
                                         preserve_anchor=config.oracle.base_fraction == current.oracle.base_fraction)
        self.config_store.save(config)
        self.voice_player.stop()
        self.drag_input.suspend()
        if self.motion is not None:
            self.motion.scene.drag_expressions.cancel(self.motion.scene)
        self.config, self.config_path = config, self.config_store.path
        self.prepared_resources = assets
        self.renderer, self.asset_message = assets.renderer, assets.message
        self.renderer.colors = config.oracle.active_colors
        self.voice_player.clips = dict(assets.voice_paths)
        self.voice_player.asset_error = self.voice_player.error = prepared_voice_error(assets, config.oracle.voice)
        self.voice_player.configure(enabled=config.audio.enabled, volume=config.audio.volume)
        self.requested_scale = config.desktop.scale
        self.drag_action.blockSignals(True)
        self.drag_action.setChecked(config.interaction.drag_enabled)
        self.drag_action.blockSignals(False)
        for value, action in self.scale_actions.items():
            action.setChecked(value == self.requested_scale)
        if motion is not None:
            self.motion, self._signature = motion, motion.viewport
            self.clock.accumulator = 0.
            if self.debug_window is None:
                self.overseers.group.cancel()
        if self.motion is not None:
            self.motion.scene.config = replace(self.motion.scene.config, **visual)
            self.motion.scene.sync_character()
            self.motion.scene.appearance.sync_shape(self.motion.scene)
            self.motion.scene.appearance.sync_cords(self.motion.scene)
            # 暂停时也立即移除已关闭/切换角色后的附件，下一次重绘负责清理旧范围
            self.motion.scene.soft_parts.sync(self.motion.scene)
            self.motion.scene.pearl_playback_curve = self.renderer.playback_curve
            self.motion.scene.projection.available = bool(self.renderer.projection_images)
            if motion is not None or config.desktop.autonomous != current.desktop.autonomous:
                self.motion.scene.set_autonomous_movement(config.desktop.autonomous)
            self.motion.scene.drag.configure(config.interaction)
            self.motion.scene.mouse_reaction.configure(self.motion.scene, config.interaction)
        self.drag_hit = PuppetHitMap()
        self.last_time = perf_counter()
        self._last_revision = None
        self._next_render_time = 0.
        if screen_changed:
            self.bind_screen(target_screen)
        self.sync_oracle_visibility()
        self.sync_overseer()
        self.sync_pause()
        actual = self.motion.viewport.physical_scale if self.motion else self.requested_scale
        self.tray.setToolTip(tr('当前{scale:g}×', scale=actual))
        QTimer.singleShot(0, self, self.notify_space)
        self.update()

    def set_pixel_mode(self, mode):
        self.config = replace(self.config, oracle=replace(self.config.oracle, pixel_mode=mode))
        if self.motion is not None:
            self.motion.scene.config = replace(self.motion.scene.config, pixel_mode=mode)
        self._last_revision = None
        self.sync_overseer()
        self.update()

    def set_pearl_matrix(self, enabled):
        self.config = replace(self.config, oracle=replace(self.config.oracle, pearl_matrix_enabled=enabled))
        if self.motion is not None:
            self.motion.scene.set_pearl_matrix(enabled)
            self._last_revision = None
            self.update()
        self.sync_toolbar()
        self.persist_settings()

    def set_pearl_orbits(self, enabled):
        self.config = replace(self.config, oracle=replace(self.config.oracle, pearl_orbits_enabled=enabled))
        if self.motion is not None:
            self.motion.scene.set_pearl_orbits(enabled)
            self._last_revision = None
            self.update()
        self.persist_settings()

    def sync_pause(self):
        self.clock.set_paused(self.pause_action.isChecked() or self.debug_window is not None
                              or not self._screen_valid)
        self.last_time = perf_counter()
        if self.clock.paused:
            self.voice_player.stop()
            self.drag_input.suspend()
            if self.motion is not None:
                self.motion.scene.drag_expressions.cancel(self.motion.scene)
                self.motion.scene.window_reaction.cancel(self.motion.scene)
                self.motion.scene.mouse_reaction.cancel(self.motion.scene)
            self.window_tracker.reset()
        self.overseers.refresh(self.clock.alpha,
            allowed=self._screen_valid and self.debug_window is None and not self._closing)
        self.sync_toolbar()

    def set_oracle_visible(self, visible):
        self.config = replace(self.config, desktop=replace(self.config.desktop, oracle_visible=visible))
        self.sync_oracle_visibility()
        self.persist_settings()
        if self.settings_dialog is not None:
            self.settings_dialog.sync_oracle_visibility(visible)

    def sync_oracle_visibility(self):
        visible = self.config.desktop.oracle_visible
        self.oracle_visible_action.blockSignals(True)
        self.oracle_visible_action.setChecked(visible)
        self.oracle_visible_action.blockSignals(False)
        self.reset_action.setEnabled(visible)
        if visible == self._oracle_visibility:
            return
        self._oracle_visibility = visible
        if not visible:
            self.voice_player.stop()
            self.drag_input.suspend()
            self.drag_hit.forget_displayed()
            self.window_tracker.reset()
            if self.motion is not None:
                scene = self.motion.scene
                scene.drag.release(cancel=True)
                scene.drag_reactions.end(scene, cancel=True)
                scene.window_reaction.cancel(scene)
                scene.mouse_reaction.cancel(scene)
                scene.petting_stars.clear()
            if self.debug_window is not None:
                self.debug_window.close()
        # 共用时钟继续驱动监视者，人偶恢复时不追赶隐藏期间的时间
        self.last_time = perf_counter()
        self._last_revision = None
        self._next_render_time = 0.
        self._next_window_poll = 0.
        self.update()  # 清除已绘制的本体、珍珠、光环、投影、线缆
        self.sync_toolbar()

    def set_toolbar_visible(self, visible):
        if visible:
            initial = self.action_toolbar is None
            if initial:
                from .toolbar import OracleActionToolbar
                self.action_toolbar = OracleActionToolbar()
                self.action_toolbar.requested.connect(self.trigger_toolbar_action)
                self.action_toolbar.closed.connect(lambda: self.toolbar_action.setChecked(False))
            self.action_toolbar.show()
            self.sync_toolbar()
            screen = self.ensure_screen()
            if screen is not None and self._screen_valid:
                self.action_toolbar.fit_workarea(screen.availableGeometry(), initial=initial)
            self.action_toolbar.raise_()
        elif self.action_toolbar is not None:
            self.action_toolbar.hide()

    def sync_toolbar(self):
        if self.action_toolbar is None or not self.action_toolbar.isVisible():
            return
        blocked = ('工作区暂不可用' if self.motion is None or not self._screen_valid else
                   '调试窗口打开中，桌面人偶已暂停' if self.debug_window is not None else
                   '已暂停' if self.clock.paused else '')
        self.action_toolbar.sync(self.motion.scene if self.motion else None, blocked,
                                 overseer_available=self.overseers.group.available,
                                 oracle_visible=self.config.desktop.oracle_visible)

    def trigger_toolbar_action(self, action):
        self.sync_toolbar()
        toolbar = self.action_toolbar
        if toolbar is None or action not in toolbar.buttons or not toolbar.buttons[action].isEnabled():
            return
        if action == 'overseer':
            started = self.overseers.group.start(self.overseer_spawn_context())
            toolbar.feedback('已触发监视者' if started else '没有安全的边缘位置，本次跳过')
            self.sync_toolbar()
            return  # 独立显示层在下一仿真步探出，不使人偶重绘或唤醒。
        scene = self.motion.scene  # 每次读取当前场景，工作区/缩放重建后不会操作旧人偶。
        autonomous = scene.behavior.enabled
        if action == 'drift':
            scene.drift()
            message = '已开始反重力漫游'
        elif action == 'matrix':
            message = '已召近矩阵珍珠进行观察' if scene.observe_matrix_pearl() else '目前没有可抽取的矩阵珍珠'
        elif action == 'pulse':
            scene.pulse_halo()
            message = '已触发光环扩张'
        elif action == 'flash':
            scene.halo.flash_ring(2)
            message = '已触发外圈闪烁'
        elif action == 'fill':
            scene.halo.pulse_fill()
            message = '已触发实心化'
        else:
            count = scene.trigger_halo_arcs()
            message = Message('已触发 {count} 条电弧', count=count) if count else '附近没有符合距离与范围限制的端点'
        if autonomous and action in ('drift', 'matrix'):
            scene.set_autonomous(True)
        toolbar.feedback(message)
        self._last_revision = None
        self.update()
        self.sync_toolbar()

    def set_drag_enabled(self, enabled):
        if self.motion is not None:
            self.motion.scene.drag.set_enabled(enabled)
        if not enabled:
            self.voice_player.stop()
            self.drag_input.suspend()
        self.update()
        self.persist_settings()

    def sync_drag_input(self):
        if (self._closing or self.motion is None or self.clock.paused
                or not self._screen_valid or self.debug_window is not None or not self.config.desktop.oracle_visible):
            self.drag_hit.forget_displayed()
            self.drag_input.suspend()
            return
        scene = self.motion.scene
        dragging = self.drag_action.isChecked()
        # 关闭拖动仍可摸摸；鼠标远离时不为摸摸额外生成输入图
        if dragging or (scene.mouse_reaction.config.petting_enabled and self.drag_hit.needs_displayed):
            hit = self.drag_hit.remember_displayed(self.renderer, scene, self.clock.alpha,
                                                  raster_scale=self.motion.viewport.requested_scale)
            if dragging:
                self.drag_input.sync(scene.drag, hit, self.motion.viewport)
                return
        else:
            self.drag_hit.forget_displayed()
        self.drag_input.suspend()

    def set_paused(self, paused):
        self.pause_action.blockSignals(True)
        self.pause_action.setChecked(paused)
        self.pause_action.blockSignals(False)
        self.pause_action.setText(tr('继续桌宠' if paused else '暂停桌宠'))
        self.sync_pause()
        self.update()

    def poll_window_attention(self, now):
        if self._closing or not self.config.desktop.oracle_visible or now < self._next_window_poll:
            return
        self._next_window_poll = now+.15
        update = self.window_tracker.poll()
        if self.motion is None:
            return
        scene = self.motion.scene
        enabled = (not self.clock.paused and self._screen_valid and self.debug_window is None
                   and scene.window_reaction.allowed(scene))
        target, identity = None, None
        if enabled and update.window is not None:
            work = self.window_tracker.reader.work_area(int(self.winId()))
            if work is not None:
                target = self.motion.viewport.physical_to_world(update.window.center, work)
                identity = update.window.identity
        scene.window_reaction.notice(scene, identity, target, changed=update.changed, enabled=enabled)

    def advance(self):
        now = perf_counter()
        self.poll_window_attention(now)
        if self.motion is not None:
            self.clock.advance(now-self.last_time, self.step_scene)
        self.last_time = now
        scene = self.motion.scene if self.motion is not None else None
        if self.config.desktop.oracle_visible:
            sync_oracle_voice(self.voice_player, scene, paused=self.clock.paused or self._closing)
        self.sync_toolbar()
        if self.motion is None or self.clock.paused or self.debug_window is not None or not self._screen_valid:
            return
        revision, changed = None, False
        if self.config.desktop.oracle_visible:
            s = self.motion.scene
            revision = (s.appearance, s.appearance.revision, s.pearl_visual_revision, s.eyes.revision,
                        s.halo_visual_revision, s.projection.revision, s.soft_parts, s.soft_parts.revision,
                        s.support_visual_revision, s.petting_stars, s.petting_stars.revision,
                        s.cursor_strike, s.cursor_strike.revision)
            changed = (revision != self._last_revision or not s.appearance.sleeping or not s.arrived
                       or not s.pearls_settled or s.eyes.moving or not s.soft_parts.sleeping)
        if now >= self._next_render_time:
            # 显示层分离：监视者刷新不进入人偶损伤矩形、命中图或渲染缓存。
            overseer_changed = self.overseers.refresh(self.clock.alpha)
            if changed:
                bounds = self.frame_bounds()
                self.update(bounds.united(self._painted_bounds).intersected(self.rect()))
                self._last_revision = revision
            if not changed and not overseer_changed:
                return
            interval = 1/self.RENDER_HZ
            if self._next_render_time == 0.:
                self._next_render_time = now+interval
            else:
                self._next_render_time += (int((now-self._next_render_time)/interval)+1)*interval

    def frame_bounds(self):
        if self.motion is None or not self.config.desktop.oracle_visible:
            return QRect()
        box = visual_bounds(self.motion.scene)
        scale = self.motion.viewport.scale
        return QRectF(box.x()*scale, box.y()*scale, box.width()*scale,
                      box.height()*scale).toAlignedRect().adjusted(-2, -2, 2, 2)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(self.rect(), Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            if self.motion is not None and self._screen_valid and self.config.desktop.oracle_visible:
                scale = self.motion.viewport.scale
                p.scale(scale, scale)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                self.renderer.draw(p, self.motion.scene, self.clock.alpha,
                                   raster_scale=self.motion.viewport.requested_scale)
        finally:
            p.end()
        self._painted_bounds = self.frame_bounds()
        if self.config.desktop.oracle_visible:
            self.sync_drag_input()

    def open_debug(self):
        if not self.config.desktop.oracle_visible:
            return
        if self.debug_window is None:
            self.voice_player.stop()
            from .debug_window import OracleDebugWindow
            settings = self.current_settings()
            if self.motion is not None:
                world = self.motion.scene.world
                settings = replace(settings, oracle=replace(settings.oracle,
                    world_width=world.width, world_height=world.height))
            debug = OracleDebugWindow(settings, self.config_path, load_atlas=False, voice_source=self.voice_player)
            debug.renderer = debug.canvas.renderer = OracleRenderer(
                self.renderer.atlas, self.renderer.colors, glyphs=self.renderer.glyphs,
                playback_curve=self.renderer.playback_curve)
            debug.scene.pearl_playback_curve = self.renderer.playback_curve
            debug.renderer.projection_images = self.renderer.projection_images
            debug.scene.projection.available = bool(self.renderer.projection_images)
            if self.motion is not None:
                debug.scene.projection.inherit_cooldown(self.motion.scene.projection)
            # 唯一控制器转交给调试时钟；桌面时钟随后暂停，绝不独立生成第二只。
            debug.canvas.overseer_group = self.overseers.group
            debug.asset_message = self.asset_message
            debug.assets.setText(self.asset_message+' - 独立调试；关闭窗口返回桌宠')
            debug.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.debug_window = debug
            debug.destroyed.connect(self.debug_closed)
            self.sync_pause()
            self.hide()
        self.debug_window.showNormal()
        self.debug_window.raise_()
        self.debug_window.activateWindow()

    def debug_closed(self, *args):
        if self.debug_window is not None and self.motion is not None:
            self.motion.scene.projection.inherit_cooldown(self.debug_window.scene.projection)
        self.debug_window = None
        if not self._closing:
            # 无时限的手动外观预览不泄漏到桌面；计时事件则继续本次剩余时长。
            for entry in self.overseers.group.entries.values():
                if entry.events.phase == EventPhase.PREVIEW:
                    entry.events.cancel()
            self.sync_overseer()
            self.sync_pause()
            if self._screen_valid:
                self.show()
                self.update()

    def cleanup(self):
        if self._closing:
            return
        self._closing = True
        self.voice_player.stop()
        self.drag_input.close()
        self.cursor_takeover.close()
        self.overseers.close()
        self.timer.stop()
        self.rebuild_timer.stop()
        self.disconnect_screen()
        app = QApplication.instance()
        for signal, slot in ((app.primaryScreenChanged, self.select_screen),
                             (app.screenAdded, self.select_screen), (app.screenRemoved, self.screen_removed),
                             (app.aboutToQuit, self.cleanup)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        if self.debug_window is not None:
            self.debug_window.close()
        if self.action_toolbar is not None:
            self.action_toolbar.close()
        if self.settings_dialog is not None:
            self.settings_dialog.shutdown()
        self.tray.hide()

    def quit_pet(self):
        self.close()
        QApplication.instance().quit()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)
