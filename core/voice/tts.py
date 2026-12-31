import os
import re
import time
import wave
import asyncio
import threading
import queue
import requests
import base64
from io import BytesIO
from collections import OrderedDict
import json
from requests.adapters import HTTPAdapter
from dotenv import load_dotenv

os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = "hide"
import pygame

load_dotenv()

from core.logger.logger import logger
from core.brain.config import EDGE_TTS_VOICE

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
_http_session_lock = threading.Lock()
_shared_http_session = None

_audio_output_available = False
_sound_supports_mp3 = True
_stop_playback = False
is_speaking = False
_tts_limit_reached = False
_sarvam_cooldown_until = 0.0
_sarvam_consecutive_failures = 0
_edge_cooldown_until = 0.0
_speech_gen_id = 0
_active_cancel_event = None
_active_queue = None
_start_time = 0.0
_last_spoken_text = ""
_tts_command_watcher_running = False
_tts_command_watcher_started = False
_last_sentence_id = 0

TTS_API_KEY = os.getenv("TTS_API_KEY")
TTS_ENDPOINT = os.getenv("TTS_ENDPOINT")

TTS_STATUS_FILE = "Data/tts_status.json"
TTS_COMMAND_FILE = "Data/tts_command.json"
TTS_WORD_SYNC_FILE = "Data/tts_word_sync.json"
TTS_QUOTA_STATE_FILE = "Data/tts_quota_state.json"

_SARVAM_COOLDOWN_SECONDS = 900.0
_SARVAM_TRANSIENT_COOLDOWN_SECONDS = 120.0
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
    flags=re.UNICODE
)

TECH_PRONUNCIATION_RULES = [
    (re.compile(r'\b127\.0\.0\.1:(\d+)\b'), r'localhost port \1'),
    (re.compile(r'\blocalhost:(\d+)\b', re.IGNORECASE), r'localhost port \1'),
    (re.compile(r'\bCtrl\s*\+\s*Shift\s*\+\s*([A-Za-z0-9])\b', re.IGNORECASE), r'control shift \1'),
    (re.compile(r'\bCtrl\s*\+\s*([A-Za-z0-9])\b', re.IGNORECASE), r'control \1'),
    (re.compile(r'\bAlt\s*\+\s*([A-Za-z0-9])\b', re.IGNORECASE), r'alt \1'),
    (re.compile(r'(?<=\w)\.py\b', re.IGNORECASE), ' dot pie'),
    (re.compile(r'(?<=\w)\.md\b', re.IGNORECASE), ' dot M D'),
    (re.compile(r'(?<=\w)\.jsonl\b', re.IGNORECASE), ' dot jason L'),
    (re.compile(r'(?<=\w)\.json\b', re.IGNORECASE), ' dot jason'),
    (re.compile(r'(?<=\w)\.env\b', re.IGNORECASE), ' dot E N V'),
    (re.compile(r'(?<=\w)\.exe\b', re.IGNORECASE), ' dot E X E'),
    (re.compile(r'(?<=\w)\.txt\b', re.IGNORECASE), ' dot text'),
    (re.compile(r'(?<=\w)\.csv\b', re.IGNORECASE), ' dot C S V'),
    (re.compile(r'(?<=\w)\.table\b', re.IGNORECASE), ' dot table'),
    (re.compile(r'\b(\d+(?:\.\d+)?)\s*ms\b'), r'\1 milliseconds'),
    (re.compile(r'\b(?!(?:19|20)\d{2}s\b)(\d+(?:\.\d+)?)\s*s\b'), r'\1 seconds'),
    (re.compile(r'\b(\d+(?:\.\d+)?)\s*GB\b', re.IGNORECASE), r'\1 G B'),
    (re.compile(r'\b(\d+(?:\.\d+)?)\s*MB\b', re.IGNORECASE), r'\1 M B'),
    (re.compile(r'\b(\d+(?:\.\d+)?)\s*KB\b', re.IGNORECASE), r'\1 K B'),
]

SPEAKABLE_CHAR_RE = re.compile(r'[A-Za-z0-9\u0900-\u097F]')


