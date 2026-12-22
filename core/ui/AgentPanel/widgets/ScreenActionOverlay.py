import ctypes
import math
import platform
import time
from ctypes import wintypes

from PyQt5.QtCore import Qt, QTimer, QRectF, QPointF
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QPen, QColor,
    QFont, QFontMetrics, QPainterPath
)

from ..core.Theme import get_tri_colors
from ..core.FontRegistry import get_ui_font, get_code_font

try:
    from core.ui.sound_fx import play_ui_sfx
except Exception:
    def play_ui_sfx(cue: str) -> None:
        pass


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

_AURA_TICK_MS = 36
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


def _ease_out_expo(t: float) -> float:
    if t >= 1.0:
        return 1.0
    if t <= 0.0:
        return 0.0
    return 1.0 - (2.0 ** (-10.0 * t))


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
        now = time.perf_counter()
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
        elif kind == "error":
            if mapped_pt is None:
                mapped_pt = QPointF(self.width() * 0.5, self.height() * 0.5)
        elif kind == "type":
            if mapped_pt is None and mapped_bbox is None:
                return
        else:
            if mapped_pt is None and mapped_bbox is None:
                return

        default_accent = (
            "warning"
            if kind == "safety_brake"
            else ("error" if kind == "error" else (self._aura_mode or "gui"))
        )
        accent = str(data.get("accent") or default_accent)
        glide_ms = max(0, min(500, int(data.get("glide_ms") or 0)))
        glide_s = glide_ms * 0.001

        default_durations = {
            "safety_brake": 2900,
            "hotkey": 540,
            "press_key": 480,
            "scan": 540,
            "drag": 460,
            "scroll": 400,
            "scroll_up": 400,
            "scroll_down": 400,
            "type": 620,
            "double_click": 440,
            "right_click": 420,
            "hover": 340,
            "click": 380,
            "error": 420,
        }
        default_dur = default_durations.get(kind, 400)
        dur_ms = max(200, min(5000, int(data.get("duration_ms") or default_dur)))
        impact_delay = glide_s if (kind in ("click", "double_click", "right_click", "type") and mapped_pt is not None) else 0.0

        sfx_cue = ""
        sfx_at = now + impact_delay
        if kind in ("click", "double_click", "right_click"):
            sfx_cue = "tap"
        elif kind == "type" and mapped_pt is not None:
            sfx_cue = "tap"
        elif kind in ("hotkey", "press_key"):
            sfx_cue = "tap"
            sfx_at = now
        elif kind in ("safety_brake", "error"):
            sfx_cue = "brake"
            sfx_at = now

        sfx_played = False
        if sfx_cue and sfx_at <= now:
            play_ui_sfx(sfx_cue)
            sfx_played = True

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
            "sfx_cue": sfx_cue,
            "sfx_at": sfx_at,
            "sfx_played": sfx_played,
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

        self._phase += dt * 1.8
        if self._phase >= math.pi * 2:
            self._phase -= math.pi * 2

        if self._aura_active:
            self._aura_alpha = min(1.0, self._aura_alpha + dt * 5.2)
        else:
            self._aura_alpha = max(0.0, self._aura_alpha - dt * 4.8)
            if self._aura_alpha <= 0.005:
                self._target_window_rect = None
                self._current_window_rect = None

        if self._target_window_rect is not None and self._current_window_rect is not None:
            t = min(1.0, dt * 15.0)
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
            alive = []
            for ef in self._effects:
                if ef["sfx_cue"] and not ef["sfx_played"] and now >= ef["sfx_at"]:
                    play_ui_sfx(ef["sfx_cue"])
                    ef["sfx_played"] = True
                if (now - ef["start"]) < ef["duration"]:
                    alive.append(ef)
            self._effects = alive

        if not self._aura_active and self._aura_alpha <= 0.005 and not self._effects:
            self._timer.stop()
            self.hide()
            return

        self._update_timer_cadence()
        self.update()

    def _paint_window_sheen(self, painter: QPainter, w: float, h: float):
        if self._aura_alpha <= 0.005:
            return
        tri = get_tri_colors(self._aura_mode if self._aura_mode else "gui")
        c0 = tri[0]
        c2 = tri[2]
        breathe = 0.80 + 0.20 * math.sin(self._phase * 1.15)
        a_scale = self._aura_alpha * breathe
        glide_center = 0.5 + 0.22 * math.sin(self._phase * 0.7)

        if self._current_window_rect is not None:
            rect = self._current_window_rect.adjusted(0.8, 0.8, -0.8, -0.8)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(26 * a_scale)), 1.0))
            painter.drawRoundedRect(rect, 7.0, 7.0)

            y = rect.top() + 0.5
            sheen = QLinearGradient(QPointF(rect.left(), y), QPointF(rect.right(), y))
            sheen.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            sheen.setColorAt(max(0.05, glide_center - 0.26), QColor(c0[0], c0[1], c0[2], int(52 * a_scale)))
            sheen.setColorAt(glide_center, QColor(255, 255, 255, int(135 * a_scale)))
            sheen.setColorAt(min(0.95, glide_center + 0.26), QColor(c2[0], c2[1], c2[2], int(52 * a_scale)))
            sheen.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setPen(QPen(sheen, 1.35))
            painter.drawLine(QPointF(rect.left() + 8.0, y), QPointF(rect.right() - 8.0, y))
            return

        y = 1.0
        sheen = QLinearGradient(QPointF(0.0, y), QPointF(w, y))
        sheen.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        sheen.setColorAt(max(0.08, glide_center - 0.28), QColor(c0[0], c0[1], c0[2], int(58 * a_scale)))
        sheen.setColorAt(glide_center, QColor(255, 255, 255, int(140 * a_scale)))
        sheen.setColorAt(min(0.92, glide_center + 0.28), QColor(c2[0], c2[1], c2[2], int(58 * a_scale)))
        sheen.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(sheen, 1.5))
        painter.drawLine(QPointF(0.0, y), QPointF(w, y))

    def _paint_micro_prompt(self, painter: QPainter, text: str, anchor_x: float, anchor_top: float, anchor_bottom: float, c0, alpha_f: float, w: float, h: float):
        if not text or alpha_f <= 0.02:
            return
        font = QFont(self.font_ui, 8, QFont.Medium)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 18.0
        th = 22.0
        tx = max(8.0, min(w - tw - 8.0, anchor_x - tw * 0.5))
        ty = anchor_top - th - 10.0
        if ty < 8.0:
            ty = min(h - th - 8.0, anchor_bottom + 10.0)
        rect = QRectF(tx, ty, tw, th)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(155 * alpha_f)), 1.0))
        painter.setBrush(QColor(13, 15, 21, int(236 * alpha_f)))
        painter.drawRoundedRect(rect, 7.0, 7.0)
        painter.setFont(font)
        painter.setPen(QColor(244, 247, 255, int(242 * alpha_f)))
        painter.drawText(rect, Qt.AlignCenter, text)

    def _paint_click_effect(self, painter: QPainter, ef: dict, now: float, c0, c2):
        pt = ef["pt"]
        bbox = ef["bbox"]
        kind = ef["kind"]

        if now < ef["impact_at"]:
            if bbox is not None:
                pre_t = min(1.0, max(0.0, (now - ef["start"]) / max(0.03, ef["impact_at"] - ef["start"])))
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(75 * pre_t)), 1.0))
                painter.setBrush(QColor(c0[0], c0[1], c0[2], int(10 * pre_t)))
                painter.drawRoundedRect(bbox.adjusted(-1.0, -1.0, 1.0, 1.0), 5.0, 5.0)
            return

        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        ease = _ease_out_expo(p)
        fade = max(0.0, 1.0 - p)

        if bbox is not None:
            box_fade = max(0.0, 1.0 - min(1.0, p / 0.85))
            box = bbox.adjusted(-1.0, -1.0, 1.0, 1.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(145 * box_fade)), 1.05))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(16 * box_fade)))
            painter.drawRoundedRect(box, 5.0, 5.0)

        if pt is None:
            return

        painter.setBrush(Qt.NoBrush)

        if kind == "hover":
            r = 5.0 + ease * 13.0
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(155 * fade)), 1.05))
            painter.drawEllipse(pt, r, r)
            return

        r1 = 4.0 + ease * 23.0
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * fade)), 1.25))
        painter.drawEllipse(pt, r1, r1)

        if kind == "double_click" and p > 0.14:
            p2 = min(1.0, (p - 0.14) / 0.86)
            e2 = _ease_out_expo(p2)
            r2 = 4.0 + e2 * 22.0
            painter.setPen(QPen(QColor(248, 250, 252, int(195 * (1.0 - p2))), 1.15))
            painter.drawEllipse(pt, r2, r2)
        elif kind == "right_click":
            r_arc = 7.0 + ease * 21.0
            arc_rect = QRectF(pt.x() - r_arc, pt.y() - r_arc, r_arc * 2.0, r_arc * 2.0)
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(190 * fade)), 1.25, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(30 * 16), int(115 * 16))
            painter.drawArc(arc_rect, int(210 * 16), int(115 * 16))

        if p < 0.36:
            tick_a = int(230 * (1.0 - p / 0.36))
            arm = 3.5 + ease * 2.0
            painter.setPen(QPen(QColor(248, 250, 252, tick_a), 1.1, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - arm, pt.y()), QPointF(pt.x() + arm, pt.y()))
            painter.drawLine(QPointF(pt.x(), pt.y() - arm), QPointF(pt.x(), pt.y() + arm))

    def _paint_type_effect(self, painter: QPainter, ef: dict, now: float, c0):
        bbox = ef["bbox"]
        pt = ef["pt"]

        if now < ef["impact_at"]:
            if bbox is not None:
                pre_t = min(1.0, max(0.0, (now - ef["start"]) / max(0.03, ef["impact_at"] - ef["start"])))
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(65 * pre_t)), 1.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(bbox.adjusted(-1.0, -1.0, 1.0, 1.0), 5.0, 5.0)
            return

        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        fade = 1.0 if p < 0.62 else max(0.0, (1.0 - p) / 0.38)
        if fade <= 0.02:
            return

        if bbox is not None:
            box = bbox.adjusted(-1.0, -1.0, 1.0, 1.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(130 * fade)), 1.05))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(11 * fade)))
            painter.drawRoundedRect(box, 5.0, 5.0)

            bar_pad = min(4.0, box.height() * 0.16)
            bar_h = max(8.0, box.height() - bar_pad * 2.0)
            bar_rect = QRectF(box.left() + 1.0, box.top() + bar_pad, 2.4, bar_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(235 * fade)))
            painter.drawRoundedRect(bar_rect, 1.2, 1.2)
        elif pt is not None:
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * fade)), 1.8, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x(), pt.y() - 8.0), QPointF(pt.x(), pt.y() + 8.0))

    def _paint_keycap_hud(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        keys = ef["keys"]
        if not keys:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        enter_t = min(1.0, p / 0.18)
        enter_ease = _ease_out_expo(enter_t)
        fade = enter_ease if p < 0.66 else max(0.0, (1.0 - p) / 0.34)
        if fade <= 0.02:
            return

        key_font = QFont(self.font_code, 8, QFont.Bold)
        plus_font = QFont(self.font_ui, 8, QFont.Medium)
        fm_key = QFontMetrics(key_font)

        cap_widths = [max(26.0, fm_key.horizontalAdvance(k) + 16.0) for k in keys]
        plus_w = 13.0
        inner_w = sum(cap_widths) + plus_w * max(0, len(keys) - 1)
        pad_x = 10.0
        pad_y = 6.0
        cap_h = 22.0
        hud_w = inner_w + pad_x * 2.0
        hud_h = cap_h + pad_y * 2.0

        slide = (1.0 - enter_ease) * 8.0
        hx = (w - hud_w) * 0.5
        hy = h - 96.0 + slide
        hud_rect = QRectF(hx, hy, hud_w, hud_h)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, int(48 * fade)))
        painter.drawRoundedRect(hud_rect.adjusted(-2.0, 2.0, 2.0, 5.0), 10.0, 10.0)

        painter.setBrush(QColor(13, 15, 21, int(238 * fade)))
        painter.setPen(QPen(QColor(255, 255, 255, int(30 * fade)), 0.95))
        painter.drawRoundedRect(hud_rect, 9.0, 9.0)

        cur_x = hx + pad_x
        cap_y = hy + pad_y
        for idx, (k_text, cw) in enumerate(zip(keys, cap_widths)):
            cap_rect = QRectF(cur_x, cap_y, cw, cap_h)
            cap_bg = QLinearGradient(cap_rect.topLeft(), cap_rect.bottomLeft())
            cap_bg.setColorAt(0.0, QColor(34, 38, 48, int(230 * fade)))
            cap_bg.setColorAt(1.0, QColor(20, 23, 30, int(235 * fade)))
            painter.setBrush(cap_bg)
            painter.setPen(QPen(QColor(255, 255, 255, int(44 * fade)), 0.9))
            painter.drawRoundedRect(cap_rect, 5.0, 5.0)

            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(115 * fade)), 0.8))
            painter.drawLine(QPointF(cap_rect.left() + 4.0, cap_rect.top() + 0.8), QPointF(cap_rect.right() - 4.0, cap_rect.top() + 0.8))

            painter.setFont(key_font)
            painter.setPen(QColor(248, 250, 252, int(244 * fade)))
            painter.drawText(cap_rect, Qt.AlignCenter, k_text)
            cur_x += cw

            if idx < len(keys) - 1:
                plus_rect = QRectF(cur_x, cap_y, plus_w, cap_h)
                painter.setFont(plus_font)
                painter.setPen(QColor(148, 163, 184, int(155 * fade)))
                painter.drawText(plus_rect, Qt.AlignCenter, "+")
                cur_x += plus_w

    def _paint_scroll_effect(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        pt = ef["pt"] if ef["pt"] is not None else QPointF(w * 0.5, h * 0.5)
        is_up = (ef["direction"] == "up")
        sign = -1.0 if is_up else 1.0

        painter.setBrush(Qt.NoBrush)
        for i in range(2):
            delay = i * 0.16
            lp = (p - delay) / (1.0 - delay)
            if lp <= 0.0 or lp >= 1.0:
                continue
            ease = _ease_out_expo(lp)
            a = int(195 * math.sin(lp * math.pi))
            cy = pt.y() + sign * (-8.0 + i * 7.0 + ease * 18.0)
            cx = pt.x()
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], a), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath()
            if is_up:
                path.moveTo(cx - 6.5, cy + 3.5)
                path.lineTo(cx, cy - 3.5)
                path.lineTo(cx + 6.5, cy + 3.5)
            else:
                path.moveTo(cx - 6.5, cy - 3.5)
                path.lineTo(cx, cy + 3.5)
                path.lineTo(cx + 6.5, cy - 3.5)
            painter.drawPath(path)

    def _paint_drag_effect(self, painter: QPainter, ef: dict, now: float, c0):
        p0 = ef["from_pt"]
        p1 = ef["end_pt"]
        if p0 is None or p1 is None:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        fade = 1.0 if p < 0.55 else max(0.0, (1.0 - p) / 0.45)
        ease = _ease_out_expo(min(1.0, p / 0.62))
        cur_pt = QPointF(p0.x() + (p1.x() - p0.x()) * ease, p0.y() + (p1.y() - p0.y()) * ease)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(175 * fade)), 1.25, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(p0, cur_pt)

        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(200 * fade)), 1.2))
        painter.drawEllipse(p0, 3.0, 3.0)
        painter.drawEllipse(cur_pt, 3.2, 3.2)

    def _paint_scan_effect(self, painter: QPainter, ef: dict, now: float, c0, w: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        region = ef["bbox"] if ef["bbox"] is not None else QRectF(0.0, 0.0, w, 40.0)
        fade = math.sin(p * math.pi)
        ease = _ease_out_expo(p)

        y = region.top() + 1.0
        sweep_w = max(80.0, region.width() * 0.36)
        sx = region.left() - sweep_w + (region.width() + sweep_w) * ease

        painter.save()
        clip_path = QPainterPath()
        clip_path.addRect(QRectF(region.left(), region.top(), region.width(), 16.0))
        painter.setClipPath(clip_path)

        line_g = QLinearGradient(QPointF(sx, y), QPointF(sx + sweep_w, y))
        line_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        line_g.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], int(215 * fade)))
        line_g.setColorAt(0.7, QColor(255, 255, 255, int(195 * fade)))
        line_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setPen(QPen(line_g, 1.5))
        painter.drawLine(QPointF(sx, y), QPointF(sx + sweep_w, y))

        lip_g = QLinearGradient(QPointF(sx, y), QPointF(sx, y + 10.0))
        lip_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(26 * fade)))
        lip_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(lip_g)
        painter.drawRect(QRectF(sx, y, sweep_w, 10.0))
        painter.restore()

    def _paint_safety_brake(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        fade = 1.0 if p < 0.82 else max(0.0, (1.0 - p) / 0.18)
        pulse = 0.72 + 0.28 * math.sin((now - ef["start"]) * 6.5)
        alpha_f = fade * pulse
        bbox = ef["bbox"]
        pt = ef["pt"]

        if bbox is not None:
            box = bbox.adjusted(-2.5, -2.5, 2.5, 2.5)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * alpha_f)), 1.55))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(20 * alpha_f)))
            painter.drawRoundedRect(box, 6.0, 6.0)
            self._paint_micro_prompt(painter, ef["label"] or "Confirm action?", box.center().x(), box.top(), box.bottom(), c0, fade, w, h)
        elif pt is not None:
            r = 15.0 + 2.5 * math.sin((now - ef["start"]) * 6.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * alpha_f)), 1.55))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(22 * alpha_f)))
            painter.drawEllipse(pt, r, r)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(215 * alpha_f)), 1.35, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - 4.5, pt.y() - 4.5), QPointF(pt.x() + 4.5, pt.y() + 4.5))
            painter.drawLine(QPointF(pt.x() + 4.5, pt.y() - 4.5), QPointF(pt.x() - 4.5, pt.y() + 4.5))
            self._paint_micro_prompt(painter, ef["label"] or "Confirm action?", pt.x(), pt.y() - r, pt.y() + r, c0, fade, w, h)

    def _paint_error_effect(self, painter: QPainter, ef: dict, now: float, c0):
        pt = ef["pt"]
        if pt is None:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        ease = _ease_out_expo(p)
        fade = max(0.0, 1.0 - p)
        r = 6.0 + ease * 18.0
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(225 * fade)), 1.4))
        painter.drawEllipse(pt, r, r)
        if p < 0.65:
            xa = int(215 * (1.0 - p / 0.65))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], xa), 1.35, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - 4.0, pt.y() - 4.0), QPointF(pt.x() + 4.0, pt.y() + 4.0))
            painter.drawLine(QPointF(pt.x() + 4.0, pt.y() - 4.0), QPointF(pt.x() - 4.0, pt.y() + 4.0))

    def _paint_effect(self, painter: QPainter, ef: dict, now: float, w: float, h: float):
        kind = ef["kind"]
        tri = get_tri_colors(ef["accent"])
        c0 = tri[0]
        c2 = tri[2]

        if kind == "safety_brake":
            self._paint_safety_brake(painter, ef, now, c0, w, h)
        elif kind == "error":
            self._paint_error_effect(painter, ef, now, c0)
        elif kind in ("hotkey", "press_key"):
            self._paint_keycap_hud(painter, ef, now, c0, w, h)
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._paint_scroll_effect(painter, ef, now, c0, w, h)
        elif kind == "drag":
            self._paint_drag_effect(painter, ef, now, c0)
        elif kind == "scan":
            self._paint_scan_effect(painter, ef, now, c0, w)
        elif kind == "type":
            self._paint_type_effect(painter, ef, now, c0)
        else:
            self._paint_click_effect(painter, ef, now, c0, c2)

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 10.0 or h <= 10.0:
            return

        now = time.perf_counter()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        self._paint_window_sheen(painter, w, h)

        if self._effects:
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
