"""只读生成击落鼠标的动作回放；不发送系统输入，不修改角色配置"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from dataclasses import replace
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

from rw_creature_pet.config import AppConfig
from rw_creature_pet.oracle.config import DragReactionConfig
from rw_creature_pet.oracle.cursor_strike_config import CursorStrikeConfig
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.shared.atlas import Atlas, extract_atlas
from rw_creature_pet.shared.geometry import Vec2


def main():
    app = QApplication.instance() or QApplication([])
    font_id = QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    families = QFontDatabase.applicationFontFamilies(font_id)
    font = QFont(families[0] if families else 'Segoe UI', 10)
    config = AppConfig.load(ROOT/'config.toml')
    options = replace(config.oracle, body_appearance='bell', hide_cords=True, halo_enabled=False,
        pearl_matrix_enabled=False, pearl_orbits_enabled=False, pearl_fixed_count=0,
        drag_reactions=DragReactionConfig(enabled=False),
        cursor_strike=CursorStrikeConfig(True, 1., 10., 1.))
    scene = OracleScene(options)
    renderer = OracleRenderer(Atlas(extract_atlas(config.game_dir)), options.colors)
    for _ in range(160):
        scene.step()
    scene.drag.set_enabled(True)
    scene.drag.press(scene.head.position, lambda _: True)
    pointer = scene.head.position+Vec2(180, 50)
    scene.drag.move(pointer)
    frames, cards = [], {}
    directory = ROOT/'artifacts/cursor-strike'
    directory.mkdir(parents=True, exist_ok=True)
    for tick in range(160):
        scene.step()
        if tick % 2:
            continue
        state = scene.cursor_strike
        frame = QImage(840, 380, QImage.Format.Format_RGBA8888)
        frame.fill(QColor('#24313b'))
        painter = QPainter(frame)
        painter.setFont(font)
        center = scene.body.chunks[0].position.lerp(pointer, .5)
        for column, scale in enumerate((1., 3.)):
            painter.save()
            painter.setClipRect(column*420, 36, 420, 320)
            painter.translate(column*420+210, 175)
            painter.scale(scale, scale)
            painter.translate(-center.x, -center.y)
            renderer.draw(painter, scene, cords=False)
            # 只画一个空心小十字表示真实光标位置，便于分辨蓄光和命中中心
            painter.setPen(QPen(QColor('#f1d56b'), .7))
            for a, b in ((Vec2(-4, 0), Vec2(4, 0)), (Vec2(0, -4), Vec2(0, 4))):
                painter.drawLine(QPointF(pointer.x+a.x, pointer.y+a.y), QPointF(pointer.x+b.x, pointer.y+b.y))
            painter.restore()
            painter.setPen(QColor('#f4f6f8'))
            painter.drawText(column*420+16, 24, f'{scale:g}x / {state.state} / {tick/40:.2f}s')
        painter.drawText(16, 372, 'Visual-only replay - no cursor control')
        painter.end()
        image = Image.frombytes('RGBA', (840, 380), bytes(frame.constBits())).convert('RGB')
        frames.append(image)
        if tick in (50, 76, 96, 106):
            cards[tick] = image
    frames[0].save(directory/'replay.gif', save_all=True, append_images=frames[1:], duration=50, loop=0)
    sheet = Image.new('RGB', (840, 380*len(cards)), '#24313b')
    for row, image in enumerate(cards.values()):
        sheet.paste(image, (0, row*380))
    sheet.save(directory/'stages.png')
    print(directory/'stages.png')
    print(directory/'replay.gif')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
