import asyncio
import inspect
import json
import queue
import re
import threading
import time
import urllib.parse
from collections import deque

try:
    import pyaudio
except Exception:
    pyaudio = None

try:
    import websockets
except Exception:
    websockets = None

from core.logger.logger import logger
from core.brain.config import (
    DEEPGRAM_API_KEY,
    DEEPGRAM_TTS_MODEL,
    DEEPGRAM_TTS_SAMPLE_RATE,
    DEEPGRAM_TTS_SPEED,
    DEEPGRAM_TTS_EXPRESSIVITY,
    DEEPGRAM_TTS_NORMALIZE_VOLUME,
    DEEPGRAM_TTS_CONTEXT_ENABLED,
    DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED,
    DEEPGRAM_TTS_KEEPALIVE_S,
    DEEPGRAM_TTS_CONNECT_TIMEOUT,
    DEEPGRAM_TTS_FIRST_AUDIO_TIMEOUT,
    DEEPGRAM_TTS_SESSION_MAX_AGE_S,
)

DEEPGRAM_FLUX_TTS_WS_URL = "wss://api.deepgram.com/v2/speak"

_URGENT_CUE_RE = re.compile(
    r"\b(quick|quickly|fast|jaldi|fatafat|turant|urgent|asap|abhi|brief|short|summary|tldr)\b",
    re.IGNORECASE,
)
_CALM_CUE_RE = re.compile(
    r"\b(explain|detail|samjhao|samjha|slow|slowly|step\s+by\s+step|deep|story|sad|tired|stress|sorry|problem|error|crash)\b",
    re.IGNORECASE,
)
_UPBEAT_CUE_RE = re.compile(
    r"\b(awesome|great|nice|badhiya|mast|zabardast|joke|funny|party|win|jeeta|congrats|happy|excited)\b",
    re.IGNORECASE,
)

_EMOTION_SPEED_DELTAS = {
    "excited": 0.05,
    "enthusiastic": 0.05,
    "upbeat": 0.05,
    "alert": 0.05,
    "sharp": 0.05,
    "direct": 0.05,
    "playful": 0.05,
    "cheerful": 0.0,
    "happy": 0.0,
    "friendly": 0.0,
    "confident": 0.0,
    "focused": 0.0,
    "analytical": 0.0,
    "neutral": 0.0,
    "calm": -0.05,
    "gentle": -0.05,
    "reassuring": -0.05,
    "empathetic": -0.05,
    "thoughtful": -0.05,
    "serious": -0.05,
    "concerned": -0.05,
    "apologetic": -0.05,
    "sad": -0.10,
}

_EMOTION_EDGE_PROFILES = {
    "excited": ("+20%", "+0Hz"),
    "enthusiastic": ("+20%", "+0Hz"),
    "upbeat": ("+18%", "-1Hz"),
    "cheerful": ("+16%", "-2Hz"),
    "happy": ("+16%", "-2Hz"),
    "alert": ("+18%", "-2Hz"),
    "focused": ("+15%", "-4Hz"),
    "direct": ("+16%", "-4Hz"),
    "calm": ("+10%", "-5Hz"),
    "gentle": ("+8%", "-5Hz"),
    "reassuring": ("+10%", "-5Hz"),
    "thoughtful": ("+10%", "-5Hz"),
    "serious": ("+10%", "-6Hz"),
    "concerned": ("+10%", "-6Hz"),
    "apologetic": ("+8%", "-6Hz"),
    "sad": ("+5%", "-7Hz"),
}

_QUOTA_ERROR_KEYWORDS = (
    "rate limit",
    "quota",
    "exceed",
    "expired",
    "unauthorized",
    "subscription",
    "insufficient",
    "credits",
    "forbidden",
    "payment",
    "invalid credentials",
    "invalid api key",
    "balance",
)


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
    m = re.search(r"\b(400|401|402|403|404|429|500|502|503|504)\b", str(exc))
    if m:
        return int(m.group(1))
    return 0


def _is_ws_closed(ws) -> bool:
    if ws is None:
        return True
    closed_attr = getattr(ws, "closed", None)
    if isinstance(closed_attr, bool):
        return closed_attr
    state = getattr(ws, "state", None)
    if state is not None:
        name = getattr(state, "name", str(state)).upper()
        return name in ("CLOSING", "CLOSED")
    return False


def _quantize_speed(value: float, model_name: str) -> float:
    low_m = str(model_name or "").strip().lower()
    is_english = low_m.endswith("-en") or "-en-" in low_m
    lo, hi = (0.70, 1.30) if is_english else (0.85, 1.15)
    clamped = max(lo, min(hi, float(value)))
    return round(round(clamped * 20.0) / 20.0, 2)


