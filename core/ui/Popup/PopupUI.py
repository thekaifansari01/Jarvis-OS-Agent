import math
import os
import re
import json
import time

os.environ["QT_LOGGING_RULES"] = "qt.qpa.window=false;qt.text.font.db=false;default.warning=false"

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
    QFont, QColor, QFontDatabase, QPainter, QPainterPath,
    QLinearGradient, QRadialGradient, QPen, QPixmap,
    QTextCursor, QTextCharFormat, QDesktopServices, QRegion
)
from PyQt5.QtSvg import QSvgRenderer

from AsyncBrowser import AsyncTextBrowser
from TextParser import ParserWorker

TYPING_STATUS_FILE = "Data/typing_status.json"
TTS_STATUS_FILE = "Data/tts_status.json"
TTS_COMMAND_FILE = "Data/tts_command.json"
TTS_WORD_SYNC_FILE = "Data/tts_word_sync.json"

_TRI_PALETTES = {
    "typing": ((191, 90, 242), (99, 102, 241), (0, 212, 255)),
    "speaking": ((0, 240, 255), (56, 189, 248), (168, 85, 247)),
    "completed": ((0, 240, 255), (0, 102, 255), (168, 85, 247)),
    "idle": ((0, 240, 255), (0, 102, 255), (168, 85, 247)),
}

_JARVIS_IDLE_PATHS_RAW = (
    "M168 24 L348 14 Q298 44 252 60 L204 92 L168 24 Z",
    "M348 14 C338 72 338 176 340 272 L298 232 L298 136 L260 186 L260 92 L302 58 C314 38 330 24 348 14 Z",
    "M172 110 C84 94 12 152 12 232 C12 310 70 350 132 346 C76 330 38 286 38 230 C38 164 98 118 172 110 Z",
    "M128 326 C74 322 46 280 46 230 C46 156 98 112 156 114 C194 115 224 138 258 172 L352 266 C392 306 434 300 456 266 C446 314 402 344 352 328 C316 316 288 288 216 214 C188 186 168 164 146 160 C104 154 78 188 78 230 C78 274 100 308 128 326 Z",
    "M346 114 C420 94 500 150 500 228 C500 302 448 354 386 348 C442 336 476 292 476 228 C476 164 412 122 346 138 L346 168 C402 152 450 184 450 236 C450 290 416 326 370 332 C410 318 432 284 432 236 C432 192 396 170 346 184 Z",
    "M228 234 L256 262 L176 346 C176 392 204 414 234 408 C256 404 260 378 260 342 L260 276 L300 314 L336 342 C332 422 282 478 216 478 C154 478 110 426 108 352 Z",
)

