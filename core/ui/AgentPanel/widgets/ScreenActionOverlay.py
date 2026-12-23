import ctypes
import math
import platform
import time
from ctypes import wintypes

from PyQt5.QtCore import Qt, QTimer, QRect, QRectF, QPointF
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QFont, QFontMetrics, QPainterPath, QRegion
)

from ..core.Theme import get_tri_colors
from ..core.FontRegistry import install_substitutions, get_ui_font, get_code_font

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

_ACTIVE_TICK_MS = 16
_AURA_TICK_MS = 24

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


def _ease_out_cubic(t: float) -> float:
    if t >= 1.0:
        return 1.0
    if t <= 0.0:
        return 0.0
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def _ease_out_quart(t: float) -> float:
    if t >= 1.0:
        return 1.0
    if t <= 0.0:
        return 0.0
    inv = 1.0 - t
    return 1.0 - inv * inv * inv * inv


def _build_spark_path(radius: float, pinch: float = 0.18) -> QPainterPath:
    r = float(radius)
    rk = r * max(0.08, min(0.45, float(pinch)))
    path = QPainterPath()
    path.moveTo(0.0, -r)
    path.cubicTo(0.0, -rk, rk, 0.0, r, 0.0)
    path.cubicTo(rk, 0.0, 0.0, rk, 0.0, r)
    path.cubicTo(0.0, rk, -rk, 0.0, -r, 0.0)
    path.cubicTo(-rk, 0.0, 0.0, -rk, 0.0, -r)
    path.closeSubpath()
    return path


def _quad_bezier_ctrl(p0: QPointF, p1: QPointF) -> QPointF:
    dx = p1.x() - p0.x()
    dy = p1.y() - p0.y()
    dist = math.hypot(dx, dy)
    if dist < 16.0:
        return QPointF((p0.x() + p1.x()) * 0.5, (p0.y() + p1.y()) * 0.5)
    nx = -dy / dist
    ny = dx / dist
    if ny > 0.0:
        nx, ny = -nx, -ny
    arc = min(22.0, dist * 0.055)
    return QPointF((p0.x() + p1.x()) * 0.5 + nx * arc, (p0.y() + p1.y()) * 0.5 + ny * arc)


def _eval_quad_bezier(p0: QPointF, ctrl: QPointF, p1: QPointF, u: float) -> QPointF:
    inv = 1.0 - u
    return QPointF(
        inv * inv * p0.x() + 2.0 * inv * u * ctrl.x() + u * u * p1.x(),
        inv * inv * p0.y() + 2.0 * inv * u * ctrl.y() + u * u * p1.y(),
    )


def _draw_corner_brackets(
    painter: QPainter,
    rect: QRectF,
    arm: float,
    color: QColor,
    width: float = 1.5,
    corner_radius: float = 4.0,
):
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    a = min(arm, rect.width() * 0.34, rect.height() * 0.34)
    if a < 2.5:
        return
    r = min(corner_radius, a * 0.5)

    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

    tl = QPainterPath()
    tl.moveTo(x1, y1 + a)
    tl.lineTo(x1, y1 + r)
    tl.quadTo(x1, y1, x1 + r, y1)
    tl.lineTo(x1 + a, y1)
    painter.drawPath(tl)

    tr = QPainterPath()
    tr.moveTo(x2 - a, y1)
    tr.lineTo(x2 - r, y1)
    tr.quadTo(x2, y1, x2, y1 + r)
    tr.lineTo(x2, y1 + a)
    painter.drawPath(tr)

    bl = QPainterPath()
    bl.moveTo(x1, y2 - a)
    bl.lineTo(x1, y2 - r)
    bl.quadTo(x1, y2, x1 + r, y2)
    bl.lineTo(x1 + a, y2)
    painter.drawPath(bl)

    br = QPainterPath()
    br.moveTo(x2 - a, y2)
    br.lineTo(x2 - r, y2)
    br.quadTo(x2, y2, x2, y2 - r)
    br.lineTo(x2, y2 - a)
    painter.drawPath(br)


class ScreenActionOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._cleaned = False

        install_substitutions()
        self.font_ui = get_ui_font()
        self.font_code = get_code_font()

        self._key_font = QFont(self.font_code, 10, QFont.Bold)
        self._plus_font = QFont(self.font_ui, 9, QFont.Medium)
        self._prompt_font = QFont(self.font_ui, 9, QFont.Medium)
        self._fm_key = QFontMetrics(self._key_font)
        self._fm_prompt = QFontMetrics(self._prompt_font)

        self._aura_active = False
        self._aura_alpha = 0.0
        self._aura_mode = "gui"
        self._aura_owner = ""
        self._win_frame_alpha = 0.0
        self._target_window_rect = None
        self._current_window_rect = None

        init_tri = get_tri_colors("gui")
        self._current_tri = [[float(c) for c in col] for col in init_tri]
        self._target_tri = [list(col) for col in init_tri]

        self._phase = 0.0
        self._last_tick = time.perf_counter()
        self._effects = []
        self._prev_dirty_region = QRegion()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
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
                self._prev_dirty_region = QRegion()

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

    def _needs_high_fps(self) -> bool:
        if self._effects:
            return True
        if 0.005 < self._aura_alpha < 0.995:
            return True
        if 0.005 < self._win_frame_alpha < 0.995:
            return True
        for idx in range(3):
            for c_i in range(3):
                if abs(self._target_tri[idx][c_i] - self._current_tri[idx][c_i]) > 0.8:
                    return True
        return False

    def _update_timer_cadence(self):
        desired = _ACTIVE_TICK_MS if self._needs_high_fps() else _AURA_TICK_MS
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)

    def _ensure_running(self):
        self._sync_screen_geometry()
        self._update_timer_cadence()
        if not self.isVisible():
            self._prev_dirty_region = QRegion()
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
            lx1 = max(3.0, min(w - 12.0, lx1))
            ty1 = max(3.0, min(h - 12.0, ty1))
            rx2 = max(lx1 + 10.0, min(w - 3.0, rx2))
            by2 = max(ty1 + 10.0, min(h - 3.0, by2))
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
            tri = get_tri_colors(self._aura_mode)
            self._target_tri = [list(col) for col in tri]
            if self._aura_alpha <= 0.02:
                self._current_tri = [[float(c) for c in col] for col in tri]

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
        if mapped_win is not None and self._current_window_rect is None:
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
            if self._prev_dirty_region.isEmpty():
                self.update()
            else:
                self.update(self._prev_dirty_region)
                self._prev_dirty_region = QRegion()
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
            "hotkey": 620,
            "press_key": 560,
            "scan": 540,
            "drag": 520,
            "scroll": 440,
            "scroll_up": 440,
            "scroll_down": 440,
            "type": 660,
            "double_click": 480,
            "right_click": 460,
            "hover": 380,
            "click": 420,
            "error": 460,
        }
        default_dur = default_durations.get(kind, 440)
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
            "glide_s": glide_s,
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
            self._win_frame_alpha = 0.0
            self._target_window_rect = None
            self._current_window_rect = None
            self._effects.clear()
            self._prev_dirty_region = QRegion()
            if self._timer.isActive():
                self._timer.stop()
            self.hide()
        elif self.isVisible():
            self._ensure_running()

    def _scan_metrics(self, ef: dict, now: float, w: float, h: float):
        region = ef["bbox"] if ef["bbox"] is not None else QRectF(0.0, 0.0, w, h)
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        ease = _ease_out_cubic(p)
        line_y = region.top() + region.height() * ease
        veil_h = min(76.0, max(26.0, region.height() * 0.22))
        return region, p, line_y, veil_h

    def _compute_dirty_region(self, now: float) -> QRegion:
        w = float(self.width())
        h = float(self.height())
        if w <= 10.0 or h <= 10.0:
            return QRegion()

        bounds = QRect(0, 0, int(w), int(h))
        region = QRegion()

        def _add_rect(rf: QRectF, pad: float = 0.0):
            nonlocal region
            r = rf.adjusted(-pad, -pad, pad, pad).toAlignedRect().intersected(bounds)
            if not r.isEmpty():
                region += r

        if self._aura_alpha > 0.005:
            if self._win_frame_alpha > 0.008 and self._current_window_rect is not None:
                wr = self._current_window_rect
                t = 26.0
                _add_rect(QRectF(wr.left() - t, wr.top() - t, wr.width() + t * 2.0, t * 2.0))
                _add_rect(QRectF(wr.left() - t, wr.bottom() - t, wr.width() + t * 2.0, t * 2.0))
                _add_rect(QRectF(wr.left() - t, wr.top() - t, t * 2.0, wr.height() + t * 2.0))
                _add_rect(QRectF(wr.right() - t, wr.top() - t, t * 2.0, wr.height() + t * 2.0))
            if (1.0 - self._win_frame_alpha) > 0.008:
                c = 54.0
                _add_rect(QRectF(0.0, 0.0, c, c))
                _add_rect(QRectF(w - c, 0.0, c, c))
                _add_rect(QRectF(0.0, h - c, c, c))
                _add_rect(QRectF(w - c, h - c, c, c))
                _add_rect(QRectF(0.0, h - 20.0, w, 20.0))

        for ef in self._effects:
            kind = ef["kind"]
            pt = ef["pt"]
            from_pt = ef["from_pt"]
            end_pt = ef["end_pt"]
            bbox = ef["bbox"]

            if kind in ("hotkey", "press_key"):
                _add_rect(QRectF((w - 580.0) * 0.5, h - 154.0, 580.0, 118.0))
            elif kind == "scan":
                sc_reg, _, line_y, veil_h = self._scan_metrics(ef, now, w, h)
                c = 34.0
                _add_rect(QRectF(sc_reg.left() - 6.0, sc_reg.top() - 6.0, c, c))
                _add_rect(QRectF(sc_reg.right() - c + 6.0, sc_reg.top() - 6.0, c, c))
                _add_rect(QRectF(sc_reg.left() - 6.0, sc_reg.bottom() - c + 6.0, c, c))
                _add_rect(QRectF(sc_reg.right() - c + 6.0, sc_reg.bottom() - c + 6.0, c, c))
                band_top = max(sc_reg.top(), line_y - veil_h - 10.0)
                band_bot = min(sc_reg.bottom(), line_y + 16.0)
                _add_rect(QRectF(sc_reg.left() - 8.0, band_top - 8.0, sc_reg.width() + 16.0, max(24.0, band_bot - band_top + 16.0)))
            elif kind in ("scroll", "scroll_up", "scroll_down"):
                sp = pt if pt is not None else QPointF(w * 0.5, h * 0.5)
                _add_rect(QRectF(sp.x() - 48.0, sp.y() - 58.0, 96.0, 116.0))
            elif kind == "drag":
                if from_pt is not None and end_pt is not None:
                    rx1 = min(from_pt.x(), end_pt.x())
                    ry1 = min(from_pt.y(), end_pt.y())
                    rx2 = max(from_pt.x(), end_pt.x())
                    ry2 = max(from_pt.y(), end_pt.y())
                    _add_rect(QRectF(rx1, ry1, rx2 - rx1, ry2 - ry1), pad=46.0)
            elif kind == "safety_brake":
                if bbox is not None:
                    _add_rect(bbox, pad=24.0)
                    _add_rect(QRectF(bbox.center().x() - 220.0, bbox.top() - 56.0, 440.0, 56.0))
                    _add_rect(QRectF(bbox.center().x() - 220.0, bbox.bottom(), 440.0, 56.0))
                elif pt is not None:
                    _add_rect(QRectF(pt.x() - 40.0, pt.y() - 40.0, 80.0, 80.0))
                    _add_rect(QRectF(pt.x() - 220.0, pt.y() - 78.0, 440.0, 56.0))
                    _add_rect(QRectF(pt.x() - 220.0, pt.y() + 22.0, 440.0, 56.0))
            elif kind == "error":
                if pt is not None:
                    _add_rect(QRectF(pt.x() - 44.0, pt.y() - 44.0, 88.0, 88.0))
            else:
                if pt is not None:
                    _add_rect(QRectF(pt.x() - 54.0, pt.y() - 54.0, 108.0, 108.0))
                if bbox is not None:
                    _add_rect(bbox, pad=20.0)
                if from_pt is not None and pt is not None:
                    rx1 = min(from_pt.x(), pt.x())
                    ry1 = min(from_pt.y(), pt.y())
                    rx2 = max(from_pt.x(), pt.x())
                    ry2 = max(from_pt.y(), pt.y())
                    _add_rect(QRectF(rx1, ry1, rx2 - rx1, ry2 - ry1), pad=36.0)

        return region

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now

        self._phase = (self._phase + dt * 1.9) % (math.pi * 40.0)

        if self._aura_active:
            self._aura_alpha = min(1.0, self._aura_alpha + dt * 5.8)
        else:
            self._aura_alpha = max(0.0, self._aura_alpha - dt * 5.2)

        target_wf = 1.0 if (self._aura_active and self._target_window_rect is not None) else 0.0
        wf_rate = dt * 7.5
        if self._win_frame_alpha < target_wf:
            self._win_frame_alpha = min(target_wf, self._win_frame_alpha + wf_rate)
        elif self._win_frame_alpha > target_wf:
            self._win_frame_alpha = max(target_wf, self._win_frame_alpha - wf_rate)
            if self._win_frame_alpha <= 0.006 and self._target_window_rect is None:
                self._current_window_rect = None

        if self._aura_alpha <= 0.005 and not self._aura_active:
            self._target_window_rect = None
            self._current_window_rect = None
            self._win_frame_alpha = 0.0

        color_rate = min(1.0, dt * 10.5)
        for idx in range(3):
            for c_i in range(3):
                diff = self._target_tri[idx][c_i] - self._current_tri[idx][c_i]
                if abs(diff) < 0.4:
                    self._current_tri[idx][c_i] = float(self._target_tri[idx][c_i])
                else:
                    self._current_tri[idx][c_i] += diff * color_rate

        if self._target_window_rect is not None and self._current_window_rect is not None:
            t = min(1.0, dt * 16.0)
            c = self._current_window_rect
            g = self._target_window_rect
            nx = c.x() + (g.x() - c.x()) * t
            ny = c.y() + (g.y() - c.y()) * t
            nw = c.width() + (g.width() - c.width()) * t
            nh = c.height() + (g.height() - c.height()) * t
            if (
                abs(nx - g.x()) < 0.7
                and abs(ny - g.y()) < 0.7
                and abs(nw - g.width()) < 0.7
                and abs(nh - g.height()) < 0.7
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
            self._prev_dirty_region = QRegion()
            self.hide()
            return

        self._update_timer_cadence()
        curr_dirty = self._compute_dirty_region(now)
        update_region = self._prev_dirty_region.united(curr_dirty)
        self._prev_dirty_region = curr_dirty
        if not update_region.isEmpty():
            self.update(update_region)

    def _paint_aura(self, painter: QPainter, w: float, h: float):
        if self._aura_alpha <= 0.005:
            return
        c0 = [max(0, min(255, int(round(c)))) for c in self._current_tri[0]]
        c1 = [max(0, min(255, int(round(c)))) for c in self._current_tri[1]]
        c2 = [max(0, min(255, int(round(c)))) for c in self._current_tri[2]]

        breathe = 0.82 + 0.18 * math.sin(self._phase * 1.2)
        glide_center = 0.5 + 0.28 * math.sin(self._phase * 0.75)

        if self._win_frame_alpha > 0.008 and self._current_window_rect is not None:
            a_scale = self._aura_alpha * self._win_frame_alpha * breathe
            rect = self._current_window_rect.adjusted(1.0, 1.0, -1.0, -1.0)
            painter.setBrush(Qt.NoBrush)

            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(22 * a_scale)), 4.0))
            painter.drawRoundedRect(rect, 9.0, 9.0)

            border_g = QLinearGradient(rect.topLeft(), rect.bottomRight())
            border_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(82 * a_scale)))
            border_g.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], int(40 * a_scale)))
            border_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], int(72 * a_scale)))
            painter.setPen(QPen(border_g, 1.15))
            painter.drawRoundedRect(rect, 8.0, 8.0)

            _draw_corner_brackets(
                painter,
                rect.adjusted(-1.0, -1.0, 1.0, 1.0),
                arm=16.0,
                color=QColor(c0[0], c0[1], c0[2], int(195 * a_scale)),
                width=1.8,
                corner_radius=8.0,
            )

            y = rect.top() + 0.6
            sheen = QLinearGradient(QPointF(rect.left(), y), QPointF(rect.right(), y))
            sheen.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            sheen.setColorAt(max(0.05, glide_center - 0.24), QColor(c0[0], c0[1], c0[2], int(78 * a_scale)))
            sheen.setColorAt(glide_center, QColor(255, 255, 255, int(175 * a_scale)))
            sheen.setColorAt(min(0.95, glide_center + 0.24), QColor(c2[0], c2[1], c2[2], int(72 * a_scale)))
            sheen.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setPen(QPen(sheen, 1.6))
            painter.drawLine(QPointF(rect.left() + 10.0, y), QPointF(rect.right() - 10.0, y))

        fs_factor = 1.0 - self._win_frame_alpha
        if fs_factor > 0.008:
            a_scale = self._aura_alpha * fs_factor * breathe
            frame_rect = QRectF(8.0, 8.0, max(20.0, w - 16.0), max(20.0, h - 16.0))
            _draw_corner_brackets(
                painter,
                frame_rect,
                arm=24.0,
                color=QColor(c0[0], c0[1], c0[2], int(165 * a_scale)),
                width=1.9,
                corner_radius=6.0,
            )

            y_bot = h - 2.0
            sheen = QLinearGradient(QPointF(0.0, y_bot), QPointF(w, y_bot))
            sheen.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            sheen.setColorAt(max(0.08, glide_center - 0.26), QColor(c0[0], c0[1], c0[2], int(68 * a_scale)))
            sheen.setColorAt(glide_center, QColor(255, 255, 255, int(155 * a_scale)))
            sheen.setColorAt(min(0.92, glide_center + 0.26), QColor(c2[0], c2[1], c2[2], int(64 * a_scale)))
            sheen.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(sheen, 1.6))
            painter.drawLine(QPointF(16.0, y_bot), QPointF(w - 16.0, y_bot))

    def _paint_comet_trail(self, painter: QPainter, ef: dict, now: float, c0, c2):
        p0 = ef["from_pt"]
        p1 = ef["pt"]
        if p0 is None or p1 is None:
            return
        glide_s = ef["glide_s"]
        if glide_s <= 0.02:
            return
        dist = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
        if dist < 24.0:
            return

        ctrl = _quad_bezier_ctrl(p0, p1)
        if now < ef["impact_at"]:
            t = min(1.0, max(0.0, (now - ef["start"]) / glide_s))
            u_head = _ease_out_quart(t)
            u_tail = max(0.0, u_head - 0.42)
            fade = 1.0
        else:
            post_t = (now - ef["impact_at"]) / 0.16
            if post_t >= 1.0:
                return
            u_head = 1.0
            u_tail = 0.58 + 0.42 * _ease_out_cubic(post_t)
            fade = 1.0 - post_t

        if u_head <= u_tail + 0.01:
            return

        segs = 10
        prev_p = _eval_quad_bezier(p0, ctrl, p1, u_tail)
        for i in range(1, segs + 1):
            frac = i / float(segs)
            u = u_tail + (u_head - u_tail) * frac
            cur_p = _eval_quad_bezier(p0, ctrl, p1, u)
            seg_alpha = int(175 * (frac ** 1.7) * fade)
            seg_w = 0.8 + 2.0 * frac
            col = QColor(
                int(c2[0] + (c0[0] - c2[0]) * frac),
                int(c2[1] + (c0[1] - c2[1]) * frac),
                int(c2[2] + (c0[2] - c2[2]) * frac),
                seg_alpha,
            )
            painter.setPen(QPen(col, seg_w, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(prev_p, cur_p)
            prev_p = cur_p

        if now < ef["impact_at"]:
            tip_glow = QRadialGradient(prev_p, 9.0)
            tip_glow.setColorAt(0.0, QColor(255, 255, 255, 210))
            tip_glow.setColorAt(0.45, QColor(c0[0], c0[1], c0[2], 125))
            tip_glow.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(tip_glow)
            painter.drawEllipse(prev_p, 9.0, 9.0)

    def _paint_micro_prompt(
        self,
        painter: QPainter,
        text: str,
        anchor_x: float,
        anchor_top: float,
        anchor_bottom: float,
        c0,
        alpha_f: float,
        w: float,
        h: float,
    ):
        if not text or alpha_f <= 0.02:
            return
        tw = min(340.0, float(self._fm_prompt.horizontalAdvance(text)) + 34.0)
        th = 28.0
        tx = max(10.0, min(w - tw - 10.0, anchor_x - tw * 0.5))
        ty = anchor_top - th - 12.0
        if ty < 10.0:
            ty = min(h - th - 10.0, anchor_bottom + 12.0)
        rect = QRectF(tx, ty, tw, th)

        painter.setPen(Qt.NoPen)
        for dl, dt, dr, db, sa in ((-3.0, 1.0, 3.0, 6.0, 18), (-1.2, 1.0, 1.2, 3.0, 32)):
            painter.setBrush(QColor(0, 0, 0, int(sa * alpha_f)))
            painter.drawRoundedRect(rect.adjusted(dl, dt, dr, db), 10.0, 10.0)

        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, QColor(20, 22, 30, int(244 * alpha_f)))
        bg.setColorAt(1.0, QColor(10, 12, 18, int(248 * alpha_f)))
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(165 * alpha_f)), 1.0))
        painter.drawRoundedRect(rect, 9.0, 9.0)

        dx = rect.left() + 13.0
        dy = rect.center().y()
        diamond = QPainterPath()
        diamond.moveTo(dx, dy - 4.2)
        diamond.lineTo(dx + 4.2, dy)
        diamond.lineTo(dx, dy + 4.2)
        diamond.lineTo(dx - 4.2, dy)
        diamond.closeSubpath()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(c0[0], c0[1], c0[2], int(235 * alpha_f)))
        painter.drawPath(diamond)

        painter.setFont(self._prompt_font)
        painter.setPen(QColor(246, 249, 255, int(244 * alpha_f)))
        text_rect = rect.adjusted(22.0, 0.0, -10.0, 0.0)
        elided = self._fm_prompt.elidedText(text, Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

    def _paint_click_effect(self, painter: QPainter, ef: dict, now: float, c0, c2):
        pt = ef["pt"]
        bbox = ef["bbox"]
        kind = ef["kind"]

        self._paint_comet_trail(painter, ef, now, c0, c2)

        if now < ef["impact_at"]:
            if bbox is not None:
                pre_t = min(1.0, max(0.0, (now - ef["start"]) / max(0.02, ef["impact_at"] - ef["start"])))
                ease = _ease_out_cubic(pre_t)
                pad = 6.0 * (1.0 - ease) + 1.5
                box = bbox.adjusted(-pad, -pad, pad, pad)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(c0[0], c0[1], c0[2], int(12 * ease)))
                painter.drawRoundedRect(box, 6.0, 6.0)
                _draw_corner_brackets(
                    painter,
                    box,
                    arm=9.0,
                    color=QColor(c0[0], c0[1], c0[2], int(185 * ease)),
                    width=1.45,
                    corner_radius=4.5,
                )
            return

        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        ease = _ease_out_expo(p)
        fade = max(0.0, 1.0 - p)

        if bbox is not None:
            box_fade = max(0.0, 1.0 - min(1.0, p / 0.82))
            box = bbox.adjusted(-1.5, -1.5, 1.5, 1.5)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(95 * box_fade)), 1.0))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(18 * box_fade)))
            painter.drawRoundedRect(box, 6.0, 6.0)
            _draw_corner_brackets(
                painter,
                box,
                arm=9.5,
                color=QColor(c0[0], c0[1], c0[2], int(215 * box_fade)),
                width=1.5,
                corner_radius=5.0,
            )

        if pt is None:
            return

        if kind == "hover":
            r = 5.0 + ease * 15.0
            halo = QRadialGradient(pt, r + 6.0)
            halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(42 * fade)))
            halo.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(pt, r + 6.0, r + 6.0)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(165 * fade)), 1.1))
            painter.drawEllipse(pt, r, r)
            return

        if p < 0.48:
            bf = 1.0 - (p / 0.48)
            bloom_r = 12.0 + ease * 20.0
            bloom = QRadialGradient(pt, bloom_r)
            bloom.setColorAt(0.0, QColor(255, 255, 255, int(115 * bf)))
            bloom.setColorAt(0.35, QColor(c0[0], c0[1], c0[2], int(75 * bf)))
            bloom.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bloom)
            painter.drawEllipse(pt, bloom_r, bloom_r)

        painter.setBrush(Qt.NoBrush)
        r1 = 4.5 + ease * 26.0
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(232 * fade)), 1.45))
        painter.drawEllipse(pt, r1, r1)

        r_in = 2.5 + ease * 16.0
        painter.setPen(QPen(QColor(255, 255, 255, int(110 * (fade ** 1.3))), 0.95))
        painter.drawEllipse(pt, r_in, r_in)

        if kind == "double_click" and p > 0.16:
            p2 = min(1.0, (p - 0.16) / 0.84)
            e2 = _ease_out_expo(p2)
            r2 = 4.5 + e2 * 25.0
            painter.setPen(QPen(QColor(248, 250, 252, int(215 * (1.0 - p2))), 1.35))
            painter.drawEllipse(pt, r2, r2)
        elif kind == "right_click":
            r_arc = 7.5 + ease * 23.0
            arc_rect = QRectF(pt.x() - r_arc, pt.y() - r_arc, r_arc * 2.0, r_arc * 2.0)
            rot = 26.0 + ease * 38.0
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(210 * fade)), 1.5, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(rot * 16), int(110 * 16))
            painter.drawArc(arc_rect, int((rot + 180.0) * 16), int(110 * 16))

        if p < 0.40:
            sp = p / 0.40
            spark_a = int(242 * (1.0 - sp))
            spark_r = 5.0 + _ease_out_cubic(sp) * 5.2
            painter.save()
            painter.translate(pt)
            painter.rotate(45.0 * sp)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, spark_a))
            painter.drawPath(_build_spark_path(spark_r, 0.16))
            painter.restore()

    def _paint_type_effect(self, painter: QPainter, ef: dict, now: float, c0, c2):
        bbox = ef["bbox"]
        pt = ef["pt"]

        self._paint_comet_trail(painter, ef, now, c0, c2)

        if now < ef["impact_at"]:
            if bbox is not None:
                pre_t = min(1.0, max(0.0, (now - ef["start"]) / max(0.02, ef["impact_at"] - ef["start"])))
                ease = _ease_out_cubic(pre_t)
                pad = 5.0 * (1.0 - ease) + 1.5
                _draw_corner_brackets(
                    painter,
                    bbox.adjusted(-pad, -pad, pad, pad),
                    arm=8.5,
                    color=QColor(c0[0], c0[1], c0[2], int(165 * ease)),
                    width=1.4,
                    corner_radius=4.5,
                )
            return

        rem_dur = max(0.08, ef["duration"] - (ef["impact_at"] - ef["start"]))
        p = min(1.0, max(0.0, (now - ef["impact_at"]) / rem_dur))
        fade = 1.0 if p < 0.65 else max(0.0, (1.0 - p) / 0.35)
        if fade <= 0.02:
            return

        if bbox is not None:
            box = bbox.adjusted(-1.5, -1.5, 1.5, 1.5)
            clip_p = QPainterPath()
            clip_p.addRoundedRect(box, 6.0, 6.0)
            painter.save()
            painter.setClipPath(clip_p)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(15 * fade)))
            painter.drawRect(box)

            sw_w = max(36.0, box.width() * 0.38)
            sx = box.left() - sw_w + _ease_out_cubic(p) * (box.width() + sw_w * 1.4)
            shimmer = QLinearGradient(QPointF(sx, box.top()), QPointF(sx + sw_w, box.top()))
            shimmer.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            shimmer.setColorAt(0.5, QColor(c0[0], c0[1], c0[2], int(46 * fade)))
            shimmer.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(shimmer)
            painter.drawRect(box)
            painter.restore()

            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(140 * fade)), 1.15))
            painter.drawRoundedRect(box, 6.0, 6.0)

            pulse = 0.65 + 0.35 * math.sin((now - ef["impact_at"]) * 14.0)
            bar_pad = min(4.0, box.height() * 0.16)
            bar_h = max(10.0, box.height() - bar_pad * 2.0)
            bar_rect = QRectF(box.left() + 2.0, box.top() + bar_pad, 2.6, bar_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(240 * fade * pulse)))
            painter.drawRoundedRect(bar_rect, 1.3, 1.3)
        elif pt is not None:
            pulse = 0.65 + 0.35 * math.sin((now - ef["impact_at"]) * 14.0)
            glow = QRadialGradient(pt, 14.0)
            glow.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(65 * fade * pulse)))
            glow.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(pt, 14.0, 14.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(235 * fade * pulse)), 2.2, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x(), pt.y() - 10.0), QPointF(pt.x(), pt.y() + 10.0))

    def _paint_keycap_hud(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        keys = ef["keys"]
        if not keys:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        enter_t = min(1.0, p / 0.16)
        enter_ease = _ease_out_expo(enter_t)
        fade = enter_ease if p < 0.70 else max(0.0, (1.0 - p) / 0.30)
        if fade <= 0.02:
            return

        press_dip = math.sin(min(1.0, p / 0.24) * math.pi) * 1.8

        cap_widths = [max(32.0, float(self._fm_key.horizontalAdvance(k)) + 20.0) for k in keys]
        plus_w = 16.0
        inner_w = sum(cap_widths) + plus_w * max(0, len(keys) - 1)
        pad_x = 13.0
        pad_y = 9.0
        cap_h = 28.0
        hud_w = min(w - 32.0, inner_w + pad_x * 2.0)
        hud_h = cap_h + pad_y * 2.0

        slide = (1.0 - enter_ease) * 12.0
        hx = (w - hud_w) * 0.5
        hy = h - 108.0 + slide
        hud_rect = QRectF(hx, hy, hud_w, hud_h)
        radius = 13.0

        painter.setPen(Qt.NoPen)
        for dl, dt, dr, db, sa in (
            (-5.0, 0.0, 5.0, 9.0, 12),
            (-2.5, 1.5, 2.5, 5.5, 24),
            (-0.8, 1.0, 0.8, 2.5, 36),
        ):
            painter.setBrush(QColor(0, 0, 0, int(sa * fade)))
            painter.drawRoundedRect(hud_rect.adjusted(dl, dt, dr, db), radius + 1.5, radius + 1.5)

        hud_clip = QPainterPath()
        hud_clip.addRoundedRect(hud_rect, radius, radius)
        painter.save()
        painter.setClipPath(hud_clip)

        bg = QLinearGradient(hud_rect.topLeft(), hud_rect.bottomLeft())
        bg.setColorAt(0.0, QColor(19, 22, 30, int(246 * fade)))
        bg.setColorAt(1.0, QColor(9, 11, 16, int(252 * fade)))
        painter.setBrush(bg)
        painter.drawRect(hud_rect)

        top_glint = QLinearGradient(
            QPointF(hud_rect.left() + 12.0, hud_rect.top() + 0.6),
            QPointF(hud_rect.right() - 12.0, hud_rect.top() + 0.6),
        )
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_glint.setColorAt(0.35, QColor(c0[0], c0[1], c0[2], int(75 * fade)))
        top_glint.setColorAt(0.65, QColor(255, 255, 255, int(48 * fade)))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(hud_rect.left() + 12.0, hud_rect.top() + 0.5, max(0.0, hud_rect.width() - 24.0), 1.0))
        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, int(34 * fade)), 1.0))
        painter.drawRoundedRect(hud_rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        cur_x = hx + (hud_w - inner_w) * 0.5
        cap_y = hy + pad_y
        for idx, (k_text, cw) in enumerate(zip(keys, cap_widths)):
            base_rect = QRectF(cur_x, cap_y + 2.0, cw, cap_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(4, 6, 10, int(190 * fade)))
            painter.drawRoundedRect(base_rect, 7.0, 7.0)

            cap_rect = QRectF(cur_x, cap_y + press_dip, cw, cap_h - 1.5)
            cap_bg = QLinearGradient(cap_rect.topLeft(), cap_rect.bottomLeft())
            cap_bg.setColorAt(0.0, QColor(38, 43, 55, int(238 * fade)))
            cap_bg.setColorAt(1.0, QColor(20, 23, 31, int(242 * fade)))
            painter.setBrush(cap_bg)
            painter.setPen(QPen(QColor(255, 255, 255, int(48 * fade)), 0.95))
            painter.drawRoundedRect(cap_rect, 7.0, 7.0)

            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(145 * fade)), 0.95))
            painter.drawLine(
                QPointF(cap_rect.left() + 5.0, cap_rect.top() + 0.9),
                QPointF(cap_rect.right() - 5.0, cap_rect.top() + 0.9),
            )

            painter.setFont(self._key_font)
            painter.setPen(QColor(248, 250, 252, int(246 * fade)))
            painter.drawText(cap_rect, Qt.AlignCenter, k_text)
            cur_x += cw

            if idx < len(keys) - 1:
                plus_rect = QRectF(cur_x, cap_y, plus_w, cap_h)
                painter.setFont(self._plus_font)
                painter.setPen(QColor(148, 163, 184, int(165 * fade)))
                painter.drawText(plus_rect, Qt.AlignCenter, "+")
                cur_x += plus_w

    def _paint_scroll_effect(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        pt = ef["pt"] if ef["pt"] is not None else QPointF(w * 0.5, h * 0.5)
        is_up = (ef["direction"] == "up")
        sign = -1.0 if is_up else 1.0

        env = math.sin(p * math.pi)
        halo = QRadialGradient(pt, 26.0)
        halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(34 * env)))
        halo.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(pt, 26.0, 26.0)

        painter.setBrush(Qt.NoBrush)
        for i in range(3):
            delay = i * 0.13
            lp = (p - delay) / (1.0 - delay)
            if lp <= 0.0 or lp >= 1.0:
                continue
            ease = _ease_out_expo(lp)
            a = int(215 * math.sin(lp * math.pi))
            cy = pt.y() + sign * (-14.0 + i * 8.5 + ease * 24.0)
            cx = pt.x()
            col = c0 if i < 2 else c2
            painter.setPen(QPen(QColor(col[0], col[1], col[2], a), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath()
            if is_up:
                path.moveTo(cx - 7.5, cy + 4.0)
                path.lineTo(cx, cy - 4.0)
                path.lineTo(cx + 7.5, cy + 4.0)
            else:
                path.moveTo(cx - 7.5, cy - 4.0)
                path.lineTo(cx, cy + 4.0)
                path.lineTo(cx + 7.5, cy - 4.0)
            painter.drawPath(path)

    def _paint_drag_effect(self, painter: QPainter, ef: dict, now: float, c0, c2):
        p0 = ef["from_pt"]
        p1 = ef["end_pt"]
        if p0 is None or p1 is None:
            return
        total = max(0.05, ef["duration"])
        elapsed = max(0.0, now - ef["start"])
        p = min(1.0, elapsed / total)
        move_dur = ef["glide_s"] if ef["glide_s"] > 0.05 else total * 0.62
        move_p = min(1.0, elapsed / max(0.05, move_dur))
        u_cur = _ease_out_cubic(move_p)
        fade = 1.0 if p < 0.62 else max(0.0, (1.0 - p) / 0.38)
        if fade <= 0.02:
            return

        ctrl = _quad_bezier_ctrl(p0, p1)
        cur_pt = _eval_quad_bezier(p0, ctrl, p1, u_cur)

        path = QPainterPath()
        path.moveTo(p0)
        segs = 14
        for i in range(1, segs + 1):
            u = u_cur * (i / float(segs))
            path.lineTo(_eval_quad_bezier(p0, ctrl, p1, u))

        tether_g = QLinearGradient(p0, cur_pt)
        tether_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], int(115 * fade)))
        tether_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], int(225 * fade)))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(46 * fade)), 4.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(path)
        painter.setPen(QPen(tether_g, 1.6, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(path)

        painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(205 * fade)), 1.3))
        painter.drawEllipse(p0, 3.8, 3.8)

        orb_g = QRadialGradient(cur_pt, 10.0)
        orb_g.setColorAt(0.0, QColor(255, 255, 255, int(235 * fade)))
        orb_g.setColorAt(0.45, QColor(c0[0], c0[1], c0[2], int(145 * fade)))
        orb_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(orb_g)
        painter.drawEllipse(cur_pt, 10.0, 10.0)

        if move_p >= 0.96:
            drop_t = min(1.0, (elapsed - move_dur * 0.96) / max(0.12, total - move_dur * 0.96))
            drop_r = 5.0 + _ease_out_expo(drop_t) * 18.0
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(200 * (1.0 - drop_t))), 1.3))
            painter.drawEllipse(p1, drop_r, drop_r)

    def _paint_scan_effect(self, painter: QPainter, ef: dict, now: float, c0, c2, w: float, h: float):
        region, p, line_y, veil_h = self._scan_metrics(ef, now, w, h)
        fade = math.sin(p * math.pi)
        if fade <= 0.02:
            return

        _draw_corner_brackets(
            painter,
            region.adjusted(1.5, 1.5, -1.5, -1.5),
            arm=18.0,
            color=QColor(c0[0], c0[1], c0[2], int(185 * fade)),
            width=1.6,
            corner_radius=6.0,
        )

        clip_path = QPainterPath()
        clip_path.addRoundedRect(region, 8.0, 8.0)
        painter.save()
        painter.setClipPath(clip_path, Qt.IntersectClip)

        veil_top = max(region.top(), line_y - veil_h)
        veil_rect = QRectF(region.left(), veil_top, region.width(), max(0.0, line_y - veil_top))
        if veil_rect.height() > 1.0:
            veil_g = QLinearGradient(QPointF(region.left(), veil_top), QPointF(region.left(), line_y))
            veil_g.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 0))
            veil_g.setColorAt(0.68, QColor(c0[0], c0[1], c0[2], int(20 * fade)))
            veil_g.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], int(56 * fade)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(veil_g)
            painter.drawRect(veil_rect)

        glow_g = QLinearGradient(QPointF(region.left(), line_y), QPointF(region.right(), line_y))
        glow_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        glow_g.setColorAt(0.18, QColor(c0[0], c0[1], c0[2], int(90 * fade)))
        glow_g.setColorAt(0.50, QColor(255, 255, 255, int(115 * fade)))
        glow_g.setColorAt(0.82, QColor(c2[0], c2[1], c2[2], int(85 * fade)))
        glow_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(glow_g, 5.0))
        painter.drawLine(QPointF(region.left(), line_y), QPointF(region.right(), line_y))

        line_g = QLinearGradient(QPointF(region.left(), line_y), QPointF(region.right(), line_y))
        line_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
        line_g.setColorAt(0.15, QColor(c0[0], c0[1], c0[2], int(220 * fade)))
        line_g.setColorAt(0.50, QColor(255, 255, 255, int(245 * fade)))
        line_g.setColorAt(0.85, QColor(c2[0], c2[1], c2[2], int(210 * fade)))
        line_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setPen(QPen(line_g, 1.7))
        painter.drawLine(QPointF(region.left(), line_y), QPointF(region.right(), line_y))
        painter.restore()

    def _paint_safety_brake(self, painter: QPainter, ef: dict, now: float, c0, w: float, h: float):
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        fade = 1.0 if p < 0.82 else max(0.0, (1.0 - p) / 0.18)
        pulse = 0.72 + 0.28 * math.sin((now - ef["start"]) * 6.5)
        alpha_f = fade * pulse
        bbox = ef["bbox"]
        pt = ef["pt"]

        if bbox is not None:
            box = bbox.adjusted(-3.0, -3.0, 3.0, 3.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(125 * alpha_f)), 1.1))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(24 * alpha_f)))
            painter.drawRoundedRect(box, 7.0, 7.0)
            _draw_corner_brackets(
                painter,
                box.adjusted(-1.0, -1.0, 1.0, 1.0),
                arm=11.0,
                color=QColor(c0[0], c0[1], c0[2], int(242 * alpha_f)),
                width=2.0,
                corner_radius=6.0,
            )
            self._paint_micro_prompt(
                painter,
                ef["label"] or "Confirm action?",
                box.center().x(),
                box.top(),
                box.bottom(),
                c0,
                fade,
                w,
                h,
            )
        elif pt is not None:
            r = 16.0 + 2.5 * math.sin((now - ef["start"]) * 6.0)
            halo = QRadialGradient(pt, r + 10.0)
            halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(65 * alpha_f)))
            halo.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(pt, r + 10.0, r + 10.0)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(235 * alpha_f)), 1.75))
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(26 * alpha_f)))
            painter.drawEllipse(pt, r, r)
            painter.setPen(QPen(QColor(248, 250, 252, int(230 * alpha_f)), 1.5, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - 4.5, pt.y() - 4.5), QPointF(pt.x() + 4.5, pt.y() + 4.5))
            painter.drawLine(QPointF(pt.x() + 4.5, pt.y() - 4.5), QPointF(pt.x() - 4.5, pt.y() + 4.5))
            self._paint_micro_prompt(
                painter,
                ef["label"] or "Confirm action?",
                pt.x(),
                pt.y() - r,
                pt.y() + r,
                c0,
                fade,
                w,
                h,
            )

    def _paint_error_effect(self, painter: QPainter, ef: dict, now: float, c0):
        pt = ef["pt"]
        if pt is None:
            return
        p = min(1.0, max(0.0, (now - ef["start"]) / max(0.05, ef["duration"])))
        ease = _ease_out_expo(p)
        fade = max(0.0, 1.0 - p)

        if p < 0.5:
            bf = 1.0 - (p / 0.5)
            bloom = QRadialGradient(pt, 22.0)
            bloom.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(85 * bf)))
            bloom.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bloom)
            painter.drawEllipse(pt, 22.0, 22.0)

        r = 6.0 + ease * 20.0
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(235 * fade)), 1.55))
        painter.drawEllipse(pt, r, r)
        if p < 0.72:
            xa = int(232 * (1.0 - p / 0.72))
            arm = 4.6 * _ease_out_cubic(min(1.0, p / 0.25))
            painter.setPen(QPen(QColor(248, 250, 252, xa), 1.55, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(pt.x() - arm, pt.y() - arm), QPointF(pt.x() + arm, pt.y() + arm))
            painter.drawLine(QPointF(pt.x() + arm, pt.y() - arm), QPointF(pt.x() - arm, pt.y() + arm))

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
            self._paint_keycap_hud(painter, ef, now, c0, c2, w, h)
        elif kind in ("scroll", "scroll_up", "scroll_down"):
            self._paint_scroll_effect(painter, ef, now, c0, c2, w, h)
        elif kind == "drag":
            self._paint_drag_effect(painter, ef, now, c0, c2)
        elif kind == "scan":
            self._paint_scan_effect(painter, ef, now, c0, c2, w, h)
        elif kind == "type":
            self._paint_type_effect(painter, ef, now, c0, c2)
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
        painter.setClipRegion(event.region())

        self._paint_aura(painter, w, h)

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
        self._win_frame_alpha = 0.0
        self._aura_owner = ""
        self._target_window_rect = None
        self._current_window_rect = None
        self._prev_dirty_region = QRegion()
        self.hide()
