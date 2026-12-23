import io
import os
import re
import time
import wave
import threading
import urllib.request
from collections import deque

import requests
from requests.adapters import HTTPAdapter
from dotenv import load_dotenv

try:
    import numpy as np
except Exception:
    np = None

try:
    import onnxruntime as ort
except Exception:
    ort = None

from core.logger.logger import logger

load_dotenv()

SILERO_VAD_MODEL_PATH = os.path.join("Data", "model", "vad", "silero_vad.onnx")
SILERO_VAD_URLS = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx",
    "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx",
)

GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_WHISPER_MODEL = "whisper-large-v3"

_PUNCT_STRIP_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥]+")

_WHISPER_HALLUCINATION_EXACT = {
    "", "you", "thank you", "thanks", "thanks for watching",
    "thank you for watching", "subscribe", "bye", "okay", "ok",
    "hmm", "hm", "uh", "um", "ah", "oh", "so", "also", "the",
    "yeah", "yes", "no", "silence", "music", "applause",
    "subtitles by", "amara.org", "mbc", "धन्यवाद", "शुक्रिया",
    "देखने के लिए धन्यवाद", "वीडियो देखने के लिए धन्यवाद",
    "सब्सक्राइब", "सब्सक्राइब करें", "चैनल को सब्सक्राइब करें",
    "मिलते हैं अगली वीडियो में", "हाँ", "हां", "ठीक है", "अच्छा", "ओके", "बाय",
}


def _resolve_groq_api_key() -> str:
    for env_name in ("GROQ_STT_API_KEY", "GROQ_API_KEY"):
        val = (os.getenv(env_name) or "").strip()
        if val:
            return val
    fast_ep = (os.getenv("FAST_BRAIN_ENDPOINT") or "").strip().lower()
    if "api.groq.com" in fast_ep:
        val = (os.getenv("FAST_BRAIN_API_KEY") or "").strip()
        if val:
            return val
    return ""


def _download_silero_vad_model(dst_path: str) -> bool:
    parent = os.path.dirname(dst_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{dst_path}.tmp"
    for url in SILERO_VAD_URLS:
        try:
            logger.info(f"Downloading Silero VAD ONNX model from {url} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-STT/2.0"})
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


class SileroVadOnnx:
    FRAME_SAMPLES = 512
    CONTEXT_SAMPLES = 64

    def __init__(self, sample_rate: int = 16000, model_path: str = SILERO_VAD_MODEL_PATH):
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
            logger.info(f"Silero VAD ONNX initialized ({ver}, 16kHz, CPUExecutionProvider).")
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
    def __init__(self, window_size: int = 80, initial_floor: float = 85.0):
        self._lock = threading.Lock()
        self._window = deque(maxlen=window_size)
        self._floor = float(initial_floor)

    def reset(self, initial_floor: float = 85.0):
        with self._lock:
            self._window.clear()
            self._floor = float(initial_floor)

    def update(self, rms: float) -> float:
        val = max(20.0, float(rms))
        with self._lock:
            self._window.append(val)
            if len(self._window) >= 8:
                sorted_vals = sorted(self._window)
                idx = max(0, int(len(sorted_vals) * 0.20))
                p20 = sorted_vals[idx]
                self._floor = 0.90 * self._floor + 0.10 * p20
            else:
                self._floor = min(self._floor, val) if val < self._floor else (0.94 * self._floor + 0.06 * val)
            self._floor = max(25.0, min(2200.0, self._floor))
            return self._floor

    @property
    def floor(self) -> float:
        with self._lock:
            return self._floor


