import ctypes
import json
import math
import os
import platform
import re
import sys
import time
import unicodedata
from ctypes import wintypes

os.environ["QT_LOGGING_RULES"] = "qt.qpa.window=false;qt.text.font.db=false;default.warning=false"

_POPUP_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_POPUP_DIR)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QPoint, QPointF,
    QParallelAnimationGroup, QEasingCurve, QFileSystemWatcher,
    QRect, QRectF, QSize, qInstallMessageHandler, QByteArray, QUrl,
    pyqtProperty
)
from PyQt5.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QFrame, QPushButton,
    QHBoxLayout, QApplication, QSizePolicy, QTextEdit
)
from PyQt5.QtGui import (
    QFont, QColor, QPainter, QPainterPath,
    QLinearGradient, QRadialGradient, QPen, QPixmap,
    QTextCursor, QTextCharFormat, QDesktopServices
)
from PyQt5.QtSvg import QSvgRenderer

try:
    from .AsyncBrowser import AsyncTextBrowser
    from .TextParser import ParserWorker
except ImportError:
    from AsyncBrowser import AsyncTextBrowser
    from TextParser import ParserWorker

from core.ui.AgentPanel.core.Theme import get_tri_colors
from core.ui.AgentPanel.core.FontRegistry import (
    install_substitutions, get_ui_font, get_hindi_font, get_code_font
)
from core.ui.AgentPanel.widgets.IslandContainer import IslandContainer
from core.ui.AgentPanel.widgets.StatusOrb import StatusOrb

try:
    from core.ui.sound_fx import play_ui_sfx
except Exception:
    def play_ui_sfx(cue: str) -> None:
        pass


TYPING_STATUS_FILE = "Data/typing_status.json"
TTS_STATUS_FILE = "Data/tts_status.json"
TTS_COMMAND_FILE = "Data/tts_command.json"
TTS_WORD_SYNC_FILE = "Data/tts_word_sync.json"

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010

_RICH_CONTENT_RE = re.compile(r"```|!\[|\bhttps?://|^\s*\|.+\|\s*$", re.MULTILINE)


def _popup_qt_message_handler(mode, context, message):
    suppressed = (
        "OpenType support missing",
        "QColor",
        "Unable to set geometry",
        "Resulting geometry",
        "QWindowsWindow::setGeometry",
    )
    if any(s in message for s in suppressed):
        return


qInstallMessageHandler(_popup_qt_message_handler)


def _spring_step(val: float, vel: float, target: float, stiffness: float, damping: float, dt: float):
    steps = 2 if dt > 0.018 else 1
    sub_dt = dt / float(steps)
    for _ in range(steps):
        force = (target - val) * stiffness
        vel = (vel + force * sub_dt) * max(0.0, 1.0 - damping * sub_dt)
        val += vel * sub_dt
    if abs(target - val) < 0.25 and abs(vel) < 0.25:
        return target, 0.0
    return val, vel


_SVG_SPEAKER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<path fill="#ffffff" d="M3 9v6h4l5 5V4L7 9H3zm13.5 3c0-1.77-1.02-3.29-2.5-4.03v8.05c1.48-.73 2.5-2.25 2.5-4.02zM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77z"/>'
    '</svg>'
)

_SVG_MUTE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<path fill="#ffffff" d="M16.5 12c0-1.77-1.02-3.29-2.5-4.03v2.21l2.45 2.45c.03-.2.05-.41.05-.63zm2.5 0c0 .94-.2 1.82-.54 2.64l1.51 1.51C20.63 14.91 21 13.5 21 12c0-4.28-2.99-7.86-7-8.77v2.06c2.89.86 5 3.54 5 6.71zM4.27 3L3 4.27 7.73 9H3v6h4l5 5v-6.73l4.25 4.25c-.67.52-1.42.93-2.25 1.18v2.06c1.38-.31 2.63-.95 3.69-1.81L19.73 21 21 19.73l-9-9L4.27 3zM12 4L9.91 6.09 12 8.18V4z"/>'
    '</svg>'
)

_SVG_COPY = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<path fill="#ffffff" d="M16 1H4c-1.1 0-2 .9-2 2v14h2V3h12V1zm3 4H8c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h11c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2zm0 16H8V7h11v14z"/>'
    '</svg>'
)

_SVG_CHECK = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<path fill="#ffffff" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>'
    '</svg>'
)


def _render_svg_icon(svg_text, size_px, color):
    try:
        renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
        if not renderer.isValid():
            return QPixmap()

        screen = QApplication.primaryScreen()
        dpr = max(1.0, float(screen.devicePixelRatio() if screen else 1.0))
        px = int(round(size_px * dpr))

        src = QPixmap(px, px)
        src.fill(Qt.transparent)
        p = QPainter(src)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        renderer.render(p, QRectF(0, 0, px, px))
        p.end()

        tinted = QPixmap(px, px)
        tinted.fill(color)
        p2 = QPainter(tinted)
        p2.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p2.drawPixmap(0, 0, src)
        p2.end()
        tinted.setDevicePixelRatio(dpr)

        return tinted
    except Exception:
        return QPixmap()


class _GlowingDot(QWidget):
    def __init__(self, size_px=10, parent=None):
        super().__init__(parent)
        self.setFixedSize(size_px, size_px)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._color = (56, 218, 255)
        self._pulse = 0.5

    def set_visual(self, rgb, pulse=0.5):
        col = tuple(max(0, min(255, int(round(c)))) for c in rgb)
        p = max(0.0, min(1.0, float(pulse)))
        if col != self._color or abs(p - self._pulse) > 0.03:
            self._color = col
            self._pulse = p
            self.update()

    def paintEvent(self, event):
        r, g, b = self._color
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        center = QPointF(cx, cy)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        halo_r = min(cx, cy)
        halo = QRadialGradient(center, halo_r)
        halo.setColorAt(0.0, QColor(r, g, b, int(95 + 70 * self._pulse)))
        halo.setColorAt(0.55, QColor(r, g, b, int(35 + 30 * self._pulse)))
        halo.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(halo)
        painter.drawEllipse(center, halo_r, halo_r)

        core_r = max(2.2, halo_r * 0.48)
        painter.setBrush(QColor(r, g, b, 245))
        painter.drawEllipse(center, core_r, core_r)

        painter.setBrush(QColor(255, 255, 255, 165))
        painter.drawEllipse(QPointF(cx - 0.55, cy - 0.55), core_r * 0.36, core_r * 0.36)
        painter.end()


class AnimatedSeparator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self.phase = 0.0
        self.intensity = 0.0

    def set_tri_colors(self, tri_colors):
        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )

    def tick(self, dt: float, active: bool = False):
        speed = 0.55 if active else 0.22
        self.phase = (self.phase + dt * speed) % 1.0
        if self.intensity > 0.005:
            self.intensity *= max(0.0, 1.0 - dt * 4.2)
        else:
            self.intensity = 0.0
        self.update()

    def pulse(self):
        self.intensity = 1.0
        self.update()

    def paintEvent(self, event):
        w = float(self.width())
        if w <= 4.0:
            return
        c0, _, c2 = self.tri_colors
        painter = QPainter(self)
        painter.setPen(Qt.NoPen)

        base = QLinearGradient(0.0, 0.0, w, 0.0)
        base.setColorAt(0.0, QColor(255, 255, 255, 0))
        base.setColorAt(0.10, QColor(c0[0], c0[1], c0[2], int(46 + 64 * self.intensity)))
        base.setColorAt(0.45, QColor(255, 255, 255, int(24 + 34 * self.intensity)))
        base.setColorAt(0.86, QColor(c2[0], c2[1], c2[2], int(26 + 44 * self.intensity)))
        base.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(base)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))

        pos = self.phase
        peak_a = int(38 + 135 * self.intensity)
        span = 0.14
        sweep = QLinearGradient(0.0, 0.0, w, 0.0)
        sweep.setColorAt(0.0, QColor(255, 255, 255, 0))
        if pos - span > 0.0:
            sweep.setColorAt(pos - span, QColor(255, 255, 255, 0))
        sweep.setColorAt(pos, QColor(255, 255, 255, peak_a))
        if pos + span < 1.0:
            sweep.setColorAt(pos + span, QColor(255, 255, 255, 0))
        sweep.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(sweep)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))
        painter.end()


class _SubtleDivider(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        w = float(self.width())
        if w <= 4.0:
            return
        painter = QPainter(self)
        painter.setPen(Qt.NoPen)
        grad = QLinearGradient(0.0, 0.0, w, 0.0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        grad.setColorAt(0.16, QColor(255, 255, 255, 16))
        grad.setColorAt(0.50, QColor(255, 255, 255, 24))
        grad.setColorAt(0.84, QColor(255, 255, 255, 16))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(grad)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))
        painter.end()


