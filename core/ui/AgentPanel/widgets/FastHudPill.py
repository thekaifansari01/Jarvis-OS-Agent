import ctypes
import math
import platform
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

from .StatusOrb import StatusOrb
from ..core.Theme import get_tri_colors, MOTION
from ..core.FontRegistry import install_substitutions, get_ui_font, get_code_font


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


class _StepDotsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.step = 0
        self.total = 0
        self.accent = (244, 63, 94)
        self.phase = 0.0
        self.setFixedHeight(16)
        self.hide()

    def set_progress(self, step: int, total: int, accent, phase: float = 0.0):
        s = max(0, int(step))
        t = max(0, min(6, int(total)))
        self.step = s
        self.total = t
        self.accent = tuple(max(0, min(255, int(round(c)))) for c in accent)
        self.phase = float(phase)
        if t > 1 and s > 0:
            self.setFixedWidth(t * 10 + 4)
            if not self.isVisible():
                self.show()
            self.update()
        else:
            if self.isVisible():
                self.hide()

    def paintEvent(self, event):
        if self.total <= 1 or self.step <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        r, g, b = self.accent
        cy = self.height() * 0.5
        pulse = 0.5 + 0.5 * math.sin(self.phase * 2.6)

        for idx in range(1, self.total + 1):
            cx = 6.0 + (idx - 1) * 10.0
            if idx < self.step:
                painter.setBrush(QColor(r, g, b, 210))
                painter.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
            elif idx == self.step:
                halo = QRadialGradient(QPointF(cx, cy), 5.6)
                halo.setColorAt(0.0, QColor(r, g, b, int(115 + 75 * pulse)))
                halo.setColorAt(1.0, QColor(r, g, b, 0))
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(cx, cy), 5.6, 5.6)
                painter.setBrush(QColor(r, g, b, 255))
                painter.drawEllipse(QPointF(cx, cy), 2.9, 2.9)
                painter.setBrush(QColor(255, 255, 255, 190))
                painter.drawEllipse(QPointF(cx - 0.5, cy - 0.5), 1.0, 1.0)
            else:
                painter.setBrush(QColor(255, 255, 255, 38))
                painter.drawEllipse(QPointF(cx, cy), 2.1, 2.1)

        painter.end()


