import ctypes
import math
import platform
import time
from ctypes import wintypes

from PyQt5.QtCore import Qt, QTimer, QRectF, QPointF
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QFont, QFontMetrics
)

from ..core.Theme import get_tri_colors
from ..core.FontRegistry import get_ui_font


_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010


class ScreenActionOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._cleaned = False

        self.font_ui = get_ui_font()
        self._aura_active = False
        self._aura_alpha = 0.0
        self._aura_mode = "gui"
        self._phase = 0.0
        self._last_tick = time.perf_counter()
        self._effects = []

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self._init_ui()

    def _init_ui(self):
        self.setWindowTitle("JarvisFastOverlay")
        self.setObjectName("JarvisFastOverlay")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("background: transparent; border: none;")
        self._sync_screen_geometry()
        self.hide()

    def _sync_screen_geometry(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            geom = screen.geometry()
            if self.geometry() != geom:
                self.setGeometry(geom)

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
            new_style = (
                ex_style
                | _WS_EX_NOACTIVATE
                | _WS_EX_TRANSPARENT
                | _WS_EX_LAYERED
                | _WS_EX_TOOLWINDOW
            )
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

    def _ensure_running(self):
        self._sync_screen_geometry()
        if not self.isVisible():
            self.show()
            self._apply_win32_flags()
        if not self._timer.isActive():
            self._last_tick = time.perf_counter()
            self._timer.start()

    def _map_point(self, px, py, screen_size=None):
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        if screen_size and len(screen_size) == 2 and screen_size[0] > 0 and screen_size[1] > 0:
            sx = w / float(screen_size[0])
            sy = h / float(screen_size[1])
            return float(px) * sx, float(py) * sy
        dpr = max(1.0, float(self.devicePixelRatioF()))
        return float(px) / dpr, float(py) / dpr

    def set_aura(self, active: bool, mode: str = "gui"):
        self._aura_active = bool(active)
        if mode:
            self._aura_mode = mode
        if self._aura_active or self._aura_alpha > 0.01 or self._effects:
            self._ensure_running()

    def add_target_effect(self, data: dict):
        kind = str(data.get("kind") or "click").lower()
        if kind == "clear":
            self._effects.clear()
            self.update()
            return

        screen_size = data.get("screen_size")
        raw_bbox = data.get("bbox")
        mapped_bbox = None
        if raw_bbox and len(raw_bbox) == 4:
            x1, y1 = self._map_point(raw_bbox[0], raw_bbox[1], screen_size)
            x2, y2 = self._map_point(raw_bbox[2], raw_bbox[3], screen_size)
            mapped_bbox = QRectF(
                min(x1, x2),
                min(y1, y2),
                max(8.0, abs(x2 - x1)),
                max(8.0, abs(y2 - y1)),
            )

        raw_x = data.get("x")
        raw_y = data.get("y")
        mapped_pt = None
        if raw_x is not None and raw_y is not None:
            lx, ly = self._map_point(raw_x, raw_y, screen_size)
            mapped_pt = QPointF(lx, ly)
        elif mapped_bbox is not None:
            mapped_pt = mapped_bbox.center()

        if mapped_pt is None and mapped_bbox is None:
            return

        accent = str(data.get("accent") or ("warning" if kind == "safety_brake" else "gui"))
        default_dur = 2800 if kind == "safety_brake" else 480
        dur_ms = max(220, min(5000, int(data.get("duration_ms") or default_dur)))

        self._effects.append({
            "kind": kind,
            "pt": mapped_pt,
            "bbox": mapped_bbox,
            "label": str(data.get("label") or "").strip(),
            "accent": accent,
            "start": time.perf_counter(),
            "duration": dur_ms * 0.001,
        })
        if len(self._effects) > 8:
            self._effects = self._effects[-8:]

        self._ensure_running()

    def process_fast_update(self, data: dict):
        if not isinstance(data, dict):
            return
        event_type = str(data.get("event") or "status")

        if event_type == "hide":
            self.hide_overlay(immediate=bool(data.get("immediate", False)))
            return

        if event_type == "target":
            self.add_target_effect(data)
            return

        state = str(data.get("state") or "").lower()
        if "aura" in data:
            aura_flag = bool(data.get("aura"))
            aura_mode = "warning" if state == "warning" else ("gui" if state == "gui" else state or "gui")
            self.set_aura(aura_flag, aura_mode)
        elif state in ("done", "aborted", "error", "idle", "hide"):
            self.set_aura(False, self._aura_mode)
        elif state == "warning":
            self.set_aura(True, "warning")

    def hide_overlay(self, immediate: bool = False):
        self._aura_active = False
        if immediate:
            self._aura_alpha = 0.0
            self._effects.clear()
            if self._timer.isActive():
                self._timer.stop()
            self.hide()
        elif self.isVisible():
            self._ensure_running()

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now

        self._phase += dt * 2.2
        if self._phase >= math.pi * 2:
            self._phase -= math.pi * 2

        if self._aura_active:
            self._aura_alpha = min(1.0, self._aura_alpha + dt * 5.2)
        else:
            self._aura_alpha = max(0.0, self._aura_alpha - dt * 4.2)

        if self._effects:
            self._effects = [
                ef for ef in self._effects
                if (now - ef["start"]) < ef["duration"]
            ]

        if not self._aura_active and self._aura_alpha <= 0.005 and not self._effects:
            self._timer.stop()
            self.hide()
            return

        self.update()

    def _paint_ambient_aura(self, painter: QPainter, w: float, h: float):
        if self._aura_alpha <= 0.005:
            return
        tri = get_tri_colors(self._aura_mode if self._aura_mode else "gui")
        c0, _, c2 = tri
        breathe = 0.72 + 0.28 * math.sin(self._phase * 1.4)
        a_scale = self._aura_alpha * breathe

        edge_glow = 16.0
        soft_a = int(52 * a_scale)
        line_a = int(175 * a_scale)

        painter.setPen(Qt.NoPen)

        top_g = QLinearGradient(0.0, 0.0, 0.0, edge_glow)
        top_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], soft_a))
        top_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(top_g)
        painter.drawRect(QRectF(0.0, 0.0, w, edge_glow))

        bot_g = QLinearGradient(0.0, h, 0.0, h - edge_glow)
        bot_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], soft_a))
        bot_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(bot_g)
        painter.drawRect(QRectF(0.0, h - edge_glow, w, edge_glow))

        left_g = QLinearGradient(0.0, 0.0, edge_glow, 0.0)
        left_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], soft_a))
        left_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(left_g)
        painter.drawRect(QRectF(0.0, 0.0, edge_glow, h))

        right_g = QLinearGradient(w, 0.0, w - edge_glow, 0.0)
        right_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], soft_a))
        right_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(right_g)
        painter.drawRect(QRectF(w - edge_glow, 0.0, edge_glow, h))

        cx = w * 0.5
        cy = h * 0.5
        span = max(w, h) * 0.6
        dx = math.cos(self._phase * 0.65) * span
        dy = math.sin(self._phase * 0.65) * span
        frame_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        frame_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], line_a))
        frame_grad.setColorAt(0.5, QColor(255, 255, 255, int(65 * a_scale)))
        frame_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], line_a))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(frame_grad, 2.2))
        painter.drawRect(QRectF(1.1, 1.1, w - 2.2, h - 2.2))

    def _paint_corner_brackets(self, painter: QPainter, rect: QRectF, color: QColor, stroke_w: float):
        bw = min(14.0, max(6.0, rect.width() * 0.25))
        bh = min(14.0, max(6.0, rect.height() * 0.25))
        pen = QPen(color, stroke_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        l, t, r, b = rect.left(), rect.top(), rect.right(), rect.bottom()
        painter.drawLine(QPointF(l, t + bh), QPointF(l, t))
        painter.drawLine(QPointF(l, t), QPointF(l + bw, t))

        painter.drawLine(QPointF(r - bw, t), QPointF(r, t))
        painter.drawLine(QPointF(r, t), QPointF(r, t + bh))

        painter.drawLine(QPointF(l, b - bh), QPointF(l, b))
        painter.drawLine(QPointF(l, b), QPointF(l + bw, b))

        painter.drawLine(QPointF(r - bw, b), QPointF(r, b))
        painter.drawLine(QPointF(r, b), QPointF(r, b - bh))

    def _paint_effect(self, painter: QPainter, ef: dict, now: float, w: float, h: float):
        progress = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        kind = ef["kind"]
        tri = get_tri_colors(ef["accent"])
        c0 = tri[0]
        is_brake = (kind == "safety_brake")

        if is_brake:
            fade = 1.0 if progress < 0.80 else max(0.0, (1.0 - progress) / 0.20)
            pulse = 0.72 + 0.28 * math.sin((now - ef["start"]) * 10.0)
            alpha_f = fade * pulse
        else:
            fade = 1.0 if progress < 0.45 else max(0.0, (1.0 - progress) / 0.55)
            alpha_f = fade

        bbox = ef["bbox"]
        if bbox is not None:
            snap_t = min(1.0, progress / 0.22)
            ease_snap = 1.0 - ((1.0 - snap_t) ** 3)
            expand = (1.0 - ease_snap) * 7.0
            box = bbox.adjusted(-expand, -expand, expand, expand)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int((34 if is_brake else 22) * alpha_f)))
            painter.drawRoundedRect(box, 6.0, 6.0)

            self._paint_corner_brackets(
                painter,
                box,
                QColor(c0[0], c0[1], c0[2], int(240 * alpha_f)),
                2.4 if is_brake else 2.0,
            )

            label = ef["label"]
            if label:
                tag_font = QFont(self.font_ui, 8, QFont.Bold)
                fm = QFontMetrics(tag_font)
                tw = fm.horizontalAdvance(label) + 14
                th = 20.0
                tx = max(6.0, min(w - tw - 6.0, box.left()))
                ty = box.top() - th - 5.0
                if ty < 6.0:
                    ty = min(h - th - 6.0, box.bottom() + 5.0)
                tag_rect = QRectF(tx, ty, tw, th)
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(190 * alpha_f)), 1.0))
                painter.setBrush(QColor(11, 13, 21, int(235 * alpha_f)))
                painter.drawRoundedRect(tag_rect, 6.0, 6.0)
                painter.setFont(tag_font)
                painter.setPen(QColor(248, 250, 252, int(245 * alpha_f)))
                painter.drawText(tag_rect, Qt.AlignCenter, label)

        pt = ef["pt"]
        if pt is not None and not is_brake:
            ease = 1.0 - ((1.0 - progress) ** 3)
            r1 = 5.0 + ease * 32.0
            a1 = int(225 * (1.0 - progress))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], a1), 2.0))
            painter.drawEllipse(pt, r1, r1)

            if progress > 0.12:
                p2 = min(1.0, (progress - 0.12) / 0.88)
                e2 = 1.0 - ((1.0 - p2) ** 3)
                r2 = 4.0 + e2 * 22.0
                a2 = int(155 * (1.0 - p2))
                painter.setPen(QPen(QColor(255, 255, 255, a2), 1.3))
                painter.drawEllipse(pt, r2, r2)

            if progress < 0.35:
                dot_a = int(240 * (1.0 - progress / 0.35))
                dot_r = 4.2 * (1.0 - progress * 0.5)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(255, 255, 255, dot_a))
                painter.drawEllipse(pt, dot_r, dot_r)

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 10.0 or h <= 10.0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        self._paint_ambient_aura(painter, w, h)

        if self._effects:
            now = time.perf_counter()
            for ef in self._effects:
                self._paint_effect(painter, ef, now, w, h)

        painter.end()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self._timer.isActive():
            self._timer.stop()
        self._effects.clear()
        self._aura_active = False
        self._aura_alpha = 0.0
        self.hide()
