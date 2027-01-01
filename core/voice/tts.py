import asyncio
import json
import os
import re
import threading
import time
import wave
from collections import OrderedDict
from io import BytesIO
from dotenv import load_dotenv

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
import pygame

load_dotenv()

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
    DEEPGRAM_TTS_STREAMING_ENABLED,
    DEEPGRAM_TTS_PREWARM_ENABLED,
    DEEPGRAM_TTS_KEEPALIVE_S,
    EDGE_TTS_VOICE,
)
from core.voice.tts_engines import (
    ContextPacingController,
    DeepgramFluxTtsEngine,
    PcmStreamPlayer,
)

try:
    import edge_tts
    EDGE_TTS_AVAILABLE = True
    logger.info("Edge-TTS fallback ready")
except ImportError:
    EDGE_TTS_AVAILABLE = False
    logger.warning("Edge-TTS not available")

_state_lock = threading.RLock()
_mixer_lock = threading.RLock()
_file_lock = threading.Lock()
_speak_lock = threading.Lock()
_cache_lock = threading.Lock()
_watcher_lock = threading.Lock()

_mixer_ready = False
_sound_supports_mp3 = True
_stop_playback = False
is_speaking = False
_deepgram_cooldown_until = 0.0
_deepgram_consecutive_failures = 0
_edge_cooldown_until = 0.0
_speech_gen_id = 0
_active_cancel_event = None
_start_time = 0.0
_last_spoken_text = ""
_last_spoken_raw_text = ""
_tts_command_watcher_running = False
_tts_command_watcher_started = False
_last_sentence_id = 0

TTS_STATUS_FILE = "Data/tts_status.json"
TTS_COMMAND_FILE = "Data/tts_command.json"
TTS_WORD_SYNC_FILE = "Data/tts_word_sync.json"
TTS_QUOTA_STATE_FILE = "Data/tts_quota_state.json"

_DEEPGRAM_COOLDOWN_SECONDS = 900.0
_DEEPGRAM_TRANSIENT_COOLDOWN_SECONDS = 120.0
_EDGE_COOLDOWN_SECONDS = 1800.0
_EDGE_STREAM_TIMEOUT = 7.5
_MAX_CACHE_ITEMS = 32
_MAX_CACHE_TEXT_LEN = 75
_audio_cache = OrderedDict()
_edge_timings_cache = OrderedDict()

EMOJI_PATTERN = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F1E0-\U0001F1FF"
    "\U00002700-\U000027BF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000026FF"
    "\U0001F700-\U0001F77F"
    "\U00002B00-\U00002BFF"
    "\U0001F000-\U0001F02F"
    "]+",
    flags=re.UNICODE,
)

TECH_PRONUNCIATION_RULES = [
    (re.compile(r"\b127\.0\.0\.1:(\d+)\b"), r"localhost port \1"),
    (re.compile(r"\blocalhost:(\d+)\b", re.IGNORECASE), r"localhost port \1"),
    (re.compile(r"\bCtrl\s*\+\s*Shift\s*\+\s*([A-Za-z0-9])\b", re.IGNORECASE), r"control shift \1"),
    (re.compile(r"\bCtrl\s*\+\s*([A-Za-z0-9])\b", re.IGNORECASE), r"control \1"),
    (re.compile(r"\bAlt\s*\+\s*([A-Za-z0-9])\b", re.IGNORECASE), r"alt \1"),
    (re.compile(r"(?<=\w)\.py\b", re.IGNORECASE), " dot pie"),
    (re.compile(r"(?<=\w)\.md\b", re.IGNORECASE), " dot M D"),
    (re.compile(r"(?<=\w)\.jsonl\b", re.IGNORECASE), " dot jason L"),
    (re.compile(r"(?<=\w)\.json\b", re.IGNORECASE), " dot jason"),
    (re.compile(r"(?<=\w)\.env\b", re.IGNORECASE), " dot E N V"),
    (re.compile(r"(?<=\w)\.exe\b", re.IGNORECASE), " dot E X E"),
    (re.compile(r"(?<=\w)\.txt\b", re.IGNORECASE), " dot text"),
    (re.compile(r"(?<=\w)\.csv\b", re.IGNORECASE), " dot C S V"),
    (re.compile(r"(?<=\w)\.table\b", re.IGNORECASE), " dot table"),
    (re.compile(r"\b(\d+(?:\.\d+)?)\s*ms\b"), r"\1 milliseconds"),
    (re.compile(r"\b(?!(?:19|20)\d{2}s\b)(\d+(?:\.\d+)?)\s*s\b"), r"\1 seconds"),
    (re.compile(r"\b(\d+(?:\.\d+)?)\s*GB\b", re.IGNORECASE), r"\1 G B"),
    (re.compile(r"\b(\d+(?:\.\d+)?)\s*MB\b", re.IGNORECASE), r"\1 M B"),
    (re.compile(r"\b(\d+(?:\.\d+)?)\s*KB\b", re.IGNORECASE), r"\1 K B"),
]

SPEAKABLE_CHAR_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]")
LEADING_EMOTION_RE = re.compile(r"^\s*\[([A-Za-z_ -]{2,24})\]\s*")


def _ensure_mixer_ready() -> bool:
    global _mixer_ready
    with _mixer_lock:
        try:
            if pygame.mixer.get_init() is not None:
                _mixer_ready = True
                return True
            pygame.mixer.init(frequency=DEEPGRAM_TTS_SAMPLE_RATE, buffer=2048)
            _mixer_ready = True
            return True
        except Exception as e:
            _mixer_ready = False
            logger.error(f"Fallback mixer init failed: {e}")
            return False


def _reinit_mixer() -> bool:
    global _mixer_ready
    with _mixer_lock:
        try:
            if pygame.mixer.get_init() is not None:
                pygame.mixer.quit()
        except Exception:
            pass
        _mixer_ready = False
    return _ensure_mixer_ready()


def _stop_mixer_playback():
    with _mixer_lock:
        if not _mixer_ready or pygame.mixer.get_init() is None:
            return
        try:
            pygame.mixer.stop()
        except Exception:
            pass
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass


def _has_speakable_content(text: str) -> bool:
    if not text:
        return False
    return bool(SPEAKABLE_CHAR_RE.search(text))


