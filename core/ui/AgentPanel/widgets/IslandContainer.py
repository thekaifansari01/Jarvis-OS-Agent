import math
import time

from PyQt5.QtCore import Qt, QPointF, QRect, QRectF, QSize, QTimer
from PyQt5.QtWidgets import QFrame
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QPixmap, QRegion, QPainterPath
)


class IslandContainer(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rgb = [0, 240, 255]
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.phase = 0.0
        self.corner_radius = 24.0
        self._static_pixmap = None
        self._static_size = None
        self._static_bucket = None
        self._static_dpr = 1.0
        self._interactive_resizing = False

        self._anim_phase = 0.0
        self._sheen_cycle = 0.0
        self._was_sheening = False
        self._last_tick = time.perf_counter()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def stop_animation(self):
        if self._anim_timer.isActive():
            self._anim_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._last_tick = time.perf_counter()
        self._sheen_cycle = 0.0
        self._was_sheening = False
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_animation()

    def set_interactive_resizing(self, active: bool):
        if self._interactive_resizing != active:
            self._interactive_resizing = active
            if not active:
                self._static_pixmap = None
                self._last_tick = time.perf_counter()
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

    def _perimeter_region(self):
        w, h = self.width(), self.height()
        if w <= 96 or h <= 96:
            return QRegion(self.rect())
        il, it, ir, ib = self.island_grip_margins()
        inner_exclude = QRect(
            il + 28,
            it + 28,
            max(1, w - (il + ir + 56)),
            max(1, h - (it + ib + 56)),
        )
        region = QRegion(self.rect()) - QRegion(inner_exclude)
        region += QRect(il, it, min(140, w - il), min(82, h - it))
        return region

    def _on_anim_tick(self):
        if self._interactive_resizing or not self.isVisible():
            return
        now = time.perf_counter()
        dt = min(0.06, max(0.001, now - self._last_tick))
        self._last_tick = now
        self._anim_phase = (self._anim_phase + dt * 1.15) % (math.pi * 20.0)
        self._sheen_cycle = (self._sheen_cycle + dt * 0.16) % 1.0

        sheening = self._sheen_cycle < 0.20
        if sheening or self._was_sheening:
            self._was_sheening = sheening
            self.update()
        else:
            self.update(self._perimeter_region())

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

        if not self._anim_timer.isActive():
            self.update(self._perimeter_region())

    @classmethod
    def island_grip_margins(cls):
        return (9, 7, 9, 11)

    def _draw_static_layers(self, painter, size, bucket, fast_mode=False):
        rect = QRectF(0, 0, size.width(), size.height())
        il, it, ir, ib = self.island_grip_margins()
        island_rect = rect.adjusted(float(il), float(it), -float(ir), -float(ib))
        radius = self.corner_radius
        c0, c1, c2 = bucket

        if fast_mode:
            shadow_rect = island_rect.adjusted(2.0, 3.0, -2.0, 5.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 48))
            painter.drawRoundedRect(shadow_rect, radius, radius)
        else:
            for offset, alpha in [(8, 8), (6, 14), (4, 22), (2, 32), (1, 42)]:
                shadow_rect = island_rect.adjusted(1.5, float(offset), -1.5, float(offset + 2.5))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRoundedRect(shadow_rect, radius, radius)

            under_rect = island_rect.adjusted(4.0, 5.0, -4.0, 7.0)
            under_grad = QLinearGradient(under_rect.bottomLeft(), under_rect.bottomRight())
            under_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 14))
            under_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 10))
            under_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 14))
            painter.setBrush(under_grad)
            painter.drawRoundedRect(under_rect, radius, radius)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(island_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)
        painter.setPen(Qt.NoPen)

        bg_grad = QLinearGradient(island_rect.topLeft(), island_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(20, 23, 33, 250))
        bg_grad.setColorAt(0.24, QColor(12, 14, 21, 252))
        bg_grad.setColorAt(0.68, QColor(8, 9, 15, 254))
        bg_grad.setColorAt(1.0, QColor(5, 6, 10, 255))
        painter.setBrush(bg_grad)
        painter.drawRect(island_rect)

        header_h = min(56.0, island_rect.height())
        header_band = QRectF(island_rect.left(), island_rect.top(), island_rect.width(), header_h)
        header_sheen = QLinearGradient(header_band.topLeft(), header_band.bottomLeft())
        header_sheen.setColorAt(0.0, QColor(255, 255, 255, 16))
        header_sheen.setColorAt(0.45, QColor(255, 255, 255, 5))
        header_sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(header_sheen)
        painter.drawRect(header_band)

        orb_center = QPointF(island_rect.left() + 35.0, island_rect.top() + 29.0)
        orb_halo = QRadialGradient(orb_center, min(250.0, max(140.0, island_rect.width() * 0.46)))
        orb_halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 52))
        orb_halo.setColorAt(0.32, QColor(c1[0], c1[1], c1[2], 24))
        orb_halo.setColorAt(0.68, QColor(c2[0], c2[1], c2[2], 8))
        orb_halo.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(orb_halo)
        painter.drawRect(island_rect)

        top_right_bloom = QRadialGradient(
            QPointF(island_rect.right() - 52.0, island_rect.top() + 20.0),
            min(200.0, island_rect.width() * 0.36),
        )
        top_right_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 22))
        top_right_bloom.setColorAt(0.52, QColor(c1[0], c1[1], c1[2], 8))
        top_right_bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(top_right_bloom)
        painter.drawRect(island_rect)

        bottom_bloom = QRadialGradient(
            QPointF(island_rect.right() - 28.0, island_rect.bottom() - 12.0),
            min(220.0, max(110.0, island_rect.width() * 0.38)),
        )
        bottom_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 20))
        bottom_bloom.setColorAt(0.55, QColor(c1[0], c1[1], c1[2], 7))
        bottom_bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(bottom_bloom)
        painter.drawRect(island_rect)

        shine_rect = QRectF(
            island_rect.left() + 20.0,
            island_rect.top() + 1.0,
            max(0.0, island_rect.width() - 40.0),
            1.15,
        )
        shine_grad = QLinearGradient(shine_rect.topLeft(), shine_rect.topRight())
        shine_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        shine_grad.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], 130))
        shine_grad.setColorAt(0.46, QColor(255, 255, 255, 118))
        shine_grad.setColorAt(0.84, QColor(c2[0], c2[1], c2[2], 82))
        shine_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(shine_grad)
        painter.drawRect(shine_rect)

        bottom_glint = QRectF(
            island_rect.left() + 28.0,
            island_rect.bottom() - 1.8,
            max(0.0, island_rect.width() - 56.0),
            1.0,
        )
        b_glint_grad = QLinearGradient(bottom_glint.topLeft(), bottom_glint.topRight())
        b_glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        b_glint_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 32))
        b_glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(b_glint_grad)
        painter.drawRect(bottom_glint)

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
        self._draw_static_layers(painter, size, bucket, fast_mode=False)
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
            self._draw_static_layers(painter, current_size, self._tri_bucket(), fast_mode=True)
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

        breathe = 0.5 + 0.5 * math.sin(self._anim_phase * 1.4)
        orbit = self._anim_phase * 0.65 + self.phase * 0.35

        if not self._interactive_resizing:
            clip_path = QPainterPath()
            clip_path.addRoundedRect(island_rect, radius, radius)
            painter.save()
            painter.setClipPath(clip_path, Qt.IntersectClip)
            painter.setPen(Qt.NoPen)

            orb_pulse = QRadialGradient(
                QPointF(island_rect.left() + 35.0, island_rect.top() + 29.0),
                86.0,
            )
            orb_pulse.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(26 + 22 * breathe)))
            orb_pulse.setColorAt(0.52, QColor(c1[0], c1[1], c1[2], int(10 + 8 * breathe)))
            orb_pulse.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(orb_pulse)
            painter.drawRect(QRectF(island_rect.left(), island_rect.top(), 136.0, 80.0))

            if self._sheen_cycle < 0.20:
                sheen_p = self._sheen_cycle / 0.20
                sheen_ease = sheen_p * sheen_p * (3.0 - 2.0 * sheen_p)
                sheen_w = max(110.0, island_rect.width() * 0.22)
                sheen_x = island_rect.left() - sheen_w + sheen_ease * (island_rect.width() + sheen_w * 2.0)
                sheen_env = math.sin(sheen_p * math.pi)
                peak_a = max(0, min(255, int(18.0 * sheen_env)))

                painter.save()
                painter.translate(sheen_x, island_rect.center().y())
                painter.rotate(22.0)
                s_rect = QRectF(-sheen_w * 0.5, -island_rect.height() * 1.5, sheen_w, island_rect.height() * 3.0)
                s_grad = QLinearGradient(s_rect.topLeft(), s_rect.topRight())
                s_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
                s_grad.setColorAt(0.35, QColor(c0[0], c0[1], c0[2], int(peak_a * 0.55)))
                s_grad.setColorAt(0.5, QColor(255, 255, 255, peak_a))
                s_grad.setColorAt(0.65, QColor(c2[0], c2[1], c2[2], int(peak_a * 0.45)))
                s_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.setBrush(s_grad)
                painter.drawRect(s_rect)
                painter.restore()

            side_h = min(38.0, max(16.0, island_rect.height() * 0.24))
            left_glint = QRectF(island_rect.left() + 1.4, island_rect.center().y() - side_h * 0.5, 1.4, side_h)
            lg_grad = QLinearGradient(left_glint.topLeft(), left_glint.bottomLeft())
            lg_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            lg_grad.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], int(65 + 45 * breathe)))
            lg_grad.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setBrush(lg_grad)
            painter.drawRoundedRect(left_glint, 0.7, 0.7)

            right_glint = QRectF(island_rect.right() - 2.8, island_rect.center().y() - side_h * 0.5, 1.4, side_h)
            rg_grad = QLinearGradient(right_glint.topLeft(), right_glint.bottomLeft())
            rg_grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
            rg_grad.setColorAt(0.5, QColor(c2[0], c2[1], c2[2], int(55 + 45 * (1.0 - breathe))))
            rg_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(rg_grad)
            painter.drawRoundedRect(right_glint, 0.7, 0.7)

            painter.restore()

        cx = island_rect.center().x()
        cy = island_rect.center().y()
        span = max(island_rect.width(), island_rect.height()) * 0.68
        dx = math.cos(orbit) * span
        dy = math.sin(orbit) * span

        halo_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        halo_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 52))
        halo_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 24))
        halo_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 46))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(halo_grad, 2.6))
        painter.drawRoundedRect(
            island_rect.adjusted(0.65, 0.65, -0.65, -0.65), radius, radius
        )

        border_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        border_grad.setColorAt(0.0, QColor(255, 255, 255, 150))
        border_grad.setColorAt(0.20, QColor(c0[0], c0[1], c0[2], 225))
        border_grad.setColorAt(0.48, QColor(c1[0], c1[1], c1[2], 92))
        border_grad.setColorAt(0.76, QColor(c2[0], c2[1], c2[2], 210))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 78))
        painter.setPen(QPen(border_grad, 1.25))
        painter.drawRoundedRect(
            island_rect.adjusted(0.65, 0.65, -0.65, -0.65), radius, radius
        )

        inner_rect = island_rect.adjusted(1.85, 1.85, -1.85, -1.85)
        bevel_grad = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
        bevel_grad.setColorAt(0.0, QColor(255, 255, 255, 34))
        bevel_grad.setColorAt(0.28, QColor(c0[0], c0[1], c0[2], 28))
        bevel_grad.setColorAt(0.72, QColor(255, 255, 255, 6))
        bevel_grad.setColorAt(1.0, QColor(0, 0, 0, 44))
        painter.setPen(QPen(bevel_grad, 0.85))
        painter.drawRoundedRect(inner_rect, radius - 1.85, radius - 1.85)
        painter.end()