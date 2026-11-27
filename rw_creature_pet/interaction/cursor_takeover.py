"""短期光标工作进程的非阻塞生命周期；空闲时不启动进程或轮询"""
from dataclasses import asdict
import json
import logging
from pathlib import Path
import subprocess
import sys
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication


def worker_command():
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--cursor-fall-worker']
    return [sys.executable, '-X', 'utf8', '-m', 'rw_creature_pet.interaction.cursor_fall_worker']


class CursorTakeover(QObject):
    finished = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.deadline = 0.
        self.cancelling = False
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)
        app = QGuiApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    @property
    def available(self):
        return sys.platform == 'win32' and QGuiApplication.platformName() == 'windows'

    def start(self, config):
        if not self.available or self.process is not None:
            return False
        self.cancelling = False
        now = monotonic()
        try:
            self.process = subprocess.Popen(worker_command(),
                cwd=Path(__file__).resolve().parents[2],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW)
            self.process.stdin.write(json.dumps({'config': asdict(config), 'start_deadline': now+1.5})+'\n')
            self.process.stdin.flush()
        except OSError:
            logging.getLogger(__name__).exception('Cannot start cursor takeover')
            self.close()
            return False
        self.deadline = now+1.5+config.maximum_seconds
        self.timer.start()
        return True

    def cancel(self):
        if self.process is None or self.cancelling:
            return
        self.cancelling = True
        self.deadline = min(self.deadline, monotonic()+.25)
        # 不等待子进程，EOF 会唤醒它的取消监视线程
        if self.process.stdin is not None:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            self.process.stdin = None

    def poll(self):
        process = self.process
        if process is None:
            return
        if process.poll() is not None:
            out, err = process.communicate()
            self.process = None
            self.timer.stop()
            try:
                report = json.loads(out)
            except (ValueError, TypeError):
                report = {'status': 'worker_failed', 'error': err[-1000:]}
            if report.get('error'):
                logging.getLogger(__name__).warning('Cursor takeover: %s', report)
            self.finished.emit(report.get('status', 'unknown'))
        elif monotonic() >= self.deadline:
            # 独立进程退出会自动移除钩子，不依赖 Qt 动画或原生钩子的后续帧
            self.close()
            self.finished.emit('cancelled' if self.cancelling else 'watchdog_terminated')

    def close(self):
        self.timer.stop()
        process, self.process = self.process, None
        if process is None:
            return
        if process.poll() is None:
            process.kill()
        try:
            process.communicate(timeout=.3)
        except subprocess.TimeoutExpired:
            process.kill()
        finally:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
