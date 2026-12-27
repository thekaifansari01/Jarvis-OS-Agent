import asyncio
import inspect
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import deque

try:
    import numpy as np
except Exception:
    np = None

try:
    from scipy.signal import butter, lfilter, lfilter_zi
except Exception:
    butter = None
    lfilter = None
    lfilter_zi = None

try:
    import onnxruntime as ort
except Exception:
    ort = None

try:
    import websockets
except Exception:
    websockets = None

from core.logger.logger import logger
from core.brain.config import (
    DEEPGRAM_API_KEY,
    DEEPGRAM_MODEL,
    DEEPGRAM_LANGUAGE,
    DEEPGRAM_LANGUAGE_HINTS,
    DEEPGRAM_ENDPOINTING_MS,
    DEEPGRAM_KEYTERMS_ENABLED,
    DEEPGRAM_CONNECT_TIMEOUT,
    DEEPGRAM_FINALIZE_TIMEOUT,
    STT_SAMPLE_RATE,
    STT_FRAME_SAMPLES,
    STT_VAD_START_THRESHOLD,
    STT_VAD_END_THRESHOLD,
    STT_VAD_FOLLOWUP_THRESHOLD,
    STT_VAD_WAKE_THRESHOLD,
    STT_VAD_HANGOVER_MS,
    STT_SILENCE_SHORT_S,
    STT_SILENCE_MEDIUM_S,
    STT_SILENCE_LONG_S,
    STT_SILENCE_DG_ACCEL_S,
    STT_HIGHPASS_HZ,
    STT_NORMALIZE_DEVANAGARI,
    USER_NAME,
)

SILERO_VAD_MODEL_PATH = os.path.join("Data", "model", "vad", "silero_vad.onnx")
SILERO_VAD_URLS = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx",
    "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx",
)

DEEPGRAM_WS_URL = "wss://api.deepgram.com/v1/listen"

_CMD_PUNCT_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥؟،]+")
_LEAD_PUNCT_RE = re.compile(r"^[.,!?;:\"'`~()\[\]{}\-—–।॥؟،]+")
_TRAIL_PUNCT_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥؟،]+$")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_GURMUKHI_GUJ_RE = re.compile(r"[\u0A00-\u0AFF]")
_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
_INDIC_OR_URDU_RE = re.compile(r"[\u0600-\u06FF\u0900-\u097F\u0A00-\u0AFF]")
_WIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9.+#-]{1,22}")

_WINDOW_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "new", "tab", "page", "home",
    "window", "untitled", "document", "file", "folder", "app", "application",
    "desktop", "taskbar", "program", "manager", "search", "results",
    "profile", "personal", "default", "main", "index", "http", "https",
    "www", "com", "org", "net", "exe", "microsoft", "windows",
})

_GENERIC_USER_NAMES = frozenset({"", "sir", "user", "boss", "admin", "guest", "owner"})


def _normalize_lang_code(raw_code: str) -> str:
    clean = str(raw_code or "").strip().lower()
    if not clean:
        return ""
    if "-" in clean:
        clean = clean.split("-", 1)[0]
    if "_" in clean:
        clean = clean.split("_", 1)[0]
    return clean


def _download_silero_vad_model(dst_path: str) -> bool:
    parent = os.path.dirname(dst_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{dst_path}.tmp"
    for url in SILERO_VAD_URLS:
        try:
            logger.info(f"Downloading Silero VAD ONNX model from {url} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-STT/3.0"})
            with urllib.request.urlopen(req, timeout=20) as resp, open(tmp_path, "wb") as out_f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 200_000:
                os.replace(tmp_path, dst_path)
                logger.info(f"Silero VAD ONNX model ready at: {dst_path}")
                return True
        except Exception as e:
            logger.warning(f"Silero VAD download attempt failed ({url}): {e}")
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
    return False


def get_active_window_keyterms(max_terms: int = 5) -> list:
    try:
        import pygetwindow as gw
        win = gw.getActiveWindow()
        title = str(getattr(win, "title", "") or "").strip()
        if not title:
            return []
        terms = []
        seen = set()
        for tok in _WIN_TOKEN_RE.findall(title):
            low = tok.lower().strip(".-")
            if len(low) < 3 or low in _WINDOW_STOPWORDS or low in seen:
                continue
            seen.add(low)
            terms.append(tok.strip(".-"))
            if len(terms) >= max_terms:
                break
        return terms
    except Exception:
        return []


