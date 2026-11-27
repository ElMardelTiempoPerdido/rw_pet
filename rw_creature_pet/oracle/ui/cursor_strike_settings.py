"""击落鼠标独立参数，与拖动动作风格分开保存"""
from .behavior_fields import number_row

PREFIX = 'oracle.cursor_strike.'


def build_cursor_strike_settings(dialog, form, config):
    left, right = dialog.two_columns(form)
    dialog.check(left, '开启击落鼠标事件', PREFIX+'enabled', config.enabled)
    dialog.spin(right, '拖动持续时间', PREFIX+'hold_seconds', config.hold_seconds,
                0, 300, decimals=1, suffix=' 秒')
    dialog.controls[PREFIX+'hold_seconds'].setToolTip('持续拖动达到此时间后，人偶可能会击落鼠标')
    number_row(dialog, form, config, PREFIX, (
        ('interval_seconds', '击落鼠标抽取间隔', .1, 300, 1, ' 秒'),
        ('probability', '击落鼠标概率', 0, 100, 1, ' %')))
    dialog.controls[PREFIX+'enabled'].toggled.connect(dialog.sync_dependencies)


def sync_cursor_strike_settings(dialog, character):
    toggle = dialog.controls[PREFIX+'enabled']
    toggle.setEnabled(character.has_hands)
    for name in ('hold_seconds', 'interval_seconds', 'probability'):
        dialog.controls[PREFIX+name].setEnabled(character.has_hands and toggle.isChecked())
