from PyQt5.QtCore import Qt, QRectF, QSize, QPointF
from PyQt5.QtWidgets import QFrame
from PyQt5.QtGui import (
    QPainter, QColor, QLinearGradient, QRadialGradient, QPainterPath
)


class ObservationCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rgb = [0, 224, 255]
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def stop_animation(self):
        pass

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
            self.update()

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 4.0 or h <= 4.0:
            return

        c0, c1, c2 = self.tri_colors
        rect = QRectF(0.0, 0.0, w, h)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(0.0, 1.0, w, max(1.0, h - 1.0)), 10.0, 10.0)
        painter.save()
        painter.setClipPath(bg_path)

        tint_grad = QLinearGradient(0.0, 1.0, 0.0, h)
        tint_grad.setColorAt(0.0, QColor(255, 255, 255, 9))
        tint_grad.setColorAt(0.65, QColor(255, 255, 255, 4))
        tint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(tint_grad)
        painter.drawRect(rect)

        dot_center = QPointF(7.5, h * 0.5)
        aura = QRadialGradient(dot_center, min(140.0, max(72.0, w * 0.28)))
        aura.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 24))
        aura.setColorAt(0.45, QColor(c1[0], c1[1], c1[2], 8))
        aura.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(aura)
        painter.drawRect(rect)

        painter.restore()

        hairline = QLinearGradient(0.0, 0.0, w, 0.0)
        hairline.setColorAt(0.0, QColor(255, 255, 255, 0))
        hairline.setColorAt(0.10, QColor(c0[0], c0[1], c0[2], 58))
        hairline.setColorAt(0.42, QColor(255, 255, 255, 24))
        hairline.setColorAt(0.86, QColor(c2[0], c2[1], c2[2], 22))
        hairline.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(hairline)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))

        halo_r = 6.2
        dot_halo = QRadialGradient(dot_center, halo_r)
        dot_halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 125))
        dot_halo.setColorAt(0.55, QColor(c0[0], c0[1], c0[2], 42))
        dot_halo.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(dot_halo)
        painter.drawEllipse(dot_center, halo_r, halo_r)

        painter.setBrush(QColor(c0[0], c0[1], c0[2], 245))
        painter.drawEllipse(dot_center, 2.5, 2.5)

        painter.setBrush(QColor(255, 255, 255, 165))
        painter.drawEllipse(QPointF(dot_center.x() - 0.5, dot_center.y() - 0.5), 0.9, 0.9)
        painter.end()