def _atomic_write_json(path: str, payload: dict):
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        for attempt in range(4):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.015)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def _load_quota_state():
    global _deepgram_cooldown_until, _edge_cooldown_until
    try:
        if os.path.exists(TTS_QUOTA_STATE_FILE):
            with open(TTS_QUOTA_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            dg_until = float(data.get("deepgram_cooldown_until", 0.0) or 0.0)
            edge_until = float(data.get("edge_cooldown_until", 0.0) or 0.0)
            with _state_lock:
                if dg_until > now:
                    _deepgram_cooldown_until = dg_until
                if edge_until > now:
                    _edge_cooldown_until = edge_until
    except Exception:
        pass


def _save_quota_state(deepgram_cooldown_until: float = None, edge_cooldown_until: float = None):
    with _state_lock:
        dg_val = _deepgram_cooldown_until if deepgram_cooldown_until is None else float(deepgram_cooldown_until)
        edge_val = _edge_cooldown_until if edge_cooldown_until is None else float(edge_cooldown_until)
    with _file_lock:
        _atomic_write_json(
            TTS_QUOTA_STATE_FILE,
            {
                "deepgram_cooldown_until": float(dg_val),
                "edge_cooldown_until": float(edge_val),
                "ts": time.time(),
            },
        )


def _set_deepgram_cooldown(duration_seconds: float, persist: bool = True):
    global _deepgram_cooldown_until
    with _state_lock:
        until = time.time() + float(duration_seconds)
        if until > _deepgram_cooldown_until:
            _deepgram_cooldown_until = until
        saved_until = _deepgram_cooldown_until
    if persist:
        _save_quota_state(deepgram_cooldown_until=saved_until)


def _on_flux_quota_error(status_code: int, message: str):
    _set_deepgram_cooldown(_DEEPGRAM_COOLDOWN_SECONDS, persist=True)
    logger.warning(
        f"Deepgram Flux TTS quota/auth cooldown active for 15m ({status_code or message[:60]}) — using Edge-TTS fallback"
    )


def _on_flux_transient_failure(message: str):
    global _deepgram_consecutive_failures
    with _state_lock:
        _deepgram_consecutive_failures += 1
        consec = _deepgram_consecutive_failures
    if consec >= 2:
        _set_deepgram_cooldown(_DEEPGRAM_TRANSIENT_COOLDOWN_SECONDS, persist=False)
        logger.warning(
            f"Deepgram Flux TTS failed repeatedly ({message[:80]}) — switching to Edge-TTS fallback for 2m"
        )


def _on_flux_success():
    global _deepgram_consecutive_failures
    with _state_lock:
        _deepgram_consecutive_failures = 0


def _is_deepgram_available() -> bool:
    global _deepgram_cooldown_until
    if not _flux_engine.is_configured():
        return False
    with _state_lock:
        if _deepgram_cooldown_until > 0.0:
            if time.time() >= _deepgram_cooldown_until:
                _deepgram_cooldown_until = 0.0
                return True
            return False
        return True


def _set_edge_cooldown(duration_seconds: float):
    global _edge_cooldown_until
    with _state_lock:
        until = time.time() + float(duration_seconds)
        if until > _edge_cooldown_until:
            _edge_cooldown_until = until
        saved_until = _edge_cooldown_until
    _save_quota_state(edge_cooldown_until=saved_until)


def _is_edge_available() -> bool:
    global _edge_cooldown_until
    if not EDGE_TTS_AVAILABLE:
        return False
    with _state_lock:
        if _edge_cooldown_until > 0.0:
            if time.time() >= _edge_cooldown_until:
                _edge_cooldown_until = 0.0
                return True
            return False
        return True


def _is_canceled(gen_id: int, cancel_event: threading.Event = None) -> bool:
    if cancel_event is not None and cancel_event.is_set():
        return True
    with _state_lock:
        return bool(_stop_playback or gen_id != _speech_gen_id)


def _next_sentence_id() -> int:
    global _last_sentence_id
    with _state_lock:
        _last_sentence_id += 1
        return _last_sentence_id


def _get_cached_audio(cache_key: tuple):
    with _cache_lock:
        if cache_key in _audio_cache:
            _audio_cache.move_to_end(cache_key)
            return _audio_cache[cache_key]
    return None


def _put_cached_audio(cache_key: tuple, audio_bytes: bytes):
    if not audio_bytes:
        return
    with _cache_lock:
        _audio_cache[cache_key] = audio_bytes
        _audio_cache.move_to_end(cache_key)
        while len(_audio_cache) > _MAX_CACHE_ITEMS:
            _audio_cache.popitem(last=False)


def _get_cached_edge_timings(cache_key: str):
    with _cache_lock:
        if cache_key in _edge_timings_cache:
            _edge_timings_cache.move_to_end(cache_key)
            return _edge_timings_cache[cache_key]
    return None


def _put_cached_edge_timings(cache_key: str, word_timings: list):
    if not word_timings:
        return
    with _cache_lock:
        _edge_timings_cache[cache_key] = word_timings
        _edge_timings_cache.move_to_end(cache_key)
        while len(_edge_timings_cache) > _MAX_CACHE_ITEMS:
            _edge_timings_cache.popitem(last=False)


def _compute_weighted_word_timings(sentence: str, duration: float) -> list:
    if not sentence or duration <= 0:
        return []
    words = sentence.split()
    if not words:
        return []
    weights = [len(w) + 2 for w in words]
    total = float(sum(weights))
    if total <= 0:
        return []
    timings = []
    cumulative = 0.0
    for w, wt in zip(words, weights):
        s = cumulative / total * duration
        cumulative += wt
        e = cumulative / total * duration
        timings.append({"w": w, "s": s, "e": e})
    return timings


def _estimate_speech_duration(text: str, speed: float = 1.0) -> float:
    words = len(str(text or "").split())
    chars = len(str(text or ""))
    eff_speed = max(0.7, min(1.3, float(speed or 1.0)))
    base = max(words * 0.34, chars * 0.058, 0.45)
    return base / eff_speed


def _write_word_sync(sentence_id, sentence, audio_start_ts, duration, words, gen_id=None, cancel_event=None):
    with _file_lock:
        if gen_id is not None and _is_canceled(gen_id, cancel_event):
            return
        payload = {
            "active": True,
            "sentence_id": int(sentence_id),
            "sentence": str(sentence),
            "audio_start_ts": float(audio_start_ts),
            "duration": float(duration),
            "words": words,
            "ts": time.time(),
        }
        _atomic_write_json(TTS_WORD_SYNC_FILE, payload)


def _clear_word_sync():
    with _file_lock:
        payload = {"active": False, "ts": time.time()}
        _atomic_write_json(TTS_WORD_SYNC_FILE, payload)


def _write_tts_state():
    with _file_lock:
        with _state_lock:
            payload = {
                "speaking": bool(is_speaking),
                "text": _last_spoken_text,
                "ts": time.time(),
            }
        _atomic_write_json(TTS_STATUS_FILE, payload)


def _strip_bracketed_text(text: str) -> str:
    if not text:
        return ""
    prev = None
    while prev != text and "[" in text and "]" in text:
        prev = text
        text = re.sub(r"\[[^\][\r\n]*\]", " ", text)
    text = re.sub(r"\[.*?\]", " ", text, flags=re.DOTALL)
    text = re.sub(r"[\[\]]", " ", text)
    return text


def _extract_leading_emotion(text: str) -> tuple:
    raw = str(text or "")
    m = LEADING_EMOTION_RE.match(raw)
    if m:
        return m.group(1).strip().lower(), raw[m.end():]
    return "", raw


def _clean_display_text(text: str) -> str:
    if not text:
        return ""
    try:
        text = re.sub(r"```.*?```", " code ", text, flags=re.DOTALL)
        text = re.sub(r"`([^`]*)`", r"\1", text)
        text = re.sub(r"!\[.*?\]\(.*?\)", " ", text)
        text = re.sub(
            r"\[([^\]]*)\]\((?:https?|file|imgpreview|preview)://[^)]*\)",
            r"\1",
            text,
            flags=re.IGNORECASE,
        )
        text = _strip_bracketed_text(text)
        text = re.sub(r"http[s]?://\S+", " link ", text)
        text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"^[\*\-\+]\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\d+\.\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*>\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"(\*\*|~~)", "", text)
        text = re.sub(r"(?<!\w)__|__(?!\w)", "", text)
        text = re.sub(r"(?<=\w)_+(?=\w)", " ", text)
        text = re.sub(r"[\*_]", "", text)
        text = re.sub(r"\|", " ", text)
        text = EMOJI_PATTERN.sub(" ", text)
        text = re.sub(r"[\u200B-\u200F\u202A-\u202E\uFEFF]", "", text)
        text = re.sub(r"[/\\@^~<>]", " ", text)
        text = re.sub(r"\.{4,}", "...", text)
        text = re.sub(r"[!?]{2,}", lambda m: m.group()[0], text)
        text = re.sub(r"[,;:]{2,}", ",", text)
        text = re.sub(r"\(\s*\)", "", text)

        lines = []
        for line in text.splitlines():
            line = re.sub(r"[ \t]+", " ", line).strip()
            if _has_speakable_content(line):
                lines.append(line)
        cleaned = "\n".join(lines)
        return cleaned if _has_speakable_content(cleaned) else ""
    except Exception as e:
        logger.error(f"Display text cleaning error: {e}")
        return text.strip()


def _apply_pronunciation_rules(text: str) -> str:
    if not text:
        return ""
    out = re.sub(r"\s*[—–]\s*", " - ", text)
    for pattern, replacement in TECH_PRONUNCIATION_RULES:
        out = pattern.sub(replacement, out)
    out = re.sub(r"[ \t]+", " ", out).strip()
    return out


def clean_text_for_speech(text: str) -> str:
    display = _clean_display_text(text)
    if not display:
        return ""
    spoken = _apply_pronunciation_rules(display)
    return spoken if _has_speakable_content(spoken) else ""


def _split_by_word_boundary(text: str, max_len: int = 180) -> list:
    words = text.split()
    if not words:
        return []
    chunks = []
    current = words[0]
    for w in words[1:]:
        if len(current) + 1 + len(w) <= max_len:
            current += " " + w
        else:
            if _has_speakable_content(current):
                chunks.append(current)
            if len(w) <= max_len:
                current = w
            else:
                for i in range(0, len(w), max_len):
                    part = w[i:i + max_len]
                    if i + max_len < len(w):
                        if _has_speakable_content(part):
                            chunks.append(part)
                    else:
                        current = part
    if current and _has_speakable_content(current):
        chunks.append(current)
    return chunks


def smart_split_into_sentences(text: str) -> list:
    if not text or not _has_speakable_content(text):
        return []
    try:
        pattern = (
            r"(?<!\bMr)(?<!\bDr)(?<!\bMs)(?<!\bMrs)(?<!\bProf)"
            r"(?<!\bSr)(?<!\bJr)(?<!\bSt)(?<!\bNo)(?<!\bRs)"
            r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)(?<!\bFig)"
            r"(?<=[.!?।\n])\s+"
        )
        raw_sentences = []
        for block in text.splitlines():
            block = block.strip()
            if block:
                raw_sentences.extend(re.split(pattern, block))

        final_chunks = []
        for s in raw_sentences:
            s = s.strip()
            if not _has_speakable_content(s):
                continue
            if not final_chunks and len(s) > 65:
                clause_match = re.match(r"^(.{15,70}?[,;:—])\s+(.+)$", s)
                if clause_match:
                    first_part = clause_match.group(1).strip()
                    rest_part = clause_match.group(2).strip()
                    if _has_speakable_content(first_part) and _has_speakable_content(rest_part):
                        final_chunks.append(first_part)
                        s = rest_part
            if len(s) > 180:
                sub_parts = [sc.strip() for sc in re.split(r"(?<=[,;:])\s+", s) if _has_speakable_content(sc)]
                for sub in sub_parts:
                    if len(sub) > 180:
                        final_chunks.extend(_split_by_word_boundary(sub, 180))
                    else:
                        final_chunks.append(sub)
            else:
                final_chunks.append(s)

        return final_chunks if final_chunks else _split_by_word_boundary(text, 180)
    except Exception as e:
        logger.error(f"Sentence split error: {e}")
        return _split_by_word_boundary(text, 180)