def _ensure_mixer_ready() -> bool:
    global _audio_output_available
    with _mixer_lock:
        try:
            if pygame.mixer.get_init() is not None:
                _audio_output_available = True
                return True
            pygame.mixer.init(frequency=24000, buffer=2048)
            _audio_output_available = True
            return True
        except Exception as e:
            _audio_output_available = False
            logger.error(f"Audio init failed: {e}. Running in text-only mode.")
            return False


def _reinit_mixer() -> bool:
    global _audio_output_available
    with _mixer_lock:
        try:
            pygame.mixer.quit()
        except Exception:
            pass
        _audio_output_available = False
        return _ensure_mixer_ready()


def _stop_mixer_playback():
    with _mixer_lock:
        if not _audio_output_available or pygame.mixer.get_init() is None:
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
    global _tts_limit_reached, _sarvam_cooldown_until, _edge_cooldown_until
    try:
        if os.path.exists(TTS_QUOTA_STATE_FILE):
            with open(TTS_QUOTA_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            cooldown_until = float(data.get("cooldown_until", 0.0) or 0.0)
            edge_until = float(data.get("edge_cooldown_until", 0.0) or 0.0)
            with _state_lock:
                if cooldown_until > now:
                    _sarvam_cooldown_until = cooldown_until
                    _tts_limit_reached = True
                if edge_until > now:
                    _edge_cooldown_until = edge_until
    except Exception:
        pass


def _save_quota_state(cooldown_until: float = None, edge_cooldown_until: float = None):
    with _state_lock:
        sarvam_val = _sarvam_cooldown_until if cooldown_until is None else float(cooldown_until)
        edge_val = _edge_cooldown_until if edge_cooldown_until is None else float(edge_cooldown_until)
    with _file_lock:
        _atomic_write_json(
            TTS_QUOTA_STATE_FILE,
            {
                "cooldown_until": float(sarvam_val),
                "edge_cooldown_until": float(edge_val),
                "ts": time.time(),
            }
        )


def _set_sarvam_cooldown(duration_seconds: float):
    global _tts_limit_reached, _sarvam_cooldown_until
    with _state_lock:
        until = time.time() + float(duration_seconds)
        if until > _sarvam_cooldown_until:
            _sarvam_cooldown_until = until
        _tts_limit_reached = True
        saved_until = _sarvam_cooldown_until
    if duration_seconds >= _SARVAM_COOLDOWN_SECONDS:
        _save_quota_state(cooldown_until=saved_until)


def _is_sarvam_available() -> bool:
    global _tts_limit_reached, _sarvam_cooldown_until
    if not TTS_API_KEY or not TTS_ENDPOINT:
        return False
    with _state_lock:
        if _tts_limit_reached:
            if time.time() >= _sarvam_cooldown_until:
                _tts_limit_reached = False
                _sarvam_cooldown_until = 0.0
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


def _create_http_session() -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=0)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"Connection": "keep-alive", "Content-Type": "application/json"})
    return session


def _get_shared_http_session() -> requests.Session:
    global _shared_http_session
    with _http_session_lock:
        if _shared_http_session is None:
            _shared_http_session = _create_http_session()
        return _shared_http_session


def _close_shared_http_session():
    global _shared_http_session
    with _http_session_lock:
        if _shared_http_session is not None:
            try:
                _shared_http_session.close()
            except Exception:
                pass
            _shared_http_session = None


def _get_cached_audio(engine_name: str, text_chunk: str):
    if len(text_chunk) > _MAX_CACHE_TEXT_LEN:
        return None
    key = (engine_name, text_chunk.lower().strip())
    with _cache_lock:
        if key in _audio_cache:
            _audio_cache.move_to_end(key)
            return _audio_cache[key]
    return None


def _put_cached_audio(engine_name: str, text_chunk: str, audio_bytes: bytes):
    if not audio_bytes or len(text_chunk) > _MAX_CACHE_TEXT_LEN:
        return
    key = (engine_name, text_chunk.lower().strip())
    with _cache_lock:
        _audio_cache[key] = audio_bytes
        _audio_cache.move_to_end(key)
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
            "ts": time.time()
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
                "ts": time.time()
            }
        _atomic_write_json(TTS_STATUS_FILE, payload)


