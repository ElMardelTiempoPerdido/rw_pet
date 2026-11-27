"""镜片的局部全息遮罩，复用小图块，不对整张桌面或监视者身体做后处理"""
from ...shared.hologram_noise import TILE_SIZE, STRENGTH_STEPS, noise_masks
from math import ceil, floor, hypot

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen


class LensHologramRenderer:
    def __init__(self):
        self.image = None

    def draw(self, painter, lines, color, strength, tick, offset, *, density=None):
        if not lines or strength <= 0:
            return
        if density is None:
            transform = painter.deviceTransform()
            density = max(hypot(transform.m11(), transform.m12()), hypot(transform.m21(), transform.m22()))
        points = [point for a, b, _ in lines for point in (a, b)]
        left = floor((min(p.x for p in points)-1)*density)
        top = floor((min(p.y for p in points)-1)*density)
        right = ceil((max(p.x for p in points)+1)*density)
        bottom = ceil((max(p.y for p in points)+1)*density)
        width, height = right-left, bottom-top
        if self.image is None or self.image.width() != width or self.image.height() != height:
            self.image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        self.image.fill(0)
        bounds = QRectF(left/density, top/density, width/density, height/density)
        raster = QPainter(self.image)
        try:
            raster.scale(density, density)
            raster.translate(-bounds.left(), -bounds.top())
            tint = QColor(color)
            for a, b, opacity in lines:
                tint.setAlphaF(opacity)
                raster.setPen(QPen(tint, 1., Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                raster.drawLine(QPointF(a.x, a.y), QPointF(b.x, b.y))

            # 噪声和水平扫描线按世界坐标取样，不跟随局部包围盒或头部转向
            x, y = offset[0] % TILE_SIZE, (offset[1]+tick*2) % TILE_SIZE
            phase = (tick//2-y) % 3
            level = min(STRENGTH_STEPS, max(0, round(strength*STRENGTH_STEPS)))
            raster.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            raster.setBrushOrigin(QPointF(-x, -y))
            raster.fillRect(bounds, QBrush(noise_masks()[level][phase]))
        finally:
            raster.end()
        painter.drawImage(bounds, self.image)
