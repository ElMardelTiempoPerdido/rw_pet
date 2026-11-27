"""局部输入窗口。显示窗口仍完全穿透，只有目标 alpha 轮廓拦截输入。"""
import sys

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from ..shared.geometry import Vec2


def left_button_down():
    """查询当前逻辑左键；Windows 不依赖可能遗漏松键事件的 Qt 缓存。"""
    if sys.platform == 'win32' and QGuiApplication.platformName() == 'windows':
        import ctypes
        user32 = ctypes.windll.user32
        # GetAsyncKeyState 返回物理按键，尊重系统交换左右键的设置。
        button = 0x02 if user32.GetSystemMetrics(23) else 0x01  # SM_SWAPBUTTON
        return bool(user32.GetAsyncKeyState(button) & 0x8000)
    return bool(QGuiApplication.mouseButtons() & Qt.MouseButton.LeftButton)


def mouse_button_down():
    """无按键的悬浮互动使用全局按键状态，不把拖动其他窗口误判为抚摸"""
    if sys.platform == 'win32' and QGuiApplication.platformName() == 'windows':
        import ctypes
        return any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 5, 6))
    return bool(QGuiApplication.mouseButtons())


class DragInputWindow(QWidget):
    drag_stopped = Signal()

    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle('桌宠 - 人偶拖拽输入')
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.adapter = self.hit = self.viewport = None
        self._captured = False
        self._detached = False
        self._shape_key = None
        self._release_watch = QTimer(self)
        self._release_watch.setInterval(150)
        self._release_watch.timeout.connect(self.check_buttons)

    def sync(self, adapter, hit, viewport):
        if self.adapter is not adapter:
            self.cancel()
        self.adapter, self.hit, self.viewport = adapter, hit, viewport
        if self._detached:
            return  # 保留原输入窗口，直到本次按键结束，不随已松开的人偶移动
        key = (hit, viewport)
        if key == self._shape_key:
            if not self.isVisible():
                self.show()
            return
        region = hit.region(viewport.scale, Vec2(viewport.x, viewport.y))
        bounds = region.boundingRect()
        if bounds.isEmpty():
            self.suspend()
            return
        self.setGeometry(bounds)
        self.setMask(region.translated(-bounds.x(), -bounds.y()))
        self._shape_key = key
        if not self.isVisible():
            self.show()

    def cancel(self):
        if self.adapter is not None:
            self.adapter.release(cancel=True)
        self.finish_capture()

    def finish_capture(self):
        self._release_watch.stop()
        self._detached = False
        if self._captured:
            self._captured = False
            self.releaseMouse()
            self.drag_stopped.emit()
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def detach_drag(self):
        """结束人偶抓取，但保留本次按键捕获，防止下落误拖其他窗口"""
        if not self._captured or self.adapter is None or not self.adapter.active:
            return False
        self.adapter.release()
        self._detached = True
        self.setCursor(Qt.CursorShape.ArrowCursor)
        return True

    def check_buttons(self):
        # 只恢复已有抓取；绝不因轮询到按键按下而开始抓取。
        if self._captured and not left_button_down():
            if self._detached:
                self.finish_capture()
            else:
                self.cancel()

    def suspend(self):
        self.cancel()
        self.hide()

    def world_point(self, event):
        p = event.globalPosition()
        return self.viewport.to_world(Vec2(p.x(), p.y()))

    def mousePressEvent(self, event):
        if self._detached:
            event.accept()
            return
        if (event.button() == Qt.MouseButton.LeftButton and self.adapter is not None
                and self.adapter.press(self.world_point(event), self.hit.contains)):
            self._captured = True
            self.grabMouse()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._captured:
                self._release_watch.start()
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if self._captured and self.adapter is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                if not self._detached:
                    self.adapter.move(self.world_point(event))
            else:
                if self._detached:
                    self.finish_capture()
                else:
                    self.cancel()
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._captured:
            if not self._detached:
                self.adapter.move(self.world_point(event))
                self.adapter.release()
            self.finish_capture()
            event.accept()

    def event(self, event):
        if (event.type() == QEvent.Type.UngrabMouse and getattr(self, '_captured', False)):
            self.cancel()
        return super().event(event)

    def paintEvent(self, event):
        # Windows 的逐像素透明窗口只将非零 alpha 像素算作输入表面。
        # 窗口 mask 限定到人偶；1/255 alpha 无可感知的额外轮廓。
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        painter.end()

    def closeEvent(self, event):
        self.cancel()
        super().closeEvent(event)
