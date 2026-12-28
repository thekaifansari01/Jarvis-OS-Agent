import ctypes
import hashlib
import html
import json
import math
import os
import platform
import re
import sys
import time
from collections import OrderedDict
from ctypes import wintypes

from PyQt5.QtCore import QByteArray, QPointF, QRect, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QRegion,
    QTextDocument,
)
from PyQt5.QtWidgets import QApplication, QWidget

try:
    from PyQt5.QtSvg import QSvgRenderer
except Exception:
    QSvgRenderer = None

try:
    from ..core.FontRegistry import get_code_font, get_ui_font, install_substitutions
except Exception:
    def install_substitutions():
        pass

    def get_ui_font():
        return "Segoe UI"

    def get_code_font():
        return "Consolas"


_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000
_LWA_ALPHA = 0x00000002
_SRCCOPY = 0x00CC0020
_WDA_NONE = 0x00000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_GA_ROOTOWNER = 3
_DWMWA_EXTENDED_FRAME_BOUNDS = 9

_VK_CONTROL = 0x11
_VK_SHIFT = 0x10
_VK_ESCAPE = 0x1B
_VK_X = 0x58

_STANDALONE_ZMQ_ADDR = "tcp://127.0.0.1:5560"
_WATCH_TICK_MS = 45
_FADE_OUT_S = 0.28
_DEFAULT_TWEEN_S = 0.28
_LASER_DISSOLVE_S = 0.36
_TIMER_DONE_GLOW_S = 6.0
_MAX_PIXMAP_CACHE = 48

_SPRING_SCALAR_KEYS = frozenset({
    "x", "y", "w", "h", "r", "rx", "ry",
    "from_x", "from_y", "to_x", "to_y",
    "value", "opacity", "stroke_width", "font_size", "radius", "dim_opacity",
})
_POS_SPRING_KEYS = frozenset({
    "x", "y", "w", "h", "r", "rx", "ry", "from_x", "from_y", "to_x", "to_y", "bbox",
})
_TWEEN_COLOR_KEYS = frozenset({
    "color", "bg_color", "border_color", "text_color", "title_color", "fill",
})
_COORD_ALIAS_MAP = {
    "x1": "from_x",
    "y1": "from_y",
    "x2": "to_x",
    "y2": "to_y",
}

class _MARGINS(ctypes.Structure):
    _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


_USER32 = None
_GDI32 = None
_DWMAPI = None
_WINMM = None
if platform.system() == "Windows":
    try:
        _USER32 = ctypes.WinDLL("user32", use_last_error=True)
        _USER32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        _USER32.GetWindowLongW.restype = ctypes.c_long
        _USER32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        _USER32.SetWindowLongW.restype = ctypes.c_long
        _USER32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
        _USER32.SetLayeredWindowAttributes.restype = wintypes.BOOL
        _USER32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        _USER32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        _USER32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        _USER32.GetWindowDisplayAffinity.restype = wintypes.BOOL
        _USER32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        _USER32.SetWindowPos.restype = wintypes.BOOL
        _USER32.GetForegroundWindow.argtypes = []
        _USER32.GetForegroundWindow.restype = wintypes.HWND
        _USER32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        _USER32.GetAncestor.restype = wintypes.HWND
        _USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        _USER32.GetWindowRect.restype = wintypes.BOOL
        _USER32.IsWindow.argtypes = [wintypes.HWND]
        _USER32.IsWindow.restype = wintypes.BOOL
        _USER32.IsWindowVisible.argtypes = [wintypes.HWND]
        _USER32.IsWindowVisible.restype = wintypes.BOOL
        _USER32.IsIconic.argtypes = [wintypes.HWND]
        _USER32.IsIconic.restype = wintypes.BOOL
        _USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        _USER32.GetAsyncKeyState.restype = ctypes.c_short
        _USER32.GetDC.argtypes = [wintypes.HWND]
        _USER32.GetDC.restype = wintypes.HDC
        _USER32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        _USER32.ReleaseDC.restype = ctypes.c_int
        _USER32.ValidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
        _USER32.ValidateRect.restype = wintypes.BOOL
        _USER32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        _USER32.GetClientRect.restype = wintypes.BOOL
    except Exception:
        _USER32 = None

    try:
        _GDI32 = ctypes.WinDLL("gdi32", use_last_error=True)
        _GDI32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        _GDI32.CreateCompatibleDC.restype = wintypes.HDC
        _GDI32.DeleteDC.argtypes = [wintypes.HDC]
        _GDI32.DeleteDC.restype = wintypes.BOOL
        _GDI32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        _GDI32.CreateDIBSection.restype = wintypes.HBITMAP
        _GDI32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        _GDI32.SelectObject.restype = wintypes.HGDIOBJ
        _GDI32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        _GDI32.DeleteObject.restype = wintypes.BOOL
        _GDI32.BitBlt.argtypes = [
            wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
        ]
        _GDI32.BitBlt.restype = wintypes.BOOL
    except Exception:
        _GDI32 = None

    try:
        _DWMAPI = ctypes.WinDLL("dwmapi", use_last_error=True)
        _DWMAPI.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(_MARGINS)]
        _DWMAPI.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
        _DWMAPI.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        _DWMAPI.DwmGetWindowAttribute.restype = ctypes.c_long
        _DWMAPI.DwmFlush.argtypes = []
        _DWMAPI.DwmFlush.restype = ctypes.c_long
    except Exception:
        _DWMAPI = None

    try:
        _WINMM = ctypes.WinDLL("winmm", use_last_error=True)
        _WINMM.timeBeginPeriod.argtypes = [wintypes.UINT]
        _WINMM.timeBeginPeriod.restype = wintypes.UINT
        _WINMM.timeEndPeriod.argtypes = [wintypes.UINT]
        _WINMM.timeEndPeriod.restype = wintypes.UINT
    except Exception:
        _WINMM = None

_NAMED_COLORS = {
    "cyan": (0, 212, 255),
    "sky": (56, 189, 248),
    "blue": (29, 107, 255),
    "cobalt": (29, 107, 255),
    "indigo": (99, 102, 241),
    "violet": (124, 108, 246),
    "purple": (168, 85, 247),
    "lavender": (196, 181, 253),
    "pink": (244, 114, 182),
    "rose": (251, 113, 133),
    "red": (248, 113, 113),
    "coral": (248, 113, 113),
    "orange": (251, 146, 60),
    "amber": (245, 158, 11),
    "yellow": (250, 204, 21),
    "gold": (250, 204, 21),
    "green": (52, 211, 153),
    "emerald": (16, 185, 129),
    "mint": (52, 211, 153),
    "teal": (20, 184, 166),
    "white": (248, 250, 252),
    "slate": (148, 163, 184),
    "gray": (148, 163, 184),
    "grey": (148, 163, 184),
    "black": (10, 12, 18),
}

_SVG_SCRIPT_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|audio|video)\b[^>]*>.*?<\s*/\s*(?:script|foreignObject|iframe|object|embed|audio|video)\s*>",
    re.IGNORECASE | re.DOTALL,
)
_SVG_SELFCLOSE_BAD_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|image)\b[^>]*/>",
    re.IGNORECASE,
)
_SVG_OPEN_BAD_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|image)\b[^>]*>",
    re.IGNORECASE,
)
_SVG_EVENT_ATTR_RE = re.compile(
    r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
    re.IGNORECASE,
)
_SVG_EXT_HREF_RE = re.compile(
    r"(?:xlink:)?href\s*=\s*([\"'])\s*(?:javascript:|https?:|file:|data:)[^\"']*\1",
    re.IGNORECASE,
)
_SVG_URL_EXT_RE = re.compile(
    r"url\(\s*[\"']?\s*(?:https?:|file:|javascript:)[^)]*\)",
    re.IGNORECASE,
)


def _sanitize_svg_markup(raw_svg: str) -> str:
    s = str(raw_svg or "").strip()
    if not s or "<svg" not in s.lower():
        return ""
    s = _SVG_SCRIPT_RE.sub("", s)
    s = _SVG_SELFCLOSE_BAD_RE.sub("", s)
    s = _SVG_OPEN_BAD_RE.sub("", s)
    s = _SVG_EVENT_ATTR_RE.sub("", s)
    s = _SVG_EXT_HREF_RE.sub("", s)
    s = _SVG_URL_EXT_RE.sub("none", s)
    return s.strip()


def _parse_color(value, default=(0, 212, 255), alpha_override=None) -> QColor:
    if isinstance(value, QColor) and value.isValid():
        c = QColor(value)
        if alpha_override is not None:
            c.setAlpha(max(0, min(255, int(alpha_override))))
        return c

    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            r = max(0, min(255, int(value[0])))
            g = max(0, min(255, int(value[1])))
            b = max(0, min(255, int(value[2])))
            a = max(0, min(255, int(value[3]))) if len(value) >= 4 else 255
            if alpha_override is not None:
                a = max(0, min(255, int(alpha_override)))
            return QColor(r, g, b, a)
        except (ValueError, TypeError):
            pass

    if isinstance(value, str):
        s = value.strip()
        low = s.lower()
        if low in _NAMED_COLORS:
            r, g, b = _NAMED_COLORS[low]
            a = 255 if alpha_override is None else max(0, min(255, int(alpha_override)))
            return QColor(r, g, b, a)
        if s.startswith("#"):
            qc = QColor(s)
            if qc.isValid():
                if alpha_override is not None:
                    qc.setAlpha(max(0, min(255, int(alpha_override))))
                return qc
        qc = QColor(s)
        if qc.isValid():
            if alpha_override is not None:
                qc.setAlpha(max(0, min(255, int(alpha_override))))
            return qc

    r, g, b = default[0], default[1], default[2]
    a = default[3] if len(default) >= 4 else 255
    if alpha_override is not None:
        a = max(0, min(255, int(alpha_override)))
    return QColor(r, g, b, a)


def _color_key(c: QColor) -> tuple:
    return (c.red(), c.green(), c.blue(), c.alpha())


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    tc = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * tc)),
        int(round(c1.green() + (c2.green() - c1.green()) * tc)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * tc)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * tc)),
    )