def _try_repair_edge_clock_skew(err: Exception) -> bool:
    try:
        from edge_tts.drm import DRM
        if hasattr(DRM, "handle_client_response_error"):
            DRM.handle_client_response_error(err)
            return True
    except Exception:
        pass
    return False


async def _fetch_edge_tts_audio(
    sentence: str,
    gen_id: int,
    cancel_event: threading.Event,
    rate: str = "+16%",
    pitch: str = "-4Hz",
) -> tuple:
    clean_sentence = _strip_bracketed_text(sentence).strip()
    if not _has_speakable_content(clean_sentence) or _is_canceled(gen_id, cancel_event):
        return b"", None, False

    cache_tuple = ("edge", EDGE_TTS_VOICE, rate, pitch, clean_sentence.lower())
    timings_key = f"{EDGE_TTS_VOICE}|{rate}|{pitch}|{clean_sentence.lower()}"
    if len(clean_sentence) <= _MAX_CACHE_TEXT_LEN:
        cached = _get_cached_audio(cache_tuple)
        if cached:
            return cached, _get_cached_edge_timings(timings_key), False

    saw_403 = False
    for attempt in range(2):
        if _is_canceled(gen_id, cancel_event):
            return b"", None, False

        try:
            communicate = edge_tts.Communicate(
                clean_sentence,
                EDGE_TTS_VOICE,
                rate=rate,
                pitch=pitch,
            )
            audio_bytes = bytearray()
            word_timings = []

            async def _collect_stream():
                async for chunk in communicate.stream():
                    if _is_canceled(gen_id, cancel_event):
                        return False
                    chunk_type = chunk.get("type")
                    if chunk_type == "audio":
                        audio_bytes.extend(chunk["data"])
                    elif chunk_type == "WordBoundary":
                        offset_ticks = int(chunk.get("offset", 0))
                        duration_ticks = int(chunk.get("duration", 0))
                        word_text = chunk.get("text", "")
                        if word_text:
                            word_timings.append({
                                "w": word_text,
                                "s": offset_ticks / 10_000_000.0,
                                "e": (offset_ticks + duration_ticks) / 10_000_000.0,
                            })
                return True

            completed = await asyncio.wait_for(_collect_stream(), timeout=_EDGE_STREAM_TIMEOUT)
            if not completed or _is_canceled(gen_id, cancel_event):
                return b"", None, False

            result = bytes(audio_bytes)
            if result and len(result) >= 100:
                if len(clean_sentence) <= _MAX_CACHE_TEXT_LEN:
                    _put_cached_audio(cache_tuple, result)
                    if word_timings:
                        _put_cached_edge_timings(timings_key, word_timings)
                return result, (word_timings if word_timings else None), False
        except Exception as e:
            if _is_canceled(gen_id, cancel_event):
                return b"", None, False
            if "403" in str(e):
                repaired = _try_repair_edge_clock_skew(e)
                if attempt == 0 and repaired and not _is_canceled(gen_id, cancel_event):
                    await asyncio.sleep(0.15)
                    continue
                saw_403 = True
                logger.warning("Edge-TTS returned 403 (blocked/clock-skew)")
                break
            if attempt == 0 and not _is_canceled(gen_id, cancel_event):
                await asyncio.sleep(0.15)
                continue
            logger.error(f"Edge-TTS failed: {e}")

    return b"", None, saw_403


