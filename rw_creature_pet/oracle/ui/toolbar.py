"""桌宠的即时操作；独立小窗口，不改变透明桌面层的鼠标穿透。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QLayout, QPushButton, QSizePolicy, QWidget
from ...i18n import language_manager, tr


class OracleActionToolbar(QWidget):
    requested = Signal(str)
    closed = Signal()
    ACTIONS = (('drift', '反重力漫游'), ('matrix', '抽取矩阵珍珠'), ('pulse', '光环扩张'),
               ('flash', '光环外圈闪烁'), ('fill', '光环实心化'), ('arcs', '触发电弧'),
               ('overseer', '触发监视者'))

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowTitle('古人调试模拟器')
        layout = QGridLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self.buttons = {}
        for i, (name, label) in enumerate(self.ACTIONS):
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, action=name: self.requested.emit(action))
            layout.addWidget(button, i//3, i % 3)
            self.buttons[name] = button
        self.status = QLabel()
        self.status.setMinimumHeight(self.fontMetrics().height()+2)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status, (len(self.ACTIONS)+2)//3, 0, 1, 3)
        self._state = None
        self._feedback = ''
        self._blocked = ''
        self._hints = {}
        language_manager().changed.connect(self.retranslate)
        self.retranslate()

    def retranslate(self):
        self.setWindowTitle(tr('古人调试模拟器'))
        for name, label in self.ACTIONS:
            self.buttons[name].setText(tr(label))
            self.buttons[name].setToolTip(tr(self._hints.get(name, '')))
        self.status.setText(tr(self._blocked or self._feedback))
        self.status.setToolTip(self.status.text())
        self.adjustSize()

    def sync(self, scene, blocked='', *, overseer_available=True, oracle_visible=True):
        scene = scene if oracle_visible else None
        drag = bool(scene and scene.drag.controlling)
        matrix = bool(scene and scene.pearl_matrix is not None)
        halo = bool(scene and scene.halo_visible)
        arcs = bool(halo and scene.config.halo_arcs_enabled)
        active_arcs = bool(scene and scene.halo_arcs.arcs)
        state = (blocked, drag, matrix, halo, arcs, active_arcs, overseer_available, oracle_visible)
        if state == self._state:
            return
        self._state = state
        for name, button in self.buttons.items():
            reason = blocked
            if not reason and name != 'overseer' and not oracle_visible:
                reason = '已隐藏迭代器人偶'
            if not reason and name in ('drift', 'matrix') and drag:
                reason = '拖动结束后可用'
            if not reason and name == 'matrix' and not matrix:
                reason = '请先在设置-珍珠中启用矩阵珍珠'
            if not reason and name in ('pulse', 'flash', 'fill', 'arcs') and not halo:
                reason = '光环关闭或投影透明度为0'
            if not reason and name == 'arcs':
                reason = ('配置中已关闭电弧' if not arcs else '电弧显示中' if active_arcs else '')
            if not reason and name == 'overseer' and not overseer_available:
                reason = '没有空闲的监视者槽位'
            button.setEnabled(not reason)
            hint = ('手动触发一次' if name == 'overseer' else '跳过等待' if name == 'arcs' else '')
            self._hints[name] = reason or hint
            button.setToolTip(tr(reason or hint))
            button.setCursor(Qt.CursorShape.ForbiddenCursor if reason else Qt.CursorShape.PointingHandCursor)
        self._blocked = blocked
        self.status.setText(tr(blocked or self._feedback))
        self.status.setToolTip(self.status.text())

    def feedback(self, text):
        self._feedback = text
        self.status.setText(tr(self._blocked or text))
        self.status.setToolTip(self.status.text())

    def fit_workarea(self, rect, *, initial=False):
        self.adjustSize()
        frame = self.frameGeometry()
        x, y = (rect.right()-frame.width()-16, rect.bottom()-frame.height()-16) if initial else (frame.x(), frame.y())
        # 给平台窗口边框最终定位留少量余量，尤其是负坐标副屏切到主屏时。
        x = max(rect.left()+8, min(x, rect.right()-frame.width()-7))
        y = max(rect.top()+8, min(y, rect.bottom()-frame.height()-7))
        self.move(x, y)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)
