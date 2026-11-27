"""Win32 短期光标接管，仅在独立工作进程显式 run 时安装鼠标钩子"""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import asdict
import secrets
import sys
from time import perf_counter

from .cursor_fall import CursorFallConfig, CursorFallPath, CursorMoveFilter, absolute_mouse_position
from .windows import MonitorInfo, bounds
from ..shared.geometry import Bounds, Vec2


class MouseInput(C.Structure):
    _fields_ = [('dx', W.LONG), ('dy', W.LONG), ('mouseData', W.DWORD),
                ('dwFlags', W.DWORD), ('time', W.DWORD), ('dwExtraInfo', W.WPARAM)]


class KeyInput(C.Structure):
    _fields_ = [('wVk', W.WORD), ('wScan', W.WORD), ('dwFlags', W.DWORD),
                ('time', W.DWORD), ('dwExtraInfo', W.WPARAM)]


class HardwareInput(C.Structure):
    _fields_ = [('uMsg', W.DWORD), ('wParamL', W.WORD), ('wParamH', W.WORD)]


class InputData(C.Union):
    _fields_ = [('mi', MouseInput), ('ki', KeyInput), ('hi', HardwareInput)]


class Input(C.Structure):
    _fields_ = [('type', W.DWORD), ('data', InputData)]


class MouseHookData(C.Structure):
    _fields_ = [('pt', W.POINT), ('mouseData', W.DWORD), ('flags', W.DWORD),
                ('time', W.DWORD), ('dwExtraInfo', W.WPARAM)]