def respeak_last():
    with _state_lock:
        last_text = _last_spoken_text
    if last_text and last_text.strip():
        threading.Thread(target=speak, args=(last_text,), daemon=True).start()


def is_currently_speaking():
    with _state_lock:
        return bool(is_speaking)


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
            name="TTSCommandWatcher"
        ).start()


def _strip_bracketed_text(text: str) -> str:
    if not text:
        return ""
    prev = None
    while prev != text and "[" in text and "]" in text:
        prev = text
        text = re.sub(r'\[[^\][\r\n]*\]', ' ', text)
    text = re.sub(r'\[.*?\]', ' ', text, flags=re.DOTALL)
    text = re.sub(r'[\[\]]', ' ', text)
    return text


def clean_text_for_speech(text: str) -> str:
    if not text:
        return ""
    try:
        text = re.sub(r'```.*?```', ' code ', text, flags=re.DOTALL)
        text = re.sub(r'`([^`]*)`', r'\1', text)
        text = re.sub(r'!\[.*?\]\(.*?\)', ' ', text)
        text = re.sub(r'\[([^\]]*)\]\((?:https?|file|imgpreview|preview)://[^)]*\)', r'\1', text, flags=re.IGNORECASE)
        text = _strip_bracketed_text(text)
        text = re.sub(r'http[s]?://\S+', ' link ', text)

        for pattern, replacement in TECH_PRONUNCIATION_RULES:
            text = pattern.sub(replacement, text)

        text = re.sub(r'^#{1,6}\s*', '', text, flags=re.MULTILINE)
        text = re.sub(r'^[\*\-\+]\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'^\d+\.\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'^\s*>\s*', '', text, flags=re.MULTILINE)
        text = re.sub(r'(\*\*|~~)', '', text)
        text = re.sub(r'(?<!\w)__|__(?!\w)', '', text)
        text = re.sub(r'(?<=\w)_+(?=\w)', ' ', text)
        text = re.sub(r'[\*_]', '', text)
        text = re.sub(r'\|', ' ', text)
        text = EMOJI_PATTERN.sub(' ', text)
        text = re.sub(r'[\u200B-\u200F\u202A-\u202E\uFEFF]', '', text)
        text = re.sub(r'[/\\@^~<>]', ' ', text)
        text = re.sub(r'\.{3,}', '.', text)
        text = re.sub(r'[!?]{2,}', lambda m: m.group()[0], text)
        text = re.sub(r'[,;:]{2,}', ',', text)
        text = re.sub(r'\(\s*\)', '', text)

        lines = []
        for line in text.splitlines():
            line = re.sub(r'[ \t]+', ' ', line).strip()
            if _has_speakable_content(line):
                lines.append(line)
        cleaned = "\n".join(lines)
        return cleaned if _has_speakable_content(cleaned) else ""
    except Exception as e:
        logger.error(f"Text cleaning error: {e}")
        return text.strip()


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
            r'(?<!\bMr)(?<!\bDr)(?<!\bMs)(?<!\bMrs)(?<!\bProf)'
            r'(?<!\bSr)(?<!\bJr)(?<!\bSt)(?<!\bNo)(?<!\bRs)'
            r'(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)(?<!\bFig)'
            r'(?<=[.!?\n])\s+'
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
                clause_match = re.match(r'^(.{15,70}?[,;:—])\s+(.+)$', s)
                if clause_match:
                    first_part = clause_match.group(1).strip()
                    rest_part = clause_match.group(2).strip()
                    if _has_speakable_content(first_part) and _has_speakable_content(rest_part):
                        final_chunks.append(first_part)
                        s = rest_part

            if len(s) > 180:
                sub_parts = [sc.strip() for sc in re.split(r'(?<=[,;:])\s+', s) if _has_speakable_content(sc)]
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


def stop_speaking():
    global _stop_playback, is_speaking, _speech_gen_id, _active_cancel_event, _active_queue
    logger.debug("Stopping TTS playback")
    with _state_lock:
        _speech_gen_id += 1
        _stop_playback = True
        is_speaking = False
        prev_event = _active_cancel_event
        prev_queue = _active_queue
        _active_cancel_event = None
        _active_queue = None

    if prev_event is not None:
        prev_event.set()
    if prev_queue is not None:
        try:
            prev_queue.put_nowait((0, None, "", None))
        except Exception:
            pass

    _stop_mixer_playback()
    _write_tts_state()
    _clear_word_sync()


