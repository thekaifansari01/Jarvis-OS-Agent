import math

from PyQt5.QtCore import Qt, QPointF, QRect, QRectF, QSize
from PyQt5.QtWidgets import QFrame
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QPixmap, QRegion, QPainterPath
)


class IslandContainer(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rgb = [0, 224, 255]
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self.phase = 0.0
        self.corner_radius = 24.0
        self._static_pixmap = None
        self._static_size = None
        self._static_bucket = None
        self._static_dpr = 1.0
        self._interactive_resizing = False
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def stop_animation(self):
        pass

    def set_interactive_resizing(self, active: bool):
        if self._interactive_resizing != active:
            self._interactive_resizing = active
            if not active:
                self._static_pixmap = None
                self.update()

    def _normalize_tri(self, rgb, tri_colors):
        if tri_colors is not None and len(tri_colors) == 3:
            return tuple(
                tuple(max(0, min(255, int(c))) for c in col)
                for col in tri_colors
            )
        base = tuple(max(0, min(255, int(c))) for c in rgb)
        return (base, base, base)

    def _tri_bucket(self, tri_colors=None):
        src = tri_colors if tri_colors is not None else self.tri_colors
        return tuple(
            tuple((int(c) // 16) * 16 for c in col)
            for col in src
        )

    def _dynamic_region(self):
        w, h = self.width(), self.height()
        if w <= 120 or h <= 120:
            return QRegion(self.rect())
        il, it, ir, ib = self.island_grip_margins()
        inner_exclude = QRect(
            il + 26,
            it + 26,
            max(1, w - (il + ir + 52)),
            max(1, h - (it + ib + 52)),
        )
        region = QRegion(self.rect()) - QRegion(inner_exclude)
        region += QRect(il, it, min(215, w - il - ir), min(180, h - it - ib))
        return region

    def update_visuals(self, rgb, phase, tri_colors=None):
        new_rgb = [max(0, min(255, int(c))) for c in rgb]
        new_tri = self._normalize_tri(new_rgb, tri_colors)
        bucket_changed = (self._tri_bucket(new_tri) != self._static_bucket)
        self.rgb = new_rgb
        self.tri_colors = new_tri
        self.phase = phase

        if bucket_changed or self._static_size != self.size() or self._interactive_resizing:
            self.update()
            return

        self.update(self._dynamic_region())

    @classmethod
    def island_grip_margins(cls):
        return (19, 14, 19, 20)

    def _draw_static_layers(self, painter, size, bucket):
        rect = QRectF(0.0, 0.0, float(size.width()), float(size.height()))
        il, it, ir, ib = self.island_grip_margins()
        island_rect = rect.adjusted(float(il), float(it), -float(ir), -float(ib))
        radius = self.corner_radius
        c0, c1, c2 = bucket

        painter.setPen(Qt.NoPen)
        shadow_layers = (
            (-11.0, -5.0, 11.0, 13.0, 32.0, 5),
            (-8.0, -3.5, 8.0, 10.0, 30.0, 9),
            (-5.5, -2.0, 5.5, 7.5, 28.0, 14),
            (-3.0, -1.0, 3.0, 4.8, 26.0, 21),
            (-1.0, 0.0, 1.0, 2.2, 24.8, 30),
        )
        for dl, dt, dr, db, s_rad, alpha in shadow_layers:
            s_rect = island_rect.adjusted(dl, dt, dr, db)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(s_rect, s_rad, s_rad)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(island_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        bg_grad = QLinearGradient(island_rect.topLeft(), island_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(20, 23, 33, 248))
        bg_grad.setColorAt(0.18, QColor(12, 14, 21, 252))
        bg_grad.setColorAt(0.76, QColor(11, 13, 19, 254))
        bg_grad.setColorAt(1.0, QColor(10, 12, 18, 255))
        painter.setBrush(bg_grad)
        painter.drawRect(island_rect)

        header_h = min(58.0, island_rect.height())
        header_band = QRectF(island_rect.left(), island_rect.top(), island_rect.width(), header_h)
        header_sheen = QLinearGradient(header_band.topLeft(), header_band.bottomLeft())
        header_sheen.setColorAt(0.0, QColor(255, 255, 255, 13))
        header_sheen.setColorAt(0.55, QColor(255, 255, 255, 3))
        header_sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(header_sheen)
        painter.drawRect(header_band)

        orb_center = QPointF(island_rect.left() + 35.0, island_rect.top() + 29.0)
        orb_halo = QRadialGradient(orb_center, min(210.0, max(135.0, island_rect.width() * 0.36)))
        orb_halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 32))
        orb_halo.setColorAt(0.38, QColor(c1[0], c1[1], c1[2], 13))
        orb_halo.setColorAt(0.76, QColor(c2[0], c2[1], c2[2], 3))
        orb_halo.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(orb_halo)
        painter.drawRect(island_rect)

        top_right_bloom = QRadialGradient(
            QPointF(island_rect.right() - 56.0, island_rect.top() + 22.0),
            min(170.0, island_rect.width() * 0.28),
        )
        top_right_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 12))
        top_right_bloom.setColorAt(0.60, QColor(c1[0], c1[1], c1[2], 4))
        top_right_bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(top_right_bloom)
        painter.drawRect(island_rect)

        shine_rect = QRectF(
            island_rect.left() + 22.0,
            island_rect.top() + 0.9,
            max(0.0, island_rect.width() - 44.0),
            1.0,
        )
        shine_grad = QLinearGradient(shine_rect.topLeft(), shine_rect.topRight())
        shine_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        shine_grad.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], 78))
        shine_grad.setColorAt(0.48, QColor(255, 255, 255, 74))
        shine_grad.setColorAt(0.86, QColor(c2[0], c2[1], c2[2], 42))
        shine_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(shine_grad)
        painter.drawRect(shine_rect)

        painter.restore()

    def _ensure_static(self):
        current_size = self.size()
        if current_size.width() <= 0 or current_size.height() <= 0:
            return False
        current_bucket = self._tri_bucket()
        dpr = self.devicePixelRatioF()
        if (
            self._static_pixmap is not None
            and self._static_size == current_size
            and self._static_bucket == current_bucket
            and self._static_dpr == dpr
        ):
            return True
        self._static_pixmap = self._render_static(current_size, current_bucket, dpr)
        self._static_size = current_size
        self._static_bucket = current_bucket
        self._static_dpr = dpr
        return True

    def _render_static(self, size, bucket, dpr):
        px_w = max(1, int(round(size.width() * dpr)))
        px_h = max(1, int(round(size.height() * dpr)))
        pixmap = QPixmap(px_w, px_h)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        self._draw_static_layers(painter, size, bucket)
        painter.end()
        return pixmap

    def paintEvent(self, event):
        current_size = self.size()
        if current_size.width() <= 0 or current_size.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRegion(event.region())

        if self._interactive_resizing:
            self._draw_static_layers(painter, current_size, self._tri_bucket())
        else:
            if not self._ensure_static():
                painter.end()
                return
            painter.drawPixmap(0, 0, self._static_pixmap)

        rect = QRectF(self.rect())
        il, it, ir, ib = self.island_grip_margins()
        island_rect = rect.adjusted(float(il), float(it), -float(ir), -float(ib))
        radius = self.corner_radius
        c0, c1, c2 = self.tri_colors
        breathe = 0.5 + 0.5 * math.sin(self.phase * 1.4)

        if not self._interactive_resizing:
            clip_path = QPainterPath()
            clip_path.addRoundedRect(island_rect, radius, radius)
            painter.save()
            painter.setClipPath(clip_path, Qt.IntersectClip)
            painter.setPen(Qt.NoPen)

            orb_center = QPointF(island_rect.left() + 35.0, island_rect.top() + 29.0)
            orb_pulse = QRadialGradient(orb_center, 105.0)
            orb_pulse.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(16 + 16 * breathe)))
            orb_pulse.setColorAt(0.48, QColor(c1[0], c1[1], c1[2], int(6 + 5 * breathe)))
            orb_pulse.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(orb_pulse)
            painter.drawRect(QRectF(island_rect.left(), island_rect.top(), 210.0, 175.0))
            painter.restore()

        cx = island_rect.center().x()
        cy = island_rect.center().y()
        span = max(island_rect.width(), island_rect.height()) * 0.65
        dx = math.cos(self.phase) * span
        dy = math.sin(self.phase) * span

        border_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        border_grad.setColorAt(0.0, QColor(255, 255, 255, 86))
        border_grad.setColorAt(0.22, QColor(c0[0], c0[1], c0[2], 118))
        border_grad.setColorAt(0.52, QColor(255, 255, 255, 24))
        border_grad.setColorAt(0.78, QColor(c2[0], c2[1], c2[2], 92))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 34))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_grad, 1.05))
        painter.drawRoundedRect(
            island_rect.adjusted(0.55, 0.55, -0.55, -0.55), radius, radius
        )

        inner_rect = island_rect.adjusted(1.55, 1.55, -1.55, -1.55)
        bevel_grad = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
        bevel_grad.setColorAt(0.0, QColor(255, 255, 255, 22))
        bevel_grad.setColorAt(0.30, QColor(255, 255, 255, 6))
        bevel_grad.setColorAt(1.0, QColor(0, 0, 0, 26))
        painter.setPen(QPen(bevel_grad, 0.75))
        painter.drawRoundedRect(inner_rect, radius - 1.55, radius - 1.55)
        painter.end()