_SVG_TOKEN_RE = re.compile(r"[MLQCZmlqcz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
_IDLE_QPATHS = None


def _parse_svg_path(d: str) -> QPainterPath:
    tokens = _SVG_TOKEN_RE.findall(d)
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    cmd = ""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                path.closeSubpath()
            continue
        if cmd == "M":
            x, y = float(tokens[i]), float(tokens[i + 1])
            path.moveTo(x, y)
            cmd = "L"
            i += 2
        elif cmd == "L":
            x, y = float(tokens[i]), float(tokens[i + 1])
            path.lineTo(x, y)
            i += 2
        elif cmd == "Q":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            x, y = float(tokens[i + 2]), float(tokens[i + 3])
            path.quadTo(cx, cy, x, y)
            i += 4
        elif cmd == "C":
            c1x, c1y = float(tokens[i]), float(tokens[i + 1])
            c2x, c2y = float(tokens[i + 2]), float(tokens[i + 3])
            x, y = float(tokens[i + 4]), float(tokens[i + 5])
            path.cubicTo(c1x, c1y, c2x, c2y, x, y)
            i += 6
        else:
            i += 1
    return path


def _get_idle_qpaths():
    global _IDLE_QPATHS
    if _IDLE_QPATHS is None:
        _IDLE_QPATHS = tuple(_parse_svg_path(d) for d in _JARVIS_IDLE_PATHS_RAW)
    return _IDLE_QPATHS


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


class StatusOrb(QWidget):
    _ORB_SIZE = 32

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self._ORB_SIZE, self._ORB_SIZE)
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.mode = "typing"
        self._scale = 1.0
        self._anim_phase = 0.0
        self._sheen_phase = 0.0
        self._sheen_x = -560.0
        self._sheen_op = 0.40
        self._last_time = time.perf_counter()
        self._buf = None
        self._buf_key = None
        _get_idle_qpaths()

    def set_state(self, tri_colors, mode):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_time))
        self._last_time = now

        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )
        self.mode = mode

        if mode == "typing":
            motion_speed = 1.45
            sheen_speed = 0.46
            sheen_peak = 0.54
        elif mode == "speaking":
            motion_speed = 1.28
            sheen_speed = 0.40
            sheen_peak = 0.48
        else:
            motion_speed = 1.0
            sheen_speed = 0.24
            sheen_peak = 0.36

        self._anim_phase = (self._anim_phase + dt * motion_speed) % (math.pi * 40.0)
        self._sheen_phase = (self._sheen_phase + sheen_speed * dt) % 1.45
        sheen_progress = min(1.0, self._sheen_phase / 0.85)
        self._sheen_x = -560.0 + sheen_progress * 1240.0
        self._sheen_op = sheen_peak if self._sheen_phase < 0.85 else 0.0
        self.update()

    @pyqtProperty(float)
    def orbScale(self):
        return self._scale

    @orbScale.setter
    def orbScale(self, val):
        self._scale = val
        self.update()

    def _ensure_buffer(self, dpr: float):
        w = self.width()
        h = self.height()
        key = (w, h, dpr)
        if self._buf is None or self._buf_key != key:
            px_w = max(1, int(round(w * dpr)))
            px_h = max(1, int(round(h * dpr)))
            buf = QPixmap(px_w, px_h)
            buf.setDevicePixelRatio(dpr)
            self._buf = buf
            self._buf_key = key
        self._buf.fill(Qt.transparent)
        return self._buf

    def paintEvent(self, event):
        if self._scale <= 0.005:
            return
        w = self.width()
        h = self.height()
        if w <= 2 or h <= 2:
            return

        dpr = self.devicePixelRatioF()
        buf = self._ensure_buffer(dpr)
        bp = QPainter(buf)
        bp.setRenderHint(QPainter.Antialiasing, True)

        scale_f = min(w, h) / 512.0
        bp.scale(scale_f, scale_f)

        c0, c1, c2 = self.tri_colors
        q0 = QColor(c0[0], c0[1], c0[2])
        q1 = QColor(c1[0], c1[1], c1[2])
        q2 = QColor(c2[0], c2[1], c2[2])

        g1 = QLinearGradient(16.0, 16.0, 496.0, 496.0)
        g1.setColorAt(0.0, q0)
        g1.setColorAt(0.52, q1)
        g1.setColorAt(1.0, q2)

        g2 = QLinearGradient(496.0, 16.0, 16.0, 496.0)
        g2.setColorAt(0.0, q2)
        g2.setColorAt(0.52, q1)
        g2.setColorAt(1.0, q0)

        p = self._anim_phase
        dy = math.sin(p * 1.4) * 5.2
        wv = math.sin(p * 1.65)
        cv = (1.0 - math.cos(p * 1.65)) * 0.5

        transforms = (
            (256.0, 52.0, 1.0, 1.0, wv * 1.8, dy - cv * 2.4),
            (304.0, 144.0, 1.0, 1.0, cv * 1.5, dy),
            (92.0, 228.0, 1.0 + 0.018 * wv, 1.0 + 0.018 * wv, -wv * 2.8, dy),
            (256.0, 228.0, 1.0 + 0.014 * cv, 1.0 + 0.014 * cv, 0.0, dy),
            (420.0, 228.0, 1.0 - 0.018 * wv, 1.0 - 0.018 * wv, wv * 2.8, dy),
            (222.0, 356.0, 1.0, 1.0, 0.0, dy + math.sin(p * 1.4 + 0.55) * 2.4),
        )

        stroke_pen = QPen(QColor(6, 8, 18, 150), 3.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        bp.setPen(stroke_pen)

        paths = _get_idle_qpaths()
        for idx, path in enumerate(paths):
            cx, cy, sx, sy, tx, ty = transforms[idx]
            bp.save()
            bp.translate(cx + tx, cy + ty)
            if abs(sx - 1.0) > 1e-5 or abs(sy - 1.0) > 1e-5:
                bp.scale(sx, sy)
            bp.translate(-cx, -cy)
            bp.setBrush(g1 if idx % 2 == 0 else g2)
            bp.drawPath(path)
            bp.restore()

        if self._sheen_op > 0.001:
            bp.setCompositionMode(QPainter.CompositionMode_SourceAtop)
            bp.setPen(Qt.NoPen)
            bp.save()
            bp.translate(self._sheen_x, 0.0)
            bp.translate(256.0, 256.0)
            bp.rotate(28.0)
            bp.translate(-256.0, -256.0)
            sheen_grad = QLinearGradient(-160.0, 0.0, 10.0, 0.0)
            peak_a = max(0, min(255, int(round(255.0 * 0.78 * self._sheen_op))))
            sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            sheen_grad.setColorAt(0.5, QColor(255, 255, 255, peak_a))
            sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            bp.setBrush(sheen_grad)
            bp.drawRect(QRectF(-160.0, -90.0, 170.0, 700.0))
            bp.restore()

        bp.end()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if abs(self._scale - 1.0) > 0.001:
            cx, cy = w * 0.5, h * 0.5
            painter.translate(cx, cy)
            painter.scale(self._scale, self._scale)
            painter.translate(-cx, -cy)
        painter.drawPixmap(0, 0, buf)
        painter.end()


class AnimatedSeparator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.phase = 0.0
        self.intensity = 0.0

    def set_tri_colors(self, tri_colors):
        if tri_colors is not None and len(tri_colors) == 3:
            self.tri_colors = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )

    def tick(self, active=False):
        speed = 0.011 if active else 0.0045
        self.phase = (self.phase + speed) % 1.0
        if self.intensity > 0.005:
            self.intensity *= 0.96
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
        c0, c1, c2 = self.tri_colors
        painter = QPainter(self)
        painter.setPen(Qt.NoPen)

        base = QLinearGradient(0.0, 0.0, w, 0.0)
        base.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        base.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], int(85 + 75 * self.intensity)))
        base.setColorAt(0.48, QColor(c1[0], c1[1], c1[2], int(56 + 65 * self.intensity)))
        base.setColorAt(0.84, QColor(c2[0], c2[1], c2[2], int(46 + 55 * self.intensity)))
        base.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(base)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))

        pos = self.phase
        peak_a = int(52 + 150 * self.intensity)
        span = 0.16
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
        grad.setColorAt(0.18, QColor(255, 255, 255, 18))
        grad.setColorAt(0.50, QColor(255, 255, 255, 26))
        grad.setColorAt(0.82, QColor(255, 255, 255, 18))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(grad)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))
        painter.end()