def _try_repair_edge_clock_skew(err: Exception) -> bool:
    try:
        from edge_tts.drm import DRM
        if hasattr(DRM, "handle_client_response_error"):
            DRM.handle_client_response_error(err)
            return True
    except Exception:
        pass
    return False


async def _fetch_edge_tts_fallback(sentence: str, gen_id: int, cancel_event: threading.Event) -> tuple:
    clean_sentence = _strip_bracketed_text(sentence).strip()
    if not _has_speakable_content(clean_sentence) or _is_canceled(gen_id, cancel_event):
        return b"", None, False

    cache_key = clean_sentence.lower().strip()
    cached = _get_cached_audio("edge", clean_sentence)
    if cached:
        cached_timings = _get_cached_edge_timings(cache_key)
        return cached, cached_timings, False

    saw_403 = False
    for attempt in range(2):
        if _is_canceled(gen_id, cancel_event):
            return b"", None, False

        try:
            communicate = edge_tts.Communicate(
                clean_sentence, EDGE_TTS_VOICE, rate='+18%', pitch='-4Hz'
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
                                "e": (offset_ticks + duration_ticks) / 10_000_000.0
                            })
                return True

            completed = await asyncio.wait_for(_collect_stream(), timeout=_EDGE_STREAM_TIMEOUT)
            if not completed or _is_canceled(gen_id, cancel_event):
                return b"", None, False

            result = bytes(audio_bytes)
            if result:
                _put_cached_audio("edge", clean_sentence, result)
                if word_timings:
                    _put_cached_edge_timings(cache_key, word_timings)
                return result, (word_timings if word_timings else None), False
        except Exception as e:
            if _is_canceled(gen_id, cancel_event):
                return b"", None, False
            err_str = str(e)
            if "403" in err_str:
                saw_403 = True
                _try_repair_edge_clock_skew(e)
                logger.warning("Edge-TTS returned 403 (blocked/clock-skew) — switching to Google TTS fallback")
                break
            if attempt == 0 and not _is_canceled(gen_id, cancel_event):
                await asyncio.sleep(0.15)
                continue
            logger.error(f"Edge-TTS failed: {e}")

    return b"", None, saw_403


def _fetch_google_tts_fallback(http_session: requests.Session, sentence: str, gen_id: int, cancel_event: threading.Event) -> list:
    clean_sentence = _strip_bracketed_text(sentence).strip()
    if not _has_speakable_content(clean_sentence) or _is_canceled(gen_id, cancel_event):
        return []

    sub_chunks = _split_by_word_boundary(clean_sentence, 160)
    results = []
    try:
        for part in sub_chunks:
            if _is_canceled(gen_id, cancel_event):
                return []
            cached = _get_cached_audio("gtts", part)
            if cached:
                results.append((part, cached))
                continue
            resp = http_session.get(
                "https://translate.googleapis.com/translate_tts",
                params={
                    "ie": "UTF-8",
                    "client": "tw-ob",
                    "tl": "hi",
                    "q": part,
                },
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                    )
                },
                timeout=(2.5, 5.0),
            )
            if _is_canceled(gen_id, cancel_event):
                return []
            if resp.status_code == 200 and resp.content and len(resp.content) >= 100:
                audio = resp.content
                _put_cached_audio("gtts", part, audio)
                results.append((part, audio))
            else:
                return []
        return results
    except Exception as e:
        if not _is_canceled(gen_id, cancel_event):
            logger.error(f"Google TTS fallback failed: {e}")
        return []


