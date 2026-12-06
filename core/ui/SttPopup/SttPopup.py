import sys
import os
import json
import math
import time
import array
from collections import deque
from PyQt5.QtWidgets import (
    QApplication, QWidget, QHBoxLayout,
    QVBoxLayout, QFrame, QSizePolicy
)
from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QParallelAnimationGroup,
    QEasingCurve, QPointF, QRect, QRectF, QSize,
    QObject, qInstallMessageHandler
)
from PyQt5.QtGui import (
    QColor, QPainter, QFont, QFontDatabase, QLinearGradient,
    QRadialGradient, QPen, QPainterPath, QTextDocument,
    QTextOption, QTextCursor, QTextCharFormat,
    QTextBlockFormat, QImage
)
from PyQt5.QtNetwork import QUdpSocket, QHostAddress

try:
    import numpy as np
except Exception:
    np = None

try:
    from PyQt5.QtMultimedia import (
        QAudio, QAudioDeviceInfo, QAudioFormat, QAudioInput
    )
    HAS_QT_AUDIO = True
except Exception:
    HAS_QT_AUDIO = False

os.environ["QT_LOGGING_RULES"] = "qt.qpa.window=false;qt.text.font.db=false;default.warning=false"


def _stt_qt_message_handler(mode, context, message):
    suppressed = (
        "OpenType support missing",
        "QColor",
        "Unable to set geometry",
        "Resulting geometry",
        "QWindowsWindow::setGeometry",
        "QAudioInput",
    )
    if any(s in message for s in suppressed):
        return


qInstallMessageHandler(_stt_qt_message_handler)


def _clamp_u8(val):
    return max(0, min(255, int(round(val))))


def _lerp(a, b, t):
    return a + (b - a) * t