class PremiumCopyButton(QPushButton):
    def __init__(self, font_family="Segoe UI", parent=None):
        super().__init__(parent)
        self.font_family = font_family
        self.setFixedSize(82, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.hover_alpha = 0.0
        self.target_alpha = 0.0
        self.copied_state = False
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self._visual_scale = 1.0
        self._scale_anim = None

        self._icon_size = 12
        self._icon_copy = _render_svg_icon(_SVG_COPY, self._icon_size, QColor(226, 234, 248))
        self._icon_check = _render_svg_icon(_SVG_CHECK, self._icon_size, QColor(110, 245, 155))

        self.hover_timer = QTimer(self)
        self.hover_timer.setTimerType(Qt.PreciseTimer)
        self.hover_timer.setInterval(16)
        self.hover_timer.timeout.connect(self.animate_hover)

        self.reset_timer = QTimer(self)
        self.reset_timer.setSingleShot(True)
        self.reset_timer.timeout.connect(self._reset_copied)

    def set_tri_colors(self, tri_colors):
        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )

    @pyqtProperty(float)
    def visualScale(self):
        return self._visual_scale

    @visualScale.setter
    def visualScale(self, val):
        self._visual_scale = val
        self.update()

    def show_copied(self):
        self.copied_state = True
        self.update()
        self.reset_timer.start(1600)
        play_ui_sfx("tap")

        if self._scale_anim is not None:
            self._scale_anim.stop()
        self._scale_anim = QPropertyAnimation(self, b"visualScale")
        self._scale_anim.setDuration(280)
        self._scale_anim.setKeyValueAt(0.0, 1.0)
        self._scale_anim.setKeyValueAt(0.28, 0.90)
        self._scale_anim.setKeyValueAt(0.64, 1.05)
        self._scale_anim.setKeyValueAt(1.0, 1.0)
        self._scale_anim.setEasingCurve(QEasingCurve.OutQuad)
        self._scale_anim.start()

    def _reset_copied(self):
        self.copied_state = False
        self.update()

    def enterEvent(self, event):
        self.target_alpha = 1.0
        if not self.hover_timer.isActive():
            self.hover_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.target_alpha = 0.0
        if not self.hover_timer.isActive():
            self.hover_timer.start()
        super().leaveEvent(event)

    def animate_hover(self):
        diff = self.target_alpha - self.hover_alpha
        if abs(diff) < 0.04:
            self.hover_alpha = self.target_alpha
            self.hover_timer.stop()
        else:
            self.hover_alpha += diff * 0.25
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._visual_scale, self._visual_scale)
        painter.translate(-cx, -cy)

        c0, _, c2 = self.tri_colors
        radius = 9.0

        if self.copied_state:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg_grad.setColorAt(0.0, QColor(16, 185, 129, 44))
            bg_grad.setColorAt(1.0, QColor(6, 182, 212, 30))
            border_pen = QPen(QColor(52, 211, 153, 145), 1.0)
            text_col = QColor(134, 249, 184, 255)
            label = "Copied"
            icon_pix = self._icon_check
        else:
            h_a = self.hover_alpha
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, int(13 + h_a * 16)))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, int(6 + h_a * 10)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(22 + h_a * 82)))
            b_grad.setColorAt(0.5, QColor(255, 255, 255, int(24 + h_a * 32)))
            b_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(18 + h_a * 58)))
            border_pen = QPen(b_grad, 1.0)
            text_col = QColor(226, 234, 248, int(190 + h_a * 60))
            label = "Copy"
            icon_pix = self._icon_copy

        painter.setBrush(bg_grad)
        painter.setPen(border_pen)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(Qt.NoPen)
        glint = QLinearGradient(rect.topLeft(), rect.topRight())
        glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint.setColorAt(0.5, QColor(255, 255, 255, int(28 + self.hover_alpha * 28)))
        glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(glint)
        painter.drawRect(QRectF(rect.left() + 8.0, rect.top() + 0.8, rect.width() - 16.0, 0.9))

        font = QFont(self.font_family, 8, QFont.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        text_w = fm.horizontalAdvance(label)

        gap = 5.0
        total_w = self._icon_size + gap + text_w
        inner_rect = self.rect()
        start_x = inner_rect.x() + (inner_rect.width() - total_w) * 0.5
        center_y = inner_rect.y() + inner_rect.height() * 0.5

        if not icon_pix.isNull():
            icon_rect = QRectF(start_x, center_y - self._icon_size * 0.5, self._icon_size, self._icon_size)
            painter.drawPixmap(icon_rect.toRect(), icon_pix)

        painter.setPen(text_col)
        text_rect = QRectF(
            start_x + self._icon_size + gap,
            float(inner_rect.y()),
            float(text_w) + 2.0,
            float(inner_rect.height()),
        )
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, label)
        painter.end()


class PremiumCloseButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.hover_alpha = 0.0
        self.target_alpha = 0.0
        self._visual_rotation = 0.0
        self._rotation_anim = None

        self.hover_timer = QTimer(self)
        self.hover_timer.setTimerType(Qt.PreciseTimer)
        self.hover_timer.setInterval(16)
        self.hover_timer.timeout.connect(self.animate_hover)

    @pyqtProperty(float)
    def visualRotation(self):
        return self._visual_rotation

    @visualRotation.setter
    def visualRotation(self, val):
        self._visual_rotation = val
        self.update()

    def enterEvent(self, event):
        self.target_alpha = 255.0
        if not self.hover_timer.isActive():
            self.hover_timer.start()

        if self._rotation_anim is not None:
            self._rotation_anim.stop()
        self._rotation_anim = QPropertyAnimation(self, b"visualRotation")
        self._rotation_anim.setDuration(240)
        self._rotation_anim.setStartValue(self._visual_rotation)
        self._rotation_anim.setEndValue(90.0)
        self._rotation_anim.setEasingCurve(QEasingCurve.OutBack)
        self._rotation_anim.start()

        super().enterEvent(event)

    def leaveEvent(self, event):
        self.target_alpha = 0.0
        if not self.hover_timer.isActive():
            self.hover_timer.start()

        if self._rotation_anim is not None:
            self._rotation_anim.stop()
        self._rotation_anim = QPropertyAnimation(self, b"visualRotation")
        self._rotation_anim.setDuration(200)
        self._rotation_anim.setStartValue(self._visual_rotation)
        self._rotation_anim.setEndValue(0.0)
        self._rotation_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._rotation_anim.start()

        super().leaveEvent(event)

    def animate_hover(self):
        diff = self.target_alpha - self.hover_alpha
        if abs(diff) < 3.0:
            self.hover_alpha = self.target_alpha
            self.hover_timer.stop()
        else:
            self.hover_alpha += diff * 0.25
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        cx, cy = rect.center().x(), rect.center().y()

        painter.translate(cx, cy)
        painter.rotate(self._visual_rotation)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 13.4, 13.4)

        t = self.hover_alpha / 255.0
        if t > 0.01:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg_grad.setColorAt(0.0, QColor(244, 63, 94, int(190 * t)))
            bg_grad.setColorAt(1.0, QColor(225, 29, 72, int(205 * t)))
            painter.fillPath(path, bg_grad)
            painter.setPen(QPen(QColor(255, 135, 155, int(205 * t)), 1.0))
            painter.drawPath(path)
        else:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, 13))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, 6))
            painter.fillPath(path, bg_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
            painter.drawPath(path)

        icon_alpha = int(185 + t * 70)
        pen = QPen(QColor(248, 250, 252, icon_alpha), 1.55, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        d = 4.0
        painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
        painter.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))
        painter.end()