def _producer_thread(
    sentences: list,
    gen_id: int,
    utterance_queue: queue.Queue,
    cancel_event: threading.Event,
    producer_done: threading.Event
):
    global _sarvam_consecutive_failures

    sarvam_count = 0
    edge_count = 0
    gtts_count = 0
    failed_count = 0
    edge_loop = None
    sarvam_failed_in_session = False
    sarvam_timeouts_in_session = 0
    edge_blocked_in_session = False
    http_session = _get_shared_http_session()

    try:
        for raw_sentence in sentences:
            if _is_canceled(gen_id, cancel_event):
                break

            sentence = _strip_bracketed_text(raw_sentence).strip()
            if not _has_speakable_content(sentence):
                continue

            audio_data = None
            word_timings = None

            if not sarvam_failed_in_session and _is_sarvam_available():
                cached = _get_cached_audio("sarvam", sentence)
                if cached:
                    audio_data = cached
                    sarvam_count += 1
                else:
                    payload = {
                        "inputs": [sentence],
                        "target_language_code": "hi-IN",
                        "speaker": "aditya_hi_conversational",
                        "model": "bulbul:v4-flash",
                        "pace": 1.25,
                        "speech_sample_rate": 24000
                    }

                    try:
                        response = http_session.post(
                            TTS_ENDPOINT,
                            json=payload,
                            headers={"api-subscription-key": TTS_API_KEY},
                            timeout=(2.5, 6.5)
                        )

                        if _is_canceled(gen_id, cancel_event):
                            break

                        if response.status_code == 200:
                            body = response.json()
                            audios = body.get("audios")
                            if audios and audios[0]:
                                decoded = base64.b64decode(audios[0])
                                if decoded and len(decoded) >= 100:
                                    audio_data = decoded
                                    _put_cached_audio("sarvam", sentence, audio_data)
                                    sarvam_count += 1
                                    sarvam_timeouts_in_session = 0
                                    with _state_lock:
                                        _sarvam_consecutive_failures = 0
                            if not audio_data:
                                with _state_lock:
                                    _sarvam_consecutive_failures += 1
                                    consec = _sarvam_consecutive_failures
                                if consec >= 2:
                                    sarvam_failed_in_session = True
                                    _set_sarvam_cooldown(_SARVAM_TRANSIENT_COOLDOWN_SECONDS)
                                    logger.warning(
                                        "Sarvam returned 200 without valid audio repeatedly — switching to fallback for 2m"
                                    )
                                else:
                                    logger.warning(
                                        "Sarvam returned 200 without valid audio — falling back for this chunk"
                                    )
                        else:
                            body_lower = ""
                            try:
                                body_lower = response.text.lower()
                            except Exception:
                                pass

                            quota_phrases = (
                                "rate limit", "quota", "exceed", "expired",
                                "unauthorized", "subscription", "insufficient",
                                "credits", "forbidden", "payment"
                            )
                            is_quota_or_auth = (
                                response.status_code in (401, 402, 403, 429)
                                or any(kw in body_lower for kw in quota_phrases)
                            )

                            if is_quota_or_auth:
                                sarvam_failed_in_session = True
                                _set_sarvam_cooldown(_SARVAM_COOLDOWN_SECONDS)
                                logger.warning(
                                    f"Sarvam quota/auth error {response.status_code} — switching to fallback for 15m"
                                )
                            elif response.status_code == 400:
                                logger.warning(
                                    "Sarvam TTS validation error 400 — falling back for this chunk"
                                )
                            else:
                                sarvam_failed_in_session = True
                                with _state_lock:
                                    _sarvam_consecutive_failures += 1
                                    consec = _sarvam_consecutive_failures
                                if consec >= 2:
                                    _set_sarvam_cooldown(_SARVAM_TRANSIENT_COOLDOWN_SECONDS)
                                    logger.warning(
                                        f"Sarvam error {response.status_code} (repeated) — switching to fallback for 2m"
                                    )
                                else:
                                    logger.warning(
                                        f"Sarvam TTS error {response.status_code} — falling back"
                                    )
                    except requests.exceptions.Timeout as e:
                        if _is_canceled(gen_id, cancel_event):
                            break
                        sarvam_timeouts_in_session += 1
                        if sarvam_timeouts_in_session >= 2:
                            sarvam_failed_in_session = True
                        logger.warning(f"Sarvam TTS timeout ({e}) — falling back for this chunk")
                    except Exception as e:
                        if _is_canceled(gen_id, cancel_event):
                            break
                        sarvam_failed_in_session = True
                        with _state_lock:
                            _sarvam_consecutive_failures += 1
                            consec = _sarvam_consecutive_failures
                        if consec >= 2:
                            _set_sarvam_cooldown(_SARVAM_TRANSIENT_COOLDOWN_SECONDS)
                            logger.warning(f"Sarvam request failed repeatedly ({e}) — switching to fallback for 2m")
                        else:
                            logger.warning(f"Sarvam TTS request failed ({e}) — falling back")

            if (
                not audio_data
                and not edge_blocked_in_session
                and _is_edge_available()
                and not _is_canceled(gen_id, cancel_event)
            ):
                try:
                    if edge_loop is None:
                        edge_loop = asyncio.new_event_loop()
                    audio_data, word_timings, saw_403 = edge_loop.run_until_complete(
                        _fetch_edge_tts_fallback(sentence, gen_id, cancel_event)
                    )
                    if saw_403:
                        edge_blocked_in_session = True
                        _set_edge_cooldown(_EDGE_COOLDOWN_SECONDS)
                    if audio_data:
                        edge_count += 1
                except Exception as e:
                    if not _is_canceled(gen_id, cancel_event):
                        logger.error(f"Edge-TTS execution failed: {e}")
                    audio_data = None
                    word_timings = None

            if not audio_data and not _is_canceled(gen_id, cancel_event):
                gtts_parts = _fetch_google_tts_fallback(http_session, sentence, gen_id, cancel_event)
                if gtts_parts:
                    gtts_count += 1
                    for part_text, part_audio in gtts_parts:
                        if _is_canceled(gen_id, cancel_event):
                            break
                        if part_audio and len(part_audio) >= 100:
                            utterance_queue.put((gen_id, part_audio, part_text, None))
                    continue

            if _is_canceled(gen_id, cancel_event):
                break

            if audio_data and len(audio_data) >= 100:
                utterance_queue.put((gen_id, audio_data, sentence, word_timings))
            else:
                failed_count += 1

        logger.info(
            f"TTS producer done | sarvam={sarvam_count} edge={edge_count} gtts={gtts_count} failed={failed_count}"
        )
    finally:
        producer_done.set()
        try:
            utterance_queue.put_nowait((gen_id, None, "", None))
        except Exception:
            pass
        if edge_loop is not None:
            try:
                pending = asyncio.all_tasks(edge_loop)
                for task in pending:
                    task.cancel()
                if pending:
                    edge_loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                edge_loop.run_until_complete(edge_loop.shutdown_asyncgens())
            except Exception:
                pass
            try:
                edge_loop.close()
            except Exception:
                pass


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