class LiveMicAnalyzer(QObject):
    def __init__(self, bar_bands, band_tilts, parent=None):
        super().__init__(parent)
        self._bar_bands = bar_bands
        self._band_tilts = band_tilts
        self._audio_input = None
        self._io_device = None
        self.is_active = False
        self.norm_rms = 0.0
        self.band_energies = [0.0] * len(bar_bands)
        self._started_at = 0.0
        self._packets_received = 0

        self._sample_rate = 16000
        self._channels = 1
        self._sample_size = 16
        self._sample_type = None
        self._fft_size = 512
        self._ring_np = None
        self._ring_py = deque(maxlen=256)
        self._window_np = None
        self._py_window = []
        self._bin_ranges = []
        self._goertzel_probes = []

        self._noise_floor = 0.0025
        self._agc_peak = 0.022
        self._band_floors = [0.0012] * len(bar_bands)

    def has_live_signal(self):
        if not self.is_active:
            return False
        if self._packets_received > 0:
            return True
        return (time.perf_counter() - self._started_at) < 0.75

    def _reset_calibration(self):
        self._noise_floor = 0.0025
        self._agc_peak = 0.022
        self._band_floors = [0.0012] * len(self._bar_bands)
        self.norm_rms = 0.0
        for i in range(len(self.band_energies)):
            self.band_energies[i] = 0.0

    def _prepare_analysis(self):
        self._fft_size = 512 if self._sample_rate <= 24000 else 1024
        nyquist = self._sample_rate * 0.5

        if np is not None:
            self._ring_np = np.zeros(self._fft_size, dtype=np.float32)
            idx = np.arange(self._fft_size, dtype=np.float32)
            denom = max(1.0, float(self._fft_size - 1))
            self._window_np = (0.5 - 0.5 * np.cos(2.0 * np.pi * idx / denom)).astype(np.float32)
            bin_count = self._fft_size // 2 + 1
            self._bin_ranges = []
            for low_hz, high_hz in self._bar_bands:
                low_bin = max(1, int(math.floor((low_hz / nyquist) * bin_count)))
                high_bin = min(
                    bin_count - 1,
                    max(low_bin, int(math.ceil((high_hz / nyquist) * bin_count)))
                )
                self._bin_ranges.append((low_bin, high_bin))
        else:
            py_len = 256 if self._sample_rate <= 24000 else 512
            self._ring_py = deque([0.0] * py_len, maxlen=py_len)
            denom = max(1.0, float(py_len - 1))
            self._py_window = [
                0.5 - 0.5 * math.cos(2.0 * math.pi * n / denom)
                for n in range(py_len)
            ]
            self._goertzel_probes = []
            for low_hz, high_hz in self._bar_bands:
                span = high_hz - low_hz
                freqs = (
                    low_hz + span * 0.2,
                    low_hz + span * 0.5,
                    low_hz + span * 0.8
                )
                coeffs = [
                    2.0 * math.cos(2.0 * math.pi * min(f, nyquist * 0.95) / self._sample_rate)
                    for f in freqs
                ]
                self._goertzel_probes.append(coeffs)

    def start(self):
        if self.is_active:
            return True
        if not HAS_QT_AUDIO:
            return False

        try:
            device = QAudioDeviceInfo.defaultInputDevice()
            if device.isNull():
                return False

            fmt = QAudioFormat()
            fmt.setSampleRate(16000)
            fmt.setChannelCount(1)
            fmt.setSampleSize(16)
            fmt.setCodec("audio/pcm")
            fmt.setByteOrder(QAudioFormat.LittleEndian)
            fmt.setSampleType(QAudioFormat.SignedInt)

            if not device.isFormatSupported(fmt):
                fmt = device.nearestFormat(fmt)

            if (not fmt.isValid()
                    or fmt.sampleRate() <= 0
                    or fmt.channelCount() < 1
                    or fmt.sampleSize() not in (8, 16, 32)):
                return False

            self._sample_rate = fmt.sampleRate()
            self._channels = fmt.channelCount()
            self._sample_size = fmt.sampleSize()
            self._sample_type = fmt.sampleType()
            self._prepare_analysis()
            self._reset_calibration()

            audio_input = QAudioInput(device, fmt, self)
            audio_input.setBufferSize(2048 if self._sample_rate <= 24000 else 4096)
            io_dev = audio_input.start()
            if io_dev is None or audio_input.error() != QAudio.NoError:
                audio_input.stop()
                audio_input.deleteLater()
                return False

            self._audio_input = audio_input
            self._io_device = io_dev
            self._io_device.readyRead.connect(self._on_ready_read)
            self._started_at = time.perf_counter()
            self._packets_received = 0
            self.is_active = True
            return True
        except Exception:
            self.stop()
            return False

    def stop(self):
        self.is_active = False
        self._packets_received = 0
        self._reset_calibration()

        if self._io_device is not None:
            try:
                self._io_device.readyRead.disconnect(self._on_ready_read)
            except Exception:
                pass
            self._io_device = None

        if self._audio_input is not None:
            try:
                self._audio_input.stop()
                self._audio_input.deleteLater()
            except Exception:
                pass
            self._audio_input = None

    def _decode_pcm_np(self, raw):
        n_bytes = len(raw)
        if self._sample_size == 16:
            usable = n_bytes - (n_bytes % 2)
            if usable <= 0:
                return None
            samples = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
        elif self._sample_size == 32 and self._sample_type == QAudioFormat.Float:
            usable = n_bytes - (n_bytes % 4)
            if usable <= 0:
                return None
            samples = np.frombuffer(raw[:usable], dtype=np.float32).copy()
        elif self._sample_size == 32:
            usable = n_bytes - (n_bytes % 4)
            if usable <= 0:
                return None
            samples = np.frombuffer(raw[:usable], dtype=np.int32).astype(np.float32) * (1.0 / 2147483648.0)
        elif self._sample_size == 8:
            samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) * (1.0 / 128.0)
        else:
            return None

        if self._channels > 1:
            frames = (samples.size // self._channels) * self._channels
            if frames <= 0:
                return None
            samples = samples[:frames].reshape(-1, self._channels).mean(axis=1)
        return samples

    def _decode_pcm_py(self, raw):
        n_bytes = len(raw)
        if self._sample_size == 16:
            usable = n_bytes - (n_bytes % 2)
            if usable <= 0:
                return []
            arr = array.array("h")
            arr.frombytes(raw[:usable])
            samples = [v * (1.0 / 32768.0) for v in arr]
        elif self._sample_size == 32 and self._sample_type == QAudioFormat.Float:
            usable = n_bytes - (n_bytes % 4)
            if usable <= 0:
                return []
            arr = array.array("f")
            arr.frombytes(raw[:usable])
            samples = list(arr)
        elif self._sample_size == 32:
            usable = n_bytes - (n_bytes % 4)
            if usable <= 0:
                return []
            arr = array.array("i")
            arr.frombytes(raw[:usable])
            samples = [v * (1.0 / 2147483648.0) for v in arr]
        elif self._sample_size == 8:
            samples = [(b - 128.0) * (1.0 / 128.0) for b in raw]
        else:
            return []

        if self._channels > 1:
            ch = self._channels
            frames = (len(samples) // ch) * ch
            if frames <= 0:
                return []
            inv_ch = 1.0 / ch
            samples = [sum(samples[i:i + ch]) * inv_ch for i in range(0, frames, ch)]
        return samples

    def _update_agc_and_bands(self, raw_rms, raw_band_mags):
        if raw_rms < self._noise_floor:
            self._noise_floor = 0.84 * self._noise_floor + 0.16 * raw_rms
        elif raw_rms < self._noise_floor * 2.1:
            self._noise_floor = 0.992 * self._noise_floor + 0.008 * raw_rms
        self._noise_floor = max(0.0004, min(0.032, self._noise_floor))

        clean_rms = max(0.0, raw_rms - self._noise_floor * 1.42)

        if clean_rms > self._agc_peak:
            self._agc_peak = 0.62 * self._agc_peak + 0.38 * clean_rms
        else:
            self._agc_peak = max(0.014, self._agc_peak * 0.986)

        rms_scaled = clean_rms / max(0.014, self._agc_peak)
        self.norm_rms = math.tanh(math.pow(max(0.0, rms_scaled), 0.82) * 2.1)

        band_ref = max(0.0042, self._agc_peak * 0.40)
        for i, mag in enumerate(raw_band_mags):
            tilted = mag * self._band_tilts[i]
            bf = self._band_floors[i]
            if tilted < bf:
                bf = 0.84 * bf + 0.16 * tilted
            elif tilted < bf * 2.1:
                bf = 0.992 * bf + 0.008 * tilted
            bf = max(0.0002, min(0.025, bf))
            self._band_floors[i] = bf

            clean_band = max(0.0, tilted - bf * 1.38)
            norm_b = math.tanh(math.pow(clean_band / band_ref, 0.84) * 1.65)
            prev = self.band_energies[i]
            alpha = 0.82 if norm_b > prev else 0.55
            self.band_energies[i] = prev * (1.0 - alpha) + norm_b * alpha

    def _on_ready_read(self):
        if not self.is_active or self._io_device is None:
            return
        try:
            raw = bytes(self._io_device.readAll())
            if not raw:
                return
            self._packets_received += 1

            if np is not None:
                samples = self._decode_pcm_np(raw)
                if samples is None or samples.size == 0:
                    return
                k = samples.size
                if k >= self._fft_size:
                    self._ring_np[:] = samples[-self._fft_size:]
                else:
                    self._ring_np[:-k] = self._ring_np[k:]
                    self._ring_np[-k:] = samples

                dc = float(np.mean(self._ring_np))
                centered = self._ring_np - dc
                raw_rms = float(np.sqrt(np.mean(centered * centered)))

                windowed = centered * self._window_np
                spec = np.abs(np.fft.rfft(windowed)) * (4.0 / self._fft_size)

                mags = []
                for low_bin, high_bin in self._bin_ranges:
                    seg = spec[low_bin:high_bin + 1]
                    if seg.size > 0:
                        rms_bin = float(np.sqrt(np.mean(seg * seg)))
                        max_val = float(np.max(seg))
                        mags.append(rms_bin * 0.62 + max_val * 0.38)
                    else:
                        mags.append(0.0)
                self._update_agc_and_bands(raw_rms, mags)
            else:
                samples = self._decode_pcm_py(raw)
                if not samples:
                    return
                self._ring_py.extend(samples)
                buf = list(self._ring_py)
                m = len(buf)
                if m == 0:
                    return
                mean_v = sum(buf) / m
                centered = [v - mean_v for v in buf]
                sq = 0.0
                for v in centered:
                    sq += v * v
                raw_rms = math.sqrt(sq / m)

                win = self._py_window
                if len(win) != m:
                    return
                windowed = [centered[j] * win[j] for j in range(m)]
                scale_m = 4.0 / m

                mags = []
                for coeffs in self._goertzel_probes:
                    sq_b = 0.0
                    max_b = 0.0
                    for coeff in coeffs:
                        s0 = 0.0
                        s1 = 0.0
                        s2 = 0.0
                        for x in windowed:
                            s0 = x + coeff * s1 - s2
                            s2 = s1
                            s1 = s0
                        power = s1 * s1 + s2 * s2 - coeff * s1 * s2
                        mag = math.sqrt(max(0.0, power)) * scale_m
                        sq_b += mag * mag
                        if mag > max_b:
                            max_b = mag
                    rms_b = math.sqrt(sq_b / len(coeffs))
                    mags.append(rms_b * 0.62 + max_b * 0.38)
                self._update_agc_and_bands(raw_rms, mags)
        except Exception:
            pass


class WaveformIndicator(QWidget):
    CY = 256.0
    BAR_COUNT = 7
    BAR_WIDTH = 50.0
    BAR_PITCH = 88.0
    MIN_H = 62.0
    MAX_PEAK = 398.0
    VOCAL_BANDS = (
        (95.0, 340.0),
        (340.0, 760.0),
        (760.0, 1450.0),
        (1450.0, 2500.0),
        (2500.0, 4200.0),
    )
    BAND_TILTS = (1.0, 1.32, 1.85, 2.55, 3.2)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(54, 34)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.mode = "idle"
        self.is_animating = False
        self.energy = 0.0
        self.mode_blend = 0.0
        self.check_scale = 0.0
        self.prev_rms = 0.0
        self.last_ripple_at = 0.0
        self.ripples = []
        self.sheen_phase = 0.0
        self.impulse_sheen = 1.5
        self.idle_phase = 0.0
        self.sim_phase = 0.0
        self.last_frame = time.perf_counter()
        self._mic_attempted = False

        self.bars = self._build_bar_models()
        self.raw_levels = [0.0] * self.BAR_COUNT
        self.coupled_levels = [0.0] * self.BAR_COUNT

        bar_bands = [(b["low_hz"], b["high_hz"]) for b in self.bars]
        bar_tilts = [b["tilt"] for b in self.bars]
        self.mic = LiveMicAnalyzer(bar_bands, bar_tilts, self)

        self.anim_timer = QTimer(self)
        self.anim_timer.setTimerType(Qt.PreciseTimer)
        self.anim_timer.timeout.connect(self.update_bars)

    def _build_bar_models(self):
        count = self.BAR_COUNT
        mid = (count - 1) * 0.5
        models = []
        for i in range(count):
            dist = abs(i - mid)
            norm_dist = dist / mid if mid > 0 else 0.0
            arch = math.pow(math.cos(norm_dist * math.pi * 0.44), 1.3)
            x_center = 256.0 + (i - mid) * self.BAR_PITCH
            idle_h = self.MIN_H + arch * 98.0
            max_h = self.MIN_H + 124.0 + arch * (self.MAX_PEAK - (self.MIN_H + 124.0))

            ring_idx = min(len(self.VOCAL_BANDS) - 1, int(round(dist)))
            band = self.VOCAL_BANDS[ring_idx]
            tilt = self.BAND_TILTS[ring_idx]
            side_sign = -1 if i < mid else (1 if i > mid else 0)
            span = band[1] - band[0]
            low_hz = max(85.0, band[0] + (span * 0.14 if side_sign > 0 else 0.0))
            high_hz = band[1] - (span * 0.14 if side_sign < 0 else 0.0)

            models.append({
                "x_center": x_center,
                "width": self.BAR_WIDTH,
                "current_w": self.BAR_WIDTH,
                "idle_h": idle_h,
                "max_h": max_h,
                "arch": arch,
                "dist": dist,
                "norm_dist": norm_dist,
                "low_hz": low_hz,
                "high_hz": high_hz,
                "tilt": tilt,
                "current_h": idle_h,
                "velocity": 0.0,
                "float_y": 0.0,
                "float_vel": 0.0,
                "level": 0.0,
                "wave_level": 0.0,
                "ripple_boost": 0.0,
                "phase_offset": i * 0.68,
                "breath_freq": 1.6 + (1.0 - norm_dist) * 0.38,
            })
        return models

    def start_animation(self, mode):
        prev_mode = self.mode
        self.mode = mode
        self.is_animating = True
        if mode == "listening":
            if prev_mode != "listening" or not self._mic_attempted:
                self._mic_attempted = True
                self.mic.start()
        else:
            self._mic_attempted = False
            self.mic.stop()

        if not self.anim_timer.isActive():
            self.last_frame = time.perf_counter()
            self.anim_timer.start(16)
        self.update()

    def stop_animation(self, mode):
        prev_mode = self.mode
        self.mode = mode
        self.is_animating = False
        self._mic_attempted = False
        self.mic.stop()
        if mode == "transcribed":
            self.energy = 0.0
            if prev_mode != "transcribed":
                self.check_scale = 0.6
            if not self.anim_timer.isActive():
                self.last_frame = time.perf_counter()
                self.anim_timer.start(16)
        self.update()

    def pause_when_hidden(self):
        self._mic_attempted = False
        self.mic.stop()
        if self.anim_timer.isActive():
            self.anim_timer.stop()

    def update_bars(self):
        now = time.perf_counter()
        dt = min(0.035, max(0.001, now - self.last_frame))
        self.last_frame = now
        self.idle_phase += dt

        if self.mode == "transcribed":
            self.check_scale += (1.0 - self.check_scale) * (1.0 - math.exp(-18.0 * dt))
            if self.check_scale >= 0.995:
                self.check_scale = 1.0
                self.anim_timer.stop()
            self.update()
            return

        count = self.BAR_COUNT
        rms_norm = 0.0

        target_blend = 1.0 if self.mode == "understanding" else 0.0
        self.mode_blend += (target_blend - self.mode_blend) * (1.0 - math.exp(-10.0 * dt))

        if self.is_animating and self.mode == "listening":
            if self.mic.has_live_signal():
                rms_norm = self.mic.norm_rms
                for i in range(count):
                    b = self.bars[i]
                    band_val = self.mic.band_energies[i]
                    mixed = band_val * 0.68 + rms_norm * (0.34 + b["arch"] * 0.14)
                    self.raw_levels[i] = min(1.0, mixed)
            else:
                self.sim_phase += dt
                phrase = max(0.0, math.sin(self.sim_phase * 1.18) * 0.66 + 0.34)
                syllable = math.pow(
                    0.5 + 0.5 * math.sin(self.sim_phase * 7.6) * math.cos(self.sim_phase * 3.1),
                    1.28
                )
                sim_env = min(1.0, phrase * syllable * 1.02)
                rms_norm = sim_env
                for i in range(count):
                    b = self.bars[i]
                    mod = 0.50 + 0.50 * math.sin(
                        self.sim_phase * (5.2 + i * 0.94) + b["phase_offset"]
                    )
                    self.raw_levels[i] = min(1.0, sim_env * mod * (0.88 + b["arch"] * 0.24))
        elif self.is_animating and self.mode == "understanding":
            self.sim_phase += dt
            rms_norm = 0.40 + 0.16 * math.sin(self.sim_phase * 3.2)
            for i in range(count):
                b = self.bars[i]
                wave = 0.5 + 0.5 * math.sin(self.sim_phase * 4.6 - i * 0.68)
                self.raw_levels[i] = min(1.0, (0.26 + wave * 0.56) * (0.82 + b["arch"] * 0.24))
        else:
            for i in range(count):
                self.raw_levels[i] = 0.0

        onset_delta = rms_norm - self.prev_rms
        self.prev_rms = rms_norm
        if onset_delta > 0.09 and (now - self.last_ripple_at) > 0.14:
            self.last_ripple_at = now
            self.ripples.append({
                "age": 0.0,
                "strength": min(1.0, onset_delta * 3.0 + rms_norm * 0.45)
            })
            if len(self.ripples) > 5:
                self.ripples.pop(0)
            if self.impulse_sheen >= 1.0 and rms_norm > 0.24:
                self.impulse_sheen = 0.0

        for r in range(len(self.ripples) - 1, -1, -1):
            self.ripples[r]["age"] += dt
            if self.ripples[r]["age"] > 0.70:
                self.ripples.pop(r)

        for i in range(count):
            prev_l = self.raw_levels[i - 1] if i > 0 else self.raw_levels[i]
            next_l = self.raw_levels[i + 1] if i < count - 1 else self.raw_levels[i]
            self.coupled_levels[i] = self.raw_levels[i] * 0.72 + (prev_l + next_l) * 0.14

        energy_rate = 26.0 if rms_norm > self.energy else 6.8
        self.energy += (rms_norm - self.energy) * (1.0 - math.exp(-energy_rate * dt))

        for i in range(count):
            b = self.bars[i]
            lvl = self.coupled_levels[i]
            lvl_rate = 30.0 if lvl > b["level"] else 8.2
            b["level"] += (lvl - b["level"]) * (1.0 - math.exp(-lvl_rate * dt))

            ripple_boost = 0.0
            for rp in self.ripples:
                wave_front = rp["age"] * 9.8
                delta_d = b["dist"] - wave_front
                env = math.exp(-delta_d * delta_d * 1.4) * max(0.0, 1.0 - rp["age"] / 0.70)
                ripple_boost += env * rp["strength"]

            harmonic_idle = (
                math.sin(self.idle_phase * b["breath_freq"] - b["phase_offset"]) * 16.0
                + math.sin(self.idle_phase * 0.9 + b["dist"] * 0.92) * 6.0
            )
            idle_mix = max(0.0, 1.0 - b["level"] * 2.6)
            wave_level = min(1.08, b["level"] + ripple_boost * 0.26)
            target_h = max(
                52.0,
                min(410.0, b["idle_h"] + harmonic_idle * idle_mix + wave_level * (b["max_h"] - b["idle_h"]))
            )

            rising = target_h > b["current_h"]
            stiffness = 390.0 if rising else 135.0
            damping = 27.0 if rising else 19.5
            accel = (target_h - b["current_h"]) * stiffness - b["velocity"] * damping
            b["velocity"] += accel * dt
            b["current_h"] += b["velocity"] * dt

            if b["current_h"] < 50.0:
                b["current_h"] = 50.0
                b["velocity"] = 0.0
            elif b["current_h"] > 416.0:
                b["current_h"] = 416.0
                b["velocity"] = 0.0

            target_float = (
                math.sin(self.idle_phase * 2.1 - b["phase_offset"]) * (4.5 * idle_mix + 2.8 * b["level"])
                - ripple_boost * 7.0
            )
            f_accel = (target_float - b["float_y"]) * 170.0 - b["float_vel"] * 18.0
            b["float_vel"] += f_accel * dt
            b["float_y"] += b["float_vel"] * dt

            stretch = max(-0.07, min(0.11, b["velocity"] / 1750.0))
            target_w = b["width"] * (1.0 - stretch * 0.55)
            b["current_w"] += (target_w - b["current_w"]) * (1.0 - math.exp(-24.0 * dt))
            b["wave_level"] = wave_level
            b["ripple_boost"] = ripple_boost

        sheen_speed = 0.26 + self.energy * 0.72
        self.sheen_phase = (self.sheen_phase + sheen_speed * dt) % 1.48
        if self.impulse_sheen < 1.0:
            self.impulse_sheen += dt * 1.9

        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5

        if self.mode == "transcribed":
            s = max(0.6, min(1.0, self.check_scale))
            painter.save()
            painter.translate(cx, cy)
            painter.scale(s, s)
            painter.setPen(Qt.NoPen)

            outer_glow = QRadialGradient(QPointF(0.0, 0.0), 14.5)
            outer_glow.setColorAt(0.0, QColor(52, 211, 102, 68))
            outer_glow.setColorAt(0.62, QColor(52, 211, 102, 16))
            outer_glow.setColorAt(1.0, QColor(52, 211, 102, 0))
            painter.setBrush(outer_glow)
            painter.drawEllipse(QPointF(0.0, 0.0), 14.5, 14.5)

            badge_grad = QLinearGradient(-9.5, -9.5, 9.5, 9.5)
            badge_grad.setColorAt(0.0, QColor(74, 222, 128, 255))
            badge_grad.setColorAt(1.0, QColor(22, 163, 74, 250))
            painter.setBrush(badge_grad)
            painter.drawEllipse(QPointF(0.0, 0.0), 9.5, 9.5)

            check_pen = QPen(QColor(255, 255, 255, 255), 2.0,
                             Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(check_pen)
            path = QPainterPath()
            path.moveTo(-3.8, 0.4)
            path.lineTo(-1.0, 3.2)
            path.lineTo(4.1, -2.6)
            painter.drawPath(path)
            painter.restore()
            return

        hot_t = min(1.0, max(0.0, (self.energy - 0.14) * 0.82))
        mb = self.mode_blend

        c1_r = _lerp(_lerp(10.0, 14.0, hot_t), _lerp(124.0, 147.0, hot_t), mb)
        c1_g = _lerp(_lerp(132.0, 158.0, hot_t), _lerp(58.0, 82.0, hot_t), mb)
        c1_b = _lerp(255.0, _lerp(237.0, 250.0, hot_t), mb)

        c2_r = _lerp(_lerp(0.0, 42.0, hot_t), _lerp(168.0, 196.0, hot_t), mb)
        c2_g = _lerp(_lerp(212.0, 224.0, hot_t), _lerp(85.0, 118.0, hot_t), mb)
        c2_b = _lerp(255.0, _lerp(247.0, 255.0, hot_t), mb)

        c3_r = _lerp(_lerp(56.0, 134.0, hot_t), _lerp(216.0, 234.0, hot_t), mb)
        c3_g = _lerp(_lerp(189.0, 228.0, hot_t), _lerp(130.0, 178.0, hot_t), mb)
        c3_b = _lerp(_lerp(248.0, 255.0, hot_t), _lerp(254.0, 255.0, hot_t), mb)

        col1 = QColor(_clamp_u8(c1_r), _clamp_u8(c1_g), _clamp_u8(c1_b))
        col2 = QColor(_clamp_u8(c2_r), _clamp_u8(c2_g), _clamp_u8(c2_b))
        col3 = QColor(_clamp_u8(c3_r), _clamp_u8(c3_g), _clamp_u8(c3_b))

        core_mid = QColor(
            _clamp_u8(_lerp(186.0, 232.0, mb)),
            _clamp_u8(_lerp(230.0, 180.0, mb)),
            _clamp_u8(_lerp(253.0, 255.0, mb))
        )

        scale = min((w - 4.0) / 578.0, (h - 2.0) / 420.0)
        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)
        painter.translate(-256.0, -256.0)

        wg1 = QLinearGradient(-34.0, 40.0, 546.0, 472.0)
        wg1.setColorAt(0.0, col1)
        wg1.setColorAt(0.52, col2)
        wg1.setColorAt(1.0, col3)

        wg2 = QLinearGradient(546.0, 40.0, -34.0, 472.0)
        wg2.setColorAt(0.0, col3)
        wg2.setColorAt(0.52, col2)
        wg2.setColorAt(1.0, col1)

        clip_path = QPainterPath()
        painter.setPen(Qt.NoPen)

        for i, b in enumerate(self.bars):
            bw = b["current_w"]
            bh = b["current_h"]
            bx = b["x_center"] - bw * 0.5
            by = self.CY + b["float_y"] - bh * 0.5
            rx = bw * 0.5
            wl = min(1.0, b["wave_level"])
            rb = b["ripple_boost"]
            lvl = b["level"]

            bar_rect = QRectF(bx, by, bw, bh)
            clip_path.addRoundedRect(bar_rect, rx, rx)

            painter.setBrush(wg1 if i % 2 == 0 else wg2)
            painter.drawRoundedRect(bar_rect, rx, rx)

            core_op = min(0.54, 0.08 + lvl * 0.38 + rb * 0.18)
            cw = bw * (0.42 + wl * 0.16)
            ch = max(16.0, bh * (0.34 + wl * 0.42))
            c_x = b["x_center"] - cw * 0.5
            c_y = self.CY + b["float_y"] - ch * 0.5
            c_rx = cw * 0.5

            g_core = QLinearGradient(c_x, c_y, c_x, c_y + ch)
            g_core.setColorAt(0.0, QColor(255, 255, 255, 0))
            g_core.setColorAt(0.32, QColor(core_mid.red(), core_mid.green(), core_mid.blue(), _clamp_u8(255.0 * 0.45 * core_op)))
            g_core.setColorAt(0.50, QColor(255, 255, 255, _clamp_u8(255.0 * 0.80 * core_op)))
            g_core.setColorAt(0.68, QColor(core_mid.red(), core_mid.green(), core_mid.blue(), _clamp_u8(255.0 * 0.45 * core_op)))
            g_core.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(g_core)
            painter.drawRoundedRect(QRectF(c_x, c_y, cw, ch), c_rx, c_rx)

            spec_op = min(0.46, 0.16 + lvl * 0.26 + rb * 0.10)
            sp_w = max(5.0, bw * 0.16)
            sp_h = max(14.0, bh - 30.0)
            sp_x = bx + bw * 0.18
            sp_y = by + 15.0
            sp_rx = sp_w * 0.5

            g_spec = QLinearGradient(sp_x, sp_y, sp_x, sp_y + sp_h)
            g_spec.setColorAt(0.0, QColor(255, 255, 255, _clamp_u8(255.0 * 0.72 * spec_op)))
            g_spec.setColorAt(0.48, QColor(224, 247, 255, _clamp_u8(255.0 * 0.16 * spec_op)))
            g_spec.setColorAt(1.0, QColor(255, 255, 255, _clamp_u8(255.0 * 0.58 * spec_op)))
            painter.setBrush(g_spec)
            painter.drawRoundedRect(QRectF(sp_x, sp_y, sp_w, sp_h), sp_rx, sp_rx)

        painter.save()
        painter.setClipPath(clip_path)

        if self.sheen_phase < 0.85:
            sheen_prog = min(1.0, self.sheen_phase / 0.85)
            sheen_x = -560.0 + sheen_prog * 1240.0
            sheen_op = 0.20 + self.energy * 0.26

            painter.save()
            painter.translate(sheen_x, 0.0)
            painter.translate(256.0, 256.0)
            painter.rotate(28.0)
            painter.translate(-256.0, -256.0)
            g_sheen = QLinearGradient(-170.0, 0.0, -5.0, 0.0)
            g_sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
            g_sheen.setColorAt(0.5, QColor(255, 255, 255, _clamp_u8(255.0 * 0.72 * sheen_op)))
            g_sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(g_sheen)
            painter.drawRect(QRectF(-170.0, -90.0, 165.0, 700.0))
            painter.restore()

        if self.impulse_sheen < 1.0:
            bx_pos = -480.0 + min(1.0, self.impulse_sheen) * 1160.0
            b_op = math.sin(min(1.0, self.impulse_sheen) * math.pi) * 0.48
            if b_op > 0.01:
                painter.save()
                painter.translate(bx_pos, 0.0)
                painter.translate(256.0, 256.0)
                painter.rotate(-24.0)
                painter.translate(-256.0, -256.0)
                g_burst = QLinearGradient(-120.0, 0.0, -28.0, 0.0)
                g_burst.setColorAt(0.0, QColor(224, 247, 255, 0))
                g_burst.setColorAt(0.5, QColor(255, 255, 255, _clamp_u8(255.0 * 0.88 * b_op)))
                g_burst.setColorAt(1.0, QColor(224, 247, 255, 0))
                painter.setBrush(g_burst)
                painter.drawRect(QRectF(-120.0, -90.0, 92.0, 700.0))
                painter.restore()

        painter.restore()
        painter.restore()


class ScrollingTextWidget(QWidget):
    MAX_VISIBLE_LINES = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._doc = QTextDocument(self)
        self._doc.setDocumentMargin(2.0)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        opt.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._doc.setDefaultTextOption(opt)

        self._text = ""
        self._color = QColor(203, 213, 225, 130)
        self._font = QFont("Segoe UI", 11, QFont.Normal)
        self._style_key = None
        self._doc_height = 24.0
        self._line_height = 23.0
        self._max_visible_height = 50.0
        self._scroll_y = 0.0
        self._target_scroll_y = 0.0
        self._offscreen_img = None
        self._offscreen_key = None

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setTimerType(Qt.PreciseTimer)
        self._scroll_timer.timeout.connect(self._tick_scroll)

    def _parse_color(self, color_val):
        if isinstance(color_val, QColor):
            return color_val
        s = str(color_val).strip()
        if s.startswith("rgba(") and s.endswith(")"):
            parts = [p.strip() for p in s[5:-1].split(",")]
            if len(parts) == 4:
                r = int(float(parts[0]))
                g = int(float(parts[1]))
                b = int(float(parts[2]))
                a_raw = float(parts[3])
                a = int(round(a_raw * 255.0)) if a_raw <= 1.0 else int(round(a_raw))
                return QColor(_clamp_u8(r), _clamp_u8(g), _clamp_u8(b), _clamp_u8(a))
        return QColor(s)

    def set_text_style(self, text, color, font, is_hindi=False):
        qcolor = self._parse_color(color)
        styled_font = QFont(font)
        styled_font.setLetterSpacing(QFont.AbsoluteSpacing, 0.12)
        fixed_lh = 25.0 if is_hindi else 22.5

        key = (
            text,
            qcolor.rgba(),
            styled_font.family(),
            round(styled_font.pointSizeF(), 2),
            styled_font.weight(),
            fixed_lh
        )
        if key == self._style_key:
            return

        prev_len = len(self._text)
        self._style_key = key
        self._text = text
        self._color = qcolor
        self._font = styled_font
        self._line_height = fixed_lh
        self._max_visible_height = math.ceil(fixed_lh * self.MAX_VISIBLE_LINES) + 4.0

        self._doc.setDefaultFont(styled_font)
        self._doc.setPlainText(text)

        cursor = QTextCursor(self._doc)
        cursor.select(QTextCursor.Document)
        char_fmt = QTextCharFormat()
        char_fmt.setForeground(qcolor)
        char_fmt.setFont(styled_font)
        cursor.mergeCharFormat(char_fmt)

        block_fmt = QTextBlockFormat()
        block_fmt.setLineHeight(fixed_lh, QTextBlockFormat.FixedHeight)
        cursor.mergeBlockFormat(block_fmt)

        if len(text) < prev_len and len(text) <= 24:
            self._scroll_y = 0.0
            self._target_scroll_y = 0.0

        self.update()

    def _count_laid_out_lines(self):
        lines = 0
        block = self._doc.begin()
        while block.isValid():
            lay = block.layout()
            if lay is not None:
                lines += max(1, lay.lineCount())
            block = block.next()
        return max(1, lines)

    def measure_for_max_width(self, max_width):
        self._doc.setTextWidth(-1.0)
        ideal_w = math.ceil(self._doc.idealWidth()) + 4.0

        if ideal_w <= max_width:
            target_w = max(56.0, ideal_w)
        else:
            target_w = float(max_width)

        self._doc.setTextWidth(target_w)
        doc_h = math.ceil(self._doc.size().height())
        line_count = self._count_laid_out_lines()
        is_multiline = line_count >= 2

        self._doc_height = float(doc_h)
        visible_h = min(self._doc_height, self._max_visible_height)

        self._target_scroll_y = max(0.0, self._doc_height - visible_h)
        if self._target_scroll_y <= 0.5:
            self._scroll_y = 0.0
            self._target_scroll_y = 0.0
            if self._scroll_timer.isActive():
                self._scroll_timer.stop()
        elif abs(self._target_scroll_y - self._scroll_y) > 0.5:
            if not self._scroll_timer.isActive():
                self._scroll_timer.start(16)

        self.update()
        return int(math.ceil(target_w)), int(math.ceil(visible_h)), is_multiline

    def pause_when_hidden(self):
        if self._scroll_timer.isActive():
            self._scroll_timer.stop()

    def _tick_scroll(self):
        diff = self._target_scroll_y - self._scroll_y
        if abs(diff) <= 0.35:
            self._scroll_y = self._target_scroll_y
            self._scroll_timer.stop()
        else:
            self._scroll_y += diff * 0.24
        self.update()

    def paintEvent(self, event):
        w = self.width()
        h = self.height()
        if w <= 1 or h <= 1:
            return

        doc_h = self._doc.size().height()
        max_scroll = max(0.0, doc_h - float(h))
        effective_scroll = min(self._scroll_y, max_scroll) if max_scroll > 0.5 else 0.0

        if effective_scroll <= 0.5:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            y_off = max(0.0, (float(h) - doc_h) * 0.5)
            painter.translate(0.0, y_off)
            self._doc.drawContents(painter, QRectF(0.0, -4.0, float(w), float(h) + 8.0))
            return

        dpr = self.devicePixelRatioF()
        img_w = max(1, int(math.ceil(w * dpr)))
        img_h = max(1, int(math.ceil(h * dpr)))
        buf_key = (img_w, img_h, dpr)
        if self._offscreen_img is None or self._offscreen_key != buf_key:
            self._offscreen_img = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
            self._offscreen_img.setDevicePixelRatio(dpr)
            self._offscreen_key = buf_key

        self._offscreen_img.fill(Qt.transparent)

        off = QPainter(self._offscreen_img)
        off.setRenderHint(QPainter.Antialiasing, True)
        off.setRenderHint(QPainter.TextAntialiasing, True)
        off.translate(0.0, -effective_scroll)
        self._doc.drawContents(off, QRectF(0.0, effective_scroll - 2.0, float(w), float(h) + 8.0))
        off.resetTransform()

        off.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        fade_frac = min(0.32, 16.0 / max(1.0, float(h)))
        mask_grad = QLinearGradient(0.0, 0.0, 0.0, float(h))
        mask_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        mask_grad.setColorAt(fade_frac, QColor(0, 0, 0, 255))
        mask_grad.setColorAt(1.0, QColor(0, 0, 0, 255))
        off.fillRect(QRectF(0.0, 0.0, float(w), float(h)), mask_grad)
        off.end()

        painter = QPainter(self)
        painter.drawImage(0, 0, self._offscreen_img)


class IslandFrame(QFrame):
    SHADOW_MARGINS = (18, 12, 18, 22)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rgb = [0.0, 212.0, 255.0]
        self.phase = 0.0
        self.energy = 0.0
        self.corner_radius = 25.0
        self.target_corner_radius = 25.0
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def set_target_corner_radius(self, radius):
        self.target_corner_radius = float(radius)

    def update_visuals(self, rgb, phase, energy=0.0):
        self.rgb = rgb
        self.phase = phase
        self.energy = max(0.0, min(1.0, float(energy)))
        self.corner_radius += (self.target_corner_radius - self.corner_radius) * 0.24
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(self.rect())
        ml, mt, mr, mb = self.SHADOW_MARGINS
        island_rect = rect.adjusted(float(ml), float(mt), -float(mr), -float(mb))
        if island_rect.width() <= 4.0 or island_rect.height() <= 4.0:
            return

        r = _clamp_u8(self.rgb[0])
        g = _clamp_u8(self.rgb[1])
        b = _clamp_u8(self.rgb[2])
        e = self.energy
        radius = min(self.corner_radius, island_rect.height() * 0.5, island_rect.width() * 0.5)

        painter.setPen(Qt.NoPen)
        shadow_layers = (
            (13.0, 10.0, 8),
            (10.0, 8.0, 11),
            (7.5, 6.0, 16),
            (5.0, 4.2, 22),
            (3.0, 2.6, 30),
            (1.5, 1.4, 38),
        )
        for spread, dy, alpha in shadow_layers:
            s_rect = island_rect.adjusted(-spread, -spread * 0.55 + dy, spread, spread * 0.72 + dy)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(s_rect, radius + spread * 0.6, radius + spread * 0.6)

        under_aura = QRadialGradient(
            QPointF(island_rect.center().x(), island_rect.bottom() + 2.0),
            max(80.0, island_rect.width() * 0.38)
        )
        under_aura.setColorAt(0.0, QColor(r, g, b, _clamp_u8(16.0 + e * 24.0)))
        under_aura.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(under_aura)
        painter.drawRoundedRect(island_rect.adjusted(-8.0, 4.0, 8.0, 14.0), radius + 6.0, radius + 6.0)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(island_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        bg_grad = QLinearGradient(island_rect.topLeft(), island_rect.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(20, 22, 30, 244))
        bg_grad.setColorAt(0.45, QColor(12, 13, 19, 248))
        bg_grad.setColorAt(1.0, QColor(8, 9, 14, 252))
        painter.setBrush(bg_grad)
        painter.drawRect(island_rect)

        wave_aura = QRadialGradient(
            QPointF(island_rect.left() + 42.0, island_rect.center().y()),
            56.0 + e * 12.0
        )
        wave_aura.setColorAt(0.0, QColor(r, g, b, _clamp_u8(18.0 + e * 24.0)))
        wave_aura.setColorAt(0.55, QColor(r, g, b, _clamp_u8(5.0 + e * 8.0)))
        wave_aura.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(wave_aura)
        painter.drawRect(island_rect)

        horizon_shift = math.sin(self.phase) * min(38.0, island_rect.width() * 0.14)
        horizon_cx = island_rect.center().x() + horizon_shift
        horizon_bloom = QRadialGradient(
            QPointF(horizon_cx, island_rect.bottom()),
            max(70.0, island_rect.width() * 0.36)
        )
        horizon_bloom.setColorAt(0.0, QColor(r, g, b, _clamp_u8(20.0 + e * 32.0)))
        horizon_bloom.setColorAt(0.5, QColor(r, g, b, _clamp_u8(6.0 + e * 10.0)))
        horizon_bloom.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(horizon_bloom)
        painter.drawRect(island_rect)

        inset_x = max(16.0, radius * 0.8)
        top_shine = QRectF(
            island_rect.left() + inset_x,
            island_rect.top() + 0.6,
            max(0.0, island_rect.width() - inset_x * 2.0),
            1.0
        )
        if top_shine.width() > 8.0:
            t_grad = QLinearGradient(top_shine.topLeft(), top_shine.topRight())
            t_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
            t_grad.setColorAt(0.5, QColor(255, 255, 255, 44))
            t_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(t_grad)
            painter.drawRect(top_shine)

        bottom_line_w = min(island_rect.width() - inset_x * 1.4, max(90.0, island_rect.width() * 0.56))
        bottom_line = QRectF(
            horizon_cx - bottom_line_w * 0.5,
            island_rect.bottom() - 1.5,
            bottom_line_w,
            1.5
        )
        b_grad = QLinearGradient(bottom_line.topLeft(), bottom_line.topRight())
        b_grad.setColorAt(0.0, QColor(r, g, b, 0))
        b_grad.setColorAt(0.28, QColor(r, g, b, _clamp_u8(95.0 + e * 85.0)))
        b_grad.setColorAt(0.5, QColor(235, 248, 255, _clamp_u8(135.0 + e * 95.0)))
        b_grad.setColorAt(0.72, QColor(r, g, b, _clamp_u8(95.0 + e * 85.0)))
        b_grad.setColorAt(1.0, QColor(r, g, b, 0))
        painter.setBrush(b_grad)
        painter.drawRect(bottom_line)

        painter.restore()

        rim_grad = QLinearGradient(island_rect.topLeft(), island_rect.bottomLeft())
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 34))
        rim_grad.setColorAt(0.55, QColor(255, 255, 255, 16))
        rim_grad.setColorAt(1.0, QColor(r, g, b, _clamp_u8(36.0 + e * 38.0)))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(rim_grad, 1.0))
        painter.drawRoundedRect(island_rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


class STTPopup(QWidget):
    ISLAND_MIN_HEIGHT = 50
    ISLAND_PADDING = (16, 8, 22, 8)
    ISLAND_SPACING = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_state = "idle"
        self.can_hide = True
        self.last_text = ""
        self.gradient_phase = 0.0
        self.current_rgb = [0.0, 212.0, 255.0]
        self.target_rgb = [0.0, 212.0, 255.0]

        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        eng_font_path = os.path.join(base_dir, "Data", "fonts", "english.ttf")
        hin_font_path = os.path.join(base_dir, "Data", "fonts", "devangri.ttf")

        self.font_eng = QFont("Segoe UI", 11, QFont.Normal)
        self.font_eng.setPointSizeF(11.0)
        eng_id = QFontDatabase.addApplicationFont(eng_font_path)
        if eng_id != -1:
            fams = QFontDatabase.applicationFontFamilies(eng_id)
            if fams:
                self.font_eng = QFont(fams[0], 11, QFont.Normal)
                self.font_eng.setPointSizeF(11.0)

        self.font_hin = QFont("Nirmala UI", 11, QFont.Normal)
        self.font_hin.setPointSizeF(11.5)
        hin_id = QFontDatabase.addApplicationFont(hin_font_path)
        if hin_id != -1:
            fams = QFontDatabase.applicationFontFamilies(hin_id)
            if fams:
                self.font_hin = QFont(fams[0], 11, QFont.Normal)
                self.font_hin.setPointSizeF(11.5)

        fallback_chain = [self.font_hin.family(), "Nirmala UI",
                          "Segoe UI", "Mangal"]
        try:
            QFont.insertSubstitutions(self.font_eng.family(), fallback_chain)
            QFont.insertSubstitutions("MS Shell Dlg 2", fallback_chain)
            QFont.insertSubstitutions("Sansation", fallback_chain)
        except Exception:
            pass

        self.resize_anim = QPropertyAnimation(self, b"geometry", self)
        self.resize_anim.setEasingCurve(QEasingCurve.OutQuint)
        self.resize_anim.setDuration(230)

        self.show_anim_group = QParallelAnimationGroup(self)
        self.show_geo_anim = None
        self.hide_anim_group = QParallelAnimationGroup(self)

        self.transcribed_timer = QTimer(self)
        self.transcribed_timer.setSingleShot(True)
        self.transcribed_timer.timeout.connect(self.allow_hide)

        self.glow_timer = QTimer(self)
        self.glow_timer.timeout.connect(self.update_glow_effect)

        self.target_geometry = QRect()

        self.initUI()

        self.udpSocket = QUdpSocket(self)
        self.udpSocket.bind(QHostAddress.LocalHost, 5556)
        self.udpSocket.readyRead.connect(self.readPendingDatagrams)
        self.process_status_update({"status": "idle", "text": ""})

    def cleanup(self):
        self.glow_timer.stop()
        self.transcribed_timer.stop()
        self.waveform.pause_when_hidden()
        self.text_widget.pause_when_hidden()
        if self.udpSocket is not None:
            try:
                self.udpSocket.close()
            except Exception:
                pass

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def update_glow_effect(self):
        self.gradient_phase += 0.032
        if self.gradient_phase >= math.pi * 2.0:
            self.gradient_phase -= math.pi * 2.0

        color_map = {
            "listening":     [0.0, 212.0, 255.0],
            "understanding": [168.0, 85.0, 247.0],
            "transcribed":   [52.0, 211.0, 102.0],
            "idle":          [110.0, 110.0, 120.0],
        }
        self.target_rgb = color_map.get(self.current_state, [0.0, 212.0, 255.0])

        for i in range(3):
            self.current_rgb[i] += (self.target_rgb[i] - self.current_rgb[i]) * 0.16

        self.island.update_visuals(
            self.current_rgb,
            self.gradient_phase,
            self.waveform.energy
        )

    def readPendingDatagrams(self):
        while self.udpSocket.hasPendingDatagrams():
            datagram, host, port = self.udpSocket.readDatagram(
                self.udpSocket.pendingDatagramSize())
            try:
                data = json.loads(datagram.decode("utf-8"))
                if isinstance(data, dict):
                    self.process_status_update(data)
            except Exception:
                pass

    def initUI(self):
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
            Qt.Tool | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(1, 1)

        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(0, 0, 0, 0)
        self.outer_layout.setSpacing(0)

        self.island = IslandFrame(self)
        self.island.setObjectName("Island")

        sl, st, sr, sb = IslandFrame.SHADOW_MARGINS
        pl, pt, pr, pb = self.ISLAND_PADDING

        self.layout = QHBoxLayout(self.island)
        self.layout.setContentsMargins(sl + pl, st + pt, sr + pr, sb + pb)
        self.layout.setSpacing(self.ISLAND_SPACING)

        self.waveform = WaveformIndicator(self.island)
        self.waveform.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.text_widget = ScrollingTextWidget(self.island)

        self.set_fast_text_style("Listening...",
                                 "rgba(203, 213, 225, 0.52)", QFont.Normal)

        self.layout.addWidget(self.waveform, 0, Qt.AlignVCenter | Qt.AlignLeft)
        self.layout.addWidget(self.text_widget, 1)

        self.outer_layout.addWidget(self.island)
        self.setWindowOpacity(0.0)
        self.hide()

    def format_text(self, text):
        return " ".join(str(text).strip().split())

    def is_hindi(self, text):
        for char in str(text):
            if "\u0900" <= char <= "\u097F":
                return True
        return False

    def set_fast_text_style(self, text, color, weight):
        hindi = self.is_hindi(text)
        font = QFont(self.font_hin if hindi else self.font_eng)
        font.setWeight(weight)
        self.text_widget.set_text_style(text, color, font, is_hindi=hindi)

    def calculate_target_geometry(self):
        screen = QApplication.primaryScreen().availableGeometry()
        max_island_w = min(600, max(360, int(screen.width() * 0.46)))

        overhead_w = (
            self.waveform.width()
            + self.ISLAND_PADDING[0] + self.ISLAND_PADDING[2]
            + self.ISLAND_SPACING
            + 4
        )
        max_text_w = max(140, max_island_w - overhead_w)
        text_w, visible_h, is_multiline = self.text_widget.measure_for_max_width(max_text_w)

        island_w = max(210, min(text_w + overhead_w, max_island_w))
        if is_multiline:
            island_h = max(68, visible_h + self.ISLAND_PADDING[1] + self.ISLAND_PADDING[3] + 2)
            self.island.set_target_corner_radius(22.0)
        else:
            island_h = self.ISLAND_MIN_HEIGHT
            self.island.set_target_corner_radius(25.0)

        sl, st, sr, sb = IslandFrame.SHADOW_MARGINS
        ideal_width = island_w + sl + sr
        ideal_height = island_h + st + sb

        x = screen.x() + (screen.width() - ideal_width) // 2
        y = screen.bottom() - ideal_height - 34
        return QRect(x, y, ideal_width, ideal_height)

    def smooth_resize(self):
        new_geometry = self.calculate_target_geometry()
        if self.target_geometry != new_geometry:
            self.target_geometry = new_geometry
            if self.show_anim_group.state() == QPropertyAnimation.Running:
                if self.show_geo_anim is not None:
                    self.show_geo_anim.setEndValue(new_geometry)
                return
            if self.isVisible() and self.windowOpacity() > 0.4:
                if self.resize_anim.state() == QPropertyAnimation.Running:
                    self.resize_anim.stop()
                self.resize_anim.setStartValue(self.geometry())
                self.resize_anim.setEndValue(new_geometry)
                self.resize_anim.start()
            else:
                self.setGeometry(new_geometry)

    def show_panel(self):
        if self.hide_anim_group.state() == QPropertyAnimation.Running:
            self.hide_anim_group.stop()
        if not self.glow_timer.isActive():
            self.glow_timer.start(36)

        self.smooth_resize()

        if not self.isVisible() or self.windowOpacity() < 1.0:
            if self.show_anim_group.state() == QPropertyAnimation.Running:
                return

            start_geo = QRect(
                self.target_geometry.x(),
                self.target_geometry.y() + 20,
                self.target_geometry.width(),
                self.target_geometry.height()
            )
            self.setGeometry(start_geo)
            self.show()
            self.raise_()
            self.show_anim_group.clear()

            fade_in = QPropertyAnimation(self, b"windowOpacity")
            fade_in.setDuration(230)
            fade_in.setStartValue(self.windowOpacity())
            fade_in.setEndValue(1.0)
            fade_in.setEasingCurve(QEasingCurve.OutCubic)

            slide_up = QPropertyAnimation(self, b"geometry")
            slide_up.setDuration(300)
            slide_up.setStartValue(start_geo)
            slide_up.setEndValue(self.target_geometry)
            slide_up.setEasingCurve(QEasingCurve.OutQuint)
            self.show_geo_anim = slide_up

            self.show_anim_group.addAnimation(fade_in)
            self.show_anim_group.addAnimation(slide_up)
            self.show_anim_group.start()

    def hide_panel(self):
        if not self.isVisible():
            self.glow_timer.stop()
            self.waveform.pause_when_hidden()
            self.text_widget.pause_when_hidden()
            return
        if self.show_anim_group.state() == QPropertyAnimation.Running:
            self.show_anim_group.stop()
        if self.resize_anim.state() == QPropertyAnimation.Running:
            self.resize_anim.stop()
        self.hide_anim_group.clear()

        cur = self.geometry()
        end_geo = QRect(cur.x(), cur.y() + 16, cur.width(), cur.height())

        fade_out = QPropertyAnimation(self, b"windowOpacity")
        fade_out.setDuration(190)
        fade_out.setStartValue(self.windowOpacity())
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.InOutQuad)

        slide_down = QPropertyAnimation(self, b"geometry")
        slide_down.setDuration(240)
        slide_down.setStartValue(cur)
        slide_down.setEndValue(end_geo)
        slide_down.setEasingCurve(QEasingCurve.InCubic)

        self.hide_anim_group.addAnimation(fade_out)
        self.hide_anim_group.addAnimation(slide_down)
        try:
            self.hide_anim_group.finished.disconnect(self.hide_panel_finished)
        except TypeError:
            pass
        self.hide_anim_group.finished.connect(self.hide_panel_finished)
        self.hide_anim_group.start()

    def hide_panel_finished(self):
        if self.windowOpacity() <= 0.05:
            self.hide()
            self.glow_timer.stop()
            self.waveform.pause_when_hidden()
            self.text_widget.pause_when_hidden()

    def allow_hide(self):
        self.can_hide = True
        self.process_status_update({"status": self.current_state,
                                    "text": self.last_text})

    def process_status_update(self, data):
        self.current_state = data.get("status", "idle")
        raw_text = data.get("text", "")

        if self.current_state == "exit":
            self.cleanup()
            QApplication.quit()
            return

        if self.current_state == "idle":
            self.waveform.stop_animation("idle")
            if not self.can_hide:
                return
            self.hide_panel()
            self.last_text = ""
            return

        if self.current_state == "listening":
            self.transcribed_timer.stop()
            self.waveform.start_animation("listening")
            if not str(raw_text).strip():
                self.set_fast_text_style("Listening...",
                                         "rgba(203, 213, 225, 0.52)",
                                         QFont.Normal)
            else:
                display_text = self.format_text(raw_text) or self.format_text(self.last_text)
                if (not self.is_hindi(display_text)
                        and display_text
                        and not display_text.startswith("...")):
                    display_text = display_text[0].upper() + display_text[1:]
                self.last_text = raw_text
                self.set_fast_text_style(display_text,
                                         "rgba(241, 245, 249, 0.94)",
                                         QFont.Normal)

        elif self.current_state == "understanding":
            self.transcribed_timer.stop()
            self.waveform.start_animation("understanding")
            display_text = self.format_text(raw_text) or self.format_text(self.last_text)
            if not display_text:
                display_text = "Understanding..."
            elif (not self.is_hindi(display_text)
                    and not display_text.startswith("...")):
                display_text = display_text[0].upper() + display_text[1:]
            self.last_text = raw_text
            self.set_fast_text_style(display_text,
                                     "rgba(241, 245, 249, 0.94)",
                                     QFont.Normal)

        elif self.current_state == "transcribed":
            self.can_hide = False
            self.transcribed_timer.start(2200)
            self.waveform.stop_animation("transcribed")

            display_text = self.format_text(raw_text) or self.format_text(self.last_text)
            if (display_text
                    and not self.is_hindi(display_text)
                    and not display_text.startswith("...")):
                display_text = display_text[0].upper() + display_text[1:]
            self.set_fast_text_style(display_text, "#F8FAFC", QFont.Medium)

        self.show_panel()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    panel = STTPopup()
    app.aboutToQuit.connect(panel.cleanup)
    sys.exit(app.exec_())