"""Oracle 的可见人偶轮廓；柔性附件、发光、机械臂、线缆、珍珠和光环保持鼠标穿透"""
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainter

from ...interaction.hitmap import PixelHitMap
from ...shared.geometry import Vec2
from ..graphics.damage import cape_bounds, point_bounds
from ..graphics.raster import local_canvas, pixel_density
from ..graphics.outfit_definition import outfit_definition
from ..graphics.outfits import outfit_padding
from ..ear_config import ear_radius


class PuppetHitMap:
    def __init__(self):
        self.key = self.value = None
        self._displayed = self._displayed_context = None
        self._displayed_bounds = QRectF()
        self.needs_displayed = False

    @staticmethod
    def context(renderer, scene, density):
        # 角色、素材和倍率变化必须失效；物理步推进不抹掉仍显示在屏幕上的轮廓
        return (scene.appearance, renderer.colors, renderer.atlas, density,
                outfit_definition(scene.config.active_outfit, scene.config.outfit_settings),
                scene.config.body_appearance, scene.config.active_custom_appearance,
                scene.config.prince_neck_width if scene.config.body_appearance == 'prince' else None)

    def remember_displayed(self, renderer, scene, alpha=1., *, raster_scale=1.):
        """主画面绘制后采样，复用该帧身体几何，供后续摸摸检测与输入窗口共用"""
        value = self.get(renderer, scene, alpha, raster_scale=raster_scale)
        self._displayed = value
        self._displayed_context = self.context(renderer, scene, value.density)
        self._displayed_bounds = QRectF(value.origin.x, value.origin.y,
                                       value.image.width()/value.density, value.image.height()/value.density)
        return value

    def forget_displayed(self):
        # 新画面跳过命中图时，旧图已不再对应屏幕；下次靠近允许按需重新生成
        self._displayed = self._displayed_context = None
        self._displayed_bounds = QRectF()
        self.needs_displayed = False

    def get(self, renderer, scene, alpha=1., *, raster_scale=1.):
        app = scene.appearance
        if app.sleeping:
            alpha = 1.
        density = pixel_density(scene.config.pixel_mode, raster_scale, scene.config.coarse_pixels_4x)
        key = (app, app.revision, scene.eyes.revision, alpha, renderer.colors, renderer.atlas, density,
               outfit_definition(scene.config.active_outfit, scene.config.outfit_settings),
               scene.config.body_appearance, scene.config.active_custom_appearance,
               scene.config.prince_neck_width if scene.config.body_appearance == 'prince' else None)
        if key != self.key:
            bounds = self.bounds(scene, alpha)
            image, rect = local_canvas(bounds, density)
            painter = QPainter(image)
            try:
                # 柔性附件只在最终实体/发光合成时绘制，不进入此人偶轮廓缓存
                painter.scale(density, density)
                painter.translate(-rect.x(), -rect.y())
                renderer.draw_geometry(painter, scene, alpha, cords=False, pearl=False,
                                       halo=False, arm=False, cache_body=True, include_head=False,
                                       include_front_outfit=False, raster_scale=density)
                renderer.draw_scene_head(painter, scene, alpha, pixelated=True, raster_scale=density)
                renderer.draw_front_outfit(painter, scene, alpha, raster_scale=density)
            finally:
                painter.end()
            self.key = key
            self.value = PixelHitMap(image, Vec2(rect.x(), rect.y()), density)
        return self.value

    @staticmethod
    def bounds(scene, alpha):
        app = scene.appearance
        parts = (app.head, *app.hands, *app.knees, *app.feet, *app.cloth)
        if app.prince_robe is not None:
            parts += tuple(app.prince_robe.points)
        extra = outfit_padding(scene.config)
        bounds = point_bounds((p.sample(alpha) for p in parts), 20+extra)
        bounds = bounds.united(cape_bounds(scene))
        bounds = bounds.united(point_bounds((app.head.sample(alpha),),
                                            ear_radius(scene.config.active_custom_appearance)+extra))
        return bounds

    def contains(self, renderer, scene, point, alpha=1., *, raster_scale=1., displayed=False):
        if displayed:
            density = pixel_density(scene.config.pixel_mode, raster_scale, scene.config.coarse_pixels_4x)
            if self._displayed is not None and self._displayed_context == self.context(renderer, scene, density):
                near = point is not None and self._displayed_bounds.contains(QPointF(point.x, point.y))
                self.needs_displayed = near or (point is not None and self.bounds(scene, alpha).contains(
                    QPointF(point.x, point.y)))
                # 按用户实际看到的像素命中，不为 40 Hz 物理提前重建尚未显示的身体
                return near and self._displayed.contains(point)
            self.needs_displayed = point is not None and self.bounds(scene, alpha).contains(QPointF(point.x, point.y))
        # 远离人偶时只检查廉价外框，静止时复用局部像素轮廓
        if point is None or not self.bounds(scene, alpha).contains(QPointF(point.x, point.y)):
            return False
        return self.get(renderer, scene, alpha, raster_scale=raster_scale).contains(point)