class GroqWhisperSTT:
    DEFAULT_PROMPT = (
        "Jarvis, Kaif Ansari. Chrome में new tab open करो, Notepad खोलो, "
        "Brave या Settings बंद कर दो, volume बढ़ाओ, brightness कम करो, "
        "WhatsApp चेक करो, YouTube पर वीडियो चलाओ, VSCode और GitHub खोलो।"
    )

    def __init__(self, api_key: str = "", model: str = GROQ_WHISPER_MODEL, sample_rate: int = 16000):
        self.api_key = (api_key or _resolve_groq_api_key()).strip()
        self.model = model
        self.sample_rate = int(sample_rate)
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=2, pool_maxsize=4, max_retries=0)
        self._session.mount("https://", adapter)
        self._session.headers.update({"Connection": "keep-alive"})

    def is_available(self) -> bool:
        if not self.api_key:
            return False
        with self._lock:
            return time.monotonic() >= self._cooldown_until

    def _set_cooldown(self, seconds: float):
        with self._lock:
            self._cooldown_until = time.monotonic() + float(seconds)

    @staticmethod
    def _normalize_pcm(pcm_bytes: bytes) -> bytes:
        if np is None or not pcm_bytes:
            return pcm_bytes
        n_bytes = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if n_bytes <= 0:
            return pcm_bytes
        samples = np.frombuffer(pcm_bytes[:n_bytes], dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return pcm_bytes
        samples = samples - float(np.mean(samples))
        peak = float(np.max(np.abs(samples)))
        rms = float(np.sqrt(np.mean(samples * samples)))
        if peak < 150.0 or rms < 30.0:
            return pcm_bytes
        gain = min(4.5, 3800.0 / rms, 26000.0 / peak)
        if gain <= 1.05:
            return pcm_bytes
        scaled = np.clip(samples * gain, -32768.0, 32767.0).astype(np.int16)
        return scaled.tobytes()

    def _pcm_to_wav_bytes(self, pcm_bytes: bytes) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm_bytes)
        return buf.getvalue()

    @staticmethod
    def _is_hallucination(text: str, segments: list) -> bool:
        clean = str(text or "").strip()
        if not clean:
            return True
        norm = _PUNCT_STRIP_RE.sub("", clean.lower()).strip()
        if norm in _WHISPER_HALLUCINATION_EXACT or len(norm) < 2:
            return True
        if segments:
            avg_no_speech = sum(float(s.get("no_speech_prob", 0.0) or 0.0) for s in segments) / len(segments)
            avg_logprob = sum(float(s.get("avg_logprob", 0.0) or 0.0) for s in segments) / len(segments)
            if avg_no_speech > 0.78 and avg_logprob < -0.80:
                return True
            if avg_no_speech > 0.88:
                return True
        return False

    def transcribe_pcm(self, pcm_bytes: bytes, vocab_hints=None) -> tuple:
        if not self.is_available() or not pcm_bytes:
            return "", False

        min_bytes = int(self.sample_rate * 2 * 0.22)
        if len(pcm_bytes) < min_bytes:
            return "", True

        prompt = self.DEFAULT_PROMPT
        if vocab_hints:
            extra = ", ".join(str(w).strip() for w in list(vocab_hints)[:12] if str(w).strip())
            if extra:
                prompt = f"{prompt} {extra}"

        norm_pcm = self._normalize_pcm(pcm_bytes)
        wav_bytes = self._pcm_to_wav_bytes(norm_pcm)
        t0 = time.perf_counter()

        try:
            resp = self._session.post(
                GROQ_TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                data={
                    "model": self.model,
                    "language": "hi",
                    "prompt": prompt[:420],
                    "temperature": "0.0",
                    "response_format": "verbose_json",
                },
                timeout=(3.0, 12.0),
            )

            if resp.status_code == 200:
                payload = resp.json()
                text = str(payload.get("text") or "").strip()
                segments = payload.get("segments") or []
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                if self._is_hallucination(text, segments):
                    logger.info(f"Groq Whisper filtered hallucination ({elapsed_ms}ms): '{text}'")
                    return "", True
                logger.info(f"Groq Whisper transcribed ({elapsed_ms}ms): '{text}'")
                return text, True

            if resp.status_code in (401, 402, 403):
                self._set_cooldown(600.0)
                logger.warning(f"Groq Whisper auth/quota error {resp.status_code} — cooling down 10m.")
                return "", False

            if resp.status_code == 429:
                self._set_cooldown(60.0)
                logger.warning("Groq Whisper rate-limited (429) — cooling down 60s.")
                return "", False

            logger.warning(f"Groq Whisper HTTP {resp.status_code}: {resp.text[:160]}")
            return "", False

        except Exception as e:
            logger.warning(f"Groq Whisper request failed: {e}")
            return "", False
