"""下落节奏、输入筛选、原生适配清理和独立进程超时，无真实光标接管"""
import ctypes as C
from math import nan
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rw_creature_pet.interaction.cursor_fall import (
    CursorFallConfig, CursorFallPath, CursorMoveFilter, absolute_mouse_position,
)
from rw_creature_pet.interaction.windows_cursor_fall import WindowsCursor, MouseHookData
from rw_creature_pet.shared.geometry import Bounds, Vec2


class FakeCursor(WindowsCursor):
    def __init__(self, *, escape_at=None, fail_at=None, resize_at=None, desktop_at=None):
        self.now = 0.
        self.point = Vec2(480, 270)
        self.escape_at, self.fail_at, self.resize_at, self.desktop_at = escape_at, fail_at, resize_at, desktop_at
        self.callback = None
        self.restored = self.removed = False
        self.user = SimpleNamespace(SetThreadDpiAwarenessContext=self.dpi,
            SetWindowsHookExW=self.install, UnhookWindowsHookEx=self.uninstall,
            CallNextHookEx=lambda *args: 0)
        self.kernel = SimpleNamespace(GetModuleHandleW=lambda *args: 1)
        self.HookProc = lambda callback: callback

    def dpi(self, value):
        if value == 123:
            self.restored = True
        return 123

    def install(self, kind, callback, module, thread):
        self.callback = callback
        return 1

    def uninstall(self, hook):
        self.removed = True
        self.callback = None
        return 1

    def input_desktop(self):
        return self.desktop_at is None or self.now < self.desktop_at

    def cursor(self):
        return self.point

    def buttons_down(self):
        return False

    def escape(self):
        return self.escape_at is not None and self.now >= self.escape_at

    def geometry(self, point):
        width = 1920 if self.resize_at is None or self.now < self.resize_at else 1600
        screen = Bounds(0, 0, width, 1080)
        return screen, Bounds(0, 0, width, 1040), screen

    def send_move(self, point, virtual, tag):
        if self.fail_at is not None and self.now >= self.fail_at:
            raise OSError('simulated send failure')
        data = MouseHookData(dwExtraInfo=tag)
        if self.callback and self.callback(0, CursorMoveFilter.MOVE, C.addressof(data)):
            return
        self.point = Vec2(round(point.x), round(point.y))

    def pump(self):
        return True

    def wait(self):
        self.now += .01