class IslandContainer(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.phase = 0.0
        self.border_energy = 1.0
        self.dismiss_progress = 0.0
        self.breathe = 0.0
        self.completion_wave = -1.0
        self._entry_scale = 1.0
        self.corner_radius = 24.0

        self._static_pixmap = None
        self._static_size = None
        self._static_bucket = None
        self._static_dpr = 1.0
        self._fast_resize = False

        self._sheen_cycle = 0.0
        self._was_sheening = False
        self._last_tick = time.perf_counter()

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def set_fast_resize(self, active: bool):
        active = bool(active)
        if self._fast_resize != active:
            self._fast_resize = active
            if not active:
                self._static_pixmap = None
                self.update()

    def _tri_bucket(self, tri_colors=None):
        src = tri_colors if tri_colors is not None else self.tri_colors
        return tuple(
            tuple((int(c) // 16) * 16 for c in col)
            for col in src
        )

    def _perimeter_region(self):
        w, h = self.width(), self.height()
        if w <= 110 or h <= 110:
            return QRegion(self.rect())
        inner_exclude = QRect(38, 36, max(1, w - 76), max(1, h - 76))
        region = QRegion(self.rect()) - QRegion(inner_exclude)
        region += QRect(10, 8, min(148, w - 20), min(86, h - 16))
        return region

    def update_visuals(
        self,
        tri_colors,
        phase,
        border_energy=1.0,
        dismiss_progress=0.0,
        breathe=0.0,
        completion_wave=-1.0,
    ):
        now = time.perf_counter()
        dt = min(0.06, max(0.001, now - self._last_tick))
        self._last_tick = now
        self._sheen_cycle = (self._sheen_cycle + dt * 0.14) % 1.0

        if tri_colors is not None and len(tri_colors) == 3:
            new_tri = tuple(
                tuple(max(0, min(255, int(round(c)))) for c in col)
                for col in tri_colors
            )
        else:
            new_tri = self.tri_colors

        bucket_changed = self._tri_bucket(new_tri) != self._static_bucket
        self.tri_colors = new_tri
        self.phase = phase
        self.border_energy = max(0.0, min(1.0, float(border_energy)))
        self.dismiss_progress = max(0.0, min(1.0, float(dismiss_progress)))
        self.breathe = breathe
        self.completion_wave = completion_wave

        sheening = self._sheen_cycle < 0.18
        needs_full = (
            bucket_changed
            or self._static_size != self.size()
            or self._fast_resize
            or abs(self._entry_scale - 1.0) > 0.001
            or sheening
            or self._was_sheening
            or self.completion_wave >= 0.0
        )
        self._was_sheening = sheening
        if needs_full:
            self.update()
        else:
            self.update(self._perimeter_region())

    @pyqtProperty(float)
    def entryScale(self):
        return self._entry_scale

    @entryScale.setter
    def entryScale(self, val):
        self._entry_scale = val
        self.update()

    def _draw_static_layers(self, painter, size, bucket, fast_mode=False):
        rect = QRectF(0.0, 0.0, float(size.width()), float(size.height()))
        island_rect = rect.adjusted(10.0, 8.0, -10.0, -12.0)
        radius = self.corner_radius
        c0, c1, c2 = bucket

        if fast_mode:
            shadow_rect = island_rect.adjusted(2.0, 3.0, -2.0, 5.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 50))
            painter.drawRoundedRect(shadow_rect, radius, radius)
        else:
            for offset, alpha in [(8, 8), (6, 14), (4, 22), (2, 32), (1, 44)]:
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
        bg_grad.setColorAt(0.22, QColor(12, 14, 21, 252))
        bg_grad.setColorAt(0.68, QColor(8, 9, 15, 254))
        bg_grad.setColorAt(1.0, QColor(5, 6, 10, 255))
        painter.setBrush(bg_grad)
        painter.drawRect(island_rect)

        header_h = min(60.0, island_rect.height())
        header_band = QRectF(island_rect.left(), island_rect.top(), island_rect.width(), header_h)
        header_sheen = QLinearGradient(header_band.topLeft(), header_band.bottomLeft())
        header_sheen.setColorAt(0.0, QColor(255, 255, 255, 15))
        header_sheen.setColorAt(0.45, QColor(255, 255, 255, 4))
        header_sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(header_sheen)
        painter.drawRect(header_band)

        orb_center = QPointF(island_rect.left() + 40.0, island_rect.top() + 31.0)
        orb_halo = QRadialGradient(orb_center, min(260.0, max(150.0, island_rect.width() * 0.42)))
        orb_halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 50))
        orb_halo.setColorAt(0.32, QColor(c1[0], c1[1], c1[2], 22))
        orb_halo.setColorAt(0.68, QColor(c2[0], c2[1], c2[2], 7))
        orb_halo.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(orb_halo)
        painter.drawRect(island_rect)

        top_right_bloom = QRadialGradient(
            QPointF(island_rect.right() - 56.0, island_rect.top() + 22.0),
            min(210.0, island_rect.width() * 0.34),
        )
        top_right_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 20))
        top_right_bloom.setColorAt(0.52, QColor(c1[0], c1[1], c1[2], 7))
        top_right_bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(top_right_bloom)
        painter.drawRect(island_rect)

        bottom_bloom = QRadialGradient(
            QPointF(island_rect.right() - 34.0, island_rect.bottom() - 14.0),
            min(240.0, max(120.0, island_rect.width() * 0.34)),
        )
        bottom_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 18))
        bottom_bloom.setColorAt(0.55, QColor(c1[0], c1[1], c1[2], 6))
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
        shine_grad.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], 128))
        shine_grad.setColorAt(0.46, QColor(255, 255, 255, 114))
        shine_grad.setColorAt(0.84, QColor(c2[0], c2[1], c2[2], 78))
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
        b_glint_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 30))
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
        px_w = max(1, int(round(current_size.width() * dpr)))
        px_h = max(1, int(round(current_size.height() * dpr)))
        pixmap = QPixmap(px_w, px_h)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing, True)
        self._draw_static_layers(p, current_size, current_bucket, fast_mode=False)
        p.end()
        self._static_pixmap = pixmap
        self._static_size = current_size
        self._static_bucket = current_bucket
        self._static_dpr = dpr
        return True

    def paintEvent(self, event):
        current_size = self.size()
        if current_size.width() <= 0 or current_size.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRegion(event.region())

        rect = QRectF(self.rect())
        if abs(self._entry_scale - 1.0) > 0.001:
            ccx, ccy = rect.center().x(), rect.center().y()
            painter.translate(ccx, ccy)
            painter.scale(self._entry_scale, self._entry_scale)
            painter.translate(-ccx, -ccy)

        if self._fast_resize:
            self._draw_static_layers(painter, current_size, self._tri_bucket(), fast_mode=True)
        else:
            if not self._ensure_static():
                painter.end()
                return
            painter.drawPixmap(0, 0, self._static_pixmap)

        island_rect = rect.adjusted(10.0, 8.0, -10.0, -12.0)
        radius = self.corner_radius
        c0, c1, c2 = self.tri_colors
        energy = self.border_energy

        if not self._fast_resize:
            clip_path = QPainterPath()
            clip_path.addRoundedRect(island_rect, radius, radius)
            painter.save()
            painter.setClipPath(clip_path, Qt.IntersectClip)
            painter.setPen(Qt.NoPen)

            orb_pulse = QRadialGradient(
                QPointF(island_rect.left() + 40.0, island_rect.top() + 31.0),
                90.0,
            )
            orb_pulse.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(22 + 22 * self.breathe + 12 * energy)))
            orb_pulse.setColorAt(0.52, QColor(c1[0], c1[1], c1[2], int(8 + 8 * self.breathe)))
            orb_pulse.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(orb_pulse)
            painter.drawRect(QRectF(island_rect.left(), island_rect.top(), 144.0, 84.0))

            if self._sheen_cycle < 0.18:
                sheen_p = self._sheen_cycle / 0.18
                sheen_ease = sheen_p * sheen_p * (3.0 - 2.0 * sheen_p)
                sheen_w = max(120.0, island_rect.width() * 0.20)
                sheen_x = island_rect.left() - sheen_w + sheen_ease * (island_rect.width() + sheen_w * 2.0)
                sheen_env = math.sin(sheen_p * math.pi)
                peak_a = max(0, min(255, int(15.0 * sheen_env)))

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

            if 0.0 <= self.completion_wave < 1.0:
                cw = self.completion_wave
                cw_ease = cw * cw * (3.0 - 2.0 * cw)
                cw_env = math.sin(cw * math.pi)
                band_w = island_rect.width() * 0.42
                band_x = island_rect.left() - band_w + cw_ease * (island_rect.width() + band_w * 2.0)
                top_wave = QLinearGradient(band_x, island_rect.top(), band_x + band_w, island_rect.top())
                top_wave.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
                top_wave.setColorAt(0.5, QColor(255, 255, 255, int(195 * cw_env)))
                top_wave.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
                painter.setBrush(top_wave)
                painter.drawRect(QRectF(island_rect.left() + 14.0, island_rect.top() + 0.8, island_rect.width() - 28.0, 2.0))

            side_h = min(40.0, max(16.0, island_rect.height() * 0.22))
            left_glint = QRectF(island_rect.left() + 1.4, island_rect.center().y() - side_h * 0.5, 1.4, side_h)
            lg_grad = QLinearGradient(left_glint.topLeft(), left_glint.bottomLeft())
            lg_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            lg_grad.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], int(58 + 42 * self.breathe)))
            lg_grad.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setBrush(lg_grad)
            painter.drawRoundedRect(left_glint, 0.7, 0.7)

            right_glint = QRectF(island_rect.right() - 2.8, island_rect.center().y() - side_h * 0.5, 1.4, side_h)
            rg_grad = QLinearGradient(right_glint.topLeft(), right_glint.bottomLeft())
            rg_grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
            rg_grad.setColorAt(0.5, QColor(c2[0], c2[1], c2[2], int(50 + 40 * (1.0 - self.breathe))))
            rg_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(rg_grad)
            painter.drawRoundedRect(right_glint, 0.7, 0.7)

            if self.dismiss_progress > 0.01:
                rem = 1.0 - self.dismiss_progress
                bar_max_w = island_rect.width() - 60.0
                bar_w = max(0.0, bar_max_w * rem)
                bar_h = 2.0
                center_x = island_rect.center().x()
                bar_rect = QRectF(center_x - bar_w * 0.5, island_rect.bottom() - 3.4, bar_w, bar_h)

                bar_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
                bar_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 120))
                bar_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 210))
                bar_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 235))
                painter.setBrush(bar_grad)
                painter.drawRoundedRect(bar_rect, 1.0, 1.0)

                head_glow = QRadialGradient(QPointF(bar_rect.right(), bar_rect.center().y()), 6.0)
                head_glow.setColorAt(0.0, QColor(255, 255, 255, 230))
                head_glow.setColorAt(0.45, QColor(c0[0], c0[1], c0[2], 140))
                head_glow.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
                painter.setBrush(head_glow)
                painter.drawEllipse(QPointF(bar_rect.right(), bar_rect.center().y()), 6.0, 6.0)

            painter.restore()

        cx = island_rect.center().x()
        cy = island_rect.center().y()
        span = max(island_rect.width(), island_rect.height()) * 0.68
        dx = math.cos(self.phase) * span
        dy = math.sin(self.phase) * span

        halo_a0 = int(34 + 22 * energy)
        halo_a1 = int(16 + 12 * energy)
        halo_a2 = int(30 + 20 * energy)
        halo_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        halo_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], halo_a0))
        halo_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], halo_a1))
        halo_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], halo_a2))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(halo_grad, 2.5))
        painter.drawRoundedRect(
            island_rect.adjusted(0.65, 0.65, -0.65, -0.65), radius, radius
        )

        border_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        border_grad.setColorAt(0.0, QColor(255, 255, 255, int(118 + 38 * energy)))
        border_grad.setColorAt(0.20, QColor(c0[0], c0[1], c0[2], int(165 + 60 * energy)))
        border_grad.setColorAt(0.48, QColor(c1[0], c1[1], c1[2], int(64 + 34 * energy)))
        border_grad.setColorAt(0.76, QColor(c2[0], c2[1], c2[2], int(152 + 58 * energy)))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, int(58 + 24 * energy)))
        painter.setPen(QPen(border_grad, 1.25))
        painter.drawRoundedRect(
            island_rect.adjusted(0.65, 0.65, -0.65, -0.65), radius, radius
        )

        inner_rect = island_rect.adjusted(1.85, 1.85, -1.85, -1.85)
        bevel_grad = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
        bevel_grad.setColorAt(0.0, QColor(255, 255, 255, 34))
        bevel_grad.setColorAt(0.28, QColor(c0[0], c0[1], c0[2], 26))
        bevel_grad.setColorAt(0.72, QColor(255, 255, 255, 6))
        bevel_grad.setColorAt(1.0, QColor(0, 0, 0, 44))
        painter.setPen(QPen(bevel_grad, 0.85))
        painter.drawRoundedRect(inner_rect, radius - 1.85, radius - 1.85)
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
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self._visual_scale = 1.0
        self._scale_anim = None

        self._icon_size = 12
        self._icon_copy = _render_svg_icon(_SVG_COPY, self._icon_size, QColor(235, 242, 255))
        self._icon_check = _render_svg_icon(_SVG_CHECK, self._icon_size, QColor(110, 245, 155))

        self.hover_timer = QTimer(self)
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

        if self._scale_anim is not None:
            self._scale_anim.stop()
        self._scale_anim = QPropertyAnimation(self, b"visualScale")
        self._scale_anim.setDuration(320)
        self._scale_anim.setKeyValueAt(0.0, 1.0)
        self._scale_anim.setKeyValueAt(0.28, 0.88)
        self._scale_anim.setKeyValueAt(0.64, 1.06)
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
            bg_grad.setColorAt(0.0, QColor(16, 185, 129, 54))
            bg_grad.setColorAt(1.0, QColor(6, 182, 212, 40))
            border_pen = QPen(QColor(52, 211, 153, 165), 1.0)
            text_col = QColor(134, 249, 184, 255)
            label = "Copied"
            icon_pix = self._icon_check
        else:
            h_a = self.hover_alpha
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, int(16 + h_a * 20)))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, int(7 + h_a * 12)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(34 + h_a * 105)))
            b_grad.setColorAt(0.5, QColor(255, 255, 255, int(24 + h_a * 42)))
            b_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(26 + h_a * 75)))
            border_pen = QPen(b_grad, 1.0)
            text_col = QColor(235, 242, 255, int(185 + h_a * 68))
            label = "Copy"
            icon_pix = self._icon_copy

        painter.setBrush(bg_grad)
        painter.setPen(border_pen)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(Qt.NoPen)
        glint = QLinearGradient(rect.topLeft(), rect.topRight())
        glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint.setColorAt(0.5, QColor(255, 255, 255, int(38 + self.hover_alpha * 34)))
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
        self._rotation_anim.setDuration(250)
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
        self._rotation_anim.setDuration(210)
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
            bg_grad.setColorAt(0.0, QColor(244, 63, 94, int(195 * t)))
            bg_grad.setColorAt(1.0, QColor(225, 29, 72, int(210 * t)))
            painter.fillPath(path, bg_grad)
            painter.setPen(QPen(QColor(255, 135, 155, int(215 * t)), 1.0))
            painter.drawPath(path)
        else:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, 16))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, 7))
            painter.fillPath(path, bg_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
            painter.drawPath(path)

        icon_alpha = int(185 + t * 70)
        pen = QPen(QColor(248, 250, 252, icon_alpha), 1.6, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        d = 4.1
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
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.phase = 0.0

        self._icon_size = 14
        self._icon_speaker = _render_svg_icon(_SVG_SPEAKER, self._icon_size, QColor(235, 242, 255))
        self._icon_mute = _render_svg_icon(_SVG_MUTE, self._icon_size, QColor(248, 250, 252))

        self.hover_timer = QTimer(self)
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
        c0, c1, c2 = self.tri_colors
        radius = 9.0

        if self.speaking:
            pulse = (math.sin(self.phase * 2.4) + 1.0) * 0.5
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            bg_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(46 + 26 * pulse)))
            bg_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(34 + 22 * pulse)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(155 + 65 * pulse)))
            b_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(110 + 55 * pulse)))
            painter.setBrush(bg_grad)
            painter.setPen(QPen(b_grad, 1.0))
            painter.drawRoundedRect(rect, radius, radius)

            glow_r = 12.0 + pulse * 3.5
            halo = QRadialGradient(center, glow_r)
            halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(95 + 55 * pulse)))
            halo.setColorAt(1.0, QColor(c1[0], c1[1], c1[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(center, glow_r, glow_r)
        elif self.has_content:
            h_a = self.hover_alpha
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0.0, QColor(255, 255, 255, int(14 + h_a * 22)))
            bg_grad.setColorAt(1.0, QColor(255, 255, 255, int(6 + h_a * 12)))
            b_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            b_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(26 + h_a * 95)))
            b_grad.setColorAt(1.0, QColor(255, 255, 255, int(22 + h_a * 38)))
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
            painter.setOpacity(1.0)
        elif self.has_content:
            painter.setOpacity(0.68 + self.hover_alpha * 0.32)
        else:
            painter.setOpacity(0.28)

        icon_rect = QRectF(
            center.x() - self._icon_size * 0.5,
            center.y() - self._icon_size * 0.5,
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
        self.tri_colors = ((0, 240, 255), (0, 102, 255), (168, 85, 247))
        self.open_btn_rect = QRectF()
        self.close_btn_rect = QRectF()
        self.hover_open = False
        self.hover_close = False
        self.anim_progress = 0.0
        self.anim_target = 0.0
        self.anim_timer = QTimer(self)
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
        c0, c1, c2 = self.tri_colors

        full_rect = QRectF(self.rect())
        bg_path = QPainterPath()
        bg_path.addRoundedRect(full_rect, 22.0, 22.0)

        bg_grad = QLinearGradient(full_rect.topLeft(), full_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(12, 14, 22, 248))
        bg_grad.setColorAt(1.0, QColor(6, 7, 12, 252))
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
        img_border.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 115))
        img_border.setColorAt(0.5, QColor(255, 255, 255, 45))
        img_border.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 82))
        painter.setPen(QPen(img_border, 1.15))
        painter.drawRoundedRect(img_rect, 12.0, 12.0)

        res_text = f"{self.raw_image.width()} × {self.raw_image.height()} px"
        res_font = QFont(self.eng_font, 8, QFont.DemiBold)
        painter.setFont(res_font)
        fm_res = painter.fontMetrics()
        pill_w = float(fm_res.horizontalAdvance(res_text) + 20)
        res_rect = QRectF(22.0, 12.0, pill_w, 24.0)
        res_path = QPainterPath()
        res_path.addRoundedRect(res_rect, 8.0, 8.0)
        painter.fillPath(res_path, QColor(255, 255, 255, 14))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 0.9))
        painter.drawPath(res_path)
        painter.setPen(QColor(226, 232, 240, 232))
        painter.drawText(res_rect, Qt.AlignCenter, res_text)

        self.close_btn_rect = QRectF(full_rect.width() - 50.0, 11.0, 28.0, 28.0)
        close_path = QPainterPath()
        close_path.addRoundedRect(self.close_btn_rect, 14.0, 14.0)
        if self.hover_close:
            painter.fillPath(close_path, QColor(244, 63, 94, 210))
            painter.setPen(QPen(QColor(255, 135, 155, 230), 1.0))
        else:
            painter.fillPath(close_path, QColor(255, 255, 255, 16))
            painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        painter.drawPath(close_path)

        cx = self.close_btn_rect.center().x()
        cy = self.close_btn_rect.center().y()
        d = 4.1
        painter.setPen(QPen(QColor(248, 250, 252, 242), 1.6, Qt.SolidLine, Qt.RoundCap))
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
            btn_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 95))
            btn_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 85))
            painter.fillPath(btn_path, btn_grad)
            painter.setPen(QPen(QColor(255, 255, 255, 120), 1.0))
        else:
            btn_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 54))
            btn_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 46))
            painter.fillPath(btn_path, btn_grad)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 135), 1.0))
        painter.drawPath(btn_path)

        painter.setFont(QFont(self.eng_font, 9, QFont.Bold))
        painter.setPen(QColor(248, 250, 252, 250))
        painter.drawText(self.open_btn_rect, Qt.AlignCenter, "Open Original ↗")
        painter.end()