class PremiumSpeakerButton(QPushButton):
    def __init__(self, font_family="Segoe UI", parent=None):
        super().__init__(parent)
        self.font_family = font_family
        self.setFixedSize(36, 28)
        self.setCursor(Qt.ArrowCursor)
        self.hover_alpha = 0.0
        self.target_alpha = 0.0
        self.speaking = False
        self.has_content = False
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self.phase = 0.0

        self._icon_size = 13
        self._icon_speaker = _render_svg_icon(_SVG_SPEAKER, self._icon_size, QColor(226, 234, 248))
        self._icon_mute = _render_svg_icon(_SVG_MUTE, self._icon_size, QColor(248, 250, 252))

        self.hover_timer = QTimer(self)
        self.hover_timer.setTimerType(Qt.PreciseTimer)
        self.hover_timer.setInterval(16)
        self.hover_timer.timeout.connect(self.animate_hover)

    def set_speaking(self, speaking):
        speaking = bool(speaking)
        if self.speaking != speaking:
            self.speaking = speaking
            self._update_cursor()
            self.update()

    def set_has_content(self, has_content):
        has_content = bool(has_content)
        if self.has_content != has_content:
            self.has_content = has_content
            self._update_cursor()
            self.update()

    def set_accent(self, tri_colors, phase):
        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )
        self.phase = phase
        if self.speaking:
            self.update()

    def _update_cursor(self):
        if self.speaking or self.has_content:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def enterEvent(self, event):
        if self.speaking or self.has_content:
            self.target_alpha = 1.0
            if not self.hover_timer.isActive():
                self.hover_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.target_alpha = 0.0
        if not self.hover_timer.isActive():
            self.hover_timer.start()
        super().leaveEvent(event)

    def animate_hover(self):
        diff = self.target_alpha - self.hover_alpha
        if abs(diff) < 0.04:
            self.hover_alpha = self.target_alpha
            self.hover_timer.stop()
        else:
            self.hover_alpha += diff * 0.25
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        center = rect.center()
        c0, _, c2 = self.tri_colors
        radius = 9.0

        if self.speaking:
            pulse = (math.sin(self.phase * 2.4) + 1.0) * 0.5
            h_a = self.hover_alpha
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(26 + 14 * pulse + 16 * h_a)))
            bg_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(18 + 10 * pulse + 12 * h_a)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(108 + 48 * pulse)))
            b_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(72 + 36 * pulse)))
            painter.setBrush(bg_grad)
            painter.setPen(QPen(b_grad, 1.0))
            painter.drawRoundedRect(rect, radius, radius)

            bar_w = 10.0 + 6.0 * pulse
            bar_rect = QRectF(center.x() - bar_w * 0.5, rect.bottom() - 2.6, bar_w, 1.5)
            bar_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
            bar_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            bar_grad.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], int(170 + 75 * pulse)))
            bar_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bar_grad)
            painter.drawRoundedRect(bar_rect, 0.75, 0.75)
        elif self.has_content:
            h_a = self.hover_alpha
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, int(13 + h_a * 16)))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, int(6 + h_a * 10)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(20 + h_a * 80)))
            b_grad.setColorAt(1.0, QColor(255, 255, 255, int(22 + h_a * 30)))
            painter.setBrush(bg_grad)
            painter.setPen(QPen(b_grad, 1.0))
            painter.drawRoundedRect(rect, radius, radius)
        else:
            painter.setBrush(QColor(255, 255, 255, 6))
            painter.setPen(QPen(QColor(255, 255, 255, 14), 1.0))
            painter.drawRoundedRect(rect, radius, radius)

        icon_pix = self._icon_mute if self.speaking else self._icon_speaker
        if icon_pix.isNull():
            painter.end()
            return

        if self.speaking:
            painter.setOpacity(0.96)
        elif self.has_content:
            painter.setOpacity(0.72 + self.hover_alpha * 0.28)
        else:
            painter.setOpacity(0.28)

        icon_y_offset = -0.8 if self.speaking else 0.0
        icon_rect = QRectF(
            center.x() - self._icon_size * 0.5,
            center.y() - self._icon_size * 0.5 + icon_y_offset,
            self._icon_size,
            self._icon_size,
        )
        painter.drawPixmap(icon_rect.toRect(), icon_pix)
        painter.end()


class ImagePreviewOverlay(QWidget):
    def __init__(self, parent_island, eng_font="Segoe UI", on_close_callback=None):
        super().__init__(parent_island)
        self.eng_font = eng_font
        self.on_close_callback = on_close_callback
        self.raw_image = None
        self.source_url = ""
        self.tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self.open_btn_rect = QRectF()
        self.close_btn_rect = QRectF()
        self.hover_open = False
        self.hover_close = False
        self.anim_progress = 0.0
        self.anim_target = 0.0
        self.anim_timer = QTimer(self)
        self.anim_timer.setTimerType(Qt.PreciseTimer)
        self.anim_timer.setInterval(16)
        self.anim_timer.timeout.connect(self._tick_anim)
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    def set_tri_colors(self, tri_colors):
        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )

    def show_preview(self, raw_image, source_url):
        self.raw_image = raw_image
        self.source_url = str(source_url or "")
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.anim_progress = 0.05
        self.anim_target = 1.0
        self.show()
        self.raise_()
        if not self.anim_timer.isActive():
            self.anim_timer.start()
        self.update()

    def close_preview(self):
        if self.isVisible():
            self.anim_target = 0.0
            if not self.anim_timer.isActive():
                self.anim_timer.start()

    def _tick_anim(self):
        diff = self.anim_target - self.anim_progress
        if abs(diff) < 0.035:
            self.anim_progress = self.anim_target
            self.anim_timer.stop()
            if self.anim_target == 0.0:
                self.hide()
                if callable(self.on_close_callback):
                    self.on_close_callback()
                return
        else:
            self.anim_progress += diff * 0.28
        self.update()

    def mouseMoveEvent(self, event):
        pos = QPointF(event.pos())
        ho = self.open_btn_rect.contains(pos)
        hc = self.close_btn_rect.contains(pos)
        if ho != self.hover_open or hc != self.hover_close:
            self.hover_open = ho
            self.hover_close = hc
            self.setCursor(Qt.PointingHandCursor if (ho or hc) else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = QPointF(event.pos())
            if self.open_btn_rect.contains(pos) and self.source_url:
                QDesktopServices.openUrl(QUrl(self.source_url))
                event.accept()
                return
            self.close_preview()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        if self.raw_image is None or self.raw_image.isNull():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        t = max(0.0, min(1.0, self.anim_progress))
        painter.setOpacity(t)
        c0, _, c2 = self.tri_colors

        full_rect = QRectF(self.rect())
        bg_path = QPainterPath()
        bg_path.addRoundedRect(full_rect, 23.0, 23.0)

        bg_grad = QLinearGradient(full_rect.topLeft(), full_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(14, 16, 24, 248))
        bg_grad.setColorAt(1.0, QColor(9, 11, 17, 252))
        painter.fillPath(bg_path, bg_grad)

        pad_x = 24.0
        top_bar_h = 48.0
        bot_bar_h = 54.0
        avail_w = max(80.0, full_rect.width() - pad_x * 2.0)
        avail_h = max(80.0, full_rect.height() - top_bar_h - bot_bar_h)

        screen = QApplication.primaryScreen()
        dpr = max(1.0, float(screen.devicePixelRatio() if screen else 1.0))

        scale_factor = 0.94 + 0.06 * t
        scaled = self.raw_image.scaled(
            int(round(avail_w * scale_factor * dpr)),
            int(round(avail_h * scale_factor * dpr)),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        draw_w = scaled.width() / dpr
        draw_h = scaled.height() / dpr
        draw_x = full_rect.left() + (full_rect.width() - draw_w) * 0.5
        draw_y = top_bar_h + (avail_h - draw_h) * 0.5

        img_rect = QRectF(draw_x, draw_y, draw_w, draw_h)
        img_path = QPainterPath()
        img_path.addRoundedRect(img_rect, 12.0, 12.0)

        painter.save()
        painter.setClipPath(img_path)
        painter.drawImage(img_rect, scaled)
        painter.restore()

        img_border = QLinearGradient(img_rect.topLeft(), img_rect.bottomRight())
        img_border.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 78))
        img_border.setColorAt(0.5, QColor(255, 255, 255, 36))
        img_border.setColorAt(1.0, QColor(255, 255, 255, 22))
        painter.setPen(QPen(img_border, 1.05))
        painter.drawRoundedRect(img_rect, 12.0, 12.0)

        res_text = f"{self.raw_image.width()} × {self.raw_image.height()} px"
        res_font = QFont(self.eng_font, 8, QFont.DemiBold)
        painter.setFont(res_font)
        fm_res = painter.fontMetrics()
        pill_w = float(fm_res.horizontalAdvance(res_text) + 20)
        res_rect = QRectF(22.0, 12.0, pill_w, 24.0)
        res_path = QPainterPath()
        res_path.addRoundedRect(res_rect, 8.0, 8.0)
        painter.fillPath(res_path, QColor(255, 255, 255, 13))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 0.9))
        painter.drawPath(res_path)
        painter.setPen(QColor(226, 232, 240, 230))
        painter.drawText(res_rect, Qt.AlignCenter, res_text)

        self.close_btn_rect = QRectF(full_rect.width() - 50.0, 11.0, 28.0, 28.0)
        close_path = QPainterPath()
        close_path.addRoundedRect(self.close_btn_rect, 14.0, 14.0)
        if self.hover_close:
            painter.fillPath(close_path, QColor(244, 63, 94, 205))
            painter.setPen(QPen(QColor(255, 135, 155, 220), 1.0))
        else:
            painter.fillPath(close_path, QColor(255, 255, 255, 15))
            painter.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        painter.drawPath(close_path)

        cx = self.close_btn_rect.center().x()
        cy = self.close_btn_rect.center().y()
        d = 4.0
        painter.setPen(QPen(QColor(248, 250, 252, 242), 1.55, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
        painter.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))

        btn_w, btn_h = 160.0, 32.0
        self.open_btn_rect = QRectF(
            (full_rect.width() - btn_w) * 0.5,
            full_rect.height() - bot_bar_h + 11.0,
            btn_w,
            btn_h,
        )
        btn_path = QPainterPath()
        btn_path.addRoundedRect(self.open_btn_rect, 10.0, 10.0)
        btn_grad = QLinearGradient(self.open_btn_rect.topLeft(), self.open_btn_rect.bottomRight())
        if self.hover_open:
            btn_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 82))
            btn_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 70))
            painter.fillPath(btn_path, btn_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 95), 1.0))
        else:
            btn_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 42))
            btn_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 34))
            painter.fillPath(btn_path, btn_grad)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 105), 1.0))
        painter.drawPath(btn_path)

        painter.setFont(QFont(self.eng_font, 9, QFont.Bold))
        painter.setPen(QColor(248, 250, 252, 248))
        painter.drawText(self.open_btn_rect, Qt.AlignCenter, "Open Original ↗")
        painter.end()