class WindowsCursor:
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('Real cursor fall is available only on Windows')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        self.HookProc = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
        signatures = {
            'GetCursorPos': ((C.POINTER(W.POINT),), W.BOOL),
            'GetAsyncKeyState': ((C.c_int,), W.SHORT),
            'GetSystemMetrics': ((C.c_int,), C.c_int),
            'MonitorFromPoint': ((W.POINT, W.DWORD), W.HANDLE),
            'GetMonitorInfoW': ((W.HANDLE, C.POINTER(MonitorInfo)), W.BOOL),
            'SetThreadDpiAwarenessContext': ((C.c_void_p,), C.c_void_p),
            'SetWindowsHookExW': ((C.c_int, self.HookProc, W.HINSTANCE, W.DWORD), W.HANDLE),
            'CallNextHookEx': ((W.HANDLE, C.c_int, W.WPARAM, W.LPARAM), C.c_ssize_t),
            'UnhookWindowsHookEx': ((W.HANDLE,), W.BOOL),
            'SendInput': ((W.UINT, C.POINTER(Input), C.c_int), W.UINT),
            'PeekMessageW': ((C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT), W.BOOL),
            'TranslateMessage': ((C.POINTER(W.MSG),), W.BOOL),
            'DispatchMessageW': ((C.POINTER(W.MSG),), C.c_ssize_t),
            'MsgWaitForMultipleObjectsEx': ((W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.DWORD), W.DWORD),
            'GetThreadDesktop': ((W.DWORD,), W.HANDLE),
            'GetUserObjectInformationW': ((W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)), W.BOOL),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.user, name)
            fn.argtypes, fn.restype = args, result
        self.kernel.GetModuleHandleW.argtypes = (W.LPCWSTR,)
        self.kernel.GetModuleHandleW.restype = W.HMODULE
        self.kernel.GetCurrentThreadId.argtypes = ()
        self.kernel.GetCurrentThreadId.restype = W.DWORD

    def cursor(self):
        point = W.POINT()
        if not self.user.GetCursorPos(C.byref(point)):
            raise C.WinError(C.get_last_error())
        return Vec2(point.x, point.y)

    def escape(self):
        return bool(self.user.GetAsyncKeyState(0x1B) & 0x8000)

    def buttons_down(self):
        return any(self.user.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 5, 6))

    def primary_button(self):
        return 2 if self.user.GetSystemMetrics(23) else 1  # SM_SWAPBUTTON

    def interruption(self, held_primary=None, cancelled=None):
        if cancelled is not None and cancelled():
            return 'cancelled'
        if self.escape():
            return 'escape'
        if held_primary is None:
            return 'mouse_button_or_wheel' if self.buttons_down() else None
        if not self.user.GetAsyncKeyState(held_primary) & 0x8000:
            return 'primary_released'
        if any(self.user.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 5, 6) if k != held_primary):
            return 'mouse_button_or_wheel'
        return None

    def input_desktop(self):
        desktop = self.user.GetThreadDesktop(self.kernel.GetCurrentThreadId())
        active, needed = W.BOOL(), W.DWORD()
        return bool(desktop and self.user.GetUserObjectInformationW(
            desktop, 6, C.byref(active), C.sizeof(active), C.byref(needed)) and active.value)

    def geometry(self, point):
        monitor = self.user.MonitorFromPoint(W.POINT(round(point.x), round(point.y)), 2)
        info = MonitorInfo()
        info.size = C.sizeof(info)
        if not monitor or not self.user.GetMonitorInfoW(monitor, C.byref(info)):
            raise C.WinError(C.get_last_error())
        x, y, width, height = (self.user.GetSystemMetrics(n) for n in (76, 77, 78, 79))
        return bounds(info.screen), bounds(info.work), Bounds(x, y, x+width, y+height)

    def send_move(self, point, virtual, tag):
        x, y = absolute_mouse_position(point, virtual)
        event = Input(type=0, data=InputData(mi=MouseInput(
            x, y, 0, 0x0001 | 0x8000 | 0x4000 | 0x2000, 0, tag)))
        if self.user.SendInput(1, C.byref(event), C.sizeof(event)) != 1:
            raise OSError(f'SendInput failed: {C.get_last_error()}')

    def pump(self):
        msg = W.MSG()
        # 防止消息持续涌入时饥饿，超时与取消检查仍有机会执行
        for _ in range(64):
            if not self.user.PeekMessageW(C.byref(msg), None, 0, 0, 1):
                break
            if msg.message == 0x0012:  # WM_QUIT
                return False
            self.user.TranslateMessage(C.byref(msg))
            self.user.DispatchMessageW(C.byref(msg))
        return True

    def wait(self):
        self.user.MsgWaitForMultipleObjectsEx(0, None, 8, 0x04FF, 0x0004)

    def observe_move(self, target, policy=None, interrupted=None):
        # SendInput 入队成功不等于 GetCursorPos 已更新，允许系统短暂完成本次移动
        expected = Vec2(round(target.x), round(target.y))
        deadline = perf_counter()+.05
        while True:
            self.pump()
            actual = self.cursor()
            if (actual-expected).length() <= 1 or perf_counter() >= deadline:
                return actual
            if policy is not None:
                reason = (interrupted or self.interruption)()
                if reason:
                    policy.stop(reason)
                elif perf_counter() >= policy.deadline:
                    policy.stop('timeout')
                if not policy.active:
                    return actual
            self.wait()

    def run(self, config=CursorFallConfig(), *, verify_input=False, cancel_after=None,
            allow_held_primary=False, cancelled=None):
        """安装、推进、finally 解除；外层仍以独立进程提供硬超时"""
        if cancel_after is not None and not 0 <= cancel_after <= config.maximum_seconds:
            raise ValueError('cancel_after must be within the takeover duration')
        old_dpi = self.user.SetThreadDpiAwarenessContext(C.c_void_p(-4))
        if not old_dpi:
            raise OSError('Cannot enter physical-pixel DPI context')
        report = {'status': 'not_started', 'hook_installed': False, 'hook_removed': False,
                  'samples': [], 'blocked_moves': 0, 'own_moves': 0}
        hook = None
        policy = None
        callback = None
        try:
            held_primary = self.primary_button() if allow_held_primary else None
            interrupted = lambda: self.interruption(held_primary, cancelled)
            reason = interrupted()
            if reason:
                report['status'] = reason if allow_held_primary or reason == 'cancelled' else 'input_already_pressed'
                return report
            if not self.input_desktop():
                report['status'] = 'inactive_desktop'
                return report
            start = self.cursor()
            screen, work, virtual = self.geometry(start)
            path = CursorFallPath(screen, work, start, config)
            began = perf_counter()
            policy = CursorMoveFilter(secrets.randbits(31) | 1, began+config.maximum_seconds)
            report.update(start=asdict(start), screen=asdict(screen), work_area=asdict(work),
                          landing_seconds=path.landing_seconds, bounce_height=path.bounce_height,
                          bounce_seconds=path.bounce_seconds, settled_seconds=path.settled_seconds,
                          duration=path.duration,
                          config=asdict(config))

            def on_mouse(code, message, data):
                try:
                    tag = C.cast(data, C.POINTER(MouseHookData)).contents.dwExtraInfo if code >= 0 else 0
                    if policy.suppress(code, message, tag, perf_counter()):
                        return 1
                except Exception:
                    policy.stop('callback_error')
                return self.user.CallNextHookEx(None, code, message, data)

            callback = self.HookProc(on_mouse)  # 保持回调对象存活直至卸载
            hook = self.user.SetWindowsHookExW(14, callback, self.kernel.GetModuleHandleW(None), 0)
            if not hook:
                raise C.WinError(C.get_last_error())
            report['hook_installed'] = True
            # 验证使用无自身标记的模拟移动，不注入按钮或键盘事件
            if verify_input:
                before = self.cursor()
                self.send_move(Vec2(work.left+work.right-before.x-1, before.y), virtual, 0)
                self.pump()
                report['foreign_move_blocked'] = self.cursor() == before and policy.blocked_moves > 0
                if not report['foreign_move_blocked']:
                    raise OSError('Move suppression verification failed')
            next_frame = next_geometry = 0.
            while policy.active:
                if not self.pump():
                    policy.stop('quit')
                    break
                elapsed = perf_counter()-began
                reason = interrupted()
                if reason:
                    policy.stop(reason)
                elif cancel_after is not None and elapsed >= cancel_after:
                    policy.stop('cancelled')
                elif elapsed >= config.maximum_seconds:
                    policy.stop('timeout')
                elif elapsed >= path.duration and policy.active:
                    # 即使落地停留设为 0，最后一帧也落在第二次触地位置
                    target = path.sample(path.duration)
                    self.send_move(target, virtual, policy.tag)
                    actual = self.observe_move(target, policy, interrupted)
                    policy.stop('completed' if (actual-target).length() <= 2 else 'cursor_diverged')
                if not policy.active:
                    break
                if elapsed >= next_geometry:
                    if not self.input_desktop() or self.geometry(start) != (screen, work, virtual):
                        policy.stop('desktop_changed')
                        break
                    next_geometry = elapsed+.1
                if elapsed >= next_frame:
                    target = path.sample(elapsed)
                    self.send_move(target, virtual, policy.tag)
                    actual = self.observe_move(target, policy, interrupted)
                    report['samples'].append({'seconds': round(elapsed, 4),
                                              'target': asdict(target), 'actual': asdict(actual)})
                    if (actual-Vec2(round(target.x), round(target.y))).length() > 2:
                        policy.stop('cursor_diverged')
                        break
                    next_frame = elapsed+1/60  # 跳过错过的帧，不追赶或补算
                self.wait()
            report['status'] = policy.reason
            report['elapsed_seconds'] = perf_counter()-began
        except (OSError, ValueError) as exc:
            report.update(status='error', error=str(exc))
        finally:
            if policy is not None:
                policy.stop('cleanup')
                report.update(blocked_moves=policy.blocked_moves, own_moves=policy.own_moves)
            if hook:
                report['hook_removed'] = bool(self.user.UnhookWindowsHookEx(hook))
            # 恢复后的可选探针只移动 2 px 再返回落点，完全不点击
            if (verify_input and report['status'] == 'completed' and report['hook_removed']
                    and self.input_desktop() and not self.buttons_down() and not self.escape()):
                try:
                    landed = self.cursor()
                    offset = 2 if landed.x+2 < work.right else -2
                    target = landed+Vec2(offset, 0)
                    self.send_move(target, virtual, 0)
                    report['restored_move_passed'] = self.observe_move(target) == target
                    self.send_move(landed, virtual, 0)
                    self.pump()
                except OSError as exc:
                    report['restore_probe_error'] = str(exc)
            self.user.SetThreadDpiAwarenessContext(old_dpi)
        return report
