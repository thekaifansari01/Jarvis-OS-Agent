import math
import time

from PyQt5.QtCore import Qt, QRectF, QSize, QPointF, QTimer
from PyQt5.QtWidgets import QFrame
from PyQt5.QtGui import (
    QPainter, QPen, QColor, QLinearGradient, QRadialGradient, QPainterPath
)


class ObservationCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rgb = [0, 240, 255]
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self._phase = 0.0
        self._sheen_cycle = 0.0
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
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop_animation()

    def _on_anim_tick(self):
        now = time.perf_counter()
        dt = min(0.06, max(0.001, now - self._last_tick))
        self._last_tick = now
        self._phase = (self._phase + dt * 1.9) % (math.pi * 20.0)
        self._sheen_cycle = (self._sheen_cycle + dt * 0.24) % 1.0
        self.update()

    def set_accent(self, rgb, tri_colors=None):
        new_rgb = [max(0, min(255, int(c))) for c in rgb]
        if tri_colors is not None and len(tri_colors) == 3:
            new_tri = tuple(
                tuple(max(0, min(255, int(c))) for c in col)
                for col in tri_colors
            )
        else:
            t = tuple(new_rgb)
            new_tri = (t, t, t)
        if new_rgb != self.rgb or new_tri != self.tri_colors:
            self.rgb = new_rgb
            self.tri_colors = new_tri
            if not self._anim_timer.isActive():
                self.update()

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 4.0 or h <= 4.0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(0.75, 0.75, w - 1.5, h - 1.5)
        radius = min(13.0, h * 0.34)
        c0, c1, c2 = self.tri_colors

        breathe = 0.5 + 0.5 * math.sin(self._phase)
        pulse_t = 0.5 - 0.5 * math.cos(self._phase * 1.15)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)
        painter.setPen(Qt.NoPen)

        base_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        base_grad.setColorAt(0.0, QColor(14, 16, 24, 212))
        base_grad.setColorAt(0.45, QColor(9, 10, 16, 224))
        base_grad.setColorAt(1.0, QColor(6, 7, 12, 232))
        painter.setBrush(base_grad)
        painter.drawRect(rect)

        glass_cap = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + min(20.0, h * 0.45)))
        glass_cap.setColorAt(0.0, QColor(255, 255, 255, 16))
        glass_cap.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(glass_cap)
        painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), min(20.0, h * 0.45)))

        spine_y = rect.top() + 8.0 + pulse_t * max(4.0, rect.height() - 16.0)
        left_aura = QRadialGradient(
            QPointF(rect.left() + 8.0, spine_y),
            min(175.0, max(95.0, rect.width() * 0.38)),
        )
        left_aura.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(34 + 14 * breathe)))
        left_aura.setColorAt(0.38, QColor(c1[0], c1[1], c1[2], int(16 + 6 * breathe)))
        left_aura.setColorAt(0.75, QColor(c2[0], c2[1], c2[2], 5))
        left_aura.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(left_aura)
        painter.drawRect(rect)

        right_aura = QRadialGradient(
            QPointF(rect.right() - 14.0, rect.bottom() - 6.0),
            min(140.0, max(70.0, rect.width() * 0.28)),
        )
        right_aura.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], int(18 + 8 * (1.0 - breathe))))
        right_aura.setColorAt(0.55, QColor(c1[0], c1[1], c1[2], 6))
        right_aura.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(right_aura)
        painter.drawRect(rect)

        if self._sheen_cycle < 0.28:
            sheen_p = self._sheen_cycle / 0.28
            sheen_ease = sheen_p * sheen_p * (3.0 - 2.0 * sheen_p)
            sheen_w = max(84.0, rect.width() * 0.22)
            sheen_x = rect.left() - sheen_w + sheen_ease * (rect.width() + sheen_w * 2.0)
            sheen_env = math.sin(sheen_p * math.pi)
            peak_a = max(0, min(255, int(24.0 * sheen_env)))

            painter.save()
            painter.translate(sheen_x, rect.center().y())
            painter.rotate(24.0)
            s_rect = QRectF(-sheen_w * 0.5, -h * 1.4, sheen_w, h * 2.8)
            s_grad = QLinearGradient(s_rect.topLeft(), s_rect.topRight())
            s_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            s_grad.setColorAt(0.35, QColor(c0[0], c0[1], c0[2], int(peak_a * 0.55)))
            s_grad.setColorAt(0.5, QColor(255, 255, 255, peak_a))
            s_grad.setColorAt(0.65, QColor(c2[0], c2[1], c2[2], int(peak_a * 0.45)))
            s_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(s_grad)
            painter.drawRect(s_rect)
            painter.restore()

        top_glint = QLinearGradient(rect.topLeft(), rect.topRight())
        top_glint.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        top_glint.setColorAt(0.12, QColor(c0[0], c0[1], c0[2], 120))
        top_glint.setColorAt(0.42, QColor(255, 255, 255, 62))
        top_glint.setColorAt(0.82, QColor(c2[0], c2[1], c2[2], 32))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 10.0, rect.top() + 0.5, max(0.0, rect.width() - 20.0), 1.0))

        bar_h = max(8.0, rect.height() - 16.0)
        bar_rect = QRectF(rect.left() + 6.5, rect.top() + 8.0, 3.0, bar_h)

        halo_rect = bar_rect.adjusted(-2.5, -2.0, 2.5, 2.0)
        halo_grad = QLinearGradient(halo_rect.topLeft(), halo_rect.bottomLeft())
        halo_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(38 + 20 * breathe)))
        halo_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], int(34 + 16 * breathe)))
        halo_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(32 + 16 * breathe)))
        painter.setBrush(halo_grad)
        painter.drawRoundedRect(halo_rect, 3.5, 3.5)

        spine_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.bottomLeft())
        spine_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 245))
        spine_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 240))
        spine_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 235))
        painter.setBrush(spine_grad)
        painter.drawRoundedRect(bar_rect, 1.5, 1.5)

        bead_y = bar_rect.top() + 2.5 + pulse_t * max(1.0, bar_h - 5.0)
        bead_h = min(14.0, max(6.0, bar_h * 0.36))
        bead_rect = QRectF(bar_rect.left() - 0.3, bead_y - bead_h * 0.5, bar_rect.width() + 0.6, bead_h)
        bead_grad = QLinearGradient(bead_rect.topLeft(), bead_rect.bottomLeft())
        bead_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        bead_grad.setColorAt(0.5, QColor(255, 255, 255, 225))
        bead_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(bead_grad)
        painter.drawRoundedRect(bead_rect, 1.8, 1.8)

        tick_h = min(14.0, max(6.0, bar_h * 0.34))
        tick_rect = QRectF(rect.right() - 5.5, rect.center().y() - tick_h * 0.5, 1.8, tick_h)
        tick_grad = QLinearGradient(tick_rect.topLeft(), tick_rect.bottomLeft())
        tick_grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
        tick_grad.setColorAt(0.5, QColor(c2[0], c2[1], c2[2], int(75 + 45 * (1.0 - breathe))))
        tick_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(tick_grad)
        painter.drawRoundedRect(tick_rect, 0.9, 0.9)

        painter.restore()

        rim_shift = 0.5 + 0.5 * math.sin(self._phase * 0.45)
        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(105 + 35 * rim_shift)))
        border_grad.setColorAt(0.28, QColor(255, 255, 255, 42))
        border_grad.setColorAt(0.65, QColor(c1[0], c1[1], c1[2], 44))
        border_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(62 + 34 * (1.0 - rim_shift))))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_grad, 1.05))
        painter.drawRoundedRect(rect, radius, radius)

        inner_rect = rect.adjusted(1.1, 1.1, -1.1, -1.1)
        inner_bevel = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
        inner_bevel.setColorAt(0.0, QColor(255, 255, 255, 22))
        inner_bevel.setColorAt(0.45, QColor(255, 255, 255, 5))
        inner_bevel.setColorAt(1.0, QColor(0, 0, 0, 36))
        painter.setPen(QPen(inner_bevel, 0.8))
        painter.drawRoundedRect(inner_rect, max(2.0, radius - 1.1), max(2.0, radius - 1.1))

        painter.end()