import ctypes
import math
import platform
import time
from collections import deque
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

_IDLE_TICK_MS = 33
_ACTIVE_TICK_MS = 20
_TRAIL_MAX_AGE = 0.24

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


def _compute_arc_control(p0: QPointF, p1: QPointF) -> QPointF:
    dx = p1.x() - p0.x()
    dy = p1.y() - p0.y()
    dist = math.hypot(dx, dy)
    if dist < 24.0:
        return QPointF((p0.x() + p1.x()) * 0.5, (p0.y() + p1.y()) * 0.5)
    nx = -dy / dist
    ny = dx / dist
    if ny > 0.0:
        nx, ny = -nx, -ny
    arc = min(68.0, dist * 0.16)
    return QPointF((p0.x() + p1.x()) * 0.5 + nx * arc, (p0.y() + p1.y()) * 0.5 + ny * arc)


def _eval_quad_bezier(p0: QPointF, ctrl: QPointF, p1: QPointF, u: float) -> QPointF:
    inv = 1.0 - u
    x = inv * inv * p0.x() + 2.0 * inv * u * ctrl.x() + u * u * p1.x()
    y = inv * inv * p0.y() + 2.0 * inv * u * ctrl.y() + u * u * p1.y()
    return QPointF(x, y)


def _eval_quad_tangent(p0: QPointF, ctrl: QPointF, p1: QPointF, u: float):
    tx = 2.0 * (1.0 - u) * (ctrl.x() - p0.x()) + 2.0 * u * (p1.x() - ctrl.x())
    ty = 2.0 * (1.0 - u) * (ctrl.y() - p0.y()) + 2.0 * u * (p1.y() - ctrl.y())
    return tx, ty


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

        self._drop_alpha = 0.0
        self._drop_pos = None
        self._drop_accent = "gui"
        self._drop_state = "idle"
        self._drop_angle = 0.0
        self._drop_stretch = 0.0
        self._drop_squish_until = 0.0
        self._drop_squish_start = 0.0
        self._drop_shake_start = 0.0
        self._drop_shake_dur = 0.0
        self._drop_flight = None
        self._drop_hold_until = 0.0
        self._trail = deque(maxlen=28)

        self._timer = QTimer(self)
        self._timer.setInterval(_IDLE_TICK_MS)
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

    def _is_high_motion(self, now: float) -> bool:
        return bool(
            self._drop_flight is not None
            or self._effects
            or self._trail
            or now < self._drop_squish_until
            or now < (self._drop_shake_start + self._drop_shake_dur)
        )

    def _update_timer_cadence(self, now: float = None):
        ts = now if now is not None else time.perf_counter()
        desired = _ACTIVE_TICK_MS if self._is_high_motion(ts) else _IDLE_TICK_MS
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

    def _launch_drop(self, start_pt, end_pt, duration_s: float, accent: str, target_state: str, trigger_squish: bool = False):
        now = time.perf_counter()
        self._drop_accent = accent or self._aura_mode or "gui"
        self._drop_state = target_state

        if start_pt is None:
            start_pt = self._drop_pos if self._drop_pos is not None else end_pt
        if end_pt is None:
            return

        dist = math.hypot(end_pt.x() - start_pt.x(), end_pt.y() - start_pt.y())
        dur = max(0.05, min(0.60, float(duration_s)))
        if dist < 12.0:
            self._drop_pos = QPointF(end_pt)
            self._drop_flight = None
            self._drop_stretch = 0.0
            if trigger_squish:
                self._drop_squish_start = now
                self._drop_squish_until = now + 0.24
            return

        ctrl = _compute_arc_control(start_pt, end_pt)
        self._drop_pos = QPointF(start_pt)
        self._drop_flight = {
            "p0": QPointF(start_pt),
            "ctrl": ctrl,
            "p1": QPointF(end_pt),
            "start": now,
            "duration": dur,
            "squish": trigger_squish,
        }
        self._trail.append((start_pt.x(), start_pt.y(), now))

    def set_aura(self, active: bool, mode: str = "gui", window_rect=None, screen_size=None, owner: str = ""):
        self._sync_screen_geometry()
        owner_str = str(owner or "")

        if not active:
            if owner_str and self._aura_owner and owner_str != self._aura_owner:
                return
            self._aura_active = False
            self._aura_owner = ""
            if self._aura_alpha > 0.01 or self._drop_alpha > 0.01 or self._effects:
                self._ensure_running()
            return

        self._aura_active = True
        if owner_str:
            self._aura_owner = owner_str
        if mode:
            self._aura_mode = str(mode)
            self._drop_accent = str(mode)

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
        now = time.perf_counter()
        kind = str(data.get("kind") or "click").strip().lower()
        if kind == "clear":
            self._effects.clear()
            self._trail.clear()
            self._drop_flight = None
            self._update_timer_cadence(now)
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

        default_accent = "warning" if kind == "safety_brake" else ("error" if kind == "error" else (self._aura_mode or "gui"))
        accent = str(data.get("accent") or default_accent)
        glide_ms = max(0, min(600, int(data.get("glide_ms") or 0)))
        glide_s = (glide_ms * 0.001) if glide_ms > 0 else 0.14

        if kind == "error":
            if mapped_pt is not None:
                self._drop_pos = QPointF(mapped_pt)
            elif self._drop_pos is None:
                self._drop_pos = QPointF(self.width() * 0.5, self.height() * 0.5)
            self._drop_accent = "error"
            self._drop_state = "error"
            self._drop_flight = None
            self._drop_shake_start = now
            self._drop_shake_dur = 0.42
            self._drop_hold_until = max(self._drop_hold_until, now + 0.65)
            self._ensure_running()
            return

        if kind in ("hotkey", "press_key"):
            if not key_tokens:
                return
            self._effects = [ef for ef in self._effects if ef["kind"] not in ("hotkey", "press_key")]
        elif kind == "scan":
            self._effects = [ef for ef in self._effects if ef["kind"] != "scan"]
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._effects = [ef for ef in self._effects if ef["kind"] not in ("scroll", "scroll_up", "scroll_down")]
            if mapped_pt is not None and self._aura_active:
                self._launch_drop(self._drop_pos, mapped_pt, 0.11, accent, "idle", trigger_squish=False)
        elif kind == "drag":
            if mapped_from is None:
                mapped_from = mapped_pt or self._drop_pos
            if mapped_from is None or mapped_end is None:
                return
            self._launch_drop(mapped_from, mapped_end, max(0.24, glide_s), accent, "drag", trigger_squish=True)
            self._drop_hold_until = max(self._drop_hold_until, now + 0.72)
        elif kind == "type":
            if mapped_pt is not None:
                self._launch_drop(mapped_from or self._drop_pos, mapped_pt, glide_s, accent, "typing", trigger_squish=True)
                self._drop_hold_until = max(self._drop_hold_until, now + 0.85)
        elif kind == "safety_brake":
            if mapped_pt is None and mapped_bbox is None:
                return
            self._launch_drop(mapped_from or self._drop_pos, mapped_pt, max(0.14, glide_s), "warning", "paused", trigger_squish=False)
            self._drop_hold_until = max(self._drop_hold_until, now + 3.0)
        else:
            if mapped_pt is None and mapped_bbox is None:
                return
            self._launch_drop(
                mapped_from or self._drop_pos,
                mapped_pt,
                glide_s,
                accent,
                "active",
                trigger_squish=(kind != "hover"),
            )
            self._drop_hold_until = max(self._drop_hold_until, now + glide_s + 0.52)

        default_durations = {
            "safety_brake": 2900,
            "hotkey": 560,
            "press_key": 520,
            "scan": 620,
            "drag": 620,
            "scroll": 460,
            "scroll_up": 460,
            "scroll_down": 460,
            "type": 680,
            "double_click": 560,
            "right_click": 520,
            "hover": 420,
            "click": 520,
        }
        default_dur = default_durations.get(kind, 520)
        dur_ms = max(240, min(5000, int(data.get("duration_ms") or default_dur)))
        impact_delay = glide_s if (kind in ("click", "double_click", "right_click", "type") and mapped_pt is not None) else 0.0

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
            "start": now,
            "impact_at": now + impact_delay,
            "duration": (dur_ms * 0.001) + impact_delay,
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
            self._drop_alpha = 0.0
            self._drop_pos = None
            self._drop_flight = None
            self._target_window_rect = None
            self._current_window_rect = None
            self._effects.clear()
            self._trail.clear()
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
            self._aura_alpha = min(1.0, self._aura_alpha + dt * 5.0)
        else:
            self._aura_alpha = max(0.0, self._aura_alpha - dt * 4.5)
            if self._aura_alpha <= 0.005:
                self._target_window_rect = None
                self._current_window_rect = None

        if self._drop_flight is not None:
            fl = self._drop_flight
            t = min(1.0, max(0.0, (now - fl["start"]) / max(0.03, fl["duration"])))
            u = 1.0 - ((1.0 - t) ** 3)
            pos = _eval_quad_bezier(fl["p0"], fl["ctrl"], fl["p1"], u)
            tx, ty = _eval_quad_tangent(fl["p0"], fl["ctrl"], fl["p1"], u)
            speed_factor = math.sin(t * math.pi)
            if math.hypot(tx, ty) > 1.0:
                self._drop_angle = math.atan2(ty, tx)
            self._drop_stretch = min(0.68, speed_factor * 0.72)
            self._drop_pos = pos
            self._trail.append((pos.x(), pos.y(), now))
            if t >= 1.0:
                self._drop_pos = QPointF(fl["p1"])
                self._drop_stretch = 0.0
                if fl.get("squish"):
                    self._drop_squish_start = now
                    self._drop_squish_until = now + 0.24
                self._drop_flight = None
        else:
            self._drop_stretch *= max(0.0, 1.0 - dt * 16.0)

        while self._trail and (now - self._trail[0][2]) > _TRAIL_MAX_AGE:
            self._trail.popleft()

        drop_wanted = (
            self._drop_pos is not None
            and (
                self._aura_active
                or self._drop_flight is not None
                or now < self._drop_hold_until
            )
        )
        if drop_wanted:
            self._drop_alpha = min(1.0, self._drop_alpha + dt * 8.0)
        else:
            self._drop_alpha = max(0.0, self._drop_alpha - dt * 5.0)
            if self._drop_alpha <= 0.005:
                self._drop_pos = None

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

        if (
            not self._aura_active
            and self._aura_alpha <= 0.005
            and self._drop_alpha <= 0.005
            and not self._effects
            and not self._trail
        ):
            self._timer.stop()
            self.hide()
            return

        self._update_timer_cadence(now)
        self.update()

    def _paint_atmospheric_glow(self, painter: QPainter, w: float, h: float):
        if self._aura_alpha <= 0.005:
            return
        tri = get_tri_colors(self._aura_mode if self._aura_mode else "gui")
        c0, _, c2 = tri
        breathe = 0.78 + 0.22 * math.sin(self._phase * 1.25)
        a_scale = self._aura_alpha * breathe

        mist = 22.0
        soft_a = int(24 * a_scale)

        painter.setPen(Qt.NoPen)

        top_g = QLinearGradient(0.0, 0.0, 0.0, mist)
        top_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], soft_a))
        top_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(top_g)
        painter.drawRect(QRectF(0.0, 0.0, w, mist))

        bot_g = QLinearGradient(0.0, h, 0.0, h - mist)
        bot_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], soft_a))
        bot_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(bot_g)
        painter.drawRect(QRectF(0.0, h - mist, w, mist))

        left_g = QLinearGradient(0.0, 0.0, mist, 0.0)
        left_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(soft_a * 0.85)))
        left_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(left_g)
        painter.drawRect(QRectF(0.0, 0.0, mist, h))

        right_g = QLinearGradient(w, 0.0, w - mist, 0.0)
        right_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], int(soft_a * 0.85)))
        right_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(right_g)
        painter.drawRect(QRectF(w - mist, 0.0, mist, h))

        if self._current_window_rect is not None:
            rect = self._current_window_rect.adjusted(1.0, 1.0, -1.0, -1.0)
            cx = rect.center().x()
            cy = rect.center().y()
            span = max(rect.width(), rect.height()) * 0.58
            dx = math.cos(self._phase * 0.65) * span
            dy = math.sin(self._phase * 0.65) * span
            hair_g = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
            hair_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(88 * a_scale)))
            hair_g.setColorAt(0.5, QColor(255, 255, 255, int(42 * a_scale)))
            hair_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(88 * a_scale)))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(hair_g, 1.25))
            painter.drawRoundedRect(rect, 8.0, 8.0)

    def _paint_ribbon_trail(self, painter: QPainter, now: float):
        if len(self._trail) < 2:
            return
        tri = get_tri_colors(self._drop_accent or "gui")
        c0, c1, c2 = tri
        pts = list(self._trail)
        n = len(pts)

        painter.setBrush(Qt.NoBrush)
        for idx in range(1, n):
            x0, y0, t0 = pts[idx - 1]
            x1, y1, t1 = pts[idx]
            age = (now - t1) / _TRAIL_MAX_AGE
            life = max(0.0, 1.0 - age)
            frac = idx / float(n)
            alpha_core = int(175 * life * frac * self._drop_alpha)
            if alpha_core <= 3:
                continue
            width_glow = 2.0 + 7.5 * frac * life
            width_core = 1.2 + 3.2 * frac * life

            col_r = int(c2[0] + (c0[0] - c2[0]) * frac)
            col_g = int(c2[1] + (c0[1] - c2[1]) * frac)
            col_b = int(c2[2] + (c0[2] - c2[2]) * frac)

            painter.setPen(QPen(QColor(col_r, col_g, col_b, int(alpha_core * 0.34)), width_glow, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))

            painter.setPen(QPen(QColor(col_r, col_g, col_b, alpha_core), width_core, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))

    def _paint_jarvis_drop(self, painter: QPainter, now: float):
        if self._drop_pos is None or self._drop_alpha <= 0.01:
            return

        tri = get_tri_colors(self._drop_accent or "gui")
        c0, c1, c2 = tri
        alpha = self._drop_alpha

        px = self._drop_pos.x()
        py = self._drop_pos.y()

        if now < (self._drop_shake_start + self._drop_shake_dur) and self._drop_shake_dur > 0:
            st = (now - self._drop_shake_start) / self._drop_shake_dur
            px += math.sin(st * math.pi * 6.0) * (1.0 - st) * 11.0

        squish_x = 1.0
        squish_y = 1.0
        if now < self._drop_squish_until:
            sq_t = min(1.0, (now - self._drop_squish_start) / 0.24)
            bump = math.sin(sq_t * math.pi)
            squish_x = 1.0 + bump * 0.28
            squish_y = 1.0 - bump * 0.22

        breathe = 1.0 + 0.07 * math.sin(self._phase * 2.4)
        base_r = (6.8 if self._drop_state == "typing" else 8.8) * breathe
        stretch = self._drop_stretch

        painter.save()
        painter.translate(px, py)

        halo_r = base_r * (3.1 if self._drop_state == "paused" else 2.6)
        halo = QRadialGradient(QPointF(0.0, 0.0), halo_r)
        halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(105 * alpha)))
        halo.setColorAt(0.45, QColor(c1[0], c1[1], c1[2], int(42 * alpha)))
        halo.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(0.0, 0.0), halo_r, halo_r)

        if stretch > 0.03:
            painter.rotate(math.degrees(self._drop_angle))
            rx = base_r * (1.0 + stretch * 0.85)
            ry = base_r * max(0.58, 1.0 - stretch * 0.36)
            path = QPainterPath()
            path.moveTo(rx, 0.0)
            path.cubicTo(rx * 0.45, -ry, -rx * 0.55, -ry * 0.85, -rx * 1.25, 0.0)
            path.cubicTo(-rx * 0.55, ry * 0.85, rx * 0.45, ry, rx, 0.0)
            body_g = QLinearGradient(QPointF(-rx * 1.1, 0.0), QPointF(rx, 0.0))
            body_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], int(190 * alpha)))
            body_g.setColorAt(0.55, QColor(c0[0], c0[1], c0[2], int(245 * alpha)))
            body_g.setColorAt(1.0, QColor(255, 255, 255, int(245 * alpha)))
            painter.setBrush(body_g)
            painter.drawPath(path)
        else:
            rx = base_r * squish_x
            ry = base_r * squish_y
            body_g = QRadialGradient(QPointF(-rx * 0.28, -ry * 0.28), max(rx, ry) * 1.35)
            body_g.setColorAt(0.0, QColor(255, 255, 255, int(248 * alpha)))
            body_g.setColorAt(0.32, QColor(c0[0], c0[1], c0[2], int(242 * alpha)))
            body_g.setColorAt(0.85, QColor(c1[0], c1[1], c1[2], int(225 * alpha)))
            body_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(195 * alpha)))
            painter.setBrush(body_g)
            painter.drawEllipse(QPointF(0.0, 0.0), rx, ry)

            spec = QRadialGradient(QPointF(-rx * 0.32, -ry * 0.34), rx * 0.46)
            spec.setColorAt(0.0, QColor(255, 255, 255, int(235 * alpha)))
            spec.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(spec)
            painter.drawEllipse(QPointF(-rx * 0.28, -ry * 0.30), rx * 0.42, ry * 0.32)

        painter.restore()

    def _paint_whisper_chip(self, painter: QPainter, text: str, anchor_x: float, anchor_y: float, c0, alpha_f: float, w: float, h: float):
        if not text or alpha_f <= 0.02:
            return
        font = QFont(self.font_ui, 8, QFont.Medium)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 18.0
        th = 22.0
        tx = max(8.0, min(w - tw - 8.0, anchor_x - tw * 0.5))
        ty = anchor_y - th - 14.0
        if ty < 8.0:
            ty = min(h - th - 8.0, anchor_y + 16.0)
        rect = QRectF(tx, ty, tw, th)
        painter.setPen(QPen(QColor(255, 255, 255, int(36 * alpha_f)), 0.9))
        painter.setBrush(QColor(13, 15, 23, int(224 * alpha_f)))
        painter.drawRoundedRect(rect, 11.0, 11.0)
        painter.setFont(font)
        painter.setPen(QColor(244, 247, 255, int(238 * alpha_f)))
        painter.drawText(rect, Qt.AlignCenter, text)

    def _paint_click_effect(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        if now < ef["impact_at"]:
            return
        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        ease = 1.0 - ((1.0 - p) ** 3)
        fade = 1.0 - p
        pt = ef["pt"]
        bbox = ef["bbox"]
        kind = ef["kind"]

        if bbox is not None:
            soft_box = bbox.adjusted(-2.0, -2.0, 2.0, 2.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(115 * fade)), 1.2))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(26 * fade)))
            painter.drawRoundedRect(soft_box, 8.0, 8.0)

        if pt is None:
            return

        bloom_r = 14.0 + ease * 34.0
        bloom = QRadialGradient(pt, bloom_r)
        bloom.setColorAt(0.0, QColor(255, 255, 255, int(110 * fade)))
        bloom.setColorAt(0.45, QColor(c0[0], c0[1], c0[2], int(80 * fade)))
        bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(bloom)
        painter.drawEllipse(pt, bloom_r, bloom_r)

        if kind == "hover":
            return

        painter.setBrush(Qt.NoBrush)
        r1 = 7.0 + ease * 34.0
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(215 * fade)), 1.6))
        painter.drawEllipse(pt, r1, r1)

        if kind == "double_click" and p > 0.18:
            p2 = min(1.0, (p - 0.18) / 0.82)
            e2 = 1.0 - ((1.0 - p2) ** 3)
            painter.setPen(QPen(QColor(255, 255, 255, int(185 * (1.0 - p2))), 1.4))
            painter.drawEllipse(pt, 7.0 + e2 * 30.0, 7.0 + e2 * 30.0)
        elif kind == "right_click":
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(170 * fade)), 1.3, Qt.DashLine))
            painter.drawEllipse(pt, 10.0 + ease * 26.0, 10.0 + ease * 26.0)

    def _paint_type_effect(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        if now < ef["impact_at"]:
            return
        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        fade = 1.0 if p < 0.58 else max(0.0, (1.0 - p) / 0.42)
        bbox = ef["bbox"]
        pt = ef["pt"]

        if bbox is not None:
            soft_box = bbox.adjusted(-2.0, -2.0, 2.0, 2.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(145 * fade)), 1.4))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(18 * fade)))
            painter.drawRoundedRect(soft_box, 7.0, 7.0)
            if ef["label"]:
                self._paint_whisper_chip(painter, ef["label"], soft_box.center().x(), soft_box.top(), c0, fade, w, h)
        elif pt is not None and ef["label"]:
            self._paint_whisper_chip(painter, ef["label"], pt.x(), pt.y(), c0, fade, w, h)
        elif ef["label"]:
            self._paint_whisper_chip(painter, ef["label"], w * 0.5, h - 68.0, c0, fade, w, h)

    def _paint_keycap_hud(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        keys = ef["keys"]
        if not keys:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        enter_t = min(1.0, p / 0.18)
        enter_ease = 1.0 - ((1.0 - enter_t) ** 3)
        fade = enter_ease if p < 0.65 else max(0.0, (1.0 - p) / 0.35)
        if fade <= 0.02:
            return

        key_font = QFont(self.font_code, 8, QFont.Bold)
        plus_font = QFont(self.font_ui, 8, QFont.Medium)
        fm_key = QFontMetrics(key_font)

        cap_widths = [max(26.0, fm_key.horizontalAdvance(k) + 16.0) for k in keys]
        plus_w = 14.0
        inner_w = sum(cap_widths) + plus_w * max(0, len(keys) - 1)
        pad_x = 10.0
        pad_y = 6.0
        cap_h = 22.0
        hud_w = inner_w + pad_x * 2.0
        hud_h = cap_h + pad_y * 2.0

        slide = (1.0 - enter_ease) * 10.0
        hx = (w - hud_w) * 0.5
        hy = h - 98.0 + slide
        hud_rect = QRectF(hx, hy, hud_w, hud_h)

        painter.setPen(QPen(QColor(255, 255, 255, int(34 * fade)), 0.9))
        painter.setBrush(QColor(13, 15, 22, int(228 * fade)))
        painter.drawRoundedRect(hud_rect, 11.0, 11.0)

        cur_x = hx + pad_x
        cap_y = hy + pad_y
        for idx, (k_text, cw) in enumerate(zip(keys, cap_widths)):
            cap_rect = QRectF(cur_x, cap_y, cw, cap_h)
            painter.setBrush(QColor(255, 255, 255, int(18 * fade)))
            painter.setPen(QPen(QColor(255, 255, 255, int(44 * fade)), 0.9))
            painter.drawRoundedRect(cap_rect, 6.0, 6.0)

            painter.setFont(key_font)
            painter.setPen(QColor(248, 250, 252, int(245 * fade)))
            painter.drawText(cap_rect, Qt.AlignCenter, k_text)
            cur_x += cw

            if idx < len(keys) - 1:
                plus_rect = QRectF(cur_x, cap_y, plus_w, cap_h)
                painter.setFont(plus_font)
                painter.setPen(QColor(203, 213, 225, int(145 * fade)))
                painter.drawText(plus_rect, Qt.AlignCenter, "+")
                cur_x += plus_w

    def _paint_scroll_effect(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        pt = ef["pt"] if ef["pt"] is not None else QPointF(w * 0.5, h * 0.5)
        is_up = (ef["direction"] == "up")
        sign = -1.0 if is_up else 1.0

        painter.setBrush(Qt.NoBrush)
        for i in range(3):
            delay = i * 0.14
            lp = (p - delay) / (1.0 - delay)
            if lp <= 0.0 or lp >= 1.0:
                continue
            ease = 1.0 - ((1.0 - lp) ** 2)
            a = int(210 * math.sin(lp * math.pi))
            cy = pt.y() + sign * (-12.0 + i * 8.0 + ease * 22.0)
            cx = pt.x()
            col = c0 if i < 2 else c2
            painter.setPen(QPen(QColor(col[0], col[1], col[2], a), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath()
            if is_up:
                path.moveTo(cx - 8.5, cy + 4.5)
                path.lineTo(cx, cy - 4.5)
                path.lineTo(cx + 8.5, cy + 4.5)
            else:
                path.moveTo(cx - 8.5, cy - 4.5)
                path.lineTo(cx, cy + 4.5)
                path.lineTo(cx + 8.5, cy - 4.5)
            painter.drawPath(path)

    def _paint_scan_effect(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        region = ef["bbox"] if ef["bbox"] is not None else QRectF(0.0, 0.0, w, h)
        fade = math.sin(p * math.pi)
        ease = 1.0 - ((1.0 - p) ** 2)

        painter.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(region, 8.0, 8.0)
        painter.setClipPath(clip_path)

        sweep_y = region.top() + region.height() * ease
        band_h = min(56.0, max(20.0, region.height() * 0.14))
        band_rect = QRectF(region.left(), sweep_y - band_h, region.width(), band_h)
        band_grad = QLinearGradient(QPointF(region.left(), sweep_y - band_h), QPointF(region.left(), sweep_y))
        band_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        band_grad.setColorAt(0.75, QColor(c0[0], c0[1], c0[2], int(22 * fade)))
        band_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(58 * fade)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(band_grad)
        painter.drawRect(band_rect)

        line_grad = QLinearGradient(QPointF(region.left(), sweep_y), QPointF(region.right(), sweep_y))
        line_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        line_grad.setColorAt(0.25, QColor(c0[0], c0[1], c0[2], int(140 * fade)))
        line_grad.setColorAt(0.5, QColor(255, 255, 255, int(175 * fade)))
        line_grad.setColorAt(0.75, QColor(c2[0], c2[1], c2[2], int(140 * fade)))
        line_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setPen(QPen(line_grad, 1.4))
        painter.drawLine(QPointF(region.left(), sweep_y), QPointF(region.right(), sweep_y))
        painter.restore()

    def _paint_safety_brake(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        fade = 1.0 if p < 0.80 else max(0.0, (1.0 - p) / 0.20)
        pulse = 0.72 + 0.28 * math.sin((now - ef["start"]) * 7.5)
        alpha_f = fade * pulse
        bbox = ef["bbox"]
        pt = ef["pt"]

        if bbox is not None:
            box = bbox.adjusted(-3.0, -3.0, 3.0, 3.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(210 * alpha_f)), 1.8))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(28 * alpha_f)))
            painter.drawRoundedRect(box, 8.0, 8.0)
            self._paint_whisper_chip(painter, ef["label"] or "Confirm action", box.center().x(), box.top(), c0, fade, w, h)
        elif pt is not None:
            ring_r = 18.0 + 4.0 * math.sin((now - ef["start"]) * 6.5)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * alpha_f)), 2.0))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(34 * alpha_f)))
            painter.drawEllipse(pt, ring_r, ring_r)
            self._paint_whisper_chip(painter, ef["label"] or "Confirm action", pt.x(), pt.y() - ring_r, c0, fade, w, h)

    def _paint_effect(self, painter: QPainter, ef: dict, now: float, w: float, h: float):
        kind = ef["kind"]
        tri = get_tri_colors(ef["accent"])
        c0 = tri[0]
        c2 = tri[2]

        if kind == "safety_brake":
            self._paint_safety_brake(painter, ef, now, c0, w, h)
        elif kind in ("hotkey", "press_key"):
            self._paint_keycap_hud(painter, ef, now, c0, w, h)
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._paint_scroll_effect(painter, ef, now, c0, c2, w, h)
        elif kind == "scan":
            self._paint_scan_effect(painter, ef, now, c0, c2, w, h)
        elif kind == "type":
            self._paint_type_effect(painter, ef, now, c0, w, h)
        elif kind == "drag":
            pass
        else:
            self._paint_click_effect(painter, ef, now, c0, c2, w, h)

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 10.0 or h <= 10.0:
            return

        now = time.perf_counter()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        self._paint_atmospheric_glow(painter, w, h)

        if self._effects:
            for ef in self._effects:
                self._paint_effect(painter, ef, now, w, h)

        self._paint_ribbon_trail(painter, now)
        self._paint_jarvis_drop(painter, now)

        painter.end()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self._timer.isActive():
            self._timer.stop()
        self._effects.clear()
        self._trail.clear()
        self._aura_active = False
        self._aura_alpha = 0.0
        self._aura_owner = ""
        self._drop_alpha = 0.0
        self._drop_pos = None
        self._drop_flight = None
        self._target_window_rect = None
        self._current_window_rect = None
        self.hide()