class ContextPacingController:
    def __init__(
        self,
        model_name: str = DEEPGRAM_TTS_MODEL,
        base_speed: float = DEEPGRAM_TTS_SPEED,
        base_expressivity: int = DEEPGRAM_TTS_EXPRESSIVITY,
        enabled: bool = DEEPGRAM_TTS_CONTEXT_ENABLED,
        dynamic_speed: bool = DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED,
    ):
        self.model_name = str(model_name or "flux-vikram-hi").strip()
        self.base_speed = _quantize_speed(base_speed, self.model_name)
        self.base_expressivity = max(-2, min(2, int(base_expressivity)))
        self.enabled = bool(enabled)
        self.dynamic_speed = bool(dynamic_speed)
        self._lock = threading.Lock()
        self._recent_turns = deque(maxlen=6)
        self._last_user_text = ""
        self._last_mood = ""
        self._last_updated_ts = 0.0

    def update_context(self, user_text: str = "", mood: str = ""):
        now = time.monotonic()
        clean_user = str(user_text or "").strip()
        clean_mood = str(mood or "").strip().lower()
        with self._lock:
            if clean_user:
                self._last_user_text = clean_user[:320]
                self._recent_turns.append(("user", self._last_user_text, now))
            if clean_mood:
                self._last_mood = clean_mood
            self._last_updated_ts = now

    def record_assistant_turn(self, spoken_text: str, mood: str = ""):
        clean = str(spoken_text or "").strip()
        clean_mood = str(mood or "").strip().lower()
        now = time.monotonic()
        with self._lock:
            if clean:
                self._recent_turns.append(("assistant", clean[:320], now))
            if clean_mood:
                self._last_mood = clean_mood
            self._last_updated_ts = now

    def clear(self):
        with self._lock:
            self._recent_turns.clear()
            self._last_user_text = ""
            self._last_mood = ""
            self._last_updated_ts = 0.0

    def compute_turn_profile(self, emotion: str = "", text: str = "", context: str = "") -> dict:
        clean_emotion = str(emotion or "").strip().lower()
        clean_text = str(text or "").strip()
        clean_ctx = str(context or "").strip()

        with self._lock:
            ctx_text = clean_ctx or self._last_user_text
            if not clean_emotion and (time.monotonic() - self._last_updated_ts) <= 90.0:
                clean_emotion = self._last_mood

        if not self.enabled:
            return {
                "emotion": clean_emotion or "neutral",
                "speed": self.base_speed,
                "expressivity": self.base_expressivity,
                "edge_rate": "+16%",
                "edge_pitch": "-4Hz",
            }

        edge_rate, edge_pitch = _EMOTION_EDGE_PROFILES.get(clean_emotion, ("+16%", "-4Hz"))

        if not self.dynamic_speed:
            return {
                "emotion": clean_emotion or "neutral",
                "speed": self.base_speed,
                "expressivity": self.base_expressivity,
                "edge_rate": edge_rate,
                "edge_pitch": edge_pitch,
            }

        speed_delta = _EMOTION_SPEED_DELTAS.get(clean_emotion, 0.0)

        if ctx_text:
            if _URGENT_CUE_RE.search(ctx_text):
                speed_delta += 0.05
            elif _CALM_CUE_RE.search(ctx_text):
                speed_delta -= 0.05
            elif _UPBEAT_CUE_RE.search(ctx_text) and speed_delta == 0.0:
                speed_delta += 0.05

        if clean_text:
            word_cnt = len(clean_text.split())
            if word_cnt <= 8 and speed_delta >= 0.0:
                speed_delta += 0.05
            elif word_cnt >= 60 and speed_delta > 0.0:
                speed_delta -= 0.05

        target_speed = _quantize_speed(self.base_speed + speed_delta, self.model_name)

        return {
            "emotion": clean_emotion or "neutral",
            "speed": target_speed,
            "expressivity": self.base_expressivity,
            "edge_rate": edge_rate,
            "edge_pitch": edge_pitch,
        }