class FastHudPill(QWidget):
    PAD_X = 16
    PAD_TOP = 10
    PAD_BOTTOM = 16
    PILL_HEIGHT = 44
    MIN_PILL_W = 228
    MAX_PILL_W = 540

    def __init__(self):
        super().__init__()
        self._win32_applied_hwnd = 0
        self._cleaned = False

        install_substitutions()
        self.font_ui = get_ui_font()
        self.font_code = get_code_font()

        self._state = "idle"
        self._title = "Fast Brain"
        self._detail = ""
        self._step = 0
        self._total_steps = 0
        self._elapsed_s = 0.0
        self._show_esc = False
        self._phase = 0.0

        init_tri = get_tri_colors("idle")
        self._current_tri = [[float(c) for c in col] for col in init_tri]
        self._target_tri = [list(col) for col in init_tri]
        self._target_geom = None
        self._last_styled_state = None

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(36)
        self._tick_timer.timeout.connect(self._on_tick)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(lambda: self.hide_hud(immediate=False))

        self._resize_anim = QPropertyAnimation(self, b"anim_geometry")
        self._resize_anim.setDuration(165)
        self._resize_anim.setEasingCurve(QEasingCurve.OutQuart)

        self._show_group = QParallelAnimationGroup(self)
        self._fade_in = QPropertyAnimation(self, b"windowOpacity")
        self._fade_in.setDuration(175)
        self._fade_in.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_in = QPropertyAnimation(self, b"anim_geometry")
        self._slide_in.setDuration(200)
        self._slide_in.setEasingCurve(QEasingCurve.OutQuint)
        self._show_group.addAnimation(self._fade_in)
        self._show_group.addAnimation(self._slide_in)

        self._hide_group = QParallelAnimationGroup(self)
        self._fade_out = QPropertyAnimation(self, b"windowOpacity")
        self._fade_out.setDuration(165)
        self._fade_out.setEasingCurve(QEasingCurve.InQuad)
        self._slide_out = QPropertyAnimation(self, b"anim_geometry")
        self._slide_out.setDuration(175)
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
            self.PAD_TOP + 6,
            self.PAD_X + 12,
            self.PAD_BOTTOM + 6,
        )
        layout.setSpacing(8)

        self.orb = StatusOrb(self)
        self.orb.setFixedSize(22, 22)
        layout.addWidget(self.orb, 0, Qt.AlignVCenter)

        self.title_label = QLabel("Fast Brain", self)
        title_font = QFont(self.font_ui, 9, QFont.Bold)
        title_font.setLetterSpacing(QFont.PercentageSpacing, 101)
        self.title_label.setFont(title_font)
        self.title_label.setStyleSheet("color: #F8FAFC; background: transparent; border: none;")
        self.title_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self.title_label, 0, Qt.AlignVCenter)

        self.sep_dot = QLabel("·", self)
        self.sep_dot.setFont(QFont(self.font_ui, 10, QFont.Bold))
        self.sep_dot.setStyleSheet("color: rgba(203, 213, 225, 0.36); background: transparent; border: none;")
        self.sep_dot.hide()
        layout.addWidget(self.sep_dot, 0, Qt.AlignVCenter)

        self.detail_label = QLabel("", self)
        detail_font = QFont(self.font_ui, 8, QFont.Medium)
        self.detail_label.setFont(detail_font)
        self.detail_label.setStyleSheet("color: rgba(226, 232, 240, 0.82); background: transparent; border: none;")
        self.detail_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.detail_label.hide()
        layout.addWidget(self.detail_label, 1, Qt.AlignVCenter)

        self.step_dots = _StepDotsWidget(self)
        layout.addWidget(self.step_dots, 0, Qt.AlignVCenter)

        self.badge_label = QLabel("FAST", self)
        badge_font = QFont(self.font_code, 7, QFont.Bold)
        self.badge_label.setFont(badge_font)
        self.badge_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self.badge_label, 0, Qt.AlignVCenter)

        self.esc_label = QLabel("ESC", self)
        esc_font = QFont(self.font_code, 7, QFont.Bold)
        self.esc_label.setFont(esc_font)
        self.esc_label.setStyleSheet("""
            QLabel {
                color: rgba(248, 250, 252, 0.72);
                background-color: rgba(255, 255, 255, 0.065);
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 5px;
                padding: 1px 5px;
            }
        """)
        self.esc_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.esc_label.hide()
        layout.addWidget(self.esc_label, 0, Qt.AlignVCenter)

        self._apply_badge_style("thinking")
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

    def _map_orb_mode(self, state: str) -> str:
        mapping = {
            "thinking": "thinking",
            "gui": "gui",
            "workspace": "workspace",
            "reflex": "workspace",
            "search": "search",
            "warning": "hitl",
            "aborted": "idle",
            "done": "done",
            "error": "deep_task",
            "escalate": "thinking",
        }
        return mapping.get(state, "thinking")

    def _map_theme_key(self, state: str) -> str:
        mapping = {
            "thinking": "thinking",
            "gui": "gui",
            "workspace": "workspace",
            "reflex": "workspace",
            "search": "search",
            "warning": "warning",
            "aborted": "warning",
            "done": "done",
            "error": "error",
            "escalate": "thinking",
        }
        return mapping.get(state, "thinking")

    def _apply_badge_style(self, state: str):
        if state == self._last_styled_state:
            return
        self._last_styled_state = state
        tri = get_tri_colors(self._map_theme_key(state))
        r, g, b = tri[0]
        self.badge_label.setStyleSheet(f"""
            QLabel {{
                color: rgb({r}, {g}, {b});
                background-color: rgba({r}, {g}, {b}, 0.13);
                border: 1px solid rgba({r}, {g}, {b}, 0.34);
                border-radius: 6px;
                padding: 1px 7px;
                letter-spacing: 0.6px;
            }}
        """)

    def _compute_target_geometry(self) -> QRect:
        fm_title = QFontMetrics(self.title_label.font())
        fm_detail = QFontMetrics(self.detail_label.font())
        fm_badge = QFontMetrics(self.badge_label.font())

        title_w = fm_title.horizontalAdvance(self.title_label.text()) + 6
        badge_w = fm_badge.horizontalAdvance(self.badge_label.text()) + 18
        dots_w = (self._total_steps * 10 + 12) if (self._total_steps > 1 and self._step > 0) else 0
        esc_w = 36 if self._show_esc else 0

        base_chrome = 24 + 22 + title_w + badge_w + dots_w + esc_w + 34
        detail_w = 0
        if self._detail:
            raw_detail_w = fm_detail.horizontalAdvance(self._detail) + 12
            max_detail_w = max(80, self.MAX_PILL_W - base_chrome - 14)
            elided = fm_detail.elidedText(self._detail, Qt.ElideRight, max_detail_w)
            self.detail_label.setText(elided)
            detail_w = min(raw_detail_w, max_detail_w) + 18

        pill_w = max(self.MIN_PILL_W, min(self.MAX_PILL_W, base_chrome + detail_w))
        total_w = int(pill_w + self.PAD_X * 2)
        total_h = int(self.PILL_HEIGHT + self.PAD_TOP + self.PAD_BOTTOM)

        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.x() + (avail.width() - total_w) // 2
            y = avail.top() + 8
        else:
            x, y = 400, 8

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
                start_geom = QRect(new_geom.x(), new_geom.y() - 18, new_geom.width(), new_geom.height())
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

        self._auto_hide_timer.stop()
        self._state = state
        self._title = str(data.get("title") or "Fast Brain").strip() or "Fast Brain"
        self._detail = str(data.get("detail") or "").strip()
        self._step = int(data.get("step") or 0)
        self._total_steps = int(data.get("total_steps") or 0)
        self._elapsed_s = float(data.get("elapsed_s") or 0.0)
        self._show_esc = bool(data.get("show_esc", False))
        auto_hide_ms = int(data.get("auto_hide_ms") or 0)

        self.title_label.setText(self._title)
        if self._detail:
            self.sep_dot.show()
            self.detail_label.show()
        else:
            self.sep_dot.hide()
            self.detail_label.clear()
            self.detail_label.hide()

        if state == "done" and self._elapsed_s > 0.0:
            if self._elapsed_s < 1.0:
                self.badge_label.setText(f"{int(self._elapsed_s * 1000)}ms")
            else:
                self.badge_label.setText(f"{self._elapsed_s:.1f}s")
        elif state == "reflex":
            self.badge_label.setText("REFLEX")
        elif state == "warning":
            self.badge_label.setText("BRAKE")
        elif state == "aborted":
            self.badge_label.setText("STOP")
        elif state == "error":
            self.badge_label.setText("ERR")
        else:
            self.badge_label.setText("FAST")

        if self._show_esc:
            self.esc_label.show()
        else:
            self.esc_label.hide()

        tri = get_tri_colors(self._map_theme_key(state))
        self._target_tri = [list(col) for col in tri]
        self._apply_badge_style(state)
        self.step_dots.set_progress(self._step, self._total_steps, tri[0], self._phase)
        self.orb.set_state(list(tri[0]), self._phase, self._map_orb_mode(state))

        self._show_or_morph()
        self.update()

        if auto_hide_ms > 0:
            self._auto_hide_timer.start(auto_hide_ms)
        elif state == "done":
            self._auto_hide_timer.start(1100)
        elif state == "aborted":
            self._auto_hide_timer.start(1250)
        elif state == "error":
            self._auto_hide_timer.start(1800)
        elif state == "warning":
            self._auto_hide_timer.start(4500)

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
        end_geom = QRect(curr.x(), curr.y() - 16, curr.width(), curr.height())
        self._fade_out.setStartValue(self.windowOpacity())
        self._fade_out.setEndValue(0.0)
        self._slide_out.setStartValue(curr)
        self._slide_out.setEndValue(end_geom)
        self._hide_group.start()

    def _on_hide_finished(self):
        self.hide()
        self.orb.stop_animation()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self._state = "idle"
        self._step = 0
        self._total_steps = 0
        self._show_esc = False
        self._target_geom = None

    def _on_tick(self):
        self._phase += MOTION.get("phase_increment", 0.03) * 1.15
        if self._phase >= math.pi * 2:
            self._phase -= math.pi * 2

        for idx in range(3):
            for c_i in range(3):
                diff = self._target_tri[idx][c_i] - self._current_tri[idx][c_i]
                if abs(diff) < 0.5:
                    self._current_tri[idx][c_i] = float(self._target_tri[idx][c_i])
                else:
                    self._current_tri[idx][c_i] += diff * 0.22

        c0 = [self._current_tri[0][0], self._current_tri[0][1], self._current_tri[0][2]]
        self.orb.set_state(c0, self._phase, self._map_orb_mode(self._state))
        if self.step_dots.isVisible():
            self.step_dots.set_progress(self._step, self._total_steps, c0, self._phase)
        self.update()

    def paintEvent(self, event):
        w = float(self.width())
        h = float(self.height())
        if w <= 20.0 or h <= 20.0:
            return

        pill_rect = QRectF(
            float(self.PAD_X),
            float(self.PAD_TOP),
            max(10.0, w - float(self.PAD_X * 2)),
            max(10.0, h - float(self.PAD_TOP + self.PAD_BOTTOM)),
        )
        radius = pill_rect.height() * 0.5

        c0 = [max(0, min(255, int(round(c)))) for c in self._current_tri[0]]
        c1 = [max(0, min(255, int(round(c)))) for c in self._current_tri[1]]
        c2 = [max(0, min(255, int(round(c)))) for c in self._current_tri[2]]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        shadow_specs = (
            (-9.0, -3.0, 9.0, 10.0, 6),
            (-6.0, -2.0, 6.0, 7.0, 11),
            (-3.5, -1.0, 3.5, 4.5, 18),
            (-1.2, 0.0, 1.2, 2.0, 28),
        )
        for dl, dt, dr, db, alpha in shadow_specs:
            sr = pill_rect.adjusted(dl, dt, dr, db)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(sr, sr.height() * 0.5, sr.height() * 0.5)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(pill_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        bg_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(22, 25, 36, 246))
        bg_grad.setColorAt(0.42, QColor(12, 14, 21, 250))
        bg_grad.setColorAt(1.0, QColor(9, 11, 17, 254))
        painter.setBrush(bg_grad)
        painter.drawRect(pill_rect)

        breathe = 0.5 + 0.5 * math.sin(self._phase * 1.8)
        orb_halo = QRadialGradient(
            QPointF(pill_rect.left() + 24.0, pill_rect.center().y()),
            min(150.0, pill_rect.width() * 0.45),
        )
        orb_halo.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], int(34 + 18 * breathe)))
        orb_halo.setColorAt(0.48, QColor(c1[0], c1[1], c1[2], int(12 + 8 * breathe)))
        orb_halo.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(orb_halo)
        painter.drawRect(pill_rect)

        right_bloom = QRadialGradient(
            QPointF(pill_rect.right() - 34.0, pill_rect.center().y()),
            min(115.0, pill_rect.width() * 0.30),
        )
        right_bloom.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 18))
        right_bloom.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(right_bloom)
        painter.drawRect(pill_rect)

        shine_rect = QRectF(
            pill_rect.left() + radius,
            pill_rect.top() + 0.8,
            max(0.0, pill_rect.width() - radius * 2.0),
            1.0,
        )
        shine_grad = QLinearGradient(shine_rect.topLeft(), shine_rect.topRight())
        shine_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        shine_grad.setColorAt(0.22, QColor(c0[0], c0[1], c0[2], 95))
        shine_grad.setColorAt(0.55, QColor(255, 255, 255, 78))
        shine_grad.setColorAt(0.85, QColor(c2[0], c2[1], c2[2], 54))
        shine_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(shine_grad)
        painter.drawRect(shine_rect)

        painter.restore()

        cx = pill_rect.center().x()
        cy = pill_rect.center().y()
        span = max(pill_rect.width(), pill_rect.height()) * 0.62
        dx = math.cos(self._phase) * span
        dy = math.sin(self._phase) * span

        border_grad = QLinearGradient(QPointF(cx - dx, cy - dy), QPointF(cx + dx, cy + dy))
        border_grad.setColorAt(0.0, QColor(255, 255, 255, 92))
        border_grad.setColorAt(0.24, QColor(c0[0], c0[1], c0[2], 150))
        border_grad.setColorAt(0.54, QColor(255, 255, 255, 30))
        border_grad.setColorAt(0.80, QColor(c2[0], c2[1], c2[2], 125))
        border_grad.setColorAt(1.0, QColor(255, 255, 255, 42))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_grad, 1.15))
        painter.drawRoundedRect(pill_rect.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)

        inner = pill_rect.adjusted(1.7, 1.7, -1.7, -1.7)
        bevel = QLinearGradient(inner.topLeft(), inner.bottomLeft())
        bevel.setColorAt(0.0, QColor(255, 255, 255, 24))
        bevel.setColorAt(0.35, QColor(255, 255, 255, 6))
        bevel.setColorAt(1.0, QColor(0, 0, 0, 28))
        painter.setPen(QPen(bevel, 0.75))
        painter.drawRoundedRect(inner, max(1.0, radius - 1.7), max(1.0, radius - 1.7))

        painter.end()

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        self._auto_hide_timer.stop()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self.orb.stop_animation()
        self.hide()