class CursorFallTests(unittest.TestCase):
    def path(self, height=1080, origin=Vec2()):
        return CursorFallPath(Bounds(origin.x, origin.y, origin.x+height*16/9, origin.y+height),
            Bounds(origin.x, origin.y, origin.x+height*16/9, origin.y+height*.96),
            Vec2(origin.x+height*.5, origin.y+height*.25), CursorFallConfig(horizontal_speed=.1))

    def test_screen_height_units_match_resolutions_and_negative_monitor_origins(self):
        paths = [self.path(h, origin) for h in (720, 1080, 1440, 2160)
                 for origin in (Vec2(), Vec2(-3840, -200))]
        for path in paths:
            for t in (0, .1, .3, .5, .7):
                p = path.sample(t)
                self.assertAlmostEqual((p.x-path.start.x)/path.height, .1*t)
                self.assertAlmostEqual((p.y-path.start.y)/path.height, .12*t+.75*t*t)
            self.assertLess(abs(path.landing_seconds-paths[0].landing_seconds), .002)

    def test_ground_hold_and_side_clamp_and_hard_duration(self):
        path = self.path()
        self.assertEqual(path.sample(path.landing_seconds).y, path.floor)
        self.assertEqual(path.sample(path.duration+50), path.sample(path.settled_seconds))
        fast = CursorFallPath(path.screen, path.work, path.start,
                              CursorFallConfig(horizontal_speed=1., maximum_seconds=.15))
        self.assertEqual(fast.duration, .15)
        self.assertEqual(fast.sample(99), fast.sample(.15))
        self.assertLess(fast.sample(99).y, fast.floor)
        sideways = CursorFallPath(path.screen, path.work, Vec2(path.work.right-2, path.start.y),
                                  CursorFallConfig(horizontal_speed=1.))
        self.assertEqual(sideways.sample(.1).x, path.work.right-1)

    def test_invalid_parameters_and_taskbar_start_do_not_create_trajectory(self):
        for values in ({'gravity': nan}, {'gravity': 0}, {'maximum_seconds': 6},
                       {'rest_seconds': -1}, {'horizontal_speed': True},
                       {'bounce_height': -.01}, {'bounce_height': .21}, {'bounce_height': nan}):
            with self.assertRaises(ValueError):
                CursorFallConfig(**values)
        with self.assertRaises(ValueError):
            CursorFallPath(Bounds(0, 0, 1920, 1080), Bounds(0, 0, 1920, 1040), Vec2(100, 1060))
        with self.assertRaises(ValueError):
            self.path().sample(nan)

    def test_one_bounce_has_configured_peak_continues_horizontally_and_then_stops(self):
        for height in (720, 1080, 1440, 2160):
            path = self.path(height, Vec2(-3840, -200))
            first = path.sample(path.landing_seconds)
            peak_time = path.landing_seconds+path.bounce_seconds*.5
            peak = path.sample(peak_time)
            second = path.sample(path.settled_seconds)
            self.assertEqual(first.y, path.floor)
            self.assertAlmostEqual((path.floor-peak.y)/height, .025)
            self.assertEqual(second.y, path.floor)
            self.assertGreater(peak.x, first.x)
            self.assertGreater(second.x, peak.x)
            ys = [path.sample(path.landing_seconds+path.bounce_seconds*i/100).y for i in range(101)]
            self.assertTrue(all(a > b for a, b in zip(ys[:50], ys[1:51])))
            self.assertTrue(all(a < b for a, b in zip(ys[50:100], ys[51:])))
            for dt in (0, .01, .5, 1, 10):
                self.assertEqual(path.sample(path.settled_seconds+dt), second)
            self.assertAlmostEqual(path.duration, path.settled_seconds+path.config.rest_seconds)

    def test_zero_bounce_restores_original_ground_stop(self):
        base = self.path()
        path = CursorFallPath(base.screen, base.work, base.start,
                              CursorFallConfig(horizontal_speed=.1, bounce_height=0.))
        self.assertEqual(path.bounce_seconds, 0.)
        self.assertEqual(path.settled_seconds, path.landing_seconds)
        self.assertEqual(path.sample(10), path.sample(path.landing_seconds))
        self.assertAlmostEqual(path.duration, path.landing_seconds+path.config.rest_seconds)

    def test_bounce_stays_inside_work_area_and_respects_takeover_deadline(self):
        screen = Bounds(0, 0, 1920, 1080)
        work = Bounds(0, 1000, 1920, 1040)
        short = CursorFallPath(screen, work, Vec2(100, 1010), CursorFallConfig(bounce_height=.2))
        self.assertAlmostEqual(short.sample(short.landing_seconds+short.bounce_seconds*.5).y, work.top)
        self.assertTrue(all(work.contains(short.sample(i/100)) for i in range(400)))
        base = self.path()
        duration = base.landing_seconds+base.bounce_seconds*.5
        cut = CursorFallPath(base.screen, base.work, base.start,
                             CursorFallConfig(maximum_seconds=duration))
        self.assertEqual(cut.duration, duration)
        self.assertEqual(cut.sample(10), cut.sample(duration))
        self.assertLess(cut.sample(duration).y, cut.floor)

    def test_virtual_desktop_mapping_respects_negative_coordinates(self):
        desktop = Bounds(-1920, -200, 3840, 1960)
        for point in (Vec2(-1920, -200), Vec2(0, 0), Vec2(3839, 1959)):
            x, y = absolute_mouse_position(point, desktop)
            self.assertEqual(int(x*5760/65536)-1920, point.x)
            self.assertEqual(int(y*2160/65536)-200, point.y)

    def test_filter_preserves_own_motion_negative_codes_and_all_button_pairs(self):
        policy = CursorMoveFilter(123, 10.)
        self.assertFalse(policy.suppress(-1, 0x200, 0, 1.))
        self.assertFalse(policy.suppress(0, 0x200, 123, 1.))
        self.assertTrue(policy.suppress(0, 0x200, 0, 1.))
        self.assertEqual((policy.own_moves, policy.blocked_moves), (1, 1))
        for message in (0x201, 0x202, 0x204, 0x205, 0x20A):
            policy = CursorMoveFilter(123, 10.)
            self.assertFalse(policy.suppress(0, message, 0, 1.))
            self.assertFalse(policy.active)
            self.assertFalse(policy.suppress(0, 0x200, 0, 1.))

    def test_callback_deadline_allows_motion_even_without_animation_ticks(self):
        policy = CursorMoveFilter(123, 3.)
        self.assertFalse(policy.suppress(0, 0x200, 0, 3.01))
        self.assertFalse(policy.active)
        self.assertEqual(policy.reason, 'timeout')

    def run_fake(self, api, **kwargs):
        with patch('rw_creature_pet.interaction.windows_cursor_fall.perf_counter', side_effect=lambda: api.now):
            return api.run(**kwargs)

    def test_native_lifecycle_filters_during_fall_and_restores_after_unhook(self):
        api = FakeCursor()
        result = self.run_fake(api, verify_input=True)
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['foreign_move_blocked'])
        self.assertTrue(result['restored_move_passed'])
        self.assertTrue(api.removed and api.restored)
        self.assertEqual(api.point.y, 1039)
        self.assertGreater(result['own_moves'], 10)

    def test_native_zero_rest_still_finishes_on_second_ground_contact(self):
        api = FakeCursor()
        result = self.run_fake(api, config=CursorFallConfig(rest_seconds=0.))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(api.point.y, 1039)
        self.assertTrue(result['hook_removed'])

    def test_cancel_on_final_frame_does_not_force_cursor_to_landing_point(self):
        config = CursorFallConfig(rest_seconds=0.)
        class WheelCursor(FakeCursor):
            cancelled = False
            moves_after_cancel = 0

            def pump(self):
                if not self.cancelled and self.now >= stop_at and self.callback:
                    data = MouseHookData()
                    self.callback(0, 0x20A, C.addressof(data))
                    self.cancelled = True
                return True

            def send_move(self, point, virtual, tag):
                self.moves_after_cancel += int(self.cancelled)
                super().send_move(point, virtual, tag)

        api = WheelCursor()
        screen, work, _ = api.geometry(api.point)
        stop_at = CursorFallPath(screen, work, api.point, config).duration
        result = self.run_fake(api, config=config)
        self.assertEqual(result['status'], 'mouse_button_or_wheel')
        self.assertEqual(api.moves_after_cancel, 0)
        self.assertTrue(result['hook_removed'])

    def test_cancel_escape_send_failure_and_display_changes_always_unhook(self):
        for api, kwargs, status in (
            (FakeCursor(escape_at=.2), {}, 'escape'),
            (FakeCursor(), {'cancel_after': .2}, 'cancelled'),
            (FakeCursor(fail_at=.2), {}, 'error'),
            (FakeCursor(resize_at=.2), {}, 'desktop_changed'),
            (FakeCursor(desktop_at=.2), {}, 'desktop_changed'),
            (FakeCursor(), {'config': CursorFallConfig(maximum_seconds=.15)}, 'timeout'),
        ):
            with self.subTest(status=status):
                result = self.run_fake(api, **kwargs)
                self.assertEqual(result['status'], status)
                self.assertTrue(api.removed and api.restored)
                self.assertLess(api.now, .4)

    def test_async_system_cursor_position_is_not_mistaken_for_control_loss(self):
        class DelayedCursor(FakeCursor):
            pending = None

            def send_move(self, point, virtual, tag):
                self.cursor()  # 系统已完成的上一条移动不被新请求覆盖
                old = self.point
                super().send_move(point, virtual, tag)
                self.pending = self.now+.02, self.point
                self.point = old

            def cursor(self):
                if self.pending is not None and self.now >= self.pending[0]:
                    self.point, self.pending = self.pending[1], None
                return self.point

        api = DelayedCursor()
        result = self.run_fake(api)
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['hook_removed'])
        self.assertEqual(api.point.y, 1039)

    def test_pressed_input_does_not_install_hook(self):
        api = FakeCursor(escape_at=0.)
        result = self.run_fake(api)
        self.assertFalse(result['hook_installed'])
        self.assertTrue(api.restored)
        self.assertFalse(api.removed)

    def held_cursor(self, *, swapped=False, release_at=None, other_at=None):
        api = FakeCursor()
        primary = 2 if swapped else 1
        api.user.GetSystemMetrics = lambda _: swapped
        api.user.GetAsyncKeyState = lambda key: 0x8000 if (
            (key == primary and (release_at is None or api.now < release_at)) or
            (key == 4 and other_at is not None and api.now >= other_at)) else 0
        return api

    def test_strike_accepts_existing_primary_hold_including_swapped_buttons(self):
        for swapped in (False, True):
            api = self.held_cursor(swapped=swapped)
            result = self.run_fake(api, allow_held_primary=True)
            self.assertEqual(result['status'], 'completed')
            self.assertTrue(result['hook_removed'])
            self.assertEqual(api.point.y, 1039)

    def test_strike_release_other_button_parent_cancel_and_prestart_cancel_restore_input(self):
        for kwargs, cancel_at, expected in (
            ({'release_at': .2}, None, 'primary_released'),
            ({'other_at': .2}, None, 'mouse_button_or_wheel'),
            ({}, .2, 'cancelled'),
            ({'release_at': 0}, None, 'primary_released'),
            ({}, 0., 'cancelled'),
        ):
            api = self.held_cursor(**kwargs)
            result = self.run_fake(api, allow_held_primary=True,
                cancelled=lambda: cancel_at is not None and api.now >= cancel_at)
            self.assertEqual(result['status'], expected)
            self.assertTrue(api.restored)
            self.assertEqual(result['hook_installed'], result['hook_removed'])
            self.assertLess(api.now, .3)

    def test_start_at_floor_bounces_once_without_initial_jump(self):
        base = self.path()
        start = Vec2(base.start.x, base.floor)
        path = CursorFallPath(base.screen, base.work, start,
                              CursorFallConfig(downward_speed=0., gravity=10., bounce_height=.1))
        self.assertEqual(path.sample(0), start)
        self.assertEqual(path.landing_seconds, 0.)
        self.assertLess(path.sample(path.bounce_seconds/2).y, path.floor)
        self.assertEqual(path.sample(path.duration).y, path.floor)

    def test_worker_watchdog_terminates_hung_child(self):
        from tools.interaction.cursor_fall_probe import run_worker
        child = Mock()
        child.communicate.side_effect = [subprocess.TimeoutExpired('worker', 4.5), ('', '')]
        with patch('tools.interaction.cursor_fall_probe.subprocess.Popen', return_value=child):
            result = run_worker(CursorFallConfig())
        self.assertEqual(result['status'], 'watchdog_terminated')
        child.kill.assert_called_once()
        self.assertEqual(child.communicate.call_count, 2)


if __name__ == '__main__':
    unittest.main()
