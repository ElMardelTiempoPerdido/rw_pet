"""无 Qt 的短期输入工作进程，父进程断开管道即取消，不注入按键"""
import json
import os
import sys
from threading import Event, Thread
from time import monotonic

from .cursor_fall import CursorFallConfig
from .windows_cursor_fall import WindowsCursor


def restore_worker_streams():
    """PyInstaller windowed / pythonw 可能置空标准流，重新包装父进程提供的管道"""
    if sys.platform != 'win32' or (sys.stdin is not None and sys.stdout is not None):
        return
    import ctypes as C
    from ctypes import wintypes as W
    import msvcrt
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.GetStdHandle.argtypes, kernel.GetStdHandle.restype = (W.DWORD,), W.HANDLE
    kernel.GetCurrentProcess.restype = W.HANDLE
    kernel.DuplicateHandle.argtypes = (W.HANDLE, W.HANDLE, W.HANDLE, C.POINTER(W.HANDLE),
                                      W.DWORD, W.BOOL, W.DWORD)
    kernel.DuplicateHandle.restype = W.BOOL
    process = kernel.GetCurrentProcess()
    for name, number, mode, flags in (('stdin', -10, 'r', os.O_RDONLY), ('stdout', -11, 'w', os.O_WRONLY)):
        if getattr(sys, name) is not None:
            continue
        handle, duplicate = kernel.GetStdHandle(number), W.HANDLE()
        if not handle or handle == C.c_void_p(-1).value:
            raise OSError('Cursor worker requires redirected standard streams')
        if not kernel.DuplicateHandle(process, handle, process, C.byref(duplicate), 0, False, 2):
            raise C.WinError(C.get_last_error())
        fd = msvcrt.open_osfhandle(duplicate.value, flags | os.O_BINARY)
        setattr(sys, name, os.fdopen(fd, mode, encoding='utf-8'))


def main():
    restore_worker_streams()
    cancelled = Event()

    def watch_parent():
        # 后续输入或 EOF 都表示取消；父进程退出也会关闭此管道
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            cancelled.set()

    try:
        request = json.loads(sys.stdin.readline())
        config = CursorFallConfig(**request['config'])
        deadline = float(request['start_deadline'])
        if not monotonic() < deadline:
            report = {'status': 'start_expired'}
        else:
            Thread(target=watch_parent, daemon=True).start()
            cursor = WindowsCursor()
            report = ({'status': 'start_expired'} if monotonic() >= deadline else
                      cursor.run(config, allow_held_primary=True,
                          cancelled=lambda: cancelled.is_set() or monotonic() >= deadline+config.maximum_seconds))
        # 不通过管道输出逐帧轨迹，避免管道写满反过来阻塞退出
        report.pop('samples', None)
    except Exception as exc:
        report = {'status': 'error', 'error': str(exc)}
    print(json.dumps(report), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