class TypingPopup(QWidget):
    def __init__(self, fallback_text="", max_width=760):
        super().__init__()
        qInstallMessageHandler(_popup_qt_message_handler)

        self.max_width = max_width
        self.chrome_height = 180
        self.padding_h = 166
        self.target_height = self.padding_h
        self.current_height = float(self.padding_h)
        self._height_velocity = 0.0
        self.max_allowed_height = 820

        self.glow_phase = 0.0
        self.border_energy = 1.0
        init_tri = _TRI_PALETTES["typing"]
        self.current_tri = [[float(c) for c in col] for col in init_tri]
        self.target_tri = [list(col) for col in init_tri]
        self.current_rgb = [float(c) for c in init_tri[0]]
        self.target_rgb = list(init_tri[0])
        self._last_visual_mode = None

        self._last_mtime = 0.0
        self._poll_tick_counter = 0
        self._smooth_scroll_y = 0.0
        self._last_rendered_html = ""
        self._has_rich_media_or_code = False
        self._breath_phase = 0.0
        self._completion_wave = -1.0
        self._prev_status = ""

        self.master_timer = QTimer(self)
        self.master_timer.timeout.connect(self.master_tick)

        self.parse_debounce_timer = QTimer(self)
        self.parse_debounce_timer.setSingleShot(True)
        self.parse_debounce_timer.timeout.connect(self._execute_parse)

        self.eng_font_id = QFontDatabase.addApplicationFont("Data/fonts/english.ttf")
        eng_fams = QFontDatabase.applicationFontFamilies(self.eng_font_id) if self.eng_font_id != -1 else []
        self.eng_font = eng_fams[0] if eng_fams else "Segoe UI"

        self.hin_font_id = QFontDatabase.addApplicationFont("Data/fonts/devangri.ttf")
        hin_fams = QFontDatabase.applicationFontFamilies(self.hin_font_id) if self.hin_font_id != -1 else []
        self.hin_font = hin_fams[0] if hin_fams else "Nirmala UI"

        self.code_font_id = QFontDatabase.addApplicationFont("Data/fonts/code.ttf")
        code_fams = QFontDatabase.applicationFontFamilies(self.code_font_id) if self.code_font_id != -1 else []
        self.code_font = code_fams[0] if code_fams else "Consolas"

        fallback_chain = [self.hin_font, "Nirmala UI", "Segoe UI Emoji", "Segoe UI", "Mangal"]
        try:
            QFont.insertSubstitutions(self.eng_font, fallback_chain)
            QFont.insertSubstitutions("MS Shell Dlg 2", fallback_chain)
            QFont.insertSubstitutions("Sansation", fallback_chain)
            QFont.insertSubstitutions(
                self.code_font,
                [self.hin_font, "Nirmala UI", "Segoe UI Emoji", "Consolas", "Courier New"],
            )
        except Exception:
            pass

        self.current_raw_text = ""
        self.clean_copy_text = ""
        self.pending_raw_text = ""
        self.status = "typing"
        self.idle_counter = 0
        self.worker = None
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

        self._word_highlight_timer = QTimer(self)
        self._word_highlight_timer.setInterval(33)
        self._word_highlight_timer.timeout.connect(self._tick_word_highlight)

        self.init_ui()
        self.start_animations()

        self.file_watcher = QFileSystemWatcher(self)
        if os.path.exists(TYPING_STATUS_FILE):
            self.file_watcher.addPath(TYPING_STATUS_FILE)
        if os.path.exists(TTS_STATUS_FILE):
            self.file_watcher.addPath(TTS_STATUS_FILE)
        self.file_watcher.fileChanged.connect(self.on_status_file_changed)

        self.master_timer.start(16)
        self.check_status_file()
        self.check_tts_status()

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(self.max_width, int(self.current_height))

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
        tri = _TRI_PALETTES.get(mode, _TRI_PALETTES["completed"])
        self.target_tri = [list(col) for col in tri]
        self.target_rgb = list(tri[0])
        r, g, b = tri[0]
        r2, g2, b2 = tri[2]

        if mode == "typing":
            badge_text = "Responding"
            dot_border = "rgba(255, 255, 255, 0.45)"
        elif mode == "speaking":
            badge_text = "Speaking"
            dot_border = "rgba(255, 255, 255, 0.50)"
        else:
            badge_text = "Ready"
            dot_border = "rgba(255, 255, 255, 0.35)"

        self.status_tag.setText(badge_text)
        self.status_capsule.setStyleSheet(f"""
            QFrame {{
                background-color: rgba({r}, {g}, {b}, 0.11);
                border: 1px solid rgba({r}, {g}, {b}, 0.28);
                border-radius: 9px;
            }}
        """)
        self.status_live_dot.setStyleSheet(f"""
            QFrame {{
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 rgb({r}, {g}, {b}), stop:1 rgb({r2}, {g2}, {b2}));
                border: 1px solid {dot_border};
                border-radius: 3px;
            }}
        """)
        self.mood_pill.setStyleSheet(f"""
            QLabel {{
                color: rgba(236, 242, 255, 0.90);
                background-color: rgba({r2}, {g2}, {b2}, 0.12);
                border: 1px solid rgba({r2}, {g2}, {b2}, 0.28);
                border-radius: 8px;
                padding: 2px 9px;
            }}
        """)

        if mode == "speaking":
            self.footer_keycap.hide()
            self.footer_voice_dot.setStyleSheet(f"""
                QFrame {{
                    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 rgb({r}, {g}, {b}), stop:1 rgb({r2}, {g2}, {b2}));
                    border: none;
                    border-radius: 3px;
                }}
            """)
            self.footer_voice_dot.show()
            self.footer_hint_label.setText("Voice Sync Active")
            self.footer_hint_label.setStyleSheet(
                f"color: rgba({r}, {g}, {b}, 0.85); background: transparent; border: none;"
            )
        else:
            self.footer_voice_dot.hide()
            self.footer_keycap.show()
            self.footer_hint_label.setText("close")
            self.footer_hint_label.setStyleSheet(
                "color: rgba(203, 213, 225, 0.44); background: transparent; border: none;"
            )

        if hasattr(self, "text_browser"):
            self.text_browser.viewport().update()

    def init_ui(self):
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)
        self.setStyleSheet("background: transparent; border: none; outline: none;")

        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(16, 12, 16, 16)
        self.outer_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.container = IslandContainer(self)
        self.container.setObjectName("IslandWrapper")
        self.container.setMinimumSize(0, 0)

        self.wrapper_layout = QVBoxLayout(self.container)
        self.wrapper_layout.setContentsMargins(10, 8, 10, 12)
        self.wrapper_layout.setSpacing(0)
        self.wrapper_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.inner_island = QFrame(self.container)
        self.inner_island.setObjectName("Island")
        self.inner_island.setMinimumSize(0, 0)
        self.inner_island.setStyleSheet("background: transparent; border: none;")
        self.wrapper_layout.addWidget(self.inner_island)

        self.container_layout = QVBoxLayout(self.inner_island)
        self.container_layout.setContentsMargins(24, 15, 24, 16)
        self.container_layout.setSpacing(10)
        self.container_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(10)

        self.status_orb = StatusOrb(self.inner_island)

        self.brand_label = QLabel("Jarvis")
        brand_font = QFont(self.eng_font, 10, QFont.Bold)
        brand_font.setLetterSpacing(QFont.PercentageSpacing, 103)
        self.brand_label.setFont(brand_font)
        self.brand_label.setStyleSheet(
            "color: #F8FAFC; background: transparent; border: none;"
        )
        self.brand_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.status_capsule = QFrame(self.inner_island)
        self.status_capsule.setAttribute(Qt.WA_StyledBackground, True)
        status_capsule_layout = QHBoxLayout(self.status_capsule)
        status_capsule_layout.setContentsMargins(8, 3, 9, 3)
        status_capsule_layout.setSpacing(6)

        self.status_live_dot = QFrame(self.status_capsule)
        self.status_live_dot.setFixedSize(6, 6)

        self.status_tag = QLabel("Responding")
        tag_font = QFont(self.eng_font, 8, QFont.DemiBold)
        tag_font.setLetterSpacing(QFont.PercentageSpacing, 104)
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
        self.footer_layout.setSpacing(7)

        self.footer_voice_dot = QFrame(self.footer_box)
        self.footer_voice_dot.setFixedSize(6, 6)
        self.footer_voice_dot.hide()

        self.footer_keycap = QLabel("Esc")
        self.footer_keycap.setFont(QFont(self.code_font, 7, QFont.Bold))
        self.footer_keycap.setStyleSheet("""
            QLabel {
                color: rgba(226, 232, 240, 0.70);
                background-color: rgba(255, 255, 255, 0.055);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 5px;
                padding: 1px 6px;
            }
        """)
        self.footer_keycap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.footer_hint_label = QLabel("close")
        self.footer_hint_label.setFont(QFont(self.eng_font, 8, QFont.Normal))
        self.footer_hint_label.setStyleSheet(
            "color: rgba(203, 213, 225, 0.44); background: transparent; border: none;"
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

        screen = QApplication.primaryScreen().availableGeometry()
        self.max_allowed_height = int(screen.height() * 0.82)
        self.x_pos = (screen.width() - self.max_width) // 2
        self.start_y = screen.top() + 36

        self.setFixedWidth(self.max_width)
        self.setGeometry(self.x_pos, self.start_y, self.max_width, int(self.current_height))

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
                if not self._word_highlight_timer.isActive():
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

    def _find_word_boundary(self, text, word, start):
        if not word:
            return -1
        lower_text = text.lower()
        lower_word = word.lower()
        w_len = len(word)
        idx = lower_text.find(lower_word, start)
        while idx >= 0:
            left_ok = idx == 0 or not text[idx - 1].isalnum()
            right_pos = idx + w_len
            right_ok = right_pos >= len(text) or not text[right_pos].isalnum()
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
                stripped = w_text.strip(".,!?;:\"'()[]{}…")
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
            r, g, b = [max(0, min(255, int(c))) for c in self.current_tri[0]]
            fmt.setBackground(QColor(r, g, b, 72))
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

    def start_animations(self):
        if self.out_anim_group is not None and self.out_anim_group.state() == QParallelAnimationGroup.Running:
            self.out_anim_group.stop()

        self.is_fading_out = False
        if not self.master_timer.isActive():
            self.master_timer.start(16)

        target_x = self.custom_pos.x() if self.custom_pos is not None else self.x_pos
        target_y = self.custom_pos.y() if self.custom_pos is not None else self.start_y

        self.resize(self.max_width, int(round(self.current_height)))
        self.move(target_x, target_y - 24)
        self.show()
        self.raise_()

        self.container.entryScale = 0.88
        self.status_orb.orbScale = 0.0

        self.anim_group = QParallelAnimationGroup(self)

        fade_in = QPropertyAnimation(self, b"windowOpacity")
        fade_in.setDuration(250)
        fade_in.setStartValue(self.windowOpacity())
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(QEasingCurve.OutCubic)

        slide_down = QPropertyAnimation(self, b"pos")
        slide_down.setDuration(310)
        slide_down.setStartValue(QPoint(target_x, target_y - 24))
        slide_down.setEndValue(QPoint(target_x, target_y))
        slide_down.setEasingCurve(QEasingCurve.OutQuint)

        scale_container = QPropertyAnimation(self.container, b"entryScale")
        scale_container.setDuration(380)
        scale_container.setStartValue(0.88)
        scale_container.setEndValue(1.0)
        scale_container.setEasingCurve(QEasingCurve.OutQuart)

        scale_orb = QPropertyAnimation(self.status_orb, b"orbScale")
        scale_orb.setDuration(420)
        scale_orb.setStartValue(0.0)
        scale_orb.setEndValue(1.0)
        scale_orb.setEasingCurve(QEasingCurve.OutBack)

        self.anim_group.addAnimation(fade_in)
        self.anim_group.addAnimation(slide_down)
        self.anim_group.addAnimation(scale_container)
        self.anim_group.addAnimation(scale_orb)
        self.anim_group.start()

    def on_status_file_changed(self, path):
        if os.path.basename(path) == os.path.basename(TTS_STATUS_FILE):
            QTimer.singleShot(6, self.check_tts_status)
            if os.path.exists(TTS_STATUS_FILE) and TTS_STATUS_FILE not in self.file_watcher.files():
                self.file_watcher.addPath(TTS_STATUS_FILE)
            return

        QTimer.singleShot(6, self.check_status_file)
        if os.path.exists(TYPING_STATUS_FILE) and TYPING_STATUS_FILE not in self.file_watcher.files():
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

    def _apply_status_file_data(self, data):
        new_text = str(data.get("text", ""))
        new_status = str(data.get("status", "idle"))

        if new_status in ("typing", "completed"):
            self.idle_counter = 0
            if not self.isVisible() or self.is_fading_out or self.windowOpacity() < 0.1:
                self.start_animations()

        text_changed = new_text != self.current_raw_text
        status_changed = new_status != self.status

        if status_changed:
            self.status = new_status
            self.idle_counter = 0
            self._apply_mode_chrome(self._effective_visual_mode())
            if self.status == "completed":
                self.separator.pulse()
                self.text_browser.clear_Completed_Stream_Placeholders()

        if text_changed:
            self.current_raw_text = new_text
            mood, cleaned = self._extract_emotion_and_clean(new_text)
            self.clean_copy_text = cleaned
            if mood:
                self.mood_pill.setText(mood)
                self.mood_pill.show()
            else:
                self.mood_pill.clear()
                self.mood_pill.hide()
            self.render_markdown_async(new_text)
        elif status_changed and self.status == "completed" and self.current_raw_text:
            self.render_markdown_async(self.current_raw_text)

    def render_markdown_async(self, raw_text):
        self.pending_raw_text = raw_text
        self.parse_debounce_timer.start(24)

    def _execute_parse(self):
        if not self.pending_raw_text:
            return
        if self.worker is not None and self.worker.isRunning():
            self.worker.is_cancelled = True
            self.parse_debounce_timer.start(14)
            return

        self.worker = ParserWorker(
            self.pending_raw_text,
            self.eng_font,
            self.hin_font,
            is_streaming=(self.status == "typing"),
            code_font=self.code_font,
        )
        self.worker.finished_signal.connect(self.on_markdown_parsed)
        self.worker.start()

    def on_markdown_parsed(self, code_snippets, final_html):
        self.text_browser.code_snippets = list(code_snippets or [])
        self._has_rich_media_or_code = bool(self.text_browser.code_snippets) or ("<img " in final_html)

        if final_html == self._last_rendered_html:
            self.update_layout_height()
            return
        self._last_rendered_html = final_html

        scrollbar = self.text_browser.verticalScrollBar()
        prev_val = scrollbar.value()

        self.text_browser.setUpdatesEnabled(False)
        doc = self.text_browser.document()
        doc.setDocumentMargin(0.0)
        doc.setTextWidth(float(self.max_width - 100))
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
        if self._tts_poll_counter >= 11:
            self._tts_poll_counter = 0
            self.check_tts_status()

        self._word_sync_poll_counter += 1
        if self._word_sync_poll_counter >= 5:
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

        effective_target_h = float(max(self.padding_h, self.target_height))
        diff_h = effective_target_h - self.current_height
        height_animating = abs(diff_h) > 0.35 or abs(self._height_velocity) > 0.15

        if height_animating:
            self.container.set_fast_resize(True)
            spring_force = diff_h * 0.28
            self._height_velocity = (self._height_velocity + spring_force) * 0.56
            self.current_height += self._height_velocity
            if abs(effective_target_h - self.current_height) < 0.45:
                self.current_height = effective_target_h
                self._height_velocity = 0.0
            new_h = int(round(self.current_height))
            if self.height() != new_h:
                self.resize(self.max_width, new_h)
        else:
            self.container.set_fast_resize(False)
            if int(round(self.current_height)) != int(effective_target_h):
                self.current_height = effective_target_h
                self._height_velocity = 0.0
                if self.height() != int(effective_target_h):
                    self.resize(self.max_width, int(effective_target_h))

        if effective_target_h < self.max_allowed_height:
            if cur_v != 0:
                scrollbar.setValue(0)
            self._smooth_scroll_y = 0.0
            self.last_scroll_value = 0
        elif self.auto_scroll_enabled and self.current_height >= self.max_allowed_height - 10:
            if cur_v < max_v:
                if abs(self._smooth_scroll_y - cur_v) > 4.0:
                    self._smooth_scroll_y = float(cur_v)
                step = max(1.0, (max_v - self._smooth_scroll_y) * 0.25)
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

        active_motion = visual_mode in ("typing", "speaking")
        target_energy = 1.0 if active_motion else 0.22
        self.border_energy += (target_energy - self.border_energy) * 0.08

        self.glow_phase += 0.012 + (0.026 * self.border_energy)
        if self.glow_phase > math.pi * 2:
            self.glow_phase -= math.pi * 2

        for idx in range(3):
            for c_i in range(3):
                diff = self.target_tri[idx][c_i] - self.current_tri[idx][c_i]
                if abs(diff) < 0.4:
                    self.current_tri[idx][c_i] = float(self.target_tri[idx][c_i])
                else:
                    self.current_tri[idx][c_i] += diff * 0.14

        self.current_rgb = [
            self.current_tri[0][0],
            self.current_tri[0][1],
            self.current_tri[0][2],
        ]

        self._breath_phase += 0.022
        if self._breath_phase > math.pi * 2:
            self._breath_phase -= math.pi * 2
        breathe = 0.5 + 0.5 * math.sin(self._breath_phase)

        if self.status != self._prev_status:
            if self.status == "completed":
                self._completion_wave = 0.0
            elif self._prev_status == "completed":
                self._completion_wave = -1.0
            self._prev_status = self.status

        if 0.0 <= self._completion_wave < 1.0:
            self._completion_wave += 0.028
            if self._completion_wave >= 1.0:
                self._completion_wave = -1.0

        if self.status == "typing" and not self.clean_copy_text.strip():
            self.text_browser.viewport().update()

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
                max_idle_ticks = 620 if self._has_rich_media_or_code else 440
                if 0 < word_count < 45:
                    self.idle_counter += 1
                    warn_start = max_idle_ticks - 150
                    if self.idle_counter > warn_start:
                        dismiss_progress = (self.idle_counter - warn_start) / 150.0
                    if self.idle_counter >= max_idle_ticks:
                        self.fade_out(stop_tts=False)
        else:
            self.idle_counter = 0

        tri_snapshot = tuple(tuple(col) for col in self.current_tri)
        self.status_orb.set_state(tri_snapshot, visual_mode)
        self.speak_btn.set_accent(tri_snapshot, self.glow_phase)
        self.copy_btn.set_tri_colors(tri_snapshot)
        self.separator.set_tri_colors(tri_snapshot)
        self.separator.tick(active=active_motion)
        self.container.update_visuals(
            tri_snapshot,
            self.glow_phase,
            self.border_energy,
            dismiss_progress,
            breathe,
            self._completion_wave,
        )

    def update_layout_height(self):
        doc = self.text_browser.document()
        if doc is None:
            return
        doc.setDocumentMargin(0.0)
        exact_text_w = float(self.max_width - 100)
        if abs(doc.textWidth() - exact_text_w) > 0.5:
            doc.setTextWidth(exact_text_w)

        doc_height = int(math.ceil(doc.size().height()))
        desired_h = doc_height + self.chrome_height

        if hasattr(self, "preview_overlay") and self.preview_overlay.isVisible():
            desired_h = max(desired_h, min(540, self.max_allowed_height))

        new_target = max(self.padding_h, min(desired_h, self.max_allowed_height))
        if abs(new_target - self.target_height) >= 1:
            self.target_height = new_target

    def _on_fade_out_finished(self):
        if self.is_fading_out:
            QApplication.quit()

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

        self.out_anim_group = QParallelAnimationGroup(self)

        fade_out = QPropertyAnimation(self, b"windowOpacity")
        fade_out.setDuration(240)
        fade_out.setStartValue(self.windowOpacity())
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.InOutQuad)

        slide_up = QPropertyAnimation(self, b"pos")
        slide_up.setDuration(260)
        slide_up.setStartValue(self.pos())
        slide_up.setEndValue(QPoint(self.x(), self.y() - 22))
        slide_up.setEasingCurve(QEasingCurve.InCubic)

        scale_container = QPropertyAnimation(self.container, b"entryScale")
        scale_container.setDuration(260)
        scale_container.setStartValue(self.container.entryScale)
        scale_container.setEndValue(0.76)
        scale_container.setEasingCurve(QEasingCurve.InQuad)

        scale_orb = QPropertyAnimation(self.status_orb, b"orbScale")
        scale_orb.setDuration(220)
        scale_orb.setStartValue(self.status_orb.orbScale)
        scale_orb.setEndValue(0.0)
        scale_orb.setEasingCurve(QEasingCurve.InBack)

        self.out_anim_group.addAnimation(fade_out)
        self.out_anim_group.addAnimation(slide_up)
        self.out_anim_group.addAnimation(scale_container)
        self.out_anim_group.addAnimation(scale_orb)
        self.out_anim_group.finished.connect(self._on_fade_out_finished)
        self.out_anim_group.start()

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
            self.oldPos = event.globalPos()
            event.accept()

    def mouseReleaseEvent(self, event):
        self.setCursor(Qt.ArrowCursor)
        self.oldPos = None
        event.accept()