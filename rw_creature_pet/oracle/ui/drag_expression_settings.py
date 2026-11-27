"""拖动表情参数及各眼型的配置表"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QWidget

from ...i18n import tr
from ..drag_expression_config import EXPRESSION_KINDS, EXPRESSION_OPTIONS
from .inputs import WheelSafeSpinBox

PREFIX = 'oracle.drag_expressions.'
COLUMNS = (('enabled', '启用'), ('weight', '权重'), ('large_only', '仅大幅拖动时出现'))


def build_drag_expression_settings(dialog, form, config):
    dialog.spin(form, '拖动出现表情概率', PREFIX+'probability', config.probability*100,
                0, 100, decimals=1, suffix=' %')
    table = QWidget()
    grid = QGridLayout(table)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(8)
    for column, label in enumerate(('眼睛形态', *(title for _, title in COLUMNS))):
        grid.addWidget(QLabel(label), 0, column)
    for row, (kind, label) in enumerate(EXPRESSION_OPTIONS, 1):
        choice = getattr(config, kind)
        name = QLabel(label)
        name.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(name, row, 0)
        for column, field in ((1, 'enabled'), (3, 'large_only')):
            toggle = QCheckBox()
            toggle.setChecked(getattr(choice, field))
            dialog.controls[PREFIX+kind+'.'+field] = toggle
            grid.addWidget(toggle, row, column)
        weight = WheelSafeSpinBox()
        weight.setRange(0, 1000)
        weight.setValue(choice.weight)
        weight.setKeyboardTracking(False)
        dialog.controls[PREFIX+kind+'.weight'] = weight
        grid.addWidget(weight, row, 2)
        dialog.controls[PREFIX+kind+'.enabled'].toggled.connect(dialog.sync_dependencies)
    grid.setColumnStretch(4, 1)
    form.addRow(table)


def retranslate_drag_expression_settings(dialog):
    for field, title in COLUMNS:
        translated = tr(title)
        for kind, label in EXPRESSION_OPTIONS:
            dialog.controls[f'{PREFIX}{kind}.{field}'].setAccessibleName(f'{label} {translated}')


def sync_drag_expression_settings(dialog, character):
    controls = dialog.controls
    controls[PREFIX+'probability'].setEnabled(character.has_eyes)
    for kind in EXPRESSION_KINDS:
        enabled = controls[PREFIX+kind+'.enabled']
        enabled.setEnabled(character.has_eyes)
        for field in ('weight', 'large_only'):
            controls[PREFIX+kind+'.'+field].setEnabled(character.has_eyes and enabled.isChecked())
