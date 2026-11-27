"""击落演出的独立像素画布，保留渐变透明度，不进入身体或命中缓存"""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPolygonF, QRadialGradient

from .damage import point_bounds
from .raster import local_canvas


# FlatLight 的径向透明度曲线 (1-r²)^3.5，预计算采样避免逐像素 Python 循环
LIGHT_STOPS = tuple((i/32, (1-(i/32)**2)**3.5) for i in range(33))


class CursorStrikeRenderer:
    def __init__(self):
        self.key = self.image = self.target = None

    def draw(self, painter, state, alpha=1., density=1.):
        if not state.visible:
            self.key = self.image = self.target = None
            return
        key = (state, state.revision, alpha, density)
        if key != self.key:
            bounds = point_bounds(state.bounds_points(), 2.)
            image, target = local_canvas(bounds, density)
            raster = QPainter(image)
            try:
                raster.scale(density, density)
                raster.translate(-target.x(), -target.y())
                raster.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                raster.setPen(Qt.PenStyle.NoPen)
                if state.charge > 0 or state.previous_charge > 0:
                    center, radius, opacity = state.charge_sample(alpha)
                    gradient = QRadialGradient(QPointF(center.x, center.y), radius)
                    gradient.setStops([(distance, QColor(255, 255, 255, round(255*strength*opacity)))
                                       for distance, strength in LIGHT_STOPS])
                    raster.setBrush(gradient)
                    raster.drawEllipse(QPointF(center.x, center.y), radius, radius)
                raster.setBrush(QColor('white'))
                for vertices in state.spark_triangles(alpha):
                    raster.drawPolygon(QPolygonF([QPointF(p.x, p.y) for p in vertices]))
            finally:
                raster.end()
            self.key, self.image, self.target = key, image, target
        painter.save()
        try:
            # 与身体共用逻辑网格密度，放大及调试放大镜均只做最近邻采样
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawImage(self.target, self.image)
        finally:
            painter.restore()
