import ctypes
import math
import platform
import re
import time
from ctypes import wintypes

from PyQt5.QtCore import Qt, QTimer, QRect, QRectF, QPointF, QSize
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtGui import (
    QPainter, QLinearGradient, QRadialGradient, QPen, QColor,
    QPainterPath, QFont, QFontMetrics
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
_SWP_FRAMECHANGED = 0x0020

_EMOTION_TAG_RE = re.compile(r"^\s*\[([a-zA-Z_ -]{2,24})\]\s*")
_MD_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*|__([^_\n]+)__")
_MD_CODE_RE = re.compile(r"`([^`\n]+)`")


def _extract_mood_and_text(raw: str, explicit_mood: str = ""):
    text = str(raw or "")
    mood = str(explicit_mood or "").strip()
    m = _EMOTION_TAG_RE.match(text)
    if m:
        if not mood:
            mood = m.group(1).strip()
        text = text[m.end():]
    clean = re.sub(r"\r\n?", "\n", text).strip()
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    display = _MD_BOLD_RE.sub(lambda x: x.group(1) or x.group(2) or "", clean)
    display = _MD_CODE_RE.sub(lambda x: x.group(1) or "", display)
    return mood.capitalize() if mood else "", clean, display


def _format_jarvis_copy(state: str, title: str, detail: str) -> str:
    raw = _EMOTION_TAG_RE.sub("", (detail or "").strip()).strip()
    if state == "done":
        if raw:
            first_line = raw.splitlines()[0].strip()
            return first_line[:68]
        return "Done"
    if state == "aborted":
        return "Halted"
    if state == "escalate":
        return raw[:60] if raw else "Handing off to Agentic"
    if state == "warning":
        if raw:
            return f"Hold — {raw}" if not raw.lower().startswith("confirm") else raw
        return "Hold — confirm action?"
    if state == "error":
        return raw[:64] if raw else "Action failed"

    if not raw:
        return title or "Working"

    low = raw.lower()
    if low == "inspecting active screen":
        return "Reading screen"
    if low == "launching target app":
        return "Launching app"

    m_click = re.match(r"^(double_|right_)?click_by_id\s+#\d+(?:\s+'([^']+)')?", raw, re.IGNORECASE)
    if m_click:
        prefix = (m_click.group(1) or "").lower()
        lbl = (m_click.group(2) or "").strip()
        verb = "Opening" if prefix == "double_" else ("Inspecting" if prefix == "right_" else "Selecting")
        return f"{verb} {lbl}" if lbl else verb
    if low.startswith("type ("):
        return "Entering text"
    if low.startswith("focus "):
        return f"Switching to {raw[6:].strip()}"
    if low.startswith("hotkey "):
        combo = raw[7:].strip().replace(" ", "").upper()
        return f"Shortcut · {combo}"
    if low.startswith("press "):
        return f"Key · {raw[6:].strip().upper()}"
    if low.startswith("sequence "):
        return "Executing sequence"
    if low == "scroll_down":
        return "Scrolling down"
    if low == "scroll_up":
        return "Scrolling up"
    if low.startswith("open "):
        return f"Opening {raw[5:].strip()}"
    if low.startswith("close "):
        return f"Closing {raw[6:].strip()}"
    return raw[:64]


def _build_spark_path(radius: float, pinch: float) -> QPainterPath:
    k = max(0.08, min(0.46, float(pinch)))
    r = float(radius)
    rk = r * k
    path = QPainterPath()
    path.moveTo(0.0, -r)
    path.cubicTo(0.0, -rk, rk, 0.0, r, 0.0)
    path.cubicTo(rk, 0.0, 0.0, rk, 0.0, r)
    path.cubicTo(0.0, rk, -rk, 0.0, -r, 0.0)
    path.cubicTo(-rk, 0.0, 0.0, -rk, 0.0, -r)
    path.closeSubpath()
    return path


def _spring_step(val: float, vel: float, target: float, stiffness: float, damping: float, dt: float):
    steps = 2 if dt > 0.018 else 1
    sub_dt = dt / float(steps)
    for _ in range(steps):
        force = (target - val) * stiffness
        vel = (vel + force * sub_dt) * max(0.0, 1.0 - damping * sub_dt)
        val += vel * sub_dt
    if abs(target - val) < 0.08 and abs(vel) < 0.08:
        return target, 0.0
    return val, vel


class FastHudPill(QWidget):
    CANVAS_W = 560
    CANVAS_H = 380
    TOP_ANCHOR_Y = 14.0
    PILL_H = 48.0
    ORB_W = 50.0
    MIN_PILL_W = 172.0
    MAX_PILL_W = 480.0
    MIN_CARD_W = 320.0
    MAX_CARD_W = 504.0
    MIN_CARD_H = 104.0
    MAX_CARD_H = 336.0

    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._win32_interactive = None
        self._cleaned = False

        install_substitutions()
        self.font_ui = get_ui_font()
        self.font_code = get_code_font()

        self._pill_font = QFont(self.font_ui, 10, QFont.Medium)
        self._pill_font.setLetterSpacing(QFont.PercentageSpacing, 101)
        self._esc_font = QFont(self.font_code, 8, QFont.Bold)
        self._header_font = QFont(self.font_ui, 10, QFont.Bold)
        self._header_font.setLetterSpacing(QFont.PercentageSpacing, 102)
        self._mood_font = QFont(self.font_ui, 8, QFont.DemiBold)
        self._body_font = QFont(self.font_ui, 10, QFont.Normal)
        self._btn_font = QFont(self.font_ui, 8, QFont.DemiBold)

        self._mode = "pill"
        self._state = "idle"
        self._hiding = False
        self._show_esc = False
        self._step = 0
        self._total_steps = 0
        self._progress = 0.0
        self._target_progress = 0.0

        self._whisper_text = ""
        self._prev_whisper_text = ""
        self._text_blend = 1.0

        self._reply_raw_text = ""
        self._reply_display_text = ""
        self._reply_mood = ""
        self._reply_streaming = False
        self._reply_resolved_sfx = False

        self._phase = 0.0
        self._beam_phase = 0.0
        self._sweep_pos = -1.0
        self._spark_rot = 0.0
        self._spark_pinch = 0.25
        self._target_pinch = 0.25
        self._recoil = 0.0
        self._done_progress = 0.0
        self._error_progress = 0.0

        self._w = self.ORB_W
        self._w_vel = 0.0
        self._target_w = self.ORB_W
        self._h = self.PILL_H
        self._h_vel = 0.0
        self._target_h = self.PILL_H
        self._y_off = -12.0
        self._y_vel = 0.0
        self._target_y_off = 0.0
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._expand = 0.0
        self._expand_vel = 0.0
        self._target_expand = 0.0

        self._auto_hide_total = 0.0
        self._auto_hide_elapsed = 0.0
        self._hovered = False
        self._hover_copy = False
        self._hover_close = False
        self._copied_until = 0.0
        self._card_rect = QRectF()
        self._copy_rect = QRectF()
        self._close_rect = QRectF()

        init_tri = get_tri_colors("thinking")
        self._current_tri = [[float(c) for c in col] for col in init_tri]
        self._target_tri = [list(col) for col in init_tri]
        self._last_tick = time.perf_counter()

        self._tick_timer = QTimer(self)
        self._tick_timer.setTimerType(Qt.PreciseTimer)
        self._tick_timer.setInterval(16)
        self._tick_timer.timeout.connect(self._on_tick)

        self._init_ui()

    def minimumSizeHint(self):
        return QSize(self.CANVAS_W, self.CANVAS_H)

    def sizeHint(self):
        return QSize(self.CANVAS_W, self.CANVAS_H)

    def _init_ui(self):
        self.setWindowTitle("JarvisFastHudPill")
        self.setObjectName("JarvisFastHudPill")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)
        self.setStyleSheet("background: transparent; border: none;")
        self._sync_canvas_position()
        self.hide()

    def _sync_canvas_position(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.x() + (avail.width() - self.CANVAS_W) // 2
            y = avail.top() + 2
        else:
            x, y = 400, 2
        if self.x() != x or self.y() != y:
            self.move(x, y)

    def _apply_win32_flags(self, interactive: bool = False):
        if platform.system() != "Windows":
            return
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return
            if hwnd == self._win32_applied_hwnd and self._win32_interactive == interactive:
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
            base_style = ex_style | _WS_EX_NOACTIVATE | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW
            if interactive:
                new_style = base_style & ~_WS_EX_TRANSPARENT
            else:
                new_style = base_style | _WS_EX_TRANSPARENT

            if new_style != ex_style:
                user32.SetWindowLongW(h_win, _GWL_EXSTYLE, new_style)

            if hwnd != self._win32_applied_hwnd:
                user32.SetWindowDisplayAffinity(h_win, wintypes.DWORD(_WDA_EXCLUDEFROMCAPTURE))

            user32.SetWindowPos(
                h_win,
                wintypes.HWND(_HWND_TOPMOST),
                0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
            )
            self._win32_applied_hwnd = hwnd
            self._win32_interactive = interactive
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_win32_flags(interactive=(self._mode == "reply" and not self._hiding))

    def _map_theme_key(self, state: str) -> str:
        mapping = {
            "thinking": "thinking",
            "gui": "gui",
            "reflex": "gui",
            "workspace": "workspace",
            "search": "search",
            "escalate": "escalate",
            "warning": "warning",
            "aborted": "warning",
            "done": "done",
            "error": "error",
            "reply": "reply",
        }
        return mapping.get(state, "thinking")

    def _pinch_for_state(self, state: str) -> float:
        mapping = {
            "gui": 0.13,
            "reflex": 0.13,
            "search": 0.21,
            "workspace": 0.22,
            "thinking": 0.26,
            "escalate": 0.18,
            "reply": 0.34,
            "done": 0.20,
            "warning": 0.16,
            "aborted": 0.16,
            "error": 0.16,
        }
        return mapping.get(state, 0.25)

    def _compute_pill_width(self, text: str, show_esc: bool) -> float:
        fm = QFontMetrics(self._pill_font)
        esc_w = 40.0 if show_esc else 0.0
        chrome_w = 50.0 + 18.0 + esc_w
        max_text_w = self.MAX_PILL_W - chrome_w
        elided = fm.elidedText(text, Qt.ElideRight, int(max_text_w))
        text_w = min(float(fm.horizontalAdvance(elided)) + 8.0, max_text_w)
        return max(self.MIN_PILL_W, min(self.MAX_PILL_W, chrome_w + text_w))

    def _compute_reply_dimensions(self, display_text: str):
        fm = QFontMetrics(self._body_font)
        lines = display_text.splitlines() or [""]
        longest_line = max((fm.horizontalAdvance(ln) for ln in lines), default=140)
        desired_w = max(self.MIN_CARD_W, min(self.MAX_CARD_W, float(longest_line) + 52.0))
        if len(display_text) > 85:
            desired_w = max(desired_w, 440.0)
        if len(display_text) > 170:
            desired_w = self.MAX_CARD_W

        inner_w = int(desired_w - 40.0)
        bound = fm.boundingRect(QRect(0, 0, max(140, inner_w), 1600), Qt.TextWordWrap, display_text)
        body_h = float(bound.height()) + 8.0
        total_h = 47.0 + 10.0 + body_h + 18.0
        desired_h = max(self.MIN_CARD_H, min(self.MAX_CARD_H, total_h))
        return desired_w, desired_h

    def _ensure_visible_and_running(self, interactive: bool = False):
        self._sync_canvas_position()
        was_hidden = not self.isVisible()
        if was_hidden:
            self._w = self.ORB_W
            self._w_vel = 0.0
            self._h = self.PILL_H
            self._h_vel = 0.0
            self._y_off = -12.0
            self._y_vel = 0.0
            self._alpha = 0.0
            self._expand = 0.0
            self._expand_vel = 0.0
            self.show()
        self._hiding = False
        self._target_alpha = 1.0
        self._target_y_off = 0.0
        self._apply_win32_flags(interactive=interactive)
        if not self._tick_timer.isActive():
            self._last_tick = time.perf_counter()
            self._tick_timer.start()

    def trigger_action_pulse(self, kind: str = "click"):
        if not self.isVisible() or self._hiding or self._mode != "pill":
            return
        k = str(kind or "click").lower()
        if k in ("safety_brake", "error"):
            self._recoil = 1.0
        elif k in ("click", "double_click", "right_click", "hotkey", "press_key", "type"):
            self._recoil = max(self._recoil, 0.85)
        else:
            self._recoil = max(self._recoil, 0.45)

    def _process_reply_update(self, data: dict):
        raw_text = str(data.get("text") or "")
        streaming = bool(data.get("streaming", False))
        mood, clean_copy, display_text = _extract_mood_and_text(raw_text, str(data.get("mood") or ""))

        if streaming and not display_text:
            self.process_fast_update({
                "event": "status",
                "state": "thinking",
                "title": "Fast Brain",
                "detail": "Responding",
            })
            return

        if not display_text:
            self.hide_hud(immediate=False)
            return

        was_reply_final = (self._mode == "reply" and not self._reply_streaming)
        was_inactive = (not self.isVisible()) or self._hiding or (self._state in ("idle", "done", "aborted", "error"))

        self._mode = "reply"
        self._state = "reply"
        self._show_esc = False
        self._reply_mood = mood
        self._reply_raw_text = clean_copy
        self._reply_display_text = display_text
        self._reply_streaming = streaming
        self._target_progress = 0.0
        self._target_pinch = self._pinch_for_state("reply")

        tri = get_tri_colors("reply")
        self._target_tri = [list(col) for col in tri]

        card_w, card_h = self._compute_reply_dimensions(display_text)
        self._target_w = card_w
        self._target_h = card_h
        self._target_expand = 1.0

        if streaming:
            self._auto_hide_total = 0.0
            self._auto_hide_elapsed = 0.0
            self._reply_resolved_sfx = False
            if was_inactive:
                play_ui_sfx("engage")
        else:
            if not was_reply_final:
                self._sweep_pos = 0.0
                if not self._reply_resolved_sfx:
                    play_ui_sfx("resolve")
                    self._reply_resolved_sfx = True
            req_ms = int(data.get("auto_hide_ms") or 0)
            if req_ms > 0:
                self._auto_hide_total = req_ms * 0.001
            else:
                words = len(display_text.split())
                self._auto_hide_total = max(5.5, min(14.0, 3.6 + words * 0.17))
            self._auto_hide_elapsed = 0.0

        self._ensure_visible_and_running(interactive=True)
        self.update()

    def process_fast_update(self, data: dict):
        if not isinstance(data, dict):
            return

        event_type = str(data.get("event") or "status").strip().lower()
        if event_type in ("target", "pulse"):
            self.trigger_action_pulse(str(data.get("kind") or "click"))
            return
        if event_type == "hide":
            self.hide_hud(immediate=bool(data.get("immediate", False)))
            return
        if event_type == "reply":
            self._process_reply_update(data)
            return

        state = str(data.get("state") or "thinking").strip().lower()
        if state in ("hide", "idle"):
            self.hide_hud(immediate=(state == "idle"))
            return

        was_inactive = (not self.isVisible()) or self._hiding or (self._state in ("idle", "done", "aborted", "error"))
        prev_state = self._state

        self._mode = "pill"
        self._state = state
        self._reply_streaming = False
        self._reply_resolved_sfx = False
        self._hovered = False
        self._hover_copy = False
        self._hover_close = False

        title = str(data.get("title") or "").strip()
        detail = str(data.get("detail") or "").strip()
        new_whisper = _format_jarvis_copy(state, title, detail)
        if new_whisper != self._whisper_text:
            if self._whisper_text and self.isVisible() and not self._hiding:
                self._prev_whisper_text = self._whisper_text
                self._text_blend = 0.0
            else:
                self._prev_whisper_text = ""
                self._text_blend = 1.0
            self._whisper_text = new_whisper

        self._show_esc = bool(data.get("show_esc", False))
        self._step = max(0, int(data.get("step") or 0))
        self._total_steps = max(0, int(data.get("total_steps") or 0))

        if state == "done":
            self._target_progress = 1.0 if self._total_steps > 1 else 0.0
            if prev_state != "done":
                self._done_progress = 0.0
                self._sweep_pos = 0.0
                play_ui_sfx("resolve")
        elif state == "error":
            self._target_progress = 0.0
            if prev_state != "error":
                self._error_progress = 0.0
                play_ui_sfx("brake")
        elif state in ("warning", "aborted"):
            self._target_progress = 0.0
            if prev_state != state:
                play_ui_sfx("brake")
        else:
            if self._total_steps > 1 and self._step > 0:
                self._target_progress = min(1.0, float(self._step) / float(self._total_steps))
            else:
                self._target_progress = 0.0
            if was_inactive and state in ("thinking", "gui", "workspace", "reflex", "search", "escalate"):
                play_ui_sfx("engage")

        tri = get_tri_colors(self._map_theme_key(state))
        self._target_tri = [list(col) for col in tri]
        self._target_pinch = self._pinch_for_state(state)

        self._target_w = self._compute_pill_width(self._whisper_text, self._show_esc)
        self._target_h = self.PILL_H
        self._target_expand = 0.0

        auto_hide_ms = int(data.get("auto_hide_ms") or 0)
        if auto_hide_ms > 0:
            self._auto_hide_total = auto_hide_ms * 0.001
            self._auto_hide_elapsed = 0.0
        elif state == "done":
            self._auto_hide_total = 1.15
            self._auto_hide_elapsed = 0.0
        elif state == "aborted":
            self._auto_hide_total = 1.10
            self._auto_hide_elapsed = 0.0
        elif state == "error":
            self._auto_hide_total = 1.75
            self._auto_hide_elapsed = 0.0
        elif state == "warning":
            self._auto_hide_total = 4.20
            self._auto_hide_elapsed = 0.0
        else:
            self._auto_hide_total = 0.0
            self._auto_hide_elapsed = 0.0

        self._ensure_visible_and_running(interactive=False)
        self.update()

    def hide_hud(self, immediate: bool = False):
        self._auto_hide_total = 0.0
        self._auto_hide_elapsed = 0.0
        self._hovered = False
        self._hover_copy = False
        self._hover_close = False

        if not self.isVisible():
            self._finish_hide()
            return

        if immediate:
            self._finish_hide()
            return

        self._hiding = True
        self._apply_win32_flags(interactive=False)
        self._target_alpha = 0.0
        self._target_w = self.ORB_W
        self._target_h = self.PILL_H
        self._target_y_off = -10.0
        self._target_expand = 0.0
        if not self._tick_timer.isActive():
            self._last_tick = time.perf_counter()
            self._tick_timer.start()

    def _finish_hide(self):
        self.hide()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self._hiding = False
        self._mode = "pill"
        self._state = "idle"
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._w = self.ORB_W
        self._w_vel = 0.0
        self._h = self.PILL_H
        self._h_vel = 0.0
        self._expand = 0.0
        self._expand_vel = 0.0
        self._show_esc = False
        self._step = 0
        self._total_steps = 0
        self._progress = 0.0
        self._target_progress = 0.0
        self._whisper_text = ""
        self._prev_whisper_text = ""
        self._text_blend = 1.0
        self._reply_raw_text = ""
        self._reply_display_text = ""
        self._reply_mood = ""
        self._reply_streaming = False
        self._reply_resolved_sfx = False
        self._sweep_pos = -1.0
        self._recoil = 0.0
        self._auto_hide_total = 0.0
        self._auto_hide_elapsed = 0.0
        self._win32_interactive = None

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.04, max(0.001, now - self._last_tick))
        self._last_tick = now

        self._phase = (self._phase + dt * 2.2) % (math.pi * 40.0)
        beam_speed = 0.92 if self._state in ("gui", "search", "escalate") else 0.52
        self._beam_phase = (self._beam_phase + dt * beam_speed) % 1.0

        if self._state in ("gui", "reflex"):
            target_rot = math.pi * 0.25
            self._spark_rot += (target_rot - self._spark_rot) * min(1.0, dt * 14.0)
        elif self._state == "escalate":
            self._spark_rot = (self._spark_rot + dt * 3.8) % (math.pi * 2.0)
        elif self._state == "search":
            self._spark_rot = math.sin(self._phase * 1.1) * 0.22
        elif self._state == "reply":
            self._spark_rot = math.sin(self._phase * 0.55) * 0.08
        else:
            self._spark_rot = math.sin(self._phase * 0.85) * 0.14

        self._spark_pinch += (self._target_pinch - self._spark_pinch) * min(1.0, dt * 12.0)

        if self._recoil > 0.005:
            self._recoil = max(0.0, self._recoil - dt * 5.2)
        else:
            self._recoil = 0.0

        if self._state == "done" and self._done_progress < 1.0:
            self._done_progress = min(1.0, self._done_progress + dt * 4.6)
        if self._state == "error" and self._error_progress < 1.0:
            self._error_progress = min(1.0, self._error_progress + dt * 5.0)

        if 0.0 <= self._sweep_pos < 1.0:
            self._sweep_pos += dt * 1.85
            if self._sweep_pos >= 1.0:
                self._sweep_pos = -1.0

        if self._text_blend < 1.0:
            self._text_blend = min(1.0, self._text_blend + dt * 7.8)
            if self._text_blend >= 1.0:
                self._prev_whisper_text = ""

        color_rate = min(1.0, dt * 10.5)
        for idx in range(3):
            for c_i in range(3):
                diff = self._target_tri[idx][c_i] - self._current_tri[idx][c_i]
                if abs(diff) < 0.4:
                    self._current_tri[idx][c_i] = float(self._target_tri[idx][c_i])
                else:
                    self._current_tri[idx][c_i] += diff * color_rate

        self._progress += (self._target_progress - self._progress) * min(1.0, dt * 11.0)

        stiff = 290.0 if not self._hiding else 340.0
        damp = 26.0 if not self._hiding else 30.0
        self._w, self._w_vel = _spring_step(self._w, self._w_vel, self._target_w, stiff, damp, dt)
        self._h, self._h_vel = _spring_step(self._h, self._h_vel, self._target_h, stiff, damp, dt)
        self._y_off, self._y_vel = _spring_step(self._y_off, self._y_vel, self._target_y_off, 320.0, 28.0, dt)
        self._expand, self._expand_vel = _spring_step(self._expand, self._expand_vel, self._target_expand, 260.0, 25.0, dt)

        alpha_rate = dt * (8.5 if self._hiding else 9.5)
        if self._alpha < self._target_alpha:
            self._alpha = min(self._target_alpha, self._alpha + alpha_rate)
        elif self._alpha > self._target_alpha:
            self._alpha = max(self._target_alpha, self._alpha - alpha_rate)

        if self._auto_hide_total > 0.0 and not self._hiding:
            if not (self._mode == "reply" and self._hovered):
                self._auto_hide_elapsed += dt
                if self._auto_hide_elapsed >= self._auto_hide_total:
                    self.hide_hud(immediate=False)

        if self._hiding and self._alpha <= 0.012:
            self._finish_hide()
            return

        self.update()

    def mouseMoveEvent(self, event):
        if self._mode != "reply" or self._hiding:
            return
        pos = QPointF(event.pos())
        inside = self._card_rect.contains(pos)
        self._hovered = inside
        hc = self._copy_rect.contains(pos)
        hx = self._close_rect.contains(pos)
        if hc != self._hover_copy or hx != self._hover_close:
            self._hover_copy = hc
            self._hover_close = hx
            self.setCursor(Qt.PointingHandCursor if (hc or hx) else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        self._hovered = False
        self._hover_copy = False
        self._hover_close = False
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self._mode != "reply" or self._hiding:
            return
        if event.button() == Qt.LeftButton:
            pos = QPointF(event.pos())
            if self._copy_rect.contains(pos):
                if self._reply_raw_text:
                    QApplication.clipboard().setText(self._reply_raw_text)
                    self._copied_until = time.perf_counter() + 1.45
                    play_ui_sfx("tap")
                    self.update()
                event.accept()
                return
            if self._close_rect.contains(pos):
                self.hide_hud(immediate=False)
                event.accept()
                return

    def _paint_optical_spark(self, painter: QPainter, cx: float, cy: float, c0, c1, c2):
        painter.save()
        painter.translate(cx, cy)
        painter.scale(1.16, 1.16)

        st = self._state
        q0 = QColor(c0[0], c0[1], c0[2])
        q1 = QColor(c1[0], c1[1], c1[2])
        q2 = QColor(c2[0], c2[1], c2[2])

        if st == "done":
            p = self._done_progress
            ease = 1.0 - ((1.0 - p) ** 3)
            if p < 0.85:
                rip_p = p / 0.85
                rip_r = 6.0 + rip_p * 6.5
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(145 * (1.0 - rip_p))), 1.1))
                painter.drawEllipse(QPointF(0.0, 0.0), rip_r, rip_r)

            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(26 * ease)))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(215 * ease)), 1.3))
            painter.drawEllipse(QPointF(0.0, 0.0), 7.4, 7.4)

            p1 = QPointF(-3.2, 0.3)
            p2 = QPointF(-0.9, 2.7)
            p3 = QPointF(3.6, -2.4)
            check = QPainterPath()
            check.moveTo(p1)
            if ease <= 0.42:
                seg = ease / 0.42
                check.lineTo(p1.x() + (p2.x() - p1.x()) * seg, p1.y() + (p2.y() - p1.y()) * seg)
            else:
                check.lineTo(p2)
                seg = (ease - 0.42) / 0.58
                check.lineTo(p2.x() + (p3.x() - p2.x()) * seg, p2.y() + (p3.y() - p2.y()) * seg)
            painter.setPen(QPen(QColor(248, 250, 252, 246), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(check)
            painter.restore()
            return

        if st == "error":
            p = self._error_progress
            ease = 1.0 - ((1.0 - p) ** 3)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], 24))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 225), 1.35))
            painter.drawEllipse(QPointF(0.0, 0.0), 7.4, 7.4)
            arm = 2.8 * ease
            painter.setPen(QPen(QColor(248, 250, 252, 240), 1.5, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(-arm, -arm), QPointF(arm, arm))
            painter.drawLine(QPointF(arm, -arm), QPointF(-arm, arm))
            painter.restore()
            return

        if st in ("warning", "aborted"):
            pulse = 0.68 + 0.32 * math.sin(self._phase * 2.8)
            diamond = QPainterPath()
            d = 7.8
            diamond.moveTo(0.0, -d)
            diamond.lineTo(d, 0.0)
            diamond.lineTo(0.0, d)
            diamond.lineTo(-d, 0.0)
            diamond.closeSubpath()
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(34 * pulse)))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(235 * pulse)), 1.35, Qt.SolidLine, Qt.RoundJoin))
            painter.drawPath(diamond)
            painter.setPen(QPen(QColor(248, 250, 252, 242), 1.55, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(0.0, -3.0), QPointF(0.0, 0.5))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(248, 250, 252, 242))
            painter.drawEllipse(QPointF(0.0, 3.0), 1.0, 1.0)
            painter.restore()
            return

        outer_r = 9.2
        arc_rect = QRectF(-outer_r, -outer_r, outer_r * 2.0, outer_r * 2.0)

        if st in ("gui", "reflex"):
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 68), 0.9))
            painter.drawEllipse(QPointF(0.0, 0.0), 8.2, 8.2)
            inset = self._recoil * 1.6
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 225), 1.3, Qt.SolidLine, Qt.RoundCap))
            for ang_deg in (0.0, 90.0, 180.0, 270.0):
                ang = math.radians(ang_deg)
                r_in = 6.2 - inset
                r_out = 9.5 - inset * 0.5
                painter.drawLine(
                    QPointF(math.cos(ang) * r_in, math.sin(ang) * r_in),
                    QPointF(math.cos(ang) * r_out, math.sin(ang) * r_out),
                )
        elif st == "search":
            deg = -math.degrees(self._phase * 2.1)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 24), 0.9))
            painter.drawEllipse(arc_rect)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 230), 1.35, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(deg * 16), int(125 * 16))
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], 140), 1.05, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int((deg + 190.0) * 16), int(55 * 16))
        elif st == "escalate":
            deg_a = -math.degrees(self._phase * 2.9)
            deg_b = math.degrees(self._phase * 2.3)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 235), 1.35, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(deg_a * 16), int(105 * 16))
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], 215), 1.2, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(deg_b * 16), int(95 * 16))
        elif st == "reply":
            breathe = 0.5 + 0.5 * math.sin(self._phase * 1.1)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(48 + 42 * breathe)), 1.0))
            painter.drawEllipse(QPointF(0.0, 0.0), 8.6, 8.6)
        else:
            deg = -math.degrees(self._phase * 1.45)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 22), 0.9))
            painter.drawEllipse(arc_rect)
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], 210), 1.25, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int(deg * 16), int(92 * 16))
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], 160), 1.1, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(arc_rect, int((deg + 180.0) * 16), int(68 * 16))

        breathe_s = 1.0 + 0.065 * math.sin(self._phase * 1.9) + self._recoil * 0.16
        spark_r = (6.6 if st in ("gui", "reflex") else 7.2) * breathe_s
        spark_path = _build_spark_path(spark_r, self._spark_pinch)

        painter.save()
        painter.rotate(math.degrees(self._spark_rot))

        star_grad = QLinearGradient(QPointF(-spark_r, -spark_r), QPointF(spark_r, spark_r))
        star_grad.setColorAt(0.0, QColor(255, 255, 255, 245))
        star_grad.setColorAt(0.32, q0)
        star_grad.setColorAt(0.70, q1)
        star_grad.setColorAt(1.0, q2)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 0.55))
        painter.setBrush(star_grad)
        painter.drawPath(spark_path)

        painter.setClipPath(spark_path)
        sheen_x = -spark_r * 2.2 + self._beam_phase * (spark_r * 4.4)
        sheen = QLinearGradient(QPointF(sheen_x - 3.5, -spark_r), QPointF(sheen_x + 3.5, spark_r))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 130))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(sheen)
        painter.drawRect(QRectF(-spark_r, -spark_r, spark_r * 2.0, spark_r * 2.0))
        painter.restore()

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawEllipse(QPointF(0.0, 0.0), 1.35, 1.35)
        painter.restore()

    def _paint_compact_contents(self, painter: QPainter, rect: QRectF, c0, content_alpha: float):
        if content_alpha <= 0.02 or rect.width() < 80.0:
            return

        text_left = rect.left() + 50.0
        esc_space = 58.0 if self._show_esc else 18.0
        text_right = rect.right() - esc_space
        text_w = max(20.0, text_right - text_left)
        text_rect = QRectF(text_left, rect.top(), text_w, rect.height())

        painter.save()
        painter.setClipRect(text_rect)
        painter.setFont(self._pill_font)
        fm = QFontMetrics(self._pill_font)

        blend = self._text_blend
        ease = 1.0 - ((1.0 - blend) ** 3)

        if self._prev_whisper_text and blend < 1.0:
            old_elided = fm.elidedText(self._prev_whisper_text, Qt.ElideRight, int(text_w))
            old_alpha = int(238 * (1.0 - ease) * content_alpha)
            old_rect = text_rect.translated(0.0, -7.5 * ease)
            painter.setPen(QColor(240, 245, 255, old_alpha))
            painter.drawText(old_rect, Qt.AlignLeft | Qt.AlignVCenter, old_elided)

        cur_elided = fm.elidedText(self._whisper_text, Qt.ElideRight, int(text_w))
        cur_alpha = int(242 * ease * content_alpha)
        cur_rect = text_rect.translated(0.0, 7.5 * (1.0 - ease))
        painter.setPen(QColor(245, 248, 255, cur_alpha))
        painter.drawText(cur_rect, Qt.AlignLeft | Qt.AlignVCenter, cur_elided)
        painter.restore()

        if self._show_esc and rect.width() >= 144.0:
            esc_w = 34.0
            esc_h = 20.0
            esc_rect = QRectF(
                rect.right() - esc_w - 13.0,
                rect.center().y() - esc_h * 0.5,
                esc_w,
                esc_h,
            )
            painter.setBrush(QColor(255, 255, 255, int(13 * content_alpha)))
            painter.setPen(QPen(QColor(255, 255, 255, int(34 * content_alpha)), 0.85))
            painter.drawRoundedRect(esc_rect, 5.0, 5.0)
            painter.setFont(self._esc_font)
            painter.setPen(QColor(203, 213, 225, int(175 * content_alpha)))
            painter.drawText(esc_rect, Qt.AlignCenter, "ESC")

    def _paint_reply_contents(self, painter: QPainter, rect: QRectF, c0, c2, expand_alpha: float):
        if expand_alpha <= 0.02:
            return

        now = time.perf_counter()
        copied_active = now < self._copied_until
        header_y = rect.top() + 24.0

        painter.setFont(self._header_font)
        painter.setPen(QColor(244, 248, 255, int(238 * expand_alpha)))
        brand_rect = QRectF(rect.left() + 50.0, rect.top() + 10.0, 68.0, 28.0)
        painter.drawText(brand_rect, Qt.AlignLeft | Qt.AlignVCenter, "Jarvis")

        badge_x = rect.left() + 104.0
        if self._reply_streaming:
            pulse = 0.5 + 0.5 * math.sin(self._phase * 2.8)
            pill_rect = QRectF(badge_x, header_y - 10.0, 48.0, 20.0)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(26 * expand_alpha)))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(82 * expand_alpha)), 0.85))
            painter.drawRoundedRect(pill_rect, 10.0, 10.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c0[0], c0[1], c0[2], int((150 + 100 * pulse) * expand_alpha)))
            painter.drawEllipse(QPointF(pill_rect.left() + 10.0, pill_rect.center().y()), 2.4, 2.4)
            painter.setFont(self._mood_font)
            painter.setPen(QColor(226, 238, 255, int(225 * expand_alpha)))
            painter.drawText(pill_rect.adjusted(15.0, 0.0, -4.0, 0.0), Qt.AlignLeft | Qt.AlignVCenter, "Live")
        elif self._reply_mood:
            fm_m = QFontMetrics(self._mood_font)
            mw = min(98.0, float(fm_m.horizontalAdvance(self._reply_mood)) + 18.0)
            pill_rect = QRectF(badge_x, header_y - 10.0, mw, 20.0)
            painter.setBrush(QColor(c2[0], c2[1], c2[2], int(24 * expand_alpha)))
            painter.setPen(QPen(QColor(c2[0], c2[1], c2[2], int(72 * expand_alpha)), 0.85))
            painter.drawRoundedRect(pill_rect, 10.0, 10.0)
            painter.setFont(self._mood_font)
            painter.setPen(QColor(224, 232, 248, int(218 * expand_alpha)))
            painter.drawText(pill_rect, Qt.AlignCenter, self._reply_mood)

        close_size = 24.0
        self._close_rect = QRectF(rect.right() - close_size - 13.0, header_y - close_size * 0.5, close_size, close_size)
        copy_w = 56.0 if copied_active else 48.0
        self._copy_rect = QRectF(self._close_rect.left() - copy_w - 7.0, header_y - 12.0, copy_w, 24.0)

        if copied_active:
            painter.setBrush(QColor(16, 185, 129, int(44 * expand_alpha)))
            painter.setPen(QPen(QColor(52, 211, 153, int(145 * expand_alpha)), 0.9))
            copy_text_col = QColor(134, 249, 184, int(245 * expand_alpha))
            copy_label = "Copied"
        else:
            hv = 1.0 if self._hover_copy else 0.0
            painter.setBrush(QColor(255, 255, 255, int((11 + 16 * hv) * expand_alpha)))
            painter.setPen(QPen(QColor(255, 255, 255, int((26 + 38 * hv) * expand_alpha)), 0.85))
            copy_text_col = QColor(226, 234, 248, int((185 + 65 * hv) * expand_alpha))
            copy_label = "Copy"
        painter.drawRoundedRect(self._copy_rect, 7.0, 7.0)
        painter.setFont(self._btn_font)
        painter.setPen(copy_text_col)
        painter.drawText(self._copy_rect, Qt.AlignCenter, copy_label)

        hx = 1.0 if self._hover_close else 0.0
        if hx > 0.0:
            painter.setBrush(QColor(244, 63, 94, int(185 * expand_alpha)))
            painter.setPen(QPen(QColor(255, 135, 155, int(200 * expand_alpha)), 0.85))
        else:
            painter.setBrush(QColor(255, 255, 255, int(11 * expand_alpha)))
            painter.setPen(QPen(QColor(255, 255, 255, int(24 * expand_alpha)), 0.85))
        painter.drawRoundedRect(self._close_rect, 11.0, 11.0)
        cx = self._close_rect.center().x()
        cy = self._close_rect.center().y()
        d = 3.2
        painter.setPen(QPen(QColor(248, 250, 252, int((185 + 65 * hx) * expand_alpha)), 1.35, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
        painter.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))

        div_y = rect.top() + 47.0
        div_grad = QLinearGradient(QPointF(rect.left() + 16.0, div_y), QPointF(rect.right() - 16.0, div_y))
        div_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        div_grad.setColorAt(0.14, QColor(c0[0], c0[1], c0[2], int(52 * expand_alpha)))
        div_grad.setColorAt(0.55, QColor(255, 255, 255, int(24 * expand_alpha)))
        div_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(div_grad)
        painter.drawRect(QRectF(rect.left() + 16.0, div_y, max(0.0, rect.width() - 32.0), 1.0))

        body_rect = QRectF(
            rect.left() + 20.0,
            div_y + 10.0,
            max(40.0, rect.width() - 40.0),
            max(20.0, rect.bottom() - (div_y + 20.0)),
        )
        painter.save()
        painter.setClipRect(body_rect)
        painter.setFont(self._body_font)
        painter.setPen(QColor(238, 243, 252, int(240 * expand_alpha)))
        display_out = self._reply_display_text
        if self._reply_streaming:
            display_out = display_out + " ▍"
        painter.drawText(body_rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, display_out)
        painter.restore()

    def paintEvent(self, event):
        if self._alpha <= 0.008:
            return

        w_cur = max(self.ORB_W, self._w)
        h_cur = max(self.PILL_H, self._h)
        cx = float(self.CANVAS_W) * 0.5
        rect = QRectF(cx - w_cur * 0.5, self.TOP_ANCHOR_Y + self._y_off, w_cur, h_cur)
        self._card_rect = rect

        expand_clamped = max(0.0, min(1.0, self._expand))
        radius = (self.PILL_H * 0.5) * (1.0 - expand_clamped) + 20.0 * expand_clamped
        radius = min(radius, h_cur * 0.5, w_cur * 0.5)

        c0 = [max(0, min(255, int(round(c)))) for c in self._current_tri[0]]
        c1 = [max(0, min(255, int(round(c)))) for c in self._current_tri[1]]
        c2 = [max(0, min(255, int(round(c)))) for c in self._current_tri[2]]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setOpacity(max(0.0, min(1.0, self._alpha)))
        painter.setPen(Qt.NoPen)

        for dl, dt, dr, db, alpha in (
            (-7.0, -1.0, 7.0, 12.0, 8),
            (-4.5, 0.5, 4.5, 8.0, 16),
            (-2.0, 1.0, 2.0, 4.5, 26),
            (-0.6, 1.0, 0.6, 2.2, 36),
        ):
            sr = rect.adjusted(dl, dt, dr, db)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(sr, radius + 2.0, radius + 2.0)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, QColor(18, 21, 29, 246))
        bg.setColorAt(0.28, QColor(11, 13, 19, 250))
        bg.setColorAt(1.0, QColor(8, 10, 15, 252))
        painter.setBrush(bg)
        painter.drawRect(rect)

        spark_cx = rect.left() + 25.0
        spark_cy = rect.top() + 24.0 if expand_clamped > 0.15 else rect.center().y()

        glow_r = 86.0 + 38.0 * expand_clamped
        left_wash = QRadialGradient(QPointF(spark_cx, spark_cy), glow_r)
        left_wash.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 38))
        left_wash.setColorAt(0.42, QColor(c1[0], c1[1], c1[2], 14))
        left_wash.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(left_wash)
        painter.drawRect(rect)

        top_glint = QLinearGradient(
            QPointF(rect.left() + 14.0, rect.top() + 0.6),
            QPointF(rect.right() - 14.0, rect.top() + 0.6),
        )
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_glint.setColorAt(0.25, QColor(c0[0], c0[1], c0[2], 58))
        top_glint.setColorAt(0.55, QColor(255, 255, 255, 42))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 14.0, rect.top() + 0.5, max(0.0, rect.width() - 28.0), 0.9))

        is_kinetic_active = (
            self._state in ("thinking", "gui", "reflex", "workspace", "search", "escalate")
            or (self._mode == "reply" and self._reply_streaming)
        )
        if is_kinetic_active and rect.width() > 64.0:
            beam_w = max(54.0, rect.width() * 0.34)
            bx = rect.left() - beam_w + self._beam_phase * (rect.width() + beam_w * 2.0)
            beam = QLinearGradient(QPointF(bx, rect.top()), QPointF(bx + beam_w, rect.top()))
            beam.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            beam.setColorAt(0.42, QColor(c0[0], c0[1], c0[2], 165))
            beam.setColorAt(0.55, QColor(255, 255, 255, 210))
            beam.setColorAt(0.72, QColor(c2[0], c2[1], c2[2], 130))
            beam.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(beam)
            painter.drawRect(QRectF(rect.left() + 10.0, rect.top() + 0.6, max(0.0, rect.width() - 20.0), 1.5))

        if 0.0 <= self._sweep_pos < 1.0:
            sw = self._sweep_pos
            env = math.sin(sw * math.pi)
            band_w = max(84.0, rect.width() * 0.38)
            sx = rect.left() - band_w + sw * (rect.width() + band_w * 2.0)
            sweep_g = QLinearGradient(QPointF(sx, rect.top()), QPointF(sx + band_w, rect.bottom()))
            sweep_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            sweep_g.setColorAt(0.5, QColor(255, 255, 255, int(44 * env)))
            sweep_g.setColorAt(0.62, QColor(c0[0], c0[1], c0[2], int(56 * env)))
            sweep_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(sweep_g)
            painter.drawRect(rect)

        if self._mode == "pill" and self._progress > 0.01:
            bar_w = (rect.width() - 24.0) * min(1.0, self._progress)
            bar_rect = QRectF(rect.left() + 12.0, rect.bottom() - 2.0, max(0.0, bar_w), 1.6)
            bar_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
            bar_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 125))
            bar_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 235))
            painter.setBrush(bar_grad)
            painter.drawRoundedRect(bar_rect, 0.8, 0.8)

        if self._mode == "reply" and not self._reply_streaming and self._auto_hide_total > 0.0:
            rem = max(0.0, 1.0 - (self._auto_hide_elapsed / self._auto_hide_total))
            if rem > 0.01:
                full_w = max(0.0, rect.width() - 40.0)
                cur_w = full_w * rem
                bar_rect = QRectF(rect.center().x() - cur_w * 0.5, rect.bottom() - 2.6, cur_w, 1.6)
                bar_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
                bar_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 90))
                bar_grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 195))
                bar_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 115))
                painter.setBrush(bar_grad)
                painter.drawRoundedRect(bar_rect, 0.8, 0.8)

        self._paint_optical_spark(painter, spark_cx, spark_cy, c0, c1, c2)

        unfurl_ratio = max(0.0, min(1.0, (rect.width() - 72.0) / 56.0))
        if expand_clamped < 0.85:
            compact_a = unfurl_ratio * max(0.0, 1.0 - expand_clamped * 1.45)
            self._paint_compact_contents(painter, rect, c0, compact_a)
        if expand_clamped > 0.12:
            reply_a = max(0.0, min(1.0, (expand_clamped - 0.12) / 0.68))
            self._paint_reply_contents(painter, rect, c0, c2, reply_a)

        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        inner_bevel = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        inner_bevel.setColorAt(0.0, QColor(255, 255, 255, 20))
        inner_bevel.setColorAt(0.35, QColor(255, 255, 255, 4))
        inner_bevel.setColorAt(1.0, QColor(0, 0, 0, 28))
        painter.setPen(QPen(inner_bevel, 0.75))
        painter.drawRoundedRect(rect.adjusted(1.4, 1.4, -1.4, -1.4), max(1.0, radius - 1.4), max(1.0, radius - 1.4))
        painter.end()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        self._finish_hide()
