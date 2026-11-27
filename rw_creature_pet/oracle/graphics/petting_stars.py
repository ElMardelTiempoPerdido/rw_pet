"""独立的小画布绘制星星，不使身体、命中或衣袍几何缓存失效"""
from math import floor

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter

from ...shared.hologram_noise import TILE_SIZE, STRENGTH_STEPS, noise_masks
from ...shared.pixel_sparks import PIXEL_COLOR, PIXEL_OPACITY, SPARK_FRAMES


class PettingStarsRenderer:
    def __init__(self):
        self.key = self.image = self.target = None

    def draw(self, painter, state, alpha):
        if not state.visible:
            return
        key = (state, state.revision, alpha)
        if key != self.key:
            center = state.previous_center.lerp(state.center, alpha)
            half = int(state.HALF_SIZE)+2
            if self.image is None:
                self.image = QImage(half*2, half*2, QImage.Format.Format_ARGB32_Premultiplied)
            self.image.fill(0)
            self.target = QRectF(floor(center.x)-half, floor(center.y)-half, half*2, half*2)
            raster = QPainter(self.image)
            try:
                raster.translate(-self.target.x(), -self.target.y())
                color = QColor(PIXEL_COLOR)
                for position, frame, opacity in state.samples(alpha):
                    color.setAlphaF(PIXEL_OPACITY*opacity)
                    x, y = round(position.x), round(position.y)
                    for dx, dy in SPARK_FRAMES[frame]:
                        raster.fillRect(QRectF(x+dx, y+dy, 1., 1.), color)
                # 与 Friend 光线相同的世界坐标斑驳和扫描线，仅遮罩星星自己的小图
                x = state.noise_offset[0] % TILE_SIZE
                y = (state.noise_offset[1]+state.tick*2) % TILE_SIZE
                phase = (state.tick//2-y) % 3
                strength = state.strength_at(alpha)*state.signal_strength(alpha)
                level = min(STRENGTH_STEPS, max(0, round(strength*STRENGTH_STEPS)))
                raster.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                raster.setBrushOrigin(QPointF(-x, -y))
                raster.fillRect(self.target, QBrush(noise_masks()[level][phase]))
            finally:
                raster.end()
            self.key = key
        painter.save()
        try:
            # 始终按 1 逻辑像素画，再随窗口倍率最近邻缩放
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawImage(self.target, self.image)
        finally:
            painter.restore()
