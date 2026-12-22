import ctypes
import math
import platform
import re
from ctypes import wintypes

from PyQt5.QtCore import (
    Qt, QTimer, QRect, QRectF, QPointF, QPropertyAnimation,
    QParallelAnimationGroup, QEasingCurve, pyqtProperty, QSize
)
from PyQt5.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QApplication, QSizePolicy
)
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

_EMOTION_PREFIX_RE = re.compile(r"^\s*\[[^\]]{1,24}\]\s*")


class _CoreAperture(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._rgb = (245, 166, 35)
        self._phase = 0.0
        self._state = "thinking"

    def set_visual(self, rgb, phase: float, state: str):
        self._rgb = tuple(max(0, min(255, int(round(c)))) for c in rgb)
        self._phase = float(phase)
        self._state = str(state or "thinking")
        self.update()

    def paintEvent(self, event):
        r, g, b = self._rgb
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        center = QPointF(cx, cy)
        st = self._state

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        if st == "done":
            outer_rect = QRectF(cx - 6.5, cy - 6.5, 13.0, 13.0)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(r, g, b, 215), 1.35))
            painter.drawEllipse(outer_rect)

            check = QPainterPath()
            check.moveTo(cx - 3.0, cy + 0.2)
            check.lineTo(cx - 0.8, cy + 2.4)
            check.lineTo(cx + 3.4, cy - 2.3)
            painter.setPen(QPen(QColor(248, 250, 252, 240), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(check)
            painter.end()
            return

        if st in ("warning", "aborted"):
            pulse = 0.62 + 0.38 * math.sin(self._phase * 2.8)
            a = int(235 * pulse)
            outer_rect = QRectF(cx - 6.8, cy - 6.8, 13.6, 13.6)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(r, g, b, a), 1.5, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(outer_rect, int(45 * 16), int(90 * 16))
            painter.drawArc(outer_rect, int(225 * 16), int(90 * 16))

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(r, g, b, a))
            painter.drawEllipse(center, 2.2, 2.2)
            painter.end()
            return

        if st == "error":
            outer_rect = QRectF(cx - 6.5, cy - 6.5, 13.0, 13.0)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(r, g, b, 230), 1.4))
            painter.drawEllipse(outer_rect)
            painter.setPen(QPen(QColor(248, 250, 252, 235), 1.35, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(cx - 2.6, cy - 2.6), QPointF(cx + 2.6, cy + 2.6))
            painter.drawLine(QPointF(cx + 2.6, cy - 2.6), QPointF(cx - 2.6, cy + 2.6))
            painter.end()
            return

        if st in ("gui", "workspace", "reflex"):
            outer_rect = QRectF(cx - 6.8, cy - 6.8, 13.6, 13.6)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(r, g, b, 110), 1.0))
            painter.drawEllipse(outer_rect)

            deg_base = math.degrees(self._phase * 0.9)
            painter.setPen(QPen(QColor(r, g, b, 235), 1.45, Qt.SolidLine, Qt.RoundCap))
            for offset in (0.0, 90.0, 180.0, 270.0):
                ang = math.radians(deg_base + offset)
                p_in = QPointF(cx + math.cos(ang) * 4.5, cy + math.sin(ang) * 4.5)
                p_out = QPointF(cx + math.cos(ang) * 7.6, cy + math.sin(ang) * 7.6)
                painter.drawLine(p_in, p_out)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(248, 250, 252, 240))
            painter.drawEllipse(center, 2.0, 2.0)
            painter.end()
            return

        outer_rect = QRectF(cx - 7.0, cy - 7.0, 14.0, 14.0)
        inner_rect = QRectF(cx - 4.4, cy - 4.4, 8.8, 8.8)
        deg_cw = -math.degrees(self._phase * 1.45)
        deg_ccw = math.degrees(self._phase * 1.95)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawEllipse(outer_rect)

        painter.setPen(QPen(QColor(r, g, b, 230), 1.35, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(outer_rect, int(deg_cw * 16), int(105 * 16))
        painter.drawArc(outer_rect, int((deg_cw + 180.0) * 16), int(65 * 16))

        painter.setPen(QPen(QColor(248, 250, 252, 165), 1.05, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(inner_rect, int(deg_ccw * 16), int(125 * 16))

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(r, g, b, 235))
        painter.drawEllipse(center, 1.7, 1.7)
        painter.end()


def _format_jarvis_copy(state: str, title: str, detail: str) -> str:
    raw = _EMOTION_PREFIX_RE.sub("", (detail or "").strip()).strip()
    if state == "done":
        if raw:
            first_line = raw.splitlines()[0].strip()
            return first_line[:68]
        return "Done"
    if state == "aborted":
        return "Halted"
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


class FastHudPill(QWidget):
    PAD_X = 14
    PAD_TOP = 8
    PAD_BOTTOM = 12
    PILL_HEIGHT = 36
    MIN_PILL_W = 148
    MAX_PILL_W = 460

    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._cleaned = False

        install_substitutions()
        self.font_ui = get_ui_font()
        self.font_code = get_code_font()

        self._state = "idle"
        self._whisper_text = ""
        self._show_esc = False
        self._step = 0
        self._total_steps = 0
        self._progress = 0.0
        self._target_progress = 0.0
        self._phase = 0.0

        init_tri = get_tri_colors("gui")
        self._current_tri = [[float(c) for c in col] for col in init_tri]
        self._target_tri = [list(col) for col in init_tri]
        self._target_geom = None

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(33)
        self._tick_timer.timeout.connect(self._on_tick)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(lambda: self.hide_hud(immediate=False))

        self._resize_anim = QPropertyAnimation(self, b"anim_geometry")
        self._resize_anim.setDuration(155)
        self._resize_anim.setEasingCurve(QEasingCurve.OutExpo)

        self._show_group = QParallelAnimationGroup(self)
        self._fade_in = QPropertyAnimation(self, b"windowOpacity")
        self._fade_in.setDuration(150)
        self._fade_in.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_in = QPropertyAnimation(self, b"anim_geometry")
        self._slide_in.setDuration(175)
        self._slide_in.setEasingCurve(QEasingCurve.OutExpo)
        self._show_group.addAnimation(self._fade_in)
        self._show_group.addAnimation(self._slide_in)

        self._hide_group = QParallelAnimationGroup(self)
        self._fade_out = QPropertyAnimation(self, b"windowOpacity")
        self._fade_out.setDuration(135)
        self._fade_out.setEasingCurve(QEasingCurve.InCubic)
        self._slide_out = QPropertyAnimation(self, b"anim_geometry")
        self._slide_out.setDuration(145)
        self._slide_out.setEasingCurve(QEasingCurve.InCubic)
        self._hide_group.addAnimation(self._fade_out)
        self._hide_group.addAnimation(self._slide_out)
        self._hide_group.finished.connect(self._on_hide_finished)

        self._init_ui()

    @pyqtProperty(QRect)
    def anim_geometry(self):
        return self.geometry()

    @anim_geometry.setter
    def anim_geometry(self, rect):
        self.setGeometry(rect)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def _init_ui(self):
        self.setWindowTitle("JarvisFastHudPill")
        self.setObjectName("JarvisFastHudPill")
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

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            self.PAD_X + 12,
            self.PAD_TOP + 4,
            self.PAD_X + 12,
            self.PAD_BOTTOM + 5,
        )
        layout.setSpacing(9)

        self.aperture = _CoreAperture(self)
        layout.addWidget(self.aperture, 0, Qt.AlignVCenter)

        self.whisper_label = QLabel("", self)
        whisper_font = QFont(self.font_ui, 9, QFont.Medium)
        whisper_font.setLetterSpacing(QFont.PercentageSpacing, 101)
        self.whisper_label.setFont(whisper_font)
        self.whisper_label.setStyleSheet("color: rgba(244, 247, 255, 0.94); background: transparent; border: none;")
        self.whisper_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(self.whisper_label, 1, Qt.AlignVCenter)

        self.esc_label = QLabel("ESC", self)
        esc_font = QFont(self.font_code, 7, QFont.Bold)
        self.esc_label.setFont(esc_font)
        self.esc_label.setStyleSheet("""
            QLabel {
                color: rgba(203, 213, 225, 0.62);
                background-color: rgba(255, 255, 255, 0.045);
                border: 1px solid rgba(255, 255, 255, 0.11);
                border-radius: 4px;
                padding: 1px 5px;
            }
        """)
        self.esc_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.esc_label.hide()
        layout.addWidget(self.esc_label, 0, Qt.AlignVCenter)

        self.setWindowOpacity(0.0)
        self.hide()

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

    def _map_theme_key(self, state: str) -> str:
        mapping = {
            "thinking": "gui",
            "gui": "gui",
            "workspace": "gui",
            "reflex": "gui",
            "search": "agentic_gui",
            "warning": "warning",
            "aborted": "warning",
            "done": "done",
            "error": "error",
            "escalate": "agentic_gui",
        }
        return mapping.get(state, "gui")

    def _compute_target_geometry(self) -> QRect:
        fm = QFontMetrics(self.whisper_label.font())
        esc_w = 34 if self._show_esc else 0
        chrome_w = 24 + 20 + 9 + esc_w + (9 if self._show_esc else 0)
        max_text_w = max(84, self.MAX_PILL_W - chrome_w)
        elided = fm.elidedText(self._whisper_text, Qt.ElideRight, max_text_w)
        self.whisper_label.setText(elided)
        text_w = min(fm.horizontalAdvance(elided) + 8, max_text_w)

        pill_w = max(self.MIN_PILL_W, min(self.MAX_PILL_W, chrome_w + text_w))
        total_w = int(pill_w + self.PAD_X * 2)
        total_h = int(self.PILL_HEIGHT + self.PAD_TOP + self.PAD_BOTTOM)

        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.x() + (avail.width() - total_w) // 2
            y = avail.bottom() - total_h - 12
        else:
            x, y = 400, 720

        return QRect(x, y, total_w, total_h)

    def _show_or_morph(self):
        if self._hide_group.state() == QPropertyAnimation.Running:
            self._hide_group.stop()

        new_geom = self._compute_target_geometry()

        if not self._tick_timer.isActive():
            self._tick_timer.start()

        if not self.isVisible() or self.windowOpacity() < 0.99:
            if self._resize_anim.state() == QPropertyAnimation.Running:
                self._resize_anim.stop()
            if self._show_group.state() == QPropertyAnimation.Running:
                self._target_geom = new_geom
                self._slide_in.setEndValue(new_geom)
                return

            self._target_geom = new_geom
            if not self.isVisible():
                start_geom = QRect(new_geom.x(), new_geom.y() + 10, new_geom.width(), new_geom.height())
                self.setGeometry(start_geom)
                self.setWindowOpacity(0.0)
            else:
                start_geom = self.geometry()

            self.show()
            self._apply_win32_flags()

            self._fade_in.setStartValue(self.windowOpacity())
            self._fade_in.setEndValue(1.0)
            self._slide_in.setStartValue(start_geom)
            self._slide_in.setEndValue(new_geom)
            self._show_group.start()
        else:
            if self._target_geom != new_geom:
                curr = self.geometry()
                if abs(curr.width() - new_geom.width()) <= 4 and abs(curr.x() - new_geom.x()) <= 4:
                    return
                self._target_geom = new_geom
                if self._resize_anim.state() == QPropertyAnimation.Running:
                    self._resize_anim.stop()
                self._resize_anim.setStartValue(curr)
                self._resize_anim.setEndValue(new_geom)
                self._resize_anim.start()

    def process_fast_update(self, data: dict):
        if not isinstance(data, dict):
            return

        event_type = str(data.get("event") or "status")
        if event_type == "target":
            return
        if event_type == "hide":
            self.hide_hud(immediate=bool(data.get("immediate", False)))
            return

        state = str(data.get("state") or "thinking").strip().lower()
        if state in ("hide", "idle"):
            self.hide_hud(immediate=(state == "idle"))
            return

        was_inactive = (not self.isVisible()) or (self._state in ("idle", "done", "aborted", "error"))
        prev_state = self._state

        self._auto_hide_timer.stop()
        self._state = state
        title = str(data.get("title") or "").strip()
        detail = str(data.get("detail") or "").strip()
        self._whisper_text = _format_jarvis_copy(state, title, detail)
        self._show_esc = bool(data.get("show_esc", False))
        self._step = max(0, int(data.get("step") or 0))
        self._total_steps = max(0, int(data.get("total_steps") or 0))
        auto_hide_ms = int(data.get("auto_hide_ms") or 0)

        if state == "done":
            self._target_progress = 1.0 if self._total_steps > 1 else 0.0
        elif self._total_steps > 1 and self._step > 0:
            self._target_progress = min(1.0, float(self._step) / float(self._total_steps))
        else:
            self._target_progress = 0.0

        if state in ("warning", "aborted") and prev_state != state:
            play_ui_sfx("brake")
        elif state == "done" and prev_state != "done":
            play_ui_sfx("resolve")
        elif was_inactive and state in ("thinking", "gui", "workspace", "reflex", "search"):
            play_ui_sfx("engage")

        if self._show_esc:
            self.esc_label.show()
        else:
            self.esc_label.hide()

        tri = get_tri_colors(self._map_theme_key(state))
        self._target_tri = [list(col) for col in tri]
        self.aperture.set_visual(tri[0], self._phase, state)

        self._show_or_morph()
        self.update()

        if auto_hide_ms > 0:
            self._auto_hide_timer.start(auto_hide_ms)
        elif state == "done":
            self._auto_hide_timer.start(1050)
        elif state == "aborted":
            self._auto_hide_timer.start(1050)
        elif state == "error":
            self._auto_hide_timer.start(1600)
        elif state == "warning":
            self._auto_hide_timer.start(4200)

    def hide_hud(self, immediate: bool = False):
        self._auto_hide_timer.stop()
        if not self.isVisible():
            self._on_hide_finished()
            return

        if self._show_group.state() == QPropertyAnimation.Running:
            self._show_group.stop()
        if self._resize_anim.state() == QPropertyAnimation.Running:
            self._resize_anim.stop()

        if immediate:
            if self._hide_group.state() == QPropertyAnimation.Running:
                self._hide_group.stop()
            self.setWindowOpacity(0.0)
            self._on_hide_finished()
            return

        if self._hide_group.state() == QPropertyAnimation.Running:
            return

        curr = self.geometry()
        end_geom = QRect(curr.x(), curr.y() + 8, curr.width(), curr.height())
        self._fade_out.setStartValue(self.windowOpacity())
        self._fade_out.setEndValue(0.0)
        self._slide_out.setStartValue(curr)
        self._slide_out.setEndValue(end_geom)
        self._hide_group.start()

    def _on_hide_finished(self):
        self.hide()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self._state = "idle"
        self._show_esc = False
        self._step = 0
        self._total_steps = 0
        self._progress = 0.0
        self._target_progress = 0.0
        self._target_geom = None

    def _on_tick(self):
        self._phase += 0.042
        if self._phase >= math.pi * 2:
            self._phase -= math.pi * 2

        for idx in range(3):
            for c_i in range(3):
                diff = self._target_tri[idx][c_i] - self._current_tri[idx][c_i]
                if abs(diff) < 0.5:
                    self._current_tri[idx][c_i] = float(self._target_tri[idx][c_i])
                else:
                    self._current_tri[idx][c_i] += diff * 0.24

        p_diff = self._target_progress - self._progress
        if abs(p_diff) < 0.005:
            self._progress = self._target_progress
        else:
            self._progress += p_diff * 0.22

        c0 = [self._current_tri[0][0], self._current_tri[0][1], self._current_tri[0][2]]
        self.aperture.set_visual(c0, self._phase, self._state)
        self.update()

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 20.0 or h <= 18.0:
            return

        pill_rect = QRectF(
            float(self.PAD_X),
            float(self.PAD_TOP),
            max(10.0, w - float(self.PAD_X * 2)),
            max(10.0, h - float(self.PAD_TOP + self.PAD_BOTTOM)),
        )
        radius = 11.0
        c0 = [max(0, min(255, int(round(c)))) for c in self._current_tri[0]]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        for dl, dt, dr, db, alpha in (
            (-5.0, 0.0, 5.0, 7.0, 12),
            (-2.5, 1.0, 2.5, 4.0, 22),
            (-0.8, 1.0, 0.8, 2.0, 34),
        ):
            sr = pill_rect.adjusted(dl, dt, dr, db)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(sr, radius + 1.5, radius + 1.5)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(pill_rect, radius, radius)
        painter.save()
        painter.setClipPath(clip_path)

        bg = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
        bg.setColorAt(0.0, QColor(19, 21, 28, 242))
        bg.setColorAt(1.0, QColor(11, 13, 18, 248))
        painter.setBrush(bg)
        painter.drawRect(pill_rect)

        left_wash = QRadialGradient(QPointF(pill_rect.left() + 22.0, pill_rect.center().y()), 82.0)
        left_wash.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 20))
        left_wash.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 0))
        painter.setBrush(left_wash)
        painter.drawRect(pill_rect)

        top_glint = QLinearGradient(
            QPointF(pill_rect.left() + 12.0, pill_rect.top() + 0.6),
            QPointF(pill_rect.right() - 12.0, pill_rect.top() + 0.6),
        )
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_glint.setColorAt(0.5, QColor(255, 255, 255, 36))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(pill_rect.left() + 12.0, pill_rect.top() + 0.5, max(0.0, pill_rect.width() - 24.0), 0.8))

        if self._progress > 0.01:
            bar_w = pill_rect.width() * min(1.0, self._progress)
            bar_rect = QRectF(pill_rect.left(), pill_rect.bottom() - 1.6, bar_w, 1.6)
            bar_grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
            bar_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 125))
            bar_grad.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 235))
            painter.setBrush(bar_grad)
            painter.drawRect(bar_rect)

        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 28), 0.95))
        painter.drawRoundedRect(pill_rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        painter.end()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        self._auto_hide_timer.stop()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self.hide()