class PcmStreamPlayer:
    BASE_FRAMES_PER_BUFFER = 2048
    BASE_SLICE_FRAMES = 1024
    DEFAULT_PREBUFFER_MS = 130
    PREBUFFER_MAX_WAIT_S = 0.20
    LEAD_IN_SILENCE_MS = 40
    IDLE_CLOSE_S = 15.0

    def __init__(self, sample_rate: int = DEEPGRAM_TTS_SAMPLE_RATE, prebuffer_ms: int = None):
        self.sample_rate = int(sample_rate)
        self.bytes_per_sample = 2
        self.bytes_per_second = float(self.sample_rate * self.bytes_per_sample)
        rate_scale = max(1, int(round(self.sample_rate / 24000.0)))
        self.frames_per_buffer = self.BASE_FRAMES_PER_BUFFER * rate_scale
        self.slice_frames = self.BASE_SLICE_FRAMES * rate_scale
        self.slice_bytes = self.slice_frames * self.bytes_per_sample
        eff_prebuf_ms = self.DEFAULT_PREBUFFER_MS if prebuffer_ms is None else max(0, int(prebuffer_ms))
        raw_prebuf = int(round((eff_prebuf_ms / 1000.0) * self.bytes_per_second))
        self.prebuffer_bytes = raw_prebuf - (raw_prebuf % self.bytes_per_sample)
        raw_lead = int(round((self.LEAD_IN_SILENCE_MS / 1000.0) * self.bytes_per_second))
        self._lead_in_bytes = bytes(raw_lead - (raw_lead % self.bytes_per_sample))

        self._state_lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._queue = queue.Queue()

        self._running = True
        self._active_gen_id = 0
        self._session_played_bytes = 0
        self._is_playing = False
        self._queued_pcm_count = 0
        self._last_write_mono = 0.0
        self._pa = None
        self._stream = None
        self._output_available = bool(pyaudio is not None)
        self._pending_events = set()

        self._worker = threading.Thread(
            target=self._playback_loop,
            daemon=True,
            name="FluxPcmAudioPlayer",
        )
        self._worker.start()

    @property
    def available(self) -> bool:
        return bool(self._output_available and pyaudio is not None)

    def _open_stream(self) -> bool:
        if pyaudio is None:
            self._output_available = False
            return False
        with self._stream_lock:
            if self._stream is not None:
                return True
            try:
                if self._pa is None:
                    self._pa = pyaudio.PyAudio()
                self._stream = self._pa.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=self.sample_rate,
                    output=True,
                    frames_per_buffer=self.frames_per_buffer,
                )
                if self._lead_in_bytes:
                    try:
                        self._stream.write(self._lead_in_bytes)
                    except Exception:
                        pass
                self._output_available = True
                return True
            except Exception as e:
                logger.error(f"PyAudio output stream init failed: {e}")
                self._close_stream_unlocked(terminate_pa=True)
                self._output_available = False
                return False

    def _close_stream_unlocked(self, terminate_pa: bool = False):
        if self._stream is not None:
            try:
                self._stream.stop_stream()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if terminate_pa and self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None

    def prepare(self) -> bool:
        return self._open_stream()

    def begin_generation(self, gen_id: int):
        with self._state_lock:
            self._active_gen_id = int(gen_id)

    def reset_session_offset(self):
        with self._state_lock:
            self._session_played_bytes = 0

    def get_session_played_ms(self) -> int:
        with self._state_lock:
            played_bytes = self._session_played_bytes
        return int(round((played_bytes / self.bytes_per_second) * 1000.0))

    def is_playing(self) -> bool:
        with self._state_lock:
            return bool(self._is_playing or self._queued_pcm_count > 0)

    def enqueue_pcm(self, gen_id: int, pcm_bytes: bytes, track_session_offset: bool = True, on_play=None):
        if not pcm_bytes:
            return
        with self._state_lock:
            if int(gen_id) != self._active_gen_id:
                return
            self._queued_pcm_count += 1
        self._queue.put(("pcm", int(gen_id), pcm_bytes, bool(track_session_offset), on_play))

    def mark_turn_end(self, gen_id: int) -> threading.Event:
        done_ev = threading.Event()
        with self._state_lock:
            if int(gen_id) != self._active_gen_id:
                done_ev.set()
                return done_ev
            self._pending_events.add(done_ev)
        self._queue.put(("end", int(gen_id), done_ev, False, None))
        return done_ev

    def stop_now(self, new_gen_id: int = None) -> int:
        with self._state_lock:
            if new_gen_id is not None:
                self._active_gen_id = int(new_gen_id)
            else:
                self._active_gen_id += 1
            self._queued_pcm_count = 0
            played_ms = int(round((self._session_played_bytes / self.bytes_per_second) * 1000.0))
            events_to_release = list(self._pending_events)
            self._pending_events.clear()

        while True:
            try:
                item = self._queue.get_nowait()
                if item and item[0] == "end" and isinstance(item[2], threading.Event):
                    item[2].set()
                try:
                    self._queue.task_done()
                except ValueError:
                    pass
            except queue.Empty:
                break

        for ev in events_to_release:
            ev.set()

        try:
            self._queue.put_nowait(("wake", 0, None, False, None))
        except Exception:
            pass

        return played_ms

    def reinit(self) -> bool:
        self.stop_now()
        with self._stream_lock:
            self._close_stream_unlocked(terminate_pa=True)
        return self._open_stream()

    def shutdown(self):
        self._running = False
        self.stop_now()
        try:
            self._queue.put_nowait(("quit", 0, None, False, None))
        except Exception:
            pass
        if self._worker.is_alive() and threading.current_thread() is not self._worker:
            self._worker.join(timeout=1.5)
        with self._stream_lock:
            self._close_stream_unlocked(terminate_pa=True)

    def _write_pcm_chunk(self, chunk: bytes, gen_id: int, track_offset: bool) -> bool:
        if not chunk:
            return True
        if not self._open_stream():
            return False

        written = False
        for attempt in range(2):
            with self._stream_lock:
                if self._stream is None:
                    break
                try:
                    self._stream.write(chunk)
                    written = True
                    break
                except Exception as write_err:
                    if attempt == 0:
                        logger.warning(f"PyAudio write error, reopening output stream: {write_err}")
                        self._close_stream_unlocked(terminate_pa=True)
                    else:
                        logger.error(f"PyAudio write failed after reopen: {write_err}")
                        self._close_stream_unlocked(terminate_pa=True)
            if attempt == 0 and not self._open_stream():
                break

        if written:
            with self._state_lock:
                self._last_write_mono = time.monotonic()
                if track_offset and gen_id == self._active_gen_id:
                    self._session_played_bytes += len(chunk)
        return written

    def _drain_pending_into(self, cur_gen: int, pending_buf: bytearray, callbacks: list):
        end_event = None
        should_quit = False

        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break

            try:
                kind, gen_id, payload, _, on_play = item
                if kind == "quit":
                    should_quit = True
                    break
                if kind == "wake":
                    continue
                if kind == "pcm":
                    with self._state_lock:
                        self._queued_pcm_count = max(0, self._queued_pcm_count - 1)
                        active_gen = self._active_gen_id
                    if gen_id == cur_gen and gen_id == active_gen:
                        if payload:
                            pending_buf.extend(payload)
                        if callable(on_play):
                            callbacks.append(on_play)
                elif kind == "end":
                    if gen_id == cur_gen:
                        end_event = payload
                        break
                    else:
                        with self._state_lock:
                            self._pending_events.discard(payload)
                        if isinstance(payload, threading.Event):
                            payload.set()
            finally:
                try:
                    self._queue.task_done()
                except ValueError:
                    pass

        return end_event, should_quit

    def _playback_loop(self):
        cur_gen = -1
        cur_track_offset = True
        started_gen = False
        prebuf_deadline = 0.0
        pending_buf = bytearray()
        callbacks = []
        pending_end_ev = None

        def _release_end(ev):
            if ev is not None:
                with self._state_lock:
                    self._pending_events.discard(ev)
                if isinstance(ev, threading.Event):
                    ev.set()

        def _reset_gen():
            nonlocal cur_gen, started_gen, prebuf_deadline, pending_end_ev
            _release_end(pending_end_ev)
            pending_end_ev = None
            pending_buf.clear()
            callbacks.clear()
            cur_gen = -1
            started_gen = False
            prebuf_deadline = 0.0
            with self._state_lock:
                self._is_playing = False

        while self._running:
            with self._state_lock:
                active_gen = self._active_gen_id

            if cur_gen != -1 and cur_gen != active_gen:
                _reset_gen()

            if cur_gen != -1 and (
                started_gen
                or pending_end_ev is not None
                or len(pending_buf) >= self.prebuffer_bytes
                or time.monotonic() >= prebuf_deadline
            ):
                extra_end, should_quit = self._drain_pending_into(cur_gen, pending_buf, callbacks)
                if should_quit:
                    _reset_gen()
                    break
                if extra_end is not None:
                    pending_end_ev = extra_end

                with self._state_lock:
                    still_valid = self._running and cur_gen == self._active_gen_id
                if not still_valid:
                    _reset_gen()
                    continue

                usable = len(pending_buf) - (len(pending_buf) % self.bytes_per_sample)
                if usable > 0:
                    if not started_gen:
                        started_gen = True
                    if callbacks:
                        ts_now = time.time()
                        cbs = list(callbacks)
                        callbacks.clear()
                        for cb in cbs:
                            try:
                                cb(ts_now)
                            except Exception:
                                pass

                    write_failed = False
                    while usable >= self.slice_bytes or (pending_end_ev is not None and usable > 0):
                        with self._state_lock:
                            if not self._running or cur_gen != self._active_gen_id:
                                write_failed = True
                                break

                        take = min(self.slice_bytes, usable) if usable >= self.slice_bytes else usable
                        chunk = bytes(pending_buf[:take])
                        del pending_buf[:take]
                        usable -= take

                        if not self._write_pcm_chunk(chunk, cur_gen, cur_track_offset):
                            write_failed = True
                            break

                        more_end, more_quit = self._drain_pending_into(cur_gen, pending_buf, callbacks)
                        if more_quit:
                            _reset_gen()
                            return
                        if more_end is not None:
                            pending_end_ev = more_end
                        if callbacks:
                            ts_now = time.time()
                            cbs = list(callbacks)
                            callbacks.clear()
                            for cb in cbs:
                                try:
                                    cb(ts_now)
                                except Exception:
                                    pass
                        usable = len(pending_buf) - (len(pending_buf) % self.bytes_per_sample)

                    if write_failed:
                        _reset_gen()
                        continue

                if pending_end_ev is not None:
                    _reset_gen()
                    continue

            wait_timeout = 0.015 if cur_gen != -1 else 0.35
            try:
                item = self._queue.get(timeout=wait_timeout)
            except queue.Empty:
                if cur_gen != -1:
                    with self._state_lock:
                        still_valid = self._running and cur_gen == self._active_gen_id
                    if not still_valid:
                        _reset_gen()
                        continue
                    usable = len(pending_buf) - (len(pending_buf) % self.bytes_per_sample)
                    if usable > 0 and (started_gen or time.monotonic() >= prebuf_deadline):
                        started_gen = True
                        if callbacks:
                            ts_now = time.time()
                            cbs = list(callbacks)
                            callbacks.clear()
                            for cb in cbs:
                                try:
                                    cb(ts_now)
                                except Exception:
                                    pass
                        chunk = bytes(pending_buf[:usable])
                        del pending_buf[:usable]
                        if not self._write_pcm_chunk(chunk, cur_gen, cur_track_offset):
                            _reset_gen()
                    continue

                with self._state_lock:
                    self._is_playing = False
                    last_w = self._last_write_mono
                if last_w > 0.0 and (time.monotonic() - last_w) >= self.IDLE_CLOSE_S:
                    with self._stream_lock:
                        if self._stream is not None:
                            self._close_stream_unlocked(terminate_pa=False)
                continue

            try:
                kind, gen_id, payload, track_offset, on_play = item
                if kind == "quit":
                    _reset_gen()
                    break
                if kind == "wake":
                    continue
                if kind == "end":
                    if cur_gen == gen_id:
                        pending_end_ev = payload
                    else:
                        _release_end(payload)
                    continue
                if kind != "pcm":
                    continue

                with self._state_lock:
                    self._queued_pcm_count = max(0, self._queued_pcm_count - 1)
                    active_gen = self._active_gen_id
                    if gen_id != active_gen:
                        continue
                    self._is_playing = True

                if cur_gen != gen_id:
                    _release_end(pending_end_ev)
                    pending_end_ev = None
                    pending_buf.clear()
                    callbacks.clear()
                    cur_gen = gen_id
                    cur_track_offset = bool(track_offset)
                    started_gen = (self.prebuffer_bytes <= 0)
                    prebuf_deadline = time.monotonic() + self.PREBUFFER_MAX_WAIT_S
                    with self._state_lock:
                        self._is_playing = True

                if payload:
                    pending_buf.extend(payload)
                if callable(on_play):
                    callbacks.append(on_play)

                extra_end, should_quit = self._drain_pending_into(cur_gen, pending_buf, callbacks)
                if should_quit:
                    _reset_gen()
                    break
                if extra_end is not None:
                    pending_end_ev = extra_end
            finally:
                try:
                    self._queue.task_done()
                except ValueError:
                    pass