def _detect_audio_format(chunk: bytes) -> str:
    if not chunk or len(chunk) < 4:
        return ""
    if chunk[:4] == b"RIFF" and len(chunk) >= 12 and chunk[8:12] == b"WAVE":
        return "wav"
    if chunk[:4] == b"OggS":
        return "ogg"
    if chunk[:3] == b"ID3" or (chunk[0] == 0xFF and (chunk[1] & 0xE0) == 0xE0):
        return "mp3"
    return ""


def _get_wav_duration(chunk: bytes) -> float:
    try:
        with wave.open(BytesIO(chunk), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0 and frames > 0:
                return frames / float(rate)
    except Exception:
        pass
    return 0.0


def _estimate_chunk_duration(chunk: bytes, word_timings: list, sentence: str) -> float:
    if word_timings:
        try:
            last_end = float(word_timings[-1].get("e", 0.0) or 0.0)
            if last_end > 0.05:
                return last_end + 0.08
        except Exception:
            pass
    if chunk:
        if _detect_audio_format(chunk) == "wav":
            wav_dur = _get_wav_duration(chunk)
            if wav_dur > 0.05:
                return wav_dur
        else:
            est = len(chunk) / 6000.0
            if est > 0.15:
                return est
    words = len(sentence.split()) if sentence else 1
    return max(0.4, words * 0.32)


def _play_chunk_on_mixer(
    chunk: bytes,
    sentence: str,
    word_timings: list,
    gen_id: int,
    cancel_event: threading.Event,
    clock,
) -> bool:
    global _sound_supports_mp3

    if _is_canceled(gen_id, cancel_event):
        return False

    if not _ensure_mixer_ready():
        return False

    audio_fmt = _detect_audio_format(chunk)
    sound = None

    if audio_fmt != "mp3" or _sound_supports_mp3:
        with _mixer_lock:
            if _is_canceled(gen_id, cancel_event):
                return False
            try:
                sound = pygame.mixer.Sound(BytesIO(chunk))
            except Exception:
                sound = None
                if audio_fmt == "mp3":
                    _sound_supports_mp3 = False

    if _is_canceled(gen_id, cancel_event):
        return False

    if sound is not None:
        try:
            duration = float(sound.get_length())
        except Exception:
            duration = 0.0
        if duration <= 0.05:
            duration = _estimate_chunk_duration(chunk, word_timings, sentence)
        if not word_timings and duration > 0 and sentence:
            word_timings = _compute_weighted_word_timings(sentence, duration)

        try:
            with _mixer_lock:
                if _is_canceled(gen_id, cancel_event):
                    return False
                channel = sound.play()
                if channel is None:
                    pygame.mixer.stop()
                    channel = sound.play()
                if channel is None:
                    raise RuntimeError("No free mixer channel")
                audio_start = time.time()

            if word_timings and sentence:
                _write_word_sync(
                    _next_sentence_id(),
                    sentence,
                    audio_start,
                    duration,
                    word_timings,
                    gen_id,
                    cancel_event,
                )

            while True:
                if _is_canceled(gen_id, cancel_event):
                    _stop_mixer_playback()
                    return False
                with _mixer_lock:
                    if not _mixer_ready or pygame.mixer.get_init() is None:
                        busy = False
                    else:
                        try:
                            busy = bool(channel.get_busy())
                        except Exception:
                            busy = False
                if not busy:
                    break
                clock.tick(60)
            return True
        except Exception as e:
            logger.warning(f"Sound.play fallback to music stream: {e}")

    for attempt in range(2):
        if _is_canceled(gen_id, cancel_event):
            return False
        try:
            duration = _estimate_chunk_duration(chunk, word_timings, sentence)
            if not word_timings and duration > 0 and sentence:
                word_timings = _compute_weighted_word_timings(sentence, duration)

            with _mixer_lock:
                if _is_canceled(gen_id, cancel_event):
                    return False
                buf = BytesIO(chunk)
                if audio_fmt:
                    try:
                        pygame.mixer.music.load(buf, audio_fmt)
                    except TypeError:
                        buf.seek(0)
                        pygame.mixer.music.load(buf)
                else:
                    pygame.mixer.music.load(buf)
                pygame.mixer.music.play()
                audio_start = time.time()

            if word_timings and sentence:
                _write_word_sync(
                    _next_sentence_id(),
                    sentence,
                    audio_start,
                    duration,
                    word_timings,
                    gen_id,
                    cancel_event,
                )

            while True:
                if _is_canceled(gen_id, cancel_event):
                    _stop_mixer_playback()
                    return False
                with _mixer_lock:
                    if not _mixer_ready or pygame.mixer.get_init() is None:
                        busy = False
                    else:
                        try:
                            busy = bool(pygame.mixer.music.get_busy())
                        except Exception:
                            busy = False
                if not busy:
                    break
                clock.tick(60)
            return True
        except Exception as e:
            if attempt == 0 and not _is_canceled(gen_id, cancel_event):
                _reinit_mixer()
                continue
            logger.error(f"Edge-TTS audio playback failed: {e}")
            return False

    return False


def _speak_via_edge_fallback(
    display_text: str,
    spoken_text: str,
    profile: dict,
    gen_id: int,
    cancel_event: threading.Event,
    started_at: float,
) -> bool:
    if not _is_edge_available() or _is_canceled(gen_id, cancel_event):
        return False

    display_chunks = smart_split_into_sentences(display_text)
    if not display_chunks:
        return False

    rate = profile.get("edge_rate", "+16%")
    pitch = profile.get("edge_pitch", "-4Hz")
    clock = pygame.time.Clock()
    loop = asyncio.new_event_loop()
    first_audio = True
    played_any = False

    try:
        for disp_chunk in display_chunks:
            if _is_canceled(gen_id, cancel_event):
                break
            spoken_chunk = _apply_pronunciation_rules(disp_chunk)
            if not _has_speakable_content(spoken_chunk):
                continue

            audio_bytes, word_timings, saw_403 = loop.run_until_complete(
                _fetch_edge_tts_audio(spoken_chunk, gen_id, cancel_event, rate=rate, pitch=pitch)
            )
            if saw_403:
                _set_edge_cooldown(_EDGE_COOLDOWN_SECONDS)
                break
            if not audio_bytes or _is_canceled(gen_id, cancel_event):
                continue

            if first_audio:
                logger.info(f"First audio (Edge-TTS fallback) in {time.time() - started_at:.2f}s")
                first_audio = False

            if _play_chunk_on_mixer(audio_bytes, disp_chunk, word_timings, gen_id, cancel_event, clock):
                played_any = True
    except Exception as e:
        if not _is_canceled(gen_id, cancel_event):
            logger.error(f"Edge-TTS fallback execution failed: {e}")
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

    return played_any


def _wrap_pcm_as_wav(pcm_bytes: bytes, sample_rate: int) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _play_cached_flux_pcm(
    pcm_bytes: bytes,
    display_text: str,
    gen_id: int,
    cancel_event: threading.Event,
    started_at: float,
) -> bool:
    if not pcm_bytes or _is_canceled(gen_id, cancel_event):
        return False

    duration = len(pcm_bytes) / float(DEEPGRAM_TTS_SAMPLE_RATE * 2)
    timings = _compute_weighted_word_timings(display_text, duration)

    if _pcm_player.available and _pcm_player.prepare():
        _pcm_player.begin_generation(gen_id)

        def _on_play(ts_now: float):
            logger.info(f"First audio (Flux cache) in {ts_now - started_at:.2f}s")
            if timings and display_text:
                _write_word_sync(_next_sentence_id(), display_text, ts_now, duration, timings, gen_id, cancel_event)

        _pcm_player.enqueue_pcm(gen_id, pcm_bytes, track_session_offset=False, on_play=_on_play)
        drain_ev = _pcm_player.mark_turn_end(gen_id)
        while not drain_ev.wait(timeout=0.05):
            if _is_canceled(gen_id, cancel_event):
                _pcm_player.stop_now()
                return False
        return not _is_canceled(gen_id, cancel_event)

    wav_bytes = _wrap_pcm_as_wav(pcm_bytes, DEEPGRAM_TTS_SAMPLE_RATE)
    clock = pygame.time.Clock()
    return _play_chunk_on_mixer(wav_bytes, display_text, timings, gen_id, cancel_event, clock)


def _speak_via_flux(
    display_text: str,
    spoken_text: str,
    profile: dict,
    gen_id: int,
    cancel_event: threading.Event,
    started_at: float,
) -> bool:
    if not _is_deepgram_available() or _is_canceled(gen_id, cancel_event):
        return False

    speed = float(profile.get("speed", DEEPGRAM_TTS_SPEED))
    cache_eligible = len(spoken_text) <= _MAX_CACHE_TEXT_LEN
    cache_key = ("flux", DEEPGRAM_TTS_MODEL, DEEPGRAM_TTS_SAMPLE_RATE, round(speed, 2), spoken_text.lower())

    if cache_eligible:
        cached_pcm = _get_cached_audio(cache_key)
        if cached_pcm:
            return _play_cached_flux_pcm(cached_pcm, display_text, gen_id, cancel_event, started_at)

    use_pcm_stream = _pcm_player.available and _pcm_player.prepare()
    if use_pcm_stream:
        _pcm_player.begin_generation(gen_id)

    recorded_pcm = bytearray() if (cache_eligible or not use_pcm_stream) else None
    first_audio_logged = {"done": False}
    est_duration = _estimate_speech_duration(display_text, speed=speed)
    word_timings = _compute_weighted_word_timings(display_text, est_duration)

    def _on_first_play(ts_now: float):
        if first_audio_logged["done"]:
            return
        first_audio_logged["done"] = True
        logger.info(f"First audio (Deepgram Flux {DEEPGRAM_TTS_MODEL}) in {ts_now - started_at:.2f}s")
        if word_timings and display_text:
            _write_word_sync(_next_sentence_id(), display_text, ts_now, est_duration, word_timings, gen_id, cancel_event)

    def _on_audio_chunk(pcm_chunk: bytes):
        if _is_canceled(gen_id, cancel_event):
            return
        if recorded_pcm is not None:
            recorded_pcm.extend(pcm_chunk)
        if use_pcm_stream:
            cb = _on_first_play if not first_audio_logged["done"] else None
            _pcm_player.enqueue_pcm(gen_id, pcm_chunk, track_session_offset=True, on_play=cb)

    def _on_interrupted(info: dict):
        logger.info(
            f"Flux barge-in confirmed | offset={info.get('playback_offset_ms', 0)}ms | "
            f"spoken='{str(info.get('text_spoken', ''))[:60]}'"
        )

    handle = _flux_engine.begin_turn(
        gen_id=gen_id,
        cancel_event=cancel_event,
        speed=speed,
        on_audio_chunk=_on_audio_chunk,
        on_interrupted=_on_interrupted,
    )
    if handle is None:
        return False

    handle.push_text(spoken_text)
    handle.finish()

    while not handle.done_event.wait(timeout=0.05):
        if _is_canceled(gen_id, cancel_event):
            offset_ms = _pcm_player.stop_now() if use_pcm_stream else 0
            handle.cancel(playback_offset_ms=offset_ms)
            handle.done_event.wait(timeout=0.7)
            return True

    if _is_canceled(gen_id, cancel_event):
        return True

    if not handle.got_audio:
        return False

    if use_pcm_stream:
        drain_ev = _pcm_player.mark_turn_end(gen_id)
        while not drain_ev.wait(timeout=0.05):
            if _is_canceled(gen_id, cancel_event):
                offset_ms = _pcm_player.stop_now()
                handle.cancel(playback_offset_ms=offset_ms)
                return True
    elif recorded_pcm:
        wav_bytes = _wrap_pcm_as_wav(bytes(recorded_pcm), DEEPGRAM_TTS_SAMPLE_RATE)
        real_dur = len(recorded_pcm) / float(DEEPGRAM_TTS_SAMPLE_RATE * 2)
        real_timings = _compute_weighted_word_timings(display_text, real_dur)
        clock = pygame.time.Clock()
        _play_chunk_on_mixer(wav_bytes, display_text, real_timings, gen_id, cancel_event, clock)

    if cache_eligible and recorded_pcm and len(recorded_pcm) >= 1000 and not _is_canceled(gen_id, cancel_event):
        _put_cached_audio(cache_key, bytes(recorded_pcm))

    return True


class TTSStreamSession:
    def __init__(self, context: str = "", mood: str = ""):
        self.context = str(context or "").strip()
        self.mood = str(mood or "").strip().lower()
        self._lock = threading.Lock()
        self._started = False
        self._finished = False
        self._canceled = False
        self._spoke_any = False
        self._tag_resolved = False
        self._tag_buffer = ""
        self._pending_buffer = ""
        self._full_raw_parts = []
        self._full_display_parts = []
        self._clause_queue = []
        self._clause_event = threading.Event()
        self._worker_thread = None
        self._gen_id = 0
        self._cancel_event = threading.Event()
        self._profile = None
        self._started_at = 0.0

    def was_spoken(self) -> bool:
        with self._lock:
            return bool(self._spoke_any and not self._canceled)

    def push_token(self, token: str):
        if not token:
            return
        with self._lock:
            if self._finished or self._canceled:
                return
            self._full_raw_parts.append(token)
            text = token

            if not self._tag_resolved:
                self._tag_buffer += text
                stripped = self._tag_buffer.lstrip()
                if stripped.startswith("["):
                    close_idx = stripped.find("]")
                    if close_idx == -1 and len(stripped) < 28:
                        return
                    if close_idx != -1:
                        emo, rest = _extract_leading_emotion(self._tag_buffer)
                        if emo and not self.mood:
                            self.mood = emo
                        self._pending_buffer += rest
                    else:
                        self._pending_buffer += self._tag_buffer
                    self._tag_buffer = ""
                    self._tag_resolved = True
                elif stripped:
                    self._pending_buffer += self._tag_buffer
                    self._tag_buffer = ""
                    self._tag_resolved = True
                else:
                    return
            else:
                self._pending_buffer += text

            chunks = self._extract_ready_chunks_unlocked(flush_all=False)

        for ch in chunks:
            self._enqueue_chunk(ch)

    def _extract_ready_chunks_unlocked(self, flush_all: bool = False) -> list:
        out = []
        buf = self._pending_buffer

        while buf:
            if "```" in buf:
                parts = buf.split("```", 1)
                if parts[0].strip():
                    out.append(parts[0])
                rest = parts[1]
                end_fence = rest.find("```")
                if end_fence != -1:
                    out.append(" code ")
                    buf = rest[end_fence + 3:]
                    continue
                if flush_all:
                    out.append(" code ")
                    buf = ""
                else:
                    self._pending_buffer = "```" + rest
                    return out

            m_punc = re.search(r"(?:\.{3}|[.!?।,;:])\s+|\n+", buf)
            if m_punc and buf[:m_punc.end()].strip():
                out.append(buf[:m_punc.end()])
                buf = buf[m_punc.end():]
                continue

            if len(buf) >= 24:
                last_sp = buf.rfind(" ")
                if last_sp > 0 and len(buf[:last_sp].split()) >= 5:
                    out.append(buf[:last_sp + 1])
                    buf = buf[last_sp + 1:]
                    continue

            if flush_all:
                out.append(buf)
                buf = ""
            break

        self._pending_buffer = buf
        return out

    def _enqueue_chunk(self, raw_chunk: str):
        display_cl = _clean_display_text(raw_chunk)
        if not display_cl:
            return
        spoken_cl = _apply_pronunciation_rules(display_cl)
        if not _has_speakable_content(spoken_cl):
            return

        start_worker = False
        with self._lock:
            if self._canceled:
                return
            self._full_display_parts.append(display_cl)
            self._clause_queue.append((display_cl, spoken_cl))
            self._spoke_any = True
            if not self._started:
                self._started = True
                start_worker = True
        self._clause_event.set()

        if start_worker:
            self._begin_worker()

    def _begin_worker(self):
        global _stop_playback, is_speaking, _start_time, _speech_gen_id
        global _last_spoken_text, _last_spoken_raw_text, _active_cancel_event

        with _state_lock:
            prev_event = _active_cancel_event
            _speech_gen_id += 1
            self._gen_id = _speech_gen_id
            _active_cancel_event = self._cancel_event
            _stop_playback = False
            is_speaking = True
            _start_time = time.time()
            self._started_at = _start_time

        if prev_event is not None:
            prev_event.set()
        _pcm_player.stop_now(new_gen_id=self._gen_id)
        _stop_mixer_playback()

        self._profile = _pacing_controller.compute_turn_profile(
            emotion=self.mood,
            context=self.context,
        )

        self._worker_thread = threading.Thread(
            target=self._stream_worker,
            daemon=True,
            name="TTSStreamSessionWorker",
        )
        self._worker_thread.start()

    def finish(self, wait: bool = False):
        with self._lock:
            if self._finished or self._canceled:
                return
            self._finished = True
            if not self._tag_resolved and self._tag_buffer:
                emo, rest = _extract_leading_emotion(self._tag_buffer)
                if emo and not self.mood:
                    self.mood = emo
                self._pending_buffer += rest
                self._tag_buffer = ""
                self._tag_resolved = True
            chunks = self._extract_ready_chunks_unlocked(flush_all=True)

        for ch in chunks:
            self._enqueue_chunk(ch)
        self._clause_event.set()

        if wait and self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join()

    def cancel(self):
        with self._lock:
            self._canceled = True
            self._finished = True
            was_started = self._started
            gen_id = self._gen_id
        self._cancel_event.set()
        self._clause_event.set()
        if was_started:
            with _state_lock:
                if _speech_gen_id == gen_id:
                    offset_ms = _pcm_player.stop_now()
                    _flux_engine.interrupt_active_turn(playback_offset_ms=offset_ms)
                    _stop_mixer_playback()

    def _stream_worker(self):
        global is_speaking, _last_spoken_text, _last_spoken_raw_text, _active_cancel_event

        gen_id = self._gen_id
        cancel_event = self._cancel_event
        profile = self._profile or _pacing_controller.compute_turn_profile(emotion=self.mood, context=self.context)
        speed = float(profile.get("speed", DEEPGRAM_TTS_SPEED))

        with _speak_lock:
            if _is_canceled(gen_id, cancel_event):
                return

            _write_tts_state()
            logger.info(f"TTS live stream started | model={DEEPGRAM_TTS_MODEL} | speed={speed}")

            flux_ok = False
            all_display_clauses = []
            all_spoken_clauses = []
            sent_chunks_count = 0

            try:
                use_flux = _is_deepgram_available() and _pcm_player.available and _pcm_player.prepare()
                if use_flux:
                    _pcm_player.begin_generation(gen_id)
                    first_audio_flag = {"done": False}
                    pending_sync_clauses = []
                    sync_lock = threading.Lock()

                    def _emit_sync_on_play(ts_now: float):
                        if not first_audio_flag["done"]:
                            first_audio_flag["done"] = True
                            logger.info(f"First audio (Flux live stream) in {ts_now - self._started_at:.2f}s")
                        with sync_lock:
                            if not pending_sync_clauses:
                                return
                            joined = " ".join(pending_sync_clauses).strip()
                            pending_sync_clauses.clear()
                        if joined:
                            est_d = _estimate_speech_duration(joined, speed=speed)
                            timings = _compute_weighted_word_timings(joined, est_d)
                            if timings:
                                _write_word_sync(_next_sentence_id(), joined, ts_now, est_d, timings, gen_id, cancel_event)

                    def _on_audio_chunk(pcm_chunk: bytes):
                        if _is_canceled(gen_id, cancel_event):
                            return
                        cb = _emit_sync_on_play if not first_audio_flag["done"] else None
                        _pcm_player.enqueue_pcm(gen_id, pcm_chunk, track_session_offset=True, on_play=cb)

                    handle = _flux_engine.begin_turn(
                        gen_id=gen_id,
                        cancel_event=cancel_event,
                        speed=speed,
                        on_audio_chunk=_on_audio_chunk,
                    )

                    if handle is not None:
                        while True:
                            if _is_canceled(gen_id, cancel_event):
                                offset_ms = _pcm_player.stop_now()
                                handle.cancel(playback_offset_ms=offset_ms)
                                handle.done_event.wait(timeout=0.7)
                                flux_ok = True
                                break

                            batch = []
                            done_receiving = False
                            with self._lock:
                                if self._clause_queue:
                                    batch = list(self._clause_queue)
                                    self._clause_queue.clear()
                                done_receiving = self._finished
                                if not batch and not done_receiving:
                                    self._clause_event.clear()

                            for disp_cl, spoken_cl in batch:
                                all_display_clauses.append(disp_cl)
                                all_spoken_clauses.append(spoken_cl)
                                with sync_lock:
                                    pending_sync_clauses.append(disp_cl)
                                wire_text = f" {spoken_cl}" if sent_chunks_count > 0 else spoken_cl
                                handle.push_text(wire_text)
                                sent_chunks_count += 1

                            if done_receiving and not batch:
                                handle.finish()
                                while not handle.done_event.wait(timeout=0.05):
                                    if _is_canceled(gen_id, cancel_event):
                                        offset_ms = _pcm_player.stop_now()
                                        handle.cancel(playback_offset_ms=offset_ms)
                                        handle.done_event.wait(timeout=0.7)
                                        break
                                if handle.got_audio and not _is_canceled(gen_id, cancel_event):
                                    drain_ev = _pcm_player.mark_turn_end(gen_id)
                                    while not drain_ev.wait(timeout=0.05):
                                        if _is_canceled(gen_id, cancel_event):
                                            offset_ms = _pcm_player.stop_now()
                                            handle.cancel(playback_offset_ms=offset_ms)
                                            break
                                    flux_ok = True
                                elif _is_canceled(gen_id, cancel_event):
                                    flux_ok = True
                                break

                            if not batch:
                                self._clause_event.wait(timeout=0.1)

                if not flux_ok and not _is_canceled(gen_id, cancel_event):
                    while True:
                        with self._lock:
                            if self._clause_queue:
                                for d_cl, s_cl in self._clause_queue:
                                    all_display_clauses.append(d_cl)
                                    all_spoken_clauses.append(s_cl)
                                self._clause_queue.clear()
                            if self._finished or self._canceled:
                                break
                            self._clause_event.clear()
                        self._clause_event.wait(timeout=0.1)

                    if all_display_clauses and not _is_canceled(gen_id, cancel_event):
                        full_disp = " ".join(all_display_clauses)
                        full_spk = " ".join(all_spoken_clauses)
                        _speak_via_edge_fallback(full_disp, full_spk, profile, gen_id, cancel_event, self._started_at)

                if all_display_clauses:
                    full_disp = " ".join(all_display_clauses).strip()
                    full_raw = "".join(self._full_raw_parts).strip()
                    with _state_lock:
                        if _speech_gen_id == gen_id:
                            _last_spoken_text = full_disp
                            _last_spoken_raw_text = full_raw or full_disp
                    if not _is_canceled(gen_id, cancel_event):
                        _pacing_controller.record_assistant_turn(full_disp, mood=self.mood)
            finally:
                cancel_event.set()
                with _state_lock:
                    is_current = _speech_gen_id == gen_id
                    if is_current:
                        is_speaking = False
                        if _active_cancel_event is cancel_event:
                            _active_cancel_event = None
                if is_current:
                    _write_tts_state()
                    _clear_word_sync()


def create_stream_session(context: str = "", mood: str = "") -> TTSStreamSession:
    return TTSStreamSession(context=context, mood=mood)


def set_conversation_context(user_text: str = "", mood: str = ""):
    _pacing_controller.update_context(user_text=user_text, mood=mood)


def get_last_interrupted_speech() -> dict:
    return _flux_engine.get_last_interrupted_info()


def prewarm_tts():
    if DEEPGRAM_TTS_PREWARM_ENABLED and _is_deepgram_available():
        _flux_engine.prewarm()


def is_currently_speaking() -> bool:
    with _state_lock:
        return bool(is_speaking)


def respeak_last():
    with _state_lock:
        last_text = _last_spoken_raw_text or _last_spoken_text
    if last_text and last_text.strip():
        threading.Thread(target=speak, args=(last_text,), daemon=True).start()


def stop_speaking():
    global _stop_playback, is_speaking, _speech_gen_id, _active_cancel_event
    logger.debug("Stopping TTS playback")
    with _state_lock:
        _speech_gen_id += 1
        new_gen_id = _speech_gen_id
        _stop_playback = True
        is_speaking = False
        prev_event = _active_cancel_event
        _active_cancel_event = None

    if prev_event is not None:
        prev_event.set()

    offset_ms = _pcm_player.stop_now(new_gen_id=new_gen_id)
    _flux_engine.interrupt_active_turn(playback_offset_ms=offset_ms)
    _stop_mixer_playback()
    _write_tts_state()
    _clear_word_sync()


def speak(text: str, context: str = ""):
    global _stop_playback, is_speaking, _start_time, _speech_gen_id
    global _last_spoken_text, _last_spoken_raw_text, _active_cancel_event

    if not text:
        return

    emotion, body_raw = _extract_leading_emotion(text)
    display_text = _clean_display_text(body_raw)
    if not display_text:
        return

    spoken_text = _apply_pronunciation_rules(display_text)
    if not _has_speakable_content(spoken_text):
        return

    if not _pcm_player.available and not _ensure_mixer_ready():
        logger.info(f"TTS text-only: {display_text}")
        return

    cancel_event = threading.Event()
    with _state_lock:
        prev_event = _active_cancel_event
        _speech_gen_id += 1
        current_gen_id = _speech_gen_id
        _active_cancel_event = cancel_event
        _stop_playback = False
        is_speaking = True
        _last_spoken_text = display_text
        _last_spoken_raw_text = text
        _start_time = time.time()
        started_at = _start_time

    if prev_event is not None:
        prev_event.set()

    offset_ms = _pcm_player.stop_now(new_gen_id=current_gen_id)
    _flux_engine.interrupt_active_turn(playback_offset_ms=offset_ms)
    _stop_mixer_playback()

    profile = _pacing_controller.compute_turn_profile(
        emotion=emotion,
        text=display_text,
        context=context,
    )

    with _speak_lock:
        if _is_canceled(current_gen_id, cancel_event):
            return

        _write_tts_state()
        logger.info(
            f"TTS speaking | chars={len(spoken_text)} | mood={profile['emotion']} | speed={profile['speed']}"
        )

        try:
            spoken_ok = _speak_via_flux(
                display_text=display_text,
                spoken_text=spoken_text,
                profile=profile,
                gen_id=current_gen_id,
                cancel_event=cancel_event,
                started_at=started_at,
            )

            if not spoken_ok and not _is_canceled(current_gen_id, cancel_event):
                spoken_ok = _speak_via_edge_fallback(
                    display_text=display_text,
                    spoken_text=spoken_text,
                    profile=profile,
                    gen_id=current_gen_id,
                    cancel_event=cancel_event,
                    started_at=started_at,
                )

            if spoken_ok and not _is_canceled(current_gen_id, cancel_event):
                _pacing_controller.record_assistant_turn(display_text, mood=profile["emotion"])
            elif not spoken_ok and not _is_canceled(current_gen_id, cancel_event):
                logger.warning("TTS output skipped: both Deepgram Flux and Edge-TTS unavailable")
        finally:
            cancel_event.set()
            with _state_lock:
                is_current = _speech_gen_id == current_gen_id
                if is_current:
                    is_speaking = False
                    if _active_cancel_event is cancel_event:
                        _active_cancel_event = None
            if is_current:
                _write_tts_state()
                _clear_word_sync()


def _tts_command_watcher_loop():
    global _tts_command_watcher_running
    _tts_command_watcher_running = True
    processing_file = f"{TTS_COMMAND_FILE}.{os.getpid()}.processing"
    while _tts_command_watcher_running:
        try:
            if os.path.exists(processing_file):
                try:
                    os.remove(processing_file)
                except Exception:
                    pass

            if os.path.exists(TTS_COMMAND_FILE):
                renamed = False
                try:
                    os.rename(TTS_COMMAND_FILE, processing_file)
                    renamed = True
                except (OSError, FileNotFoundError):
                    renamed = False

                if renamed:
                    data = None
                    try:
                        with open(processing_file, "r", encoding="utf-8") as f:
                            data = json.load(f)
                    except Exception:
                        data = None

                    try:
                        os.remove(processing_file)
                    except Exception:
                        pass

                    if isinstance(data, dict):
                        action = str(data.get("action", "")).strip()
                        cmd_ts = float(data.get("ts", 0.0) or 0.0)
                        if action == "stop":
                            with _state_lock:
                                current_start = _start_time
                            if cmd_ts <= 0.0 or current_start <= 0.0 or cmd_ts >= current_start:
                                stop_speaking()
                        elif action == "respeak":
                            respeak_last()
        except Exception:
            pass
        time.sleep(0.10)


def _start_command_watcher():
    global _tts_command_watcher_started
    with _watcher_lock:
        if _tts_command_watcher_started:
            return
        _tts_command_watcher_started = True
        threading.Thread(
            target=_tts_command_watcher_loop,
            daemon=True,
            name="TTSCommandWatcher",
        ).start()


def reinit_audio_output() -> bool:
    if is_currently_speaking():
        return True
    acquired = _speak_lock.acquire(blocking=False)
    if not acquired:
        return True
    try:
        if is_currently_speaking():
            return True
        _flux_engine.reset_connection()
        ok = _pcm_player.reinit()
        if _mixer_ready:
            _reinit_mixer()
        if DEEPGRAM_TTS_PREWARM_ENABLED and _is_deepgram_available():
            _flux_engine.prewarm()
        if ok:
            logger.info("TTS audio output and Deepgram Flux session refreshed after system resume.")
        return ok
    finally:
        _speak_lock.release()


def cleanup_temp():
    global _tts_command_watcher_running, _mixer_ready
    _tts_command_watcher_running = False
    stop_speaking()
    _flux_engine.shutdown()
    _pcm_player.shutdown()
    with _mixer_lock:
        if _mixer_ready or pygame.mixer.get_init() is not None:
            try:
                pygame.mixer.quit()
            except Exception:
                pass
        _mixer_ready = False


_pacing_controller = ContextPacingController(
    model_name=DEEPGRAM_TTS_MODEL,
    base_speed=DEEPGRAM_TTS_SPEED,
    base_expressivity=DEEPGRAM_TTS_EXPRESSIVITY,
    enabled=DEEPGRAM_TTS_CONTEXT_ENABLED,
    dynamic_speed=DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED,
)

_pcm_player = PcmStreamPlayer(sample_rate=DEEPGRAM_TTS_SAMPLE_RATE)

_flux_engine = DeepgramFluxTtsEngine(
    api_key=DEEPGRAM_API_KEY,
    model=DEEPGRAM_TTS_MODEL,
    sample_rate=DEEPGRAM_TTS_SAMPLE_RATE,
    speed=DEEPGRAM_TTS_SPEED,
    expressivity=DEEPGRAM_TTS_EXPRESSIVITY,
    normalize_volume=DEEPGRAM_TTS_NORMALIZE_VOLUME,
    dynamic_speed=DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED,
    keepalive_s=DEEPGRAM_TTS_KEEPALIVE_S,
    on_quota_error=_on_flux_quota_error,
    on_transient_failure=_on_flux_transient_failure,
    on_success=_on_flux_success,
    on_session_reset=_pcm_player.reset_session_offset,
)

os.makedirs("Data", exist_ok=True)
_load_quota_state()
_write_tts_state()
_start_command_watcher()

if DEEPGRAM_TTS_PREWARM_ENABLED and _is_deepgram_available():
    _flux_engine.prewarm()

if _pcm_player.available:
    logger.info(
        f"TTS ready | primary=Deepgram Flux ({DEEPGRAM_TTS_MODEL}@{DEEPGRAM_TTS_SAMPLE_RATE}Hz) | "
        f"fallback=Edge-TTS ({EDGE_TTS_VOICE})"
    )
elif _ensure_mixer_ready():
    logger.info(
        f"TTS ready (mixer output) | primary=Deepgram Flux ({DEEPGRAM_TTS_MODEL}@{DEEPGRAM_TTS_SAMPLE_RATE}Hz) | "
        f"fallback=Edge-TTS ({EDGE_TTS_VOICE})"
    )


if __name__ == "__main__":
    speak("[cheerful] नमस्ते, boss! System अब पूरी तरह live है... सब कुछ smooth चल रहा है।")
    time.sleep(0.35)
    speak("[calm] अच्छा, मैंने 48 kilohertz audio और clean streaming flow दोनों set कर दिए हैं।")
    time.sleep(0.35)
    speak("[focused] चलो, बताओ... आज पहला काम क्या शुरू करें?")
    cleanup_temp()