class AudioFrontend:
    def __init__(self, sample_rate: int = STT_SAMPLE_RATE, highpass_hz: float = STT_HIGHPASS_HZ):
        self.sample_rate = int(sample_rate)
        self.highpass_hz = float(highpass_hz)
        self._lock = threading.Lock()
        self._use_scipy = bool(np is not None and butter is not None and lfilter is not None and lfilter_zi is not None)
        self._b = None
        self._a = None
        self._zi_template = None
        self._zi = None
        self._zi_initialized = False
        self._prev_x = 0.0
        self._prev_y = 0.0
        self._hp_alpha = math.exp(-2.0 * math.pi * self.highpass_hz / float(self.sample_rate))

        if self._use_scipy:
            nyq = self.sample_rate * 0.5
            norm_cut = max(0.001, min(0.45, self.highpass_hz / nyq))
            self._b, self._a = butter(2, norm_cut, btype="highpass")
            self._zi_template = lfilter_zi(self._b, self._a)
            self._zi = self._zi_template.copy()

    def reset(self):
        with self._lock:
            self._zi_initialized = False
            if self._zi_template is not None:
                self._zi = self._zi_template.copy()
            self._prev_x = 0.0
            self._prev_y = 0.0

    @staticmethod
    def compute_rms(pcm_bytes: bytes) -> float:
        if not pcm_bytes:
            return 0.0
        n_bytes = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if n_bytes <= 0:
            return 0.0
        if np is not None:
            samples = np.frombuffer(pcm_bytes[:n_bytes], dtype=np.int16).astype(np.float32)
            if samples.size == 0:
                return 0.0
            centered = samples - float(np.mean(samples))
            return float(np.sqrt(np.mean(centered * centered)))
        import array
        import operator
        arr = array.array("h")
        arr.frombytes(pcm_bytes[:n_bytes])
        if not arr:
            return 0.0
        return math.sqrt(sum(map(operator.mul, arr, arr)) / float(len(arr)))

    def process_pcm(self, pcm_bytes: bytes) -> tuple:
        if not pcm_bytes:
            return pcm_bytes, 0.0
        n_bytes = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if n_bytes <= 0:
            return pcm_bytes, 0.0
        raw_slice = pcm_bytes[:n_bytes]

        if np is None:
            return raw_slice, self.compute_rms(raw_slice)

        samples = np.frombuffer(raw_slice, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return raw_slice, 0.0

        with self._lock:
            if self._use_scipy:
                if not self._zi_initialized:
                    self._zi = self._zi_template * float(samples[0])
                    self._zi_initialized = True
                filtered, self._zi = lfilter(self._b, self._a, samples, zi=self._zi)
            else:
                alpha = self._hp_alpha
                prev_x = self._prev_x
                prev_y = self._prev_y
                out = np.empty_like(samples)
                for i in range(samples.size):
                    x = float(samples[i])
                    y = alpha * (prev_y + x - prev_x)
                    prev_x = x
                    prev_y = y
                    out[i] = y
                self._prev_x = prev_x
                self._prev_y = prev_y
                filtered = out

        rms = float(np.sqrt(np.mean(filtered * filtered)))
        clean_pcm = np.clip(np.rint(filtered), -32768.0, 32767.0).astype(np.int16).tobytes()
        return clean_pcm, rms


class SileroVadOnnx:
    FRAME_SAMPLES = STT_FRAME_SAMPLES
    CONTEXT_SAMPLES = 64

    def __init__(self, sample_rate: int = STT_SAMPLE_RATE, model_path: str = SILERO_VAD_MODEL_PATH):
        self.sample_rate = int(sample_rate)
        self.model_path = model_path
        self.available = False
        self._lock = threading.Lock()
        self._session = None
        self._is_v5 = True
        self._state = None
        self._h = None
        self._c = None
        self._context = None
        self._sample_buf = None
        self._last_prob = 0.0
        self._init_session()

    def _init_session(self):
        if ort is None or np is None:
            logger.warning("Silero VAD disabled: onnxruntime or numpy not available.")
            return

        if not os.path.exists(self.model_path):
            if not _download_silero_vad_model(self.model_path):
                logger.warning("Silero VAD model unavailable; falling back to WebRTC VAD.")
                return

        try:
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            opts.log_severity_level = 3
            session = ort.InferenceSession(
                self.model_path,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            input_names = {inp.name for inp in session.get_inputs()}
            self._session = session
            self._is_v5 = "state" in input_names
            self.reset()
            self.available = True
            ver = "v5" if self._is_v5 else "v4"
            logger.info(f"Silero VAD ONNX initialized ({ver}, {self.sample_rate}Hz, {self.FRAME_SAMPLES} samples).")
        except Exception as e:
            logger.warning(f"Silero VAD ONNX init failed: {e}")
            self._session = None
            self.available = False

    def reset(self):
        if np is None:
            return
        with self._lock:
            self._sample_buf = np.zeros(0, dtype=np.float32)
            self._last_prob = 0.0
            if self._is_v5:
                self._state = np.zeros((2, 1, 128), dtype=np.float32)
                self._context = np.zeros((1, self.CONTEXT_SAMPLES), dtype=np.float32)
            else:
                self._h = np.zeros((2, 1, 64), dtype=np.float32)
                self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def _infer_frame(self, frame_512) -> float:
        x = frame_512.reshape(1, self.FRAME_SAMPLES)
        sr = np.array(self.sample_rate, dtype=np.int64)
        if self._is_v5:
            x_ctx = np.concatenate((self._context, x), axis=1)
            out, new_state = self._session.run(
                None,
                {"input": x_ctx, "state": self._state, "sr": sr},
            )
            self._state = new_state
            self._context = x_ctx[:, -self.CONTEXT_SAMPLES:]
            return float(out[0][0])
        out, hn, cn = self._session.run(
            None,
            {"input": x, "h": self._h, "c": self._c, "sr": sr},
        )
        self._h = hn
        self._c = cn
        return float(out[0][0])

    def process_pcm(self, pcm_bytes: bytes) -> float:
        if not self.available or not pcm_bytes:
            return 0.0
        try:
            n_bytes = len(pcm_bytes) - (len(pcm_bytes) % 2)
            if n_bytes <= 0:
                return self._last_prob
            samples = np.frombuffer(pcm_bytes[:n_bytes], dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
            with self._lock:
                if self._sample_buf.size == 0 and samples.size == self.FRAME_SAMPLES:
                    prob = self._infer_frame(samples)
                    self._last_prob = prob
                    return prob
                self._sample_buf = np.concatenate((self._sample_buf, samples))
                if self._sample_buf.size < self.FRAME_SAMPLES:
                    return self._last_prob
                max_prob = 0.0
                while self._sample_buf.size >= self.FRAME_SAMPLES:
                    frame = self._sample_buf[:self.FRAME_SAMPLES]
                    self._sample_buf = self._sample_buf[self.FRAME_SAMPLES:]
                    p = self._infer_frame(frame)
                    if p > max_prob:
                        max_prob = p
                self._last_prob = max_prob
                return max_prob
        except Exception:
            return self._last_prob


class AmbientNoiseTracker:
    def __init__(self, window_size: int = 90, initial_floor: float = 80.0):
        self._lock = threading.Lock()
        self._window = deque(maxlen=window_size)
        self._floor = float(initial_floor)

    def reset(self, initial_floor: float = 80.0):
        with self._lock:
            self._window.clear()
            self._floor = float(initial_floor)

    def update(self, rms: float) -> float:
        val = max(18.0, float(rms))
        with self._lock:
            self._window.append(val)
            if len(self._window) >= 8:
                sorted_vals = sorted(self._window)
                idx = max(0, int(len(sorted_vals) * 0.25))
                p25 = sorted_vals[idx]
                self._floor = 0.90 * self._floor + 0.10 * p25
            else:
                self._floor = min(self._floor, val) if val < self._floor else (0.92 * self._floor + 0.08 * val)
            self._floor = max(20.0, min(2400.0, self._floor))
            return self._floor

    @property
    def floor(self) -> float:
        with self._lock:
            return self._floor


class SileroVadController:
    def __init__(
        self,
        silero: SileroVadOnnx,
        ambient_tracker: AmbientNoiseTracker,
        sample_rate: int = STT_SAMPLE_RATE,
        frame_samples: int = STT_FRAME_SAMPLES,
    ):
        self.silero = silero
        self.ambient = ambient_tracker
        self.sample_rate = int(sample_rate)
        self.frame_samples = int(frame_samples)
        self.frame_ms = (self.frame_samples / float(self.sample_rate)) * 1000.0
        self.start_threshold = float(STT_VAD_START_THRESHOLD)
        self.end_threshold = float(STT_VAD_END_THRESHOLD)
        self.followup_threshold = float(STT_VAD_FOLLOWUP_THRESHOLD)
        self.wake_threshold = float(STT_VAD_WAKE_THRESHOLD)
        self.hangover_frames = max(3, int(round(STT_VAD_HANGOVER_MS / self.frame_ms)))

        self._lock = threading.RLock()
        self._idle_history = deque(maxlen=45)
        self._in_speech = False
        self._has_spoken = False
        self._start_streak = 0
        self._hangover_left = 0
        self._voiced_frames = 0
        self._first_speech_ts = 0.0
        self._last_speech_ts = 0.0

    def reset_idle(self):
        with self._lock:
            self._idle_history.clear()

    def reset_utterance(self, already_speaking: bool = False, now: float = 0.0):
        ts = now if now > 0.0 else time.monotonic()
        with self._lock:
            self._in_speech = bool(already_speaking)
            self._has_spoken = bool(already_speaking)
            self._start_streak = 2 if already_speaking else 0
            self._hangover_left = self.hangover_frames if already_speaking else 0
            self._voiced_frames = 4 if already_speaking else 0
            self._first_speech_ts = ts if already_speaking else 0.0
            self._last_speech_ts = ts if already_speaking else 0.0

    def score_frame(self, clean_pcm: bytes, fallback_vad=None) -> float:
        if self.silero.available:
            return self.silero.process_pcm(clean_pcm)
        if fallback_vad is not None:
            try:
                frame_30ms = clean_pcm[:960]
                if len(frame_30ms) == 960 and fallback_vad.is_speech(frame_30ms, self.sample_rate):
                    return 0.75
            except Exception:
                pass
        return 0.0

    def observe_idle(self, prob: float, rms: float, now: float = 0.0):
        ts = now if now > 0.0 else time.monotonic()
        if prob < 0.20:
            self.ambient.update(rms)
        with self._lock:
            self._idle_history.append((ts, float(prob), float(rms)))

    def is_followup_speech(self, prob: float, rms: float) -> bool:
        floor = self.ambient.floor
        min_rms = max(55.0, min(floor * 1.12, floor + 140.0))
        return (prob >= self.followup_threshold) and (rms >= min_rms)

    def verify_wake_window(self, window_ms: float = 850.0, min_frames: int = 2) -> bool:
        now = time.monotonic()
        cutoff = now - (window_ms / 1000.0)
        with self._lock:
            recent = [item for item in self._idle_history if item[0] >= cutoff]
        if not recent:
            return True
        if not self.silero.available:
            peak_rms = max(item[2] for item in recent)
            return peak_rms >= max(75.0, self.ambient.floor * 1.05)

        voiced = [item for item in recent if item[1] >= self.wake_threshold and item[2] >= 35.0]
        if len(voiced) >= min_frames:
            return True
        peak_prob = max(item[1] for item in recent)
        peak_rms = max(item[2] for item in recent)
        return peak_prob >= max(0.56, self.wake_threshold + 0.14) and peak_rms >= 40.0

    def update_capture(self, prob: float, rms: float, now: float = 0.0) -> dict:
        ts = now if now > 0.0 else time.monotonic()
        if prob < 0.20:
            self.ambient.update(rms)

        has_signal = rms >= 32.0
        with self._lock:
            if not self._in_speech:
                if has_signal and prob >= self.start_threshold:
                    self._start_streak += 1
                    if self._start_streak >= 2:
                        self._in_speech = True
                        self._hangover_left = self.hangover_frames
                        if not self._has_spoken:
                            self._has_spoken = True
                            self._first_speech_ts = ts
                        self._last_speech_ts = ts
                        self._voiced_frames += self._start_streak
                else:
                    self._start_streak = 0
            else:
                if has_signal and prob >= self.end_threshold:
                    self._hangover_left = self.hangover_frames
                    self._last_speech_ts = ts
                    self._voiced_frames += 1
                elif self._hangover_left > 0:
                    self._hangover_left -= 1
                else:
                    self._in_speech = False
                    self._start_streak = 0

            voiced_s = self._voiced_frames * (self.frame_samples / float(self.sample_rate))
            silence_s = max(0.0, ts - self._last_speech_ts) if self._has_spoken else 0.0
            return {
                "prob": prob,
                "in_speech": self._in_speech,
                "has_spoken": self._has_spoken,
                "voiced_frames": self._voiced_frames,
                "voiced_s": voiced_s,
                "silence_s": silence_s,
                "first_speech_ts": self._first_speech_ts,
                "last_speech_ts": self._last_speech_ts,
            }

    def get_silence_timeout(self, voiced_s: float, dg_speech_final: bool = False, has_transcript: bool = False) -> float:
        if voiced_s < 1.6:
            base = STT_SILENCE_SHORT_S
        elif voiced_s < 4.0:
            base = STT_SILENCE_MEDIUM_S
        else:
            base = STT_SILENCE_LONG_S
        if dg_speech_final and has_transcript and voiced_s >= 0.22:
            return min(base, STT_SILENCE_DG_ACCEL_S)
        return base


class HinglishNormalizer:
    DEVANAGARI_TECH_MAP = {
        "जार्विस": "Jarvis",
        "जर्विस": "Jarvis",
        "क्रोम": "Chrome",
        "ब्रेव": "Brave",
        "नोटपैड": "Notepad",
        "यूट्यूब": "YouTube",
        "युटुब": "YouTube",
        "व्हाट्सएप": "WhatsApp",
        "व्हाट्सऐप": "WhatsApp",
        "वाट्सएप": "WhatsApp",
        "टेलीग्राम": "Telegram",
        "जीमेल": "Gmail",
        "गूगल": "Google",
        "गिटहब": "GitHub",
        "वीएसकोड": "VSCode",
        "स्पॉटिफाई": "Spotify",
        "स्पोटिफाई": "Spotify",
        "सेटिंग्स": "settings",
        "सेटिंग": "settings",
        "कैलेंडर": "calendar",
        "पायथन": "Python",
        "टरमक्स": "Termux",
        "टर्मिनल": "terminal",
        "जेमिनी": "Gemini",
        "डेस्कटॉप": "desktop",
        "डॉक्यूमेंट्स": "documents",
        "डाउनलोड्स": "downloads",
        "स्क्रीनशॉट": "screenshot",
        "ब्राइटनेस": "brightness",
        "वॉल्यूम": "volume",
        "ब्लूटूथ": "bluetooth",
        "वाईफाई": "wifi",
        "वाई-फाई": "wifi",
        "कंप्यूटर": "computer",
        "लैपटॉप": "laptop",
        "मोबाइल": "mobile",
        "फोन": "phone",
        "फ़ोन": "phone",
        "सॉफ्टवेयर": "software",
        "हार्डवेयर": "hardware",
        "इंटरनेट": "internet",
        "वेबसाइट": "website",
        "म्यूजिक": "music",
        "वीडियो": "video",
        "ऑडियो": "audio",
        "ईमेल": "email",
        "मेल": "mail",
        "मैसेज": "message",
        "नोटिफिकेशन": "notification",
        "बैटरी": "battery",
        "कैमरा": "camera",
        "अलार्म": "alarm",
        "टाइमर": "timer",
        "वेदर": "weather",
        "न्यूज़": "news",
        "न्यूज": "news",
        "टैब": "tab",
        "विंडो": "window",
        "फोल्डर": "folder",
        "फाइल": "file",
        "फ़ाइल": "file",
        "स्क्रॉल": "scroll",
        "क्लिक": "click",
        "सर्च": "search",
        "डार्क": "dark",
        "लाइट": "light",
        "मोड": "mode",
        "म्यूट": "mute",
        "अनम्यूट": "unmute",
        "पॉज": "pause",
        "प्ले": "play",
        "ओपन": "open",
        "क्लोज": "close",
        "क्लोज़": "close",
        "स्टॉप": "stop",
        "एग्जिट": "exit",
        "क्विट": "quit",
        "लॉक": "lock",
        "स्लीप": "sleep",
        "रीस्टार्ट": "restart",
        "शटडाउन": "shutdown",
        "रिफ्रेश": "refresh",
        "रीलोड": "reload",
        "कॉपी": "copy",
        "पेस्ट": "paste",
        "सेव": "save",
        "डिलीट": "delete",
        "अपडेट": "update",
        "इंस्टॉल": "install",
        "डाउनलोड": "download",
        "लाइव": "live",
        "विज़न": "vision",
        "विजन": "vision",
        "वीजन": "vision",
        "ओन": "on",
        "ऑन": "on",
        "ऑफ": "off",
        "ऑफ़": "off",
        "स्क्रीन": "screen",
        "टाइप": "type",
        "पेज": "page",
        "रेपो": "repo",
        "अनस्टार": "unstar",
        "अनिष्टार": "unstar",
        "अनिस्टार": "unstar",
        "स्टार": "star",
        "बटन": "button",
        "लिंक": "link",
        "बॉक्स": "box",
        "बार": "bar",
        "एरर": "error",
        "बग": "bug",
        "कोड": "code",
        "डिज़ाइन": "design",
        "डिजाइन": "design",
        "लेआउट": "layout",
        "चार्ट": "chart",
        "ग्राफ": "graph",
        "इमेज": "image",
        "फोटो": "photo",
        "ब्राउज़र": "browser",
        "ब्राउजर": "browser",
        "न्यू": "new",
        "नेक्स्ट": "next",
        "प्रीवियस": "previous",
        "बैक": "back",
        "फिक्स": "fix",
        "एडिट": "edit",
        "चेक": "check",
        "सेंड": "send",
        "कॉल": "call",
        "टाइम": "time",
        "डेट": "date",
        "प्रोजेक्ट": "project",
        "सॉन्ग": "song",
        "जोक": "joke",
        "यह": "ye",
        "ये": "ye",
        "वह": "wo",
        "वो": "wo",
        "में": "mein",
        "मैं": "main",
        "नहीं": "nahi",
        "नही": "nahi",
        "क्यों": "kyun",
        "कहाँ": "kahan",
        "कहां": "kahan",
        "हैं": "hain",
        "हूँ": "hoon",
        "हूं": "hoon",
        "हाँ": "haan",
        "हां": "haan",
        "ज्यादा": "zyada",
        "ज़्यादा": "zyada",
        "अच्छा": "achha",
        "ठीक": "theek",
        "नीचे": "neeche",
        "पीछे": "peeche",
        "यहाँ": "yahan",
        "यहां": "yahan",
        "वहाँ": "wahan",
        "वहां": "wahan",
        "आवाज़": "awaaz",
        "आवाज": "awaaz",
        "ज़रूर": "zaroor",
        "जरूर": "zaroor",
        "छोड़": "chhod",
        "छोड़ो": "chhodo",
        "कुछ": "kuch",
        "एक": "ek",
        "तीन": "teen",
        "चार": "chaar",
        "पाँच": "paanch",
        "पांच": "paanch",
        "बीस": "bees",
        "तीस": "tees",
        "साठ": "saath",
        "सौ": "sau",
    }

    URDU_COMMON_MAP = {
        "جاروس": "Jarvis",
        "جاروِس": "Jarvis",
        "کیا": "kya",
        "ہے": "hai",
        "ہیں": "hain",
        "ہوں": "hoon",
        "نہیں": "nahi",
        "اور": "aur",
        "میں": "mein",
        "کر": "kar",
        "کرو": "karo",
        "کرنا": "karna",
        "کردو": "kardo",
        "کھول": "khol",
        "کھولو": "kholo",
        "بند": "band",
        "چالو": "chalu",
        "بھائی": "bhai",
        "یار": "yaar",
        "ٹھیک": "theek",
        "ہاں": "haan",
        "اچھا": "achha",
        "بہت": "bahut",
        "کچھ": "kuch",
        "سب": "sab",
        "ابھی": "abhi",
        "آج": "aaj",
        "کل": "kal",
        "میرا": "mera",
        "میری": "meri",
        "میرے": "mere",
        "نام": "naam",
        "کام": "kaam",
        "دیکھو": "dekho",
        "دکھاؤ": "dikhao",
        "بتاؤ": "batao",
        "سمجھاؤ": "samjhao",
        "سنو": "suno",
        "رکو": "ruko",
        "چلو": "chalo",
        "پھر": "phir",
        "سے": "se",
        "کو": "ko",
        "کا": "ka",
        "کی": "ki",
        "کے": "ke",
        "پر": "par",
        "تو": "to",
        "بھی": "bhi",
        "ہی": "hi",
        "یہ": "ye",
        "وہ": "wo",
        "اس": "is",
        "ہم": "hum",
        "تم": "tum",
        "آپ": "aap",
        "کب": "kab",
        "کیسے": "kaise",
        "کہاں": "kahan",
        "کیوں": "kyun",
        "کون": "kaun",
        "لیکن": "lekin",
        "مگر": "magar",
        "بس": "bas",
        "بھیجو": "bhejo",
        "لکھو": "likho",
        "پڑھو": "padho",
    }

    _URDU_ASPIRATED = {
        "ب": "bh", "پ": "ph", "ت": "th", "ٹ": "th", "ج": "jh",
        "چ": "chh", "د": "dh", "ڈ": "dh", "ر": "rh", "ڑ": "rh",
        "ک": "kh", "گ": "gh", "ل": "lh", "م": "mh", "ن": "nh",
    }

    _URDU_CHARS = {
        "ا": "a", "آ": "aa", "أ": "a", "إ": "i", "ب": "b", "پ": "p",
        "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "ch", "ح": "h",
        "خ": "kh", "د": "d", "ڈ": "d", "ذ": "z", "ر": "r", "ڑ": "r",
        "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "z",
        "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q",
        "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ں": "n",
        "و": "o", "ہ": "h", "ھ": "h", "ۂ": "h", "ۃ": "t", "ء": "",
        "ی": "i", "ے": "e", "ئ": "i", "ي": "i",
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        "؟": "?", "،": ",", "۔": ".",
    }

    _VOWELS = {
        "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
        "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
        "ऑ": "o", "ऍ": "e", "ऎ": "e", "ऒ": "o",
    }

    _MATRAS = {
        "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "oo",
        "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
        "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o",
    }

    _CONSONANTS = {
        "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
        "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
        "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
        "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
        "श": "sh", "ष": "sh", "स": "s", "ह": "h",
        "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z",
        "ड़": "r", "ढ़": "rh", "फ़": "f", "य़": "y", "ऩ": "n", "ऱ": "r",
    }

    _NUKTA_PAIRS = {
        "क": "k", "ख": "kh", "ग": "g", "ज": "z",
        "ड": "r", "ढ": "rh", "फ": "f", "य": "y", "न": "n", "र": "r",
    }

    _LABIALS = frozenset({"प", "फ", "ब", "भ", "म"})

    _DIGITS = {
        "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
        "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
    }

    PHRASE_PHONETIC_REPAIRS = (
        (re.compile(r"\bown\s+(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\b", re.IGNORECASE), r"on \1"),
        (re.compile(r"\b(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\s+own\b", re.IGNORECASE), r"\1 on"),
        (re.compile(r"\b(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\s+of\b", re.IGNORECASE), r"\1 off"),
        (re.compile(r"\b(turn|switch|shut|power)\s+of\b", re.IGNORECASE), r"\1 off"),
    )

    _INDIC_ROMAN_ALIASES = {
        "laiv": "live",
        "laaiv": "live",
        "vijan": "vision",
        "vizan": "vision",
        "veejan": "vision",
        "aaph": "off",
        "aaf": "off",
        "oph": "off",
        "aan": "on",
        "notpyad": "Notepad",
        "notpaid": "Notepad",
        "notped": "Notepad",
        "dro": "draw",
        "dra": "draw",
        "draa": "draw",
        "rektangal": "rectangle",
        "rektaangal": "rectangle",
        "rektangil": "rectangle",
        "rektengal": "rectangle",
        "serch": "search",
        "sarch": "search",
        "baar": "bar",
        "sarkal": "circle",
        "sarkil": "circle",
        "airo": "arrow",
        "ero": "arrow",
        "hailait": "highlight",
        "haailait": "highlight",
        "spotlait": "spotlight",
        "skrin": "screen",
        "skreen": "screen",
        "klos": "close",
        "kloz": "close",
        "batan": "button",
        "batn": "button",
        "brev": "Brave",
        "krom": "Chrome",
        "dayagram": "diagram",
        "daigram": "diagram",
        "flochart": "flowchart",
        "ejent": "agent",
        "ejentik": "agentic",
        "seiv": "save",
        "sev": "save",
        "desktap": "desktop",
        "taimar": "timer",
        "cheklist": "checklist",
        "skorbord": "scoreboard",
        "vidget": "widget",
        "vijet": "widget",
        "ovarlei": "overlay",
        "ovarle": "overlay",
        "kliyar": "clear",
        "klier": "clear",
    }

    DIRECT_PHONETIC_ALIASES = {
        "jarviz": "Jarvis",
        "jarves": "Jarvis",
        "jaarvis": "Jarvis",
        "watsapp": "WhatsApp",
        "whatsap": "WhatsApp",
        "githab": "GitHub",
        "termax": "Termux",
    }

    WORLD_LEFT_CONTEXT = {
        "hello", "whole", "real", "wide", "modern", "virtual", "digital",
        "entire", "outside", "around", "across", "save", "change", "rule",
        "open", "new", "old", "third", "first", "free", "material", "natural",
        "physical", "under", "dream", "fantasy", "future", "ancient", "best",
        "biggest", "largest", "fastest", "richest", "most",
    }

    WORLD_RIGHT_CONTEXT = {
        "cup", "war", "map", "record", "records", "wide", "bank", "health",
        "trade", "series", "tour", "champion", "championship", "peace",
        "population", "history", "economy", "news", "leader", "leaders",
        "order", "view", "famous", "class", "largest", "biggest", "best",
        "worst", "ending",
    }

    WORD_LEFT_CONTEXT = {
        "microsoft", "ms", "wake", "key", "pass", "code", "single", "every",
        "last", "one", "english", "hindi", "root", "buzz", "cross", "sight",
        "spoken", "written", "exact", "right", "wrong", "bad", "good", "swear",
        "curse", "magic", "secret", "another", "other", "each", "vocabulary",
    }

    WORD_RIGHT_CONTEXT = {
        "file", "files", "document", "documents", "doc", "docs", "docx",
        "count", "meaning", "meanings", "definition", "processor", "processing",
        "pad", "press", "wordpress", "list", "play", "search", "limit",
        "length", "boundary", "embeddings", "embedding", "vector", "token",
        "tokens", "level", "choice", "game", "puzzle", "format", "app",
    }

    @staticmethod
    def _edit_distance(s1: str, s2: str) -> int:
        if s1 == s2:
            return 0
        if len(s1) < len(s2):
            s1, s2 = s2, s1
        if not s2:
            return len(s1)
        prev_row = list(range(len(s2) + 1))
        for i, c1 in enumerate(s1):
            curr_row = [i + 1]
            for j, c2 in enumerate(s2):
                curr_row.append(min(
                    prev_row[j + 1] + 1,
                    curr_row[j] + 1,
                    prev_row[j] + (c1 != c2),
                ))
            prev_row = curr_row
        return prev_row[-1]

    @staticmethod
    def _get_configured_user_first_name() -> str:
        raw = str(USER_NAME or "").strip()
        if not raw or raw.lower() in _GENERIC_USER_NAMES:
            return ""
        parts = re.findall(r"[A-Za-z]{3,20}", raw)
        if not parts:
            return ""
        first = parts[0]
        if first.lower() in _GENERIC_USER_NAMES:
            return ""
        return first

    @staticmethod
    def _normalize_gurmukhi_gujarati(text: str) -> str:
        if not text or not _GURMUKHI_GUJ_RE.search(text):
            return text
        out = []
        for ch in text:
            cp = ord(ch)
            if 0x0A00 <= cp <= 0x0AFF:
                base = (cp // 0x80) * 0x80
                off = cp - base
                if cp == 0x0A70:
                    out.append("\u0902")
                elif cp == 0x0A71:
                    continue
                elif (0x01 <= off <= 0x4D) or (0x66 <= off <= 0x6F):
                    out.append(chr(0x0900 + off))
                else:
                    out.append(ch)
            else:
                out.append(ch)
        return "".join(out)

    @classmethod
    def transliterate_urdu_word(cls, word: str) -> str:
        if not word or not _URDU_SCRIPT_RE.search(word):
            return word
        if word in cls.URDU_COMMON_MAP:
            return cls.URDU_COMMON_MAP[word]
        out = []
        n = len(word)
        i = 0
        while i < n:
            ch = word[i]
            cp = ord(ch)
            if (0x064B <= cp <= 0x065F) or cp == 0x0670:
                i += 1
                continue
            if (i + 1) < n and word[i + 1] == "ھ" and ch in cls._URDU_ASPIRATED:
                out.append(cls._URDU_ASPIRATED[ch])
                i += 2
                continue
            if ch in cls._URDU_CHARS:
                out.append(cls._URDU_CHARS[ch])
            elif ch.isascii():
                out.append(ch)
            i += 1
        return "".join(out) or word

    @classmethod
    def transliterate_devanagari_word(cls, word: str) -> str:
        if not word:
            return word
        if _URDU_SCRIPT_RE.search(word):
            return cls.transliterate_urdu_word(word)
        if _GURMUKHI_GUJ_RE.search(word):
            word = cls._normalize_gurmukhi_gujarati(word)
        if not _DEVANAGARI_RE.search(word):
            return word
        if word in cls.DEVANAGARI_TECH_MAP:
            return cls.DEVANAGARI_TECH_MAP[word]

        units = []
        n = len(word)
        i = 0
        while i < n:
            ch = word[i]
            if ch in cls._DIGITS:
                units.append(["O", cls._DIGITS[ch], False, "", ""])
                i += 1
                continue
            if ch in cls._VOWELS:
                nasal = ""
                j = i + 1
                if j < n and word[j] in ("ं", "ँ", "ः"):
                    if word[j] == "ं":
                        nxt = word[j + 1] if (j + 1) < n else ""
                        nasal = "m" if nxt in cls._LABIALS else "n"
                    elif word[j] == "ँ":
                        nasal = "n"
                    else:
                        nasal = "h"
                    j += 1
                units.append(["V", cls._VOWELS[ch], False, "", nasal])
                i = j
                continue
            if ch in cls._CONSONANTS:
                base = cls._CONSONANTS[ch]
                j = i + 1
                if j < n and word[j] == "़":
                    base = cls._NUKTA_PAIRS.get(ch, base)
                    j += 1
                has_halant = False
                matra = ""
                nasal = ""
                if j < n and word[j] == "्":
                    has_halant = True
                    j += 1
                elif j < n and word[j] in cls._MATRAS:
                    matra = cls._MATRAS[word[j]]
                    j += 1
                if not has_halant and j < n and word[j] in ("ं", "ँ", "ः"):
                    if word[j] == "ं":
                        nxt = word[j + 1] if (j + 1) < n else ""
                        nasal = "m" if nxt in cls._LABIALS else "n"
                    elif word[j] == "ँ":
                        nasal = "n"
                    else:
                        nasal = "h"
                    j += 1
                units.append(["C", base, has_halant, matra, nasal])
                i = j
                continue
            if ch == "ं":
                nxt = word[i + 1] if (i + 1) < n else ""
                units.append(["O", "m" if nxt in cls._LABIALS else "n", False, "", ""])
                i += 1
                continue
            if ch == "ँ":
                units.append(["O", "n", False, "", ""])
                i += 1
                continue
            if ch == "ः":
                units.append(["O", "h", False, "", ""])
                i += 1
                continue
            if ch in ("।", "॥"):
                units.append(["O", ".", False, "", ""])
                i += 1
                continue
            if ch in ("़", "्", "ऽ"):
                i += 1
                continue
            units.append(["O", ch, False, "", ""])
            i += 1

        u_len = len(units)
        if u_len == 0:
            return word

        has_vowel = [False] * u_len
        for idx, u in enumerate(units):
            kind, _, has_halant, matra, nasal = u
            if kind == "V":
                has_vowel[idx] = True
            elif kind == "C":
                if has_halant:
                    has_vowel[idx] = False
                elif matra:
                    has_vowel[idx] = True
                elif idx == u_len - 1:
                    has_vowel[idx] = (u_len == 1) or bool(nasal)
                else:
                    has_vowel[idx] = True

        for idx in range(u_len - 2, 0, -1):
            kind, _, has_halant, matra, nasal = units[idx]
            if kind != "C" or has_halant or matra or nasal:
                continue
            prev_u = units[idx - 1]
            next_u = units[idx + 1]
            prev_blocks = (prev_u[0] == "C" and prev_u[2]) or (prev_u[0] == "O")
            next_is_cv = (next_u[0] == "C") and (not next_u[2]) and has_vowel[idx + 1]
            if not prev_blocks and next_is_cv:
                has_vowel[idx] = False

        out = []
        for idx, u in enumerate(units):
            kind, base, has_halant, matra, nasal = u
            if kind == "C":
                out.append(base)
                if not has_halant:
                    if matra:
                        out.append(matra)
                    elif has_vowel[idx]:
                        out.append("a")
                    if nasal:
                        out.append(nasal)
            elif kind == "V":
                out.append(base)
                if nasal:
                    out.append(nasal)
            else:
                out.append(base)

        return "".join(out)

    @classmethod
    def _resolve_word_vs_world(cls, tokens: list) -> list:
        n = len(tokens)
        if n == 0:
            return tokens

        out = list(tokens)
        for i, tok in enumerate(out):
            low = re.sub(r"[^a-z]", "", tok.lower())
            if low not in ("word", "world", "words", "worlds"):
                continue

            is_plural = low.endswith("s")
            prev_w = re.sub(r"[^a-z]", "", out[i - 1].lower()) if i > 0 else ""
            prev2_w = re.sub(r"[^a-z]", "", out[i - 2].lower()) if i > 1 else ""
            next_w = re.sub(r"[^a-z]", "", out[i + 1].lower()) if (i + 1) < n else ""

            target_base = None

            if prev_w in ("the", "this", "that", "my", "our") and prev2_w in (
                "in", "of", "around", "across", "over", "into", "throughout", "from", "to"
            ):
                if next_w not in cls.WORD_RIGHT_CONTEXT:
                    target_base = "world"

            if target_base is None:
                if prev_w in cls.WORLD_LEFT_CONTEXT or next_w in cls.WORLD_RIGHT_CONTEXT:
                    target_base = "world"
                elif prev_w in cls.WORD_LEFT_CONTEXT or next_w in cls.WORD_RIGHT_CONTEXT:
                    target_base = "word"

            if target_base is not None:
                replacement = target_base + ("s" if is_plural else "")
                m_pre = _LEAD_PUNCT_RE.match(tok)
                prefix = m_pre.group(0) if m_pre else ""
                m_suf = _TRAIL_PUNCT_RE.search(tok[len(prefix):])
                suffix = m_suf.group(0) if m_suf else ""
                out[i] = f"{prefix}{replacement}{suffix}"

        return out

    @classmethod
    def normalize(cls, text: str, transliterate_devanagari: bool = STT_NORMALIZE_DEVANAGARI) -> str:
        if not text or not text.strip():
            return ""

        raw_tokens = text.strip().split()
        if not raw_tokens:
            return ""

        user_first = cls._get_configured_user_first_name()
        user_first_low = user_first.lower() if user_first else ""

        repaired = []
        n = len(raw_tokens)

        for i, raw_tok in enumerate(raw_tokens):
            m_pre = _LEAD_PUNCT_RE.match(raw_tok)
            prefix = m_pre.group(0) if m_pre else ""
            rest = raw_tok[len(prefix):]
            m_suf = _TRAIL_PUNCT_RE.search(rest)
            suffix = m_suf.group(0) if m_suf else ""
            core = rest[:len(rest) - len(suffix)] if suffix else rest
            clean_suffix = suffix.replace("।", ".").replace("॥", ".").replace("؟", "?").replace("،", ",")

            if not core:
                cleaned_raw = raw_tok.replace("।", ".").replace("॥", ".").replace("؟", "?").replace("،", ",")
                repaired.append(cleaned_raw)
                continue

            low = core.lower()

            if core in cls.DEVANAGARI_TECH_MAP:
                repaired.append(f"{prefix}{cls.DEVANAGARI_TECH_MAP[core]}{clean_suffix}")
                continue

            if core in cls.URDU_COMMON_MAP:
                repaired.append(f"{prefix}{cls.URDU_COMMON_MAP[core]}{clean_suffix}")
                continue

            if transliterate_devanagari and _INDIC_OR_URDU_RE.search(core):
                romanized = cls.transliterate_devanagari_word(core)
                rom_low = romanized.lower()
                if rom_low in cls._INDIC_ROMAN_ALIASES:
                    romanized = cls._INDIC_ROMAN_ALIASES[rom_low]
                elif rom_low in cls.DIRECT_PHONETIC_ALIASES:
                    romanized = cls.DIRECT_PHONETIC_ALIASES[rom_low]
                repaired.append(f"{prefix}{romanized}{clean_suffix}")
                continue

            if not (low.isascii() and low.isalpha()):
                repaired.append(f"{prefix}{core}{clean_suffix}")
                continue

            if low in cls.DIRECT_PHONETIC_ALIASES:
                repaired.append(f"{prefix}{cls.DIRECT_PHONETIC_ALIASES[low]}{clean_suffix}")
                continue

            if user_first_low and len(low) >= 3 and low != user_first_low and low[0] == user_first_low[0]:
                prev_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 1].lower()).strip() if i > 0 else ""
                prev2_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 2].lower()).strip() if i > 1 else ""
                prev3_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 3].lower()).strip() if i > 2 else ""
                is_self_intro = (
                    (prev_low in ("naam", "नाम") and prev2_low in ("mera", "apna", "मेरा", "अपना"))
                    or (prev_low == "is" and prev2_low == "name" and prev3_low == "my")
                )
                if is_self_intro and cls._edit_distance(low, user_first_low) == 1:
                    repaired.append(f"{prefix}{user_first}{clean_suffix}")
                    continue

            repaired.append(f"{prefix}{core}{clean_suffix}")

        repaired = cls._resolve_word_vs_world(repaired)
        merged = " ".join(repaired).strip()
        for pat, repl in cls.PHRASE_PHONETIC_REPAIRS:
            merged = pat.sub(repl, merged)
        return re.sub(r"\s+", " ", merged).strip()