class FluxTurnHandle:
    def __init__(
        self,
        gen_id: int,
        loop: asyncio.AbstractEventLoop,
        cancel_event: threading.Event,
        speed: float,
        on_audio_chunk=None,
        on_speech_started=None,
        on_interrupted=None,
    ):
        self.gen_id = int(gen_id)
        self._loop = loop
        self.cancel_event = cancel_event
        self.speed = float(speed)
        self.on_audio_chunk = on_audio_chunk
        self.on_speech_started = on_speech_started
        self.on_interrupted = on_interrupted

        self._lock = threading.Lock()
        self._tx_queue = None
        self._prequeue = []
        self._closed = False
        self._interrupt_offset_ms = 0

        self.got_audio = False
        self.completed = False
        self.error_reason = ""
        self.speech_id = ""
        self.total_pcm_bytes = 0
        self.interrupted_info = None
        self.done_event = threading.Event()

    def bind_queue(self, tx_queue: asyncio.Queue):
        with self._lock:
            self._tx_queue = tx_queue
            buffered = list(self._prequeue)
            self._prequeue.clear()
        for item in buffered:
            try:
                tx_queue.put_nowait(item)
            except Exception:
                pass

    def push_text(self, text: str):
        raw = str(text or "")
        if not raw or not raw.strip():
            return
        with self._lock:
            if self._closed or self.cancel_event.is_set():
                return
            q = self._tx_queue
            if q is None:
                self._prequeue.append(("speak", raw))
                return
        try:
            self._loop.call_soon_threadsafe(q.put_nowait, ("speak", raw))
        except Exception:
            pass

    def finish(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            q = self._tx_queue
            if q is None:
                self._prequeue.append(("flush", None))
                return
        try:
            self._loop.call_soon_threadsafe(q.put_nowait, ("flush", None))
        except Exception:
            pass

    def cancel(self, playback_offset_ms: int = 0):
        self.cancel_event.set()
        with self._lock:
            self._closed = True
            self._interrupt_offset_ms = max(0, int(playback_offset_ms))
            q = self._tx_queue
            if q is None:
                self._prequeue.clear()
                self._prequeue.append(("cancel", self._interrupt_offset_ms))
                return
        try:
            self._loop.call_soon_threadsafe(q.put_nowait, ("cancel", self._interrupt_offset_ms))
        except Exception:
            pass

    def is_canceled(self) -> bool:
        return bool(self.cancel_event.is_set())

    def get_interrupt_offset_ms(self) -> int:
        with self._lock:
            return self._interrupt_offset_ms


class DeepgramFluxTtsEngine:
    def __init__(
        self,
        api_key: str = "",
        model: str = DEEPGRAM_TTS_MODEL,
        sample_rate: int = DEEPGRAM_TTS_SAMPLE_RATE,
        speed: float = DEEPGRAM_TTS_SPEED,
        expressivity: int = DEEPGRAM_TTS_EXPRESSIVITY,
        normalize_volume: bool = DEEPGRAM_TTS_NORMALIZE_VOLUME,
        dynamic_speed: bool = DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED,
        keepalive_s: float = DEEPGRAM_TTS_KEEPALIVE_S,
        on_quota_error=None,
        on_transient_failure=None,
        on_success=None,
        on_session_reset=None,
    ):
        self.api_key = (api_key or DEEPGRAM_API_KEY or "").strip()
        self.model = str(model or "flux-vikram-hi").strip()
        self.sample_rate = int(sample_rate)
        self.base_speed = _quantize_speed(speed, self.model)
        self.expressivity = max(-2, min(2, int(expressivity)))
        self.normalize_volume = bool(normalize_volume)
        self.dynamic_speed = bool(dynamic_speed)
        self.keepalive_s = float(keepalive_s)
        self._header_kwarg = _connect_header_kwarg()

        self._on_quota_error = on_quota_error
        self._on_transient_failure = on_transient_failure
        self._on_success = on_success
        self._on_session_reset = on_session_reset

        self._lock = threading.Lock()
        self._loop = None
        self._thread = None
        self._started = False

        self._ws = None
        self._ws_reader_task = None
        self._active_rx_queue = None
        self._ws_connected_at = 0.0
        self._last_ws_activity = 0.0
        self._turn_lock = None
        self._keepalive_task = None
        self._configured_speed = self.base_speed

        self._supports_expressivity = True
        self._supports_speed_param = True
        self._supports_normalize_volume = True
        self._supports_configure_speed = True

        self._active_handle = None
        self._last_interrupted_info = None

    def is_configured(self) -> bool:
        return bool(self.api_key and websockets is not None)

    def get_last_interrupted_info(self) -> dict:
        with self._lock:
            return dict(self._last_interrupted_info) if isinstance(self._last_interrupted_info, dict) else {}

    def _is_conn_alive(self) -> bool:
        if self._ws is None or _is_ws_closed(self._ws):
            return False
        if self._ws_reader_task is not None and self._ws_reader_task.done():
            return False
        return True

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._started and self._loop is not None and not self._loop.is_closed():
                return self._loop
            ready = threading.Event()
            loop_holder = []

            def _runner():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._turn_lock = asyncio.Lock()
                loop_holder.append(loop)
                ready.set()
                try:
                    self._keepalive_task = loop.create_task(self._keepalive_loop())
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

            self._thread = threading.Thread(target=_runner, daemon=True, name="DeepgramFluxTtsLoop")
            self._thread.start()
            ready.wait(timeout=3.0)
            self._loop = loop_holder[0] if loop_holder else None
            self._started = self._loop is not None
            return self._loop

    def _build_ws_url(
        self,
        include_expressivity: bool,
        include_speed: bool,
        include_normalize: bool,
    ) -> str:
        params = [
            ("model", self.model),
            ("encoding", "linear16"),
            ("sample_rate", str(self.sample_rate)),
        ]
        if include_normalize and self.normalize_volume:
            params.append(("normalize_volume", "true"))
        if include_expressivity and self.expressivity != 0:
            params.append(("expressivity", str(self.expressivity)))
        if include_speed and abs(self.base_speed - 1.0) >= 0.01:
            params.append(("speed", f"{self.base_speed:.2f}"))
        return f"{DEEPGRAM_FLUX_TTS_WS_URL}?{urllib.parse.urlencode(params)}"

    async def _ws_reader_loop(self, ws):
        try:
            async for raw_msg in ws:
                self._last_ws_activity = time.monotonic()
                rx_q = self._active_rx_queue
                if rx_q is not None:
                    rx_q.put_nowait(("msg", ws, raw_msg))
        except asyncio.CancelledError:
            return
        except Exception as exc:
            rx_q = self._active_rx_queue
            if rx_q is not None:
                rx_q.put_nowait(("eof", ws, str(exc)))
        else:
            rx_q = self._active_rx_queue
            if rx_q is not None:
                rx_q.put_nowait(("eof", ws, "connection_closed"))

    async def _close_ws_async(self, graceful: bool = True):
        ws = self._ws
        reader = self._ws_reader_task
        self._ws = None
        self._ws_reader_task = None
        self._ws_connected_at = 0.0
        self._last_ws_activity = 0.0

        if ws is not None:
            if graceful and not _is_ws_closed(ws):
                try:
                    await asyncio.wait_for(ws.send(json.dumps({"type": "Close"})), timeout=0.6)
                except Exception:
                    pass
            try:
                await asyncio.wait_for(ws.close(), timeout=1.0)
            except Exception:
                pass

        if reader is not None and not reader.done():
            reader.cancel()
            try:
                await asyncio.gather(reader, return_exceptions=True)
            except Exception:
                pass

    async def _connect_ws_async(self):
        headers = {"Authorization": f"Token {self.api_key}"}
        connect_kwargs = {
            self._header_kwarg: headers,
            "open_timeout": DEEPGRAM_TTS_CONNECT_TIMEOUT,
            "close_timeout": 1.0,
            "ping_interval": None,
            "ping_timeout": None,
            "max_size": 4 * 1024 * 1024,
        }

        attempts = [
            (self._supports_expressivity, self._supports_speed_param, self._supports_normalize_volume),
            (False, self._supports_speed_param, self._supports_normalize_volume),
            (False, False, self._supports_normalize_volume),
            (False, False, False),
        ]

        seen = set()
        last_exc = None
        for use_exp, use_spd, use_norm in attempts:
            combo = (use_exp, use_spd, use_norm)
            if combo in seen:
                continue
            seen.add(combo)
            url = self._build_ws_url(use_exp, use_spd, use_norm)
            try:
                t0 = time.monotonic()
                ws = await websockets.connect(url, **connect_kwargs)
                self._supports_expressivity = use_exp
                self._supports_speed_param = use_spd
                self._supports_normalize_volume = use_norm
                self._ws = ws
                now = time.monotonic()
                self._ws_connected_at = now
                self._last_ws_activity = now
                self._configured_speed = self.base_speed if use_spd else 1.0
                self._ws_reader_task = asyncio.create_task(self._ws_reader_loop(ws))
                if callable(self._on_session_reset):
                    try:
                        self._on_session_reset()
                    except Exception:
                        pass
                conn_ms = int((now - t0) * 1000)
                eff_exp = self.expressivity if use_exp else 0
                logger.info(
                    f"Deepgram Flux TTS [{self.model}] connected ({conn_ms}ms) | "
                    f"sr={self.sample_rate} | exp={eff_exp} | spd={self._configured_speed}"
                )
                return ws
            except Exception as exc:
                last_exc = exc
                code = _extract_ws_status_code(exc)
                if code == 400:
                    continue
                raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Failed to connect to Deepgram Flux TTS")

    async def _ensure_connected_async(self):
        now = time.monotonic()
        if self._ws is not None:
            if not self._is_conn_alive():
                await self._close_ws_async(graceful=False)
            elif (now - self._ws_connected_at) >= DEEPGRAM_TTS_SESSION_MAX_AGE_S:
                logger.info("Deepgram Flux TTS proactive session rollover")
                await self._close_ws_async(graceful=True)
        if self._ws is None:
            await self._connect_ws_async()
        return self._ws

    async def _keepalive_loop(self):
        interval = max(0.03, min(5.0, self.keepalive_s / 4.0))
        while True:
            try:
                await asyncio.sleep(interval)
                if self._ws is None:
                    continue
                if self._turn_lock is not None and self._turn_lock.locked():
                    continue
                now = time.monotonic()
                if not self._is_conn_alive():
                    async with self._turn_lock:
                        if self._ws is not None and not self._is_conn_alive():
                            await self._close_ws_async(graceful=False)
                    continue
                if (now - self._ws_connected_at) >= DEEPGRAM_TTS_SESSION_MAX_AGE_S:
                    async with self._turn_lock:
                        if self._ws is not None and (time.monotonic() - self._ws_connected_at) >= DEEPGRAM_TTS_SESSION_MAX_AGE_S:
                            logger.info("Deepgram Flux TTS idle session rollover")
                            await self._close_ws_async(graceful=True)
                    continue
                if (now - self._last_ws_activity) >= self.keepalive_s:
                    async with self._turn_lock:
                        if self._is_conn_alive():
                            try:
                                pong_waiter = await self._ws.ping()
                                await asyncio.wait_for(pong_waiter, timeout=5.0)
                                self._last_ws_activity = time.monotonic()
                            except Exception:
                                await self._close_ws_async(graceful=False)
            except asyncio.CancelledError:
                return
            except Exception:
                pass

    def prewarm(self):
        if not self.is_configured():
            return
        loop = self._ensure_loop()
        if loop is None:
            return

        async def _do_prewarm():
            async with self._turn_lock:
                if self._is_conn_alive():
                    return
                try:
                    await self._ensure_connected_async()
                except Exception as exc:
                    self._handle_connection_error(exc)

        try:
            asyncio.run_coroutine_threadsafe(_do_prewarm(), loop)
        except Exception:
            pass

    def begin_turn(
        self,
        gen_id: int,
        cancel_event: threading.Event,
        speed: float = None,
        on_audio_chunk=None,
        on_speech_started=None,
        on_interrupted=None,
    ) -> FluxTurnHandle:
        if not self.is_configured():
            return None
        loop = self._ensure_loop()
        if loop is None:
            return None
        eff_speed = _quantize_speed(self.base_speed if speed is None else speed, self.model)
        handle = FluxTurnHandle(
            gen_id=gen_id,
            loop=loop,
            cancel_event=cancel_event,
            speed=eff_speed,
            on_audio_chunk=on_audio_chunk,
            on_speech_started=on_speech_started,
            on_interrupted=on_interrupted,
        )
        with self._lock:
            self._active_handle = handle
        asyncio.run_coroutine_threadsafe(self._run_turn_async(handle), loop)
        return handle

    def interrupt_active_turn(self, playback_offset_ms: int = 0):
        with self._lock:
            handle = self._active_handle
        if handle is not None:
            handle.cancel(playback_offset_ms=playback_offset_ms)

    def reset_connection(self):
        with self._lock:
            loop = self._loop
            started = self._started
        if not started or loop is None or loop.is_closed():
            return

        async def _reset():
            async with self._turn_lock:
                await self._close_ws_async(graceful=True)

        try:
            fut = asyncio.run_coroutine_threadsafe(_reset(), loop)
            fut.result(timeout=2.0)
        except Exception:
            pass

    def shutdown(self):
        self.interrupt_active_turn(0)
        with self._lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
            self._started = False
            self._active_handle = None
        if loop is not None and not loop.is_closed():
            async def _close():
                await self._close_ws_async(graceful=True)
            try:
                fut = asyncio.run_coroutine_threadsafe(_close(), loop)
                fut.result(timeout=1.2)
            except Exception:
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.8)

    def _is_quota_or_auth_error(self, status_code: int, message: str) -> bool:
        if status_code in (401, 402, 403, 429):
            return True
        low = str(message or "").lower()
        return any(kw in low for kw in _QUOTA_ERROR_KEYWORDS)

    def _handle_connection_error(self, exc: Exception):
        code = _extract_ws_status_code(exc)
        msg = str(exc)
        if self._is_quota_or_auth_error(code, msg):
            logger.warning(f"Deepgram Flux TTS auth/quota error ({code or msg[:80]})")
            if callable(self._on_quota_error):
                self._on_quota_error(code, msg)
        else:
            logger.warning(f"Deepgram Flux TTS connection error: {msg}")
            if callable(self._on_transient_failure):
                self._on_transient_failure(msg)

    async def _send_with_retry(self, payload_str: str, allow_reconnect: bool) -> bool:
        if self._is_conn_alive():
            try:
                await self._ws.send(payload_str)
                self._last_ws_activity = time.monotonic()
                return True
            except Exception:
                await self._close_ws_async(graceful=False)
                if not allow_reconnect:
                    return False
        elif not allow_reconnect:
            return False

        try:
            await self._connect_ws_async()
            await self._ws.send(payload_str)
            self._last_ws_activity = time.monotonic()
            return True
        except Exception as exc:
            self._handle_connection_error(exc)
            return False

    async def _run_turn_async(self, handle: FluxTurnHandle):
        tx_queue = asyncio.Queue()
        rx_queue = asyncio.Queue()
        handle.bind_queue(tx_queue)

        try:
            async with self._turn_lock:
                if handle.is_canceled():
                    return

                self._active_rx_queue = rx_queue
                try:
                    try:
                        await self._ensure_connected_async()
                    except Exception as exc:
                        handle.error_reason = str(exc)
                        self._handle_connection_error(exc)
                        return

                    if (
                        self.dynamic_speed
                        and self._supports_configure_speed
                        and abs(handle.speed - self._configured_speed) >= 0.01
                    ):
                        cfg_payload = json.dumps({"type": "Configure", "speed": handle.speed})
                        if await self._send_with_retry(cfg_payload, allow_reconnect=True):
                            self._configured_speed = handle.speed

                    turn_state = {
                        "sent_any_text": False,
                        "flush_sent": False,
                        "flush_sent_at": 0.0,
                        "last_audio_at": 0.0,
                        "flushed_received": False,
                        "metadata_received": False,
                        "interrupted_sent": False,
                        "interrupted_ack": False,
                        "ws_broken": False,
                    }

                    async def _sender():
                        while True:
                            if handle.is_canceled():
                                if turn_state["sent_any_text"] and not turn_state["interrupted_sent"]:
                                    turn_state["interrupted_sent"] = True
                                    offset_ms = handle.get_interrupt_offset_ms()
                                    intr_payload = json.dumps({
                                        "type": "Interrupt",
                                        "playback_offset": int(offset_ms),
                                    })
                                    await self._send_with_retry(intr_payload, allow_reconnect=False)
                                return

                            try:
                                kind, val = await asyncio.wait_for(tx_queue.get(), timeout=0.05)
                            except asyncio.TimeoutError:
                                continue

                            if kind == "cancel":
                                if turn_state["sent_any_text"] and not turn_state["interrupted_sent"]:
                                    turn_state["interrupted_sent"] = True
                                    intr_payload = json.dumps({
                                        "type": "Interrupt",
                                        "playback_offset": int(val or 0),
                                    })
                                    await self._send_with_retry(intr_payload, allow_reconnect=False)
                                return

                            if kind == "speak" and val:
                                speak_payload = json.dumps({"type": "Speak", "text": val})
                                ok = await self._send_with_retry(
                                    speak_payload,
                                    allow_reconnect=not turn_state["sent_any_text"],
                                )
                                if not ok:
                                    turn_state["ws_broken"] = True
                                    handle.error_reason = "send_failed"
                                    return
                                turn_state["sent_any_text"] = True
                                continue

                            if kind == "flush":
                                if not turn_state["sent_any_text"]:
                                    turn_state["flush_sent"] = True
                                    turn_state["flushed_received"] = True
                                    turn_state["metadata_received"] = True
                                    return
                                flush_payload = json.dumps({"type": "Flush"})
                                ok = await self._send_with_retry(flush_payload, allow_reconnect=False)
                                if not ok:
                                    turn_state["ws_broken"] = True
                                    handle.error_reason = "flush_failed"
                                    return
                                turn_state["flush_sent"] = True
                                turn_state["flush_sent_at"] = time.monotonic()
                                return

                    async def _receiver():
                        cancel_deadline = 0.0

                        while True:
                            if turn_state["ws_broken"]:
                                return

                            if turn_state["flush_sent"] and not turn_state["sent_any_text"]:
                                return

                            now = time.monotonic()

                            if handle.is_canceled():
                                if not turn_state["sent_any_text"]:
                                    return
                                if cancel_deadline <= 0.0:
                                    cancel_deadline = now + 0.65
                                if turn_state["interrupted_ack"] or now >= cancel_deadline:
                                    if not turn_state["interrupted_ack"]:
                                        turn_state["ws_broken"] = True
                                    return

                            if (
                                turn_state["flush_sent"]
                                and not handle.got_audio
                                and turn_state["flush_sent_at"] > 0.0
                                and (now - turn_state["flush_sent_at"]) > DEEPGRAM_TTS_FIRST_AUDIO_TIMEOUT
                            ):
                                handle.error_reason = "first_audio_timeout"
                                turn_state["ws_broken"] = True
                                return

                            if (
                                turn_state["flushed_received"]
                                and handle.got_audio
                                and turn_state["last_audio_at"] > 0.0
                                and (now - turn_state["last_audio_at"]) >= 0.85
                            ):
                                return

                            try:
                                ev_kind, ev_ws, raw_msg = await asyncio.wait_for(rx_queue.get(), timeout=0.05)
                            except asyncio.TimeoutError:
                                if not self._is_conn_alive() and not turn_state["metadata_received"]:
                                    turn_state["ws_broken"] = True
                                    return
                                continue

                            if ev_ws is not self._ws:
                                continue

                            if ev_kind == "eof":
                                if not handle.is_canceled() and not turn_state["metadata_received"]:
                                    handle.error_reason = str(raw_msg or "connection_closed")
                                    turn_state["ws_broken"] = True
                                return

                            if isinstance(raw_msg, (bytes, bytearray)):
                                if handle.is_canceled():
                                    continue
                                pcm_bytes = bytes(raw_msg)
                                if pcm_bytes:
                                    handle.got_audio = True
                                    turn_state["last_audio_at"] = time.monotonic()
                                    handle.total_pcm_bytes += len(pcm_bytes)
                                    if callable(handle.on_audio_chunk):
                                        try:
                                            handle.on_audio_chunk(pcm_bytes)
                                        except Exception:
                                            pass
                                continue

                            if not isinstance(raw_msg, str):
                                continue

                            try:
                                payload = json.loads(raw_msg)
                            except Exception:
                                continue

                            msg_type = str(payload.get("type") or "")

                            if msg_type == "SpeechStarted":
                                sid = str(payload.get("speech_id") or "")
                                handle.speech_id = sid
                                if not handle.is_canceled() and callable(handle.on_speech_started):
                                    try:
                                        handle.on_speech_started(sid)
                                    except Exception:
                                        pass
                                continue

                            if msg_type == "Flushed":
                                if not turn_state["flush_sent"]:
                                    continue
                                turn_state["flushed_received"] = True
                                if turn_state["metadata_received"]:
                                    return
                                continue

                            if msg_type == "SpeechMetadata":
                                if turn_state["flush_sent"]:
                                    turn_state["metadata_received"] = True
                                    return
                                continue

                            if msg_type == "SpeechInterrupted":
                                turn_state["interrupted_ack"] = True
                                info = {
                                    "speech_id": str(payload.get("speech_id") or handle.speech_id or ""),
                                    "text_spoken": str(payload.get("text_spoken") or ""),
                                    "text_remaining": str(payload.get("text_remaining") or ""),
                                    "playback_offset_ms": handle.get_interrupt_offset_ms(),
                                    "ts": time.time(),
                                }
                                handle.interrupted_info = info
                                with self._lock:
                                    self._last_interrupted_info = info
                                if callable(handle.on_interrupted):
                                    try:
                                        handle.on_interrupted(info)
                                    except Exception:
                                        pass
                                return

                            if msg_type == "ConfigureFailure":
                                self._supports_configure_speed = False
                                desc = str(payload.get("description") or payload.get("err_code") or "ConfigureFailure")
                                logger.warning(f"Deepgram Flux TTS dynamic configure unsupported ({desc}) — disabled for session")
                                continue

                            if msg_type == "Warning":
                                desc = str(payload.get("description") or payload.get("warn_code") or "warning")
                                logger.debug(f"Deepgram Flux TTS warning: {desc}")
                                continue

                            if msg_type == "Error":
                                desc = str(payload.get("description") or payload.get("message") or "Deepgram TTS error")
                                err_code = str(payload.get("err_code") or "")
                                handle.error_reason = f"{err_code}: {desc}".strip(": ")
                                logger.warning(f"Deepgram Flux TTS server error: {handle.error_reason}")
                                if self._is_quota_or_auth_error(0, desc):
                                    if callable(self._on_quota_error):
                                        self._on_quota_error(0, desc)
                                turn_state["ws_broken"] = True
                                return

                    sender_task = asyncio.create_task(_sender())
                    receiver_task = asyncio.create_task(_receiver())

                    await asyncio.gather(sender_task, receiver_task, return_exceptions=True)

                    if turn_state["ws_broken"]:
                        await self._close_ws_async(graceful=False)
                        if not handle.is_canceled() and not handle.got_audio and handle.error_reason:
                            if not self._is_quota_or_auth_error(0, handle.error_reason):
                                if callable(self._on_transient_failure):
                                    self._on_transient_failure(handle.error_reason)
                    elif handle.got_audio and not handle.is_canceled():
                        handle.completed = True
                        if callable(self._on_success):
                            self._on_success()
                finally:
                    self._active_rx_queue = None

        finally:
            with self._lock:
                if self._active_handle is handle:
                    self._active_handle = None
            handle.done_event.set()