def _ease_out_cubic(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def _ease_in_cubic(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * t


def _ease_out_back(t: float, overshoot: float = 1.25) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    c3 = overshoot + 1.0
    u = t - 1.0
    return 1.0 + c3 * (u * u * u) + overshoot * (u * u)


def _step_critical_spring(pos: float, vel: float, target: float, omega: float, dt: float) -> tuple:
    disp = pos - target
    exp_f = math.exp(-omega * dt)
    tmp = vel + omega * disp
    new_disp = exp_f * (disp + tmp * dt)
    new_vel = exp_f * (vel - omega * tmp * dt)
    return target + new_disp, new_vel


def _clamp_f(val, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(val)))
    except (ValueError, TypeError):
        return default


def _try_float(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _format_rolled_number(val: float, target: float) -> str:
    if abs(target - round(target)) < 1e-4:
        return f"{int(round(val)):,}"
    return f"{val:,.2f}"


def _make_stroke_pen(color: QColor, width: float, dashed: bool = False, animated_dash: bool = False, phase: float = 0.0) -> QPen:
    pen = QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    if dashed or animated_dash:
        pen.setDashPattern([6.5, 4.5])
        if animated_dash:
            pen.setDashOffset(-phase * 14.0)
    return pen


def _draw_spark(painter: QPainter, pt: QPointF, col: QColor, alpha: float, radius: float = 3.5):
    if alpha <= 0.02:
        return
    glow = QRadialGradient(pt, radius * 3.4)
    glow.setColorAt(0.0, QColor(255, 255, 255, int(240 * alpha)))
    glow.setColorAt(0.35, QColor(col.red(), col.green(), col.blue(), int(170 * alpha)))
    glow.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(glow)
    painter.drawEllipse(pt, radius * 3.4, radius * 3.4)
    painter.setBrush(QColor(255, 255, 255, int(250 * alpha)))
    painter.drawEllipse(pt, radius * 0.65, radius * 0.65)


def _draw_corner_brackets(painter: QPainter, rect: QRectF, arm: float, color: QColor, width: float, radius: float):
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    max_arm = min(rect.width() * 0.38, rect.height() * 0.38)
    a = min(max(arm, radius + 5.0), max_arm)
    if a < 3.0:
        return
    r = min(radius, max(0.0, a - 1.5))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

    for pts in (
        ((x1, y1 + a), (x1, y1 + r), (x1, y1), (x1 + r, y1), (x1 + a, y1)),
        ((x2 - a, y1), (x2 - r, y1), (x2, y1), (x2, y1 + r), (x2, y1 + a)),
        ((x1, y2 - a), (x1, y2 - r), (x1, y2), (x1 + r, y2), (x1 + a, y2)),
        ((x2 - a, y2), (x2 - r, y2), (x2, y2), (x2, y2 - r), (x2, y2 - a)),
    ):
        p = QPainterPath()
        p.moveTo(pts[0][0], pts[0][1])
        p.lineTo(pts[1][0], pts[1][1])
        p.quadTo(pts[2][0], pts[2][1], pts[3][0], pts[3][1])
        p.lineTo(pts[4][0], pts[4][1])
        painter.drawPath(p)


def _subpath_by_length(full_path: QPainterPath, drawn_len: float, total_len: float, segments: int = 72) -> tuple:
    if drawn_len <= 0.5 or total_len <= 0.5:
        p0 = full_path.pointAtPercent(0.0)
        return QPainterPath(p0), p0
    if drawn_len >= total_len - 0.5:
        return full_path, full_path.pointAtPercent(1.0)
    n = max(12, min(segments, int(math.ceil(drawn_len / 5.0))))
    sub = QPainterPath(full_path.pointAtPercent(0.0))
    last_pt = full_path.pointAtPercent(0.0)
    for i in range(1, n + 1):
        d = drawn_len * (i / float(n))
        u = full_path.percentAtLength(min(total_len, d))
        last_pt = full_path.pointAtPercent(min(1.0, max(0.0, u)))
        sub.lineTo(last_pt)
    return sub, last_pt


class _StandaloneCanvasZmqThread(QThread):
    canvas_event_received = pyqtSignal(dict)

    def __init__(self, address: str = _STANDALONE_ZMQ_ADDR):
        super().__init__()
        self._address = str(address or _STANDALONE_ZMQ_ADDR)
        self._running = True

    def stop(self):
        self._running = False
        self.wait(400)

    def run(self):
        try:
            import zmq
        except Exception:
            return

        ctx = zmq.Context()
        sock = ctx.socket(zmq.SUB)
        sock.setsockopt(zmq.LINGER, 0)
        try:
            sock.connect(self._address)
            sock.setsockopt_string(zmq.SUBSCRIBE, "SCREEN_CANVAS")
        except Exception:
            try:
                sock.close()
                ctx.term()
            except Exception:
                pass
            return

        poller = zmq.Poller()
        poller.register(sock, zmq.POLLIN)

        while self._running:
            try:
                socks = dict(poller.poll(20))
                if sock in socks and socks[sock] == zmq.POLLIN:
                    for _ in range(100):
                        if not self._running:
                            break
                        try:
                            msg = sock.recv_string(flags=zmq.NOBLOCK)
                            if " " not in msg:
                                continue
                            _, raw_json = msg.split(" ", 1)
                            payload = json.loads(raw_json)
                            if isinstance(payload, dict):
                                self.canvas_event_received.emit(payload)
                        except zmq.Again:
                            break
                        except Exception:
                            break
            except Exception:
                pass

        try:
            sock.close()
            ctx.term()
        except Exception:
            pass


class ScreenCanvasOverlay(QWidget):
    user_canvas_changed = pyqtSignal(dict)

    def __init__(self, embedded: bool = False, standalone_addr: str = _STANDALONE_ZMQ_ADDR):
        super().__init__()
        self._embedded = bool(embedded)
        self._cleaned = False
        self._win32_applied_hwnd = 0
        self._win32_capture_excluded = None
        self._affinity_retries = 0
        self._affinity_err_logged = False
        self._exclude_from_capture = True
        self._canvas_visible = True
        self._winmm_active = False
        self._use_dwm_surface = bool(_USER32 is not None and _GDI32 is not None and _DWMAPI is not None)
        self._dwm_mem_dc = None
        self._dwm_hbmp = None
        self._dwm_old_obj = None
        self._dwm_bits = None
        self._dwm_img = None
        self._dwm_size = (0, 0)
        self._win32_surface_dirty_full = True

        install_substitutions()
        self._ui_font_fam = get_ui_font()
        self._code_font_fam = get_code_font()

        self._items = OrderedDict()
        self._svg_cache = {}
        self._render_cache = OrderedDict()
        self._last_bounds = {}
        self._last_item_rects = {}
        self._frame_tag_rects = []
        self._frame_occupied_rects = []
        self._frame_floating_rects = []
        self._id_counter = 0
        self._phase = 0.0
        self._last_tick = time.perf_counter()

        self._primary_geom = QRect(0, 0, 1920, 1080)
        self._virtual_geom = QRect(0, 0, 1920, 1080)
        self._using_virtual_span = False
        self._fg_hwnd = 0
        self._esc_was_down = False
        self._esc_last_tap = 0.0
        self._panic_was_down = False
        self._force_full_repaint = True

        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.PreciseTimer)
        self._anim_timer.setInterval(self._detect_frame_interval_ms())
        self._anim_timer.timeout.connect(self._on_tick)

        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.timeout.connect(self._on_ttl_wakeup)

        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(_WATCH_TICK_MS)
        self._watch_timer.timeout.connect(self._on_watch_tick)

        self._zmq_thread = None
        self._init_ui()

        if not self._embedded:
            self._zmq_thread = _StandaloneCanvasZmqThread(address=standalone_addr)
            self._zmq_thread.canvas_event_received.connect(self.process_canvas_event)
            self._zmq_thread.start()

    @staticmethod
    def _detect_frame_interval_ms() -> int:
        try:
            sc = QApplication.primaryScreen()
            hz = float(sc.refreshRate()) if sc is not None else 60.0
            if hz < 50.0 or hz > 240.0:
                hz = 60.0
            hz = min(144.0, hz)
            return max(7, min(16, int(round(1000.0 / hz))))
        except Exception:
            return 16

    def _primary_dpr(self) -> float:
        sc = QApplication.primaryScreen()
        if sc is not None:
            return max(1.0, float(sc.devicePixelRatio()))
        return max(1.0, float(self.devicePixelRatioF()))

    def _set_high_res_timer(self, active: bool):
        if _WINMM is None:
            return
        if active and not self._winmm_active:
            try:
                _WINMM.timeBeginPeriod(1)
                self._winmm_active = True
            except Exception:
                pass
        elif not active and self._winmm_active:
            try:
                _WINMM.timeEndPeriod(1)
            except Exception:
                pass
            self._winmm_active = False

    def _flush_hotkey_latches(self):
        if _USER32 is None:
            return
        try:
            _USER32.GetAsyncKeyState(_VK_ESCAPE)
            _USER32.GetAsyncKeyState(_VK_X)
        except Exception:
            pass
        self._esc_was_down = False
        self._esc_last_tap = 0.0
        self._panic_was_down = False

    def _init_ui(self):
        self.setWindowTitle("JarvisScreenCanvas")
        self.setObjectName("JarvisScreenCanvas")
        if self._use_dwm_surface:
            self.setWindowFlags(
                Qt.FramelessWindowHint
                | Qt.WindowStaysOnTopHint
                | Qt.Tool
                | Qt.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WA_PaintOnScreen, True)
            self.setAttribute(Qt.WA_NoSystemBackground, True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        else:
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

    def paintEngine(self):
        if self._use_dwm_surface:
            return None
        return super().paintEngine()

    def _release_dwm_buffer(self):
        if _GDI32 is not None:
            if self._dwm_mem_dc and self._dwm_old_obj:
                try:
                    _GDI32.SelectObject(self._dwm_mem_dc, self._dwm_old_obj)
                except Exception:
                    pass
            if self._dwm_hbmp:
                try:
                    _GDI32.DeleteObject(self._dwm_hbmp)
                except Exception:
                    pass
            if self._dwm_mem_dc:
                try:
                    _GDI32.DeleteDC(self._dwm_mem_dc)
                except Exception:
                    pass
        self._dwm_mem_dc = None
        self._dwm_hbmp = None
        self._dwm_old_obj = None
        self._dwm_bits = None
        self._dwm_img = None
        self._dwm_size = (0, 0)
        self._win32_surface_dirty_full = True

    def _ensure_dwm_buffer(self, hwnd_val: int, hdc):
        rect = wintypes.RECT()
        if _USER32.GetClientRect(wintypes.HWND(hwnd_val), ctypes.byref(rect)):
            phys_w = max(1, int(rect.right - rect.left))
            phys_h = max(1, int(rect.bottom - rect.top))
        else:
            dpr = self._primary_dpr()
            phys_w = max(1, int(round(self.width() * dpr)))
            phys_h = max(1, int(round(self.height() * dpr)))

        if self._dwm_size == (phys_w, phys_h) and self._dwm_img is not None and self._dwm_mem_dc and self._dwm_bits and self._dwm_bits.value:
            return phys_w, phys_h

        self._release_dwm_buffer()
        mem_dc = _GDI32.CreateCompatibleDC(hdc)
        if not mem_dc:
            return 0, 0
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = phys_w
        bmi.biHeight = -phys_h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = _GDI32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            _GDI32.DeleteDC(mem_dc)
            return 0, 0
        old_obj = _GDI32.SelectObject(mem_dc, hbmp)
        img = QImage(phys_w, phys_h, QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(phys_w / float(max(1, self.width())))
        img.fill(0)

        self._dwm_mem_dc = mem_dc
        self._dwm_hbmp = hbmp
        self._dwm_old_obj = old_obj
        self._dwm_bits = bits
        self._dwm_img = img
        self._dwm_size = (phys_w, phys_h)
        self._win32_surface_dirty_full = True
        return phys_w, phys_h

    def _needs_virtual_span(self) -> bool:
        screens = QApplication.screens()
        if len(screens) <= 1:
            return False
        pw = max(1.0, float(self._primary_geom.width()))
        ph = max(1.0, float(self._primary_geom.height()))
        dpr = self._primary_dpr()
        for it in self._items.values():
            cm = it.get("coord_mode", "px")
            if cm == "norm":
                for k in ("x", "from_x", "to_x", "y", "from_y", "to_y"):
                    v = _try_float(it.get(k))
                    if v is not None and (v < -10.0 or v > 1010.0):
                        return True
            else:
                ss = it.get("screen_size")
                sx = (pw / float(ss[0])) if (ss and len(ss) == 2 and ss[0] > 0) else (1.0 / dpr)
                sy = (ph / float(ss[1])) if (ss and len(ss) == 2 and ss[1] > 0) else (1.0 / dpr)
                for k in ("x", "from_x", "to_x"):
                    v = _try_float(it.get(k))
                    if v is not None:
                        lx = v * sx
                        if lx < -20.0 or lx > pw + 20.0:
                            return True
                for k in ("y", "from_y", "to_y"):
                    v = _try_float(it.get(k))
                    if v is not None:
                        ly = v * sy
                        if ly < -20.0 or ly > ph + 20.0:
                            return True
                bb = it.get("bbox")
                if isinstance(bb, (list, tuple)) and len(bb) == 4:
                    try:
                        if float(bb[0]) * sx < -20.0 or float(bb[2]) * sx > pw + 20.0:
                            return True
                        if float(bb[1]) * sy < -20.0 or float(bb[3]) * sy > ph + 20.0:
                            return True
                    except (ValueError, TypeError):
                        pass
        return False

    def _sync_screen_geometry(self):
        primary = QApplication.primaryScreen()
        screens = QApplication.screens()
        if primary is not None:
            self._primary_geom = primary.geometry()
        if screens:
            vrect = QRect(screens[0].geometry())
            for sc in screens[1:]:
                vrect = vrect.united(sc.geometry())
            self._virtual_geom = vrect
        elif primary is not None:
            self._virtual_geom = QRect(self._primary_geom)

        use_virtual = self._needs_virtual_span()
        target_geom = self._virtual_geom if use_virtual else self._primary_geom
        self._using_virtual_span = use_virtual

        if self.geometry() != target_geom:
            self.setGeometry(target_geom)
            self._svg_cache.clear()
            self._render_cache.clear()
            self._last_bounds.clear()
            self._last_item_rects.clear()
            self._force_full_repaint = True
            self._win32_surface_dirty_full = True

        self._anim_timer.setInterval(self._detect_frame_interval_ms())

    def _primary_offset_local(self):
        g = self.geometry()
        return (
            float(self._primary_geom.x() - g.x()),
            float(self._primary_geom.y() - g.y()),
        )

    def _primary_bounds_local(self) -> QRectF:
        ox, oy = self._primary_offset_local()
        return QRectF(ox, oy, max(1.0, float(self._primary_geom.width())), max(1.0, float(self._primary_geom.height())))

    def _apply_win32_flags(self, force_affinity: bool = False) -> bool:
        if _USER32 is None:
            return True
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return False
            h_win = wintypes.HWND(hwnd)
            need_style = hwnd != self._win32_applied_hwnd
            target_aff = _WDA_EXCLUDEFROMCAPTURE if self._exclude_from_capture else _WDA_NONE

            if need_style:
                ex_style = _USER32.GetWindowLongW(h_win, _GWL_EXSTYLE)
                new_style = (
                    ex_style
                    | _WS_EX_NOACTIVATE
                    | _WS_EX_TRANSPARENT
                    | _WS_EX_TOOLWINDOW
                )
                if self._use_dwm_surface:
                    new_style |= _WS_EX_LAYERED
                if new_style != ex_style:
                    _USER32.SetWindowLongW(h_win, _GWL_EXSTYLE, new_style)
                if self._use_dwm_surface:
                    _USER32.SetLayeredWindowAttributes(h_win, 0, 255, _LWA_ALPHA)
                    margins = _MARGINS(-1, -1, -1, -1)
                    _DWMAPI.DwmExtendFrameIntoClientArea(h_win, ctypes.byref(margins))
                _USER32.SetWindowPos(
                    h_win,
                    wintypes.HWND(_HWND_TOPMOST),
                    0, 0, 0, 0,
                    _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
                )
                self._win32_applied_hwnd = hwnd
                self._win32_surface_dirty_full = True
            elif force_affinity and self._use_dwm_surface:
                _USER32.SetLayeredWindowAttributes(h_win, 0, 255, _LWA_ALPHA)
                margins = _MARGINS(-1, -1, -1, -1)
                _DWMAPI.DwmExtendFrameIntoClientArea(h_win, ctypes.byref(margins))

            cur_aff = wintypes.DWORD(0xFFFFFFFF)
            got_aff = bool(_USER32.GetWindowDisplayAffinity(h_win, ctypes.byref(cur_aff)))
            already_matches = got_aff and (cur_aff.value == target_aff)

            if force_affinity or need_style or not already_matches or (self._win32_capture_excluded != self._exclude_from_capture):
                ctypes.set_last_error(0)
                ok = bool(_USER32.SetWindowDisplayAffinity(h_win, wintypes.DWORD(target_aff)))
                last_err = ctypes.get_last_error()
                ver_aff = wintypes.DWORD(0xFFFFFFFF)
                ver_ok = bool(_USER32.GetWindowDisplayAffinity(h_win, ctypes.byref(ver_aff)))
                if ok and (not ver_ok or ver_aff.value == target_aff):
                    self._win32_capture_excluded = self._exclude_from_capture
                    self._affinity_retries = 0
                    self._affinity_err_logged = False
                    if _DWMAPI is not None:
                        try:
                            _DWMAPI.DwmFlush()
                        except Exception:
                            pass
                    return True
                self._win32_capture_excluded = None
                if self._affinity_retries < 8 and self.isVisible():
                    self._affinity_retries += 1
                    QTimer.singleShot(30, self._retry_affinity)
                elif not self._affinity_err_logged:
                    self._affinity_err_logged = True
                    try:
                        sys.stderr.write(
                            f"[ScreenCanvasOverlay] SetWindowDisplayAffinity({hex(target_aff)}) failed: win32_err={last_err}\n"
                        )
                        sys.stderr.flush()
                    except Exception:
                        pass
                return False
            return True
        except Exception:
            return False

    def _retry_affinity(self):
        if self._cleaned or not self.isVisible():
            return
        if self._apply_win32_flags(force_affinity=True):
            self._force_full_repaint = True
            self.update()
            self.repaint()

    @staticmethod
    def _get_foreground_hwnd() -> int:
        if _USER32 is None:
            return 0
        try:
            return int(_USER32.GetForegroundWindow() or 0)
        except Exception:
            return 0

    @staticmethod
    def _get_root_owner_hwnd(hwnd: int) -> int:
        if _USER32 is None or not hwnd:
            return 0
        try:
            return int(_USER32.GetAncestor(wintypes.HWND(int(hwnd)), _GA_ROOTOWNER) or 0)
        except Exception:
            return 0

    @staticmethod
    def _get_hwnd_rect_phys(hwnd: int):
        if _USER32 is None or not hwnd:
            return None
        try:
            h_win = wintypes.HWND(int(hwnd))
            if not _USER32.IsWindow(h_win) or not _USER32.IsWindowVisible(h_win) or _USER32.IsIconic(h_win):
                return None
            if _DWMAPI is not None:
                r = wintypes.RECT()
                hr = _DWMAPI.DwmGetWindowAttribute(
                    h_win,
                    wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
                    ctypes.byref(r),
                    ctypes.sizeof(r),
                )
                if hr == 0 and r.right > r.left and r.bottom > r.top:
                    return (int(r.left), int(r.top), int(r.right), int(r.bottom))
            r = wintypes.RECT()
            if _USER32.GetWindowRect(h_win, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
                return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            pass
        return None

    def _item_window_offset(self, item: dict):
        off = item.get("_bind_offset")
        if isinstance(off, (list, tuple)) and len(off) == 2:
            return float(off[0]), float(off[1])
        return 0.0, 0.0

    def showEvent(self, event):
        super().showEvent(event)
        self._affinity_retries = 0
        self._win32_surface_dirty_full = True
        self._apply_win32_flags(force_affinity=True)
        QTimer.singleShot(0, lambda: self._apply_win32_flags(force_affinity=True))

    def _map_xy(self, x, y, coord_mode: str = "px", screen_size=None):
        ox, oy = self._primary_offset_local()
        pw = max(1.0, float(self._primary_geom.width()))
        ph = max(1.0, float(self._primary_geom.height()))
        fx = float(x)
        fy = float(y)
        if coord_mode == "norm":
            return ox + (fx / 1000.0) * pw, oy + (fy / 1000.0) * ph
        if screen_size and len(screen_size) == 2 and screen_size[0] > 0 and screen_size[1] > 0:
            return ox + fx * (pw / float(screen_size[0])), oy + fy * (ph / float(screen_size[1]))
        dpr = self._primary_dpr()
        return ox + fx / dpr, oy + fy / dpr

    def _reverse_map_xy(self, lx: float, ly: float, coord_mode: str = "px", screen_size=None):
        ox, oy = self._primary_offset_local()
        pw = max(1.0, float(self._primary_geom.width()))
        ph = max(1.0, float(self._primary_geom.height()))
        rx = float(lx) - ox
        ry = float(ly) - oy
        if coord_mode == "norm":
            return (rx / pw) * 1000.0, (ry / ph) * 1000.0
        if screen_size and len(screen_size) == 2 and screen_size[0] > 0 and screen_size[1] > 0:
            return rx * (float(screen_size[0]) / pw), ry * (float(screen_size[1]) / ph)
        dpr = self._primary_dpr()
        return rx * dpr, ry * dpr

    def _map_wh(self, rw, rh, coord_mode: str = "px", screen_size=None):
        pw = max(1.0, float(self._primary_geom.width()))
        ph = max(1.0, float(self._primary_geom.height()))
        fw = float(rw)
        fh = float(rh)
        if coord_mode == "norm":
            return (fw / 1000.0) * pw, (fh / 1000.0) * ph
        if screen_size and len(screen_size) == 2 and screen_size[0] > 0 and screen_size[1] > 0:
            return fw * (pw / float(screen_size[0])), fh * (ph / float(screen_size[1]))
        dpr = self._primary_dpr()
        return fw / dpr, fh / dpr

    def _map_scalar(self, val, coord_mode: str = "px", screen_size=None) -> float:
        pw = max(1.0, float(self._primary_geom.width()))
        ph = max(1.0, float(self._primary_geom.height()))
        fv = float(val)
        if coord_mode == "norm":
            return (fv / 1000.0) * min(pw, ph)
        if screen_size and len(screen_size) == 2 and screen_size[0] > 0 and screen_size[1] > 0:
            scale = min(pw / float(screen_size[0]), ph / float(screen_size[1]))
            return fv * scale
        dpr = self._primary_dpr()
        return fv / dpr

    def _monitor_bounds_for_point(self, pt: QPointF) -> QRectF:
        if not self._using_virtual_span:
            return self._primary_bounds_local()
        g = self.geometry()
        gx = int(round(pt.x() + g.x()))
        gy = int(round(pt.y() + g.y()))
        for sc in QApplication.screens():
            sg = sc.geometry()
            if sg.contains(gx, gy):
                return QRectF(
                    float(sg.x() - g.x()),
                    float(sg.y() - g.y()),
                    max(1.0, float(sg.width())),
                    max(1.0, float(sg.height())),
                )
        return self._primary_bounds_local()

    def _clamp_rect_to_primary(self, rect: QRectF, margin: float = 10.0) -> QRectF:
        pb = self._primary_bounds_local()
        r = QRectF(rect)
        max_l = max(pb.left() + margin, pb.right() - r.width() - margin)
        max_t = max(pb.top() + margin, pb.bottom() - r.height() - margin)
        r.moveLeft(max(pb.left() + margin, min(max_l, r.left())))
        r.moveTop(max(pb.top() + margin, min(max_t, r.top())))
        return r

    def _clamp_rect_to_monitor(self, rect: QRectF, margin: float = 10.0) -> QRectF:
        mb = self._monitor_bounds_for_point(rect.center())
        r = QRectF(rect)
        max_l = max(mb.left() + margin, mb.right() - r.width() - margin)
        max_t = max(mb.top() + margin, mb.bottom() - r.height() - margin)
        r.moveLeft(max(mb.left() + margin, min(max_l, r.left())))
        r.moveTop(max(mb.top() + margin, min(max_t, r.top())))
        return r

    def _resolve_anchor_rect(self, anchor: str, box_w: float, box_h: float, margin: float = 28.0) -> QRectF:
        pb = self._primary_bounds_local()
        w = pb.width()
        h = pb.height()
        anc = str(anchor or "").strip().lower()
        if anc == "top_left":
            x, y = margin, margin
        elif anc == "top_center":
            x, y = (w - box_w) * 0.5, margin
        elif anc == "top_right":
            x, y = w - box_w - margin, margin
        elif anc == "center_left":
            x, y = margin, (h - box_h) * 0.5
        elif anc == "center_right":
            x, y = w - box_w - margin, (h - box_h) * 0.5
        elif anc == "bottom_left":
            x, y = margin, h - box_h - margin - 42.0
        elif anc == "bottom_center":
            x, y = (w - box_w) * 0.5, h - box_h - margin - 42.0
        elif anc == "bottom_right":
            x, y = w - box_w - margin, h - box_h - margin - 42.0
        else:
            x, y = (w - box_w) * 0.5, (h - box_h) * 0.5
        r = QRectF(pb.left() + x, pb.top() + y, box_w, box_h)
        return self._clamp_rect_to_primary(r, margin=8.0)

    def _resolve_non_overlapping_anchor_rect(self, anchor: str, box_w: float, box_h: float, margin: float = 28.0) -> QRectF:
        pb = self._primary_bounds_local()
        anc = str(anchor or "center").strip().lower()
        base = self._resolve_anchor_rect(anc, box_w, box_h, margin=margin)
        if not self._frame_floating_rects:
            return base

        gap = 12.0
        cand = QRectF(base)
        is_bottom = anc.startswith("bottom")
        is_right = anc.endswith("right")

        for _ in range(10):
            blocker = None
            for occ in self._frame_floating_rects:
                if cand.adjusted(-4.0, -4.0, 4.0, 4.0).intersects(occ):
                    blocker = occ
                    break
            if blocker is None:
                return cand
            if is_bottom:
                next_y = blocker.top() - box_h - gap
                if next_y >= pb.top() + 10.0:
                    cand.moveTop(next_y)
                else:
                    next_x = (blocker.left() - box_w - gap) if is_right else (blocker.right() + gap)
                    cand.moveLeft(next_x)
                    cand.moveTop(base.top())
            else:
                next_y = blocker.bottom() + gap
                if next_y + box_h <= pb.bottom() - 48.0:
                    cand.moveTop(next_y)
                else:
                    next_x = (blocker.left() - box_w - gap) if is_right else (blocker.right() + gap)
                    cand.moveLeft(next_x)
                    cand.moveTop(base.top())
            cand = self._clamp_rect_to_primary(cand, margin=10.0)

        return cand

    def _resolve_item_rect(self, item: dict, default_w: float = 160.0, default_h: float = 90.0) -> QRectF:
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        dx, dy = self._item_window_offset(item)
        bbox = item.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            x1, y1 = self._map_xy(bbox[0], bbox[1], cm, ss)
            x2, y2 = self._map_xy(bbox[2], bbox[3], cm, ss)
            lx1, rx2 = min(x1, x2), max(x1, x2)
            ty1, by2 = min(y1, y2), max(y1, y2)
            return QRectF(lx1 + dx, ty1 + dy, max(6.0, rx2 - lx1), max(6.0, by2 - ty1))

        if item.get("x") is not None and item.get("y") is not None:
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            lx += dx
            ly += dy
            if item.get("w") is not None and item.get("h") is not None:
                lw, lh = self._map_wh(item["w"], item["h"], cm, ss)
                return QRectF(lx, ly, max(6.0, lw), max(6.0, lh))
            if item.get("r") is not None:
                lr = max(4.0, self._map_scalar(item["r"], cm, ss))
                return QRectF(lx - lr, ly - lr, lr * 2.0, lr * 2.0)
            if item.get("rx") is not None and item.get("ry") is not None:
                lrx, lry = self._map_wh(item["rx"], item["ry"], cm, ss)
                lrx = max(4.0, lrx)
                lry = max(4.0, lry)
                return QRectF(lx - lrx, ly - lry, lrx * 2.0, lry * 2.0)
            return QRectF(lx, ly, default_w, default_h)

        if item.get("w") is not None and item.get("h") is not None:
            lw, lh = self._map_wh(item["w"], item["h"], cm, ss)
        else:
            lw, lh = default_w, default_h
        return self._resolve_anchor_rect(item.get("anchor") or "center", max(20.0, lw), max(20.0, lh))

    def _next_id(self) -> str:
        self._id_counter += 1
        return f"item_{self._id_counter}"

    def _cache_get(self, key):
        val = self._render_cache.get(key)
        if val is not None:
            self._render_cache.move_to_end(key)
        return val

    def _cache_put(self, key, val):
        self._render_cache[key] = val
        self._render_cache.move_to_end(key)
        while len(self._render_cache) > _MAX_PIXMAP_CACHE:
            self._render_cache.popitem(last=False)

    def _evict_item_caches(self, item_id: str):
        for k in [k for k in self._svg_cache.keys() if k[0] == item_id]:
            self._svg_cache.pop(k, None)
        for k in [k for k in self._render_cache.keys() if k[0] == item_id]:
            self._render_cache.pop(k, None)

    def _is_item_hwnd_visible(self, item: dict) -> bool:
        bh = item.get("bind_hwnd")
        if not bh:
            return True
        try:
            target = int(bh)
        except (ValueError, TypeError):
            return True
        if target <= 0:
            return True
        if _USER32 is not None:
            try:
                h_win = wintypes.HWND(target)
                if not _USER32.IsWindow(h_win) or not _USER32.IsWindowVisible(h_win) or _USER32.IsIconic(h_win):
                    return False
            except Exception:
                pass
        fg = self._fg_hwnd
        if fg == 0:
            return True
        if fg == target or fg == self._win32_applied_hwnd:
            return True
        fg_root = self._get_root_owner_hwnd(fg)
        if fg_root and fg_root == target:
            return True
        return False

    def _has_active_spotlight(self, now: float) -> bool:
        for it in self._items.values():
            if it["type"] == "spotlight" and self._is_item_hwnd_visible(it):
                if now >= it.get("_start_at", 0.0):
                    return True
        return False

    def _timer_next_wake_s(self, item: dict, now: float):
        if item["type"] != "widget" or str(item.get("variant") or "").lower() != "timer":
            return None
        if item.get("paused"):
            return None
        if not self._is_item_hwnd_visible(item):
            return None
        start_at = float(item.get("_start_at", item.get("_created_at", 0.0)))
        if now < start_at:
            return max(0.01, start_at - now)
        duration_s = max(1.0, _clamp_f(item.get("duration_s", 60.0), 1.0, 86400.0, 60.0))
        mode = str(item.get("mode") or "down").strip().lower()
        origin = float(item.get("_timer_origin", start_at))
        elapsed = max(0.0, now - origin)
        if mode != "up" and elapsed >= duration_s:
            return None
        step = 0.25 if duration_s <= 30.0 else 0.50
        rem_to_next = step - (elapsed % step)
        return max(0.03, rem_to_next)

    def _item_needs_continuous_anim(self, item: dict, now: float) -> bool:
        if not self._is_item_hwnd_visible(item):
            return False
        if item.get("_removing_at") is not None:
            return True
        start_at = float(item.get("_start_at", item.get("_created_at", 0.0)))
        if now < start_at:
            return False
        if item.get("_springs") or item.get("_color_tweens") or item.get("_row_springs"):
            return True
        if item.get("pulse", False) or item.get("ripple", False) or item.get("animated_dash", False):
            return True
        kind = item["type"]
        if kind == "ripple":
            return True
        if kind in ("laser", "focus_dot"):
            return True
        if kind == "widget" and str(item.get("variant") or "").lower() == "timer" and not item.get("paused"):
            mode = str(item.get("mode") or "down").strip().lower()
            if mode != "up":
                duration_s = max(1.0, _clamp_f(item.get("duration_s", 60.0), 1.0, 86400.0, 60.0))
                origin = float(item.get("_timer_origin", start_at))
                elapsed = max(0.0, now - origin)
                if duration_s <= elapsed < (duration_s + _TIMER_DONE_GLOW_S):
                    return True
        if kind == "diagram":
            edges = item.get("edges") or []
            if any(isinstance(e, dict) and e.get("animated_dash") for e in edges):
                return True
        anim_in = float(item.get("_anim_in_s", 0.0))
        if now < start_at + anim_in:
            return True
        exp = item.get("_expires_at")
        if exp is not None and (exp - now) <= _FADE_OUT_S:
            return True
        return False

    def _connector_target_point(self, item: dict):
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        dx, dy = self._item_window_offset(item)
        ptr = item.get("pointer_to")
        tbbox = item.get("target_bbox")
        if isinstance(ptr, (list, tuple)) and len(ptr) >= 2:
            try:
                tx, ty = self._map_xy(ptr[0], ptr[1], cm, ss)
                return QPointF(tx + dx, ty + dy)
            except (ValueError, TypeError):
                return None
        if isinstance(tbbox, (list, tuple)) and len(tbbox) == 4:
            try:
                bx1, by1 = self._map_xy(tbbox[0], tbbox[1], cm, ss)
                bx2, by2 = self._map_xy(tbbox[2], tbbox[3], cm, ss)
                return QPointF((bx1 + bx2) * 0.5 + dx, (by1 + by2) * 0.5 + dy)
            except (ValueError, TypeError):
                return None
        return None

    def _estimate_item_bounds(self, item: dict) -> QRect:
        kind = item["type"]
        if kind == "spotlight":
            return self.rect()

        cached_r = self._last_bounds.get(item["id"])
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        pad = 92.0

        wx_off, wy_off = self._item_window_offset(item)

        if kind in ("arrow", "line"):
            x1_raw = item.get("from_x", item.get("x1"))
            y1_raw = item.get("from_y", item.get("y1"))
            x2_raw = item.get("to_x", item.get("x2"))
            y2_raw = item.get("to_y", item.get("y2"))
            if None in (x1_raw, y1_raw, x2_raw, y2_raw):
                return self.rect()
            x1, y1 = self._map_xy(x1_raw, y1_raw, cm, ss)
            x2, y2 = self._map_xy(x2_raw, y2_raw, cm, ss)
            x1 += wx_off
            y1 += wy_off
            x2 += wx_off
            y2 += wy_off
            dist = math.hypot(x2 - x1, y2 - y1)
            extra = max(110.0, dist * 0.36)
            if item.get("label"):
                extra = max(extra, 230.0)
            r = QRectF(min(x1, x2) - extra, min(y1, y2) - extra, abs(x2 - x1) + extra * 2.0, abs(y2 - y1) + extra * 2.0)
            if cached_r is not None:
                r = r.united(QRectF(cached_r))
            return r.toAlignedRect().intersected(self.rect())

        if kind in ("freehand", "laser", "focus_dot"):
            pts = item.get("points")
            if isinstance(pts, list) and len(pts) >= 2:
                xs, ys = [], []
                for p in pts:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        try:
                            lx, ly = self._map_xy(p[0], p[1], cm, ss)
                            xs.append(lx + wx_off)
                            ys.append(ly + wy_off)
                        except (ValueError, TypeError):
                            pass
                if xs and ys:
                    ex = 220.0 if item.get("label") else 64.0
                    r = QRectF(min(xs) - ex, min(ys) - ex, (max(xs) - min(xs)) + ex * 2.0, (max(ys) - min(ys)) + ex * 2.0)
                    if cached_r is not None:
                        r = r.united(QRectF(cached_r))
                    return r.toAlignedRect().intersected(self.rect())

        if kind in ("card", "label", "widget", "diagram", "image"):
            springs = item.get("_springs")
            if springs and any(k in springs for k in ("x", "y", "w", "h", "bbox")):
                if cached_r is not None and not cached_r.isEmpty():
                    r = QRectF(cached_r)
                    cur_w = self._last_item_rects[item["id"]].width() if item["id"] in self._last_item_rects else 340.0
                    cur_h = self._last_item_rects[item["id"]].height() if item["id"] in self._last_item_rects else 160.0
                    if item.get("x") is not None and item.get("y") is not None:
                        nx, ny = self._map_xy(item["x"], item["y"], cm, ss)
                        r = r.united(QRectF(nx - 24.0, ny - 24.0, cur_w + 48.0, cur_h + 48.0))
                    else:
                        return self.rect()
                    tp = self._connector_target_point(item)
                    if tp is not None:
                        r = r.united(QRectF(tp.x() - 32.0, tp.y() - 32.0, 64.0, 64.0))
                    return r.toAlignedRect().intersected(self.rect())
                return self.rect()
            if cached_r is not None and not cached_r.isEmpty():
                r = QRectF(cached_r).adjusted(-20.0, -20.0, 20.0, 20.0)
                tp = self._connector_target_point(item)
                if tp is not None:
                    r = r.united(QRectF(tp.x() - 32.0, tp.y() - 32.0, 64.0, 64.0))
                return r.toAlignedRect().intersected(self.rect())
            return self.rect()

        rect = self._resolve_item_rect(item, 140.0, 90.0)
        if kind == "ripple" or item.get("ripple"):
            pad = max(pad, max(rect.width(), rect.height()) * 0.95 + 64.0)
        if item.get("label"):
            pad_x = 440.0 if kind == "step_badge" else 230.0
            r = rect.adjusted(-pad_x, -max(pad, 90.0), pad_x, max(pad, 90.0))
        else:
            r = rect.adjusted(-pad, -pad, pad, pad)
        if cached_r is not None:
            r = r.united(QRectF(cached_r))
        return r.toAlignedRect().intersected(self.rect())

    def _schedule_timers(self):
        now = time.perf_counter()
        if not self._items or not self._canvas_visible:
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            if self._ttl_timer.isActive():
                self._ttl_timer.stop()
            if self._watch_timer.isActive():
                self._watch_timer.stop()
            self._set_high_res_timer(False)
            self._last_bounds.clear()
            self._last_item_rects.clear()
            if self.isVisible():
                self.hide()
            return

        self._sync_screen_geometry()
        if not self.isVisible():
            self._fg_hwnd = self._get_foreground_hwnd()
            self._flush_hotkey_latches()
            self.show()
            self._apply_win32_flags(force_affinity=True)
            self._force_full_repaint = True

        if not self._watch_timer.isActive():
            self._watch_timer.start()

        needs_anim = False
        earliest_wake_s = None

        for it in self._items.values():
            if self._item_needs_continuous_anim(it, now):
                needs_anim = True
                break
            start_at = float(it.get("_start_at", it.get("_created_at", 0.0)))
            if now < start_at and self._is_item_hwnd_visible(it):
                wait_s = max(0.01, start_at - now)
                if earliest_wake_s is None or wait_s < earliest_wake_s:
                    earliest_wake_s = wait_s
            t_wake = self._timer_next_wake_s(it, now)
            if t_wake is not None:
                if earliest_wake_s is None or t_wake < earliest_wake_s:
                    earliest_wake_s = t_wake
            exp = it.get("_expires_at")
            if exp is not None:
                rem = exp - now
                wake_in = max(0.02, rem - _FADE_OUT_S)
                if earliest_wake_s is None or wake_in < earliest_wake_s:
                    earliest_wake_s = wake_in

        if needs_anim:
            if self._ttl_timer.isActive():
                self._ttl_timer.stop()
            self._set_high_res_timer(True)
            if not self._anim_timer.isActive():
                self._last_tick = now
                self._anim_timer.start()
        else:
            if self._anim_timer.isActive():
                self._anim_timer.stop()
            self._set_high_res_timer(False)
            if earliest_wake_s is not None:
                self._ttl_timer.start(int(math.ceil(earliest_wake_s * 1000.0)) + 8)
            elif self._ttl_timer.isActive():
                self._ttl_timer.stop()

    def _on_watch_tick(self):
        if not self._items or not self._canvas_visible:
            if self._watch_timer.isActive():
                self._watch_timer.stop()
            return

        if _USER32 is None:
            return

        try:
            ctrl = bool(_USER32.GetAsyncKeyState(_VK_CONTROL) & 0x8000)
            shift = bool(_USER32.GetAsyncKeyState(_VK_SHIFT) & 0x8000)
            x_down = bool(_USER32.GetAsyncKeyState(_VK_X) & 0x8000)
            panic_now = ctrl and shift and x_down
            if panic_now and not self._panic_was_down:
                self._panic_was_down = True
                self.process_canvas_event({"action": "clear", "immediate": False})
                self.user_canvas_changed.emit({"event": "user_cleared", "group": ""})
                return
            if not panic_now:
                self._panic_was_down = False

            now = time.perf_counter()
            if self._has_active_spotlight(now):
                esc_state = _USER32.GetAsyncKeyState(_VK_ESCAPE)
                esc_down = bool(esc_state & 0x8000)
                esc_pressed = (esc_down and not self._esc_was_down) or (bool(esc_state & 0x0001) and not esc_down)
                if esc_pressed:
                    if (now - self._esc_last_tap) <= 0.45:
                        self._esc_last_tap = 0.0
                        spot_ids = [k for k, v in self._items.items() if v["type"] == "spotlight"]
                        if spot_ids:
                            self.process_canvas_event({"action": "remove", "ids": spot_ids})
                            self.user_canvas_changed.emit({"event": "user_removed", "ids": list(spot_ids)})
                            return
                    else:
                        self._esc_last_tap = now
                self._esc_was_down = esc_down
            else:
                self._esc_was_down = False

            bound_items = [it for it in self._items.values() if it.get("bind_hwnd")]
            if bound_items:
                needs_redraw = False
                new_fg = self._get_foreground_hwnd()
                if new_fg != self._fg_hwnd:
                    self._fg_hwnd = new_fg
                    needs_redraw = True

                rect_cache = {}
                for it in bound_items:
                    bh = int(it["bind_hwnd"])
                    if bh not in rect_cache:
                        rect_cache[bh] = self._get_hwnd_rect_phys(bh)
                    cur_r = rect_cache[bh]
                    prev_vis = it.get("_last_bind_vis")
                    now_vis = self._is_item_hwnd_visible(it)
                    if prev_vis is not None and prev_vis != now_vis:
                        needs_redraw = True
                    it["_last_bind_vis"] = now_vis

                    orig_r = it.get("_bind_origin_rect")
                    if cur_r is not None and orig_r is None:
                        it["_bind_origin_rect"] = cur_r
                        it["_bind_offset"] = (0.0, 0.0)
                    elif cur_r is not None and orig_r is not None:
                        dx_p = float(cur_r[0] - orig_r[0])
                        dy_p = float(cur_r[1] - orig_r[1])
                        dx_l, dy_l = self._map_wh(dx_p, dy_p, "px", it.get("screen_size"))
                        old_dx, old_dy = self._item_window_offset(it)
                        if abs(dx_l - old_dx) > 0.5 or abs(dy_l - old_dy) > 0.5:
                            it["_bind_offset"] = (dx_l, dy_l)
                            needs_redraw = True

                if needs_redraw:
                    self._force_full_repaint = True
                    self._schedule_timers()
                    if self.isVisible():
                        self.update()
        except Exception:
            pass

    def _on_ttl_wakeup(self):
        now = time.perf_counter()
        dirty = QRegion()
        has_timer_dirty = False
        for item_id, it in self._items.items():
            if it["type"] == "widget" and str(it.get("variant") or "").lower() == "timer" and self._is_item_hwnd_visible(it):
                br = self._last_bounds.get(item_id)
                if br is not None:
                    dirty = dirty.united(br)
                    has_timer_dirty = True
                else:
                    self._force_full_repaint = True
            start_at = float(it.get("_start_at", it.get("_created_at", 0.0)))
            if now >= start_at and now < start_at + 0.08:
                self._force_full_repaint = True
        if has_timer_dirty and self.isVisible() and not self._force_full_repaint:
            self.update(dirty)
        self._on_tick()

    @staticmethod
    def _spring_eps(field: str, it: dict) -> float:
        if field in ("opacity", "dim_opacity"):
            return 0.002
        if field in ("stroke_width", "radius", "font_size"):
            return 0.02
        if field == "value":
            mx = abs(_clamp_f(it.get("max", 100.0), 0.001, 1e9, 100.0))
            return max(0.002, min(0.15, mx * 0.0005))
        return 0.12

    def _advance_item_physics(self, it: dict, dt: float, now: float) -> bool:
        moved = False
        springs = it.get("_springs")
        if springs:
            done_keys = []
            for field, sp in springs.items():
                omega = float(sp["omega"])
                if field == "bbox":
                    pos_l = sp["pos"]
                    vel_l = sp["vel"]
                    tgt_l = sp["target"]
                    settled = True
                    for i in range(4):
                        np, nv = _step_critical_spring(pos_l[i], vel_l[i], tgt_l[i], omega, dt)
                        pos_l[i] = np
                        vel_l[i] = nv
                        if abs(np - tgt_l[i]) > 0.20 or abs(nv) > 0.45:
                            settled = False
                    if settled:
                        it["bbox"] = list(tgt_l)
                        done_keys.append(field)
                    moved = True
                else:
                    np, nv = _step_critical_spring(sp["pos"], sp["vel"], sp["target"], omega, dt)
                    sp["pos"] = np
                    sp["vel"] = nv
                    eps = self._spring_eps(field, it)
                    if abs(np - sp["target"]) <= eps and abs(nv) <= eps * 2.5:
                        it[field] = sp["target"]
                        done_keys.append(field)
                    moved = True
            for dk in done_keys:
                springs.pop(dk, None)
            if not springs:
                it.pop("_springs", None)

        r_springs = it.get("_row_springs")
        if r_springs:
            done_r = []
            for rk, sp in r_springs.items():
                np, nv = _step_critical_spring(sp["pos"], sp["vel"], sp["target"], float(sp["omega"]), dt)
                sp["pos"] = np
                sp["vel"] = nv
                if abs(np - sp["target"]) <= 0.04 and abs(nv) <= 0.12:
                    done_r.append(rk)
                moved = True
            for dk in done_r:
                r_springs.pop(dk, None)
            if not r_springs:
                it.pop("_row_springs", None)

        c_tweens = it.get("_color_tweens")
        if c_tweens:
            done_c = [k for k, tw in c_tweens.items() if (now - tw["start"]) >= tw["dur"]]
            for dk in done_c:
                c_tweens.pop(dk, None)
            if not c_tweens:
                it.pop("_color_tweens", None)
            moved = True

        return moved

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now
        self._phase = (self._phase + dt * 2.4) % (math.pi * 40.0)

        dirty_region = QRegion()
        full_needed = self._force_full_repaint or self._has_active_spotlight(now)
        self._force_full_repaint = False

        expired_ids = []
        for item_id, it in self._items.items():
            phys_active = self._advance_item_physics(it, dt, now)

            rem_at = it.get("_removing_at")
            if rem_at is not None and (now - rem_at) >= _FADE_OUT_S:
                expired_ids.append(item_id)
                continue
            exp = it.get("_expires_at")
            if exp is not None and now >= exp:
                expired_ids.append(item_id)
                continue

            if not self._is_item_hwnd_visible(it):
                continue

            start_at = float(it.get("_start_at", it.get("_created_at", 0.0)))
            if now < start_at:
                continue

            if not full_needed and (phys_active or self._item_needs_continuous_anim(it, now)):
                old_r = self._last_bounds.get(item_id)
                cur_item = self._get_animated_item(it, now)
                new_r = self._estimate_item_bounds(cur_item)
                if old_r is not None:
                    dirty_region = dirty_region.united(old_r)
                dirty_region = dirty_region.united(new_r)
                if cur_item["type"] not in ("card", "label", "widget", "diagram", "image"):
                    self._last_bounds[item_id] = new_r

        for item_id in expired_ids:
            old_r = self._last_bounds.pop(item_id, None)
            self._last_item_rects.pop(item_id, None)
            if old_r is not None:
                dirty_region = dirty_region.united(old_r)
            else:
                full_needed = True
            self._items.pop(item_id, None)
            self._evict_item_caches(item_id)

        self._schedule_timers()
        if self.isVisible():
            if full_needed:
                self._win32_surface_dirty_full = True
                self.update()
            elif not dirty_region.isEmpty():
                self.update(dirty_region)

    def _get_animated_item(self, item: dict, now: float) -> dict:
        springs = item.get("_springs")
        c_tweens = item.get("_color_tweens")
        r_springs = item.get("_row_springs")
        if not springs and not c_tweens and not r_springs:
            return item
        view = dict(item)
        if springs:
            for field, sp in springs.items():
                view[field] = list(sp["pos"]) if field == "bbox" else sp["pos"]
        if c_tweens:
            for field, tw in c_tweens.items():
                dur = max(0.01, float(tw["dur"]))
                t = _ease_out_cubic(min(1.0, max(0.0, (now - tw["start"]) / dur)))
                view[field] = _lerp_color(tw["from"], tw["to"], t)
        if r_springs and isinstance(item.get("rows"), list):
            anim_rows = []
            for idx, row in enumerate(item["rows"]):
                if not isinstance(row, dict):
                    anim_rows.append(row)
                    continue
                rk = str(row.get("name") or row.get("label") or f"r{idx}").strip().lower()
                if rk in r_springs:
                    r_copy = dict(row)
                    sp = r_springs[rk]
                    r_copy["score"] = _format_rolled_number(sp["pos"], sp["target"])
                    anim_rows.append(r_copy)
                else:
                    anim_rows.append(row)
            view["rows"] = anim_rows
        return view

    @staticmethod
    def _canonicalize_aliases(d: dict) -> dict:
        out = dict(d)
        for old_k, new_k in _COORD_ALIAS_MAP.items():
            if old_k in out:
                val = out.pop(old_k)
                if new_k not in out or out[new_k] is None:
                    out[new_k] = val
        return out

    def _normalize_item(
        self,
        raw: dict,
        default_screen_size=None,
        default_coord_mode: str = "px",
        default_group: str = "default",
        default_ttl=None,
        default_delay_ms: float = 0.0,
        default_bind_hwnd=None,
        now: float = 0.0,
    ) -> dict:
        ts = now if now > 0.0 else time.perf_counter()
        item = self._canonicalize_aliases(raw)
        item_id = str(item.get("id") or self._next_id()).strip()
        kind = str(item.get("type") or item.get("kind") or "box").strip().lower()
        existing = self._items.get(item_id)

        item["id"] = item_id
        item["type"] = kind
        item["group"] = str(item.get("group") or default_group or "default").strip()
        item["coord_mode"] = str(item.get("coord_mode") or default_coord_mode or "px").strip().lower()
        if item.get("screen_size") is None and default_screen_size is not None:
            item["screen_size"] = default_screen_size
        if item.get("bind_hwnd") is None and default_bind_hwnd is not None:
            item["bind_hwnd"] = default_bind_hwnd
        if item.get("bind_hwnd"):
            item["_bind_origin_rect"] = self._get_hwnd_rect_phys(item["bind_hwnd"])
            item["_bind_offset"] = (0.0, 0.0)
        item["z_index"] = int(item.get("z_index") or 0)
        item["opacity"] = _clamp_f(item.get("opacity", 1.0), 0.05, 1.0, 1.0)
        item["pulse"] = bool(item.get("pulse", False))
        item["ripple"] = bool(item.get("ripple", False))
        item["animated_dash"] = bool(item.get("animated_dash", False))

        if kind == "svg":
            item["svg"] = _sanitize_svg_markup(item.get("svg") or "")
            self._evict_item_caches(item_id)
        elif kind == "image":
            self._evict_item_caches(item_id)

        delay_ms = _clamp_f(item.get("delay_ms", default_delay_ms), 0.0, 5000.0, 0.0)
        start_at = ts + (delay_ms / 1000.0)

        if kind == "widget" and str(item.get("variant") or "").lower() == "timer":
            item.setdefault("_timer_origin", start_at)
            item["paused"] = bool(item.get("paused", False))
            if item["paused"]:
                item.setdefault("_paused_elapsed", 0.0)

        animate = bool(item.get("animate", True))
        if existing is not None and existing.get("_removing_at") is None:
            item["_created_at"] = existing["_created_at"]
            item["_start_at"] = existing.get("_start_at", existing["_created_at"])
            item["_anim_in_s"] = 0.0
        else:
            item["_created_at"] = ts
            item["_start_at"] = start_at
            if kind == "diagram":
                n_nodes = len(item.get("nodes") or [])
                default_in = min(1.25, 0.45 + n_nodes * 0.08)
            elif kind in ("arrow", "freehand", "laser", "focus_dot"):
                default_in = 0.42
            else:
                default_in = 0.34
            item["_anim_in_s"] = default_in if animate else 0.0

        item["_removing_at"] = None

        ttl_val = item.get("ttl_seconds", default_ttl)
        if ttl_val is not None:
            try:
                ttl_f = float(ttl_val)
                item["_expires_at"] = (start_at + ttl_f) if ttl_f > 0.0 else None
            except (ValueError, TypeError):
                item["_expires_at"] = None
        else:
            item["_expires_at"] = None

        return item

    def process_canvas_event(self, data: dict):
        if not isinstance(data, dict):
            return
        action = str(data.get("action") or data.get("event") or "").strip().lower()
        now = time.perf_counter()

        if action == "exit":
            self.stop_all()
            if not self._embedded:
                QApplication.quit()
            return

        if action == "visibility":
            if "exclude_from_capture" in data:
                self._exclude_from_capture = bool(data["exclude_from_capture"])
                self._affinity_retries = 0
                self._affinity_err_logged = False
                self._apply_win32_flags(force_affinity=True)
                self._force_full_repaint = True
                self._win32_surface_dirty_full = True
                if self.isVisible():
                    self.repaint()
                    if _DWMAPI is not None:
                        try:
                            _DWMAPI.DwmFlush()
                        except Exception:
                            pass
            if "visible" in data:
                self._canvas_visible = bool(data["visible"])
                self._force_full_repaint = True
                self._schedule_timers()
                if self.isVisible():
                    self.update()
            return

        if action == "clear":
            group = str(data.get("group") or "").strip()
            immediate = bool(data.get("immediate", False))
            if group:
                targets = [k for k, v in self._items.items() if v.get("group") == group]
            else:
                targets = list(self._items.keys())
            if immediate:
                for k in targets:
                    self._items.pop(k, None)
                    self._last_bounds.pop(k, None)
                    self._last_item_rects.pop(k, None)
                    self._evict_item_caches(k)
            else:
                for k in targets:
                    if k in self._items and self._items[k].get("_removing_at") is None:
                        self._items[k]["_removing_at"] = now
            self._force_full_repaint = True
            self._schedule_timers()
            if self.isVisible():
                self.update()
            return

        if action == "remove":
            immediate = bool(data.get("immediate", False))
            rem_ids = set()
            if data.get("id"):
                rem_ids.add(str(data["id"]).strip())
            if isinstance(data.get("ids"), (list, tuple)):
                for rid in data["ids"]:
                    if rid:
                        rem_ids.add(str(rid).strip())
            group = str(data.get("group") or "").strip()
            if group:
                for k, v in self._items.items():
                    if v.get("group") == group:
                        rem_ids.add(k)
            for k in list(rem_ids):
                if k in self._items:
                    if immediate:
                        self._items.pop(k, None)
                        self._last_bounds.pop(k, None)
                        self._last_item_rects.pop(k, None)
                        self._evict_item_caches(k)
                    elif self._items[k].get("_removing_at") is None:
                        self._items[k]["_removing_at"] = now
            self._force_full_repaint = True
            self._schedule_timers()
            if self.isVisible():
                self.update()
            return

        if action in ("update", "restyle"):
            updates = data.get("updates")
            if isinstance(updates, dict):
                patch_list = [updates]
            elif isinstance(updates, list):
                patch_list = [u for u in updates if isinstance(u, dict)]
            elif isinstance(data.get("items"), list):
                patch_list = [u for u in data["items"] if isinstance(u, dict)]
            else:
                patch_list = [data]

            for raw_patch in patch_list:
                patch = self._canonicalize_aliases(raw_patch)
                target_ids = []
                if patch.get("id"):
                    tid = str(patch["id"]).strip()
                    if tid in self._items:
                        target_ids.append(tid)
                elif patch.get("group"):
                    grp = str(patch["group"]).strip()
                    target_ids = [k for k, v in self._items.items() if v.get("group") == grp]

                do_anim = bool(patch.get("animate", True))
                tween_dur = _clamp_f(patch.get("tween_ms", _DEFAULT_TWEEN_S * 1000.0), 60.0, 2000.0, _DEFAULT_TWEEN_S * 1000.0) / 1000.0
                omega = max(4.5, min(28.0, 5.2 / tween_dur))

                for tid in target_ids:
                    it = self._items[tid]
                    cur_view = self._get_animated_item(it, now)

                    old_cm = str(it.get("coord_mode") or "px").strip().lower()
                    new_cm = str(patch.get("coord_mode") or old_cm).strip().lower()
                    cm_changed = new_cm != old_cm
                    if cm_changed and "_springs" in it:
                        for pk_del in list(it["_springs"].keys()):
                            if pk_del in _POS_SPRING_KEYS:
                                it["_springs"].pop(pk_del, None)

                    springs = it.setdefault("_springs", {}) if do_anim else None
                    c_tweens = it.setdefault("_color_tweens", {}) if do_anim else None

                    if "anchor" in patch and "x" not in patch and "y" not in patch and "bbox" not in patch:
                        it.pop("x", None)
                        it.pop("y", None)
                        it.pop("bbox", None)
                        cur_view.pop("x", None)
                        cur_view.pop("y", None)
                        cur_view.pop("bbox", None)
                        if springs is not None:
                            for pk_del in ("x", "y", "bbox"):
                                springs.pop(pk_del, None)
                    elif ("x" in patch or "y" in patch) and "bbox" not in patch:
                        cur_rect = self._last_item_rects.get(tid)
                        if cur_rect is None:
                            cur_rect = self._resolve_item_rect(cur_view, 160.0, 90.0)
                        seed_x, seed_y = self._reverse_map_xy(cur_rect.left(), cur_rect.top(), new_cm, it.get("screen_size"))
                        if it.get("x") is None and "x" not in patch:
                            it["x"] = seed_x
                        if it.get("y") is None and "y" not in patch:
                            it["y"] = seed_y
                        if do_anim and not cm_changed:
                            if cur_view.get("x") is None:
                                cur_view["x"] = seed_x
                            if cur_view.get("y") is None:
                                cur_view["y"] = seed_y
                        it.pop("anchor", None)
                        it.pop("bbox", None)
                        if springs is not None:
                            springs.pop("bbox", None)
                    elif "bbox" in patch:
                        it.pop("anchor", None)
                        it.pop("x", None)
                        it.pop("y", None)
                        if springs is not None:
                            springs.pop("x", None)
                            springs.pop("y", None)

                    if do_anim and it["type"] == "widget" and str(it.get("variant") or "").lower() == "scoreboard" and isinstance(patch.get("rows"), list) and isinstance(cur_view.get("rows"), list):
                        old_map = {}
                        for idx, r_old in enumerate(cur_view["rows"]):
                            if isinstance(r_old, dict):
                                rk = str(r_old.get("name") or r_old.get("label") or f"r{idx}").strip().lower()
                                num = _try_float(str(r_old.get("score", r_old.get("value", ""))).replace(",", ""))
                                if num is not None:
                                    old_map[rk] = num
                        r_springs = it.setdefault("_row_springs", {})
                        for idx, r_new in enumerate(patch["rows"]):
                            if isinstance(r_new, dict):
                                rk = str(r_new.get("name") or r_new.get("label") or f"r{idx}").strip().lower()
                                new_num = _try_float(str(r_new.get("score", r_new.get("value", ""))).replace(",", ""))
                                if new_num is not None and rk in old_map and abs(new_num - old_map[rk]) > 1e-4:
                                    prev_v = r_springs[rk]["vel"] if rk in r_springs else 0.0
                                    r_springs[rk] = {"pos": old_map[rk], "vel": prev_v, "target": new_num, "omega": omega}
                        if not r_springs:
                            it.pop("_row_springs", None)

                    for pk, pv in patch.items():
                        if pk in ("action", "event", "updates", "items", "id", "timestamp", "animate", "tween_ms", "reset_timer"):
                            continue
                        if pk == "svg":
                            it["svg"] = _sanitize_svg_markup(pv)
                            self._evict_item_caches(tid)
                            continue
                        if pk == "path":
                            it["path"] = str(pv or "").strip()
                            self._evict_item_caches(tid)
                            continue
                        if pk == "ttl_seconds":
                            try:
                                ttl_f = float(pv)
                                it["_expires_at"] = (now + ttl_f) if ttl_f > 0.0 else None
                            except (ValueError, TypeError):
                                it["_expires_at"] = None
                            continue
                        if pk == "opacity":
                            new_op = _clamp_f(pv, 0.05, 1.0, it.get("opacity", 1.0))
                            old_op = float(cur_view.get("opacity", 1.0))
                            if do_anim and abs(new_op - old_op) > 0.004:
                                prev_v = springs["opacity"]["vel"] if "opacity" in springs else 0.0
                                springs["opacity"] = {"pos": old_op, "vel": prev_v, "target": new_op, "omega": omega}
                            it["opacity"] = new_op
                            continue

                        if do_anim and not (cm_changed and pk in _POS_SPRING_KEYS) and pk in _SPRING_SCALAR_KEYS and cur_view.get(pk) is not None and pv is not None:
                            old_f = _try_float(cur_view[pk])
                            new_f = _try_float(pv)
                            if old_f is not None and new_f is not None and abs(new_f - old_f) > 0.001:
                                prev_v = springs[pk]["vel"] if pk in springs else 0.0
                                springs[pk] = {"pos": old_f, "vel": prev_v, "target": new_f, "omega": omega}
                        elif do_anim and not cm_changed and pk == "bbox" and isinstance(cur_view.get("bbox"), (list, tuple)) and isinstance(pv, (list, tuple)) and len(cur_view["bbox"]) == 4 and len(pv) == 4:
                            try:
                                old_b = [float(v) for v in cur_view["bbox"]]
                                new_b = [float(v) for v in pv]
                                if any(abs(new_b[i] - old_b[i]) > 0.5 for i in range(4)):
                                    prev_v = list(springs["bbox"]["vel"]) if "bbox" in springs else [0.0, 0.0, 0.0, 0.0]
                                    springs["bbox"] = {"pos": old_b, "vel": prev_v, "target": new_b, "omega": omega}
                            except (ValueError, TypeError):
                                pass
                        elif do_anim and pk in _TWEEN_COLOR_KEYS and cur_view.get(pk) is not None and pv is not None:
                            old_c = _parse_color(cur_view[pk])
                            new_c = _parse_color(pv)
                            if old_c != new_c:
                                c_tweens[pk] = {"from": old_c, "to": new_c, "start": now, "dur": tween_dur}

                        it[pk] = pv

                    if "bbox" in patch or "bind_hwnd" in patch:
                        if it.get("bind_hwnd"):
                            it["_bind_origin_rect"] = self._get_hwnd_rect_phys(it["bind_hwnd"])
                            it["_bind_offset"] = (0.0, 0.0)

                    if it["type"] == "widget" and str(it.get("variant") or "").lower() == "timer":
                        if patch.get("reset_timer"):
                            it["_timer_origin"] = now
                            it["_paused_elapsed"] = 0.0
                        if "paused" in patch:
                            want_paused = bool(patch["paused"])
                            was_paused = bool(cur_view.get("paused", False))
                            if want_paused and not was_paused:
                                origin_t = float(it.get("_timer_origin", it.get("_start_at", now)))
                                it["_paused_elapsed"] = max(0.0, now - origin_t)
                            elif not want_paused and was_paused:
                                saved_el = float(it.get("_paused_elapsed", 0.0))
                                it["_timer_origin"] = now - saved_el
                            it["paused"] = want_paused

                    if springs is not None and not springs:
                        it.pop("_springs", None)
                    if c_tweens is not None and not c_tweens:
                        it.pop("_color_tweens", None)
                    it["_removing_at"] = None

            self._force_full_repaint = True
            self._schedule_timers()
            if self.isVisible():
                self.update()
            return

        if action == "draw":
            if bool(data.get("clear_first", False)):
                self._items.clear()
                self._svg_cache.clear()
                self._render_cache.clear()
                self._last_bounds.clear()
                self._last_item_rects.clear()
            elif data.get("replace_group"):
                rg = str(data["replace_group"]).strip()
                for k in [k for k, v in self._items.items() if v.get("group") == rg]:
                    self._items.pop(k, None)
                    self._last_bounds.pop(k, None)
                    self._last_item_rects.pop(k, None)
                    self._evict_item_caches(k)

            raw_items = data.get("items")
            if not isinstance(raw_items, list):
                raw_items = [data] if data.get("type") else []

            def_ss = data.get("screen_size")
            def_cm = str(data.get("coord_mode") or "px").strip().lower()
            def_grp = str(data.get("group") or "default").strip()
            def_ttl = data.get("ttl_seconds")
            def_bind_hwnd = data.get("bind_hwnd")
            stagger_ms = _clamp_f(data.get("stagger_ms", 0.0), 0.0, 800.0, 0.0)

            for idx, raw in enumerate(raw_items):
                if not isinstance(raw, dict):
                    continue
                norm = self._normalize_item(
                    raw,
                    default_screen_size=def_ss,
                    default_coord_mode=def_cm,
                    default_group=def_grp,
                    default_ttl=def_ttl,
                    default_delay_ms=idx * stagger_ms,
                    default_bind_hwnd=def_bind_hwnd,
                    now=now,
                )
                if norm["type"] == "svg" and not norm.get("svg"):
                    continue
                self._items[norm["id"]] = norm
                if norm["type"] not in ("card", "label", "widget", "diagram", "image"):
                    self._last_bounds[norm["id"]] = self._estimate_item_bounds(norm)

            if len(self._items) > 80:
                while len(self._items) > 80:
                    old_id, _ = self._items.popitem(last=False)
                    self._last_bounds.pop(old_id, None)
                    self._last_item_rects.pop(old_id, None)
                    self._evict_item_caches(old_id)

            self._force_full_repaint = True
            self._schedule_timers()
            if self.isVisible():
                self.update()

    def _item_progress(self, item: dict, now: float):
        start_at = float(item.get("_start_at", item.get("_created_at", 0.0)))
        if now < start_at:
            return 0.0, 0.0, 1.0, 0.0, 1.0

        anim_in = float(item.get("_anim_in_s", 0.0))
        if anim_in > 0.0:
            enter_t = min(1.0, max(0.0, (now - start_at) / anim_in))
            enter_ease = _ease_out_cubic(enter_t)
        else:
            enter_t = 1.0
            enter_ease = 1.0

        fade_out = 1.0
        exit_drift = 0.0
        exit_scale = 1.0
        rem_at = item.get("_removing_at")
        if rem_at is not None:
            out_t = min(1.0, max(0.0, (now - rem_at) / _FADE_OUT_S))
            e_out = _ease_in_cubic(out_t)
            fade_out = max(0.0, 1.0 - e_out)
            exit_drift = e_out * 5.0
            exit_scale = 1.0 - e_out * 0.03
        else:
            exp = item.get("_expires_at")
            if exp is not None:
                rem = exp - now
                if rem < _FADE_OUT_S:
                    out_t = min(1.0, max(0.0, 1.0 - (rem / _FADE_OUT_S)))
                    e_out = _ease_in_cubic(out_t)
                    fade_out = max(0.0, 1.0 - e_out)
                    exit_drift = e_out * 5.0
                    exit_scale = 1.0 - e_out * 0.03

        pulse_mod = 1.0
        if item.get("pulse", False):
            pulse_mod = 0.84 + 0.16 * math.sin(self._phase * 2.2)

        alpha = float(item.get("opacity", 1.0)) * enter_ease * fade_out
        return enter_t, max(0.0, min(1.0, alpha)), pulse_mod, exit_drift, exit_scale

    def _record_item_bounds(self, item_id: str, rect: QRectF, extra_rects=None):
        u = QRectF(rect)
        if extra_rects:
            for er in extra_rects:
                if er is not None and not er.isEmpty():
                    u = u.united(er)
        self._last_bounds[item_id] = u.toAlignedRect().intersected(self.rect())

    def _paint_sonar_rings(self, painter: QPainter, center: QPointF, base_r: float, col: QColor, alpha: float, rings: int = 2) -> QRectF:
        max_rad = base_r + max(28.0, base_r * 0.90) + 6.0
        if alpha <= 0.02:
            return QRectF(center.x() - max_rad, center.y() - max_rad, max_rad * 2.0, max_rad * 2.0)
        painter.setBrush(Qt.NoBrush)
        for idx in range(rings):
            cycle = ((self._phase * 0.42) + (idx / float(max(1, rings)))) % 1.0
            eased = _ease_out_cubic(cycle)
            rad = base_r + eased * max(28.0, base_r * 0.90)
            ring_alpha = (1.0 - cycle) * (1.0 - cycle) * 165.0 * alpha
            if ring_alpha <= 2.0:
                continue
            painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(ring_alpha)), max(1.1, 2.2 * (1.0 - cycle))))
            painter.drawEllipse(center, rad, rad)
        return QRectF(center.x() - max_rad, center.y() - max_rad, max_rad * 2.0, max_rad * 2.0)

    def _paint_floating_tag(
        self,
        painter: QPainter,
        text: str,
        anchor_x: float,
        anchor_top: float,
        anchor_bottom: float,
        accent: QColor,
        alpha: float,
        font_size: int = 10,
        prefer_right: bool = False,
    ):
        if not text or alpha <= 0.02:
            return None
        font = QFont(self._ui_font_fam, max(8, min(28, int(font_size))), QFont.DemiBold)
        fm = QFontMetrics(font)
        pb = self._primary_bounds_local()
        tw = min(420.0, float(fm.horizontalAdvance(text)) + 26.0)
        th = float(fm.height()) + 12.0

        if prefer_right:
            tx = anchor_x
            if tx + tw > pb.right() - 10.0:
                tx = anchor_x - tw - 46.0
            ty = (anchor_top + anchor_bottom - th) * 0.5
        else:
            tx = anchor_x - tw * 0.5
            ty = anchor_top - th - 10.0
            if ty < pb.top() + 10.0:
                ty = anchor_bottom + 10.0

        rect = self._clamp_rect_to_primary(QRectF(tx, ty, tw, th), margin=10.0)

        for step in range(5):
            collided = any(rect.intersects(other) for other in self._frame_tag_rects)
            if not collided:
                break
            if step == 0 and not prefer_right and anchor_bottom + 10.0 + th <= pb.bottom() - 10.0:
                cand = self._clamp_rect_to_primary(QRectF(rect.left(), anchor_bottom + 10.0, tw, th), margin=10.0)
                if not any(cand.intersects(other) for other in self._frame_tag_rects):
                    rect = cand
                    break
            direction = -1.0 if (step % 2 == 0) else 1.0
            shift = ((step // 2) + 1) * (th + 6.0) * direction
            rect = self._clamp_rect_to_primary(QRectF(rect.left(), ty + shift, tw, th), margin=10.0)

        padded = rect.adjusted(-4.0, -4.0, 4.0, 7.0)
        self._frame_tag_rects.append(padded)
        self._frame_occupied_rects.append(padded)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, int(58 * alpha)))
        painter.drawRoundedRect(rect.adjusted(-2.0, 2.0, 2.0, 5.0), 10.0, 10.0)

        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, QColor(20, 25, 38, int(238 * alpha)))
        bg.setColorAt(1.0, QColor(11, 14, 23, int(246 * alpha)))
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(150 * alpha)), 1.05))
        painter.drawRoundedRect(rect, 9.0, 9.0)

        painter.setPen(QPen(QColor(255, 255, 255, int(34 * alpha)), 0.8))
        painter.drawLine(QPointF(rect.left() + 8.0, rect.top() + 0.9), QPointF(rect.right() - 8.0, rect.top() + 0.9))

        painter.setFont(font)
        painter.setPen(QColor(246, 249, 255, int(248 * alpha)))
        elided = fm.elidedText(text, Qt.ElideRight, int(tw - 18.0))
        painter.drawText(rect, Qt.AlignCenter, elided)
        return padded

    def _paint_connector(self, painter: QPainter, card_rect: QRectF, item: dict, accent: QColor, enter_ease: float, alpha: float, pulse_mod: float):
        target = self._connector_target_point(item)
        if target is None or card_rect.contains(target):
            return None
        tx, ty = target.x(), target.y()

        sx = max(card_rect.left() + 14.0, min(card_rect.right() - 14.0, tx))
        sy = max(card_rect.top() + 14.0, min(card_rect.bottom() - 14.0, ty))
        d_left = abs(tx - card_rect.left())
        d_right = abs(tx - card_rect.right())
        d_top = abs(ty - card_rect.top())
        d_bot = abs(ty - card_rect.bottom())
        m = min(d_left, d_right, d_top, d_bot)
        if m == d_left:
            start = QPointF(card_rect.left(), sy)
            ctrl = QPointF((start.x() + tx) * 0.5, start.y())
        elif m == d_right:
            start = QPointF(card_rect.right(), sy)
            ctrl = QPointF((start.x() + tx) * 0.5, start.y())
        elif m == d_top:
            start = QPointF(sx, card_rect.top())
            ctrl = QPointF(start.x(), (start.y() + ty) * 0.5)
        else:
            start = QPointF(sx, card_rect.bottom())
            ctrl = QPointF(start.x(), (start.y() + ty) * 0.5)

        t = min(1.0, max(0.01, enter_ease))
        q0 = QPointF(start.x() + (ctrl.x() - start.x()) * t, start.y() + (ctrl.y() - start.y()) * t)
        q1 = QPointF(ctrl.x() + (target.x() - ctrl.x()) * t, ctrl.y() + (target.y() - ctrl.y()) * t)
        tip = QPointF(q0.x() + (q1.x() - q0.x()) * t, q0.y() + (q1.y() - q0.y()) * t)

        path = QPainterPath(start)
        path.quadTo(q0, tip)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(_make_stroke_pen(QColor(accent.red(), accent.green(), accent.blue(), int(32 * alpha)), 6.0))
        painter.drawPath(path)
        painter.setPen(_make_stroke_pen(
            QColor(accent.red(), accent.green(), accent.blue(), int(225 * alpha * pulse_mod)),
            1.7,
            dashed=bool(item.get("dashed", False)),
            animated_dash=bool(item.get("animated_dash", False)),
            phase=self._phase,
        ))
        painter.drawPath(path)

        if t < 0.98:
            _draw_spark(painter, tip, accent, alpha * (1.0 - t * 0.4), radius=3.2)

        if t > 0.7:
            dot_s = _ease_out_back((t - 0.7) / 0.3, 1.2)
            r_dot = 4.0 * dot_s
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), int(68 * alpha * pulse_mod)))
            painter.drawEllipse(tip, r_dot * 2.2, r_dot * 2.2)
            painter.setBrush(QColor(248, 250, 252, int(248 * alpha)))
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(245 * alpha)), 1.5))
            painter.drawEllipse(tip, r_dot, r_dot)

        xs = (start.x(), ctrl.x(), target.x())
        ys = (start.y(), ctrl.y(), target.y())
        return QRectF(min(xs) - 22.0, min(ys) - 22.0, (max(xs) - min(xs)) + 44.0, (max(ys) - min(ys)) + 44.0)

    def _paint_circle_or_ellipse(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        enter_ease = _ease_out_cubic(enter_t)
        rect = self._resolve_item_rect(item, 90.0, 90.0)
        if item["type"] == "circle":
            side = max(rect.width(), rect.height())
            c = rect.center()
            rect = QRectF(c.x() - side * 0.5, c.y() - side * 0.5, side, side)

        col = _parse_color(item.get("color"), (0, 212, 255))
        stroke_w = _clamp_f(item.get("stroke_width", 2.5), 1.0, 14.0, 2.5)
        fill_raw = item.get("fill")
        dashed = bool(item.get("dashed", False))
        anim_dash = bool(item.get("animated_dash", False))

        extra_bounds = []
        if item.get("ripple", False):
            extra_bounds.append(self._paint_sonar_rings(painter, rect.center(), max(rect.width(), rect.height()) * 0.5, col, alpha, rings=2))

        if fill_raw:
            fc = _parse_color(fill_raw, (col.red(), col.green(), col.blue(), 38))
            fc.setAlpha(int(fc.alpha() * alpha))
            painter.setPen(Qt.NoPen)
            painter.setBrush(fc)
            painter.drawEllipse(rect)

        bloom_c = QColor(col.red(), col.green(), col.blue(), int(28 * alpha * pulse_mod))
        soft_c = QColor(col.red(), col.green(), col.blue(), int(74 * alpha * pulse_mod))
        main_c = QColor(col.red(), col.green(), col.blue(), int(245 * alpha * pulse_mod))
        rim_c = QColor(248, 250, 252, int(105 * alpha * pulse_mod))

        painter.setBrush(Qt.NoBrush)
        if enter_ease < 0.995:
            span = -int(round(360.0 * 16.0 * enter_ease))
            painter.setPen(_make_stroke_pen(bloom_c, stroke_w + 7.5, dashed, anim_dash, self._phase))
            painter.drawArc(rect, 90 * 16, span)
            painter.setPen(_make_stroke_pen(main_c, stroke_w, dashed, anim_dash, self._phase))
            painter.drawArc(rect, 90 * 16, span)
            ang = math.radians(90.0 - 360.0 * enter_ease)
            tip = QPointF(rect.center().x() + math.cos(ang) * rect.width() * 0.5, rect.center().y() - math.sin(ang) * rect.height() * 0.5)
            _draw_spark(painter, tip, col, alpha * (1.0 - enter_ease * 0.35), radius=3.5)
        else:
            painter.setPen(_make_stroke_pen(bloom_c, stroke_w + 7.5, dashed, anim_dash, self._phase))
            painter.drawEllipse(rect)
            painter.setPen(_make_stroke_pen(soft_c, stroke_w + 2.5, dashed, anim_dash, self._phase))
            painter.drawEllipse(rect)
            painter.setPen(_make_stroke_pen(main_c, stroke_w, dashed, anim_dash, self._phase))
            painter.drawEllipse(rect)
            if not dashed and not anim_dash:
                painter.setPen(QPen(rim_c, 0.85))
                painter.drawEllipse(rect.adjusted(1.1, 1.1, -1.1, -1.1))

        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(painter, label, rect.center().x(), rect.top(), rect.bottom(), col, alpha, int(item.get("font_size") or 10)))

        self._last_item_rects[item["id"]] = QRectF(rect)
        pad = stroke_w + 16.0
        self._record_item_bounds(item["id"], rect.adjusted(-pad, -pad, pad, pad), extra_bounds)

    def _paint_ripple_item(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        rect = self._resolve_item_rect(item, 44.0, 44.0)
        center = rect.center()
        base_r = max(10.0, min(rect.width(), rect.height()) * 0.35)
        col = _parse_color(item.get("color"), (0, 212, 255))
        rings = int(_clamp_f(item.get("rings", 3), 1, 5, 3))

        sonar_r = self._paint_sonar_rings(painter, center, base_r, col, alpha, rings=rings)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(col.red(), col.green(), col.blue(), int(72 * alpha * pulse_mod)))
        painter.drawEllipse(center, base_r * 0.65, base_r * 0.65)
        painter.setBrush(QColor(248, 250, 252, int(248 * alpha)))
        painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(245 * alpha)), 1.9))
        painter.drawEllipse(center, max(4.2, base_r * 0.30), max(4.2, base_r * 0.30))

        extra_bounds = [sonar_r]
        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(painter, label, center.x(), center.y() - base_r, center.y() + base_r, col, alpha, int(item.get("font_size") or 10)))

        self._last_item_rects[item["id"]] = QRectF(rect)
        self._record_item_bounds(item["id"], rect.adjusted(-16.0, -16.0, 16.0, 16.0), extra_bounds)

    def _paint_laser(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, now: float):
        col = _parse_color(item.get("color"), (248, 113, 113))
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        raw_pts = item.get("points")
        pts = []
        wx_off, wy_off = self._item_window_offset(item)
        if isinstance(raw_pts, list) and raw_pts:
            for pair in raw_pts:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    try:
                        lx, ly = self._map_xy(pair[0], pair[1], cm, ss)
                        pts.append(QPointF(lx + wx_off, ly + wy_off))
                    except (ValueError, TypeError):
                        pass
        if not pts:
            rect = self._resolve_item_rect(item, 18.0, 18.0)
            pts = [rect.center()]

        extra_bounds = []
        if len(pts) >= 2:
            full_path = QPainterPath(pts[0])
            for i in range(1, len(pts) - 1):
                mid = QPointF((pts[i].x() + pts[i + 1].x()) * 0.5, (pts[i].y() + pts[i + 1].y()) * 0.5)
                full_path.quadTo(pts[i], mid)
            full_path.lineTo(pts[-1])

            head_u = min(1.0, max(0.04, _ease_out_cubic(enter_t)))
            start_at = float(item.get("_start_at", item.get("_created_at", 0.0)))
            anim_in = max(0.05, float(item.get("_anim_in_s", 0.42)))
            after_s = max(0.0, now - (start_at + anim_in))
            dissolve_t = min(1.0, after_s / _LASER_DISSOLVE_S)
            trail_span = 0.44 * (1.0 - _ease_out_cubic(dissolve_t))
            tail_u = max(0.0, head_u - trail_span)

            if (head_u - tail_u) > 0.015:
                segs = 28
                for s in range(segs):
                    u0 = tail_u + (head_u - tail_u) * (s / float(segs))
                    u1 = tail_u + (head_u - tail_u) * ((s + 1) / float(segs))
                    frac = (s + 1) / float(segs)
                    p0 = full_path.pointAtPercent(min(1.0, u0))
                    p1 = full_path.pointAtPercent(min(1.0, u1))
                    painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(215 * frac * frac * alpha)), 1.6 + 3.6 * frac, Qt.SolidLine, Qt.RoundCap))
                    painter.drawLine(p0, p1)
            dot = full_path.pointAtPercent(min(1.0, head_u))
            xs = [p.x() for p in pts]
            ys = [p.y() for p in pts]
            extra_bounds.append(QRectF(min(xs) - 36.0, min(ys) - 36.0, (max(xs) - min(xs)) + 72.0, (max(ys) - min(ys)) + 72.0))
        else:
            dot = pts[0]

        dot_pulse = 0.88 + 0.12 * math.sin(self._phase * 2.8)
        r_core = _clamp_f(item.get("radius", 6.0), 3.0, 20.0, 6.0) * pulse_mod * dot_pulse
        halo = QRadialGradient(dot, r_core * 4.0)
        halo.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(170 * alpha)))
        halo.setColorAt(0.45, QColor(col.red(), col.green(), col.blue(), int(62 * alpha)))
        halo.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(dot, r_core * 4.0, r_core * 4.0)

        painter.setBrush(QColor(255, 255, 255, int(250 * alpha)))
        painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(248 * alpha)), 1.8))
        painter.drawEllipse(dot, r_core, r_core)

        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(painter, label, dot.x(), dot.y() - r_core * 2.0, dot.y() + r_core * 2.0, col, alpha, int(item.get("font_size") or 10)))

        dot_r = QRectF(dot.x() - r_core * 4.5, dot.y() - r_core * 4.5, r_core * 9.0, r_core * 9.0)
        self._last_item_rects[item["id"]] = dot_r
        self._record_item_bounds(item["id"], dot_r, extra_bounds)

    def _paint_box(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        enter_ease = _ease_out_cubic(enter_t)
        rect = self._resolve_item_rect(item, 160.0, 80.0)
        pad = _clamp_f(item.get("padding", 4.0), 0.0, 24.0, 4.0)
        if enter_ease < 1.0:
            extra = (1.0 - enter_ease) * 7.0
            rect = rect.adjusted(-(pad + extra), -(pad + extra), pad + extra, pad + extra)
        else:
            rect = rect.adjusted(-pad, -pad, pad, pad)

        col = _parse_color(item.get("color"), (0, 212, 255))
        stroke_w = _clamp_f(item.get("stroke_width", 2.2), 1.0, 12.0, 2.2)
        radius = min(_clamp_f(item.get("radius", 10.0), 0.0, 40.0, 10.0), rect.width() * 0.5, rect.height() * 0.5)
        dashed = bool(item.get("dashed", False))
        anim_dash = bool(item.get("animated_dash", False))

        extra_bounds = []
        if item.get("ripple", False):
            extra_bounds.append(self._paint_sonar_rings(painter, rect.center(), max(rect.width(), rect.height()) * 0.45, col, alpha, rings=2))

        if item.get("fill"):
            fc = _parse_color(item.get("fill"), (col.red(), col.green(), col.blue(), 34))
            fc.setAlpha(int(fc.alpha() * alpha))
        else:
            fc = QColor(col.red(), col.green(), col.blue(), int(16 * alpha * pulse_mod))

        painter.setPen(Qt.NoPen)
        painter.setBrush(fc)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(26 * alpha * pulse_mod)), stroke_w + 6.5, dashed, anim_dash, self._phase))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(238 * alpha * pulse_mod)), stroke_w, dashed, anim_dash, self._phase))
        painter.drawRoundedRect(rect, radius, radius)

        if item.get("corners", True):
            _draw_corner_brackets(
                painter,
                rect.adjusted(-1.5, -1.5, 1.5, 1.5),
                arm=13.0,
                color=QColor(248, 250, 252, int(215 * alpha * pulse_mod)),
                width=max(1.7, stroke_w * 0.8),
                radius=radius + 1.5,
            )

        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(painter, label, rect.center().x(), rect.top(), rect.bottom(), col, alpha, int(item.get("font_size") or 10)))

        self._last_item_rects[item["id"]] = QRectF(rect)
        b_pad = stroke_w + 16.0
        self._record_item_bounds(item["id"], rect.adjusted(-b_pad, -b_pad, b_pad, b_pad), extra_bounds)

    def _paint_highlight(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        enter_ease = _ease_out_cubic(enter_t)
        rect = self._resolve_item_rect(item, 180.0, 40.0).adjusted(-3.0, -2.0, 3.0, 2.0)
        col = _parse_color(item.get("color"), (250, 204, 21))
        radius = min(_clamp_f(item.get("radius", 7.0), 0.0, 30.0, 7.0), rect.width() * 0.5, rect.height() * 0.5)
        draw_rect = QRectF(rect.left(), rect.top(), max(4.0, rect.width() * enter_ease), rect.height())

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(col.red(), col.green(), col.blue(), int(70 * alpha * pulse_mod)))
        painter.drawRoundedRect(draw_rect, radius, radius)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(190 * alpha)), 1.3))
        painter.drawRoundedRect(draw_rect, radius, radius)

        extra_bounds = []
        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(painter, label, rect.center().x(), rect.top(), rect.bottom(), col, alpha, int(item.get("font_size") or 10)))

        self._last_item_rects[item["id"]] = QRectF(rect)
        self._record_item_bounds(item["id"], rect.adjusted(-12.0, -12.0, 12.0, 12.0), extra_bounds)

    def _paint_spotlights_composited(self, painter: QPainter, spotlight_entries: list):
        if not spotlight_entries:
            return
        full_rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        veil_path = QPainterPath()
        veil_path.addRect(full_rect)

        max_dim = 0.0
        prepared = []
        for item, enter_t, alpha, pulse_mod in spotlight_entries:
            rect = self._resolve_item_rect(item, 200.0, 100.0)
            pad = _clamp_f(item.get("padding", 10.0), 0.0, 40.0, 10.0)
            target = rect.adjusted(-pad, -pad, pad, pad)
            shape = str(item.get("shape") or "rect").strip().lower()
            dim_opacity = _clamp_f(item.get("dim_opacity", 0.56), 0.1, 0.88, 0.56)
            eff_dim = dim_opacity * alpha
            max_dim = max(max_dim, eff_dim)

            cut_path = QPainterPath()
            radius = min(14.0, target.width() * 0.5, target.height() * 0.5)
            if shape == "circle":
                side = max(target.width(), target.height())
                c = target.center()
                cut_rect = QRectF(c.x() - side * 0.5, c.y() - side * 0.5, side, side)
                cut_path.addEllipse(cut_rect)
            else:
                cut_rect = target
                cut_path.addRoundedRect(cut_rect, radius, radius)

            veil_path = veil_path.subtracted(cut_path)
            prepared.append((item, cut_rect, cut_path, shape, radius, alpha, eff_dim, pulse_mod))
            self._last_item_rects[item["id"]] = QRectF(rect)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(4, 7, 14, int(255.0 * max_dim)))
        painter.drawPath(veil_path)

        for item, cut_rect, cut_path, shape, radius, alpha, eff_dim, pulse_mod in prepared:
            rem_veil = max_dim - eff_dim
            if rem_veil > 0.004:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(4, 7, 14, int(255.0 * rem_veil)))
                painter.drawPath(cut_path)

            col = _parse_color(item.get("color"), (0, 212, 255))
            dashed = bool(item.get("dashed", False))
            anim_dash = bool(item.get("animated_dash", False))
            painter.setBrush(Qt.NoBrush)

            for extra_w, a_val in ((11.0, 20), (5.5, 52), (1.9, 238)):
                pen = _make_stroke_pen(
                    QColor(col.red(), col.green(), col.blue(), int(a_val * alpha * pulse_mod)),
                    extra_w,
                    dashed if extra_w < 3.0 else False,
                    anim_dash if extra_w < 3.0 else False,
                    self._phase,
                )
                painter.setPen(pen)
                if shape == "circle":
                    painter.drawEllipse(cut_rect)
                else:
                    painter.drawRoundedRect(cut_rect, radius, radius)

            if not dashed and not anim_dash:
                painter.setPen(QPen(QColor(248, 250, 252, int(92 * alpha * pulse_mod)), 0.85))
                if shape == "circle":
                    painter.drawEllipse(cut_rect.adjusted(1.0, 1.0, -1.0, -1.0))
                else:
                    painter.drawRoundedRect(cut_rect.adjusted(1.0, 1.0, -1.0, -1.0), max(1.0, radius - 1.0), max(1.0, radius - 1.0))

            label = str(item.get("label") or "").strip()
            if label:
                self._paint_floating_tag(painter, label, cut_rect.center().x(), cut_rect.top(), cut_rect.bottom(), col, alpha, int(item.get("font_size") or 11))

        pb = self._primary_bounds_local()
        hint_text = "Spotlight  ·  Ctrl+Shift+X or Esc×2 to clear"
        h_font = QFont(self._ui_font_fam, 8, QFont.Medium)
        fm = QFontMetrics(h_font)
        hw = float(fm.horizontalAdvance(hint_text)) + 20.0
        hh = float(fm.height()) + 8.0
        candidates = (
            QRectF(pb.right() - hw - 16.0, pb.bottom() - hh - 52.0, hw, hh),
            QRectF((pb.left() + pb.right() - hw) * 0.5, pb.bottom() - hh - 52.0, hw, hh),
            QRectF(pb.left() + 16.0, pb.bottom() - hh - 52.0, hw, hh),
            QRectF((pb.left() + pb.right() - hw) * 0.5, pb.top() + 16.0, hw, hh),
        )
        h_rect = candidates[0]
        for cand in candidates:
            if not any(cand.intersects(occ) for occ in self._frame_occupied_rects):
                h_rect = cand
                break

        h_alpha = min(1.0, max_dim * 1.45)
        painter.setPen(QPen(QColor(255, 255, 255, int(34 * h_alpha)), 0.9))
        painter.setBrush(QColor(12, 16, 26, int(196 * h_alpha)))
        painter.drawRoundedRect(h_rect, hh * 0.5, hh * 0.5)
        painter.setFont(h_font)
        painter.setPen(QColor(186, 198, 218, int(210 * h_alpha)))
        painter.drawText(h_rect, Qt.AlignCenter, hint_text)

    def _paint_arrow_or_line(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        enter_ease = _ease_out_cubic(enter_t)
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        x1_raw = item.get("from_x", item.get("x1"))
        y1_raw = item.get("from_y", item.get("y1"))
        x2_raw = item.get("to_x", item.get("x2"))
        y2_raw = item.get("to_y", item.get("y2"))
        if None in (x1_raw, y1_raw, x2_raw, y2_raw):
            return

        wx_off, wy_off = self._item_window_offset(item)
        x1, y1 = self._map_xy(x1_raw, y1_raw, cm, ss)
        x2, y2 = self._map_xy(x2_raw, y2_raw, cm, ss)
        p0 = QPointF(x1 + wx_off, y1 + wy_off)
        p1 = QPointF(x2 + wx_off, y2 + wy_off)
        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        dist = math.hypot(dx, dy)
        if dist < 2.0:
            return

        col = _parse_color(item.get("color"), (0, 212, 255))
        stroke_w = _clamp_f(item.get("stroke_width", 2.8), 1.0, 14.0, 2.8)
        curved = bool(item.get("curved", item["type"] == "arrow"))
        dashed = bool(item.get("dashed", False))
        anim_dash = bool(item.get("animated_dash", False))

        if curved and dist >= 36.0:
            curve_bias = _clamp_f(item.get("curve", 0.18), -0.45, 0.45, 0.18)
            nx = -dy / dist
            ny = dx / dist
            ctrl = QPointF((p0.x() + p1.x()) * 0.5 + nx * dist * curve_bias, (p0.y() + p1.y()) * 0.5 + ny * dist * curve_bias)
            t = min(1.0, max(0.01, enter_ease))
            q0 = QPointF(p0.x() + (ctrl.x() - p0.x()) * t, p0.y() + (ctrl.y() - p0.y()) * t)
            q1 = QPointF(ctrl.x() + (p1.x() - ctrl.x()) * t, ctrl.y() + (p1.y() - ctrl.y()) * t)
            tip = QPointF(q0.x() + (q1.x() - q0.x()) * t, q0.y() + (q1.y() - q0.y()) * t)
            draw_path = QPainterPath(p0)
            draw_path.quadTo(q0, tip)
            ang = math.atan2(tip.y() - q0.y(), tip.x() - q0.x())
            mid_pt = QPointF(0.25 * p0.x() + 0.5 * ctrl.x() + 0.25 * p1.x(), 0.25 * p0.y() + 0.5 * ctrl.y() + 0.25 * p1.y())
            xs = (p0.x(), ctrl.x(), p1.x())
            ys = (p0.y(), ctrl.y(), p1.y())
        else:
            t = min(1.0, max(0.01, enter_ease))
            tip = QPointF(p0.x() + dx * t, p0.y() + dy * t)
            draw_path = QPainterPath(p0)
            draw_path.lineTo(tip)
            ang = math.atan2(dy, dx)
            mid_pt = QPointF((p0.x() + p1.x()) * 0.5, (p0.y() + p1.y()) * 0.5)
            xs = (p0.x(), p1.x())
            ys = (p0.y(), p1.y())

        painter.setBrush(Qt.NoBrush)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(28 * alpha * pulse_mod)), stroke_w + 6.5, dashed, anim_dash, self._phase))
        painter.drawPath(draw_path)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(248 * alpha * pulse_mod)), stroke_w, dashed, anim_dash, self._phase))
        painter.drawPath(draw_path)

        if enter_t < 0.96:
            _draw_spark(painter, tip, col, alpha * (1.0 - enter_t * 0.3), radius=3.6)

        if item["type"] == "arrow":
            head_t = _clamp_f((enter_t - 0.68) / 0.32, 0.0, 1.0, 1.0)
            head_scale = _ease_out_back(head_t, 1.15) if enter_t < 1.0 else 1.0
            if head_scale > 0.05:
                head_len = max(11.5, stroke_w * 4.2) * head_scale
                spread = 0.44
                left_pt = QPointF(tip.x() - head_len * math.cos(ang - spread), tip.y() - head_len * math.sin(ang - spread))
                right_pt = QPointF(tip.x() - head_len * math.cos(ang + spread), tip.y() - head_len * math.sin(ang + spread))
                poly = QPolygonF([tip, left_pt, right_pt])
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(col.red(), col.green(), col.blue(), int(250 * alpha * pulse_mod)))
                painter.drawPolygon(poly)

        extra_bounds = []
        label = str(item.get("label") or "").strip()
        if label:
            tag_t = _clamp_f((enter_t - 0.42) / 0.36, 0.0, 1.0, 1.0) if enter_t < 1.0 else 1.0
            tag_alpha = alpha * _ease_out_cubic(tag_t)
            if tag_alpha > 0.02:
                extra_bounds.append(self._paint_floating_tag(painter, label, mid_pt.x(), mid_pt.y() - 6.0, mid_pt.y() + 6.0, col, tag_alpha, int(item.get("font_size") or 10)))

        pad = stroke_w + 26.0
        base_r = QRectF(min(xs) - pad, min(ys) - pad, (max(xs) - min(xs)) + pad * 2.0, (max(ys) - min(ys)) + pad * 2.0)
        self._record_item_bounds(item["id"], base_r, extra_bounds)

    def _paint_freehand(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        enter_ease = _ease_out_cubic(enter_t)
        raw_pts = item.get("points")
        if not isinstance(raw_pts, list) or len(raw_pts) < 2:
            return
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        pts = []
        wx_off, wy_off = self._item_window_offset(item)
        for pair in raw_pts:
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                try:
                    lx, ly = self._map_xy(pair[0], pair[1], cm, ss)
                    pts.append(QPointF(lx + wx_off, ly + wy_off))
                except (ValueError, TypeError):
                    continue
        if len(pts) < 2:
            return

        full_path = QPainterPath(pts[0])
        if len(pts) == 2:
            full_path.lineTo(pts[1])
        else:
            for i in range(1, len(pts) - 1):
                mid = QPointF((pts[i].x() + pts[i + 1].x()) * 0.5, (pts[i].y() + pts[i + 1].y()) * 0.5)
                full_path.quadTo(pts[i], mid)
            full_path.lineTo(pts[-1])
        if item.get("closed"):
            full_path.closeSubpath()

        col = _parse_color(item.get("color"), (0, 212, 255))
        stroke_w = _clamp_f(item.get("stroke_width", 3.2), 1.0, 18.0, 3.2)
        dashed = bool(item.get("dashed", False))
        anim_dash = bool(item.get("animated_dash", False))

        if item.get("closed") and item.get("fill") and enter_ease >= 0.92:
            fc = _parse_color(item.get("fill"), (col.red(), col.green(), col.blue(), 44))
            fc.setAlpha(int(fc.alpha() * alpha))
            painter.setPen(Qt.NoPen)
            painter.setBrush(fc)
            painter.drawPath(full_path)

        total_len = full_path.length()
        if enter_ease < 0.995 and total_len > 2.0:
            draw_path, tip = _subpath_by_length(full_path, total_len * enter_ease, total_len, segments=88)
        else:
            draw_path = full_path
            tip = None

        painter.setBrush(Qt.NoBrush)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(30 * alpha * pulse_mod)), stroke_w + 5.6, dashed, anim_dash, self._phase))
        painter.drawPath(draw_path)
        painter.setPen(_make_stroke_pen(QColor(col.red(), col.green(), col.blue(), int(248 * alpha * pulse_mod)), stroke_w, dashed, anim_dash, self._phase))
        painter.drawPath(draw_path)

        if tip is not None and enter_t < 0.97:
            _draw_spark(painter, tip, col, alpha * (1.0 - enter_t * 0.35), radius=3.4)

        xs = [p.x() for p in pts]
        ys = [p.y() for p in pts]
        pad = stroke_w + 22.0
        self._record_item_bounds(item["id"], QRectF(min(xs) - pad, min(ys) - pad, (max(xs) - min(xs)) + pad * 2.0, (max(ys) - min(ys)) + pad * 2.0))

    def _paint_step_badge(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float):
        pop = _ease_out_back(enter_t, 1.35) if enter_t < 1.0 else 1.0
        rect = self._resolve_item_rect(item, 36.0, 36.0)
        if item.get("bbox") is not None:
            center = QPointF(rect.left() - 4.0, rect.top() - 4.0)
        elif item.get("x") is not None and item.get("y") is not None:
            cm = item.get("coord_mode", "px")
            ss = item.get("screen_size")
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            center = QPointF(lx + wx_off, ly + wy_off)
        else:
            center = rect.center()

        col = _parse_color(item.get("color"), (0, 212, 255))
        base_r = _clamp_f(item.get("radius", 16.0), 10.0, 34.0, 16.0)
        r = max(4.0, base_r * (0.35 + 0.65 * pop))
        step_txt = str(item.get("step", item.get("number", "1"))).strip()[:4]

        extra_bounds = []
        if item.get("ripple", False):
            extra_bounds.append(self._paint_sonar_rings(painter, center, base_r, col, alpha, rings=2))

        halo = QRadialGradient(center, r * 1.9)
        halo.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(105 * alpha * pulse_mod)))
        halo.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, r * 1.9, r * 1.9)

        grad = QLinearGradient(QPointF(center.x() - r, center.y() - r), QPointF(center.x() + r, center.y() + r))
        grad.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(248 * alpha)))
        grad.setColorAt(1.0, QColor(max(0, col.red() - 40), max(0, col.green() - 40), min(255, col.blue() + 25), int(248 * alpha)))
        painter.setBrush(grad)
        painter.setPen(QPen(QColor(255, 255, 255, int(220 * alpha)), 1.5))
        painter.drawEllipse(center, r, r)

        font = QFont(self._ui_font_fam, max(9, int(round(base_r * 0.72))), QFont.Bold)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255, int(252 * alpha)))
        painter.drawText(QRectF(center.x() - r, center.y() - r, r * 2.0, r * 2.0), Qt.AlignCenter, step_txt)

        label = str(item.get("label") or "").strip()
        if label:
            extra_bounds.append(self._paint_floating_tag(
                painter,
                label,
                center.x() + base_r + 10.0,
                center.y() - 14.0,
                center.y() + 14.0,
                col,
                alpha,
                int(item.get("font_size") or 10),
                prefer_right=True,
            ))

        badge_r = QRectF(center.x() - base_r * 2.2, center.y() - base_r * 2.2, base_r * 4.4, base_r * 4.4)
        self._last_item_rects[item["id"]] = QRectF(center.x() - base_r, center.y() - base_r, base_r * 2.0, base_r * 2.0)
        self._record_item_bounds(item["id"], badge_r, extra_bounds)

    def _blit_baked_pixmap(self, painter: QPainter, pm: QPixmap, rect: QRectF, pad: float, alpha: float, scale: float):
        painter.save()
        painter.setOpacity(painter.opacity() * alpha)
        if abs(scale - 1.0) > 0.001:
            c = rect.center()
            painter.translate(c)
            painter.scale(scale, scale)
            painter.translate(-c)
        painter.drawPixmap(QPointF(rect.left() - pad, rect.top() - pad), pm)
        painter.restore()

    def _paint_pulse_rim(self, painter: QPainter, rect: QRectF, radius: float, accent: QColor, alpha: float, pulse_mod: float):
        glow_a = max(0.0, (pulse_mod - 0.84) / 0.16)
        if glow_a <= 0.02:
            return
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(90 * glow_a * alpha)), 2.2))
        painter.drawRoundedRect(rect.adjusted(-1.0, -1.0, 1.0, 1.0), radius + 1.0, radius + 1.0)

    def _draw_label_body(self, painter: QPainter, lr: QRectF, text: str, font: QFont, pad_x: float, pad_y: float, plain: bool, accent: QColor, bg_col: QColor, text_col: QColor, radius: float, alpha: float):
        if not plain:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, int(56 * alpha)))
            painter.drawRoundedRect(lr.adjusted(-2.0, 2.0, 2.0, 6.0), radius + 1.0, radius + 1.0)
            bc = QColor(bg_col.red(), bg_col.green(), bg_col.blue(), int(bg_col.alpha() * alpha))
            painter.setBrush(bc)
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(145 * alpha)), 1.1))
            painter.drawRoundedRect(lr, radius, radius)
            painter.setPen(QPen(QColor(255, 255, 255, int(32 * alpha)), 0.85))
            painter.drawLine(QPointF(lr.left() + radius, lr.top() + 0.9), QPointF(lr.right() - radius, lr.top() + 0.9))
        painter.setFont(font)
        tc = QColor(text_col.red(), text_col.green(), text_col.blue(), int(text_col.alpha() * alpha))
        painter.setPen(tc)
        painter.drawText(lr.adjusted(pad_x, pad_y, -pad_x, -pad_y), Qt.AlignCenter | Qt.TextWordWrap, text)

    def _paint_label(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float):
        enter_ease = _ease_out_cubic(enter_t)
        text = str(item.get("text") or item.get("label") or "").strip()
        if not text:
            return
        font_size = int(_clamp_f(item.get("font_size", 14), 9, 64, 14))
        bold = bool(item.get("bold", True))
        plain = bool(item.get("plain", False))
        font = QFont(self._ui_font_fam, font_size, QFont.Bold if bold else QFont.Medium)
        fm = QFontMetrics(font)
        pb = self._primary_bounds_local()
        max_w = pb.width() * 0.65
        bound = fm.boundingRect(0, 0, int(max_w), 600, Qt.TextWordWrap, text)
        pad_x = 16.0
        pad_y = 10.0
        bw = min(max_w + pad_x * 2.0, float(bound.width()) + pad_x * 2.0 + 6.0)
        bh = float(bound.height()) + pad_y * 2.0

        if item.get("x") is not None and item.get("y") is not None:
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], item.get("coord_mode", "px"), item.get("screen_size"))
            base_rect = self._clamp_rect_to_monitor(QRectF(lx + wx_off, ly + wy_off, bw, bh), margin=8.0)
        elif item.get("bbox") is not None:
            b = self._resolve_item_rect(item, bw, bh)
            base_rect = self._clamp_rect_to_monitor(QRectF(b.center().x() - bw * 0.5, b.top() - bh - 10.0, bw, bh), margin=8.0)
        else:
            base_rect = self._resolve_non_overlapping_anchor_rect(item.get("anchor") or "top_center", bw, bh)

        self._frame_floating_rects.append(QRectF(base_rect))
        rect = QRectF(base_rect)
        rect.moveTop(rect.top() + (1.0 - enter_ease) * 8.0 + exit_drift)
        self._last_item_rects[item["id"]] = QRectF(base_rect)
        self._frame_occupied_rects.append(rect.adjusted(-6.0, -6.0, 6.0, 6.0))

        accent = _parse_color(item.get("border_color") or item.get("color"), (0, 212, 255))
        conn_r = self._paint_connector(painter, rect, item, accent, enter_ease, alpha, pulse_mod)

        bg_col = _parse_color(item.get("bg_color"), (14, 18, 28, 238))
        text_col = _parse_color(item.get("text_color") or (item.get("color") if not item.get("bg_color") and plain else None), (248, 250, 252))
        radius = min(_clamp_f(item.get("radius", 11.0), 0.0, 32.0, 11.0), rect.height() * 0.5)
        pad = 12.0

        if item.get("_color_tweens"):
            painter.save()
            if abs(exit_scale - 1.0) > 0.001:
                c = rect.center()
                painter.translate(c)
                painter.scale(exit_scale, exit_scale)
                painter.translate(-c)
            self._draw_label_body(painter, rect, text, font, pad_x, pad_y, plain, accent, bg_col, text_col, radius, alpha)
            painter.restore()
        else:
            dpr = self._primary_dpr()
            ckey = (
                item["id"], "label", text, font_size, bold, plain,
                int(round(bw)), int(round(bh)), round(radius, 1),
                _color_key(accent), _color_key(bg_col), _color_key(text_col), round(dpr, 2),
            )
            pm = self._cache_get(ckey)
            if pm is None:
                pm = QPixmap(max(1, int(math.ceil((bw + pad * 2.0) * dpr))), max(1, int(math.ceil((bh + pad * 2.0) * dpr))))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setRenderHint(QPainter.TextAntialiasing, True)
                self._draw_label_body(p, QRectF(pad, pad, bw, bh), text, font, pad_x, pad_y, plain, accent, bg_col, text_col, radius, 1.0)
                p.end()
                self._cache_put(ckey, pm)
            self._blit_baked_pixmap(painter, pm, rect, pad, alpha, exit_scale)

        if item.get("pulse", False) and not plain:
            self._paint_pulse_rim(painter, rect, radius, accent, alpha, pulse_mod)

        self._record_item_bounds(item["id"], rect.adjusted(-pad - 4.0, -pad - 4.0, pad + 4.0, pad + 6.0), [conn_r])

    def _build_inline_md_doc(self, raw_text: str, width: float, font: QFont, text_col: QColor) -> QTextDocument:
        esc = html.escape(raw_text)
        code_fam = html.escape(self._code_font_fam)
        esc = re.sub(
            r"`([^`]+)`",
            rf"<span style=\"font-family:'{code_fam}';color:#7DD3FC;background-color:#0F172A;\">&nbsp;\1&nbsp;</span>",
            esc,
        )
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<b style=\"color:#F8FAFC;\">\1</b>", esc)
        doc = QTextDocument()
        doc.setDocumentMargin(0.0)
        doc.setDefaultFont(font)
        doc.setTextWidth(max(40.0, float(width)))
        doc.setHtml(f"<div style=\"color:{text_col.name()};\">\n{esc}</div>")
        return doc

    def _layout_card_blocks(self, body: str, inner_w: int, fm_b: QFontMetrics, fm_c: QFontMetrics, f_body: QFont, text_col: QColor) -> list:
        blocks = []
        in_code = False
        for raw_ln in str(body or "").splitlines():
            stripped = raw_ln.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                if raw_ln.startswith("+"):
                    kind = "diff_add"
                elif raw_ln.startswith("-"):
                    kind = "diff_del"
                else:
                    kind = "code"
                txt = raw_ln if raw_ln else " "
                h = max(fm_c.height() + 4, fm_c.boundingRect(0, 0, max(60, inner_w - 16), 300, Qt.TextWordWrap, txt).height() + 4)
                blocks.append((kind, txt, float(h), None))
            else:
                if not stripped:
                    blocks.append(("spacer", "", 6.0, None))
                elif stripped.startswith(("- ", "• ", "* ")):
                    txt = stripped[2:].strip()
                    w_avail = max(60, inner_w - 14)
                    if "**" in txt or "`" in txt:
                        doc = self._build_inline_md_doc(txt, w_avail, f_body, text_col)
                        blocks.append(("bullet", txt, float(math.ceil(doc.size().height()) + 4), doc))
                    else:
                        h = fm_b.boundingRect(0, 0, w_avail, 300, Qt.TextWordWrap, txt).height() + 4
                        blocks.append(("bullet", txt, float(h), None))
                else:
                    w_avail = max(60, inner_w)
                    if "**" in raw_ln or "`" in raw_ln:
                        doc = self._build_inline_md_doc(raw_ln, w_avail, f_body, text_col)
                        blocks.append(("text", raw_ln, float(math.ceil(doc.size().height()) + 4), doc))
                    else:
                        h = fm_b.boundingRect(0, 0, w_avail, 400, Qt.TextWordWrap, raw_ln).height() + 4
                        blocks.append(("text", raw_ln, float(h), None))
        return blocks

    def _draw_card_body(self, p: QPainter, lr: QRectF, title: str, blocks: list, th: float, sep_h: float, f_title: QFont, f_body: QFont, f_code: QFont, accent: QColor, bg_col: QColor, title_col: QColor, text_col: QColor, radius: float, alpha: float):
        p.setPen(Qt.NoPen)
        for dl, dt, dr, db, sa in ((-5.0, 3.0, 5.0, 11.0, 18), (-2.0, 1.5, 2.0, 5.0, 36)):
            p.setBrush(QColor(0, 0, 0, int(sa * alpha)))
            p.drawRoundedRect(lr.adjusted(dl, dt, dr, db), radius + 1.5, radius + 1.5)

        clip = QPainterPath()
        clip.addRoundedRect(lr, radius, radius)
        p.save()
        p.setClipPath(clip)

        bg_g = QLinearGradient(lr.topLeft(), lr.bottomLeft())
        bg_g.setColorAt(0.0, QColor(min(255, bg_col.red() + 10), min(255, bg_col.green() + 12), min(255, bg_col.blue() + 16), int(bg_col.alpha() * alpha)))
        bg_g.setColorAt(1.0, QColor(bg_col.red(), bg_col.green(), bg_col.blue(), int(bg_col.alpha() * alpha)))
        p.setBrush(bg_g)
        p.drawRect(lr)

        glow = QRadialGradient(QPointF(lr.left() + 42.0, lr.top()), max(120.0, lr.width() * 0.55))
        glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(38 * alpha)))
        glow.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        p.setBrush(glow)
        p.drawRect(lr)

        bar_g = QLinearGradient(lr.topLeft(), lr.topRight())
        bar_g.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(220 * alpha)))
        bar_g.setColorAt(0.7, QColor(124, 108, 246, int(130 * alpha)))
        bar_g.setColorAt(1.0, QColor(124, 108, 246, 0))
        p.setBrush(bar_g)
        p.drawRect(QRectF(lr.left(), lr.top(), lr.width(), 2.0))

        cur_y = lr.top() + 14.0
        if title:
            p.setFont(f_title)
            p.setPen(QColor(title_col.red(), title_col.green(), title_col.blue(), int(title_col.alpha() * alpha)))
            p.drawText(QRectF(lr.left() + 17.0, cur_y, lr.width() - 34.0, float(th)), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, title)
            cur_y += float(th)
            if blocks:
                div_y = cur_y + 3.0
                p.setPen(QPen(QColor(255, 255, 255, int(24 * alpha)), 1.0))
                p.drawLine(QPointF(lr.left() + 17.0, div_y), QPointF(lr.right() - 17.0, div_y))
                cur_y += sep_h

        tc = QColor(text_col.red(), text_col.green(), text_col.blue(), int(text_col.alpha() * alpha))
        content_bottom = lr.bottom() - 14.0
        clipped = False

        for idx, (b_kind, b_txt, b_h, b_doc) in enumerate(blocks):
            if cur_y + b_h > content_bottom and idx < len(blocks):
                clipped = True
                break
            if b_kind == "spacer":
                cur_y += b_h
                continue
            if b_kind in ("code", "diff_add", "diff_del"):
                code_r = QRectF(lr.left() + 15.0, cur_y, lr.width() - 30.0, b_h)
                if b_kind == "diff_add":
                    p.setBrush(QColor(16, 185, 129, int(34 * alpha)))
                    txt_c = QColor(110, 231, 183, int(245 * alpha))
                elif b_kind == "diff_del":
                    p.setBrush(QColor(248, 113, 113, int(36 * alpha)))
                    txt_c = QColor(252, 165, 165, int(245 * alpha))
                else:
                    p.setBrush(QColor(8, 12, 20, int(180 * alpha)))
                    txt_c = QColor(186, 230, 253, int(242 * alpha))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(code_r, 4.0, 4.0)
                p.setFont(f_code)
                p.setPen(txt_c)
                p.drawText(code_r.adjusted(7.0, 1.0, -7.0, -1.0), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, b_txt)
            elif b_kind == "bullet":
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), int(225 * alpha)))
                p.drawEllipse(QPointF(lr.left() + 21.0, cur_y + 8.0), 2.5, 2.5)
                if b_doc is not None:
                    p.save()
                    p.setOpacity(p.opacity() * alpha)
                    p.translate(lr.left() + 31.0, cur_y)
                    b_doc.drawContents(p)
                    p.restore()
                else:
                    p.setFont(f_body)
                    p.setPen(tc)
                    p.drawText(QRectF(lr.left() + 31.0, cur_y, lr.width() - 48.0, b_h), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, b_txt)
            else:
                if b_doc is not None:
                    p.save()
                    p.setOpacity(p.opacity() * alpha)
                    p.translate(lr.left() + 17.0, cur_y)
                    b_doc.drawContents(p)
                    p.restore()
                else:
                    p.setFont(f_body)
                    p.setPen(tc)
                    p.drawText(QRectF(lr.left() + 17.0, cur_y, lr.width() - 34.0, b_h), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, b_txt)
            cur_y += b_h

        if clipped:
            fade_r = QRectF(lr.left(), lr.bottom() - 28.0, lr.width(), 28.0)
            fg = QLinearGradient(fade_r.topLeft(), fade_r.bottomLeft())
            fg.setColorAt(0.0, QColor(bg_col.red(), bg_col.green(), bg_col.blue(), 0))
            fg.setColorAt(0.65, QColor(bg_col.red(), bg_col.green(), bg_col.blue(), int(238 * alpha)))
            fg.setColorAt(1.0, QColor(bg_col.red(), bg_col.green(), bg_col.blue(), int(248 * alpha)))
            p.setPen(Qt.NoPen)
            p.setBrush(fg)
            p.drawRect(fade_r)
            p.setFont(QFont(self._ui_font_fam, 8, QFont.Medium))
            p.setPen(QColor(148, 163, 184, int(215 * alpha)))
            p.drawText(QRectF(lr.left() + 17.0, lr.bottom() - 20.0, lr.width() - 34.0, 16.0), Qt.AlignRight | Qt.AlignVCenter, "...")

        p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, int(28 * alpha)), 0.9))
        p.drawRoundedRect(lr.adjusted(0.5, 0.5, -0.5, -0.5), max(1.0, radius - 0.5), max(1.0, radius - 0.5))
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(115 * alpha)), 1.0))
        p.drawRoundedRect(lr, radius, radius)

    def _paint_card(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float):
        enter_ease = _ease_out_cubic(enter_t)
        pop_scale = (0.95 + 0.05 * _ease_out_back(enter_t, 1.05)) if enter_t < 1.0 else 1.0
        title = str(item.get("title") or "").strip()
        body = str(item.get("text") or item.get("body") or "").strip()
        if not title and not body:
            return

        title_size = int(_clamp_f(item.get("title_size", 12), 9, 40, 12))
        body_size = int(_clamp_f(item.get("font_size", 10), 8, 36, 10))
        pb = self._primary_bounds_local()
        max_card_h = max(180.0, pb.height() * 0.72)
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        if item.get("w") is not None:
            card_w, _ = self._map_wh(item["w"], 100.0, cm, ss)
            card_w = max(180.0, min(pb.width() * 0.72, card_w))
        else:
            card_w = 344.0

        req_h = None
        if item.get("h") is not None:
            _, req_h = self._map_wh(100.0, item["h"], cm, ss)
            req_h = min(max_card_h, req_h)

        accent = _parse_color(item.get("color") or item.get("border_color"), (0, 212, 255))
        bg_col = _parse_color(item.get("bg_color"), (13, 17, 27, 240))
        title_col = _parse_color(item.get("title_color"), (248, 250, 252))
        text_col = _parse_color(item.get("text_color"), (218, 226, 240))
        radius_raw = _clamp_f(item.get("radius", 15.0), 0.0, 32.0, 15.0)
        pad = 14.0
        color_morphing = bool(item.get("_color_tweens"))

        if color_morphing:
            f_title = QFont(self._ui_font_fam, title_size, QFont.Bold)
            f_body = QFont(self._ui_font_fam, body_size, QFont.Normal)
            f_code = QFont(self._code_font_fam, max(8, body_size - 1), QFont.Normal)
            fm_t = QFontMetrics(f_title)
            fm_b = QFontMetrics(f_body)
            fm_c = QFontMetrics(f_code)
            inner_w = int(card_w - 34.0)
            th = (fm_t.boundingRect(0, 0, inner_w, 200, Qt.TextWordWrap, title).height() + 6) if title else 0
            blocks = self._layout_card_blocks(body, inner_w, fm_b, fm_c, f_body, text_col) if body else []
            bh = sum(b[2] for b in blocks) + (4.0 if blocks else 0.0)
            sep_h = 10.0 if (title and body) else 0.0
            auto_h = min(max_card_h, max(62.0, float(th) + sep_h + bh + 28.0))
            card_h = max(auto_h, req_h) if req_h is not None else auto_h
            radius = min(radius_raw, card_h * 0.5)
            pm = None
        else:
            dpr = self._primary_dpr()
            ckey = (
                item["id"], "card", title, body, title_size, body_size,
                int(round(card_w)), int(round(req_h)) if req_h is not None else 0,
                int(round(max_card_h)), round(radius_raw, 1), _color_key(accent), _color_key(bg_col),
                _color_key(title_col), _color_key(text_col), round(dpr, 2),
            )
            cached = self._cache_get(ckey)
            if cached is None:
                f_title = QFont(self._ui_font_fam, title_size, QFont.Bold)
                f_body = QFont(self._ui_font_fam, body_size, QFont.Normal)
                f_code = QFont(self._code_font_fam, max(8, body_size - 1), QFont.Normal)
                fm_t = QFontMetrics(f_title)
                fm_b = QFontMetrics(f_body)
                fm_c = QFontMetrics(f_code)
                inner_w = int(card_w - 34.0)
                th = (fm_t.boundingRect(0, 0, inner_w, 200, Qt.TextWordWrap, title).height() + 6) if title else 0
                blocks = self._layout_card_blocks(body, inner_w, fm_b, fm_c, f_body, text_col) if body else []
                bh = sum(b[2] for b in blocks) + (4.0 if blocks else 0.0)
                sep_h = 10.0 if (title and body) else 0.0
                auto_h = min(max_card_h, max(62.0, float(th) + sep_h + bh + 28.0))
                card_h = max(auto_h, req_h) if req_h is not None else auto_h
                radius = min(radius_raw, card_h * 0.5)

                pm = QPixmap(max(1, int(math.ceil((card_w + pad * 2.0) * dpr))), max(1, int(math.ceil((card_h + pad * 2.0) * dpr))))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setRenderHint(QPainter.TextAntialiasing, True)
                self._draw_card_body(p, QRectF(pad, pad, card_w, card_h), title, blocks, th, sep_h, f_title, f_body, f_code, accent, bg_col, title_col, text_col, radius, 1.0)
                p.end()
                cached = (pm, card_w, card_h, radius)
                self._cache_put(ckey, cached)
            pm, card_w, card_h, radius = cached

        if item.get("x") is not None and item.get("y") is not None:
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            base_rect = self._clamp_rect_to_monitor(QRectF(lx + wx_off, ly + wy_off, card_w, card_h), margin=10.0)
        else:
            base_rect = self._resolve_non_overlapping_anchor_rect(item.get("anchor") or "top_right", card_w, card_h)

        self._frame_floating_rects.append(QRectF(base_rect))
        rect = QRectF(base_rect)
        rect.moveTop(rect.top() + (1.0 - enter_ease) * 10.0 + exit_drift)
        self._last_item_rects[item["id"]] = QRectF(base_rect)
        self._frame_occupied_rects.append(rect.adjusted(-6.0, -6.0, 6.0, 6.0))

        conn_r = self._paint_connector(painter, rect, item, accent, enter_ease, alpha, pulse_mod)
        sc = pop_scale * exit_scale
        if pm is not None:
            self._blit_baked_pixmap(painter, pm, rect, pad, alpha, sc)
        else:
            painter.save()
            if abs(sc - 1.0) > 0.001:
                c = rect.center()
                painter.translate(c)
                painter.scale(sc, sc)
                painter.translate(-c)
            self._draw_card_body(painter, rect, title, blocks, th, sep_h, f_title, f_body, f_code, accent, bg_col, title_col, text_col, radius, alpha)
            painter.restore()

        if item.get("pulse", False):
            self._paint_pulse_rim(painter, rect, radius, accent, alpha, pulse_mod)

        self._record_item_bounds(item["id"], rect.adjusted(-pad - 4.0, -pad - 4.0, pad + 4.0, pad + 4.0), [conn_r])

    def _paint_widget(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float, now: float):
        enter_ease = _ease_out_cubic(enter_t)
        pop_scale = (0.95 + 0.05 * _ease_out_back(enter_t, 1.05)) if enter_t < 1.0 else 1.0
        variant = str(item.get("variant") or "scoreboard").strip().lower()
        title = str(item.get("title") or variant.capitalize()).strip()
        accent = _parse_color(item.get("color"), (0, 212, 255))
        bg_col = _parse_color(item.get("bg_color"), (13, 17, 27, 242))

        rows = item.get("rows") if isinstance(item.get("rows"), list) else []
        if variant == "scoreboard":
            card_w = 282.0
            card_h = 56.0 + max(1, min(8, len(rows))) * 30.0
        elif variant == "checklist":
            card_w = 316.0
            extra_more = 20.0 if len(rows) > 10 else 0.0
            card_h = 56.0 + max(1, min(10, len(rows))) * 28.0 + extra_more
        elif variant == "timer":
            card_w = 256.0
            card_h = 104.0
        elif variant in ("metric", "sparkline"):
            card_w = 290.0
            card_h = 128.0
        else:
            card_w = 304.0
            card_h = 98.0

        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        if item.get("w") is not None:
            w_m, _ = self._map_wh(item["w"], 100.0, cm, ss)
            card_w = max(210.0, w_m)
        if item.get("x") is not None and item.get("y") is not None:
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            base_rect = self._clamp_rect_to_monitor(QRectF(lx + wx_off, ly + wy_off, card_w, card_h), margin=10.0)
        else:
            base_rect = self._resolve_non_overlapping_anchor_rect(item.get("anchor") or "top_right", card_w, card_h)

        self._frame_floating_rects.append(QRectF(base_rect))
        rect = QRectF(base_rect)
        rect.moveTop(rect.top() + (1.0 - enter_ease) * 10.0 + exit_drift)
        pad = 12.0
        self._last_item_rects[item["id"]] = QRectF(base_rect)
        self._frame_occupied_rects.append(rect.adjusted(-6.0, -6.0, 6.0, 6.0))
        self._record_item_bounds(item["id"], rect.adjusted(-pad - 4.0, -pad - 4.0, pad + 4.0, pad + 4.0))

        is_dynamic = (
            variant in ("timer", "progress")
            or bool(item.get("_color_tweens"))
            or bool(item.get("_row_springs"))
            or bool(item.get("_springs") and "value" in item["_springs"])
        )
        dpr = self._primary_dpr()

        if not is_dynamic:
            rows_sig = json.dumps(rows[:10], sort_keys=True, default=str) if rows else ""
            vals_sig = json.dumps(item.get("values") or item.get("points") or [], default=str)
            ckey = (
                item["id"], "widget", variant, title, int(round(card_w)), int(round(card_h)),
                _color_key(accent), _color_key(bg_col), rows_sig, vals_sig,
                str(item.get("display_value") or item.get("value") or ""),
                str(item.get("delta") or ""), round(dpr, 2),
            )
            pm = self._cache_get(ckey)
            if pm is None:
                pm = QPixmap(max(1, int(math.ceil((card_w + pad * 2.0) * dpr))), max(1, int(math.ceil((card_h + pad * 2.0) * dpr))))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setRenderHint(QPainter.TextAntialiasing, True)
                self._draw_widget_body(p, QRectF(pad, pad, card_w, card_h), item, variant, title, accent, bg_col, 1.0, 1.0, now)
                p.end()
                self._cache_put(ckey, pm)
            self._blit_baked_pixmap(painter, pm, rect, pad, alpha, pop_scale * exit_scale)
            if item.get("pulse", False):
                self._paint_pulse_rim(painter, rect, 14.0, accent, alpha, pulse_mod)
            return

        painter.save()
        sc = pop_scale * exit_scale
        if abs(sc - 1.0) > 0.001:
            c = rect.center()
            painter.translate(c)
            painter.scale(sc, sc)
            painter.translate(-c)
        self._draw_widget_body(painter, rect, item, variant, title, accent, bg_col, alpha, pulse_mod, now)
        painter.restore()

    def _draw_widget_body(self, painter: QPainter, rect: QRectF, item: dict, variant: str, title: str, accent: QColor, bg_col: QColor, alpha: float, pulse_mod: float, now: float):
        f_title = QFont(self._ui_font_fam, 11, QFont.Bold)
        f_row = QFont(self._ui_font_fam, 10, QFont.Medium)
        f_score = QFont(self._code_font_fam, 11, QFont.Bold)
        fm_row = QFontMetrics(f_row)
        rows = item.get("rows") if isinstance(item.get("rows"), list) else []
        radius = 14.0

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, int(44 * alpha)))
        painter.drawRoundedRect(rect.adjusted(-3.0, 2.0, 3.0, 7.0), radius + 1.0, radius + 1.0)

        bg_g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg_g.setColorAt(0.0, QColor(min(255, bg_col.red() + 8), min(255, bg_col.green() + 10), min(255, bg_col.blue() + 14), int(bg_col.alpha() * alpha)))
        bg_g.setColorAt(1.0, QColor(bg_col.red(), bg_col.green(), bg_col.blue(), int(bg_col.alpha() * alpha)))
        painter.setBrush(bg_g)
        painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(122 * alpha * pulse_mod)), 1.05))
        painter.drawRoundedRect(rect, radius, radius)

        painter.setPen(QPen(QColor(255, 255, 255, int(30 * alpha)), 0.85))
        painter.drawLine(QPointF(rect.left() + radius, rect.top() + 0.9), QPointF(rect.right() - radius, rect.top() + 0.9))

        painter.setFont(f_title)
        painter.setPen(QColor(248, 250, 252, int(248 * alpha)))
        fm_t = QFontMetrics(f_title)
        elided_title = fm_t.elidedText(title, Qt.ElideRight, int(rect.width() - 32.0))
        painter.drawText(QRectF(rect.left() + 16.0, rect.top() + 11.0, rect.width() - 32.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, elided_title)

        div_y = rect.top() + 39.0
        painter.setPen(QPen(QColor(255, 255, 255, int(22 * alpha)), 1.0))
        painter.drawLine(QPointF(rect.left() + 14.0, div_y), QPointF(rect.right() - 14.0, div_y))

        cur_y = div_y + 8.0
        if variant == "scoreboard":
            fm_score = QFontMetrics(f_score)
            score_widths = [
                float(fm_score.horizontalAdvance(str(r.get("score", r.get("value", 0))))) + 12.0
                for r in rows[:8]
                if isinstance(r, dict)
            ]
            score_w = max(54.0, min(rect.width() * 0.45, max(score_widths) if score_widths else 58.0))
            name_w = max(60.0, rect.width() - score_w - 52.0)
            for row in rows[:8]:
                if not isinstance(row, dict):
                    continue
                r_name = fm_row.elidedText(str(row.get("name") or row.get("label") or row.get("text") or "").strip(), Qt.ElideRight, int(name_w))
                r_val = fm_score.elidedText(str(row.get("score", row.get("value", 0))), Qt.ElideRight, int(score_w))
                r_col = _parse_color(row.get("color"), (accent.red(), accent.green(), accent.blue()))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(r_col.red(), r_col.green(), r_col.blue(), int(235 * alpha)))
                painter.drawEllipse(QPointF(rect.left() + 20.0, cur_y + 11.0), 3.6, 3.6)
                painter.setFont(f_row)
                painter.setPen(QColor(226, 232, 240, int(242 * alpha)))
                painter.drawText(QRectF(rect.left() + 31.0, cur_y, name_w, 22.0), Qt.AlignLeft | Qt.AlignVCenter, r_name)
                painter.setFont(f_score)
                painter.setPen(QColor(r_col.red(), r_col.green(), r_col.blue(), int(250 * alpha)))
                painter.drawText(QRectF(rect.right() - score_w - 16.0, cur_y, score_w, 22.0), Qt.AlignRight | Qt.AlignVCenter, r_val)
                cur_y += 30.0
        elif variant == "checklist":
            txt_w = max(80.0, rect.width() - 56.0)
            f_done = QFont(f_row)
            f_done.setStrikeOut(True)
            for row in rows[:10]:
                if not isinstance(row, dict):
                    continue
                done = bool(row.get("done", False))
                txt = fm_row.elidedText(
                    str(row.get("text") or row.get("label") or row.get("name") or row.get("title") or "").strip(),
                    Qt.ElideRight,
                    int(txt_w),
                )
                box_r = QRectF(rect.left() + 16.0, cur_y + 4.0, 14.0, 14.0)
                if done:
                    painter.setBrush(QColor(52, 211, 153, int(225 * alpha)))
                    painter.setPen(Qt.NoPen)
                    painter.drawRoundedRect(box_r, 4.0, 4.0)
                    painter.setPen(QPen(QColor(10, 14, 22, int(250 * alpha)), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    ck = QPainterPath()
                    ck.moveTo(box_r.left() + 3.2, box_r.center().y())
                    ck.lineTo(box_r.center().x() - 0.8, box_r.bottom() - 3.2)
                    ck.lineTo(box_r.right() - 3.0, box_r.top() + 3.6)
                    painter.drawPath(ck)
                    painter.setFont(f_done)
                    painter.setPen(QColor(148, 163, 184, int(190 * alpha)))
                else:
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(185 * alpha)), 1.3))
                    painter.drawRoundedRect(box_r, 4.0, 4.0)
                    painter.setFont(f_row)
                    painter.setPen(QColor(238, 243, 252, int(242 * alpha)))
                painter.drawText(QRectF(rect.left() + 38.0, cur_y, txt_w, 22.0), Qt.AlignLeft | Qt.AlignVCenter, txt)
                cur_y += 28.0
            if len(rows) > 10:
                painter.setFont(QFont(self._ui_font_fam, 8, QFont.Medium))
                painter.setPen(QColor(148, 163, 184, int(200 * alpha)))
                painter.drawText(QRectF(rect.left() + 38.0, cur_y - 2.0, txt_w, 18.0), Qt.AlignLeft | Qt.AlignVCenter, f"+{len(rows) - 10} more...")
        elif variant == "timer":
            duration_s = max(1.0, _clamp_f(item.get("duration_s", 60.0), 1.0, 86400.0, 60.0))
            mode = str(item.get("mode") or "down").strip().lower()
            is_paused = bool(item.get("paused", False))
            origin = float(item.get("_timer_origin", item.get("_start_at", item.get("_created_at", now))))
            elapsed = float(item.get("_paused_elapsed", 0.0)) if is_paused else max(0.0, now - origin)
            if mode == "up":
                shown = elapsed
                frac = min(1.0, elapsed / duration_s)
                is_done = False
            else:
                shown = max(0.0, duration_s - elapsed)
                frac = max(0.0, min(1.0, shown / duration_s))
                is_done = (not is_paused) and (elapsed >= duration_s)
            total_sec = int(shown)
            hrs = total_sec // 3600
            mins = (total_sec % 3600) // 60
            secs = total_sec % 60
            time_str = f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
            f_big = QFont(self._code_font_fam, 16 if hrs > 0 else 19, QFont.Bold)
            painter.setFont(f_big)
            if is_done:
                t_col = QColor(52, 211, 153, int(252 * alpha))
            elif is_paused:
                t_col = QColor(245, 158, 11, int(245 * alpha))
            else:
                t_col = QColor(248, 250, 252, int(250 * alpha))
            painter.setPen(t_col)
            painter.drawText(QRectF(rect.left() + 16.0, cur_y - 2.0, rect.width() - 92.0, 30.0), Qt.AlignLeft | Qt.AlignVCenter, time_str)

            if is_paused or is_done:
                badge_txt = "PAUSED" if is_paused else "DONE"
                b_col = QColor(245, 158, 11) if is_paused else QColor(52, 211, 153)
                badge_r = QRectF(rect.right() - 78.0, cur_y + 3.0, 62.0, 20.0)
                painter.setPen(QPen(QColor(b_col.red(), b_col.green(), b_col.blue(), int(180 * alpha)), 1.0))
                painter.setBrush(QColor(b_col.red(), b_col.green(), b_col.blue(), int(34 * alpha)))
                painter.drawRoundedRect(badge_r, 6.0, 6.0)
                painter.setFont(QFont(self._ui_font_fam, 7, QFont.Bold))
                painter.setPen(QColor(b_col.red(), b_col.green(), b_col.blue(), int(248 * alpha)))
                painter.drawText(badge_r, Qt.AlignCenter, badge_txt)

            if is_done and (elapsed - duration_s) < _TIMER_DONE_GLOW_S:
                done_pulse = 0.55 + 0.45 * math.sin(self._phase * 3.0)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(52, 211, 153, int(140 * done_pulse * alpha)), 2.2))
                painter.drawRoundedRect(rect.adjusted(-1.0, -1.0, 1.0, 1.0), radius + 1.0, radius + 1.0)

            track = QRectF(rect.left() + 16.0, cur_y + 34.0, rect.width() - 32.0, 8.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(24 * alpha)))
            painter.drawRoundedRect(track, 4.0, 4.0)
            if is_done:
                painter.setBrush(QColor(52, 211, 153, int(220 * alpha)))
                painter.drawRoundedRect(track, 4.0, 4.0)
            elif frac > 0.01:
                fg = QLinearGradient(track.topLeft(), track.topRight())
                if is_paused:
                    fg.setColorAt(0.0, QColor(245, 158, 11, int(225 * alpha)))
                    fg.setColorAt(1.0, QColor(251, 146, 60, int(225 * alpha)))
                else:
                    fg.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(245 * alpha)))
                    fg.setColorAt(1.0, QColor(124, 108, 246, int(245 * alpha)))
                painter.setBrush(fg)
                painter.drawRoundedRect(QRectF(track.left(), track.top(), max(6.0, track.width() * frac), track.height()), 4.0, 4.0)
        elif variant in ("metric", "sparkline"):
            springs = item.get("_springs") or {}
            if "value" in springs:
                sp_v = springs["value"]
                val_str = _format_rolled_number(float(item.get("value", sp_v["pos"])), float(sp_v["target"]))
            else:
                val_str = str(item.get("display_value") if item.get("display_value") is not None else item.get("value", "0"))
            delta_str = str(item.get("delta") or "").strip()
            f_big = QFont(self._code_font_fam, 17, QFont.Bold)
            painter.setFont(f_big)
            painter.setPen(QColor(248, 250, 252, int(252 * alpha)))
            painter.drawText(QRectF(rect.left() + 16.0, cur_y - 2.0, rect.width() - 105.0, 28.0), Qt.AlignLeft | Qt.AlignVCenter, val_str)
            if delta_str:
                is_neg = delta_str.startswith("-")
                d_col = QColor(248, 113, 113, int(240 * alpha)) if is_neg else QColor(52, 211, 153, int(240 * alpha))
                painter.setFont(f_row)
                painter.setPen(d_col)
                painter.drawText(QRectF(rect.right() - 96.0, cur_y + 2.0, 80.0, 22.0), Qt.AlignRight | Qt.AlignVCenter, delta_str)

            raw_vals = item.get("values") or item.get("points") or []
            nums = []
            for v in raw_vals:
                try:
                    nums.append(float(v))
                except (ValueError, TypeError):
                    pass
            if len(nums) >= 2:
                chart_r = QRectF(rect.left() + 16.0, cur_y + 32.0, rect.width() - 32.0, 38.0)
                lo, hi = min(nums), max(nums)
                span = max(1e-6, hi - lo)
                sp_path = QPainterPath()
                for i, nv in enumerate(nums):
                    px = chart_r.left() + (i / float(len(nums) - 1)) * chart_r.width()
                    py = chart_r.bottom() - ((nv - lo) / span) * chart_r.height()
                    if i == 0:
                        sp_path.moveTo(px, py)
                    else:
                        sp_path.lineTo(px, py)
                fill_path = QPainterPath(sp_path)
                fill_path.lineTo(chart_r.right(), chart_r.bottom())
                fill_path.lineTo(chart_r.left(), chart_r.bottom())
                fill_path.closeSubpath()
                fg = QLinearGradient(chart_r.topLeft(), chart_r.bottomLeft())
                fg.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(68 * alpha)))
                fg.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
                painter.setPen(Qt.NoPen)
                painter.setBrush(fg)
                painter.drawPath(fill_path)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(240 * alpha)), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawPath(sp_path)
        else:
            val = _clamp_f(item.get("value", 0.0), 0.0, 1e9, 0.0)
            mx = max(0.0001, _clamp_f(item.get("max", 100.0), 0.0001, 1e9, 100.0))
            frac = max(0.0, min(1.0, val / mx))
            pct_int = int(round(frac * 100.0))
            sub = str(item.get("subtitle") or f"{pct_int}%").strip()
            painter.setFont(f_row)
            painter.setPen(QColor(203, 213, 225, int(232 * alpha)))
            painter.drawText(QRectF(rect.left() + 16.0, cur_y, rect.width() - 82.0, 20.0), Qt.AlignLeft | Qt.AlignVCenter, sub)
            painter.setFont(f_score)
            painter.setPen(QColor(accent.red(), accent.green(), accent.blue(), int(245 * alpha)))
            painter.drawText(QRectF(rect.right() - 68.0, cur_y, 52.0, 20.0), Qt.AlignRight | Qt.AlignVCenter, f"{pct_int}%")
            track = QRectF(rect.left() + 16.0, cur_y + 26.0, rect.width() - 32.0, 10.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(24 * alpha)))
            painter.drawRoundedRect(track, 5.0, 5.0)
            fill_r = QRectF(track.left(), track.top(), max(6.0, track.width() * frac), track.height())
            fg = QLinearGradient(track.topLeft(), track.topRight())
            fg.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), int(245 * alpha)))
            fg.setColorAt(1.0, QColor(124, 108, 246, int(245 * alpha)))
            painter.setBrush(fg)
            painter.drawRoundedRect(fill_r, 5.0, 5.0)

    @staticmethod
    def _compute_diagram_layout(nodes: list, edges: list, direction: str) -> tuple:
        valid_nodes = []
        node_order = []
        seen_ids = set()
        for idx, nd in enumerate(nodes):
            if not isinstance(nd, dict):
                continue
            nid = str(nd.get("id") or f"n{idx}").strip()
            if nid in seen_ids:
                nid = f"{nid}_{idx}"
            seen_ids.add(nid)
            valid_nodes.append((nid, nd))
            node_order.append(nid)

        if not valid_nodes:
            return {}, [], 1.0, 1.0

        all_explicit = all(("col" in nd and "row" in nd) for _, nd in valid_nodes)
        if all_explicit:
            raw_coords = {}
            occupied = set()
            has_collision = False
            for nid, nd in valid_nodes:
                try:
                    c = float(nd["col"])
                    r = float(nd["row"])
                except (ValueError, TypeError):
                    has_collision = True
                    break
                cell = (round(c, 2), round(r, 2))
                if cell in occupied:
                    has_collision = True
                    break
                occupied.add(cell)
                raw_coords[nid] = (c, r)
            if not has_collision:
                min_c = min(v[0] for v in raw_coords.values())
                min_r = min(v[1] for v in raw_coords.values())
                grid = {k: (v[0] - min_c, v[1] - min_r) for k, v in raw_coords.items()}
                span_c = max(v[0] for v in grid.values()) + 1.0
                span_r = max(v[1] for v in grid.values()) + 1.0
                return grid, node_order, span_c, span_r

        adj = {nid: [] for nid in node_order}
        preds = {nid: [] for nid in node_order}
        in_deg = {nid: 0 for nid in node_order}
        for ed in edges:
            if not isinstance(ed, dict):
                continue
            sid = str(ed.get("from") or "").strip()
            did = str(ed.get("to") or "").strip()
            if sid in adj and did in adj and sid != did and did not in adj[sid]:
                adj[sid].append(did)
                preds[did].append(sid)
                in_deg[did] += 1

        layers = {}
        rem_deg = dict(in_deg)
        queue = [nid for nid in node_order if rem_deg[nid] == 0]
        for nid in queue:
            layers[nid] = 0

        while len(layers) < len(node_order):
            if not queue:
                next_seed = next(n for n in node_order if n not in layers)
                vis_p = [layers[p] for p in preds[next_seed] if p in layers]
                layers[next_seed] = (max(vis_p) + 1) if vis_p else 0
                queue.append(next_seed)
            while queue:
                u = queue.pop(0)
                u_layer = layers[u]
                for v in adj[u]:
                    if v in layers:
                        continue
                    rem_deg[v] -= 1
                    if rem_deg[v] <= 0:
                        vis_p = [layers[p] for p in preds[v] if p in layers]
                        layers[v] = max(u_layer + 1, (max(vis_p) + 1) if vis_p else 0)
                        queue.append(v)

        by_layer = {}
        for nid in node_order:
            lv = layers.get(nid, 0)
            by_layer.setdefault(lv, []).append(nid)

        max_in_layer = max(len(v) for v in by_layer.values())
        grid = {}
        for lv in sorted(by_layer.keys()):
            lv_nodes = by_layer[lv]
            offset = (max_in_layer - len(lv_nodes)) * 0.5
            for slot_idx, nid in enumerate(lv_nodes):
                if direction == "tb":
                    grid[nid] = (offset + float(slot_idx), float(lv))
                else:
                    grid[nid] = (float(lv), offset + float(slot_idx))

        span_c = max(v[0] for v in grid.values()) + 1.0
        span_r = max(v[1] for v in grid.values()) + 1.0
        return grid, node_order, span_c, span_r

    def _draw_diagram_body(self, painter: QPainter, container: QRectF, item: dict, nodes: list, edges: list, groups: list, node_grid: dict, node_order: list, title: str, accent: QColor, node_w: float, node_h: float, gap_x: float, gap_y: float, header_h: float, pad: float, group_extra_top: float, scale: float, enter_t: float, alpha: float, pulse_mod: float):
        if bool(item.get("backdrop", True)):
            bg_col = _parse_color(item.get("bg_color"), (11, 15, 24, 234))
            bg_col.setAlpha(int(bg_col.alpha() * alpha))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, int(52 * alpha)))
            painter.drawRoundedRect(container.adjusted(-3.0, 2.0, 3.0, 8.0), 17.0, 17.0)
            painter.setBrush(bg_col)
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(108 * alpha)), 1.05))
            painter.drawRoundedRect(container, 16.0, 16.0)
            painter.setPen(QPen(QColor(255, 255, 255, int(28 * alpha)), 0.85))
            painter.drawLine(QPointF(container.left() + 16.0, container.top() + 0.9), QPointF(container.right() - 16.0, container.top() + 0.9))

        if title:
            f_hdr = QFont(self._ui_font_fam, max(9, int(round(11 * scale))), QFont.Bold)
            fm_hdr = QFontMetrics(f_hdr)
            t_w = max(40.0, container.width() - 36.0 * scale)
            painter.setFont(f_hdr)
            painter.setPen(QColor(248, 250, 252, int(246 * alpha)))
            painter.drawText(
                QRectF(container.left() + 18.0 * scale, container.top() + 10.0 * scale, t_w, 24.0 * scale),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_hdr.elidedText(title, Qt.ElideRight, int(t_w)),
            )

        node_rects = {}
        node_meta = {}
        for idx, nd in enumerate(nodes):
            if not isinstance(nd, dict):
                continue
            nid = node_order[len(node_meta)] if len(node_meta) < len(node_order) else str(nd.get("id") or f"n{idx}").strip()
            c, r = node_grid.get(nid, (float(idx), 0.0))
            nx = container.left() + (pad + c * (node_w + gap_x)) * scale
            ny = container.top() + (pad + header_h + group_extra_top + r * (node_h + gap_y)) * scale
            node_rects[nid] = QRectF(nx, ny, node_w * scale, node_h * scale)
            node_meta[nid] = nd

        if groups:
            grp_alpha = alpha * _ease_out_cubic(min(1.0, enter_t * 1.4))
            f_grp = QFont(self._ui_font_fam, max(7, int(round(8.5 * scale))), QFont.Bold)
            fm_grp = QFontMetrics(f_grp)
            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                member_ids = [str(m).strip() for m in (grp.get("nodes") or []) if str(m).strip() in node_rects]
                if not member_ids:
                    continue
                g_rect = QRectF(node_rects[member_ids[0]])
                for mid in member_ids[1:]:
                    g_rect = g_rect.united(node_rects[mid])
                g_pad = 14.0 * scale
                g_top_pad = 24.0 * scale
                g_box = g_rect.adjusted(-g_pad, -g_top_pad, g_pad, g_pad)
                gc = _parse_color(grp.get("color"), (124, 108, 246))
                painter.setBrush(QColor(gc.red(), gc.green(), gc.blue(), int(18 * grp_alpha)))
                painter.setPen(_make_stroke_pen(QColor(gc.red(), gc.green(), gc.blue(), int(125 * grp_alpha)), 1.15, dashed=True))
                painter.drawRoundedRect(g_box, 12.0 * scale, 12.0 * scale)
                g_lbl = str(grp.get("label") or grp.get("title") or "").strip()
                if g_lbl:
                    painter.setFont(f_grp)
                    painter.setPen(QColor(gc.red(), gc.green(), gc.blue(), int(235 * grp_alpha)))
                    g_lbl_w = max(40.0, g_box.width() - 20.0 * scale)
                    painter.drawText(
                        QRectF(g_box.left() + 10.0 * scale, g_box.top() + 3.0 * scale, g_lbl_w, 18.0 * scale),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        fm_grp.elidedText(g_lbl.upper(), Qt.ElideRight, int(g_lbl_w)),
                    )

        edge_pairs = set()
        for ed in edges:
            if isinstance(ed, dict):
                s_k = str(ed.get("from") or "").strip()
                d_k = str(ed.get("to") or "").strip()
                if s_k and d_k:
                    edge_pairs.add((s_k, d_k))

        edge_t = _clamp_f((enter_t - 0.30) / 0.70, 0.0, 1.0, 1.0) if enter_t < 1.0 else 1.0
        edge_ease = _ease_out_cubic(edge_t)

        for ed in edges:
            if not isinstance(ed, dict) or edge_ease <= 0.02:
                continue
            sid = str(ed.get("from") or "").strip()
            did = str(ed.get("to") or "").strip()
            src = node_rects.get(sid)
            dst = node_rects.get(did)
            if src is None or dst is None:
                continue
            ec = _parse_color(ed.get("color"), (accent.red(), accent.green(), accent.blue()))
            sc, sr = node_grid[sid]
            dc, dr = node_grid[did]
            dx = dst.center().x() - src.center().x()
            dy = dst.center().y() - src.center().y()
            is_bidir = (did, sid) in edge_pairs and sid != did

            if abs(sr - dr) < 0.15 and abs(dc - sc) > 1.05:
                p0 = QPointF(src.center().x(), src.top())
                p1 = QPointF(dst.center().x(), dst.top())
                arch_y = min(p0.y(), p1.y()) - max(24.0, node_h * 0.65 * scale)
                c1, c2 = QPointF(p0.x(), arch_y), QPointF(p1.x(), arch_y)
            elif abs(sc - dc) < 0.15 and abs(dr - sr) > 1.05:
                p0 = QPointF(src.right(), src.center().y())
                p1 = QPointF(dst.right(), dst.center().y())
                arch_x = max(p0.x(), p1.x()) + max(24.0, gap_x * 0.65 * scale)
                c1, c2 = QPointF(arch_x, p0.y()), QPointF(arch_x, p1.y())
            elif abs(dx) >= abs(dy):
                p0 = QPointF(src.right() if dx >= 0 else src.left(), src.center().y())
                p1 = QPointF(dst.left() if dx >= 0 else dst.right(), dst.center().y())
                mid_x = (p0.x() + p1.x()) * 0.5
                c1, c2 = QPointF(mid_x, p0.y()), QPointF(mid_x, p1.y())
            else:
                p0 = QPointF(src.center().x(), src.bottom() if dy >= 0 else src.top())
                p1 = QPointF(dst.center().x(), dst.top() if dy >= 0 else dst.bottom())
                mid_y = (p0.y() + p1.y()) * 0.5
                c1, c2 = QPointF(p0.x(), mid_y), QPointF(p1.x(), mid_y)

            if is_bidir:
                elen = max(1.0, math.hypot(p1.x() - p0.x(), p1.y() - p0.y()))
                nx = -(p1.y() - p0.y()) / elen
                ny = (p1.x() - p0.x()) / elen
                off = 9.0 * scale
                p0 = QPointF(p0.x() + nx * off, p0.y() + ny * off)
                p1 = QPointF(p1.x() + nx * off, p1.y() + ny * off)
                c1 = QPointF(c1.x() + nx * off * 1.4, c1.y() + ny * off * 1.4)
                c2 = QPointF(c2.x() + nx * off * 1.4, c2.y() + ny * off * 1.4)

            path = QPainterPath(p0)
            path.cubicTo(c1, c2, p1)
            dashed = bool(ed.get("dashed", False))
            anim_d = bool(ed.get("animated_dash", False))
            e_alpha = alpha * min(1.0, edge_ease * 1.4)

            painter.setBrush(Qt.NoBrush)
            plen = path.length()
            if edge_ease < 0.995 and plen > 2.0:
                draw_p, _ = _subpath_by_length(path, plen * edge_ease, plen, segments=40)
            else:
                draw_p = path
            painter.setPen(_make_stroke_pen(QColor(ec.red(), ec.green(), ec.blue(), int(225 * e_alpha)), 2.0, dashed, anim_d, self._phase))
            painter.drawPath(draw_p)

            if edge_ease > 0.72:
                hs = _ease_out_back((edge_ease - 0.72) / 0.28, 1.1) if edge_ease < 1.0 else 1.0
                prev_p = path.pointAtPercent(0.992)
                ang = math.atan2(p1.y() - prev_p.y(), p1.x() - prev_p.x())
                hlen = 9.0 * max(0.75, scale) * hs
                lp = QPointF(p1.x() - hlen * math.cos(ang - 0.45), p1.y() - hlen * math.sin(ang - 0.45))
                rp = QPointF(p1.x() - hlen * math.cos(ang + 0.45), p1.y() - hlen * math.sin(ang + 0.45))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(ec.red(), ec.green(), ec.blue(), int(242 * e_alpha)))
                painter.drawPolygon(QPolygonF([p1, lp, rp]))

            elbl = str(ed.get("label") or "").strip()
            if elbl and edge_ease > 0.55:
                mp = path.pointAtPercent(0.5)
                ef = QFont(self._ui_font_fam, max(7, int(round(8.5 * scale))), QFont.DemiBold)
                efm = QFontMetrics(ef)
                max_ew = max(48.0, (gap_x - 6.0) * scale)
                shown_lbl = efm.elidedText(elbl, Qt.ElideRight, int(max_ew))
                ew = float(efm.horizontalAdvance(shown_lbl)) + 12.0
                eh = float(efm.height()) + 4.0
                er = QRectF(mp.x() - ew * 0.5, mp.y() - eh * 0.5, ew, eh)
                painter.setBrush(QColor(14, 19, 30, int(238 * e_alpha)))
                painter.setPen(QPen(QColor(ec.red(), ec.green(), ec.blue(), int(125 * e_alpha)), 0.9))
                painter.drawRoundedRect(er, 5.0, 5.0)
                painter.setFont(ef)
                painter.setPen(QColor(226, 232, 240, int(242 * e_alpha)))
                painter.drawText(er, Qt.AlignCenter, shown_lbl)

        f_lbl = QFont(self._ui_font_fam, max(8, int(round(10 * scale))), QFont.DemiBold)
        f_sub = QFont(self._ui_font_fam, max(7, int(round(8 * scale))), QFont.Normal)
        fm_s = QFontMetrics(f_sub)
        n_total = max(1, len(node_order))

        for n_idx, nid in enumerate(node_order):
            nr = node_rects[nid]
            nd = node_meta[nid]
            if enter_t < 1.0:
                slot_start = (n_idx / float(n_total)) * 0.45
                nt = _clamp_f((enter_t - slot_start) / 0.45, 0.0, 1.0, 0.0)
                if nt <= 0.01:
                    continue
                n_pop = 0.88 + 0.12 * _ease_out_back(nt, 1.2)
                n_alpha = alpha * _ease_out_cubic(nt)
            else:
                n_pop = 1.0
                n_alpha = alpha

            nc = _parse_color(nd.get("color"), (accent.red(), accent.green(), accent.blue()))
            shape = str(nd.get("shape") or "rect").strip().lower()
            lbl = str(nd.get("label") or nid).strip()
            sub = str(nd.get("sublabel") or "").strip()

            painter.save()
            if abs(n_pop - 1.0) > 0.001:
                nc_pt = nr.center()
                painter.translate(nc_pt)
                painter.scale(n_pop, n_pop)
                painter.translate(-nc_pt)

            n_bg = QLinearGradient(nr.topLeft(), nr.bottomLeft())
            n_bg.setColorAt(0.0, QColor(24, 31, 46, int(245 * n_alpha)))
            n_bg.setColorAt(1.0, QColor(15, 20, 32, int(248 * n_alpha)))
            painter.setBrush(n_bg)
            painter.setPen(QPen(QColor(nc.red(), nc.green(), nc.blue(), int(180 * n_alpha * pulse_mod)), 1.25))

            if shape == "diamond":
                c = nr.center()
                poly = QPolygonF([
                    QPointF(c.x(), nr.top()),
                    QPointF(nr.right(), c.y()),
                    QPointF(c.x(), nr.bottom()),
                    QPointF(nr.left(), c.y()),
                ])
                painter.drawPolygon(poly)
                inset_x = nr.width() * 0.21
            else:
                rad = nr.height() * 0.5 if shape == "pill" else 10.0 * scale
                painter.drawRoundedRect(nr, rad, rad)
                inset_x = 10.0

            inner_w = max(24.0, nr.width() - inset_x * 2.0)
            if sub:
                painter.setFont(f_lbl)
                painter.setPen(QColor(248, 250, 252, int(250 * n_alpha)))
                painter.drawText(
                    QRectF(nr.left() + inset_x, nr.top() + nr.height() * 0.10, inner_w, nr.height() * 0.52),
                    Qt.AlignCenter | Qt.TextWordWrap,
                    lbl,
                )
                painter.setFont(f_sub)
                painter.setPen(QColor(168, 182, 204, int(225 * n_alpha)))
                painter.drawText(
                    QRectF(nr.left() + inset_x, nr.top() + nr.height() * 0.62, inner_w, nr.height() * 0.30),
                    Qt.AlignCenter,
                    fm_s.elidedText(sub, Qt.ElideRight, int(inner_w)),
                )
            else:
                painter.setFont(f_lbl)
                painter.setPen(QColor(248, 250, 252, int(250 * n_alpha)))
                painter.drawText(
                    nr.adjusted(inset_x, 4.0, -inset_x, -4.0),
                    Qt.AlignCenter | Qt.TextWordWrap,
                    lbl,
                )
            painter.restore()

    def _paint_diagram(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float):
        enter_ease = _ease_out_cubic(enter_t)
        nodes = item.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            return
        edges = item.get("edges") if isinstance(item.get("edges"), list) else []
        groups = item.get("groups") if isinstance(item.get("groups"), list) else []
        direction = str(item.get("direction") or "lr").strip().lower()
        title = str(item.get("title") or "").strip()
        accent = _parse_color(item.get("color"), (0, 212, 255))

        node_grid, node_order, span_c, span_r = self._compute_diagram_layout(nodes, edges, direction)
        if not node_order:
            return

        fm_probe = QFontMetrics(QFont(self._ui_font_fam, 10, QFont.DemiBold))
        longest_lbl = max((fm_probe.horizontalAdvance(str(nd.get("label") or "")) for nd in nodes if isinstance(nd, dict)), default=90)
        has_long_wrapped = any(isinstance(nd, dict) and len(str(nd.get("label") or "")) > 18 for nd in nodes)
        has_sub = any(isinstance(nd, dict) and str(nd.get("sublabel") or "").strip() for nd in nodes)
        auto_nw = max(144.0, min(206.0, float(longest_lbl) + 32.0))
        auto_nh = 66.0 if (has_long_wrapped and has_sub) else (60.0 if (has_long_wrapped or has_sub) else 54.0)

        has_edge_labels = any(isinstance(e, dict) and str(e.get("label") or "").strip() for e in edges)
        node_w = _clamp_f(item.get("node_w", auto_nw), 96.0, 250.0, auto_nw)
        node_h = _clamp_f(item.get("node_h", auto_nh), 40.0, 130.0, auto_nh)
        gap_x = 80.0 if has_edge_labels else 60.0
        gap_y = 54.0 if groups else 46.0
        header_h = 34.0 if title else 0.0
        group_extra_top = 20.0 if groups else 0.0
        pad = 32.0 if groups else 24.0

        auto_w = pad * 2.0 + span_c * node_w + max(0.0, span_c - 1.0) * gap_x
        auto_h = pad * 2.0 + header_h + group_extra_top + span_r * node_h + max(0.0, span_r - 1.0) * gap_y

        pb = self._primary_bounds_local()
        scale = min(1.0, (pb.width() * 0.88) / max(1.0, auto_w), (pb.height() * 0.82) / max(1.0, auto_h))
        box_w = auto_w * scale
        box_h = auto_h * scale

        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        if item.get("x") is not None and item.get("y") is not None:
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            base_container = self._clamp_rect_to_monitor(QRectF(lx + wx_off, ly + wy_off, box_w, box_h), margin=12.0)
        else:
            base_container = self._resolve_non_overlapping_anchor_rect(item.get("anchor") or "center", box_w, box_h)

        self._frame_floating_rects.append(QRectF(base_container))
        container = QRectF(base_container)
        container.moveTop(container.top() + (1.0 - enter_ease) * 10.0 + exit_drift)
        self._last_item_rects[item["id"]] = QRectF(base_container)
        self._frame_occupied_rects.append(container.adjusted(-6.0, -6.0, 6.0, 6.0))
        bake_pad = 16.0
        self._record_item_bounds(item["id"], container.adjusted(-bake_pad, -bake_pad, bake_pad, bake_pad))

        has_anim_edge = any(isinstance(e, dict) and e.get("animated_dash") for e in edges)
        is_static = (enter_t >= 1.0) and (not has_anim_edge) and (not item.get("pulse", False)) and (not item.get("_color_tweens"))

        if is_static:
            dpr = self._primary_dpr()
            ckey = (
                item["id"], "diagram", title, direction, int(round(box_w)), int(round(box_h)),
                _color_key(accent), bool(item.get("backdrop", True)),
                json.dumps(nodes, sort_keys=True, default=str),
                json.dumps(edges, sort_keys=True, default=str),
                json.dumps(groups, sort_keys=True, default=str),
                round(dpr, 2),
            )
            pm = self._cache_get(ckey)
            if pm is None:
                pm = QPixmap(max(1, int(math.ceil((box_w + bake_pad * 2.0) * dpr))), max(1, int(math.ceil((box_h + bake_pad * 2.0) * dpr))))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing, True)
                p.setRenderHint(QPainter.TextAntialiasing, True)
                self._draw_diagram_body(p, QRectF(bake_pad, bake_pad, box_w, box_h), item, nodes, edges, groups, node_grid, node_order, title, accent, node_w, node_h, gap_x, gap_y, header_h, pad, group_extra_top, scale, 1.0, 1.0, 1.0)
                p.end()
                self._cache_put(ckey, pm)
            self._blit_baked_pixmap(painter, pm, container, bake_pad, alpha, exit_scale)
            return

        painter.save()
        if abs(exit_scale - 1.0) > 0.001:
            c = container.center()
            painter.translate(c)
            painter.scale(exit_scale, exit_scale)
            painter.translate(-c)
        self._draw_diagram_body(painter, container, item, nodes, edges, groups, node_grid, node_order, title, accent, node_w, node_h, gap_x, gap_y, header_h, pad, group_extra_top, scale, enter_t, alpha, pulse_mod)
        painter.restore()

    def _paint_svg(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float):
        if QSvgRenderer is None:
            return
        svg_str = item.get("svg") or ""
        if not svg_str:
            return
        enter_ease = _ease_out_cubic(enter_t)
        pb = self._primary_bounds_local()
        rect = self._resolve_item_rect(item, min(420.0, pb.width() * 0.45), min(320.0, pb.height() * 0.45))
        keep_ar = bool(item.get("keep_aspect_ratio", True))
        dpr = self._primary_dpr()
        svg_hash = hashlib.md5(svg_str.encode("utf-8")).hexdigest()
        req_w = max(16, int(round(rect.width())))
        req_h = max(16, int(round(rect.height())))
        cache_key = (item["id"], svg_hash, req_w, req_h, keep_ar, round(dpr, 2))

        cached = self._svg_cache.get(cache_key)
        if cached is None:
            renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
            if not renderer.isValid():
                return
            draw_w = float(req_w)
            draw_h = float(req_h)
            if keep_ar:
                def_sz = renderer.defaultSize()
                if def_sz.width() > 0 and def_sz.height() > 0:
                    sc = min(draw_w / float(def_sz.width()), draw_h / float(def_sz.height()))
                    draw_w = max(8.0, float(def_sz.width()) * sc)
                    draw_h = max(8.0, float(def_sz.height()) * sc)
            pm = QPixmap(max(1, int(math.ceil(draw_w * dpr))), max(1, int(math.ceil(draw_h * dpr))))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            renderer.render(p, QRectF(0.0, 0.0, draw_w, draw_h))
            p.end()
            self._evict_item_caches(item["id"])
            cached = (pm, draw_w, draw_h)
            self._svg_cache[cache_key] = cached

        pm, draw_w, draw_h = cached
        dx = rect.left() + (rect.width() - draw_w) * 0.5
        dy = rect.top() + (rect.height() - draw_h) * 0.5 + (1.0 - enter_ease) * 8.0 + exit_drift
        draw_rect = QRectF(dx, dy, draw_w, draw_h)
        self._last_item_rects[item["id"]] = QRectF(draw_rect)
        self._record_item_bounds(item["id"], draw_rect.adjusted(-12.0, -12.0, 12.0, 12.0))

        painter.save()
        painter.setOpacity(painter.opacity() * alpha * pulse_mod)
        if abs(exit_scale - 1.0) > 0.001:
            c = draw_rect.center()
            painter.translate(c)
            painter.scale(exit_scale, exit_scale)
            painter.translate(-c)
        painter.drawPixmap(QPointF(dx, dy), pm)
        painter.restore()

    def _paint_image(self, painter: QPainter, item: dict, enter_t: float, alpha: float, pulse_mod: float, exit_drift: float, exit_scale: float):
        path = str(item.get("path") or "").strip()
        if not path or not os.path.isfile(path):
            return
        try:
            mtime = round(os.path.getmtime(path), 3)
        except OSError:
            return

        enter_ease = _ease_out_cubic(enter_t)
        pop_scale = (0.96 + 0.04 * _ease_out_back(enter_t, 1.05)) if enter_t < 1.0 else 1.0
        pb = self._primary_bounds_local()
        cm = item.get("coord_mode", "px")
        ss = item.get("screen_size")
        keep_ar = bool(item.get("keep_aspect_ratio", True))
        title = str(item.get("title") or "").strip()
        use_backdrop = bool(item.get("backdrop", bool(title)))
        radius = _clamp_f(item.get("radius", 14.0), 0.0, 32.0, 14.0)
        accent = _parse_color(item.get("color") or item.get("border_color"), (0, 212, 255))
        bg_col = _parse_color(item.get("bg_color"), (11, 15, 24, 236))

        max_w = pb.width() * 0.84
        max_h = pb.height() * 0.80
        req_w = None
        req_h = None
        if item.get("w") is not None and item.get("h") is not None:
            req_w, req_h = self._map_wh(item["w"], item["h"], cm, ss)
        elif item.get("w") is not None:
            req_w, _ = self._map_wh(item["w"], 100.0, cm, ss)
        elif item.get("h") is not None:
            _, req_h = self._map_wh(100.0, item["h"], cm, ss)

        dpr = self._primary_dpr()
        bake_pad = 14.0
        ckey = (
            item["id"], "image", path, mtime,
            int(round(req_w)) if req_w is not None else 0,
            int(round(req_h)) if req_h is not None else 0,
            keep_ar, use_backdrop, title, round(radius, 1),
            _color_key(accent), _color_key(bg_col), round(dpr, 2),
        )
        cached = self._cache_get(ckey)
        if cached is None:
            src_img = QImage(path)
            if src_img.isNull() or src_img.width() <= 0 or src_img.height() <= 0:
                return
            nat_w = float(src_img.width()) / dpr
            nat_h = float(src_img.height()) / dpr
            if req_w is not None and req_h is not None:
                if keep_ar:
                    sc = min(req_w / max(1.0, nat_w), req_h / max(1.0, nat_h))
                    draw_w, draw_h = nat_w * sc, nat_h * sc
                else:
                    draw_w, draw_h = req_w, req_h
            elif req_w is not None:
                sc = req_w / max(1.0, nat_w)
                draw_w, draw_h = req_w, nat_h * sc
            elif req_h is not None:
                sc = req_h / max(1.0, nat_h)
                draw_w, draw_h = nat_w * sc, req_h
            else:
                sc = min(1.0, max_w / max(1.0, nat_w), max_h / max(1.0, nat_h))
                draw_w, draw_h = nat_w * sc, nat_h * sc

            draw_w = max(24.0, min(max_w, draw_w))
            draw_h = max(24.0, min(max_h, draw_h))
            inner_pad = 14.0 if use_backdrop else 0.0
            hdr_h = 30.0 if title else 0.0
            box_w = draw_w + inner_pad * 2.0
            box_h = draw_h + inner_pad * 2.0 + hdr_h

            pm = QPixmap(max(1, int(math.ceil((box_w + bake_pad * 2.0) * dpr))), max(1, int(math.ceil((box_h + bake_pad * 2.0) * dpr))))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.TextAntialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)

            lr = QRectF(bake_pad, bake_pad, box_w, box_h)
            if use_backdrop:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 52))
                p.drawRoundedRect(lr.adjusted(-3.0, 2.0, 3.0, 8.0), radius + 1.5, radius + 1.5)
                p.setBrush(bg_col)
                p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 118), 1.05))
                p.drawRoundedRect(lr, radius, radius)
                p.setPen(QPen(QColor(255, 255, 255, 28), 0.85))
                p.drawLine(QPointF(lr.left() + radius, lr.top() + 0.9), QPointF(lr.right() - radius, lr.top() + 0.9))

            if title:
                f_hdr = QFont(self._ui_font_fam, 11, QFont.Bold)
                fm_hdr = QFontMetrics(f_hdr)
                p.setFont(f_hdr)
                p.setPen(QColor(248, 250, 252, 248))
                tw = max(40.0, box_w - 32.0)
                p.drawText(QRectF(lr.left() + 16.0, lr.top() + 8.0, tw, 22.0), Qt.AlignLeft | Qt.AlignVCenter, fm_hdr.elidedText(title, Qt.ElideRight, int(tw)))

            img_rect = QRectF(lr.left() + inner_pad, lr.top() + inner_pad + hdr_h, draw_w, draw_h)
            img_rad = max(0.0, radius - 4.0) if use_backdrop else radius
            if img_rad > 0.5:
                clip = QPainterPath()
                clip.addRoundedRect(img_rect, img_rad, img_rad)
                p.save()
                p.setClipPath(clip)
                p.drawImage(img_rect, src_img)
                p.restore()
            else:
                p.drawImage(img_rect, src_img)

            p.end()
            cached = (pm, box_w, box_h)
            self._cache_put(ckey, cached)

        pm, box_w, box_h = cached
        if item.get("x") is not None and item.get("y") is not None:
            wx_off, wy_off = self._item_window_offset(item)
            lx, ly = self._map_xy(item["x"], item["y"], cm, ss)
            base_rect = self._clamp_rect_to_monitor(QRectF(lx + wx_off, ly + wy_off, box_w, box_h), margin=10.0)
        elif item.get("bbox") is not None:
            b = self._resolve_item_rect(item, box_w, box_h)
            base_rect = self._clamp_rect_to_monitor(QRectF(b.left(), b.top(), box_w, box_h), margin=10.0)
        else:
            base_rect = self._resolve_non_overlapping_anchor_rect(item.get("anchor") or "center", box_w, box_h)

        self._frame_floating_rects.append(QRectF(base_rect))
        rect = QRectF(base_rect)
        rect.moveTop(rect.top() + (1.0 - enter_ease) * 10.0 + exit_drift)
        self._last_item_rects[item["id"]] = QRectF(base_rect)
        self._frame_occupied_rects.append(rect.adjusted(-6.0, -6.0, 6.0, 6.0))

        conn_r = self._paint_connector(painter, rect, item, accent, enter_ease, alpha, pulse_mod)
        self._blit_baked_pixmap(painter, pm, rect, bake_pad, alpha, pop_scale * exit_scale)
        if item.get("pulse", False):
            self._paint_pulse_rim(painter, rect, radius, accent, alpha, pulse_mod)
        self._record_item_bounds(item["id"], rect.adjusted(-bake_pad - 4.0, -bake_pad - 4.0, bake_pad + 4.0, bake_pad + 4.0), [conn_r])

    def paintEvent(self, event):
        if not self._canvas_visible or not self._items:
            if self._use_dwm_surface and _USER32 is not None:
                try:
                    hwnd_val = int(self.winId())
                    if hwnd_val:
                        h_win = wintypes.HWND(hwnd_val)
                        if self._dwm_img is not None and self._dwm_mem_dc and self._dwm_bits and self._dwm_bits.value:
                            hdc = _USER32.GetDC(h_win)
                            if hdc:
                                try:
                                    self._dwm_img.fill(0)
                                    ptr = self._dwm_img.constBits()
                                    ptr.setsize(self._dwm_img.byteCount())
                                    ctypes.memmove(int(self._dwm_bits.value), int(ptr), self._dwm_img.byteCount())
                                    pw, ph = self._dwm_size
                                    _GDI32.BitBlt(hdc, 0, 0, pw, ph, self._dwm_mem_dc, 0, 0, _SRCCOPY)
                                finally:
                                    _USER32.ReleaseDC(h_win, hdc)
                        _USER32.ValidateRect(h_win, None)
                except Exception:
                    pass
            return

        now = time.perf_counter()
        self._frame_tag_rects.clear()
        self._frame_occupied_rects.clear()
        self._frame_floating_rects.clear()

        ordered = sorted(self._items.values(), key=lambda it: (it.get("z_index", 0), it.get("_created_at", 0.0)))

        spotlight_entries = []
        normal_entries = []
        for raw_item in ordered:
            if not self._is_item_hwnd_visible(raw_item):
                continue
            item = self._get_animated_item(raw_item, now)
            enter_t, alpha, pulse_mod, exit_drift, exit_scale = self._item_progress(item, now)
            if alpha <= 0.01:
                continue
            if item["type"] == "spotlight":
                spotlight_entries.append((item, enter_t, alpha, pulse_mod))
            else:
                normal_entries.append((item, enter_t, alpha, pulse_mod, exit_drift, exit_scale))

        for item, _, _, _, _, _ in normal_entries:
            if item["type"] in ("card", "widget", "label", "diagram", "image"):
                r = self._last_item_rects.get(item["id"])
                if r is not None:
                    self._frame_occupied_rects.append(r.adjusted(-6.0, -6.0, 6.0, 6.0))

        has_spot = bool(spotlight_entries)
        full_blit = bool(self._force_full_repaint or self._win32_surface_dirty_full or has_spot)
        self._force_full_repaint = False
        self._win32_surface_dirty_full = False

        if self._use_dwm_surface:
            hwnd_val = int(self.winId())
            if not hwnd_val:
                return
            h_win = wintypes.HWND(hwnd_val)
            hdc = _USER32.GetDC(h_win)
            if not hdc:
                _USER32.ValidateRect(h_win, None)
                return
            try:
                phys_w, phys_h = self._ensure_dwm_buffer(hwnd_val, hdc)
                if phys_w <= 0 or phys_h <= 0 or self._dwm_img is None:
                    return
                if self._win32_surface_dirty_full:
                    full_blit = True
                    self._win32_surface_dirty_full = False

                bounds_rect = self.rect()
                if full_blit:
                    paint_region = QRegion(bounds_rect)
                    self._dwm_img.fill(0)
                else:
                    paint_region = QRegion()
                    for rr in event.region().rects():
                        paint_region = paint_region.united(rr.adjusted(-2, -2, 2, 2).intersected(bounds_rect))
                    if paint_region.isEmpty():
                        paint_region = QRegion(bounds_rect)
                        full_blit = True
                        self._dwm_img.fill(0)

                painter = QPainter(self._dwm_img)
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setRenderHint(QPainter.TextAntialiasing, True)
                painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

                if not full_blit:
                    painter.setCompositionMode(QPainter.CompositionMode_Source)
                    for rr in paint_region.rects():
                        painter.fillRect(rr, Qt.transparent)
                    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
                    painter.setClipRegion(paint_region)

                self._paint_scene(painter, spotlight_entries, normal_entries, has_spot, paint_region, now)
                painter.end()

                ptr = self._dwm_img.constBits()
                ptr.setsize(self._dwm_img.byteCount())
                src_base = int(ptr)
                dst_base = int(self._dwm_bits.value)
                stride = int(self._dwm_img.bytesPerLine())
                sx = phys_w / float(max(1, self.width()))
                sy = phys_h / float(max(1, self.height()))

                if full_blit:
                    ctypes.memmove(dst_base, src_base, self._dwm_img.byteCount())
                    _GDI32.BitBlt(hdc, 0, 0, phys_w, phys_h, self._dwm_mem_dc, 0, 0, _SRCCOPY)
                else:
                    for rr in paint_region.rects():
                        px0 = max(0, int(math.floor(rr.left() * sx)) - 1)
                        py0 = max(0, int(math.floor(rr.top() * sy)) - 1)
                        px1 = min(phys_w, int(math.ceil((rr.right() + 1) * sx)) + 1)
                        py1 = min(phys_h, int(math.ceil((rr.bottom() + 1) * sy)) + 1)
                        bw = px1 - px0
                        bh = py1 - py0
                        if bw <= 0 or bh <= 0:
                            continue
                        off = py0 * stride
                        ctypes.memmove(dst_base + off, src_base + off, bh * stride)
                        _GDI32.BitBlt(hdc, px0, py0, bw, bh, self._dwm_mem_dc, px0, py0, _SRCCOPY)
            finally:
                _USER32.ReleaseDC(h_win, hdc)
                _USER32.ValidateRect(h_win, None)
        else:
            dirty_region = QRegion(self.rect()) if full_blit else event.region()
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            self._paint_scene(painter, spotlight_entries, normal_entries, has_spot, dirty_region, now)
            painter.end()

        if self._win32_capture_excluded != self._exclude_from_capture:
            QTimer.singleShot(0, self._retry_affinity)

    def _paint_scene(self, painter: QPainter, spotlight_entries: list, normal_entries: list, has_spot: bool, dirty_region: QRegion, now: float):
        if has_spot:
            self._paint_spotlights_composited(painter, spotlight_entries)

        for item, enter_t, alpha, pulse_mod, exit_drift, exit_scale in normal_entries:
            if not has_spot:
                b_rect = self._last_bounds.get(item["id"])
                if b_rect is not None and not dirty_region.intersects(b_rect):
                    if item["type"] in ("card", "widget", "label", "diagram", "image"):
                        prev_r = self._last_item_rects.get(item["id"])
                        if prev_r is not None:
                            self._frame_floating_rects.append(QRectF(prev_r))
                    continue
            kind = item["type"]
            if kind in ("circle", "ellipse"):
                self._paint_circle_or_ellipse(painter, item, enter_t, alpha, pulse_mod)
            elif kind == "ripple":
                self._paint_ripple_item(painter, item, enter_t, alpha, pulse_mod)
            elif kind in ("laser", "focus_dot"):
                self._paint_laser(painter, item, enter_t, alpha, pulse_mod, now)
            elif kind == "box":
                self._paint_box(painter, item, enter_t, alpha, pulse_mod)
            elif kind == "highlight":
                self._paint_highlight(painter, item, enter_t, alpha, pulse_mod)
            elif kind in ("arrow", "line"):
                self._paint_arrow_or_line(painter, item, enter_t, alpha, pulse_mod)
            elif kind == "freehand":
                self._paint_freehand(painter, item, enter_t, alpha, pulse_mod)
            elif kind == "step_badge":
                self._paint_step_badge(painter, item, enter_t, alpha, pulse_mod)
            elif kind == "label":
                self._paint_label(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale)
            elif kind == "card":
                self._paint_card(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale)
            elif kind == "widget":
                self._paint_widget(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale, now)
            elif kind == "diagram":
                self._paint_diagram(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale)
            elif kind == "svg":
                self._paint_svg(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale)
            elif kind == "image":
                self._paint_image(painter, item, enter_t, alpha, pulse_mod, exit_drift, exit_scale)

    def stop_all(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        if self._ttl_timer.isActive():
            self._ttl_timer.stop()
        if self._watch_timer.isActive():
            self._watch_timer.stop()
        self._set_high_res_timer(False)
        if self._zmq_thread is not None and self._zmq_thread.isRunning():
            self._zmq_thread.stop()
        self._release_dwm_buffer()
        self._items.clear()
        self._svg_cache.clear()
        self._render_cache.clear()
        self._last_bounds.clear()
        self._last_item_rects.clear()
        self.hide()

    def closeEvent(self, event):
        self.stop_all()
        super().closeEvent(event)


def run_standalone():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    addr = sys.argv[1] if len(sys.argv) > 1 else _STANDALONE_ZMQ_ADDR
    overlay = ScreenCanvasOverlay(embedded=False, standalone_addr=addr)
    app.aboutToQuit.connect(overlay.stop_all)
    sys.exit(app.exec_())


if __name__ == "__main__":
    run_standalone()