def _connect_header_kwarg() -> str:
    if websockets is None:
        return "additional_headers"
    try:
        params = inspect.signature(websockets.connect).parameters
        if "additional_headers" in params:
            return "additional_headers"
        if "extra_headers" in params:
            return "extra_headers"
    except Exception:
        pass
    return "additional_headers"


def _extract_ws_status_code(exc: Exception) -> int:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    resp = getattr(exc, "response", None)
    if resp is not None:
        rc = getattr(resp, "status_code", None)
        if isinstance(rc, int):
            return rc
    m = re.search(r"\b(400|401|402|403|429|500|502|503|504)\b", str(exc))
    if m:
        return int(m.group(1))
    return 0


class DeepgramSession:
    def __init__(
        self,
        session_id: int,
        loop: asyncio.AbstractEventLoop,
        keyterms: list,
        on_transcript=None,
        on_speech_final=None,
        on_error=None,
    ):
        self.session_id = int(session_id)
        self._loop = loop
        self.keyterms = list(keyterms or [])
        self.on_transcript = on_transcript
        self.on_speech_final = on_speech_final
        self.on_error = on_error

        self._lock = threading.Lock()
        self._final_segments = []
        self._final_confidences = []
        self._final_words = []
        self._detected_languages = []
        self._latest_interim = ""
        self._latest_interim_confidence = 0.0
        self._latest_interim_languages = []
        self._speech_final_received = False
        self._closed_for_audio = False
        self._aborted = False
        self._error_message = ""
        self._connected_at = 0.0
        self._started_at = time.monotonic()

        self.done_event = threading.Event()
        self.connected_event = threading.Event()
        self._tx_queue = None
        self._finalize_ack_async = None
        self._ws = None
        self._pending_prequeue = []

    def bind_async_primitives(self, tx_queue: asyncio.Queue, finalize_ack: asyncio.Event):
        with self._lock:
            self._tx_queue = tx_queue
            self._finalize_ack_async = finalize_ack
            buffered = list(self._pending_prequeue)
            self._pending_prequeue.clear()
        for item in buffered:
            try:
                tx_queue.put_nowait(item)
            except Exception:
                pass

    def send_audio(self, pcm_bytes: bytes):
        if not pcm_bytes:
            return
        with self._lock:
            if self._closed_for_audio or self._aborted:
                return
            q = self._tx_queue
            if q is None:
                if len(self._pending_prequeue) < 240:
                    self._pending_prequeue.append(pcm_bytes)
                return
        try:
            self._loop.call_soon_threadsafe(self._safe_put_nowait, q, pcm_bytes)
        except Exception:
            pass

    @staticmethod
    def _safe_put_nowait(q: asyncio.Queue, item):
        try:
            if q.qsize() >= 300 and isinstance(item, bytes):
                try:
                    q.get_nowait()
                except Exception:
                    pass
            q.put_nowait(item)
        except Exception:
            pass

    def request_finalize(self):
        with self._lock:
            if self._closed_for_audio or self._aborted:
                return
            self._closed_for_audio = True
            q = self._tx_queue
            if q is None:
                self._pending_prequeue.append("__FINALIZE__")
                return
        try:
            self._loop.call_soon_threadsafe(self._safe_put_nowait, q, "__FINALIZE__")
        except Exception:
            pass

    def abort(self):
        with self._lock:
            self._aborted = True
            self._closed_for_audio = True
            q = self._tx_queue
            ws = self._ws
            if q is None:
                self._pending_prequeue.clear()
                self._pending_prequeue.append("__ABORT__")
                return
        try:
            self._loop.call_soon_threadsafe(self._safe_put_nowait, q, "__ABORT__")
            if ws is not None:
                self._loop.call_soon_threadsafe(self._schedule_ws_close, ws)
        except Exception:
            pass

    @staticmethod
    def _schedule_ws_close(ws):
        try:
            asyncio.create_task(ws.close())
        except Exception:
            pass

    def record_transcript(
        self,
        text: str,
        is_final: bool,
        speech_final: bool,
        from_finalize: bool,
        confidence: float = 0.0,
        words=None,
        languages=None,
    ):
        clean = str(text or "").strip()
        norm_langs = []
        if isinstance(languages, list):
            for lg in languages:
                code = _normalize_lang_code(lg)
                if code and code not in norm_langs:
                    norm_langs.append(code)

        parsed_words = []
        if isinstance(words, list):
            for w in words:
                if not isinstance(w, dict):
                    continue
                w_txt = str(w.get("punctuated_word") or w.get("word") or "").strip()
                w_conf = float(w.get("confidence") or 0.0)
                w_lang = _normalize_lang_code(w.get("language") or "")
                if w_lang and w_lang not in norm_langs:
                    norm_langs.append(w_lang)
                if w_txt:
                    parsed_words.append((w_txt, w_conf, w_lang))

        with self._lock:
            if self._aborted:
                return None
            if is_final:
                if clean:
                    self._final_segments.append(clean)
                    if confidence > 0.0:
                        self._final_confidences.append(float(confidence))
                    if parsed_words:
                        self._final_words.extend(parsed_words)
                    for lg in norm_langs:
                        if lg not in self._detected_languages:
                            self._detected_languages.append(lg)
                self._latest_interim = ""
                self._latest_interim_confidence = 0.0
                self._latest_interim_languages = []
                if speech_final:
                    self._speech_final_received = True
            else:
                self._latest_interim = clean
                self._latest_interim_confidence = float(confidence) if clean else 0.0
                self._latest_interim_languages = norm_langs if clean else []
            final_joined = " ".join(self._final_segments).strip()
            interim_cur = self._latest_interim
            ack_ev = self._finalize_ack_async

        if from_finalize and ack_ev is not None:
            ack_ev.set()

        if self.on_transcript is not None:
            try:
                self.on_transcript(self.session_id, final_joined, interim_cur, is_final, speech_final)
            except Exception:
                pass

        if is_final and speech_final and self.on_speech_final is not None:
            try:
                self.on_speech_final(self.session_id, final_joined)
            except Exception:
                pass

        return final_joined

    def get_snapshot(self) -> tuple:
        with self._lock:
            final_joined = " ".join(self._final_segments).strip()
            interim_cur = self._latest_interim
            sf = self._speech_final_received
        return final_joined, interim_cur, sf

    def has_speech_final(self) -> bool:
        with self._lock:
            return bool(self._speech_final_received)

    def has_any_text(self) -> bool:
        with self._lock:
            return bool(self._final_segments or self._latest_interim)

    def get_quality_metrics(self) -> dict:
        with self._lock:
            final_words = list(self._final_words)
            final_confs = list(self._final_confidences)
            langs = list(self._detected_languages)
            has_final = bool(self._final_segments)
            interim_conf = float(self._latest_interim_confidence)
            interim_langs = list(self._latest_interim_languages)
            has_interim = bool(self._latest_interim)

        if not langs and interim_langs:
            langs = interim_langs

        word_confs = [c for _, c, _ in final_words if c > 0.0]
        if word_confs:
            avg_conf = sum(word_confs) / float(len(word_confs))
            min_word_conf = min(word_confs)
        elif final_confs:
            avg_conf = sum(final_confs) / float(len(final_confs))
            min_word_conf = min(final_confs)
        elif has_interim and interim_conf > 0.0:
            avg_conf = interim_conf
            min_word_conf = interim_conf
        else:
            avg_conf = -1.0
            min_word_conf = -1.0

        return {
            "avg_confidence": avg_conf,
            "min_word_confidence": min_word_conf,
            "word_count": len(final_words),
            "languages": langs,
            "has_final": has_final,
        }

    @staticmethod
    def _merge_final_and_interim(final_joined: str, interim_cur: str) -> str:
        if not final_joined:
            return interim_cur
        if not interim_cur:
            return final_joined
        f_tokens = [t for t in (_CMD_PUNCT_RE.sub("", w).lower() for w in final_joined.split()) if t]
        raw_i_words = interim_cur.split()
        i_nonempty = []
        for idx, w in enumerate(raw_i_words):
            tok = _CMD_PUNCT_RE.sub("", w).lower()
            if tok:
                i_nonempty.append((idx, tok))
        if not i_nonempty:
            return final_joined
        clean_i = [tok for _, tok in i_nonempty]
        max_k = min(len(f_tokens), len(clean_i))
        overlap = 0
        for k in range(max_k, 0, -1):
            if f_tokens[-k:] == clean_i[:k]:
                overlap = k
                break
        if overlap >= len(clean_i):
            return final_joined
        if overlap > 0:
            start_idx = i_nonempty[overlap][0]
            tail = " ".join(raw_i_words[start_idx:]).strip()
            return f"{final_joined} {tail}".strip() if tail else final_joined
        return f"{final_joined} {interim_cur}".strip()

    def finish_and_collect(self, timeout: float = DEEPGRAM_FINALIZE_TIMEOUT) -> str:
        self.request_finalize()
        self.done_event.wait(timeout=max(0.25, float(timeout) + 0.35))
        with self._lock:
            final_joined = " ".join(self._final_segments).strip()
            interim_cur = self._latest_interim.strip()
        return self._merge_final_and_interim(final_joined, interim_cur)


