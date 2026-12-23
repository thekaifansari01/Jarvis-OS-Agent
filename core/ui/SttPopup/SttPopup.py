import ctypes
import json
import math
import os
import platform
import sys
import time
from ctypes import wintypes

os.environ["QT_LOGGING_RULES"] = "qt.qpa.window=false;qt.text.font.db=false;default.warning=false"

from PyQt5.QtWidgets import QApplication, QWidget
from PyQt5.QtCore import Qt, QTimer, QPointF, QRectF, QSize, qInstallMessageHandler
from PyQt5.QtGui import (
    QColor, QPainter, QFont, QFontDatabase, QFontMetrics,
    QLinearGradient, QRadialGradient, QPen, QPainterPath,
    QTextDocument, QTextOption, QTextCursor, QTextCharFormat,
    QTextBlockFormat, QImage
)
from PyQt5.QtNetwork import QUdpSocket, QHostAddress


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

_STATE_TRI = {
    "connecting": ((56, 189, 248), (14, 165, 233), (129, 140, 248)),
    "listening": ((0, 224, 255), (14, 165, 233), (99, 102, 241)),
    "follow_up": ((20, 184, 166), (6, 182, 212), (56, 189, 248)),
    "understanding": ((168, 85, 247), (99, 102, 241), (56, 189, 248)),
    "transcribed": ((48, 209, 88), (16, 185, 129), (0, 224, 255)),
    "idle": ((0, 224, 255), (14, 165, 233), (99, 102, 241)),
}


def _stt_qt_message_handler(mode, context, message):
    suppressed = (
        "OpenType support missing",
        "QColor",
        "Unable to set geometry",
        "Resulting geometry",
        "QWindowsWindow::setGeometry",
    )
    if any(s in message for s in suppressed):
        return


qInstallMessageHandler(_stt_qt_message_handler)


def _clamp_u8(val):
    return max(0, min(255, int(round(val))))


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


