import sys
import os
import re
import math
import time
import ctypes
import platform
from ctypes import wintypes
from collections import deque

if __name__ == "__main__" and __package__ in (None, ""):
    _bootstrap_here = os.path.dirname(os.path.abspath(__file__))
    _bootstrap_root = os.path.dirname(os.path.dirname(os.path.dirname(_bootstrap_here)))
    if _bootstrap_root not in sys.path:
        sys.path.insert(0, _bootstrap_root)
    __package__ = "core.ui.AgentPanel"

from .styles import PREMIUM_SINGLE_LINE_SCROLLBAR_CSS

from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QEasingCurve,
    QPoint, QPointF, QRect, QRectF, QParallelAnimationGroup,
    pyqtProperty, QSize, QEvent
)
from PyQt5.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QApplication,
    QFrame, QSizePolicy, QPushButton, QTextEdit, QLineEdit
)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QCursor, QPainter, QLinearGradient,
    QRadialGradient, QPen, QColor, QPainterPath
)

from .widgets.ThoughtViewer import ThoughtViewer
from .net.ZmqListener import AgentZmqListener
from .widgets.StatusOrb import StatusOrb
from .widgets.IslandContainer import IslandContainer
from .widgets.ObservationCard import ObservationCard
from .widgets.FastHudPill import FastHudPill
from .widgets.ScreenActionOverlay import ScreenActionOverlay
from .widgets.ScreenCanvasOverlay import ScreenCanvasOverlay
from .core.FontRegistry import (
    install_substitutions, get_ui_font, get_hindi_font, get_code_font,
)
from .core.Theme import ACCENT_PALETTE, MOTION, get_tri_colors

try:
    from core.ui.Popup.PopupUI import TypingPopup
except Exception:
    TypingPopup = None


_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020


class _GlowingDot(QWidget):
    def __init__(self, size_px=10, parent=None):
        super().__init__(parent)
        self.setFixedSize(size_px, size_px)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._color = (0, 224, 255)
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
        halo.setColorAt(0.0, QColor(r, g, b, int(92 + 68 * self._pulse)))
        halo.setColorAt(0.55, QColor(r, g, b, int(34 + 28 * self._pulse)))
        halo.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(halo)
        painter.drawEllipse(center, halo_r, halo_r)

        core_r = max(2.2, halo_r * 0.48)
        painter.setBrush(QColor(r, g, b, 245))
        painter.drawEllipse(center, core_r, core_r)

        painter.setBrush(QColor(255, 255, 255, 165))
        painter.drawEllipse(QPointF(cx - 0.55, cy - 0.55), core_r * 0.36, core_r * 0.36)
        painter.end()


class _ChromaticHairline(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._tri_colors = ((0, 224, 255), (26, 128, 255), (152, 92, 246))
        self._bucket = None

    def set_tri_colors(self, tri_colors):
        norm = tuple(
            tuple(max(0, min(255, int(c))) for c in col)
            for col in tri_colors
        )
        bucket = tuple(tuple((c // 12) * 12 for c in col) for col in norm)
        if bucket != self._bucket:
            self._tri_colors = norm
            self._bucket = bucket
            self.update()

    def paintEvent(self, event):
        w = float(self.width())
        if w <= 4.0:
            return
        c0, _, c2 = self._tri_colors
        painter = QPainter(self)
        grad = QLinearGradient(0.0, 0.0, w, 0.0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        grad.setColorAt(0.10, QColor(c0[0], c0[1], c0[2], 54))
        grad.setColorAt(0.45, QColor(255, 255, 255, 24))
        grad.setColorAt(0.86, QColor(c2[0], c2[1], c2[2], 26))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        painter.drawRect(QRectF(0.0, 0.0, w, 1.0))
        painter.end()


class _GlassPreviewCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.tri_colors = ((16, 185, 129), (6, 182, 212), (59, 130, 246))
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def set_accent(self, tri_colors):
        norm = tuple(
            tuple(max(0, min(255, int(c))) for c in col)
            for col in tri_colors
        )
        if norm != self.tri_colors:
            self.tri_colors = norm
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 14.0
        c0, c1, c2 = self.tri_colors

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        fill_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill_grad.setColorAt(0.0, QColor(255, 255, 255, 11))
        fill_grad.setColorAt(0.40, QColor(255, 255, 255, 6))
        fill_grad.setColorAt(1.0, QColor(255, 255, 255, 4))
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill_grad)
        painter.drawRect(rect)

        top_glow = QRadialGradient(
            QPointF(rect.left() + rect.width() * 0.18, rect.top()),
            max(150.0, rect.width() * 0.48),
        )
        top_glow.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 24))
        top_glow.setColorAt(0.50, QColor(c1[0], c1[1], c1[2], 8))
        top_glow.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(top_glow)
        painter.drawRect(rect)

        glint_grad = QLinearGradient(rect.topLeft(), rect.topRight())
        glint_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        glint_grad.setColorAt(0.20, QColor(c0[0], c0[1], c0[2], 74))
        glint_grad.setColorAt(0.55, QColor(255, 255, 255, 38))
        glint_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(glint_grad)
        painter.drawRect(QRectF(rect.left() + 14.0, rect.top() + 0.5, max(0.0, rect.width() - 28.0), 1.0))

        painter.restore()

        border_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border_grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 64))
        border_grad.setColorAt(0.45, QColor(255, 255, 255, 26))
        border_grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 30))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_grad, 1.0))
        painter.drawRoundedRect(rect, radius, radius)
        painter.end()