def _estimate_duration(chunk: bytes, word_timings: list, sentence: str) -> float:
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
    clock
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
            duration = _estimate_duration(chunk, word_timings, sentence)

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
                    cancel_event
                )

            while True:
                if _is_canceled(gen_id, cancel_event):
                    _stop_mixer_playback()
                    return False
                with _mixer_lock:
                    if not _audio_output_available or pygame.mixer.get_init() is None:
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
            duration = _estimate_duration(chunk, word_timings, sentence)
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
                    cancel_event
                )

            while True:
                if _is_canceled(gen_id, cancel_event):
                    _stop_mixer_playback()
                    return False
                with _mixer_lock:
                    if not _audio_output_available or pygame.mixer.get_init() is None:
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
            logger.error(f"Audio playback failed completely: {e}")
            return False

    return False


def _consumer_thread(
    gen_id: int,
    utterance_queue: queue.Queue,
    cancel_event: threading.Event,
    producer_done: threading.Event
):
    first_chunk = True
    clock = pygame.time.Clock()
    last_activity_ts = time.time()

    while not _is_canceled(gen_id, cancel_event):
        try:
            item = utterance_queue.get(timeout=0.4)
            last_activity_ts = time.time()
        except queue.Empty:
            if _is_canceled(gen_id, cancel_event):
                break
            if producer_done.is_set() and utterance_queue.empty():
                break
            if (time.time() - last_activity_ts) > 25.0:
                logger.warning("Consumer timed out waiting for producer audio")
                cancel_event.set()
                break
            continue

        sentence = ""
        word_timings = None
        if isinstance(item, tuple):
            if len(item) == 4:
                item_gen_id, chunk, sentence, word_timings = item
            elif len(item) == 2:
                item_gen_id, chunk = item
            else:
                item_gen_id, chunk = gen_id, item
        else:
            item_gen_id, chunk = gen_id, item

        if item_gen_id != gen_id or _is_canceled(gen_id, cancel_event):
            try:
                utterance_queue.task_done()
            except ValueError:
                pass
            continue

        if chunk is None:
            try:
                utterance_queue.task_done()
            except ValueError:
                pass
            break

        if not chunk or len(chunk) < 100:
            try:
                utterance_queue.task_done()
            except ValueError:
                pass
            continue

        if first_chunk:
            with _state_lock:
                started_at = _start_time
            reaction_time = time.time() - started_at
            logger.info(f"First audio in {reaction_time:.2f}s")
            first_chunk = False

        _play_chunk_on_mixer(chunk, sentence, word_timings, gen_id, cancel_event, clock)
        last_activity_ts = time.time()

        try:
            utterance_queue.task_done()
        except ValueError:
            pass