class STTPopup(QWidget):
    CANVAS_W = 640
    CANVAS_H = 148
    BOTTOM_ANCHOR = 126.0
    ORB_W = 54.0
    PILL_H_1L = 52.0
    PILL_H_2L = 78.0
    MIN_PILL_W = 196.0
    MAX_PILL_W = 576.0
    MAX_VISIBLE_LINES = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self._win32_applied_hwnd = 0
        self._cleaned = False

        self.current_state = "idle"
        self._hiding = False
        self._final_text = ""
        self._interim_text = ""
        self._last_nonempty_text = ""
        self._queued_count = 0

        self._phase = 0.0
        self._beam_phase = 0.0
        self._sweep_pos = -1.0
        self._check_progress = 0.0
        self._transcribed_until = 0.0
        self._pending_idle_after_transcribed = False
        self._ttl_total = 0.0
        self._ttl_elapsed = 0.0

        self._energy = 0.0
        self._target_energy = 0.0
        self._target_bands = [0.0] * 5
        self._needle_h = [8.0, 11.0, 14.0, 11.0, 8.0]
        self._needle_v = [0.0] * 5
        self._last_audio_ts = 0.0

        self._w = self.ORB_W
        self._w_vel = 0.0
        self._target_w = self.ORB_W
        self._h = self.PILL_H_1L
        self._h_vel = 0.0
        self._target_h = self.PILL_H_1L
        self._y_off = 14.0
        self._y_vel = 0.0
        self._target_y_off = 0.0
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._radius = 26.0
        self._target_radius = 26.0

        init_tri = _STATE_TRI["listening"]
        self._current_tri = [[float(c) for c in col] for col in init_tri]
        self._target_tri = [list(col) for col in init_tri]

        self._load_fonts()

        self._doc = QTextDocument(self)
        self._doc.setDocumentMargin(1.0)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        opt.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._doc.setDefaultTextOption(opt)
        self._doc_key = None
        self._doc_height = 24.0
        self._max_visible_h = 48.0
        self._scroll_y = 0.0
        self._target_scroll_y = 0.0
        self._offscreen_img = None
        self._offscreen_key = None

        self._last_tick = time.perf_counter()
        self._tick_timer = QTimer(self)
        self._tick_timer.setTimerType(Qt.PreciseTimer)
        self._tick_timer.setInterval(16)
        self._tick_timer.timeout.connect(self._on_tick)

        self._init_ui()

        self.udpSocket = QUdpSocket(self)
        self.udpSocket.bind(QHostAddress.LocalHost, 5556)
        self.udpSocket.readyRead.connect(self.readPendingDatagrams)

    def minimumSizeHint(self):
        return QSize(self.CANVAS_W, self.CANVAS_H)

    def sizeHint(self):
        return QSize(self.CANVAS_W, self.CANVAS_H)

    def _font_dirs(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return [
            os.path.normpath(os.path.join(here, "..", "Data", "fonts")),
            os.path.normpath(os.path.join(here, "..", "..", "Data", "fonts")),
            os.path.normpath(os.path.join(here, "..", "..", "..", "Data", "fonts")),
            os.path.normpath(os.path.join(here, "..", "..", "..", "..", "Data", "fonts")),
        ]

    def _load_font_family(self, filename, fallback):
        for base in self._font_dirs():
            path = os.path.join(base, filename)
            if os.path.exists(path):
                fid = QFontDatabase.addApplicationFont(path)
                if fid != -1:
                    fams = QFontDatabase.applicationFontFamilies(fid)
                    if fams:
                        return fams[0]
        return fallback

    def _load_fonts(self):
        eng_fam = self._load_font_family("english.ttf", "Segoe UI")
        hin_fam = self._load_font_family("devangri.ttf", "Nirmala UI")
        code_fam = self._load_font_family("code.ttf", "Consolas")

        fallback_chain = [hin_fam, "Nirmala UI", "Segoe UI Emoji", "Segoe UI", "Mangal"]
        try:
            QFont.insertSubstitutions(eng_fam, fallback_chain)
            QFont.insertSubstitutions("MS Shell Dlg 2", fallback_chain)
            QFont.insertSubstitutions("Sansation", fallback_chain)
        except Exception:
            pass

        self.font_eng = QFont(eng_fam, 10, QFont.Medium)
        self.font_eng.setPointSizeF(10.5)
        self.font_eng.setLetterSpacing(QFont.PercentageSpacing, 101)

        self.font_hin = QFont(hin_fam, 11, QFont.Normal)
        self.font_hin.setPointSizeF(11.0)

        self.font_badge = QFont(code_fam, 8, QFont.Bold)
        self._fm_badge = QFontMetrics(self.font_badge)

    def _init_ui(self):
        self.setWindowTitle("JarvisSttPopup")
        self.setObjectName("JarvisSttPopup")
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
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)
        self.setStyleSheet("background: transparent; border: none;")
        self._sync_canvas_position()
        self.hide()

    def _sync_canvas_position(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.x() + (avail.width() - self.CANVAS_W) // 2
            y = avail.bottom() - self.CANVAS_H - 12
        else:
            x, y = 400, 620
        if self.x() != x or self.y() != y:
            self.move(x, y)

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

    def _is_hindi(self, text: str) -> bool:
        for ch in str(text or ""):
            if "\u0900" <= ch <= "\u097F":
                return True
        return False

    def _clean_text(self, text: str) -> str:
        return " ".join(str(text or "").strip().split())

    def _format_display_case(self, text: str) -> str:
        if not text:
            return ""
        if not self._is_hindi(text) and not text.startswith("..."):
            return text[0].upper() + text[1:]
        return text

    def _badge_width(self) -> float:
        if self._queued_count <= 0:
            return 0.0
        lbl = f"+{self._queued_count} queued"
        return float(self._fm_badge.horizontalAdvance(lbl)) + 20.0

    def _rebuild_layout_metrics(self):
        st = self.current_state
        final_s = self._clean_text(self._final_text)
        interim_s = self._clean_text(self._interim_text)

        placeholder = ""
        if not final_s and not interim_s:
            if st == "follow_up":
                placeholder = "Listening for follow-up..."
            elif st == "understanding":
                placeholder = "Understanding..."
            elif st == "transcribed":
                placeholder = self._format_display_case(self._last_nonempty_text) or "Captured"
            else:
                placeholder = "Listening..."
        else:
            if final_s:
                final_s = self._format_display_case(final_s)
            elif interim_s:
                interim_s = self._format_display_case(interim_s)

        combined = placeholder if placeholder else (f"{final_s} {interim_s}".strip() if (final_s and interim_s) else (final_s or interim_s))
        is_hin = self._is_hindi(combined)
        base_font = QFont(self.font_hin if is_hin else self.font_eng)
        if st == "transcribed" and not placeholder:
            base_font.setWeight(QFont.DemiBold)
        elif placeholder:
            base_font.setWeight(QFont.Normal)

        line_h = 25.0 if is_hin else 22.5
        self._max_visible_h = math.ceil(line_h * self.MAX_VISIBLE_LINES) + 4.0

        badge_w = self._badge_width()
        badge_pad = (badge_w + 10.0) if badge_w > 0.0 else 0.0
        overhead_w = 56.0 + 20.0 + badge_pad
        max_text_w = max(140.0, self.MAX_PILL_W - overhead_w)

        doc_key = (st, final_s, interim_s, placeholder, is_hin, int(badge_pad))
        if doc_key != self._doc_key:
            self._doc_key = doc_key
            self._doc.clear()
            self._doc.setDefaultFont(base_font)

            cursor = QTextCursor(self._doc)
            bfmt = QTextBlockFormat()
            bfmt.setLineHeight(line_h, QTextBlockFormat.FixedHeight)
            cursor.setBlockFormat(bfmt)

            if placeholder:
                cf = QTextCharFormat()
                cf.setFont(base_font)
                cf.setForeground(QColor(203, 213, 225, 142))
                cursor.insertText(placeholder, cf)
            else:
                if final_s:
                    cf_final = QTextCharFormat()
                    cf_final.setFont(base_font)
                    cf_final.setForeground(QColor(246, 249, 255, 246))
                    cursor.insertText(final_s, cf_final)
                if final_s and interim_s:
                    cf_sp = QTextCharFormat()
                    cf_sp.setFont(base_font)
                    cf_sp.setForeground(QColor(203, 213, 225, 165))
                    cursor.insertText(" ", cf_sp)
                if interim_s:
                    cf_int = QTextCharFormat()
                    cf_int.setFont(base_font)
                    cf_int.setForeground(QColor(203, 213, 225, 165))
                    cursor.insertText(interim_s, cf_int)

        self._doc.setTextWidth(-1.0)
        ideal_w = math.ceil(self._doc.idealWidth()) + 6.0
        used_text_w = min(max_text_w, max(96.0, float(ideal_w)))
        self._doc.setTextWidth(used_text_w)

        doc_h = float(math.ceil(self._doc.size().height()))
        lines = 0
        block = self._doc.begin()
        while block.isValid():
            lay = block.layout()
            if lay is not None:
                lines += max(1, lay.lineCount())
            block = block.next()
        is_multiline = max(1, lines) >= 2

        self._doc_height = doc_h
        visible_h = min(doc_h, self._max_visible_h)
        self._target_scroll_y = max(0.0, doc_h - visible_h)
        if self._target_scroll_y <= 0.5:
            self._scroll_y = 0.0
            self._target_scroll_y = 0.0

        self._target_w = max(self.MIN_PILL_W, min(self.MAX_PILL_W, used_text_w + overhead_w))
        if is_multiline:
            self._target_h = max(self.PILL_H_2L, visible_h + 24.0)
            self._target_radius = 22.0
        else:
            self._target_h = self.PILL_H_1L
            self._target_radius = self.PILL_H_1L * 0.5

    def _ensure_visible_and_running(self):
        self._sync_canvas_position()
        if not self.isVisible():
            self._w = self.ORB_W
            self._w_vel = 0.0
            self._h = self.PILL_H_1L
            self._h_vel = 0.0
            self._y_off = 14.0
            self._y_vel = 0.0
            self._alpha = 0.0
            self._radius = self.PILL_H_1L * 0.5
            self.show()
            self._apply_win32_flags()
        self._hiding = False
        self._target_alpha = 1.0
        self._target_y_off = 0.0
        if not self._tick_timer.isActive():
            self._last_tick = time.perf_counter()
            self._tick_timer.start()

    def _start_hide(self):
        if not self.isVisible():
            self._finish_hide()
            return
        self._hiding = True
        self._target_alpha = 0.0
        self._target_w = self.ORB_W
        self._target_h = self.PILL_H_1L
        self._target_y_off = 12.0
        self._target_radius = self.PILL_H_1L * 0.5
        if not self._tick_timer.isActive():
            self._last_tick = time.perf_counter()
            self._tick_timer.start()

    def _finish_hide(self):
        self.hide()
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        self._hiding = False
        self.current_state = "idle"
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._w = self.ORB_W
        self._w_vel = 0.0
        self._h = self.PILL_H_1L
        self._h_vel = 0.0
        self._final_text = ""
        self._interim_text = ""
        self._last_nonempty_text = ""
        self._queued_count = 0
        self._energy = 0.0
        self._target_energy = 0.0
        self._target_bands = [0.0] * 5
        self._ttl_total = 0.0
        self._ttl_elapsed = 0.0
        self._transcribed_until = 0.0
        self._pending_idle_after_transcribed = False
        self._sweep_pos = -1.0
        self._doc_key = None

    def _apply_audio_frame(self, energy, bands):
        now = time.perf_counter()
        self._last_audio_ts = now
        if energy is not None:
            try:
                self._target_energy = max(0.0, min(1.0, float(energy)))
            except (ValueError, TypeError):
                pass
        if isinstance(bands, (list, tuple)) and bands:
            clean_b = []
            for i in range(5):
                val = bands[i] if i < len(bands) else bands[-1]
                try:
                    clean_b.append(max(0.0, min(1.0, float(val))))
                except (ValueError, TypeError):
                    clean_b.append(0.0)
            self._target_bands = clean_b
        elif energy is not None:
            e = self._target_energy
            self._target_bands = [e * 0.65, e * 0.88, e, e * 0.88, e * 0.65]

    def readPendingDatagrams(self):
        latest_audio = None
        while self.udpSocket.hasPendingDatagrams():
            datagram, host, port = self.udpSocket.readDatagram(self.udpSocket.pendingDatagramSize())
            try:
                data = json.loads(datagram.decode("utf-8"))
                if not isinstance(data, dict):
                    continue
                if data.get("event") == "audio":
                    latest_audio = data
                else:
                    if latest_audio is not None:
                        self._apply_audio_frame(latest_audio.get("energy"), latest_audio.get("bands"))
                        latest_audio = None
                    self.process_status_update(data)
            except Exception:
                pass
        if latest_audio is not None:
            self._apply_audio_frame(latest_audio.get("energy"), latest_audio.get("bands"))

    def process_status_update(self, data: dict):
        status = str(data.get("status") or "idle").strip().lower()
        raw_text = str(data.get("text") or "")
        raw_interim = str(data.get("interim") or "")

        if "energy" in data or "bands" in data:
            self._apply_audio_frame(data.get("energy"), data.get("bands"))

        if "queued" in data:
            try:
                self._queued_count = max(0, int(data.get("queued") or 0))
            except (ValueError, TypeError):
                self._queued_count = 0

        if status == "exit":
            self.cleanup()
            QApplication.quit()
            return

        now = time.perf_counter()

        if status == "idle":
            if self.current_state == "transcribed" and now < self._transcribed_until:
                self._pending_idle_after_transcribed = True
                return
            self._pending_idle_after_transcribed = False
            self._transcribed_until = 0.0
            self._ttl_total = 0.0
            self._ttl_elapsed = 0.0
            self._queued_count = 0
            self._start_hide()
            return

        prev_state = self.current_state
        self.current_state = status
        self._pending_idle_after_transcribed = False

        if status not in ("transcribed",):
            self._transcribed_until = 0.0

        cleaned_text = self._clean_text(raw_text)
        cleaned_interim = self._clean_text(raw_interim)
        if cleaned_text.lower() in ("listening...", "understanding...", "listening for follow-up..."):
            cleaned_text = ""

        if status in ("connecting", "follow_up"):
            self._final_text = cleaned_text
            self._interim_text = ""
            if status == "follow_up":
                ttl_ms = int(data.get("ttl_ms") or 6500)
                self._ttl_total = max(1.0, ttl_ms * 0.001)
                self._ttl_elapsed = 0.0
            else:
                self._ttl_total = 0.0
                self._ttl_elapsed = 0.0
        elif status == "listening":
            self._ttl_total = 0.0
            self._ttl_elapsed = 0.0
            self._final_text = cleaned_text
            self._interim_text = cleaned_interim
            if cleaned_text or cleaned_interim:
                self._last_nonempty_text = f"{cleaned_text} {cleaned_interim}".strip()
        elif status == "understanding":
            self._ttl_total = 0.0
            self._ttl_elapsed = 0.0
            self._final_text = cleaned_text or self._last_nonempty_text
            self._interim_text = ""
            if self._final_text:
                self._last_nonempty_text = self._final_text
        elif status == "transcribed":
            self._ttl_total = 0.0
            self._ttl_elapsed = 0.0
            self._final_text = cleaned_text or self._last_nonempty_text
            self._interim_text = ""
            if prev_state != "transcribed":
                self._check_progress = 0.0
                self._sweep_pos = 0.0
            self._transcribed_until = now + 0.62
            self._pending_idle_after_transcribed = True

        tri = _STATE_TRI.get(status, _STATE_TRI["listening"])
        self._target_tri = [list(col) for col in tri]
        if not self.isVisible():
            self._current_tri = [[float(c) for c in col] for col in tri]

        self._rebuild_layout_metrics()
        self._ensure_visible_and_running()
        self.update()

    def _on_tick(self):
        now = time.perf_counter()
        dt = min(0.04, max(0.001, now - self._last_tick))
        self._last_tick = now

        self._phase = (self._phase + dt * 2.4) % (math.pi * 40.0)
        beam_speed = 0.95 if self.current_state in ("listening", "understanding") else 0.55
        self._beam_phase = (self._beam_phase + dt * beam_speed) % 1.0

        if self.current_state == "transcribed":
            if self._check_progress < 1.0:
                self._check_progress = min(1.0, self._check_progress + dt * 5.2)
            if self._pending_idle_after_transcribed and now >= self._transcribed_until and not self._hiding:
                self._pending_idle_after_transcribed = False
                self._start_hide()

        if self.current_state == "follow_up" and self._ttl_total > 0.0 and not self._hiding:
            self._ttl_elapsed += dt
            if self._ttl_elapsed >= self._ttl_total:
                self._start_hide()

        if 0.0 <= self._sweep_pos < 1.0:
            self._sweep_pos += dt * 2.1
            if self._sweep_pos >= 1.0:
                self._sweep_pos = -1.0

        has_live_audio = (now - self._last_audio_ts) < 0.45
        arch_weights = (0.58, 0.86, 1.0, 0.86, 0.58)
        st = self.current_state

        if st == "listening" and has_live_audio:
            e_rate = 24.0 if self._target_energy > self._energy else 8.0
            self._energy += (self._target_energy - self._energy) * min(1.0, dt * e_rate)
            desired_heights = []
            for i in range(5):
                bv = max(self._target_bands[i], self._energy * arch_weights[i] * 0.45)
                idle_b = 5.5 + arch_weights[i] * 4.5 + math.sin(self._phase * 1.4 + i * 0.8) * 1.4
                desired_heights.append(max(5.0, min(26.0, idle_b + bv * (16.5 * arch_weights[i] + 3.0))))
        elif st == "understanding":
            self._energy += (0.48 - self._energy) * min(1.0, dt * 7.0)
            desired_heights = []
            for i in range(5):
                wave = 0.5 + 0.5 * math.sin(self._phase * 2.8 - i * 0.72)
                desired_heights.append(6.5 + wave * (14.5 * arch_weights[i] + 2.5))
        elif st == "follow_up":
            live_boost = self._target_energy if has_live_audio else 0.0
            self._energy += (max(0.14, live_boost) - self._energy) * min(1.0, dt * 8.0)
            desired_heights = []
            for i in range(5):
                breath = 0.5 + 0.5 * math.sin(self._phase * 1.25 - i * 0.55)
                desired_heights.append(5.5 + (breath * 5.0 + live_boost * 14.0) * arch_weights[i])
        elif st == "connecting":
            self._energy += (0.22 - self._energy) * min(1.0, dt * 8.0)
            desired_heights = []
            for i in range(5):
                wave = 0.5 + 0.5 * math.sin(self._phase * 2.2 - i * 0.65)
                desired_heights.append(6.0 + wave * 9.5 * arch_weights[i])
        else:
            self._energy += (0.28 - self._energy) * min(1.0, dt * 8.0)
            desired_heights = []
            for i in range(5):
                wave = 0.5 + 0.5 * math.sin(self._phase * 2.5 + i * 0.95) * math.cos(self._phase * 1.1 + i * 0.4)
                desired_heights.append(6.0 + wave * 12.0 * arch_weights[i])

        for i in range(5):
            stiff_n = 360.0 if desired_heights[i] > self._needle_h[i] else 160.0
            damp_n = 24.0 if desired_heights[i] > self._needle_h[i] else 18.0
            self._needle_h[i], self._needle_v[i] = _spring_step(
                self._needle_h[i], self._needle_v[i], desired_heights[i], stiff_n, damp_n, dt
            )

        color_rate = min(1.0, dt * 11.0)
        for idx in range(3):
            for c_i in range(3):
                diff = self._target_tri[idx][c_i] - self._current_tri[idx][c_i]
                if abs(diff) < 0.4:
                    self._current_tri[idx][c_i] = float(self._target_tri[idx][c_i])
                else:
                    self._current_tri[idx][c_i] += diff * color_rate

        stiff = 285.0 if not self._hiding else 340.0
        damp = 25.5 if not self._hiding else 30.0
        self._w, self._w_vel = _spring_step(self._w, self._w_vel, self._target_w, stiff, damp, dt)
        self._h, self._h_vel = _spring_step(self._h, self._h_vel, self._target_h, stiff, damp, dt)
        self._y_off, self._y_vel = _spring_step(self._y_off, self._y_vel, self._target_y_off, 320.0, 28.0, dt)
        self._radius += (self._target_radius - self._radius) * min(1.0, dt * 14.0)

        if abs(self._target_scroll_y - self._scroll_y) > 0.3:
            self._scroll_y += (self._target_scroll_y - self._scroll_y) * min(1.0, dt * 14.0)
        else:
            self._scroll_y = self._target_scroll_y

        alpha_rate = dt * (9.0 if self._hiding else 10.0)
        if self._alpha < self._target_alpha:
            self._alpha = min(self._target_alpha, self._alpha + alpha_rate)
        elif self._alpha > self._target_alpha:
            self._alpha = max(self._target_alpha, self._alpha - alpha_rate)

        if self._hiding and self._alpha <= 0.012:
            self._finish_hide()
            return

        self.update()

    def _paint_optical_wave(self, painter: QPainter, cx: float, cy: float, c0, c1, c2):
        painter.save()
        painter.translate(cx, cy)

        if self.current_state == "transcribed":
            p = self._check_progress
            ease = 1.0 - ((1.0 - p) ** 3)
            if p < 0.85:
                rp = p / 0.85
                rr = 8.0 + rp * 8.0
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(155 * (1.0 - rp))), 1.2))
                painter.drawEllipse(QPointF(0.0, 0.0), rr, rr)

            painter.setBrush(QColor(c0[0], c0[1], c0[2], int(34 * ease)))
            painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(220 * ease)), 1.4))
            painter.drawEllipse(QPointF(0.0, 0.0), 9.2, 9.2)

            p1 = QPointF(-4.0, 0.4)
            p2 = QPointF(-1.1, 3.3)
            p3 = QPointF(4.4, -3.0)
            check = QPainterPath()
            check.moveTo(p1)
            if ease <= 0.42:
                seg = ease / 0.42
                check.lineTo(p1.x() + (p2.x() - p1.x()) * seg, p1.y() + (p2.y() - p1.y()) * seg)
            else:
                check.lineTo(p2)
                seg = (ease - 0.42) / 0.58
                check.lineTo(p2.x() + (p3.x() - p2.x()) * seg, p2.y() + (p3.y() - p2.y()) * seg)
            painter.setPen(QPen(QColor(248, 250, 252, 248), 1.85, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(check)
            painter.restore()
            return

        pitch = 6.6
        nw = 3.0
        painter.setPen(Qt.NoPen)

        for i in range(5):
            nx = (i - 2.0) * pitch
            nh = max(4.5, min(26.0, self._needle_h[i]))
            nr = QRectF(nx - nw * 0.5, -nh * 0.5, nw, nh)

            grad = QLinearGradient(nr.topLeft(), nr.bottomLeft())
            if i % 2 == 0:
                grad.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 235))
                grad.setColorAt(0.5, QColor(240, 249, 255, 250))
                grad.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 225))
            else:
                grad.setColorAt(0.0, QColor(c2[0], c2[1], c2[2], 220))
                grad.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 245))
                grad.setColorAt(1.0, QColor(c0[0], c0[1], c0[2], 235))

            painter.setBrush(grad)
            painter.drawRoundedRect(nr, nw * 0.5, nw * 0.5)

        painter.restore()

    def _paint_transcript(self, painter: QPainter, text_rect: QRectF, content_alpha: float):
        tw = int(math.floor(text_rect.width()))
        th = int(math.floor(text_rect.height()))
        if tw <= 8 or th <= 8 or content_alpha <= 0.02:
            return

        doc_h = self._doc.size().height()
        max_scroll = max(0.0, doc_h - float(th))
        eff_scroll = min(self._scroll_y, max_scroll) if max_scroll > 0.5 else 0.0

        painter.save()
        painter.setOpacity(painter.opacity() * content_alpha)

        if eff_scroll <= 0.5:
            painter.setClipRect(text_rect)
            y_off = max(0.0, (float(th) - doc_h) * 0.5)
            painter.translate(text_rect.left(), text_rect.top() + y_off)
            self._doc.drawContents(painter, QRectF(0.0, -4.0, float(tw), float(th) + 8.0))
            painter.restore()
            return

        dpr = max(1.0, float(self.devicePixelRatioF()))
        img_w = max(1, int(math.ceil(tw * dpr)))
        img_h = max(1, int(math.ceil(th * dpr)))
        key = (img_w, img_h, dpr)
        if self._offscreen_img is None or self._offscreen_key != key:
            self._offscreen_img = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
            self._offscreen_img.setDevicePixelRatio(dpr)
            self._offscreen_key = key

        self._offscreen_img.fill(Qt.transparent)
        off = QPainter(self._offscreen_img)
        off.setRenderHint(QPainter.Antialiasing, True)
        off.setRenderHint(QPainter.TextAntialiasing, True)
        off.translate(0.0, -eff_scroll)
        self._doc.drawContents(off, QRectF(0.0, eff_scroll - 2.0, float(tw), float(th) + 8.0))
        off.resetTransform()
        off.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        fade_frac = min(0.34, 16.0 / max(1.0, float(th)))
        mask_g = QLinearGradient(0.0, 0.0, 0.0, float(th))
        mask_g.setColorAt(0.0, QColor(0, 0, 0, 0))
        mask_g.setColorAt(fade_frac, QColor(0, 0, 0, 255))
        mask_g.setColorAt(1.0, QColor(0, 0, 0, 255))
        off.fillRect(QRectF(0.0, 0.0, float(tw), float(th)), mask_g)
        off.end()

        painter.drawImage(text_rect.topLeft(), self._offscreen_img)
        painter.restore()

    def paintEvent(self, event):
        if self._alpha <= 0.008:
            return

        w_cur = max(self.ORB_W, self._w)
        h_cur = max(self.PILL_H_1L, self._h)
        cx = float(self.CANVAS_W) * 0.5
        rect = QRectF(cx - w_cur * 0.5, self.BOTTOM_ANCHOR - h_cur + self._y_off, w_cur, h_cur)
        radius = min(self._radius, h_cur * 0.5, w_cur * 0.5)

        c0 = [_clamp_u8(c) for c in self._current_tri[0]]
        c1 = [_clamp_u8(c) for c in self._current_tri[1]]
        c2 = [_clamp_u8(c) for c in self._current_tri[2]]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setOpacity(max(0.0, min(1.0, self._alpha)))
        painter.setPen(Qt.NoPen)

        for dl, dt, dr, db, sa in (
            (-8.0, -1.0, 8.0, 12.0, 8),
            (-5.0, 0.5, 5.0, 8.0, 15),
            (-2.4, 1.0, 2.4, 4.5, 25),
            (-0.8, 1.0, 0.8, 2.2, 36),
        ):
            sr = rect.adjusted(dl, dt, dr, db)
            painter.setBrush(QColor(0, 0, 0, sa))
            painter.drawRoundedRect(sr, radius + 2.0, radius + 2.0)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, QColor(19, 22, 30, 246))
        bg.setColorAt(0.32, QColor(11, 13, 19, 250))
        bg.setColorAt(1.0, QColor(8, 10, 15, 253))
        painter.setBrush(bg)
        painter.drawRect(rect)

        wave_cx = rect.left() + 28.0
        wave_cy = rect.center().y()
        glow_r = 68.0 + self._energy * 26.0
        left_wash = QRadialGradient(QPointF(wave_cx, wave_cy), glow_r)
        left_wash.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], _clamp_u8(28.0 + self._energy * 34.0)))
        left_wash.setColorAt(0.45, QColor(c1[0], c1[1], c1[2], _clamp_u8(10.0 + self._energy * 14.0)))
        left_wash.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
        painter.setBrush(left_wash)
        painter.drawRect(rect)

        top_glint = QLinearGradient(
            QPointF(rect.left() + 16.0, rect.top() + 0.6),
            QPointF(rect.right() - 16.0, rect.top() + 0.6),
        )
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_glint.setColorAt(0.26, QColor(c0[0], c0[1], c0[2], 56))
        top_glint.setColorAt(0.55, QColor(255, 255, 255, 44))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_glint)
        painter.drawRect(QRectF(rect.left() + 16.0, rect.top() + 0.5, max(0.0, rect.width() - 32.0), 0.9))

        if self.current_state in ("connecting", "listening", "understanding") and rect.width() > 74.0:
            beam_w = max(62.0, rect.width() * 0.34)
            bx = rect.left() - beam_w + self._beam_phase * (rect.width() + beam_w * 2.0)
            beam = QLinearGradient(QPointF(bx, rect.top()), QPointF(bx + beam_w, rect.top()))
            beam.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            beam.setColorAt(0.42, QColor(c0[0], c0[1], c0[2], 165))
            beam.setColorAt(0.55, QColor(255, 255, 255, 210))
            beam.setColorAt(0.74, QColor(c2[0], c2[1], c2[2], 130))
            beam.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(beam)
            painter.drawRect(QRectF(rect.left() + 14.0, rect.top() + 0.6, max(0.0, rect.width() - 28.0), 1.5))

        if 0.0 <= self._sweep_pos < 1.0:
            sw = self._sweep_pos
            env = math.sin(sw * math.pi)
            band_w = max(90.0, rect.width() * 0.38)
            sx = rect.left() - band_w + sw * (rect.width() + band_w * 2.0)
            sweep_g = QLinearGradient(QPointF(sx, rect.top()), QPointF(sx + band_w, rect.bottom()))
            sweep_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 0))
            sweep_g.setColorAt(0.5, QColor(255, 255, 255, int(46 * env)))
            sweep_g.setColorAt(0.62, QColor(c0[0], c0[1], c0[2], int(60 * env)))
            sweep_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 0))
            painter.setBrush(sweep_g)
            painter.drawRect(rect)

        if self.current_state == "follow_up" and self._ttl_total > 0.0:
            rem = max(0.0, 1.0 - (self._ttl_elapsed / self._ttl_total))
            if rem > 0.01:
                full_w = max(0.0, rect.width() - 44.0)
                cur_w = full_w * rem
                bar_rect = QRectF(rect.center().x() - cur_w * 0.5, rect.bottom() - 2.4, cur_w, 1.6)
                bar_g = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
                bar_g.setColorAt(0.0, QColor(c0[0], c0[1], c0[2], 95))
                bar_g.setColorAt(0.5, QColor(c1[0], c1[1], c1[2], 210))
                bar_g.setColorAt(1.0, QColor(c2[0], c2[1], c2[2], 120))
                painter.setBrush(bar_g)
                painter.drawRoundedRect(bar_rect, 0.8, 0.8)

        self._paint_optical_wave(painter, wave_cx, wave_cy, c0, c1, c2)

        unfurl = max(0.0, min(1.0, (rect.width() - 78.0) / 56.0))
        if unfurl > 0.02:
            badge_w = self._badge_width()
            right_pad = (badge_w + 22.0) if badge_w > 0.0 else 18.0
            text_rect = QRectF(
                rect.left() + 56.0,
                rect.top() + 8.0,
                max(20.0, rect.width() - 56.0 - right_pad),
                max(20.0, rect.height() - 16.0),
            )
            self._paint_transcript(painter, text_rect, unfurl)

            if badge_w > 0.0 and rect.width() >= 180.0:
                bh = 22.0
                b_rect = QRectF(rect.right() - badge_w - 13.0, rect.center().y() - bh * 0.5, badge_w, bh)
                painter.setBrush(QColor(c0[0], c0[1], c0[2], int(28 * unfurl)))
                painter.setPen(QPen(QColor(c0[0], c0[1], c0[2], int(105 * unfurl)), 0.9))
                painter.drawRoundedRect(b_rect, 11.0, 11.0)
                painter.setFont(self.font_badge)
                painter.setPen(QColor(235, 248, 255, int(238 * unfurl)))
                painter.drawText(b_rect, Qt.AlignCenter, f"+{self._queued_count} queued")

        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        bevel = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bevel.setColorAt(0.0, QColor(255, 255, 255, 20))
        bevel.setColorAt(0.35, QColor(255, 255, 255, 4))
        bevel.setColorAt(1.0, QColor(0, 0, 0, 28))
        painter.setPen(QPen(bevel, 0.75))
        painter.drawRoundedRect(rect.adjusted(1.4, 1.4, -1.4, -1.4), max(1.0, radius - 1.4), max(1.0, radius - 1.4))
        painter.end()

    def cleanup(self):
        if self._cleaned:
            return
        self._cleaned = True
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        if self.udpSocket is not None:
            try:
                self.udpSocket.close()
            except Exception:
                pass

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)


if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    panel = STTPopup()
    app.aboutToQuit.connect(panel.cleanup)
    sys.exit(app.exec_())