class AgentPanel(QWidget):
    def __init__(self):
        super().__init__()

        self.last_status = None
        self.current_step = -1
        self.last_tag_text = ""
        self.custom_pos = None

        self.is_dragging = False
        self.is_resizing = False
        self.resize_edge = None
        self.resize_start_mouse = QPoint()
        self.resize_start_geom = QRect()
        self._interaction_origin = None
        self._override_cursor_active = False
        self._cleaned = False
        self._win32_applied_hwnd = 0
        self._win32_interactive = None

        self.DEFAULT_WIDTH = 580
        self.DEFAULT_HEIGHT = 196
        self.MIN_WIDTH = 440
        self.MAX_WIDTH = 1280
        self.MIN_HEIGHT = 160
        self.MAX_HEIGHT = 860
        self._CHROME_BASE_H = 109
        self._LAYOUT_SPACING = 9

        self.user_width = self.DEFAULT_WIDTH
        self.user_height = self.DEFAULT_HEIGHT
        self._user_resized = False
        self.MAX_THOUGHT_CHARS = 5000

        self._raw_detail_text = ""
        self._raw_to_text = ""
        self._raw_attachment_text = ""
        self._current_thought_text = ""
        self._pending_thought_text = None
        self._last_raw_action = ""
        self._session_thought_floor = 0

        self._last_sync_width = -1
        self._last_sync_text = None
        self._last_sync_height = -1
        self._last_sync_text_len = 0
        self._viewer_at_max_height = False
        self._last_max_h = -1
        self._last_geom_key = None
        self._last_min_required_h = 0
        self._font_cache = {}
        self._last_styled_action = None

        self._confirm_queue = deque()

        install_substitutions()
        self.font_eng = get_ui_font()
        self.font_hin = get_hindi_font()
        self.font_code = get_code_font()

        self.gradient_phase = 0.0
        self._beam_phase = 0.0
        self._border_energy = 1.0
        self._completion_wave = -1.0
        self._last_glow_tick = time.perf_counter()
        self.current_action_type = "idle"
        self.awaiting_confirmation = False
        self.active_confirm_id = None
        self.active_confirm_platform = ""

        init_tri = get_tri_colors("idle")
        self.current_tri = [[float(c) for c in col] for col in init_tri]
        self.target_tri = [list(col) for col in init_tri]
        self.current_rgb = [float(c) for c in init_tri[0]]
        self.target_rgb = list(init_tri[0])

        self.rgb_timer = QTimer(self)
        self.rgb_timer.setTimerType(Qt.PreciseTimer)
        self.rgb_timer.timeout.connect(self.update_glow_effect)

        self.thought_render_timer = QTimer(self)
        self.thought_render_timer.setSingleShot(True)
        self.thought_render_timer.setInterval(MOTION["thought_throttle_ms"])
        self.thought_render_timer.timeout.connect(self.flush_pending_thought)

        self._resize_relayout_timer = QTimer(self)
        self._resize_relayout_timer.setSingleShot(True)
        self._resize_relayout_timer.setInterval(MOTION["resize_relayout_ms"])
        self._resize_relayout_timer.timeout.connect(self._resize_relayout_tick)

        self.target_geometry = None
        self.resize_anim = QPropertyAnimation(self, b"anim_geometry")
        self.resize_anim.setEasingCurve(QEasingCurve.OutQuart)
        self.resize_anim.setDuration(MOTION["resize_anim_ms"])

        self.show_anim_group = QParallelAnimationGroup(self)
        self._fade_in_anim = QPropertyAnimation(self, b"windowOpacity")
        self._fade_in_anim.setDuration(MOTION["fade_in_ms"])
        self._fade_in_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._show_geom_anim = QPropertyAnimation(self, b"anim_geometry")
        self._show_geom_anim.setDuration(250)
        self._show_geom_anim.setEasingCurve(QEasingCurve.OutQuint)
        self.show_anim_group.addAnimation(self._fade_in_anim)
        self.show_anim_group.addAnimation(self._show_geom_anim)

        self.hide_anim_group = QParallelAnimationGroup(self)
        self._fade_out_anim = QPropertyAnimation(self, b"windowOpacity")
        self._fade_out_anim.setDuration(MOTION["fade_out_ms"])
        self._fade_out_anim.setEasingCurve(QEasingCurve.InOutQuad)
        self._hide_geom_anim = QPropertyAnimation(self, b"anim_geometry")
        self._hide_geom_anim.setDuration(210)
        self._hide_geom_anim.setEasingCurve(QEasingCurve.InCubic)
        self.hide_anim_group.addAnimation(self._fade_out_anim)
        self.hide_anim_group.addAnimation(self._hide_geom_anim)
        self.hide_anim_group.finished.connect(self._on_hidden_finished)

        self.initUI()

        self.resize_anim.stateChanged.connect(self._on_geom_anim_state_changed)
        self.show_anim_group.stateChanged.connect(self._on_geom_anim_state_changed)

        app = QApplication.instance()
        app.installEventFilter(self)
        app.aboutToQuit.connect(self._cleanup_resources)

        self.fast_hud_pill = FastHudPill()
        self.screen_overlay = ScreenActionOverlay()
        self.screen_canvas = ScreenCanvasOverlay(embedded=True)
        self.typing_popup = TypingPopup(embedded=True) if TypingPopup is not None else None

        self.zmq_listener = AgentZmqListener()
        self.zmq_listener.status_received.connect(self.process_status_update)
        self.zmq_listener.fast_status_received.connect(self.process_fast_status_update)
        self.zmq_listener.gui_overlay_received.connect(self.process_gui_overlay_update)
        self.zmq_listener.typing_status_received.connect(self.process_typing_status_update)
        self.zmq_listener.screen_canvas_received.connect(self.process_screen_canvas_update)
        self.zmq_listener.confirmation_requested.connect(self.show_confirmation_preview)
        self.screen_canvas.user_canvas_changed.connect(self.zmq_listener.send_canvas_feedback)
        self.zmq_listener.start()

    def _on_geom_anim_state_changed(self, new_state, old_state):
        any_running = (
            self.resize_anim.state() == QPropertyAnimation.Running
            or self.show_anim_group.state() == QPropertyAnimation.Running
            or self.is_resizing
        )
        if hasattr(self, "container"):
            self.container.set_interactive_resizing(any_running)

    def _cleanup_resources(self):
        if self._cleaned:
            return
        self._cleaned = True
        self.clear_override_cursor()
        if hasattr(self, "pulse_dot"):
            self.pulse_dot.stop_animation()
        if self.rgb_timer.isActive():
            self.rgb_timer.stop()
        if self.thought_render_timer.isActive():
            self.thought_render_timer.stop()
        if self._resize_relayout_timer.isActive():
            self._resize_relayout_timer.stop()
        if hasattr(self, "fast_hud_pill"):
            self.fast_hud_pill.stop_all()
        if hasattr(self, "screen_overlay"):
            self.screen_overlay.stop_all()
        if hasattr(self, "screen_canvas"):
            self.screen_canvas.stop_all()
        if getattr(self, "typing_popup", None) is not None:
            self.typing_popup.stop_all()
        if hasattr(self, "zmq_listener") and self.zmq_listener.isRunning():
            self.zmq_listener.stop()

    def closeEvent(self, event):
        self._cleanup_resources()
        super().closeEvent(event)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        return QSize(self.user_width, self.user_height)

    @pyqtProperty(QRect)
    def anim_geometry(self):
        return self.geometry()

    @anim_geometry.setter
    def anim_geometry(self, rect):
        self.setGeometry(rect)

    def _get_cached_font(self, base_size, weight=QFont.Medium, family=None):
        fam = family if family is not None else self.font_eng
        key = (fam, base_size, weight)
        f = self._font_cache.get(key)
        if f is None:
            f = QFont(fam, base_size, weight)
            f.setLetterSpacing(QFont.PercentageSpacing, 101)
            self._font_cache[key] = f
        return f

    def _apply_state_chrome(self, action_type: str):
        if action_type == self._last_styled_action:
            return
        self._last_styled_action = action_type
        tri = get_tri_colors(action_type)
        r, g, b = tri[0]

        self.detail_pill.setStyleSheet(f"""
            QLabel {{
                color: rgba(236, 242, 255, 0.90);
                background-color: rgba({r}, {g}, {b}, 0.09);
                border: 1px solid rgba({r}, {g}, {b}, 0.24);
                border-radius: 9px;
                padding: 2px 9px;
            }}
        """)

        self.meta_live_dot.set_visual((r, g, b), 0.72)
        if hasattr(self, "thought_viewer"):
            self.thought_viewer.set_accent(list(tri[0]), tri)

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
            base_style = ex_style | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW
            if interactive:
                new_style = base_style & ~_WS_EX_NOACTIVATE
            else:
                new_style = base_style | _WS_EX_NOACTIVATE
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
        self._apply_win32_flags(interactive=self.awaiting_confirmation)

    def initUI(self):
        self.setWindowTitle("JarvisAgentPanel")
        self.setObjectName("JarvisAgentPanel")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setMinimumSize(0, 0)
        self.setStyleSheet("background: transparent; border: none; outline: none;")

        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(4, 3, 4, 3)
        self.outer_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.container = IslandContainer(self)
        self.container.setObjectName("IslandWrapper")
        self.container.setMouseTracking(True)
        self.container.setMinimumSize(0, 0)

        self.wrapper_layout = QVBoxLayout(self.container)
        _ig = IslandContainer.island_grip_margins()
        self.wrapper_layout.setContentsMargins(_ig[0], _ig[1], _ig[2], _ig[3])
        self.wrapper_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        self.inner_island = QFrame(self.container)
        self.inner_island.setObjectName("Island")
        self.inner_island.setMouseTracking(True)
        self.inner_island.setMinimumSize(0, 0)
        self.inner_island.setStyleSheet("background: transparent; border: none;")
        self.wrapper_layout.addWidget(self.inner_island)

        self.layout = QVBoxLayout(self.inner_island)
        self.layout.setContentsMargins(20, 14, 20, 15)
        self.layout.setSpacing(self._LAYOUT_SPACING)
        self.layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(10)

        self.pulse_dot = StatusOrb(self.inner_island)
        self.start_pulse_animation()

        self.status_tag = QLabel("Jarvis Ready")
        self.status_tag.setFont(self._get_cached_font(10, QFont.Bold))
        self.status_tag.setStyleSheet("""
            QLabel {
                color: #F8FAFC;
                background: transparent;
                border: none;
                letter-spacing: 0.35px;
            }
        """)
        self.status_tag.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.detail_pill = QLabel("")
        self.detail_pill.setFont(self._get_cached_font(8, QFont.Medium))
        self.detail_pill.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.detail_pill.hide()

        header_layout.addWidget(self.pulse_dot)
        header_layout.addWidget(self.status_tag)
        header_layout.addWidget(self.detail_pill)
        header_layout.addStretch()

        self.meta_capsule = QFrame(self.inner_island)
        self.meta_capsule.setAttribute(Qt.WA_StyledBackground, True)
        self.meta_capsule.setStyleSheet("""
            QFrame {
                background-color: rgba(255, 255, 255, 0.042);
                border: 1px solid rgba(255, 255, 255, 0.088);
                border-radius: 10px;
            }
        """)
        meta_capsule_layout = QHBoxLayout(self.meta_capsule)
        meta_capsule_layout.setContentsMargins(8, 3, 10, 3)
        meta_capsule_layout.setSpacing(6)

        self.meta_live_dot = _GlowingDot(10, self.meta_capsule)

        self.phase_label = QLabel("Step 00")
        self.phase_label.setFont(self._get_cached_font(8, QFont.Bold, self.font_code))
        self.phase_label.setStyleSheet(
            "color: rgba(240, 244, 255, 0.80); border: none; background: transparent;"
        )
        self.phase_label.setAlignment(Qt.AlignCenter)

        self.meta_sep = QFrame(self.meta_capsule)
        self.meta_sep.setFixedSize(1, 10)
        self.meta_sep.setStyleSheet("background-color: rgba(255, 255, 255, 0.14); border: none;")

        self.token_label = QLabel("0 tok")
        self.token_label.setFont(self._get_cached_font(8, QFont.Medium, self.font_code))
        self.token_label.setStyleSheet(
            "color: rgba(203, 213, 225, 0.56); border: none; background: transparent;"
        )
        self.token_label.setAlignment(Qt.AlignCenter)

        meta_capsule_layout.addWidget(self.meta_live_dot)
        meta_capsule_layout.addWidget(self.phase_label)
        meta_capsule_layout.addWidget(self.meta_sep)
        meta_capsule_layout.addWidget(self.token_label)

        header_layout.addWidget(self.meta_capsule)
        self.layout.addLayout(header_layout)

        self.header_hairline = _ChromaticHairline(self.inner_island)
        self.layout.addWidget(self.header_hairline)

        self.thought_viewer = ThoughtViewer(self.inner_island)
        self.thought_viewer.setMinimumSize(0, 0)
        self.thought_viewer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.thought_viewer.setMouseTracking(True)
        self.thought_viewer.viewport().setMouseTracking(True)
        self.layout.addWidget(self.thought_viewer, 1)

        self.obs_card = ObservationCard(self.inner_island)
        self.obs_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        obs_card_layout = QHBoxLayout(self.obs_card)
        obs_card_layout.setContentsMargins(20, 8, 8, 6)
        obs_card_layout.setSpacing(0)

        self.obs_label = QLabel("")
        self.obs_label.setMinimumSize(0, 0)
        self.obs_label.setWordWrap(True)
        self.obs_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.obs_label.setFont(self._get_cached_font(9, QFont.Normal))
        self.obs_label.setStyleSheet("""
            QLabel {
                color: rgba(218, 226, 242, 0.88);
                border: none;
                background: transparent;
            }
        """)
        obs_card_layout.addWidget(self.obs_label)
        self.layout.addWidget(self.obs_card)
        self.obs_card.hide()

        self.preview_card = _GlassPreviewCard(self.inner_island)
        self.preview_card.setObjectName("PreviewCard")

        self.preview_layout = QVBoxLayout(self.preview_card)
        self.preview_layout.setContentsMargins(15, 14, 15, 13)
        self.preview_layout.setSpacing(9)
        self.preview_layout.setSizeConstraint(QVBoxLayout.SetNoConstraint)

        meta_layout = QHBoxLayout()
        meta_layout.setContentsMargins(0, 0, 0, 0)
        meta_layout.setSpacing(8)

        self.preview_badge = QLabel("MESSAGE")
        self.preview_badge.setFont(self._get_cached_font(8, QFont.Bold))
        self.preview_badge.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.preview_to_label = QLabel("")
        self.preview_to_label.setFont(self._get_cached_font(9, QFont.Medium))
        self.preview_to_label.setStyleSheet("""
            QLabel {
                color: rgba(241, 245, 255, 0.92);
                background-color: rgba(255, 255, 255, 0.055);
                border: 1px solid rgba(255, 255, 255, 0.095);
                border-radius: 7px;
                padding: 2px 10px;
            }
        """)
        self.preview_to_label.setMinimumSize(0, 0)
        self.preview_to_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

        meta_layout.addWidget(self.preview_badge)
        meta_layout.addWidget(self.preview_to_label)
        meta_layout.addStretch()
        self.preview_layout.addLayout(meta_layout)

        self.preview_subject_input = QLineEdit()
        self.preview_subject_input.setMinimumSize(0, 0)
        self.preview_subject_input.setFixedHeight(32)
        self.preview_subject_input.setCursor(Qt.IBeamCursor)
        self.preview_subject_input.setPlaceholderText("Subject...")
        self.preview_subject_input.setFont(self._get_cached_font(10, QFont.Medium))
        self.preview_layout.addWidget(self.preview_subject_input)
        self.preview_subject_input.hide()

        self.preview_body_edit = QTextEdit()
        self.preview_body_edit.setMinimumSize(0, 0)
        self.preview_body_edit.setFixedHeight(86)
        self.preview_body_edit.setCursor(Qt.IBeamCursor)
        self.preview_body_edit.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.preview_body_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body_font = self._get_cached_font(10, QFont.Normal)
        self.preview_body_edit.setFont(body_font)
        self.preview_body_edit.document().setDefaultFont(body_font)
        self.preview_body_edit.verticalScrollBar().setStyleSheet(PREMIUM_SINGLE_LINE_SCROLLBAR_CSS)
        self.preview_layout.addWidget(self.preview_body_edit)

        self.preview_attachment_label = QLabel("")
        self.preview_attachment_label.setMinimumSize(0, 0)
        self.preview_attachment_label.setFixedHeight(24)
        self.preview_attachment_label.setFont(self._get_cached_font(8, QFont.Medium))
        self.preview_attachment_label.setStyleSheet("""
            QLabel {
                color: rgba(226, 232, 240, 0.86);
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 7px;
                padding: 2px 9px;
            }
        """)
        self.preview_layout.addWidget(self.preview_attachment_label)
        self.preview_attachment_label.hide()

        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 4, 0, 0)
        btn_layout.setSpacing(6)

        keycap_css = """
            QLabel {
                color: rgba(226, 232, 240, 0.72);
                background-color: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.13);
                border-radius: 5px;
                padding: 1px 6px;
            }
        """
        hint_text_css = "color: rgba(203, 213, 225, 0.42); background: transparent; border: none;"

        key_esc = QLabel("Esc")
        key_esc.setFont(self._get_cached_font(7, QFont.Bold, self.font_code))
        key_esc.setStyleSheet(keycap_css)

        lbl_cancel = QLabel("cancel")
        lbl_cancel.setFont(self._get_cached_font(8, QFont.Normal))
        lbl_cancel.setStyleSheet(hint_text_css)

        key_send = QLabel("Ctrl+Enter")
        key_send.setFont(self._get_cached_font(7, QFont.Bold, self.font_code))
        key_send.setStyleSheet(keycap_css)

        lbl_send = QLabel("send")
        lbl_send.setFont(self._get_cached_font(8, QFont.Normal))
        lbl_send.setStyleSheet(hint_text_css)

        btn_layout.addWidget(key_esc)
        btn_layout.addWidget(lbl_cancel)
        btn_layout.addSpacing(4)
        btn_layout.addWidget(key_send)
        btn_layout.addWidget(lbl_send)
        btn_layout.addStretch()

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.setFixedSize(88, 32)
        self.cancel_btn.setFont(self._get_cached_font(9, QFont.Bold))
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.048);
                color: rgba(241, 245, 255, 0.80);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 10px;
            }
            QPushButton:hover {
                background-color: rgba(255, 69, 58, 0.20);
                border: 1px solid rgba(255, 69, 58, 0.48);
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background-color: rgba(255, 69, 58, 0.34);
            }
        """)
        self.cancel_btn.clicked.connect(lambda: self.handle_confirm_decision(False))

        self.send_btn = QPushButton("Send Now")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedSize(116, 32)
        self.send_btn.setFont(self._get_cached_font(9, QFont.Bold))
        self.send_btn.clicked.connect(lambda: self.handle_confirm_decision(True))

        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(self.send_btn)
        self.preview_layout.addLayout(btn_layout)

        self.layout.addWidget(self.preview_card)
        self.preview_card.hide()

        self.outer_layout.addWidget(self.container)

        self._apply_state_chrome("idle")

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._auto_hide_check)

        self.setWindowOpacity(0.0)
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    def _auto_hide_check(self):
        if self.awaiting_confirmation:
            return
        if self.is_dragging or self.is_resizing:
            self.hide_timer.start(4000)
            return
        if self.underMouse():
            self.hide_timer.start(4000)
            return
        self.hide_panel()

    def _resolve_mouse_coords(self, obj, event):
        local_pos = event.pos() if obj is self else obj.mapTo(self, event.pos())
        return local_pos, QCursor.pos()

    def detect_resize_edge(self, local_pos: QPoint):
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return None

        om = self.outer_layout.contentsMargins()
        il, it, ir, ib = self.container.island_grip_margins()
        ix1 = om.left() + il
        iy1 = om.top() + it
        ix2 = w - om.right() - ir
        iy2 = h - om.bottom() - ib
        grip = 9
        corner_span = 22

        x, y = local_pos.x(), local_pos.y()
        if x < 0 or x > w or y < 0 or y > h:
            return None

        near_left = x <= ix1 + grip
        near_right = x >= ix2 - grip
        near_top = y <= iy1 + grip
        near_bottom = y >= iy2 - grip

        if not (near_left or near_right or near_top or near_bottom):
            return None

        in_left_corner = x <= ix1 + corner_span
        in_right_corner = x >= ix2 - corner_span
        in_top_corner = y <= iy1 + corner_span
        in_bottom_corner = y >= iy2 - corner_span

        if near_top and in_left_corner:
            return "top_left"
        if near_top and in_right_corner:
            return "top_right"
        if near_bottom and in_left_corner:
            return "bottom_left"
        if near_bottom and in_right_corner:
            return "bottom_right"
        if near_left:
            return "left"
        if near_right:
            return "right"
        if near_top:
            return "top"
        if near_bottom:
            return "bottom"
        return None

    def set_override_cursor_shape(self, cursor_shape):
        if cursor_shape is not None:
            if self._override_cursor_active:
                QApplication.changeOverrideCursor(cursor_shape)
            else:
                QApplication.setOverrideCursor(cursor_shape)
                self._override_cursor_active = True
        else:
            self.clear_override_cursor()

    def set_edge_cursor(self, edge):
        cursor_map = {
            "left": Qt.SizeHorCursor,
            "right": Qt.SizeHorCursor,
            "top": Qt.SizeVerCursor,
            "bottom": Qt.SizeVerCursor,
            "top_left": Qt.SizeFDiagCursor,
            "bottom_right": Qt.SizeFDiagCursor,
            "top_right": Qt.SizeBDiagCursor,
            "bottom_left": Qt.SizeBDiagCursor,
        }
        self.set_override_cursor_shape(cursor_map.get(edge))

    def clear_override_cursor(self):
        if self._override_cursor_active:
            QApplication.restoreOverrideCursor()
            self._override_cursor_active = False

    def is_interactive_child(self, widget):
        interactive_widgets = (
            self.cancel_btn,
            self.send_btn,
            self.preview_subject_input,
            self.preview_body_edit,
            self.preview_body_edit.viewport(),
            self.thought_viewer.verticalScrollBar(),
            self.preview_body_edit.verticalScrollBar(),
        )
        curr = widget
        while curr is not None and curr is not self:
            if curr in interactive_widgets:
                return True
            curr = curr.parentWidget()
        return False

    def _is_link_click(self, obj, global_pos):
        if obj is self.thought_viewer or obj is self.thought_viewer.viewport():
            vp = self.thought_viewer.viewport()
            vp_pos = vp.mapFromGlobal(global_pos)
            return bool(self.thought_viewer.anchorAt(vp_pos))
        return False

    def stop_active_geometry_animations(self):
        if self.resize_anim.state() == QPropertyAnimation.Running:
            self.resize_anim.stop()
        if self.show_anim_group.state() == QPropertyAnimation.Running:
            self.show_anim_group.stop()

    def _invalidate_height_cache(self):
        self._last_sync_width = -1
        self._last_sync_text = None
        self._last_sync_height = -1
        self._last_sync_text_len = 0
        self._viewer_at_max_height = False

    def _unlock_thought_viewer_height(self):
        if self.thought_viewer.minimumHeight() != 0:
            self.thought_viewer.setMinimumHeight(0)
        if self.thought_viewer.maximumHeight() != 16777215:
            self.thought_viewer.setMaximumHeight(16777215)

    def sync_thought_viewer_height(self, for_width: int) -> int:
        has_extra_card = (
            (self.awaiting_confirmation and self.preview_card.isVisible())
            or (self.obs_card.isVisible() and bool(self.obs_label.text().strip()))
        )
        in_confirm = self.awaiting_confirmation and self.preview_card.isVisible()
        base_offset = self._CHROME_BASE_H + self._LAYOUT_SPACING
        height_offset = base_offset + (self._LAYOUT_SPACING if has_extra_card else 0)
        min_viewer_h = max(28, self.MIN_HEIGHT - base_offset)

        if not self._current_thought_text.strip():
            if has_extra_card:
                self.thought_viewer.hide()
                return 0
            self._unlock_thought_viewer_height()
            self.thought_viewer.show()
            if self._user_resized and not in_confirm:
                return max(28, self.user_height - height_offset)
            floor_cap = max(88, self.user_height - base_offset)
            floor_h = min(self._session_thought_floor, floor_cap) if self.current_step > 0 else 0
            return max(min_viewer_h, floor_h)

        if in_confirm:
            max_h = 88
        elif self._user_resized:
            max_h = max(28, self.user_height - height_offset)
        else:
            max_h = max(88, self.user_height - base_offset)

        if max_h != self._last_max_h:
            self._last_max_h = max_h
            self._viewer_at_max_height = False

        self._unlock_thought_viewer_height()
        self.thought_viewer.show()

        if self._user_resized and not in_confirm:
            return max(28, max_h)

        if (self._viewer_at_max_height
                and not in_confirm
                and self._last_sync_width == for_width
                and (len(self._current_thought_text) >= self._last_sync_text_len - 100
                     or len(self._current_thought_text) >= 1800)):
            if self.current_step > 0:
                self._session_thought_floor = max(self._session_thought_floor, max_h)
            return max_h

        if (self._last_sync_width == for_width
                and self._last_sync_text == self._current_thought_text
                and not in_confirm
                and self._last_sync_height > 0):
            floor_h = min(self._session_thought_floor, max_h) if self.current_step > 0 else 0
            return max(self._last_sync_height, floor_h)

        avail_w = max(200, for_width - 96)
        doc = self.thought_viewer.document()
        if not self.thought_viewer.isVisible() or for_width != self.width() or doc.textWidth() <= 0:
            if abs(doc.textWidth() - avail_w) > 8:
                doc.setTextWidth(avail_w)
        doc_h = int(math.ceil(doc.size().height())) + 4

        base_min_h = 28 if in_confirm else min_viewer_h
        if doc_h >= max_h:
            self._viewer_at_max_height = True
            clamped_h = max_h
        else:
            self._viewer_at_max_height = False
            clamped_h = max(base_min_h, doc_h)

        if not in_confirm and self.current_step > 0:
            self._session_thought_floor = max(self._session_thought_floor, clamped_h)
            clamped_h = max(clamped_h, min(self._session_thought_floor, max_h))

        self._last_sync_width = for_width
        self._last_sync_text = self._current_thought_text
        self._last_sync_height = clamped_h
        self._last_sync_text_len = len(self._current_thought_text)
        return clamped_h

    def get_extra_cards_height(self, for_width: int) -> int:
        if self.awaiting_confirmation and self.preview_card.isVisible():
            meta_h = max(24, self.preview_badge.sizeHint().height(), self.preview_to_label.sizeHint().height())
            body_h = max(86, self.preview_body_edit.minimumHeight())
            btn_h = max(32, self.send_btn.height(), self.cancel_btn.height()) + 4
            extra_height = 27 + meta_h + 9 + body_h + 9 + btn_h + 8
            if self.preview_subject_input.isVisible():
                extra_height += max(32, self.preview_subject_input.sizeHint().height()) + 9
            if self.preview_attachment_label.isVisible():
                extra_height += max(24, self.preview_attachment_label.sizeHint().height()) + 9
            screen = QApplication.primaryScreen()
            if screen is not None:
                extra_height = min(extra_height, max(200, int(screen.availableGeometry().height() * 0.52)))
            if self.preview_card.height() != extra_height:
                self.preview_card.setFixedHeight(extra_height)
            return extra_height
        self.preview_card.setMinimumHeight(0)
        self.preview_card.setMaximumHeight(16777215)
        if self.obs_card.isVisible() and self.obs_label.text().strip():
            fm = QFontMetrics(self.obs_label.font())
            avail_w = max(180, for_width - 114)
            bound = fm.boundingRect(0, 0, avail_w, 300, Qt.TextWordWrap, self.obs_label.text())
            obs_h = min(84, max(32, bound.height() + 16))
            if self.obs_card.height() != obs_h:
                self.obs_card.setFixedHeight(obs_h)
            return obs_h
        self.obs_card.setMinimumHeight(0)
        self.obs_card.setMaximumHeight(16777215)
        return 0

    def perform_interactive_resize(self, global_pos: QPoint):
        delta = global_pos - self.resize_start_mouse
        start = self.resize_start_geom
        x, y, w, h = start.x(), start.y(), start.width(), start.height()
        sp = self._LAYOUT_SPACING

        is_vertical = "top" in self.resize_edge or "bottom" in self.resize_edge
        is_horizontal = "left" in self.resize_edge or "right" in self.resize_edge

        if "right" in self.resize_edge:
            w = max(self.MIN_WIDTH, min(self.MAX_WIDTH, start.width() + delta.x()))
        elif "left" in self.resize_edge:
            w = max(self.MIN_WIDTH, min(self.MAX_WIDTH, start.width() - delta.x()))
            x = start.right() - w + 1

        if self.awaiting_confirmation and self.preview_card.isVisible():
            preview_h = self.get_extra_cards_height(w)
            thought_h = self._last_sync_height if self._last_sync_height > 0 else self.sync_thought_viewer_height(w)
            h = self._CHROME_BASE_H + (sp + thought_h if thought_h > 0 else 0) + sp + preview_h
            avail = QApplication.primaryScreen().availableGeometry().height() - 24
            h = min(h, avail)
            if "top" in self.resize_edge:
                y = start.bottom() - h + 1
            self.user_width = w
        else:
            extra_h = self.get_extra_cards_height(w)

            if is_vertical:
                self._user_resized = True
                min_total_h = self.MIN_HEIGHT + extra_h
                max_total_h = self.MAX_HEIGHT + extra_h
                if "bottom" in self.resize_edge:
                    h = max(min_total_h, min(max_total_h, start.height() + delta.y()))
                    y = start.y()
                else:
                    h = max(min_total_h, min(max_total_h, start.height() - delta.y()))
                    y = start.bottom() - h + 1
                self.user_height = max(self.MIN_HEIGHT, min(self.MAX_HEIGHT, h - extra_h))

            elif is_horizontal:
                if not self._resize_relayout_timer.isActive():
                    self._resize_relayout_timer.start()

            self.user_width = w

        if self._last_min_required_h > 0 and h < self._last_min_required_h:
            h = self._last_min_required_h
            if "top" in self.resize_edge:
                y = start.bottom() - h + 1

        screen = QApplication.primaryScreen().availableGeometry()
        if x < screen.x():
            x = screen.x()
        if y < screen.y():
            y = screen.y()
        if x + w > screen.x() + screen.width():
            x = screen.x() + screen.width() - w
        if y + h > screen.y() + screen.height():
            y = screen.y() + screen.height() - h

        self.custom_pos = QPoint(x, y)
        new_rect = QRect(x, y, w, h)
        self.target_geometry = new_rect
        if new_rect != self.geometry():
            self.setGeometry(new_rect)

    def _resize_relayout_tick(self):
        if not self.is_resizing:
            return
        self.refresh_elided_labels()
        is_vertical = "top" in self.resize_edge or "bottom" in self.resize_edge
        if is_vertical or self._user_resized:
            return

        w = self.width()
        sp = self._LAYOUT_SPACING
        thought_h = self.sync_thought_viewer_height(w)

        if self.awaiting_confirmation and self.preview_card.isVisible():
            preview_h = self.get_extra_cards_height(w)
            new_h = self._CHROME_BASE_H + (sp + thought_h if thought_h > 0 else 0) + sp + preview_h
            avail = QApplication.primaryScreen().availableGeometry().height() - 24
            new_h = min(new_h, avail)
        else:
            extra_h = self.get_extra_cards_height(w)
            new_h = self._CHROME_BASE_H + (sp + thought_h if thought_h > 0 else 0) + (sp + extra_h if extra_h > 0 else 0)

        if self._last_min_required_h > 0 and new_h < self._last_min_required_h:
            new_h = self._last_min_required_h

        curr = self.geometry()
        if abs(curr.height() - new_h) > 2:
            self.setGeometry(curr.x(), curr.y(), curr.width(), new_h)
            self.target_geometry = self.geometry()

    def reset_to_default_size(self):
        self.user_width = self.DEFAULT_WIDTH
        self.user_height = self.DEFAULT_HEIGHT
        self._user_resized = False
        self._session_thought_floor = 0
        self._invalidate_height_cache()
        new_geom = self.calculate_target_geometry()
        self.target_geometry = new_geom
        self.stop_active_geometry_animations()
        self.resize_anim.setStartValue(self.geometry())
        self.resize_anim.setEndValue(new_geom)
        self.resize_anim.start()
        self.refresh_elided_labels()

    def eventFilter(self, obj, event):
        if not self.isVisible() or not isinstance(obj, QWidget):
            return super().eventFilter(obj, event)

        if event.type() == QEvent.KeyPress and self.awaiting_confirmation:
            is_preview_widget = (
                obj is self.preview_body_edit
                or obj is self.preview_body_edit.viewport()
                or obj is self.preview_subject_input
            )
            if is_preview_widget:
                if event.key() == Qt.Key_Escape:
                    self.handle_confirm_decision(False)
                    return True
                if event.key() in (Qt.Key_Return, Qt.Key_Enter) and (event.modifiers() & Qt.ControlModifier):
                    self.handle_confirm_decision(True)
                    return True

        if obj is not self and not self.isAncestorOf(obj):
            return super().eventFilter(obj, event)

        etype = event.type()

        if etype == QEvent.MouseMove:
            local_pos, global_pos = self._resolve_mouse_coords(obj, event)

            if event.buttons() == Qt.NoButton and (self.is_dragging or self.is_resizing):
                self.is_dragging = False
                self.is_resizing = False
                self.resize_edge = None
                self._interaction_origin = None
                if hasattr(self, "drag_position"):
                    del self.drag_position
                self._resize_relayout_timer.stop()
                self.container.set_interactive_resizing(False)
                self.set_edge_cursor(self.detect_resize_edge(local_pos))
                return False

            if self.is_resizing:
                self.perform_interactive_resize(global_pos)
                return True

            if self.is_dragging and hasattr(self, "drag_position"):
                new_pos = global_pos - self.drag_position
                self.custom_pos = new_pos
                self.stop_active_geometry_animations()
                self.move(new_pos)
                self.target_geometry = self.geometry()
                return True

            if event.buttons() == Qt.NoButton:
                if self.is_interactive_child(obj) or self._is_link_click(obj, global_pos):
                    self.clear_override_cursor()
                else:
                    edge = self.detect_resize_edge(local_pos)
                    if edge is not None:
                        self.set_edge_cursor(edge)
                    elif local_pos.y() <= 68:
                        self.set_override_cursor_shape(Qt.OpenHandCursor)
                    else:
                        self.clear_override_cursor()

        elif etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._interaction_origin = self.geometry().topLeft()
            local_pos, global_pos = self._resolve_mouse_coords(obj, event)

            if self._is_link_click(obj, global_pos):
                return super().eventFilter(obj, event)

            edge = None if self.is_interactive_child(obj) else self.detect_resize_edge(local_pos)

            if edge is not None:
                self.is_resizing = True
                self.resize_edge = edge
                self.resize_start_mouse = global_pos
                self.resize_start_geom = self.geometry()
                self.stop_active_geometry_animations()
                self.container.set_interactive_resizing(True)
                self.set_edge_cursor(edge)
                return True

            if not self.is_interactive_child(obj):
                self.is_dragging = True
                self.drag_position = global_pos - self.geometry().topLeft()
                self.stop_active_geometry_animations()
                self.set_override_cursor_shape(Qt.ClosedHandCursor)
                return True

        elif etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            local_pos, _ = self._resolve_mouse_coords(obj, event)
            if self.is_resizing:
                self.is_resizing = False
                self.resize_edge = None
                self._interaction_origin = None
                self._resize_relayout_timer.stop()
                self.container.set_interactive_resizing(False)
                self._invalidate_height_cache()
                self.sync_thought_viewer_height(self.width())
                new_geom = self.calculate_target_geometry()
                self.target_geometry = new_geom
                self.setGeometry(new_geom)
                self.refresh_elided_labels()
                self.set_edge_cursor(self.detect_resize_edge(local_pos))
                return True

            if self.is_dragging:
                self.is_dragging = False
                self._interaction_origin = None
                if hasattr(self, "drag_position"):
                    del self.drag_position
                self.set_edge_cursor(self.detect_resize_edge(local_pos))
                return True

        elif etype == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            local_pos, _ = self._resolve_mouse_coords(obj, event)
            if self.detect_resize_edge(local_pos) is None and not self.is_interactive_child(obj):
                if local_pos.y() <= 68:
                    self.reset_to_default_size()
                    return True

        elif etype == QEvent.Leave:
            if not self.is_resizing and not self.is_dragging:
                cursor_local = self.mapFromGlobal(QCursor.pos())
                if not self.rect().contains(cursor_local):
                    self.clear_override_cursor()

        return super().eventFilter(obj, event)

    def refresh_elided_labels(self):
        curr_w = self.width() if self.width() > 0 else self.user_width

        if self._raw_detail_text and self.detail_pill.isVisible():
            fm = QFontMetrics(self.detail_pill.font())
            max_detail_w = max(110, curr_w - 376)
            self.detail_pill.setText(fm.elidedText(self._raw_detail_text, Qt.ElideRight, max_detail_w))

        if self._raw_to_text and self.preview_card.isVisible():
            fm_to = QFontMetrics(self.preview_to_label.font())
            max_to_w = max(180, curr_w - 220)
            self.preview_to_label.setText(fm_to.elidedText(self._raw_to_text, Qt.ElideRight, max_to_w))

        if self._raw_attachment_text and self.preview_attachment_label.isVisible():
            fm_att = QFontMetrics(self.preview_attachment_label.font())
            max_att_w = max(220, curr_w - 120)
            self.preview_attachment_label.setText(fm_att.elidedText(self._raw_attachment_text, Qt.ElideRight, max_att_w))

    def format_tokens(self, n):
        if n >= 1000:
            val = n / 1000.0
            formatted = f"{val:.1f}".rstrip("0").rstrip(".")
            return f"{formatted}k"
        return str(n)

    def set_label_font(self, widget, text, base_size, weight=QFont.Medium):
        font = self._get_cached_font(base_size, weight)
        if widget.font() != font:
            widget.setFont(font)

    def render_thought_now(self):
        text = self._current_thought_text
        stable_rgb = ACCENT_PALETTE.get(self.current_action_type, [191, 90, 242])
        if not text:
            self.thought_viewer.set_markdown_content("", self.font_eng, 12, stable_rgb)
            return
        self.thought_viewer.set_markdown_content(text, self.font_eng, 12, stable_rgb)

    def schedule_thought_render(self, raw_thought: str):
        self._pending_thought_text = raw_thought
        if not self.thought_render_timer.isActive():
            self.thought_render_timer.start()

    def flush_pending_thought(self):
        if self._pending_thought_text is None:
            return
        raw_pending = self._pending_thought_text
        self._pending_thought_text = None
        clean_thought = self._trim_thought_safely(raw_pending.strip()) if raw_pending else ""
        if clean_thought == self._current_thought_text and self.isVisible():
            return
        self._current_thought_text = clean_thought
        self.render_thought_now()
        if not self.hide_timer.isActive():
            if self.isVisible() or self._current_thought_text.strip():
                self.show_panel(animate=True)

    def update_glow_effect(self):
        now = time.perf_counter()
        dt = min(0.04, max(0.001, now - self._last_glow_tick))
        self._last_glow_tick = now

        active_motion = self.current_action_type not in ("done", "idle") or self.awaiting_confirmation
        target_energy = 1.0 if active_motion else 0.28
        self._border_energy += (target_energy - self._border_energy) * min(1.0, dt * 8.5)

        self.gradient_phase = (self.gradient_phase + dt * (0.65 + 1.25 * self._border_energy)) % (math.pi * 2.0)
        if active_motion and not self.awaiting_confirmation:
            beam_speed = 0.80 if self.current_action_type in ("agentic_gui", "search", "deep_task") else 0.56
            self._beam_phase = (self._beam_phase + dt * beam_speed) % 1.0
            beam_val = self._beam_phase
        else:
            beam_val = -1.0

        if 0.0 <= self._completion_wave < 1.0:
            self._completion_wave += dt * 1.75
            if self._completion_wave >= 1.0:
                self._completion_wave = -1.0

        target_tri = get_tri_colors(self.current_action_type)
        self.target_tri = target_tri
        self.target_rgb = list(target_tri[0])

        color_rate = min(1.0, dt * 11.0)
        max_diff = 0.0
        for idx in range(3):
            for c_i in range(3):
                diff = target_tri[idx][c_i] - self.current_tri[idx][c_i]
                if abs(diff) > max_diff:
                    max_diff = abs(diff)
                if abs(diff) < 0.4:
                    self.current_tri[idx][c_i] = float(target_tri[idx][c_i])
                else:
                    self.current_tri[idx][c_i] += diff * color_rate

        self.current_rgb = [
            self.current_tri[0][0],
            self.current_tri[0][1],
            self.current_tri[0][2],
        ]

        tri_snapshot = tuple(tuple(col) for col in self.current_tri)
        dot_pulse = (
            0.5 + 0.5 * math.sin(self.gradient_phase * 2.0)
            if active_motion
            else 0.35
        )
        self.meta_live_dot.set_visual(tri_snapshot[0], dot_pulse)
        self.pulse_dot.set_state(self.current_rgb, self.gradient_phase, self._orb_mode())
        self.container.update_visuals(
            self.current_rgb,
            self.gradient_phase,
            tri_colors=tri_snapshot,
            border_energy=self._border_energy,
            beam_phase=beam_val,
            completion_wave=self._completion_wave,
        )
        self.header_hairline.set_tri_colors(tri_snapshot)
        if self.obs_card.isVisible():
            self.obs_card.set_accent(self.current_rgb, tri_snapshot)

        if (
            max_diff < 0.4
            and self._completion_wave < 0.0
            and not active_motion
            and abs(self._border_energy - target_energy) < 0.02
        ):
            self.rgb_timer.stop()

    def _orb_mode(self):
        if self.awaiting_confirmation:
            return "hitl"
        if self.current_action_type == "agentic_gui":
            return "gui"
        return self.current_action_type

    def reset_island_style(self):
        self.current_action_type = "idle"
        self._last_raw_action = ""
        self._session_thought_floor = 0
        idle_tri = get_tri_colors("idle")
        self.target_tri = [list(col) for col in idle_tri]
        self.target_rgb = list(idle_tri[0])
        self._apply_state_chrome("idle")
        self.pulse_dot.set_state(self.current_rgb, self.gradient_phase, self._orb_mode())
        self._invalidate_height_cache()

    def start_pulse_animation(self):
        if not self.rgb_timer.isActive():
            self._last_glow_tick = time.perf_counter()
            self.rgb_timer.start(MOTION["rgb_tick_ms"])

    def keyPressEvent(self, event):
        if self.awaiting_confirmation:
            if event.key() == Qt.Key_Escape:
                self.handle_confirm_decision(False)
                event.accept()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and (event.modifiers() & Qt.ControlModifier):
                self.handle_confirm_decision(True)
                event.accept()
                return
        super().keyPressEvent(event)

    def calculate_target_geometry(self):
        if self.custom_pos is not None:
            visible = False
            for screen in QApplication.screens():
                if screen.availableGeometry().contains(self.custom_pos):
                    visible = True
                    break
            if not visible:
                self.custom_pos = None

        fixed_width = self.user_width
        sp = self._LAYOUT_SPACING
        thought_h = self.sync_thought_viewer_height(fixed_width)
        extra_height = self.get_extra_cards_height(fixed_width)

        fixed_height = (
            self._CHROME_BASE_H
            + (sp + thought_h if thought_h > 0 else 0)
            + (sp + extra_height if extra_height > 0 else 0)
        )

        geom_key = (
            fixed_width,
            extra_height,
            self.preview_card.isVisible(),
            self.obs_card.isVisible(),
            bool(self._current_thought_text.strip()),
        )
        if geom_key != self._last_geom_key:
            self._last_min_required_h = self.outer_layout.totalMinimumSize().height()
            self._last_geom_key = geom_key
        fixed_height = max(fixed_height, self._last_min_required_h)

        if self.custom_pos is not None:
            return QRect(self.custom_pos.x(), self.custom_pos.y(), fixed_width, fixed_height)

        screen = QApplication.primaryScreen().availableGeometry()
        x = screen.x() + (screen.width() - fixed_width) // 2
        y = screen.top() + 14
        return QRect(x, y, fixed_width, fixed_height)

    def show_confirmation_preview(self, data: dict):
        if self.awaiting_confirmation:
            self._confirm_queue.append(data)
            return

        self.hide_timer.stop()
        if self.thought_render_timer.isActive():
            self.thought_render_timer.stop()
        self._pending_thought_text = None
        self.last_status = None
        self.awaiting_confirmation = True
        self.active_confirm_id = data.get("request_id", "")
        platform = str(data.get("platform", "message")).lower()
        self.active_confirm_platform = platform
        recipient = str(data.get("to", ""))
        subject = str(data.get("subject", ""))
        body = str(data.get("body", ""))
        attachments = data.get("attachments") or []

        self.start_pulse_animation()

        theme_styles = {
            "whatsapp": (
                "WHATSAPP",
                "confirm_whatsapp",
                (37, 211, 102),
                "#25D366",
                "#10B981",
                "#2EE070",
                "#14C98E",
            ),
            "telegram": (
                "TELEGRAM",
                "confirm_telegram",
                (0, 152, 234),
                "#0098EA",
                "#0284C7",
                "#14A8F8",
                "#0EA5E9",
            ),
            "email": (
                "EMAIL",
                "confirm_email",
                (255, 159, 10),
                "#FF9F0A",
                "#E86A17",
                "#FFAE2B",
                "#F07926",
            ),
        }

        badge_text, action_type, rgb_p, g_start, g_end, h_start, h_end = theme_styles.get(
            platform,
            ("MESSAGE", "communication", (16, 185, 129), "#10B981", "#0891B2", "#14C98E", "#06B6D4"),
        )
        pr, pg, pb = rgb_p

        self.current_action_type = action_type
        self._apply_state_chrome(action_type)
        self.preview_card.set_accent(get_tri_colors(action_type))
        self.pulse_dot.set_state(self.current_rgb, self.gradient_phase, self._orb_mode())
        self.status_tag.setText(f"Approve {badge_text.capitalize()}")
        self.detail_pill.hide()

        self.preview_badge.setText(badge_text)
        self.preview_badge.setStyleSheet(f"""
            QLabel {{
                color: #FFFFFF;
                background-color: rgba({pr}, {pg}, {pb}, 0.20);
                border: 1px solid rgba({pr}, {pg}, {pb}, 0.58);
                border-radius: 7px;
                padding: 2px 9px;
                letter-spacing: 0.8px;
            }}
        """)

        self.preview_subject_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: rgba(4, 5, 10, 0.56);
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 9px;
                padding: 4px 11px;
                selection-background-color: rgba({pr}, {pg}, {pb}, 0.42);
            }}
            QLineEdit:focus {{
                border: 1px solid rgba({pr}, {pg}, {pb}, 0.62);
                background-color: rgba(4, 5, 10, 0.72);
            }}
        """)

        self.preview_body_edit.setStyleSheet(f"""
            QTextEdit {{
                background-color: rgba(4, 5, 10, 0.56);
                color: rgba(244, 247, 255, 0.96);
                border: 1px solid rgba(255, 255, 255, 0.09);
                border-radius: 10px;
                padding: 7px 11px;
                selection-background-color: rgba({pr}, {pg}, {pb}, 0.42);
            }}
            QTextEdit:focus {{
                border: 1px solid rgba({pr}, {pg}, {pb}, 0.62);
                background-color: rgba(4, 5, 10, 0.72);
            }}
        """)

        self.send_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {g_start}, stop:1 {g_end});
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 0.24);
                border-radius: 10px;
            }}
            QPushButton:hover {{
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {h_start}, stop:1 {h_end});
                border: 1px solid rgba(255, 255, 255, 0.38);
            }}
            QPushButton:pressed {{
                background-color: {g_end};
            }}
        """)

        self._raw_to_text = f"To: {recipient}"
        fm = QFontMetrics(self.preview_to_label.font())
        max_to_w = max(180, self.user_width - 220)
        self.preview_to_label.setText(fm.elidedText(self._raw_to_text, Qt.ElideRight, max_to_w))

        if platform == "email":
            self.preview_subject_input.setText(subject)
            self.preview_subject_input.show()
        else:
            self.preview_subject_input.clear()
            self.preview_subject_input.hide()

        self.preview_body_edit.setPlainText(body)

        if attachments:
            self._raw_attachment_text = f"Attachment: {', '.join(attachments)}"
            fm_att = QFontMetrics(self.preview_attachment_label.font())
            max_att_w = max(220, self.user_width - 120)
            self.preview_attachment_label.setText(fm_att.elidedText(self._raw_attachment_text, Qt.ElideRight, max_att_w))
            self.preview_attachment_label.show()
        else:
            self._raw_attachment_text = ""
            self.preview_attachment_label.clear()
            self.preview_attachment_label.hide()

        if self.typing_popup is not None and self.typing_popup.isVisible():
            self.typing_popup.hide_popup(immediate=True, stop_tts=False)
        self.obs_card.hide()
        self.preview_card.show()
        self._invalidate_height_cache()
        self.show_panel()
        self._apply_win32_flags(interactive=True)
        self.activateWindow()
        self.preview_body_edit.setFocus()

    def handle_confirm_decision(self, approved: bool):
        if not self.awaiting_confirmation:
            return

        req_id = self.active_confirm_id
        edited_subject = self.preview_subject_input.text().strip()
        edited_body = self.preview_body_edit.toPlainText().strip()

        self.awaiting_confirmation = False
        self.active_confirm_id = None
        self.last_status = None
        self.preview_card.hide()
        self.preview_subject_input.hide()
        self.preview_attachment_label.hide()
        self._invalidate_height_cache()

        if approved:
            self.current_action_type = "communication"
            self.status_tag.setText(f"Sending {self.active_confirm_platform.capitalize()}")
        else:
            self.current_action_type = "idle"
            self.status_tag.setText("Message Cancelled")

        self._apply_state_chrome(self.current_action_type)

        self.start_pulse_animation()

        self.zmq_listener.send_decision({
            "request_id": req_id,
            "approved": approved,
            "subject": edited_subject,
            "body": edited_body,
        })

        if self._confirm_queue:
            next_data = self._confirm_queue.popleft()
            self.show_confirmation_preview(next_data)
            return

        self._apply_win32_flags(interactive=False)
        self.pulse_dot.set_state(self.current_rgb, self.gradient_phase, self._orb_mode())
        self.show_panel()

    def process_gui_overlay_update(self, data: dict):
        if not isinstance(data, dict):
            return
        if hasattr(self, "screen_overlay"):
            self.screen_overlay.process_overlay_event(data)
        if hasattr(self, "fast_hud_pill") and hasattr(self.fast_hud_pill, "trigger_action_pulse"):
            ev = str(data.get("event") or "").lower()
            if ev in ("effect", "target"):
                kind = str(data.get("kind") or "click").lower()
                if kind != "clear":
                    self.fast_hud_pill.trigger_action_pulse(kind)

    def process_screen_canvas_update(self, data: dict):
        if not isinstance(data, dict):
            return
        if hasattr(self, "screen_canvas"):
            self.screen_canvas.process_canvas_event(data)

    def process_typing_status_update(self, data: dict):
        if not isinstance(data, dict) or self.typing_popup is None:
            return
        t_status = str(data.get("status") or "idle").strip().lower()
        if t_status in ("idle", "hide"):
            self.typing_popup.process_typing_update(data)
            return

        if self.awaiting_confirmation:
            return

        if hasattr(self, "fast_hud_pill") and self.fast_hud_pill.isVisible():
            self.fast_hud_pill.hide_hud(immediate=True)

        handoff_rect = None
        if self.isVisible() and self.windowOpacity() > 0.15:
            handoff_rect = QRect(self.geometry())
            self.hide_timer.stop()
            self.hide_panel(fast_handoff=True)

        self.typing_popup.process_typing_update(data, handoff_rect=handoff_rect)

    def process_fast_status_update(self, data: dict):
        if not isinstance(data, dict):
            return
        event_type = str(data.get("event") or "status")
        if event_type == "hide":
            self.fast_hud_pill.process_fast_update(data)
            return

        if self.awaiting_confirmation:
            return

        if self.isVisible():
            if self.current_step > 0:
                return
            self.hide_timer.stop()
            self.hide_panel()

        if self.typing_popup is not None and self.typing_popup.isVisible():
            if self.typing_popup.status == "completed":
                self.typing_popup.hide_popup(immediate=False, stop_tts=False)

        self.fast_hud_pill.process_fast_update(data)

    def show_panel(self, animate=True):
        self.hide_timer.stop()

        if hasattr(self, "fast_hud_pill"):
            self.fast_hud_pill.hide_hud(immediate=True)

        if self.hide_anim_group.state() == QPropertyAnimation.Running:
            self.hide_anim_group.stop()

        self.start_pulse_animation()

        if self.is_dragging or self.is_resizing:
            return

        new_geometry = self.calculate_target_geometry()
        is_fading_in = self.show_anim_group.state() == QPropertyAnimation.Running

        if is_fading_in:
            if self.target_geometry != new_geometry:
                self.target_geometry = new_geometry
                self._show_geom_anim.setEndValue(new_geometry)
            return

        if (self.isVisible()
                and self.windowOpacity() >= 1.0
                and new_geometry == self.geometry()):
            return

        if not self.isVisible() or self.windowOpacity() < 1.0:
            if self.resize_anim.state() == QPropertyAnimation.Running:
                self.resize_anim.stop()

            self.target_geometry = new_geometry

            if not self.isVisible():
                start_geom = QRect(
                    new_geometry.x(),
                    new_geometry.y() - 24,
                    new_geometry.width(),
                    new_geometry.height(),
                )
                self.setGeometry(start_geom)
                self.setWindowOpacity(0.0)
            else:
                start_geom = self.geometry()

            self.show()
            self._apply_win32_flags(interactive=self.awaiting_confirmation)
            self.raise_()

            self._fade_in_anim.setStartValue(self.windowOpacity())
            self._fade_in_anim.setEndValue(1.0)
            self._show_geom_anim.setStartValue(start_geom)
            self._show_geom_anim.setEndValue(new_geometry)
            self.show_anim_group.start()
        else:
            if self.target_geometry != new_geometry:
                curr_geom = self.geometry()
                anim_running = self.resize_anim.state() == QPropertyAnimation.Running

                if (anim_running
                        and self.target_geometry is not None
                        and self.target_geometry.x() == new_geometry.x()
                        and self.target_geometry.y() == new_geometry.y()
                        and self.target_geometry.width() == new_geometry.width()
                        and abs(self.target_geometry.height() - new_geometry.height()) <= 4):
                    return

                if (not anim_running
                        and curr_geom.x() == new_geometry.x()
                        and curr_geom.y() == new_geometry.y()
                        and curr_geom.width() == new_geometry.width()
                        and abs(curr_geom.height() - new_geometry.height()) <= 4):
                    return

                self.target_geometry = new_geometry

                if not animate:
                    if anim_running:
                        self.resize_anim.stop()
                    self.setGeometry(new_geometry)
                elif anim_running:
                    self.resize_anim.pause()
                    self.resize_anim.setStartValue(curr_geom)
                    self.resize_anim.setEndValue(new_geometry)
                    self.resize_anim.setCurrentTime(0)
                    self.resize_anim.resume()
                else:
                    self.resize_anim.setStartValue(curr_geom)
                    self.resize_anim.setEndValue(new_geometry)
                    self.resize_anim.start()

    def hide_panel(self, fast_handoff=False):
        if not self.isVisible():
            return

        self.clear_override_cursor()

        if self.show_anim_group.state() == QPropertyAnimation.Running:
            self.show_anim_group.stop()
        if self.resize_anim.state() == QPropertyAnimation.Running:
            self.resize_anim.stop()

        curr_geom = self.geometry()
        if fast_handoff:
            end_geom = curr_geom
            self._fade_out_anim.setDuration(140)
            self._hide_geom_anim.setDuration(140)
        else:
            end_geom = QRect(curr_geom.x(), curr_geom.y() - 20, curr_geom.width(), curr_geom.height())
            self._fade_out_anim.setDuration(MOTION["fade_out_ms"])
            self._hide_geom_anim.setDuration(210)

        self._fade_out_anim.setStartValue(self.windowOpacity())
        self._fade_out_anim.setEndValue(0.0)
        self._hide_geom_anim.setStartValue(curr_geom)
        self._hide_geom_anim.setEndValue(end_geom)
        self.hide_anim_group.start()

    def _on_hidden_finished(self):
        if self.awaiting_confirmation:
            return
        self.hide()
        self.pulse_dot.stop_animation()
        if self.rgb_timer.isActive():
            self.rgb_timer.stop()
        if self.thought_render_timer.isActive():
            self.thought_render_timer.stop()
        self._pending_thought_text = None
        self._current_thought_text = ""
        self._raw_detail_text = ""
        self._last_raw_action = ""
        self._session_thought_floor = 0
        self._completion_wave = -1.0
        self._beam_phase = 0.0
        self._win32_interactive = None
        self.last_status = None
        self.current_step = -1
        self.detail_pill.clear()
        self.detail_pill.hide()
        self.obs_label.setText("")
        self.obs_card.hide()
        self.thought_viewer.set_markdown_content("", self.font_eng, 12, ACCENT_PALETTE["idle"])
        self.thought_viewer.reset_scroll_lock()
        self.reset_island_style()

    def resolve_action_display(self, action_raw: str):
        action_map = {
            "THINKING": ("Thinking", "thinking"),
            "search_actions": ("Web Search", "search"),
            "deep_research": ("Deep Research", "deep_task"),
            "email_action": ("Gmail", "confirm_email"),
            "whatsapp_action": ("WhatsApp", "confirm_whatsapp"),
            "telegram_action": ("Telegram", "confirm_telegram"),
            "image_command": ("Image Studio", "image_gen"),
            "clipboard_action": ("Clipboard", "clipboard"),
            "file_operations": ("Files & Code", "file_ops"),
            "file_transfer_action": ("Wi-Fi Transfer", "file_transfer"),
            "mobile_action": ("Mobile Bridge", "mobile"),
            "gui_controller": ("Screen Control", "agentic_gui"),
            "screen_canvas": ("Visual Studio", "image_gen"),
            "system_controller": ("System Control", "workspace"),
            "memory_actions": ("Memory Graph", "memory"),
            "calendar_action": ("Calendar", "calendar"),
            "execute_terminal_command": ("Terminal", "terminal"),
            "run_python_code": ("Python Engine", "python"),
            "ABORT": ("Task Aborted", "deep_task"),
        }

        if not action_raw:
            return "Thinking", "thinking"

        parts = [p.strip() for p in str(action_raw).split("|") if p.strip()]
        if not parts:
            return "Executing", "thinking"

        primary = parts[0]
        base_title, act_type = action_map.get(primary, (primary.replace("_", " ").title(), "thinking"))
        if len(parts) > 1:
            base_title = f"{base_title} +{len(parts) - 1}"
        return base_title, act_type

    _FENCE_LINE_RE = re.compile(r"(?m)^[ \t]*```([a-zA-Z0-9_+#.-]*)[ \t\r]*$")
    _TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
    _TABLE_SEP_RE = re.compile(r"^\s*\|(?=[\s:|\-]*-)[\s:|\-]+\|\s*$")

    def _trim_thought_safely(self, text: str) -> str:
        if len(text) <= self.MAX_THOUGHT_CHARS:
            return text

        excess = len(text) - self.MAX_THOUGHT_CHARS
        newline_pos = text.find("\n", excess)
        if newline_pos == -1:
            return "...\n" + text[-self.MAX_THOUGHT_CHARS:].lstrip("\r\n")
        cutoff = newline_pos + 1

        prefix = text[:cutoff]
        tail = text[cutoff:].strip("\r\n")
        if not tail:
            return "...\n" + text[-self.MAX_THOUGHT_CHARS:].lstrip("\r\n")

        fence_matches = list(self._FENCE_LINE_RE.finditer(prefix))
        if len(fence_matches) % 2 == 1:
            first_nl = tail.find("\n")
            first_line = (tail if first_nl == -1 else tail[:first_nl]).strip()
            if first_line == "```":
                if first_nl == -1:
                    return "...\n"
                tail = tail[first_nl + 1:].strip("\r\n")
                if not tail:
                    return "...\n"
            else:
                lang_token = (fence_matches[-1].group(1) or "").strip()
                return f"...\n```{lang_token}\n{tail}"

        first_nl = tail.find("\n")
        first_line = (tail if first_nl == -1 else tail[:first_nl]).strip()
        if first_line.startswith("|"):
            second_line = ""
            if first_nl != -1:
                second_nl = tail.find("\n", first_nl + 1)
                second_line = (
                    tail[first_nl + 1:] if second_nl == -1 else tail[first_nl + 1:second_nl]
                ).strip()

            if not self._TABLE_SEP_RE.match(second_line):
                prev_chunk = prefix.rstrip("\r\n")
                table_prefix_lines = []
                pos = len(prev_chunk)
                while pos > 0:
                    nl = prev_chunk.rfind("\n", 0, pos)
                    line_str = prev_chunk[nl + 1:pos].strip()
                    if self._TABLE_ROW_RE.match(line_str):
                        table_prefix_lines.append(line_str)
                        pos = nl
                    else:
                        break

                if table_prefix_lines:
                    table_prefix_lines.reverse()
                    if self._TABLE_SEP_RE.match(first_line):
                        header_line = table_prefix_lines[0]
                        return f"...\n{header_line}\n{tail}"
                    if len(table_prefix_lines) >= 2 and self._TABLE_SEP_RE.match(table_prefix_lines[1]):
                        header_line = table_prefix_lines[0]
                        sep_line = table_prefix_lines[1]
                        return f"...\n{header_line}\n{sep_line}\n{tail}"

        return "...\n" + tail

    def process_status_update(self, status):
        if not isinstance(status, dict):
            return

        def _safe_str(v):
            if v is None:
                return ""
            return v if isinstance(v, str) else str(v)

        def _safe_int(v, default=0):
            try:
                return int(v) if v is not None else default
            except (ValueError, TypeError):
                return default

        step = _safe_int(status.get("step"), 0)
        action = _safe_str(status.get("action"))
        thought = _safe_str(status.get("thought"))
        tokens = _safe_int(status.get("tokens"), 0)

        if step == 0 and action in ["idle", ""] and "Initialized" in thought:
            self.reset_island_style()
            self.thought_viewer.reset_scroll_lock()
            return

        if self.awaiting_confirmation:
            self.token_label.setText(f"{self.format_tokens(tokens)} tok")
            if step > 0 and self.current_step != step:
                self.phase_label.setText(f"Step {step:02}")
                self.current_step = step
            if thought:
                clean_thought = self._trim_thought_safely(thought.strip())
                self._current_thought_text = clean_thought
                self._pending_thought_text = None
                self.render_thought_now()
                self.show_panel()
            return

        action_detail = _safe_str(status.get("action_detail"))
        observation = _safe_str(status.get("observation"))
        status_sig = (step, action, action_detail, observation, tokens, len(thought), thought[-64:] if thought else "")

        if status_sig == self.last_status:
            if self.isVisible() and step == 0:
                self.hide_timer.start(2400)
            return

        self.last_status = status_sig

        was_visible = self.isVisible()
        is_task_complete = (step == 0)
        step_changed = (not is_task_complete) and (self.current_step != step)
        action_changed = (action != self._last_raw_action)
        self._last_raw_action = action

        if not is_task_complete:
            if self.typing_popup is not None and self.typing_popup.isVisible():
                self.typing_popup.hide_popup(immediate=False, stop_tts=False)
        else:
            if (
                self.typing_popup is not None
                and self.typing_popup.isVisible()
                and not self.typing_popup.is_fading_out
            ):
                self.current_step = -1
                self.last_tag_text = ""
                self._session_thought_floor = 0
                self.hide_timer.stop()
                if self.isVisible():
                    self.hide_panel(fast_handoff=True)
                return

        formatted_tokens = self.format_tokens(tokens)
        self.token_label.setText(f"{formatted_tokens} tok")

        if is_task_complete:
            self.current_step = -1
            self.last_tag_text = ""
            self.current_action_type = "done"
            self._completion_wave = 0.0
            self._session_thought_floor = 0
            self._invalidate_height_cache()
        self.start_pulse_animation()

        if is_task_complete:
            self.phase_label.setText("Done")
            self.status_tag.setText("Task Completed")
            self._raw_detail_text = ""
            self.detail_pill.hide()
        else:
            base_text, self.current_action_type = self.resolve_action_display(action)
            self.status_tag.setText(base_text)

            clean_detail = action_detail.strip()
            if clean_detail and action != "THINKING":
                if clean_detail != self._raw_detail_text or not self.detail_pill.isVisible():
                    self._raw_detail_text = clean_detail
                    fm = QFontMetrics(self.detail_pill.font())
                    max_detail_w = max(110, self.user_width - 376)
                    elided_detail = fm.elidedText(clean_detail, Qt.ElideRight, max_detail_w)
                    self.detail_pill.setText(elided_detail)
                    self.detail_pill.show()
            else:
                self._raw_detail_text = ""
                self.detail_pill.clear()
                self.detail_pill.hide()

            if step_changed:
                self.thought_viewer.reset_scroll_lock()
                self._invalidate_height_cache()
                self.phase_label.setText(f"Step {step:02}")
                self.current_step = step

        self._apply_state_chrome(self.current_action_type)
        self.pulse_dot.set_state(self.current_rgb, self.gradient_phase, self._orb_mode())

        obs_changed = False
        if observation and not is_task_complete:
            clean_obs = observation.replace("Observation:", "").strip()
            if len(clean_obs) > 155:
                clean_obs = clean_obs[:152] + "..."

            if self.obs_label.text() != clean_obs or not self.obs_card.isVisible():
                self.obs_label.setText(clean_obs)
                self.obs_card.set_accent(self.current_rgb, tuple(tuple(col) for col in self.current_tri))
                self.obs_card.show()
                obs_changed = True
        else:
            if self.obs_card.isVisible():
                self.obs_label.setText("")
                self.obs_card.hide()
                obs_changed = True

        if obs_changed:
            self._invalidate_height_cache()

        immediate_flush = (
            (not was_visible)
            or is_task_complete
            or step_changed
            or action_changed
            or obs_changed
        )

        if immediate_flush:
            if self.thought_render_timer.isActive():
                self.thought_render_timer.stop()
            self._pending_thought_text = None
            clean_thought = self._trim_thought_safely(thought.strip()) if thought else ""
            if clean_thought != self._current_thought_text or not was_visible:
                self._current_thought_text = clean_thought
                self.render_thought_now()
            self.show_panel(animate=True)
        else:
            self.schedule_thought_render(thought if thought else "")

        if is_task_complete:
            self.hide_timer.start(2400)
        else:
            self.hide_timer.stop()


def run_panel():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    panel = AgentPanel()
    sys.exit(app.exec_())


if __name__ == "__main__":
    run_panel()