class TypingPopup(QWidget):
    def __init__(self, fallback_text="", max_width=720, embedded=False):
        super().__init__()
        qInstallMessageHandler(_popup_qt_message_handler)

        self.embedded = bool(embedded)
        self._cleaned = False
        self._win32_applied_hwnd = 0

        self.max_width = max_width
        self.chrome_height = 176
        self.padding_h = 196
        self.max_allowed_height = 820

        self.target_width = 580
        self.current_width = 580.0
        self._width_velocity = 0.0
        self.target_height = self.padding_h
        self.current_height = float(self.padding_h)
        self._height_velocity = 0.0
        self._anchor_center_x = None
        self._anchor_top_y = None
        self._last_layout_w = -1

        self.glow_phase = 0.0
        self._beam_phase = 0.0
        self.border_energy = 1.0
        init_tri = get_tri_colors("typing")
        self.current_tri = [[float(c) for c in col] for col in init_tri]
        self.target_tri = [list(col) for col in init_tri]
        self.current_rgb = [float(c) for c in init_tri[0]]
        self.target_rgb = list(init_tri[0])
        self._last_visual_mode = None
        self._last_tick = time.perf_counter()

        self._last_mtime = 0.0
        self._poll_tick_counter = 0
        self._smooth_scroll_y = 0.0
        self._last_rendered_html = ""
        self._has_rich_media_or_code = False
        self._breath_phase = 0.0
        self._completion_wave = -1.0
        self._prev_status = ""

        install_substitutions()
        self.eng_font = get_ui_font()
        self.hin_font = get_hindi_font()
        self.code_font = get_code_font()

        self.current_raw_text = ""
        self.clean_copy_text = ""
        self.pending_raw_text = ""
        self.status = "idle" if self.embedded else "typing"
        self.idle_elapsed = 0.0
        self.worker = None
        self._retired_workers = []
        self.is_fading_out = False
        self.anim_group = None
        self.out_anim_group = None
        self.custom_pos = None
        self.oldPos = None
        self.auto_scroll_enabled = True
        self.tts_is_speaking = False
        self.tts_last_text = ""
        self._tts_poll_counter = 0
        self._word_sync_data = None
        self._word_sync_sentence_id = -1
        self._word_char_spans = None
        self._current_highlight_idx = -1
        self._cached_plain_text = None
        self._word_sync_poll_counter = 0

        self.master_timer = QTimer(self)
        self.master_timer.setTimerType(Qt.PreciseTimer)
        self.master_timer.setInterval(16)
        self.master_timer.timeout.connect(self.master_tick)

        self.parse_debounce_timer = QTimer(self)
        self.parse_debounce_timer.setSingleShot(True)
        self.parse_debounce_timer.timeout.connect(self._execute_parse)

        self._word_highlight_timer = QTimer(self)
        self._word_highlight_timer.setTimerType(Qt.PreciseTimer)
        self._word_highlight_timer.setInterval(33)
        self._word_highlight_timer.timeout.connect(self._tick_word_highlight)

        self.init_ui()

        if not self.embedded:
            self.file_watcher = QFileSystemWatcher(self)
            if os.path.exists(TYPING_STATUS_FILE):
                self.file_watcher.addPath(TYPING_STATUS_FILE)
            if os.path.exists(TTS_STATUS_FILE):
                self.file_watcher.addPath(TTS_STATUS_FILE)
            self.file_watcher.fileChanged.connect(self.on_status_file_changed)
            self.start_animations()
            self._last_tick = time.perf_counter()
            self.master_timer.start()
            self.check_status_file()
            self.check_tts_status()
        else:
            self.file_watcher = None
            self.hide()

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(int(round(self.current_width)), int(round(self.current_height)))

    def _apply_win32_flags(self):
        if platform.system() != "Windows":
            return
        try:
            hwnd = int(self.winId())
            if not hwnd or hwnd == self._win32_applied_hwnd:
                return
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL

            h_win = wintypes.HWND(hwnd)
            ex_style = user32.GetWindowLongW(h_win, _GWL_EXSTYLE)
            new_style = ex_style | _WS_EX_NOACTIVATE | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW
            if new_style != ex_style:
                user32.SetWindowLongW(h_win, _GWL_EXSTYLE, new_style)
            user32.SetWindowDisplayAffinity(h_win, wintypes.DWORD(_WDA_EXCLUDEFROMCAPTURE))
            user32.SetWindowPos(
                h_win,
                wintypes.HWND(_HWND_TOPMOST),
                0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
            )
            self._win32_applied_hwnd = hwnd
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_win32_flags()

    def _effective_visual_mode(self):
        if self.status == "typing":
            return "typing"
        if self.tts_is_speaking or (hasattr(self, "speak_btn") and self.speak_btn.speaking):
            return "speaking"
        return "completed"

    def _apply_mode_chrome(self, mode: str):
        if mode == self._last_visual_mode:
            return
        self._last_visual_mode = mode
        tri = get_tri_colors(mode)
        self.target_tri = [list(col) for col in tri]
        self.target_rgb = list(tri[0])
        r, g, b = tri[0]
        r2, g2, b2 = tri[2]

        if mode == "typing":
            badge_text = "Responding"
        elif mode == "speaking":
            badge_text = "Speaking"
        else:
            badge_text = "Ready"

        self.status_tag.setText(badge_text)
        self.status_capsule.setStyleSheet(f"""
            QFrame {{
                background-color: rgba({r}, {g}, {b}, 0.09);
                border: 1px solid rgba({r}, {g}, {b}, 0.24);
                border-radius: 10px;
            }}
        """)
        self.status_live_dot.set_visual((r, g, b), 0.7)

        self.mood_pill.setStyleSheet(f"""
            QLabel {{
                color: rgba(226, 232, 245, 0.88);
                background-color: rgba({r2}, {g2}, {b2}, 0.09);
                border: 1px solid rgba({r2}, {g2}, {b2}, 0.22);
                border-radius: 9px;
                padding: 2px 9px;
            }}
        """)

        if mode == "speaking":
            self.footer_keycap.hide()
            self.footer_voice_dot.set_visual((r, g, b), 0.8)
            self.footer_voice_dot.show()
            self.footer_hint_label.setText("Voice Sync Active")
            self.footer_hint_label.setStyleSheet(
                f"color: rgba({r}, {g}, {b}, 0.82); background: transparent; border: none;"
            )
        else:
            self.footer_voice_dot.hide()
            self.footer_keycap.show()
            self.footer_hint_label.setText("close")
            self.footer_hint_label.setStyleSheet(
                "color: rgba(203, 213, 225, 0.42); background: transparent; border: none;"
            )

        if hasattr(self, "text_browser"):
            self.text_browser.viewport().update()

    def init_ui(self):
        self.setWindowTitle("JarvisTypingPopup")
        self.setObjectName("JarvisTypingPopup")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMinimumSize(0, 0)
        self.setStyleSheet("background: transparent; border: none; outline: none;")

        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(4, 3, 4, 3)
        self.outer_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.container = IslandContainer(self)
        self.container.setObjectName("IslandWrapper")
        self.container.setMinimumSize(0, 0)

        self.wrapper_layout = QVBoxLayout(self.container)
        _ig = IslandContainer.island_grip_margins()
        self.wrapper_layout.setContentsMargins(_ig[0], _ig[1], _ig[2], _ig[3])
        self.wrapper_layout.setSpacing(0)
        self.wrapper_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.inner_island = QFrame(self.container)
        self.inner_island.setObjectName("Island")
        self.inner_island.setMinimumSize(0, 0)
        self.inner_island.setStyleSheet("background: transparent; border: none;")
        self.wrapper_layout.addWidget(self.inner_island)

        self.container_layout = QVBoxLayout(self.inner_island)
        self.container_layout.setContentsMargins(22, 14, 22, 14)
        self.container_layout.setSpacing(10)
        self.container_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(10)

        self.status_orb = StatusOrb(self.inner_island)

        self.brand_label = QLabel("Jarvis")
        brand_font = QFont(self.eng_font, 10, QFont.Bold)
        brand_font.setLetterSpacing(QFont.PercentageSpacing, 102)
        self.brand_label.setFont(brand_font)
        self.brand_label.setStyleSheet(
            "color: #F8FAFC; background: transparent; border: none;"
        )
        self.brand_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.status_capsule = QFrame(self.inner_island)
        self.status_capsule.setAttribute(Qt.WA_StyledBackground, True)
        status_capsule_layout = QHBoxLayout(self.status_capsule)
        status_capsule_layout.setContentsMargins(7, 3, 10, 3)
        status_capsule_layout.setSpacing(5)

        self.status_live_dot = _GlowingDot(10, self.status_capsule)

        self.status_tag = QLabel("Responding")
        tag_font = QFont(self.eng_font, 8, QFont.DemiBold)
        tag_font.setLetterSpacing(QFont.PercentageSpacing, 103)
        self.status_tag.setFont(tag_font)
        self.status_tag.setStyleSheet(
            "color: rgba(241, 245, 255, 0.92); background: transparent; border: none;"
        )

        status_capsule_layout.addWidget(self.status_live_dot)
        status_capsule_layout.addWidget(self.status_tag)
        self.status_capsule.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.mood_pill = QLabel("")
        self.mood_pill.setFont(QFont(self.eng_font, 8, QFont.Medium))
        self.mood_pill.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.mood_pill.hide()

        self.close_btn = PremiumCloseButton(self.inner_island)
        self.close_btn.clicked.connect(lambda: self.fade_out(stop_tts=True))

        self.header_layout.addWidget(self.status_orb)
        self.header_layout.addWidget(self.brand_label)
        self.header_layout.addWidget(self.status_capsule)
        self.header_layout.addWidget(self.mood_pill)
        self.header_layout.addStretch()
        self.header_layout.addWidget(self.close_btn)
        self.container_layout.addLayout(self.header_layout)

        self.separator = AnimatedSeparator(self.inner_island)
        self.container_layout.addWidget(self.separator)

        self.text_browser = AsyncTextBrowser(self)
        self.container_layout.addWidget(self.text_browser, 1)

        self.footer_box = QWidget(self.inner_island)
        self.footer_box.setAttribute(Qt.WA_TranslucentBackground, True)
        footer_box_layout = QVBoxLayout(self.footer_box)
        footer_box_layout.setContentsMargins(0, 0, 0, 0)
        footer_box_layout.setSpacing(8)

        self.footer_divider = _SubtleDivider(self.footer_box)
        footer_box_layout.addWidget(self.footer_divider)

        self.footer_layout = QHBoxLayout()
        self.footer_layout.setContentsMargins(0, 0, 0, 0)
        self.footer_layout.setSpacing(6)

        self.footer_voice_dot = _GlowingDot(10, self.footer_box)
        self.footer_voice_dot.hide()

        self.footer_keycap = QLabel("Esc")
        self.footer_keycap.setFont(QFont(self.code_font, 7, QFont.Bold))
        self.footer_keycap.setStyleSheet("""
            QLabel {
                color: rgba(226, 232, 240, 0.68);
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.11);
                border-radius: 5px;
                padding: 1px 6px;
            }
        """)
        self.footer_keycap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.footer_hint_label = QLabel("close")
        self.footer_hint_label.setFont(QFont(self.eng_font, 8, QFont.Normal))
        self.footer_hint_label.setStyleSheet(
            "color: rgba(203, 213, 225, 0.42); background: transparent; border: none;"
        )

        self.speak_btn = PremiumSpeakerButton(self.eng_font, self.footer_box)
        self.speak_btn.clicked.connect(self.toggle_tts)

        self.copy_btn = PremiumCopyButton(self.eng_font, self.footer_box)
        self.copy_btn.clicked.connect(self.copy_response_text)

        self.footer_layout.addWidget(self.footer_voice_dot)
        self.footer_layout.addWidget(self.footer_keycap)
        self.footer_layout.addWidget(self.footer_hint_label)
        self.footer_layout.addStretch()
        self.footer_layout.addWidget(self.speak_btn)
        self.footer_layout.addWidget(self.copy_btn)
        footer_box_layout.addLayout(self.footer_layout)

        self.container_layout.addWidget(self.footer_box)

        self.outer_layout.addWidget(self.container)

        self.preview_overlay = ImagePreviewOverlay(
            self.inner_island,
            eng_font=self.eng_font,
            on_close_callback=self.update_layout_height,
        )

        self._apply_mode_chrome("typing")
        self.setWindowOpacity(0.0)
        self.setCursor(Qt.ArrowCursor)
        self._sync_screen_bounds()
        self.setGeometry(self._compute_rect(self.current_width, self.current_height))

    def _sync_screen_bounds(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
        else:
            avail = QRect(0, 0, 1280, 720)
        self._avail_geom = avail
        self.max_allowed_height = max(320, int(avail.height() * 0.82))
        self._rich_width = min(self.max_width, max(440, avail.width() - 32))
        self.start_y = avail.top() + 14
        rich_media_w = max(320, min(616, self._rich_width - 96))
        self.text_browser.set_media_width(rich_media_w, hr_w=max(240, int(self.target_width) - 96))

    def _compute_rect(self, w_f: float, h_f: float) -> QRect:
        avail = getattr(self, "_avail_geom", QRect(0, 0, 1280, 720))
        w = max(440, min(int(round(w_f)), avail.width() - 16))
        h = max(self.padding_h, min(int(round(h_f)), self.max_allowed_height))

        if self.custom_pos is not None:
            x = self.custom_pos.x()
            y = self.custom_pos.y()
        elif self._anchor_center_x is not None and self._anchor_top_y is not None:
            x = int(round(self._anchor_center_x - w * 0.5))
            y = int(round(self._anchor_top_y))
        else:
            x = avail.x() + (avail.width() - w) // 2
            y = self.start_y

        x = max(avail.x() + 8, min(avail.x() + avail.width() - w - 8, x))
        y = max(avail.top() + 4, min(avail.top() + avail.height() - h - 8, y))
        return QRect(x, y, w, h)

    def _choose_target_width(self, raw_text: str) -> int:
        self._sync_screen_bounds()
        rich_w = self._rich_width
        _, clean = self._extract_emotion_and_clean(raw_text)
        s = clean.strip()
        if not s:
            return min(rich_w, 580)
        if _RICH_CONTENT_RE.search(s) or self._has_rich_media_or_code:
            return rich_w
        line_count = s.count("\n") + 1
        if len(s) > 250 or line_count >= 5:
            return rich_w
        if len(s) > 105 or line_count >= 3:
            return min(rich_w, 600)
        return min(rich_w, 540)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "preview_overlay") and self.preview_overlay.isVisible():
            self.preview_overlay.setGeometry(self.inner_island.rect())

    def open_image_preview(self, raw_image, source_url):
        if raw_image is None or raw_image.isNull():
            return
        self.preview_overlay.set_tri_colors(tuple(tuple(col) for col in self.current_tri))
        self.preview_overlay.show_preview(raw_image, source_url)
        self.update_layout_height()

    def _read_json_nonblocking(self, file_path, callback, retries=2):
        if not os.path.exists(file_path):
            return
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                callback(data)
        except Exception:
            if retries > 0:
                QTimer.singleShot(
                    6,
                    lambda p=file_path, cb=callback, r=retries - 1: self._read_json_nonblocking(p, cb, r),
                )

    def copy_response_text(self):
        text_to_copy = self.clean_copy_text.strip() or self.text_browser.toPlainText().strip()
        if text_to_copy:
            QApplication.clipboard().setText(text_to_copy)
            self.copy_btn.show_copied()

    def toggle_tts(self):
        if self.speak_btn.speaking:
            self._write_tts_command("stop")
            self.tts_is_speaking = False
            self.speak_btn.set_speaking(False)
            self._apply_mode_chrome(self._effective_visual_mode())
        elif self.tts_last_text.strip():
            self._write_tts_command("respeak")
            self.tts_is_speaking = True
            self.speak_btn.set_speaking(True)
            self._apply_mode_chrome(self._effective_visual_mode())

    def _write_tts_command(self, action):
        try:
            os.makedirs("Data", exist_ok=True)
            payload = {"action": action, "ts": time.time()}
            tmp_path = TTS_COMMAND_FILE + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp_path, TTS_COMMAND_FILE)
        except Exception:
            pass

    def check_tts_status(self):
        self._read_json_nonblocking(TTS_STATUS_FILE, self._apply_tts_status_data)

    def _apply_tts_status_data(self, data):
        speaking = bool(data.get("speaking", False))
        text = str(data.get("text", ""))
        self.tts_last_text = text

        if speaking != self.tts_is_speaking:
            was_speaking = self.tts_is_speaking
            self.tts_is_speaking = speaking
            self.speak_btn.set_speaking(speaking)
            self._apply_mode_chrome(self._effective_visual_mode())

            if speaking and not was_speaking:
                self._word_sync_data = None
                self._word_char_spans = None
                self._word_sync_sentence_id = -1
                self._current_highlight_idx = -1
                if self.isVisible() and not self._word_highlight_timer.isActive():
                    self._word_highlight_timer.start()
            elif not speaking and was_speaking:
                self._word_highlight_timer.stop()
                self._word_sync_data = None
                self._word_char_spans = None
                self._word_sync_sentence_id = -1
                self._current_highlight_idx = -1
                self._clear_word_highlight()

        self.speak_btn.set_has_content(bool(text.strip()))

    def _poll_word_sync(self):
        if not self.tts_is_speaking:
            return
        self._read_json_nonblocking(TTS_WORD_SYNC_FILE, self._apply_word_sync_data, retries=1)

    def _apply_word_sync_data(self, data):
        if not self.tts_is_speaking:
            return

        if not data.get("active", False):
            if self._word_sync_data is not None:
                self._word_sync_data = None
                self._word_char_spans = None
                self._word_sync_sentence_id = -1
                self._current_highlight_idx = -1
                self._clear_word_highlight()
            return

        sid = int(data.get("sentence_id", -1))
        if sid == self._word_sync_sentence_id:
            return

        self._word_sync_sentence_id = sid
        self._word_sync_data = data
        sentence = str(data.get("sentence", ""))
        words = data.get("words", [])
        self._word_char_spans = self._build_word_char_spans(sentence, words)
        self._current_highlight_idx = -1

    @staticmethod
    def _is_word_char(ch):
        return ch.isalnum() or unicodedata.category(ch).startswith("M")

    def _find_word_boundary(self, text, word, start):
        if not word:
            return -1
        lower_text = text.lower()
        lower_word = word.lower()
        w_len = len(word)
        idx = lower_text.find(lower_word, start)
        while idx >= 0:
            left_ok = idx == 0 or not self._is_word_char(text[idx - 1])
            right_pos = idx + w_len
            right_ok = right_pos >= len(text) or not self._is_word_char(text[right_pos])
            if left_ok and right_ok:
                return idx
            idx = lower_text.find(lower_word, idx + 1)
        return -1

    def _find_sentence_offset(self, plain, sentence):
        if not sentence:
            return -1
        idx = plain.find(sentence)
        if idx >= 0:
            return idx
        for n in (40, 30, 20, 12):
            if len(sentence) < n:
                continue
            prefix = sentence[:n]
            idx = plain.find(prefix)
            if idx >= 0:
                return idx
        words = sentence.split()[:5]
        for k in (5, 4, 3):
            if len(words) < k:
                continue
            prefix = " ".join(words[:k])
            idx = plain.find(prefix)
            if idx >= 0:
                return idx
        return -1

    def _build_word_char_spans(self, sentence, words):
        if not sentence or not words:
            return None
        if self._cached_plain_text is None:
            try:
                self._cached_plain_text = self.text_browser.toPlainText()
            except Exception:
                self._cached_plain_text = ""
        plain = self._cached_plain_text
        if not plain:
            return None
        offset = self._find_sentence_offset(plain, sentence)
        if offset < 0:
            return None
        spans = [None] * len(words)
        pos = offset
        for i, w_obj in enumerate(words):
            w_text = str(w_obj.get("w", "")).strip()
            if not w_text:
                continue
            found = self._find_word_boundary(plain, w_text, pos)
            matched_len = len(w_text)
            if found < 0:
                stripped = w_text.strip(".,!?;:\"'()[]{}…।॥")
                if stripped and stripped != w_text:
                    found = self._find_word_boundary(plain, stripped, pos)
                    matched_len = len(stripped)
            if found >= 0:
                spans[i] = (found, found + matched_len)
                pos = found + matched_len
        return spans if any(s is not None for s in spans) else None

    def _tick_word_highlight(self):
        if not self.tts_is_speaking or self._word_sync_data is None:
            return
        spans = self._word_char_spans
        if spans is None:
            return
        words = self._word_sync_data.get("words", [])
        if not words or len(spans) != len(words):
            return
        start_ts = float(self._word_sync_data.get("audio_start_ts", 0))
        duration = float(self._word_sync_data.get("duration", 0))
        elapsed = time.time() - start_ts
        if elapsed < 0:
            return
        if elapsed > duration + 0.25:
            if self._current_highlight_idx != -1:
                self._current_highlight_idx = -1
                self._clear_word_highlight()
            return
        idx = -1
        for i in range(len(words) - 1, -1, -1):
            if float(words[i].get("s", 0)) <= elapsed:
                idx = i
                break
        if idx == self._current_highlight_idx:
            return
        self._current_highlight_idx = idx
        if idx < 0 or spans[idx] is None:
            self._clear_word_highlight()
            return
        span = spans[idx]
        try:
            doc = self.text_browser.document()
            if doc is None:
                return
            cursor = QTextCursor(doc)
            cursor.setPosition(span[0])
            cursor.setPosition(span[1], QTextCursor.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(255, 255, 255, 255))
            sel = QTextEdit.ExtraSelection()
            sel.cursor = cursor
            sel.format = fmt
            self.text_browser.setExtraSelections([sel])

            scrollbar = self.text_browser.verticalScrollBar()
            if scrollbar.maximum() > 0 and self.auto_scroll_enabled:
                rect = self.text_browser.cursorRect(cursor)
                vp_h = self.text_browser.viewport().height()
                if rect.bottom() > vp_h * 0.78:
                    delta = rect.bottom() - vp_h * 0.62
                    target_v = min(scrollbar.maximum(), int(scrollbar.value() + delta))
                    scrollbar.setValue(target_v)
                    self._smooth_scroll_y = float(target_v)
        except Exception:
            pass

    def _clear_word_highlight(self):
        self._current_highlight_idx = -1
        try:
            if self.text_browser is not None:
                self.text_browser.setExtraSelections([])
        except Exception:
            pass

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if hasattr(self, "preview_overlay") and self.preview_overlay.isVisible():
                self.preview_overlay.close_preview()
                event.accept()
                return
            self.fade_out(stop_tts=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def start_animations(self, from_handoff: bool = False):
        if self.out_anim_group is not None and self.out_anim_group.state() == QParallelAnimationGroup.Running:
            self.out_anim_group.stop()

        self.is_fading_out = False
        self._sync_screen_bounds()
        if not self.master_timer.isActive():
            self._last_tick = time.perf_counter()
            self.master_timer.start()

        target_rect = self._compute_rect(self.current_width, self.current_height)
        start_y_offset = 0 if from_handoff else -14
        start_pos = QPoint(target_rect.x(), target_rect.y() + start_y_offset)

        self.setGeometry(QRect(start_pos.x(), start_pos.y(), target_rect.width(), target_rect.height()))
        self.show()
        self._apply_win32_flags()
        self.raise_()
        self.status_orb.set_state(self.current_rgb, self.glow_phase, "idle")
        self.check_tts_status()

        if self.anim_group is not None and self.anim_group.state() == QParallelAnimationGroup.Running:
            self.anim_group.stop()

        self.anim_group = QParallelAnimationGroup(self)

        fade_in = QPropertyAnimation(self, b"windowOpacity")
        fade_in.setDuration(170 if from_handoff else 210)
        fade_in.setStartValue(self.windowOpacity())
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(QEasingCurve.OutCubic)
        self.anim_group.addAnimation(fade_in)

        if not from_handoff:
            slide_down = QPropertyAnimation(self, b"pos")
            slide_down.setDuration(250)
            slide_down.setStartValue(start_pos)
            slide_down.setEndValue(QPoint(target_rect.x(), target_rect.y()))
            slide_down.setEasingCurve(QEasingCurve.OutQuint)
            self.anim_group.addAnimation(slide_down)

        self.anim_group.start()

    def on_status_file_changed(self, path):
        if os.path.basename(path) == os.path.basename(TTS_STATUS_FILE):
            QTimer.singleShot(6, self.check_tts_status)
            if self.file_watcher is not None and os.path.exists(TTS_STATUS_FILE) and TTS_STATUS_FILE not in self.file_watcher.files():
                self.file_watcher.addPath(TTS_STATUS_FILE)
            return

        QTimer.singleShot(6, self.check_status_file)
        if self.file_watcher is not None and os.path.exists(TYPING_STATUS_FILE) and TYPING_STATUS_FILE not in self.file_watcher.files():
            self.file_watcher.addPath(TYPING_STATUS_FILE)

    def _extract_emotion_and_clean(self, raw_text):
        match = re.match(r"^\s*\[([a-zA-Z_ -]{2,20})\]\s*", str(raw_text or ""))
        if match:
            mood = match.group(1).strip().capitalize()
            cleaned = raw_text[match.end():]
            return mood, cleaned
        return "", str(raw_text or "")

    def check_status_file(self):
        self._read_json_nonblocking(TYPING_STATUS_FILE, self._apply_status_file_data)

    def process_typing_update(self, data: dict, handoff_rect=None):
        if not isinstance(data, dict):
            return
        new_status = str(data.get("status") or "idle").strip().lower()
        new_text = str(data.get("text") or "")
        immediate = bool(data.get("immediate", False))

        if new_status in ("idle", "hide"):
            self.hide_popup(immediate=immediate, stop_tts=False)
            return

        was_inactive = (not self.isVisible()) or self.is_fading_out or self.windowOpacity() < 0.1
        from_handoff = False
        if was_inactive:
            self._last_rendered_html = ""
            self.current_raw_text = ""
            self._has_rich_media_or_code = False
            self.idle_elapsed = 0.0
            self.auto_scroll_enabled = True
            self._sync_screen_bounds()
            desired_w = self._choose_target_width(new_text)
            self.target_width = desired_w

            if isinstance(handoff_rect, QRect) and handoff_rect.width() >= 300 and handoff_rect.height() >= 120:
                from_handoff = True
                self.custom_pos = None
                self._anchor_center_x = float(handoff_rect.center().x())
                self._anchor_top_y = float(handoff_rect.top())
                self.current_width = float(handoff_rect.width())
                self.current_height = float(max(self.padding_h, min(handoff_rect.height(), self.max_allowed_height)))
                self.target_height = int(round(self.current_height))
            else:
                self._anchor_center_x = None
                self._anchor_top_y = None
                self.current_width = float(desired_w)
                self.current_height = float(self.padding_h)
                self.target_height = self.padding_h
            self._width_velocity = 0.0
            self._height_velocity = 0.0

        self._apply_status_file_data(
            {"status": new_status, "text": new_text},
            from_handoff=from_handoff,
        )

    def _apply_status_file_data(self, data, from_handoff: bool = False):
        new_text = str(data.get("text", ""))
        new_status = str(data.get("status", "idle")).strip().lower()

        if new_status in ("idle", "hide"):
            if self.isVisible() and not self.is_fading_out:
                self.fade_out(stop_tts=False)
            return

        if new_status in ("typing", "completed"):
            self.idle_elapsed = 0.0
            if not self.isVisible() or self.is_fading_out or self.windowOpacity() < 0.1:
                self.start_animations(from_handoff=from_handoff)

        text_changed = new_text != self.current_raw_text
        status_changed = new_status != self.status

        if status_changed:
            self.status = new_status
            self.idle_elapsed = 0.0
            self._apply_mode_chrome(self._effective_visual_mode())
            if self.status == "completed":
                self.separator.pulse()
                self.text_browser.clear_Completed_Stream_Placeholders()

        if text_changed:
            self.current_raw_text = new_text
            mood, cleaned = self._extract_emotion_and_clean(new_text)
            self.clean_copy_text = cleaned
            self.target_width = self._choose_target_width(new_text)
            if mood:
                self.mood_pill.setText(mood)
                self.mood_pill.show()
            else:
                self.mood_pill.clear()
                self.mood_pill.hide()
            if not new_text.strip():
                self._last_rendered_html = ""
                self.text_browser.clear()
                self.target_height = self.padding_h
            else:
                self.render_markdown_async(new_text)
        elif status_changed and self.status == "completed" and self.current_raw_text:
            self.render_markdown_async(self.current_raw_text)

    def _retire_worker(self, w):
        if w is None:
            return
        w.is_cancelled = True
        try:
            w.finished_signal.disconnect(self.on_markdown_parsed)
        except Exception:
            pass
        if w.isRunning():
            if w not in self._retired_workers:
                self._retired_workers.append(w)
                w.finished.connect(lambda old_w=w: self._on_retired_worker_done(old_w))
        else:
            w.deleteLater()

    def _on_retired_worker_done(self, w):
        if w in self._retired_workers:
            self._retired_workers.remove(w)
        try:
            w.deleteLater()
        except Exception:
            pass

    def render_markdown_async(self, raw_text):
        self.pending_raw_text = raw_text
        self.parse_debounce_timer.start(22)

    def _execute_parse(self):
        if not self.pending_raw_text:
            return
        if self.worker is not None:
            if self.worker.isRunning():
                self._retire_worker(self.worker)
                self.worker = None
            else:
                try:
                    self.worker.deleteLater()
                except Exception:
                    pass
                self.worker = None

        rich_media_w = max(320, min(616, self._rich_width - 96))
        hr_w = max(240, min(616, int(self.target_width) - 96))
        self.text_browser.set_media_width(rich_media_w, hr_w=hr_w)

        w = ParserWorker(
            self.pending_raw_text,
            self.eng_font,
            self.hin_font,
            is_streaming=(self.status == "typing"),
            code_font=self.code_font,
            media_width=rich_media_w,
            hr_width=hr_w,
        )
        w.finished_signal.connect(self.on_markdown_parsed)
        self.worker = w
        w.start()

    def on_markdown_parsed(self, code_snippets, final_html):
        if not self.isVisible() or self.is_fading_out:
            return
        self.text_browser.code_snippets = list(code_snippets or [])
        self._has_rich_media_or_code = bool(self.text_browser.code_snippets) or ("<img " in final_html)
        if self._has_rich_media_or_code:
            self.target_width = self._rich_width

        if final_html == self._last_rendered_html:
            self.update_layout_height()
            return
        self._last_rendered_html = final_html

        scrollbar = self.text_browser.verticalScrollBar()
        prev_val = scrollbar.value()

        self.text_browser.setUpdatesEnabled(False)
        doc = self.text_browser.document()
        doc.setDocumentMargin(0.0)
        doc.setTextWidth(float(max(240, int(self.target_width) - 92)))
        self.text_browser.setHtml(final_html)
        self.text_browser.normalize_document_layout()

        self._cached_plain_text = None
        self._word_char_spans = None
        self._word_sync_sentence_id = -1
        self._current_highlight_idx = -1
        self._clear_word_highlight()
        self.update_layout_height()

        if self.target_height < self.max_allowed_height:
            scrollbar.setValue(0)
            self._smooth_scroll_y = 0.0
            self.last_scroll_value = 0
        else:
            clamped_val = min(prev_val, scrollbar.maximum())
            scrollbar.setValue(clamped_val)
            self._smooth_scroll_y = float(clamped_val)
            self.last_scroll_value = clamped_val

        self.text_browser.setUpdatesEnabled(True)

    def master_tick(self):
        now = time.perf_counter()
        dt = min(0.04, max(0.001, now - self._last_tick))
        self._last_tick = now

        if not self.embedded:
            self._poll_tick_counter += 1
            if self._poll_tick_counter >= 9:
                self._poll_tick_counter = 0
                try:
                    if os.path.exists(TYPING_STATUS_FILE):
                        mtime = os.path.getmtime(TYPING_STATUS_FILE)
                        if mtime != self._last_mtime:
                            self._last_mtime = mtime
                            self.check_status_file()
                except Exception:
                    pass

        self._tts_poll_counter += 1
        if self._tts_poll_counter >= 10:
            self._tts_poll_counter = 0
            self.check_tts_status()

        self._word_sync_poll_counter += 1
        if self._word_sync_poll_counter >= 4:
            self._word_sync_poll_counter = 0
            self._poll_word_sync()

        scrollbar = self.text_browser.verticalScrollBar()
        cur_v = scrollbar.value()
        max_v = scrollbar.maximum()

        if hasattr(self, "last_scroll_value"):
            if cur_v < self.last_scroll_value - 6:
                self.auto_scroll_enabled = False
            elif cur_v >= max_v - 16:
                self.auto_scroll_enabled = True
        else:
            self.auto_scroll_enabled = True

        effective_target_w = float(self.target_width)
        effective_target_h = float(max(self.padding_h, self.target_height))
        geom_animating = (
            abs(effective_target_w - self.current_width) > 0.4
            or abs(self._width_velocity) > 0.2
            or abs(effective_target_h - self.current_height) > 0.4
            or abs(self._height_velocity) > 0.2
        )

        if geom_animating and (self.anim_group is None or self.anim_group.state() != QParallelAnimationGroup.Running):
            self.container.set_interactive_resizing(True)
            self.current_width, self._width_velocity = _spring_step(
                self.current_width, self._width_velocity, effective_target_w, 260.0, 24.5, dt
            )
            self.current_height, self._height_velocity = _spring_step(
                self.current_height, self._height_velocity, effective_target_h, 270.0, 25.0, dt
            )
            new_rect = self._compute_rect(self.current_width, self.current_height)
            if new_rect != self.geometry():
                self.setGeometry(new_rect)
                if abs(new_rect.width() - self._last_layout_w) >= 4:
                    self._last_layout_w = new_rect.width()
                    self.update_layout_height()
        else:
            self.container.set_interactive_resizing(False)

        if effective_target_h < self.max_allowed_height:
            if cur_v != 0:
                scrollbar.setValue(0)
            self._smooth_scroll_y = 0.0
            self.last_scroll_value = 0
        elif self.auto_scroll_enabled and self.current_height >= self.max_allowed_height - 10:
            if cur_v < max_v:
                if abs(self._smooth_scroll_y - cur_v) > 4.0:
                    self._smooth_scroll_y = float(cur_v)
                step = max(1.0, (max_v - self._smooth_scroll_y) * min(1.0, dt * 15.0))
                self._smooth_scroll_y = min(float(max_v), self._smooth_scroll_y + step)
                if max_v - self._smooth_scroll_y < 1.0:
                    self._smooth_scroll_y = float(max_v)
                target_scroll_int = int(round(self._smooth_scroll_y))
                scrollbar.setValue(target_scroll_int)
                self.last_scroll_value = target_scroll_int
            else:
                self._smooth_scroll_y = float(cur_v)
                self.last_scroll_value = cur_v
        else:
            self._smooth_scroll_y = float(cur_v)
            self.last_scroll_value = cur_v

        visual_mode = self._effective_visual_mode()
        self._apply_mode_chrome(visual_mode)

        dismiss_progress = 0.0
        if (
            self.status == "completed"
            and not self.underMouse()
            and not self.tts_is_speaking
            and not self.speak_btn.speaking
            and not self.text_browser.pending_requests
        ):
            if not (hasattr(self, "preview_overlay") and self.preview_overlay.isVisible()):
                word_count = len(self.clean_copy_text.split())
                max_idle_s = 10.5 if self._has_rich_media_or_code else 7.5
                if 0 < word_count < 45:
                    self.idle_elapsed += dt
                    warn_start = max_idle_s - 2.6
                    if self.idle_elapsed > warn_start:
                        dismiss_progress = min(1.0, (self.idle_elapsed - warn_start) / 2.6)
                    if self.idle_elapsed >= max_idle_s:
                        self.fade_out(stop_tts=False)
        else:
            self.idle_elapsed = 0.0

        if self.status != self._prev_status:
            if self.status == "completed":
                self._completion_wave = 0.0
            elif self._prev_status == "completed":
                self._completion_wave = -1.0
            self._prev_status = self.status

        active_motion = visual_mode in ("typing", "speaking")
        target_energy = 1.0 if active_motion else 0.25
        self.border_energy += (target_energy - self.border_energy) * min(1.0, dt * 8.5)

        self.glow_phase = (self.glow_phase + dt * (0.68 + 1.35 * self.border_energy)) % (math.pi * 2.0)
        if active_motion:
            beam_speed = 0.72 if visual_mode == "typing" else 0.52
            self._beam_phase = (self._beam_phase + dt * beam_speed) % 1.0
            beam_val = self._beam_phase
        else:
            beam_val = -1.0

        color_rate = min(1.0, dt * 11.0)
        for idx in range(3):
            for c_i in range(3):
                diff = self.target_tri[idx][c_i] - self.current_tri[idx][c_i]
                if abs(diff) < 0.4:
                    self.current_tri[idx][c_i] = float(self.target_tri[idx][c_i])
                else:
                    self.current_tri[idx][c_i] += diff * color_rate

        self.current_rgb = [
            self.current_tri[0][0],
            self.current_tri[0][1],
            self.current_tri[0][2],
        ]

        self._breath_phase = (self._breath_phase + dt * 2.4) % (math.pi * 2.0)
        breathe = 0.5 + 0.5 * math.sin(self._breath_phase)

        if 0.0 <= self._completion_wave < 1.0:
            self._completion_wave += dt * 1.65
            if self._completion_wave >= 1.0:
                self._completion_wave = -1.0

        if self.status == "typing" and not self.clean_copy_text.strip():
            self.text_browser.viewport().update()

        tri_snapshot = tuple(tuple(col) for col in self.current_tri)
        dot_pulse = breathe if active_motion else 0.35
        self.status_live_dot.set_visual(tri_snapshot[0], dot_pulse)
        if self.footer_voice_dot.isVisible():
            self.footer_voice_dot.set_visual(tri_snapshot[0], breathe)

        self.status_orb.set_state(self.current_rgb, self.glow_phase, "idle")
        self.speak_btn.set_accent(tri_snapshot, self.glow_phase)
        self.copy_btn.set_tri_colors(tri_snapshot)
        self.separator.set_tri_colors(tri_snapshot)
        self.separator.tick(dt, active=active_motion)
        self.container.update_visuals(
            self.current_rgb,
            self.glow_phase,
            tri_colors=tri_snapshot,
            border_energy=self.border_energy,
            beam_phase=beam_val,
            completion_wave=self._completion_wave,
            dismiss_progress=dismiss_progress,
        )

    def update_layout_height(self):
        doc = self.text_browser.document()
        if doc is None:
            return
        doc.setDocumentMargin(0.0)
        exact_text_w = float(max(240, int(self.target_width) - 92))
        if abs(doc.textWidth() - exact_text_w) > 0.5:
            doc.setTextWidth(exact_text_w)

        doc_height = int(math.ceil(doc.size().height()))
        desired_h = doc_height + self.chrome_height

        if hasattr(self, "preview_overlay") and self.preview_overlay.isVisible():
            desired_h = max(desired_h, min(540, self.max_allowed_height))

        new_target = max(self.padding_h, min(desired_h, self.max_allowed_height))
        if abs(new_target - self.target_height) >= 1:
            self.target_height = new_target

    def _finalize_hidden(self):
        self.is_fading_out = False
        self.status = "idle"
        self.idle_elapsed = 0.0
        self.current_raw_text = ""
        self.clean_copy_text = ""
        self.pending_raw_text = ""
        self._last_rendered_html = ""
        self._has_rich_media_or_code = False
        self._anchor_center_x = None
        self._anchor_top_y = None
        self.custom_pos = None
        self._completion_wave = -1.0
        self._prev_status = ""

        if self.master_timer.isActive():
            self.master_timer.stop()
        if self._word_highlight_timer.isActive():
            self._word_highlight_timer.stop()
        if self.parse_debounce_timer.isActive():
            self.parse_debounce_timer.stop()
        self._clear_word_highlight()
        self.status_orb.stop_animation()
        self.text_browser.pause_animations()
        self.container.set_interactive_resizing(False)

        if hasattr(self, "preview_overlay") and self.preview_overlay.isVisible():
            self.preview_overlay.hide()

        if self.embedded:
            self.setWindowOpacity(0.0)
            self.hide()
        else:
            QApplication.quit()

    def _on_fade_out_finished(self):
        if self.is_fading_out:
            self._finalize_hidden()

    def hide_popup(self, immediate: bool = False, stop_tts: bool = False):
        if stop_tts and (self.tts_is_speaking or self.speak_btn.speaking):
            self._write_tts_command("stop")
        if immediate:
            if self.anim_group is not None and self.anim_group.state() == QParallelAnimationGroup.Running:
                self.anim_group.stop()
            if self.out_anim_group is not None and self.out_anim_group.state() == QParallelAnimationGroup.Running:
                self.out_anim_group.stop()
            self._finalize_hidden()
            return
        self.fade_out(stop_tts=stop_tts)

    def fade_out(self, stop_tts=False):
        if not self.isVisible() or self.is_fading_out:
            return
        self.is_fading_out = True

        if self.anim_group is not None and self.anim_group.state() == QParallelAnimationGroup.Running:
            self.anim_group.stop()

        if stop_tts and (self.tts_is_speaking or self.speak_btn.speaking):
            self._write_tts_command("stop")

        self._word_highlight_timer.stop()
        self._clear_word_highlight()
        self.master_timer.stop()
        self.parse_debounce_timer.stop()
        self.status_orb.stop_animation()

        self.out_anim_group = QParallelAnimationGroup(self)

        fade_out = QPropertyAnimation(self, b"windowOpacity")
        fade_out.setDuration(190)
        fade_out.setStartValue(self.windowOpacity())
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.InOutQuad)

        slide_up = QPropertyAnimation(self, b"pos")
        slide_up.setDuration(210)
        slide_up.setStartValue(self.pos())
        slide_up.setEndValue(QPoint(self.x(), self.y() - 14))
        slide_up.setEasingCurve(QEasingCurve.InCubic)

        self.out_anim_group.addAnimation(fade_out)
        self.out_anim_group.addAnimation(slide_up)
        self.out_anim_group.finished.connect(self._on_fade_out_finished)
        self.out_anim_group.start()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self.anim_group is not None and self.anim_group.state() == QParallelAnimationGroup.Running:
            self.anim_group.stop()
        if self.out_anim_group is not None and self.out_anim_group.state() == QParallelAnimationGroup.Running:
            self.out_anim_group.stop()
        if self.master_timer.isActive():
            self.master_timer.stop()
        if self._word_highlight_timer.isActive():
            self._word_highlight_timer.stop()
        if self.parse_debounce_timer.isActive():
            self.parse_debounce_timer.stop()
        self.status_orb.stop_animation()
        self.text_browser.abort_pending_requests()
        if self.worker is not None:
            self.worker.is_cancelled = True
            if self.worker.isRunning():
                self.worker.wait(250)
        for old_w in list(self._retired_workers):
            old_w.is_cancelled = True
            if old_w.isRunning():
                old_w.wait(150)
        self._retired_workers.clear()
        self.hide()

    def closeEvent(self, event):
        self.stop_all()
        super().closeEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self.oldPos = event.globalPos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.oldPos is not None and (event.buttons() & Qt.LeftButton):
            delta = QPoint(event.globalPos() - self.oldPos)
            new_pos = QPoint(self.x() + delta.x(), self.y() + delta.y())
            self.move(new_pos)
            self.custom_pos = new_pos
            self._anchor_center_x = None
            self._anchor_top_y = None
            self.oldPos = event.globalPos()
            event.accept()

    def mouseReleaseEvent(self, event):
        self.setCursor(Qt.ArrowCursor)
        self.oldPos = None
        event.accept()