class DeepgramNova3Streamer:
    CORE_KEYTERMS = (
        "Jarvis",
        "Live Vision",
        "Agentic",
    )

    DEFAULT_KEYTERMS = (
        "WhatsApp",
        "Telegram",
        "GitHub",
        "VSCode",
        "YouTube",
        "Chrome",
        "Brave",
        "Notepad",
        "Termux",
        "Spotify",
        "Gmail",
        "Windows",
        "Python",
        "ChatGPT",
        "Gemini",
    )

    def __init__(
        self,
        api_key: str = "",
        model: str = DEEPGRAM_MODEL,
        language: str = DEEPGRAM_LANGUAGE,
        language_hints=DEEPGRAM_LANGUAGE_HINTS,
        sample_rate: int = STT_SAMPLE_RATE,
        endpointing_ms: int = DEEPGRAM_ENDPOINTING_MS,
    ):
        self.api_key = (api_key or DEEPGRAM_API_KEY or "").strip()
        self.model = str(model or "nova-3").strip()
        self.language = str(language or "multi").strip()
        self.language_hints = tuple(str(h).strip().lower() for h in (language_hints or ()) if str(h).strip())
        self.sample_rate = int(sample_rate)
        self.endpointing_ms = int(endpointing_ms)
        self._header_kwarg = _connect_header_kwarg()

        self._lock = threading.Lock()
        self._auth_cooldown_until = 0.0
        self._keyterms_supported = bool(DEEPGRAM_KEYTERMS_ENABLED)
        self._language_hints_supported = bool(self.language_hints and self.language == "multi")
        self._loop = None
        self._thread = None
        self._started = False

    def is_configured(self) -> bool:
        return bool(self.api_key and websockets is not None)

    def is_available(self) -> bool:
        if not self.is_configured():
            return False
        with self._lock:
            return time.monotonic() >= self._auth_cooldown_until

    def _set_auth_cooldown(self, seconds: float):
        with self._lock:
            self._auth_cooldown_until = time.monotonic() + float(seconds)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._started and self._loop is not None and not self._loop.is_closed():
                return self._loop
            ready = threading.Event()
            loop_holder = []

            def _runner():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop_holder.append(loop)
                ready.set()
                try:
                    loop.run_forever()
                finally:
                    try:
                        pending = asyncio.all_tasks(loop)
                        for task in pending:
                            task.cancel()
                        if pending:
                            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                        loop.run_until_complete(loop.shutdown_asyncgens())
                    except Exception:
                        pass
                    try:
                        loop.close()
                    except Exception:
                        pass

            self._thread = threading.Thread(target=_runner, daemon=True, name="DeepgramAsyncLoop")
            self._thread.start()
            ready.wait(timeout=3.0)
            self._loop = loop_holder[0] if loop_holder else None
            self._started = self._loop is not None
            return self._loop

    def _build_ws_url(self, keyterms: list, include_keyterms: bool, include_language_hints: bool) -> str:
        params = [
            ("model", self.model),
            ("language", self.language),
            ("encoding", "linear16"),
            ("sample_rate", str(self.sample_rate)),
            ("channels", "1"),
            ("interim_results", "true"),
            ("smart_format", "true"),
            ("endpointing", str(self.endpointing_ms)),
            ("vad_events", "true"),
        ]
        if include_language_hints and self.language == "multi" and self.language_hints:
            for hint in self.language_hints:
                params.append(("language_hint", hint))
        if include_keyterms and keyterms:
            seen = set()
            added = 0
            for raw in keyterms:
                term = str(raw or "").strip()
                low = term.lower()
                if not term or len(term) > 36 or low in seen:
                    continue
                seen.add(low)
                params.append(("keyterm", term))
                added += 1
                if added >= 30:
                    break
        return f"{DEEPGRAM_WS_URL}?{urllib.parse.urlencode(params, doseq=True)}"

    def _merge_keyterms(self, extra_hints) -> list:
        merged = []
        seen = set()
        sources = (
            self.CORE_KEYTERMS,
            extra_hints or (),
            get_active_window_keyterms(5),
            self.DEFAULT_KEYTERMS,
        )
        for src in sources:
            for raw in src:
                term = str(raw or "").strip()
                low = term.lower()
                if not term or low in seen:
                    continue
                seen.add(low)
                merged.append(term)
                if len(merged) >= 30:
                    return merged
        return merged

    def start_session(
        self,
        session_id: int,
        vocab_hints=None,
        on_transcript=None,
        on_speech_final=None,
        on_error=None,
    ):
        if not self.is_available():
            return None
        loop = self._ensure_loop()
        if loop is None:
            return None
        keyterms = self._merge_keyterms(vocab_hints)
        session = DeepgramSession(
            session_id=session_id,
            loop=loop,
            keyterms=keyterms,
            on_transcript=on_transcript,
            on_speech_final=on_speech_final,
            on_error=on_error,
        )
        asyncio.run_coroutine_threadsafe(self._run_session(session), loop)
        return session

    async def _connect_ws(self, keyterms: list):
        with self._lock:
            use_kt = self._keyterms_supported
            use_lh = self._language_hints_supported

        headers = {"Authorization": f"Token {self.api_key}"}
        connect_kwargs = {
            self._header_kwarg: headers,
            "open_timeout": DEEPGRAM_CONNECT_TIMEOUT,
            "close_timeout": 1.0,
            "ping_interval": 10,
            "ping_timeout": 10,
            "max_size": 2 * 1024 * 1024,
        }

        url = self._build_ws_url(keyterms, include_keyterms=use_kt, include_language_hints=use_lh)
        try:
            return await websockets.connect(url, **connect_kwargs)
        except Exception as e:
            code = _extract_ws_status_code(e)
            if code == 400 and use_lh:
                with self._lock:
                    self._language_hints_supported = False
                logger.warning("Deepgram rejected language_hint query param (400) — retrying without language_hint.")
                retry_url = self._build_ws_url(keyterms, include_keyterms=use_kt, include_language_hints=False)
                try:
                    return await websockets.connect(retry_url, **connect_kwargs)
                except Exception as e2:
                    code2 = _extract_ws_status_code(e2)
                    if code2 == 400 and use_kt:
                        with self._lock:
                            self._keyterms_supported = False
                        logger.warning("Deepgram rejected keyterm query param (400) — retrying cleanly without keyterms.")
                        bare_url = self._build_ws_url([], include_keyterms=False, include_language_hints=False)
                        return await websockets.connect(bare_url, **connect_kwargs)
                    raise
            if code == 400 and use_kt:
                with self._lock:
                    self._keyterms_supported = False
                logger.warning("Deepgram rejected keyterm query param (400) — retrying cleanly without keyterms.")
                fallback_url = self._build_ws_url([], include_keyterms=False, include_language_hints=False)
                return await websockets.connect(fallback_url, **connect_kwargs)
            raise

    async def _run_session(self, session: DeepgramSession):
        tx_queue = asyncio.Queue()
        finalize_ack = asyncio.Event()
        session.bind_async_primitives(tx_queue, finalize_ack)

        ws = None
        try:
            t0 = time.monotonic()
            ws = await self._connect_ws(session.keyterms)
            with session._lock:
                session._ws = ws
                session._connected_at = time.monotonic()
            session.connected_event.set()
            connect_ms = int((time.monotonic() - t0) * 1000)
            logger.info(f"Deepgram [{self.model}/{self.language}] connected ({connect_ms}ms) | sid={session.session_id}")

            async def _sender():
                while True:
                    try:
                        item = await asyncio.wait_for(tx_queue.get(), timeout=4.5)
                    except asyncio.TimeoutError:
                        if session._aborted:
                            return
                        try:
                            await ws.send(json.dumps({"type": "KeepAlive"}))
                        except Exception:
                            return
                        continue

                    if item == "__ABORT__" or session._aborted:
                        try:
                            await ws.close()
                        except Exception:
                            pass
                        return

                    if item == "__FINALIZE__":
                        try:
                            await ws.send(json.dumps({"type": "Finalize"}))
                        except Exception:
                            return
                        try:
                            await asyncio.wait_for(finalize_ack.wait(), timeout=DEEPGRAM_FINALIZE_TIMEOUT)
                        except asyncio.TimeoutError:
                            pass
                        try:
                            await ws.send(json.dumps({"type": "CloseStream"}))
                        except Exception:
                            pass
                        return

                    if isinstance(item, bytes) and item:
                        try:
                            await ws.send(item)
                        except Exception:
                            return

            async def _receiver():
                async for raw_msg in ws:
                    if session._aborted:
                        return
                    if not isinstance(raw_msg, str):
                        continue
                    try:
                        payload = json.loads(raw_msg)
                    except Exception:
                        continue
                    msg_type = payload.get("type")
                    if msg_type == "Results":
                        channel = payload.get("channel") or {}
                        alts = channel.get("alternatives") or []
                        transcript = ""
                        confidence = 0.0
                        words = None
                        languages = None
                        if alts and isinstance(alts[0], dict):
                            alt0 = alts[0]
                            transcript = str(alt0.get("transcript") or "")
                            confidence = float(alt0.get("confidence") or 0.0)
                            if isinstance(alt0.get("words"), list):
                                words = alt0["words"]
                            if isinstance(alt0.get("languages"), list):
                                languages = alt0["languages"]
                        if not languages and channel.get("detected_language"):
                            languages = [channel.get("detected_language")]
                        is_final = bool(payload.get("is_final", False))
                        speech_final = bool(payload.get("speech_final", False))
                        from_finalize = bool(payload.get("from_finalize", False))
                        session.record_transcript(
                            transcript,
                            is_final,
                            speech_final,
                            from_finalize,
                            confidence=confidence,
                            words=words,
                            languages=languages,
                        )
                    elif msg_type == "Error":
                        desc = str(payload.get("description") or payload.get("message") or "Deepgram stream error")
                        logger.warning(f"Deepgram stream error: {desc}")

            sender_task = asyncio.create_task(_sender())
            receiver_task = asyncio.create_task(_receiver())

            done, pending = await asyncio.wait(
                {sender_task, receiver_task},
                return_when=asyncio.FIRST_COMPLETED,
            )

            if sender_task in done and receiver_task in pending:
                if session._aborted:
                    receiver_task.cancel()
                else:
                    try:
                        await asyncio.wait_for(receiver_task, timeout=0.45)
                    except (asyncio.TimeoutError, Exception):
                        receiver_task.cancel()
            elif receiver_task in done and sender_task in pending:
                sender_task.cancel()

            for task in pending:
                if not task.done():
                    task.cancel()
            await asyncio.gather(sender_task, receiver_task, return_exceptions=True)

        except Exception as e:
            code = _extract_ws_status_code(e)
            if code in (401, 402, 403):
                self._set_auth_cooldown(600.0)
                logger.error(f"Deepgram auth/credit error ({code}) — cooling down 10m.")
            elif not session._aborted:
                logger.warning(f"Deepgram session {session.session_id} error: {e}")
            with session._lock:
                session._error_message = str(e)
            if session.on_error is not None and not session._aborted:
                try:
                    session.on_error(session.session_id, str(e))
                except Exception:
                    pass
        finally:
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass
            with session._lock:
                session._ws = None
            session.done_event.set()

    def shutdown(self):
        with self._lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
            self._started = False
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.5)