def speak(text: str):
    global _stop_playback, is_speaking, _start_time, _speech_gen_id, _last_spoken_text
    global _active_cancel_event, _active_queue

    if not text:
        return

    cleaned = clean_text_for_speech(text)
    if not cleaned:
        return

    sentences = smart_split_into_sentences(cleaned)
    if not sentences:
        return

    if not _ensure_mixer_ready():
        logger.info(f"TTS text-only: {cleaned}")
        return

    cancel_event = threading.Event()
    utterance_queue = queue.Queue()

    with _state_lock:
        prev_event = _active_cancel_event
        prev_queue = _active_queue
        _speech_gen_id += 1
        current_gen_id = _speech_gen_id
        _active_cancel_event = cancel_event
        _active_queue = utterance_queue
        _stop_playback = False
        is_speaking = True
        _last_spoken_text = cleaned
        _start_time = time.time()

    if prev_event is not None:
        prev_event.set()
    if prev_queue is not None:
        try:
            prev_queue.put_nowait((0, None, "", None))
        except Exception:
            pass

    _stop_mixer_playback()

    with _speak_lock:
        if _is_canceled(current_gen_id, cancel_event):
            return

        _write_tts_state()
        logger.info(f"TTS speaking | sentences={len(sentences)} chars={len(cleaned)}")

        producer_done = threading.Event()
        try:
            producer = threading.Thread(
                target=_producer_thread,
                args=(sentences, current_gen_id, utterance_queue, cancel_event, producer_done),
                daemon=True
            )
            producer.start()
            _consumer_thread(current_gen_id, utterance_queue, cancel_event, producer_done)
        finally:
            cancel_event.set()
            with _state_lock:
                is_current = (_speech_gen_id == current_gen_id)
                if is_current:
                    is_speaking = False
                    if _active_cancel_event is cancel_event:
                        _active_cancel_event = None
                    if _active_queue is utterance_queue:
                        _active_queue = None
            if is_current:
                _write_tts_state()
                _clear_word_sync()


def reinit_audio_output() -> bool:
    if is_currently_speaking():
        return True
    acquired = _speak_lock.acquire(blocking=False)
    if not acquired:
        return True
    try:
        if is_currently_speaking():
            return True
        _close_shared_http_session()
        ok = _reinit_mixer()
        if ok:
            logger.info("TTS audio output and HTTP session refreshed after system resume.")
        return ok
    finally:
        _speak_lock.release()


def cleanup_temp():
    global _tts_command_watcher_running, _audio_output_available
    _tts_command_watcher_running = False
    stop_speaking()
    _close_shared_http_session()
    with _mixer_lock:
        if _audio_output_available or pygame.mixer.get_init() is not None:
            try:
                pygame.mixer.quit()
            except Exception:
                pass
        _audio_output_available = False

if _ensure_mixer_ready():
    logger.info("Audio output enabled")

os.makedirs("Data", exist_ok=True)
_load_quota_state()
_write_tts_state()
_start_command_watcher()


if __name__ == "__main__":
    speak("[happy] Namaste boss! System live hai. [thinking] TTS pipeline test ho raha hai.")
    speak("Yeh engine network drops aur [ignore_this] brackets ko handle karta hai. Sab smooth chal raha hai.")