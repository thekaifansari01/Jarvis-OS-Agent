import ctypes
import math
import platform
import time
from ctypes import wintypes

from PyQt5.QtCore import Qt, QTimer, QRectF, QPointF
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QFont, QFontMetrics, QPainterPath
)

from ..core.Theme import get_tri_colors
from ..core.FontRegistry import get_ui_font, get_code_font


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

_AURA_TICK_MS = 33
_EFFECT_TICK_MS = 22

_PRETTY_KEY_LABELS = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
    "windows": "Win",
    "super": "Win",
    "meta": "Win",
    "enter": "Enter",
    "return": "Enter",
    "esc": "Esc",
    "escape": "Esc",
    "tab": "Tab",
    "space": "Space",
    "backspace": "Bksp",
    "delete": "Del",
    "del": "Del",
    "left": "←",
    "right": "→",
    "up": "↑",
    "down": "↓",
    "pageup": "PgUp",
    "pagedown": "PgDn",
    "home": "Home",
    "end": "End",
}


class ScreenActionOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._cleaned = False

        self.font_ui = get_ui_font()
        self.font_code = get_code_font()

        self._aura_active = False
        self._aura_alpha = 0.0
        self._aura_mode = "gui"
        self._aura_owner = ""
        self._target_window_rect = None
        self._current_window_rect = None
        self._phase = 0.0
        self._last_tick = time.perf_counter()
        self._effects = []

        self._timer = QTimer(self)
        self._timer.setInterval(_AURA_TICK_MS)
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

    def _update_timer_cadence(self):
        desired = _EFFECT_TICK_MS if self._effects else _AURA_TICK_MS
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)

    def _ensure_running(self):
        self._sync_screen_geometry()
        self._update_timer_cadence()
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

    def _map_rect(self, raw_rect, screen_size=None, clamp=False):
        if not raw_rect or len(raw_rect) != 4:
            return None
        x1, y1 = self._map_point(raw_rect[0], raw_rect[1], screen_size)
        x2, y2 = self._map_point(raw_rect[2], raw_rect[3], screen_size)
        lx1, rx2 = min(x1, x2), max(x1, x2)
        ty1, by2 = min(y1, y2), max(y1, y2)
        if clamp:
            w = max(1.0, float(self.width()))
            h = max(1.0, float(self.height()))
            lx1 = max(2.0, min(w - 10.0, lx1))
            ty1 = max(2.0, min(h - 10.0, ty1))
            rx2 = max(lx1 + 8.0, min(w - 2.0, rx2))
            by2 = max(ty1 + 8.0, min(h - 2.0, by2))
        return QRectF(lx1, ty1, max(8.0, rx2 - lx1), max(8.0, by2 - ty1))

    def set_aura(self, active: bool, mode: str = "gui", window_rect=None, screen_size=None, owner: str = ""):
        self._sync_screen_geometry()
        owner_str = str(owner or "")

        if not active:
            if owner_str and self._aura_owner and owner_str != self._aura_owner:
                return
            self._aura_active = False
            self._aura_owner = ""
            if self._aura_alpha > 0.01 or self._effects:
                self._ensure_running()
            return

        self._aura_active = True
        if owner_str:
            self._aura_owner = owner_str
        if mode:
            self._aura_mode = str(mode)

        mapped_win = None
        if window_rect is not None:
            cand = self._map_rect(window_rect, screen_size, clamp=True)
            w = max(1.0, float(self.width()))
            h = max(1.0, float(self.height()))
            if cand is not None and cand.width() >= 120.0 and cand.height() >= 80.0:
                covers_full = (cand.width() >= w * 0.94) and (cand.height() >= h * 0.90)
                if not covers_full:
                    mapped_win = cand

        self._target_window_rect = mapped_win
        if mapped_win is None:
            self._current_window_rect = None
        elif self._current_window_rect is None:
            self._current_window_rect = QRectF(mapped_win)

        self._ensure_running()

    def _format_key_tokens(self, keys, fallback_label: str = ""):
        raw = []
        if isinstance(keys, (list, tuple)):
            raw = [str(k).strip() for k in keys if str(k or "").strip()]
        elif isinstance(keys, str) and keys.strip():
            raw = [p.strip() for p in keys.replace("+", " ").split() if p.strip()]
        elif fallback_label:
            raw = [p.strip() for p in fallback_label.replace("+", " ").split() if p.strip()]

        formatted = []
        for token in raw[:6]:
            low = token.lower()
            if low in _PRETTY_KEY_LABELS:
                formatted.append(_PRETTY_KEY_LABELS[low])
            elif len(token) == 1:
                formatted.append(token.upper())
            else:
                formatted.append(token.capitalize())
        return formatted

    def add_target_effect(self, data: dict):
        self._sync_screen_geometry()
        kind = str(data.get("kind") or "click").strip().lower()
        if kind == "clear":
            self._effects.clear()
            self._update_timer_cadence()
            self.update()
            return

        screen_size = data.get("screen_size")
        mapped_bbox = self._map_rect(data.get("bbox"), screen_size, clamp=False)

        mapped_pt = None
        if data.get("x") is not None and data.get("y") is not None:
            lx, ly = self._map_point(data["x"], data["y"], screen_size)
            mapped_pt = QPointF(lx, ly)
        elif mapped_bbox is not None:
            mapped_pt = mapped_bbox.center()

        mapped_from = None
        if data.get("from_x") is not None and data.get("from_y") is not None:
            fx, fy = self._map_point(data["from_x"], data["from_y"], screen_size)
            mapped_from = QPointF(fx, fy)

        mapped_end = None
        if data.get("end_x") is not None and data.get("end_y") is not None:
            ex, ey = self._map_point(data["end_x"], data["end_y"], screen_size)
            mapped_end = QPointF(ex, ey)

        label = str(data.get("label") or "").strip()
        key_tokens = self._format_key_tokens(data.get("keys"), label) if kind in ("hotkey", "press_key") else []
        direction = str(data.get("direction") or "").strip().lower()
        if not direction:
            if kind == "scroll_up":
                direction = "up"
            elif kind == "scroll_down":
                direction = "down"

        if kind in ("hotkey", "press_key"):
            if not key_tokens:
                return
            self._effects = [ef for ef in self._effects if ef["kind"] not in ("hotkey", "press_key")]
        elif kind == "scan":
            self._effects = [ef for ef in self._effects if ef["kind"] != "scan"]
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._effects = [ef for ef in self._effects if ef["kind"] not in ("scroll", "scroll_up", "scroll_down")]
        elif kind == "drag":
            if mapped_from is None:
                mapped_from = mapped_pt
            if mapped_from is None or mapped_end is None:
                return
        elif kind == "type":
            pass
        else:
            if mapped_pt is None and mapped_bbox is None:
                return

        default_accent = "warning" if kind == "safety_brake" else (self._aura_mode or "gui")
        accent = str(data.get("accent") or default_accent)

        default_durations = {
            "safety_brake": 2900,
            "hotkey": 620,
            "press_key": 560,
            "scan": 680,
            "drag": 620,
            "scroll": 480,
            "scroll_up": 480,
            "scroll_down": 480,
            "type": 620,
            "double_click": 540,
            "right_click": 500,
            "hover": 420,
            "click": 480,
        }
        default_dur = default_durations.get(kind, 480)
        dur_ms = max(220, min(5000, int(data.get("duration_ms") or default_dur)))

        self._effects.append({
            "kind": kind,
            "pt": mapped_pt,
            "from_pt": mapped_from,
            "end_pt": mapped_end,
            "bbox": mapped_bbox,
            "label": label,
            "keys": key_tokens,
            "direction": direction,
            "accent": accent,
            "start": time.perf_counter(),
            "duration": dur_ms * 0.001,
        })
        if len(self._effects) > 8:
            self._effects = self._effects[-8:]

        self._ensure_running()

    def process_overlay_event(self, data: dict):
        if not isinstance(data, dict):
            return
        event_type = str(data.get("event") or "status").lower()

        if event_type == "hide":
            self.hide_overlay(
                immediate=bool(data.get("immediate", False)),
                owner=str(data.get("owner") or ""),
            )
            return

        if event_type in ("effect", "target"):
            self.add_target_effect(data)
            return

        if event_type == "aura":
            self.set_aura(
                active=bool(data.get("active", False)),
                mode=str(data.get("mode") or "gui"),
                window_rect=data.get("window_rect"),
                screen_size=data.get("screen_size"),
                owner=str(data.get("owner") or ""),
            )
            return

        state = str(data.get("state") or "").lower()
        if "aura" in data:
            aura_flag = bool(data.get("aura"))
            aura_mode = "warning" if state == "warning" else ("gui" if state == "gui" else state or "gui")
            self.set_aura(aura_flag, aura_mode, owner="fast")
        elif state in ("done", "aborted", "error", "idle", "hide"):
            self.set_aura(False, self._aura_mode, owner="fast")
        elif state == "warning":
            self.set_aura(True, "warning", owner="fast")

    def process_fast_update(self, data: dict):
        self.process_overlay_event(data)

    def hide_overlay(self, immediate: bool = False, owner: str = ""):
        owner_str = str(owner or "")
        if owner_str and self._aura_owner and owner_str != self._aura_owner:
            return
        self._aura_active = False
        self._aura_owner = ""
        if immediate:
            self._aura_alpha = 0.0
            self._target_window_rect = None
            self._current_window_rect = None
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

        self._phase += dt * 2.1
        if self._phase >= math.pi * 2:
            self._phase -= math.pi * 2

        if self._aura_active:
            self._aura_alpha = min(1.0, self._aura_alpha + dt * 5.2)
        else:
            self._aura_alpha = max(0.0, self._aura_alpha - dt * 4.4)
            if self._aura_alpha <= 0.005:
                self._target_window_rect = None
                self._current_window_rect = None

        if self._target_window_rect is not None and self._current_window_rect is not None:
            t = min(1.0, dt * 14.0)
            c = self._current_window_rect
            g = self._target_window_rect
            nx = c.x() + (g.x() - c.x()) * t
            ny = c.y() + (g.y() - c.y()) * t
            nw = c.width() + (g.width() - c.width()) * t
            nh = c.height() + (g.height() - c.height()) * t
            if (
                abs(nx - g.x()) < 0.8
                and abs(ny - g.y()) < 0.8
                and abs(nw - g.width()) < 0.8
                and abs(nh - g.height()) < 0.8
            ):
                self._current_window_rect = QRectF(g)
            else:
                self._current_window_rect = QRectF(nx, ny, nw, nh)

        if self._effects:
            self._effects = [
                ef for ef in self._effects
                if (now - ef["start"]) < ef["duration"]
            ]

        if not self._aura_active and self._aura_alpha <= 0.005 and not self._effects:
            self._timer.stop()
            self.hide()
            return

        self._update_timer_cadence()
        self.update()

    def _paint_ambient_aura(self, painter: QPainter, w: float, h: float):
        if self._aura_alpha <= 0.005:
            return
        tri = get_tri_colors(self._aura_mode if self._aura_mode else "gui")
        c0, c1, c2 = tri
        breathe = 0.74 + 0.26 * math.sin(self._phase * 1.35)
        a_scale = self._aura_alpha * breathe

        if self._current_window_rect is not None:
            rect = self._current_window_rect.adjusted(1.0, 1.0, -1.0, -1.0)
            cx = rect.center().x()
            cy = rect.center().y()
            span = max(rect.width(), rect.height()) * 0.6
            dx = math.cos(self._phase * 0.7) * span
            dy = math.sin(self._phase * 0.7) * span

            painter.setBrush(Qt.NoBrush)

            outer_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
            outer_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(42 * a_scale)))
            outer_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], int(26 * a_scale)))
            outer_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(42 * a_scale)))
            painter.setPen(QPen(outer_grad, 7.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawRoundedRect(rect, 9.0, 9.0)

            mid_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
            mid_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(96 * a_scale)))
            mid_grad.setColorAt(0.5, QColor(255, 255, 255, int(44 * a_scale)))
            mid_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(96 * a_scale)))
            painter.setPen(QPen(mid_grad, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawRoundedRect(rect, 9.0, 9.0)

            core_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
            core_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(215 * a_scale)))
            core_grad.setColorAt(0.5, QColor(255, 255, 255, int(115 * a_scale)))
            core_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(215 * a_scale)))
            painter.setPen(QPen(core_grad, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawRoundedRect(rect, 9.0, 9.0)
            return

        edge_glow = 14.0
        soft_a = int(48 * a_scale)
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
        frame_grad.setColorAt(0.5, QColor(255, 255, 255, int(72 * a_scale)))
        frame_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], line_a))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(frame_grad, 2.0))
        painter.drawRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0))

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

    def _paint_floating_label(self, painter: QPainter, label: str, anchor_x: float, anchor_top: float, anchor_bottom: float, c0, alpha_f: float, w: float, h: float):
        if not label or alpha_f <= 0.02:
            return
        tag_font = QFont(self.font_ui, 8, QFont.Bold)
        fm = QFontMetrics(tag_font)
        tw = fm.horizontalAdvance(label) + 14.0
        th = 20.0
        tx = max(6.0, min(w - tw - 6.0, anchor_x))
        ty = anchor_top - th - 6.0
        if ty < 6.0:
            ty = min(h - th - 6.0, anchor_bottom + 6.0)
        tag_rect = QRectF(tx, ty, tw, th)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(195 * alpha_f)), 1.0))
        painter.setBrush(QColor(11, 13, 21, int(235 * alpha_f)))
        painter.drawRoundedRect(tag_rect, 6.0, 6.0)
        painter.setFont(tag_font)
        painter.setPen(QColor(248, 250, 252, int(245 * alpha_f)))
        painter.drawText(tag_rect, Qt.AlignCenter, label)

    def _paint_comet_trail(self, painter: QPainter, from_pt: QPointF, to_pt: QPointF, c0, c2, progress: float):
        if from_pt is None or to_pt is None or progress > 0.55:
            return
        dx = to_pt.x() - from_pt.x()
        dy = to_pt.y() - from_pt.y()
        dist = math.hypot(dx, dy)
        if dist < 24.0:
            return

        t_fade = 1.0 - (progress / 0.55)
        tail_t = min(0.85, progress * 1.45)
        sx = from_pt.x() + dx * tail_t
        sy = from_pt.y() + dy * tail_t
        tail_pt = QPointF(sx, sy)

        grad = QLinearGradient(tail_pt, to_pt)
        grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
        grad.setColorAt(0.6, QColor(c0[0], c0[1], c0[2], int(125 * t_fade)))
        grad.setColorAt(1.0, QColor(255, 255, 255, int(210 * t_fade)))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(grad, 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(tail_pt, to_pt)

    def _paint_click_effect(self, painter: QPainter, ef: dict, progress: float, c0, c2, w: float, h: float):
        kind = ef["kind"]
        fade = 1.0 if progress < 0.45 else max(0.0, (1.0 - progress) / 0.55)
        pt = ef["pt"]
        bbox = ef["bbox"]

        if ef["from_pt"] is not None and pt is not None:
            self._paint_comet_trail(painter, ef["from_pt"], pt, c0, c2, progress)

        if bbox is not None:
            snap_t = min(1.0, progress / 0.22)
            ease_snap = 1.0 - ((1.0 - snap_t) ** 3)
            expand = (1.0 - ease_snap) * 7.0
            box = bbox.adjusted(-expand, -expand, expand, expand)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(24 * fade)))
            painter.drawRoundedRect(box, 6.0, 6.0)

            self._paint_corner_brackets(
                painter,
                box,
                QColor(c0[0], c0[1], c0[2], int(240 * fade)),
                2.0,
            )
            self._paint_floating_label(painter, ef["label"], box.left(), box.top(), box.bottom(), c0, fade, w, h)
        elif pt is not None and ef["label"]:
            self._paint_floating_label(painter, ef["label"], pt.x() - 28.0, pt.y() - 18.0, pt.y() + 18.0, c0, fade, w, h)

        if pt is not None:
            ease = 1.0 - ((1.0 - progress) ** 3)
            painter.setBrush(Qt.NoBrush)

            if kind == "hover":
                r1 = 7.0 + ease * 18.0
                a1 = int(165 * (1.0 - progress))
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], a1), 1.6))
                painter.drawEllipse(pt, r1, r1)
                return

            r1 = 5.0 + ease * 32.0
            a1 = int(225 * (1.0 - progress))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], a1), 2.0))
            painter.drawEllipse(pt, r1, r1)

            if kind == "double_click" and progress > 0.16:
                p2 = min(1.0, (progress - 0.16) / 0.84)
                e2 = 1.0 - ((1.0 - p2) ** 3)
                r2 = 5.0 + e2 * 30.0
                a2 = int(210 * (1.0 - p2))
                painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], a2), 1.8))
                painter.drawEllipse(pt, r2, r2)
            elif kind == "right_click":
                r2 = 8.0 + ease * 26.0
                a2 = int(190 * (1.0 - progress))
                painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], a2), 1.6, Qt.DashLine))
                painter.drawEllipse(pt, r2, r2)
            elif progress > 0.12:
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

    def _paint_type_effect(self, painter: QPainter, ef: dict, now: float, progress: float, c0, c2, w: float, h: float):
        fade = 1.0 if progress < 0.55 else max(0.0, (1.0 - progress) / 0.45)
        pt = ef["pt"]
        bbox = ef["bbox"]
        blink = 0.35 + 0.65 * (0.5 + 0.5 * math.sin((now - ef["start"]) * 14.0))

        if ef["from_pt"] is not None and pt is not None:
            self._paint_comet_trail(painter, ef["from_pt"], pt, c0, c2, progress)

        if bbox is not None:
            snap_t = min(1.0, progress / 0.20)
            ease_snap = 1.0 - ((1.0 - snap_t) ** 3)
            expand = (1.0 - ease_snap) * 5.0
            box = bbox.adjusted(-expand, -expand, expand, expand)

            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(150 * fade)), 1.4))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(22 * fade)))
            painter.drawRoundedRect(box, 6.0, 6.0)

            self._paint_corner_brackets(painter, box, QColor(c0[0], c0[1], c0[2], int(235 * fade)), 1.9)

            caret_x = box.left() + min(14.0, box.width() * 0.2)
            caret_h = min(18.0, max(10.0, box.height() * 0.52))
            cy = box.center().y()
            painter.setPen(QPen(QColor(255, 255, 255, int(235 * fade * blink)), 2.0, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(caret_x, cy - caret_h * 0.5), QPointF(caret_x, cy + caret_h * 0.5))

            self._paint_floating_label(painter, ef["label"] or "Typing", box.left(), box.top(), box.bottom(), c0, fade, w, h)
        elif pt is not None:
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(210 * fade)), 2.0, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x(), pt.y() - 9.0), QPointF(pt.x(), pt.y() + 9.0))
            glow = QRadialGradient(pt, 18.0)
            glow.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(75 * fade * blink)))
            glow.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(pt, 18.0, 18.0)
            self._paint_floating_label(painter, ef["label"] or "Typing", pt.x() - 28.0, pt.y() - 16.0, pt.y() + 16.0, c0, fade, w, h)
        else:
            label = ef["label"] or "Typing..."
            tag_font = QFont(self.font_ui, 9, QFont.Bold)
            fm = QFontMetrics(tag_font)
            tw = fm.horizontalAdvance(label) + 34.0
            th = 30.0
            enter_t = min(1.0, progress / 0.18)
            slide_y = (1.0 - (1.0 - enter_t) ** 3) * 10.0
            rx = (w - tw) * 0.5
            ry = h - 86.0 - slide_y
            pill = QRectF(rx, ry, tw, th)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(185 * fade)), 1.2))
            painter.setBrush(QColor(11, 13, 21, int(232 * fade)))
            painter.drawRoundedRect(pill, 15.0, 15.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(245 * fade * blink)), 2.0, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pill.left() + 14.0, pill.center().y() - 6.0), QPointF(pill.left() + 14.0, pill.center().y() + 6.0))
            painter.setFont(tag_font)
            painter.setPen(QColor(248, 250, 252, int(240 * fade)))
            painter.drawText(QRectF(pill.left() + 22.0, pill.top(), pill.width() - 28.0, pill.height()), Qt.AlignVCenter | Qt.AlignLeft, label)

    def _paint_keycap_hud(self, painter: QPainter, ef: dict, progress: float, c0, c2, w: float, h: float):
        keys = ef["keys"]
        if not keys:
            return

        enter_t = min(1.0, progress / 0.16)
        enter_ease = 1.0 - ((1.0 - enter_t) ** 3)
        fade = enter_ease if progress < 0.62 else max(0.0, (1.0 - progress) / 0.38)
        if fade <= 0.02:
            return

        key_font = QFont(self.font_code, 9, QFont.Bold)
        plus_font = QFont(self.font_ui, 9, QFont.Bold)
        fm_key = QFontMetrics(key_font)

        cap_widths = [max(30.0, fm_key.horizontalAdvance(k) + 18.0) for k in keys]
        plus_w = 16.0
        inner_w = sum(cap_widths) + plus_w * max(0, len(keys) - 1)
        pad_x = 14.0
        pad_y = 8.0
        cap_h = 26.0
        hud_w = inner_w + pad_x * 2.0
        hud_h = cap_h + pad_y * 2.0

        slide_offset = (1.0 - enter_ease) * 12.0
        hx = (w - hud_w) * 0.5
        hy = h - 94.0 + slide_offset
        hud_rect = QRectF(hx, hy, hud_w, hud_h)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, int(65 * fade)))
        painter.drawRoundedRect(hud_rect.adjusted(-3.0, 2.0, 3.0, 6.0), 14.0, 14.0)

        border_g = QLinearGradient(hud_rect.topLeft(), hud_rect.topRight())
        border_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(195 * fade)))
        border_g.setColorAt(0.5, QColor(255, 255, 255, int(95 * fade)))
        border_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(185 * fade)))

        painter.setBrush(QColor(12, 14, 22, int(236 * fade)))
        painter.setPen(QPen(border_g, 1.2))
        painter.drawRoundedRect(hud_rect, 12.0, 12.0)

        cur_x = hx + pad_x
        cap_y = hy + pad_y
        for idx, (k_text, cw) in enumerate(zip(keys, cap_widths)):
            cap_rect = QRectF(cur_x, cap_y, cw, cap_h)
            cap_bg = QLinearGradient(cap_rect.topLeft(), cap_rect.bottomLeft())
            cap_bg.setColorAt(0.0, QColor(255, 255, 255, int(28 * fade)))
            cap_bg.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], int(24 * fade)))
            painter.setBrush(cap_bg)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(155 * fade)), 1.0))
            painter.drawRoundedRect(cap_rect, 6.5, 6.5)

            painter.setFont(key_font)
            painter.setPen(QColor(248, 250, 252, int(250 * fade)))
            painter.drawText(cap_rect, Qt.AlignCenter, k_text)
            cur_x += cw

            if idx < len(keys) - 1:
                plus_rect = QRectF(cur_x, cap_y, plus_w, cap_h)
                painter.setFont(plus_font)
                painter.setPen(QColor(203, 213, 225, int(175 * fade)))
                painter.drawText(plus_rect, Qt.AlignCenter, "+")
                cur_x += plus_w

    def _paint_scroll_effect(self, painter: QPainter, ef: dict, progress: float, c0, c2, w: float, h: float):
        pt = ef["pt"] if ef["pt"] is not None else QPointF(w * 0.5, h * 0.5)
        is_up = (ef["direction"] == "up")
        sign = -1.0 if is_up else 1.0

        glow = QRadialGradient(pt, 30.0)
        glow.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(55 * (1.0 - progress))))
        glow.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(pt, 30.0, 30.0)

        painter.setBrush(Qt.NoBrush)
        for i in range(3):
            delay = i * 0.14
            local_p = (progress - delay) / (1.0 - delay)
            if local_p <= 0.0 or local_p >= 1.0:
                continue
            ease = 1.0 - ((1.0 - local_p) ** 2)
            a = int(235 * math.sin(local_p * math.pi))
            offset_y = sign * (-14.0 + i * 9.0 + ease * 24.0)
            cy = pt.y() + offset_y
            cx = pt.x()
            col = c0 if i < 2 else c2
            painter.setPen(QPen(QColor(col[0], col[1], col[2], a), 2.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath()
            if is_up:
                path.moveTo(cx - 10.0, cy + 5.0)
                path.lineTo(cx, cy - 5.0)
                path.lineTo(cx + 10.0, cy + 5.0)
            else:
                path.moveTo(cx - 10.0, cy - 5.0)
                path.lineTo(cx, cy + 5.0)
                path.lineTo(cx + 10.0, cy - 5.0)
            painter.drawPath(path)

    def _paint_drag_effect(self, painter: QPainter, ef: dict, progress: float, c0, c2, w: float, h: float):
        p0 = ef["from_pt"]
        p1 = ef["end_pt"]
        if p0 is None or p1 is None:
            return
        fade = 1.0 if progress < 0.55 else max(0.0, (1.0 - progress) / 0.45)
        ease = 1.0 - ((1.0 - min(1.0, progress / 0.65)) ** 3)

        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        dist = math.hypot(dx, dy)
        cur_pt = QPointF(p0.x() + dx * ease, p0.y() + dy * ease)

        line_grad = QLinearGradient(p0, p1)
        line_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(150 * fade)))
        line_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(235 * fade)))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(line_grad, 2.2, Qt.DashLine, Qt.RoundCap))
        painter.drawLine(p0, cur_pt)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c0[0], c0[1], c0[2], int(210 * fade)))
        painter.drawEllipse(p0, 4.5, 4.5)

        painter.setBrush(QColor(255, 255, 255, int(240 * fade)))
        painter.drawEllipse(cur_pt, 4.2, 4.2)

        if dist >= 16.0 and ease > 0.2:
            angle = math.atan2(dy, dx)
            ah = 10.0
            a1 = angle + math.pi * 0.82
            a2 = angle - math.pi * 0.82
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(235 * fade)), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(cur_pt, QPointF(cur_pt.x() + math.cos(a1) * ah, cur_pt.y() + math.sin(a1) * ah))
            painter.drawLine(cur_pt, QPointF(cur_pt.x() + math.cos(a2) * ah, cur_pt.y() + math.sin(a2) * ah))

        if progress > 0.45:
            lp = min(1.0, (progress - 0.45) / 0.55)
            le = 1.0 - ((1.0 - lp) ** 3)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(210 * (1.0 - lp))), 2.0))
            painter.drawEllipse(p1, 5.0 + le * 24.0, 5.0 + le * 24.0)

        if ef["label"]:
            mid_x = (p0.x() + p1.x()) * 0.5 - 30.0
            mid_y = min(p0.y(), p1.y())
            self._paint_floating_label(painter, ef["label"], mid_x, mid_y, max(p0.y(), p1.y()), c0, fade, w, h)

    def _paint_scan_effect(self, painter: QPainter, ef: dict, progress: float, c0, c2, w: float, h: float):
        region = ef["bbox"] if ef["bbox"] is not None else QRectF(4.0, 4.0, max(10.0, w - 8.0), max(10.0, h - 8.0))
        fade = 1.0 if progress < 0.72 else max(0.0, (1.0 - progress) / 0.28)
        ease = 1.0 - ((1.0 - progress) ** 2)

        painter.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(region, 8.0, 8.0)
        painter.setClipPath(clip_path)

        sweep_y = region.top() + region.height() * ease
        band_h = min(64.0, max(24.0, region.height() * 0.16))
        band_rect = QRectF(region.left(), sweep_y - band_h, region.width(), band_h)
        band_grad = QLinearGradient(QPointF(region.left(), sweep_y - band_h), QPointF(region.left(), sweep_y))
        band_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        band_grad.setColorAt(0.75, QColor(c0[0], c0[1], c0[2], int(34 * fade)))
        band_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(95 * fade)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(band_grad)
        painter.drawRect(band_rect)

        line_grad = QLinearGradient(QPointF(region.left(), sweep_y), QPointF(region.right(), sweep_y))
        line_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        line_grad.setColorAt(0.15, QColor(c0[0], c0[1], c0[2], int(215 * fade)))
        line_grad.setColorAt(0.5, QColor(255, 255, 255, int(230 * fade)))
        line_grad.setColorAt(0.85, QColor(c2[0], c2[1], c2[2], int(215 * fade)))
        line_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setPen(QPen(line_grad, 1.8))
        painter.drawLine(QPointF(region.left(), sweep_y), QPointF(region.right(), sweep_y))
        painter.restore()

        if ef["bbox"] is not None:
            self._paint_corner_brackets(painter, region, QColor(c0[0], c0[1], c0[2], int(210 * fade)), 1.8)
            if ef["label"]:
                self._paint_floating_label(painter, ef["label"], region.left(), region.top(), region.bottom(), c0, fade, w, h)

    def _paint_safety_brake(self, painter: QPainter, ef: dict, now: float, progress: float, c0, w: float, h: float):
        fade = 1.0 if progress < 0.80 else max(0.0, (1.0 - progress) / 0.20)
        pulse = 0.72 + 0.28 * math.sin((now - ef["start"]) * 10.0)
        alpha_f = fade * pulse
        bbox = ef["bbox"]
        pt = ef["pt"]

        if bbox is not None:
            snap_t = min(1.0, progress / 0.22)
            ease_snap = 1.0 - ((1.0 - snap_t) ** 3)
            expand = (1.0 - ease_snap) * 7.0
            box = bbox.adjusted(-expand, -expand, expand, expand)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(36 * alpha_f)))
            painter.drawRoundedRect(box, 6.0, 6.0)

            self._paint_corner_brackets(
                painter,
                box,
                QColor(c0[0], c0[1], c0[2], int(245 * alpha_f)),
                2.5,
            )
            self._paint_floating_label(painter, ef["label"], box.left(), box.top(), box.bottom(), c0, alpha_f, w, h)
        elif pt is not None:
            ring_r = 20.0 + 5.0 * math.sin((now - ef["start"]) * 8.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(42 * alpha_f)))
            painter.drawEllipse(pt, ring_r, ring_r)

            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(245 * alpha_f)), 2.4))
            painter.drawEllipse(pt, ring_r, ring_r)

            painter.setPen(QPen(QColor(255, 255, 255, int(210 * alpha_f)), 1.4, Qt.DashLine))
            painter.drawEllipse(pt, ring_r + 6.0, ring_r + 6.0)

            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(235 * alpha_f)), 2.0, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - 7.0, pt.y() - 7.0), QPointF(pt.x() + 7.0, pt.y() + 7.0))
            painter.drawLine(QPointF(pt.x() + 7.0, pt.y() - 7.0), QPointF(pt.x() - 7.0, pt.y() + 7.0))

            self._paint_floating_label(painter, ef["label"] or "Safety Brake", pt.x() - 48.0, pt.y() - ring_r - 8.0, pt.y() + ring_r + 8.0, c0, alpha_f, w, h)

    def _paint_effect(self, painter: QPainter, ef: dict, now: float, w: float, h: float):
        progress = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        kind = ef["kind"]
        tri = get_tri_colors(ef["accent"])
        c0 = tri[0]
        c2 = tri[2]

        if kind == "safety_brake":
            self._paint_safety_brake(painter, ef, now, progress, c0, w, h)
        elif kind in ("hotkey", "press_key"):
            self._paint_keycap_hud(painter, ef, progress, c0, c2, w, h)
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._paint_scroll_effect(painter, ef, progress, c0, c2, w, h)
        elif kind == "drag":
            self._paint_drag_effect(painter, ef, progress, c0, c2, w, h)
        elif kind == "scan":
            self._paint_scan_effect(painter, ef, progress, c0, c2, w, h)
        elif kind == "type":
            self._paint_type_effect(painter, ef, now, progress, c0, c2, w, h)
        else:
            self._paint_click_effect(painter, ef, progress, c0, c2, w, h)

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
        self._aura_owner = ""
        self._target_window_rect = None
        self._current_window_rect = None
        self.hide()
