import json
import math
import os
import queue
import re
import shutil
import sys
import threading
import time
import urllib.request
import zipfile
from collections import deque

import pyaudio
from dotenv import load_dotenv
from vosk import KaldiRecognizer, Model as VoskModel, SetLogLevel

try:
    import numpy as np
except Exception:
    np = None

try:
    import webrtcvad
except Exception:
    webrtcvad = None

from core.brain.config import (
    DEEPGRAM_FINALIZE_TIMEOUT,
    STT_FRAME_SAMPLES,
    STT_HIGHPASS_HZ,
    STT_MAX_DURATION_S,
    STT_MAX_WAIT_S,
    STT_MIN_CONFIDENCE,
    STT_MIN_VOICED_S,
    STT_NORMALIZE_DEVANAGARI,
    STT_POST_TTS_GUARD_S,
    STT_PREROLL_MS,
    STT_SAMPLE_RATE,
    USER_NAME,
)
from core.logger.logger import logger
from core.voice import interrupt
from core.voice.stt_engines import (
    AmbientNoiseTracker,
    AudioFrontend,
    DeepgramNova3Streamer,
    HinglishNormalizer,
    SileroVadController,
    SileroVadOnnx,
)
from core.voice.stt_status import update_stt_audio, update_stt_status

try:
    from core.ui.sound_fx import play_ui_sfx
except Exception:
    def play_ui_sfx(cue: str) -> None:
        pass

load_dotenv()
SetLogLevel(-1)

AZURE_SPEECH_KEY = "fake_key_for_ondevice"
AZURE_SPEECH_REGION = "eastasia"
AZURE_KEYWORD_MODEL_PATH = "Data/model/azure/jarvis.table"

update_stt_status("idle", "")

VOSK_MODEL_NAME = "vosk-model-small-en-in-0.4"
VOSK_MODEL_URL = f"https://alphacephei.com/vosk/models/{VOSK_MODEL_NAME}.zip"
VOSK_MODEL_PATH = "Data/model/vosk-model-small"
VOSK_DOWNLOAD_DIR = "Data/model/_download"

MEMORY_DIR_PATH = "Data/jarvis_memory"
LTM_GRAPH_PATH = os.path.join(MEMORY_DIR_PATH, "lifetime_graph.json")
CHAT_HISTORY_PATH = os.path.join(MEMORY_DIR_PATH, "master_chat_history.jsonl")
DAILY_SUMMARIES_PATH = os.path.join(MEMORY_DIR_PATH, "daily_summaries.jsonl")
CUSTOM_VOCAB_PATH = os.path.join(MEMORY_DIR_PATH, "custom_vocab.json")

_WAKE_ONLY_RE = re.compile(
    r"^\s*(?:hey\s+|ok(?:ay)?\s+|हे\s+|ओके\s+)?(?:jarvis|जार्विस|जर्विस)[\s,!.:;।-]*$",
    re.IGNORECASE,
)
_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:hey\s+|ok(?:ay)?\s+|हे\s+|ओके\s+)?(?:jarvis|जार्विस|जर्विस)[\s,!.:;।-]+(.+)$",
    re.IGNORECASE,
)
_WAKE_TAIL_ONLY_RE = re.compile(
    r"^\s*(?:vis|rvis|arvis|jarv)[\s,!.:;।-]*$",
    re.IGNORECASE,
)
_WAKE_TAIL_RE = re.compile(
    r"^\s*(?:vis|rvis|arvis|jarv)[\s,!.:;।-]+(.+)$",
    re.IGNORECASE,
)
_CMD_PUNCT_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥؟،]+")
_ALLOWED_STT_LANGS = frozenset({"en", "hi", "ur"})
_GENERIC_USER_PLACEHOLDERS = frozenset({"", "sir", "user", "boss", "admin", "guest", "owner"})


def download_vosk_model():
    os.makedirs(VOSK_DOWNLOAD_DIR, exist_ok=True)
    zip_path = os.path.join(VOSK_DOWNLOAD_DIR, f"{VOSK_MODEL_NAME}.zip")
    logger.info(f"Downloading Vosk model from {VOSK_MODEL_URL} ...")

    try:
        req = urllib.request.Request(VOSK_MODEL_URL, headers={"User-Agent": "Jarvis-STT/3.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(zip_path, "wb") as out_f:
            total_size = int(resp.headers.get("Content-Length", 0) or 0)
            downloaded = 0
            last_percent = -1
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    percent = min(100, downloaded * 100 // total_size)
                    if percent != last_percent:
                        last_percent = percent
                        filled = int(30 * percent // 100)
                        bar = "█" * filled + "░" * (30 - filled)
                        sys.stdout.write(f"\r  Vosk model download: [{bar}] {percent}%")
                        sys.stdout.flush()

        sys.stdout.write("\n")
        sys.stdout.flush()
        logger.info("Vosk model download complete. Extracting...")

        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extractall(VOSK_DOWNLOAD_DIR)

        extracted_path = os.path.join(VOSK_DOWNLOAD_DIR, VOSK_MODEL_NAME)
        if not os.path.exists(extracted_path):
            for item in os.listdir(VOSK_DOWNLOAD_DIR):
                full = os.path.join(VOSK_DOWNLOAD_DIR, item)
                if os.path.isdir(full) and item.startswith("vosk-model"):
                    extracted_path = full
                    break

        if not os.path.exists(extracted_path):
            raise RuntimeError("Extracted Vosk model folder not found.")

        if os.path.exists(VOSK_MODEL_PATH):
            shutil.rmtree(VOSK_MODEL_PATH)

        os.makedirs(os.path.dirname(VOSK_MODEL_PATH), exist_ok=True)
        shutil.move(extracted_path, VOSK_MODEL_PATH)
        logger.info(f"Vosk model ready at: {VOSK_MODEL_PATH}")

    except Exception as e:
        sys.stdout.write("\n")
        sys.stdout.flush()
        logger.error(f"Failed to download Vosk model: {e}", exc_info=True)
        raise
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except Exception:
                pass
        if os.path.exists(VOSK_DOWNLOAD_DIR):
            try:
                shutil.rmtree(VOSK_DOWNLOAD_DIR)
            except Exception:
                pass


class DynamicVocabularyManager:
    TIER_0_SEEDS = {
        "Jarvis": 4,
        "WhatsApp": 3,
        "Telegram": 3,
        "Gmail": 3,
        "Calendar": 2,
        "YouTube": 3,
        "Google": 2,
        "Chrome": 3,
        "Brave": 3,
        "Notepad": 4,
        "Settings": 3,
        "GitHub": 3,
        "VSCode": 3,
        "Python": 3,
        "Termux": 3,
        "Gemini": 3,
        "Spotify": 3,
    }

    PROTECTED_WORDS = {
        "the", "and", "for", "with", "this", "that", "from", "have", "what",
        "when", "where", "which", "who", "whom", "whose", "why", "how", "can",
        "open", "close", "start", "stop", "run", "make", "create", "delete",
        "remove", "send", "read", "write", "check", "find", "search", "play",
        "pause", "mute", "unmute", "lock", "unlock", "mail", "email", "message",
        "folder", "project", "app", "application", "system", "agent", "user",
        "info", "data", "unknown", "today", "tomorrow", "hello", "okay",
        "thanks", "thank", "please", "sorry", "help", "nothing", "something",
        "always", "never", "maybe", "really", "already", "because", "before",
        "after", "without", "between", "through", "another", "should", "would",
        "could", "might", "still", "there", "their", "these", "those", "about",
        "again", "being", "doing", "going", "coming", "getting", "trying",
        "using", "running", "working", "looking", "waiting", "thinking",
        "morning", "evening", "night", "welcome", "great", "awesome", "perfect",
        "alright", "sure", "right", "wrong", "first", "second", "third",
        "every", "other", "different", "important", "general", "current",
        "default", "example", "problem", "question", "answer", "result",
        "status", "error", "warning", "debug", "update", "change", "reset",
        "false", "true", "none", "null", "mera", "meri", "mere", "naam", "hai",
        "hain", "hoon", "tha", "thi", "aur", "par", "lekin", "kya", "kaise",
        "kab", "kahan", "kyun", "isko", "usko", "apna", "apni", "bhai", "yaar",
        "ek", "do", "teen", "bhi", "toh", "nahi", "mat", "kar", "karo", "karna",
        "kardo", "bolo", "batao", "dekho", "suno", "chalo", "abhi", "aaj",
        "kal", "wala", "wali", "wale", "acha", "theek", "haan", "bhej", "bhejo",
        "khol", "kholo", "band", "chala", "chalao",
    }

    def __init__(self):
        self._lock = threading.RLock()
        self._ltm_mtime = -1.0
        self._history_mtime = -1.0
        self._summary_mtime = -1.0
        self._custom_mtime = -1.0
        self._ltm_entities = {}
        self._history_entities = {}
        self._summary_entities = {}
        self._custom_entities = {}
        self._merged_hints = []
        self._rebuild_merged_state()

    @staticmethod
    def _get_user_name_seeds():
        raw = str(USER_NAME or "").strip()
        if not raw or raw.lower() in _GENERIC_USER_PLACEHOLDERS:
            return {}
        seeds = {}
        tokens = re.findall(r"[A-Za-z]{3,20}", raw)
        if len(tokens) >= 2:
            full = " ".join(tokens[:2])
            if len(full) <= 32:
                seeds[full] = 5
        for tok in tokens[:2]:
            if tok.lower() not in _GENERIC_USER_PLACEHOLDERS:
                seeds[tok] = 5
        return seeds

    def _extract_entities_from_custom_vocab(self, path):
        extracted = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        if isinstance(data, dict) and isinstance(data.get("terms"), list):
            items = data["terms"]
        elif isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = list(data.items())
        else:
            return {}
        for entry in items:
            if isinstance(entry, tuple) and len(entry) == 2:
                raw_term, raw_boost = entry
                boost = max(1, min(5, int(raw_boost or 4)))
            else:
                raw_term, boost = entry, 4
            term = str(raw_term or "").strip()
            if not term or len(term) < 2 or len(term) > 36:
                continue
            if term.lower() in self.PROTECTED_WORDS:
                continue
            extracted[term] = max(extracted.get(term, 0), boost)
        return extracted

    @staticmethod
    def _read_tail_lines(path, max_lines=120, max_bytes=65536):
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            offset = max(0, file_size - max_bytes)
            f.seek(offset)
            data = f.read().decode("utf-8", errors="ignore")
        lines = data.splitlines()
        if offset > 0 and lines:
            lines = lines[1:]
        return lines[-max_lines:]

    def _is_valid_entity_token(self, token):
        if not token or not isinstance(token, str):
            return False
        clean = token.strip()
        if len(clean) < 3 or len(clean) > 20:
            return False
        if not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", clean):
            return False
        low = clean.lower()
        if low in self.PROTECTED_WORDS or low.isdigit():
            return False
        if low.startswith(("open", "close", "click", "scroll")):
            return False
        return True

    def _extract_from_text_into(self, text, target_dict, base_boost=3):
        if not text or not isinstance(text, str):
            return
        patterns = (
            r"(?:mera\s+naam|my\s+name\s+is|i\s+am|main\s+hoon|call\s+me)\s+([A-Za-z]{3,18}(?:\s+[A-Za-z]{3,18})?)",
            r"(?:mail|email|whatsapp|message|call)\s+(?:to\s+|karo\s+|kardo\s+)?([A-Za-z]{3,18})",
            r"([A-Za-z]{3,18})\s+(?:ko\s+mail|ko\s+whatsapp|ko\s+message|ko\s+call)",
        )
        for pat in patterns:
            for match in re.finditer(pat, text, flags=re.IGNORECASE):
                for token in re.findall(r"[A-Za-z]{3,18}", match.group(1)):
                    if self._is_valid_entity_token(token):
                        canon = token.capitalize()
                        target_dict[canon] = max(target_dict.get(canon, 0), base_boost)

        for cap_word in re.findall(r"(?<=[a-z0-9,]\s)\b[A-Z][a-z]{2,17}\b", text):
            if self._is_valid_entity_token(cap_word):
                target_dict[cap_word] = max(target_dict.get(cap_word, 0), 2)

    def _extract_entities_from_graph_file(self, path):
        extracted = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None

        if not isinstance(data, dict):
            return {}

        node_scores = {}
        for node_obj in data.get("nodes", []):
            if isinstance(node_obj, dict):
                node_id = str(node_obj.get("id", "")).strip()
                if node_id:
                    node_scores[node_id] = node_scores.get(node_id, 1.0)

        edges = data.get("links") or data.get("edges") or []
        for edge in edges:
            if not isinstance(edge, dict) or edge.get("archived", False):
                continue
            weight = float(edge.get("weight", 1) or 1)
            count = float(edge.get("count", 1) or 1)
            score_add = min(4.0, 1.0 + (weight * 0.4) + (count * 0.2))
            for key in ("source", "target"):
                val = str(edge.get(key, "")).strip()
                if val:
                    node_scores[val] = node_scores.get(val, 0.0) + score_add
            meta = edge.get("metadata")
            if isinstance(meta, dict):
                src_msg = str(meta.get("source_message", ""))
                if src_msg:
                    self._extract_from_text_into(src_msg, extracted, base_boost=3)

        for phrase, raw_score in node_scores.items():
            boost = 4 if raw_score >= 4.0 else (3 if raw_score >= 2.0 else 2)
            for part in re.findall(r"[A-Za-z]{3,20}", phrase):
                if self._is_valid_entity_token(part):
                    canon = part.capitalize()
                    if boost > extracted.get(canon, 0):
                        extracted[canon] = boost
        return extracted

    def _extract_entities_from_jsonl_file(self, path, field_name):
        extracted = {}
        try:
            lines = self._read_tail_lines(path, max_lines=120, max_bytes=65536)
        except Exception:
            return None
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    text = str(obj.get(field_name, ""))
                    if text:
                        self._extract_from_text_into(text, extracted, base_boost=3)
            except Exception:
                continue
        return extracted

    def _rebuild_merged_state(self):
        tier0_items = {w.lower(): (w, int(b)) for w, b in self.TIER_0_SEEDS.items()}
        dynamic_items = {}
        user_seeds = self._get_user_name_seeds()
        for source_dict in (user_seeds, self._custom_entities, self._ltm_entities, self._history_entities, self._summary_entities):
            for word, boost in source_dict.items():
                low = word.lower()
                if low in tier0_items:
                    pw, pb = tier0_items[low]
                    tier0_items[low] = (pw, max(pb, int(boost)))
                elif low in dynamic_items:
                    pw, pb = dynamic_items[low]
                    dynamic_items[low] = (pw, max(pb, int(boost)))
                else:
                    dynamic_items[low] = (word, int(boost))

        sorted_dynamic = sorted(dynamic_items.values(), key=lambda x: (x[1], len(x[0])), reverse=True)[:14]
        sorted_tier0 = sorted(tier0_items.values(), key=lambda x: (x[1], len(x[0])), reverse=True)[:10]
        merged = sorted(sorted_dynamic + sorted_tier0, key=lambda x: (x[1], len(x[0])), reverse=True)
        self._merged_hints = [w for w, _ in merged[:16]]

    def refresh_if_needed(self):
        with self._lock:
            changed = False

            if os.path.exists(CUSTOM_VOCAB_PATH):
                try:
                    mtime = os.path.getmtime(CUSTOM_VOCAB_PATH)
                    if mtime != self._custom_mtime:
                        res = self._extract_entities_from_custom_vocab(CUSTOM_VOCAB_PATH)
                        if res is not None:
                            self._custom_entities = res
                            self._custom_mtime = mtime
                            changed = True
                except OSError:
                    pass
            elif self._custom_mtime != -1.0 or self._custom_entities:
                self._custom_mtime = -1.0
                self._custom_entities = {}
                changed = True

            if os.path.exists(LTM_GRAPH_PATH):
                try:
                    mtime = os.path.getmtime(LTM_GRAPH_PATH)
                    if mtime != self._ltm_mtime:
                        res = self._extract_entities_from_graph_file(LTM_GRAPH_PATH)
                        if res is not None:
                            self._ltm_entities = res
                            self._ltm_mtime = mtime
                            changed = True
                except OSError:
                    pass
            elif self._ltm_mtime != -1.0 or self._ltm_entities:
                self._ltm_mtime = -1.0
                self._ltm_entities = {}
                changed = True

            if os.path.exists(CHAT_HISTORY_PATH):
                try:
                    mtime = os.path.getmtime(CHAT_HISTORY_PATH)
                    if mtime != self._history_mtime:
                        res = self._extract_entities_from_jsonl_file(CHAT_HISTORY_PATH, "message")
                        if res is not None:
                            self._history_entities = res
                            self._history_mtime = mtime
                            changed = True
                except OSError:
                    pass
            elif self._history_mtime != -1.0 or self._history_entities:
                self._history_mtime = -1.0
                self._history_entities = {}
                changed = True

            if os.path.exists(DAILY_SUMMARIES_PATH):
                try:
                    mtime = os.path.getmtime(DAILY_SUMMARIES_PATH)
                    if mtime != self._summary_mtime:
                        res = self._extract_entities_from_jsonl_file(DAILY_SUMMARIES_PATH, "summary")
                        if res is not None:
                            self._summary_entities = res
                            self._summary_mtime = mtime
                            changed = True
                except OSError:
                    pass
            elif self._summary_mtime != -1.0 or self._summary_entities:
                self._summary_mtime = -1.0
                self._summary_entities = {}
                changed = True

            if changed:
                self._rebuild_merged_state()

    def get_vocab_hints(self):
        self.refresh_if_needed()
        with self._lock:
            return list(self._merged_hints)

    def repair_transcript(self, text):
        return HinglishNormalizer.normalize(text, transliterate_devanagari=STT_NORMALIZE_DEVANAGARI)


class UnifiedVoiceAssistant:
    IGNORE_COMMANDS = {
        "", "okay", "ok", "jarvis", "hey jarvis", "thanks", "thank you",
        "hmm", "hm", "haan", "ha", "ah", "uh", "um", "er", "oh",
        "theek hai", "hello", "hi", "also", "so", "the", "yeah",
        "yes", "no", "you", "and", "or", "but", "well", "huh", "wow",
        "हाँ", "हां", "ठीक है", "ओके", "जार्विस", "हे जार्विस", "धन्यवाद", "शुक्रिया",
    }

    FOLLOW_UP_DISMISS_WORDS = {
        "bas", "bas karo", "rehne do", "kuch nahi", "nothing",
        "thats all", "that s all", "nevermind", "never mind",
        "done", "okay done", "ok done", "theek hai bas",
        "chhod do", "no thanks", "nahi", "khatam",
        "बस", "बस करो", "रहने दो", "कुछ नहीं", "छोड़ दो", "नहीं", "खत्म", "ठीक है बस",
    }

    _VIS_BANDS_HZ = (
        (95.0, 320.0),
        (320.0, 760.0),
        (760.0, 1500.0),
        (1500.0, 2600.0),
        (2600.0, 4500.0),
    )
    _VIS_BAND_TILTS = (1.0, 1.35, 1.9, 2.5, 3.1)

    def __init__(self):
        self._state_lock = threading.RLock()
        self._status_lock = threading.Lock()
        self._azure_lock = threading.RLock()
        self._azure_teardown_lock = threading.Lock()
        self._start_lock = threading.Lock()

        self.mic_available = False
        self.running = True
        self.listen_thread = None
        self._finalize_thread = None
        self.command_queue = queue.Queue()
        self._finalize_queue = queue.Queue()
        self.vosk_model = None
        self.vosk_recognizer = None
        self.audio = None
        self.stream = None

        self.RATE = int(STT_SAMPLE_RATE)
        self.CHUNK = int(STT_FRAME_SAMPLES)
        frame_ms = (self.CHUNK / float(self.RATE)) * 1000.0
        preroll_frames_max = max(10, int(round(STT_PREROLL_MS / frame_ms)))
        self._preroll_frames = deque(maxlen=preroll_frames_max)

        self.is_awake = False
        self._wake_source = "wake"
        self._session_id = 0
        self._in_flight_finalizers = 0
        self._active_dg_session = None
        self._last_ui_caption = ("", "")
        self._wake_mono = 0.0
        self._dg_first_text_mono = 0.0

        self._follow_up_active = False
        self._follow_up_deadline = 0.0
        self._follow_up_speech_frames = 0
        self._follow_up_queued = 0
        self._follow_up_empty_streak = 0
        self._follow_up_popup_visible = False
        self._tts_echo_guard_until = 0.0
        self._manual_wake_event = threading.Event()
        self._sleep_recovery_event = threading.Event()

        self._vosk_silence_frames = 15
        self._vosk_speech_frames = 0
        self._vosk_partial_matched = False
        self._was_system_busy = False
        self._consecutive_stream_errors = 0

        self.use_azure_wake = False
        self._azure_running = False
        self._azure_paused = False
        self._azure_gen = 0
        self.azure_speechsdk = None
        self.azure_speech_config = None
        self.azure_keyword_model = None
        self.azure_recognizer = None
        self.azure_push_stream = None
        self.azure_wake_detected = threading.Event()
        self.azure_needs_restart = threading.Event()
        self.azure_matched_text = "jarvis (azure)"

        self._vis_noise_floor = 0.0025
        self._vis_peak = 0.025
        self._vis_bands_state = [0.0] * 5
        self._prepare_vis_fft()

        self.vocab_manager = DynamicVocabularyManager()
        self.audio_frontend = AudioFrontend(sample_rate=self.RATE, highpass_hz=STT_HIGHPASS_HZ)
        self.ambient_tracker = AmbientNoiseTracker(window_size=90, initial_floor=80.0)
        self.silero_vad = SileroVadOnnx(sample_rate=self.RATE)
        self.vad_controller = SileroVadController(
            silero=self.silero_vad,
            ambient_tracker=self.ambient_tracker,
            sample_rate=self.RATE,
            frame_samples=self.CHUNK,
        )
        self.deepgram_stt = DeepgramNova3Streamer(sample_rate=self.RATE)

        if not self.deepgram_stt.is_configured():
            logger.warning("DEEPGRAM_API_KEY missing in .env (or websockets unavailable) — voice transcription disabled.")
        dg_info = (
            f"{self.deepgram_stt.model}/{self.deepgram_stt.language}"
            if self.deepgram_stt.is_configured()
            else "UNCONFIGURED"
        )
        vad_name = "Silero ONNX v5" if self.silero_vad.available else "WebRTC Fallback"
        logger.info(f"STT Engine ready | engine=Deepgram {dg_info} | vad={vad_name} | frame={self.CHUNK}@{self.RATE}Hz")

        try:
            self.strict_vad = webrtcvad.Vad(3) if webrtcvad is not None else None
            self.WAKE_WORDS = ["jarvis", "hey jarvis"]
            self.DECOY_WORDS = [
                "hello", "computer", "hi", "okay", "yes", "no", "stop",
                "test", "mike", "testing", "one", "two", "three",
                "alpha", "beta", "noise", "background", "something",
            ]

            self._init_wake_engine()
            self._open_audio_stream()
            self.mic_available = True
            logger.info("Microphone initialized successfully. Voice input ENABLED.")
        except Exception as e:
            self.mic_available = False
            logger.warning(f"Microphone not available — voice input DISABLED. Reason: {e}")

    def _open_audio_stream(self):
        self._close_audio_stream()
        self.audio = pyaudio.PyAudio()
        self.stream = self.audio.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=self.RATE,
            input=True,
            frames_per_buffer=self.CHUNK,
        )
        self._consecutive_stream_errors = 0

    def _close_audio_stream(self):
        if self.stream is not None:
            try:
                self.stream.stop_stream()
            except Exception:
                pass
            try:
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if self.audio is not None:
            try:
                self.audio.terminate()
            except Exception:
                pass
            self.audio = None

    def _recover_audio_stream(self) -> bool:
        logger.warning("Audio input stream error detected — attempting microphone hot-swap recovery...")
        with self._state_lock:
            dg = self._active_dg_session
            self._active_dg_session = None
            was_awake = self.is_awake
            self.is_awake = False
            self._session_id += 1
        if dg is not None:
            dg.abort()
        if was_awake:
            self._set_status("idle", "")

        self._close_audio_stream()
        time.sleep(0.8)
        if not self.running:
            return False

        try:
            self._open_audio_stream()
            self.audio_frontend.reset()
            self.vad_controller.reset_idle()
            if self.silero_vad.available:
                self.silero_vad.reset()
            self._preroll_frames.clear()
            if self.use_azure_wake:
                self.azure_needs_restart.set()
            logger.info("Microphone stream recovered successfully.")
            return True
        except Exception as e:
            logger.warning(f"Microphone recovery attempt failed: {e}")
            time.sleep(1.2)
            return False

    def _prepare_vis_fft(self):
        self._vis_window = None
        self._vis_bin_ranges = []
        if np is None:
            return
        idx = np.arange(self.CHUNK, dtype=np.float32)
        self._vis_window = (0.5 - 0.5 * np.cos(2.0 * np.pi * idx / float(self.CHUNK - 1))).astype(np.float32)
        nyquist = self.RATE * 0.5
        bin_count = self.CHUNK // 2 + 1
        for low_hz, high_hz in self._VIS_BANDS_HZ:
            lo = max(1, int(math.floor((low_hz / nyquist) * bin_count)))
            hi = min(bin_count - 1, max(lo, int(math.ceil((high_hz / nyquist) * bin_count))))
            self._vis_bin_ranges.append((lo, hi))

    def _emit_live_audio_visuals(self, pcm_data):
        try:
            if np is not None and self._vis_window is not None:
                samples = np.frombuffer(pcm_data, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
                if samples.size != self.CHUNK:
                    return
                centered = samples - float(np.mean(samples))
                raw_rms = float(np.sqrt(np.mean(centered * centered)))
                if raw_rms < self._vis_noise_floor:
                    self._vis_noise_floor = 0.85 * self._vis_noise_floor + 0.15 * raw_rms
                elif raw_rms < self._vis_noise_floor * 2.0:
                    self._vis_noise_floor = 0.99 * self._vis_noise_floor + 0.01 * raw_rms
                self._vis_noise_floor = max(0.0005, min(0.03, self._vis_noise_floor))

                clean_rms = max(0.0, raw_rms - self._vis_noise_floor * 1.35)
                if clean_rms > self._vis_peak:
                    self._vis_peak = 0.65 * self._vis_peak + 0.35 * clean_rms
                else:
                    self._vis_peak = max(0.014, self._vis_peak * 0.985)
                norm_e = math.tanh(math.pow(max(0.0, clean_rms / max(0.014, self._vis_peak)), 0.82) * 2.0)

                spec = np.abs(np.fft.rfft(centered * self._vis_window)) * (4.0 / float(self.CHUNK))
                band_ref = max(0.004, self._vis_peak * 0.42)
                bands = []
                for i, (lo, hi) in enumerate(self._vis_bin_ranges):
                    seg = spec[lo:hi + 1]
                    mag = float(np.sqrt(np.mean(seg * seg))) * self._VIS_BAND_TILTS[i] if seg.size > 0 else 0.0
                    nb = math.tanh(math.pow(max(0.0, mag) / band_ref, 0.85) * 1.55)
                    prev = self._vis_bands_state[i]
                    a = 0.78 if nb > prev else 0.50
                    val = prev * (1.0 - a) + nb * a
                    self._vis_bands_state[i] = val
                    bands.append(val)
                update_stt_audio(norm_e, bands)
            else:
                raw_rms = AudioFrontend.compute_rms(pcm_data) / 32768.0
                norm_e = math.tanh(max(0.0, raw_rms - 0.004) * 22.0)
                update_stt_audio(norm_e, [norm_e * 0.65, norm_e * 0.88, norm_e, norm_e * 0.88, norm_e * 0.65])
        except Exception:
            pass

    def _set_status(self, status, text, interim="", ttl_ms=0, queued=0, session_id=None):
        with self._status_lock:
            if session_id is not None:
                with self._state_lock:
                    if not self.is_awake or session_id != self._session_id:
                        return
            try:
                update_stt_status(status, text, interim=interim, ttl_ms=ttl_ms, queued=queued)
            except Exception as e:
                logger.debug(f"STT status update error: {e}")

    @staticmethod
    def _is_input_popup_active():
        try:
            from core.main.HotKeyManager import is_popup_active
            return is_popup_active()
        except Exception:
            return False

    @staticmethod
    def _is_tts_speaking():
        try:
            from core.voice import tts
            return bool(tts.is_currently_speaking())
        except Exception:
            return False

    @staticmethod
    def _get_active_brain():
        try:
            from core.main.CommandHandler import get_active_brain
            return str(get_active_brain() or "idle")
        except Exception:
            try:
                from core.main.CommandHandler import is_jarvis_busy
                return "agentic" if is_jarvis_busy() else "idle"
            except Exception:
                return "idle"

    @staticmethod
    def _strip_wake_prefix(text: str, strip_tail: bool = False) -> str:
        s = str(text or "").strip()
        if not s:
            return ""
        if _WAKE_ONLY_RE.match(s):
            return ""
        m = _WAKE_PREFIX_RE.match(s)
        if m:
            rest = m.group(1).strip()
            if rest:
                return rest
        if strip_tail:
            if _WAKE_TAIL_ONLY_RE.match(s):
                return ""
            mt = _WAKE_TAIL_RE.match(s)
            if mt:
                rest = mt.group(1).strip()
                if rest:
                    return rest
        return s

    def _init_vosk_engine(self):
        if self.vosk_recognizer is not None:
            return True
        try:
            if not os.path.exists(VOSK_MODEL_PATH):
                logger.warning(f"Vosk model not found at '{VOSK_MODEL_PATH}'. Auto-downloading...")
                download_vosk_model()

            self.vosk_model = VoskModel(VOSK_MODEL_PATH)
            grammar = json.dumps(self.WAKE_WORDS + self.DECOY_WORDS + ["[unk]"])
            self.vosk_recognizer = KaldiRecognizer(self.vosk_model, self.RATE, grammar)
            try:
                self.vosk_recognizer.SetWords(True)
            except Exception:
                pass
            logger.info("✅ Vosk wake word engine ENABLED (fallback)")
            return True
        except Exception as e:
            logger.error(f"❌ Vosk wake word engine init failed: {e}")
            self.vosk_recognizer = None
            return False

    def _init_wake_engine(self):
        if os.path.exists(AZURE_KEYWORD_MODEL_PATH):
            try:
                import azure.cognitiveservices.speech as speechsdk
                self.azure_speechsdk = speechsdk
                self.azure_speech_config = speechsdk.SpeechConfig(
                    subscription=AZURE_SPEECH_KEY,
                    region=AZURE_SPEECH_REGION,
                )
                self.azure_keyword_model = speechsdk.KeywordRecognitionModel(AZURE_KEYWORD_MODEL_PATH)
                self.use_azure_wake = True
                logger.info(f"✅ Azure wake word engine ENABLED | model={AZURE_KEYWORD_MODEL_PATH}")
                return
            except Exception as e:
                logger.warning(f"⚠️ Azure wake word init failed: {e}. Falling back to Vosk.")
                self.use_azure_wake = False

        if not self._init_vosk_engine():
            raise RuntimeError("No wake word engine available.")

    def _extract_duration_ms(self, result):
        dur = getattr(result, "duration", 0)
        if hasattr(dur, "total_seconds"):
            return dur.total_seconds() * 1000.0
        if isinstance(dur, (int, float)) and dur > 0:
            if dur > 10000:
                return float(dur) / 10000.0
            return float(dur)
        return 0.0

    def _verify_wake_acoustics(self, text, duration_ms):
        if time.monotonic() < self._tts_echo_guard_until:
            return False
        clean_text = (text or "").strip().lower()
        if clean_text and "jarvis" not in clean_text:
            return False
        if duration_ms > 0.0 and (duration_ms < 190.0 or duration_ms > 2100.0):
            return False
        return self.vad_controller.verify_wake_window(window_ms=850.0, min_frames=2)

    def _check_wake_word(self, text):
        clean_text = (text or "").lower().strip()
        if not clean_text:
            return False
        return bool(re.search(r"\bjarvis\b", clean_text))

    def _evaluate_vosk_result_json(self, res_json_str):
        try:
            res = json.loads(res_json_str)
        except Exception:
            return False, ""

        text = (res.get("text") or "").strip().lower()
        if not self._check_wake_word(text):
            return False, ""

        duration_ms = 0.0
        words = res.get("result")
        if isinstance(words, list) and words:
            jarvis_words = [
                w for w in words
                if isinstance(w, dict) and "jarvis" in str(w.get("word", "")).lower()
            ]
            if not jarvis_words:
                return False, ""
            best_w = max(jarvis_words, key=lambda w: float(w.get("conf", 0.0) or 0.0))
            conf = float(best_w.get("conf", 0.0) or 0.0)
            w_start = float(best_w.get("start", 0.0) or 0.0)
            w_end = float(best_w.get("end", 0.0) or 0.0)
            if w_end > w_start:
                duration_ms = (w_end - w_start) * 1000.0
            if conf < 0.58:
                return False, ""

        if self._vosk_speech_frames < 5:
            return False, ""

        if not self._verify_wake_acoustics(text, duration_ms):
            return False, ""

        return True, text

    def _pause_azure_warm(self):
        with self._azure_lock:
            if not self._azure_running or self._azure_paused:
                return
            self._azure_paused = True
            stream = self.azure_push_stream
        if stream is not None:
            try:
                stream.write(b"\x00" * (self.CHUNK * 2 * 6))
            except Exception:
                pass
        self.azure_wake_detected.clear()

    def _start_azure_listening(self):
        with self._azure_lock:
            if not self.use_azure_wake or self.azure_speechsdk is None or self._azure_running:
                return
            try:
                self._azure_gen += 1
                my_gen = self._azure_gen
                audio_format = self.azure_speechsdk.audio.AudioStreamFormat(
                    samples_per_second=self.RATE,
                    bits_per_sample=16,
                    channels=1,
                )
                self.azure_push_stream = self.azure_speechsdk.audio.PushAudioInputStream(stream_format=audio_format)
                audio_config = self.azure_speechsdk.AudioConfig(stream=self.azure_push_stream)
                self.azure_recognizer = self.azure_speechsdk.SpeechRecognizer(
                    speech_config=self.azure_speech_config,
                    audio_config=audio_config,
                )

                def on_recognized(evt):
                    try:
                        with self._azure_lock:
                            if my_gen != self._azure_gen or self._azure_paused:
                                return
                        with self._state_lock:
                            if (
                                self.is_awake
                                or not self.running
                                or self._follow_up_active
                                or self._in_flight_finalizers > 0
                            ):
                                return
                        if evt.result.reason == self.azure_speechsdk.ResultReason.RecognizedKeyword:
                            detected_text = getattr(evt.result, "text", "") or "jarvis"
                            duration_ms = self._extract_duration_ms(evt.result)
                            if self._verify_wake_acoustics(detected_text, duration_ms):
                                with self._state_lock:
                                    self.azure_matched_text = f"{detected_text} (azure)"
                                logger.info(
                                    f"🎯 Azure wake word detected | text='{detected_text}' | duration={duration_ms:.0f}ms"
                                )
                                self.azure_wake_detected.set()
                            else:
                                logger.debug(f"Azure wake filtered by Silero VAD | text='{detected_text}'")
                                self.azure_needs_restart.set()
                    except Exception as e:
                        logger.debug(f"Azure recognized callback error: {e}")

                def on_canceled(evt):
                    try:
                        with self._azure_lock:
                            if my_gen != self._azure_gen:
                                return
                        with self._state_lock:
                            awake = self.is_awake
                            running = self.running
                            fup = self._follow_up_active
                        if running and not awake and not fup and not self.azure_wake_detected.is_set():
                            self.azure_needs_restart.set()
                    except Exception as e:
                        logger.debug(f"Azure canceled callback error: {e}")

                self.azure_recognizer.recognized.connect(on_recognized)
                self.azure_recognizer.canceled.connect(on_canceled)
                self.azure_wake_detected.clear()
                self.azure_needs_restart.clear()
                self.azure_recognizer.start_keyword_recognition(self.azure_keyword_model)
                self._azure_running = True
                self._azure_paused = False
                self.azure_push_stream.write(b"\x00" * (self.CHUNK * 2 * 6))
                logger.info("🎧 Azure keyword recognition started (warm mode).")
            except Exception as e:
                logger.error(f"❌ Azure keyword recognition start failed: {e}")
                self._stop_azure_listening(async_stop=False)
                self.use_azure_wake = False
                self._init_vosk_engine()

    def _teardown_azure_handles(self, rec, push_stream):
        with self._azure_teardown_lock:
            if rec is not None:
                try:
                    rec.recognized.disconnect_all()
                    rec.canceled.disconnect_all()
                    rec.stop_keyword_recognition()
                except Exception as e:
                    logger.debug(f"Azure recognizer stop error: {e}")
            if push_stream is not None:
                try:
                    push_stream.close()
                except Exception:
                    pass

    def _stop_azure_listening(self, async_stop: bool = False):
        with self._azure_lock:
            self._azure_gen += 1
            rec = self.azure_recognizer
            push_stream = self.azure_push_stream
            self.azure_recognizer = None
            self.azure_push_stream = None
            self._azure_running = False
            self._azure_paused = False
            self.azure_wake_detected.clear()
            self.azure_needs_restart.clear()

        if rec is None and push_stream is None:
            return
        if async_stop:
            threading.Thread(
                target=self._teardown_azure_handles,
                args=(rec, push_stream),
                daemon=True,
                name="AzureTeardown",
            ).start()
        else:
            self._teardown_azure_handles(rec, push_stream)

    def start(self):
        if not self.mic_available:
            logger.warning("🎤 Mic not available. Skipping audio loop start.")
            return
        with self._start_lock:
            if self.listen_thread is not None and self.listen_thread.is_alive():
                return
            logger.info("🎧 Wake word listener thread starting...")
            self._finalize_thread = threading.Thread(
                target=self._finalize_worker_loop,
                daemon=True,
                name="STTFinalizeWorker",
            )
            self._finalize_thread.start()
            self.listen_thread = threading.Thread(
                target=self._audio_loop,
                daemon=True,
                name="STTAudioLoop",
            )
            self.listen_thread.start()
            engine_name = "Azure (on-device warm)" if self.use_azure_wake else "Vosk"
            logger.info(f"✅ Wake word listener active | engine={engine_name} | word='Jarvis' / 'Hey Jarvis'")

    def play_wake_sound(self):
        try:
            play_ui_sfx("wake")
        except Exception:
            pass

    def recover_after_sleep(self) -> bool:
        if not self.mic_available or not self.running:
            return False
        self._sleep_recovery_event.set()
        return True

    def trigger_manual_wake(self) -> bool:
        if not self.mic_available or not self.running:
            return False
        if self._is_input_popup_active():
            return False
        with self._state_lock:
            if self.is_awake:
                return True
        self._manual_wake_event.set()
        return True

    def open_follow_up_window(self, duration_s: float = 6.5, queued: int = 0) -> None:
        if not self.mic_available or not self.running:
            return
        if self._is_input_popup_active():
            return
        if self._get_active_brain() == "agentic":
            return

        dur = max(1.5, min(float(duration_s or 6.5), 15.0))
        now_mono = time.monotonic()
        with self._state_lock:
            was_open = self._follow_up_active
            self._follow_up_active = True
            self._follow_up_deadline = max(self._follow_up_deadline, now_mono + dur)
            self._follow_up_speech_frames = 0
            self._follow_up_empty_streak = 0
            self._follow_up_queued = max(0, int(queued or 0))
            currently_awake = self.is_awake
            in_flight = self._in_flight_finalizers > 0
            q_cnt = self._follow_up_queued

        if self.use_azure_wake:
            self._pause_azure_warm()

        if not currently_awake and not in_flight and not self._is_tts_speaking():
            if not was_open:
                try:
                    play_ui_sfx("followup")
                except Exception:
                    pass
            rem_ms = max(1000, int((self._follow_up_deadline - time.monotonic()) * 1000.0))
            self._follow_up_popup_visible = True
            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

    def close_follow_up_window(self, hide_popup: bool = True) -> None:
        with self._state_lock:
            self._follow_up_active = False
            self._follow_up_deadline = 0.0
            self._follow_up_speech_frames = 0
            self._follow_up_empty_streak = 0
            self._follow_up_queued = 0
            was_vis = self._follow_up_popup_visible
            self._follow_up_popup_visible = False
            currently_awake = self.is_awake
            in_flight = self._in_flight_finalizers > 0

        if hide_popup and not currently_awake and not in_flight and was_vis:
            self._set_status("idle", "")

    def set_follow_up_queued_count(self, count: int) -> None:
        with self._state_lock:
            self._follow_up_queued = max(0, int(count or 0))
            active = self._follow_up_active
            awake = self.is_awake
            deadline = self._follow_up_deadline
            q_cnt = self._follow_up_queued
            sid = self._session_id
            last_final, last_interim = self._last_ui_caption

        if awake:
            self._set_status("listening", last_final, interim=last_interim, queued=q_cnt, session_id=sid)
        elif active and not self._is_tts_speaking():
            rem_ms = max(1000, int((deadline - time.monotonic()) * 1000.0))
            self._follow_up_popup_visible = True
            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

    def is_capturing_speech(self) -> bool:
        now_mono = time.monotonic()
        with self._state_lock:
            if self._in_flight_finalizers > 0:
                return True
            if not self.is_awake:
                return False
            dg = self._active_dg_session
            wake_src = self._wake_source
            wake_m = self._wake_mono
        if dg is not None and dg.has_any_text():
            return True
        if self.vad_controller._has_spoken:
            return True
        return wake_src != "follow_up" and (now_mono - wake_m) <= 1.5

    def _flush_audio_buffer(self):
        if not self.stream:
            return
        try:
            chunks_drained = 0
            while chunks_drained < 40:
                available = self.stream.get_read_available()
                if available < self.CHUNK:
                    break
                self.stream.read(self.CHUNK, exception_on_overflow=False)
                chunks_drained += 1
        except Exception as e:
            logger.debug(f"Buffer flush error: {e}")

    def _format_live_caption(self, raw_final: str, raw_interim: str, strip_tail: bool = False) -> tuple:
        norm_final = self.vocab_manager.repair_transcript(raw_final) if raw_final else ""
        norm_interim = self.vocab_manager.repair_transcript(raw_interim) if raw_interim else ""
        if norm_final:
            disp_final = self._strip_wake_prefix(norm_final, strip_tail=strip_tail)
            disp_interim = norm_interim
        else:
            disp_final = ""
            disp_interim = self._strip_wake_prefix(norm_interim, strip_tail=strip_tail) if norm_interim else ""
        return disp_final, disp_interim

    def _on_dg_transcript(self, session_id: int, final_text: str, interim_text: str, is_final: bool, speech_final: bool):
        with self._state_lock:
            if not self.is_awake or session_id != self._session_id:
                return
            strip_tail = self._wake_source == "wake"
        disp_final, disp_interim = self._format_live_caption(final_text, interim_text, strip_tail=strip_tail)
        with self._state_lock:
            if not self.is_awake or session_id != self._session_id:
                return
            if (disp_final or disp_interim) and self._dg_first_text_mono <= 0.0:
                self._dg_first_text_mono = time.monotonic()
            caption_pair = (disp_final, disp_interim)
            if caption_pair == self._last_ui_caption:
                return
            self._last_ui_caption = caption_pair
            q_cnt = self._follow_up_queued
        self._set_status("listening", disp_final, interim=disp_interim, queued=q_cnt, session_id=session_id)

    def _begin_listening_session(self, source: str = "wake", matched_text: str = ""):
        if not self.deepgram_stt.is_available():
            logger.warning("Cannot start voice capture: Deepgram Nova-3 is not available.")
            if self.use_azure_wake and source == "wake":
                self._stop_azure_listening(async_stop=True)
                self._start_azure_listening()
            return

        active_brain = self._get_active_brain()

        if active_brain != "agentic" and source in ("wake", "manual", "follow_up"):
            try:
                import core.brain.config as _cfg
                if getattr(_cfg, "LIVE_VISION_ENABLED", True):
                    from tools.SystemTools.GuiTools import prewarm_vision_frame
                    prewarm_vision_frame(async_run=True)
            except Exception:
                pass

        if source in ("wake", "manual"):
            try:
                from core.brain.config import FAST_PREWARM_ENABLED
                if FAST_PREWARM_ENABLED and active_brain == "idle":
                    from tools.SystemTools.GuiTools import prewarm_fast_snapshot
                    prewarm_fast_snapshot(capture_frame_sync=False, async_run=True)
            except Exception:
                pass

            try:
                from core.voice import tts
                tts.stop_speaking()
            except Exception:
                pass

            if active_brain == "idle":
                interrupt.set_interrupt()

            self.play_wake_sound()

        if self.use_azure_wake:
            if source == "wake":
                self._stop_azure_listening(async_stop=True)
            else:
                self._pause_azure_warm()

        if self.vosk_recognizer:
            self.vosk_recognizer.Reset()
        self._vosk_speech_frames = 0
        self._vosk_silence_frames = 15
        self._vosk_partial_matched = False

        if source == "follow_up":
            preroll_copy = list(self._preroll_frames)
        elif source == "manual":
            preroll_copy = list(self._preroll_frames)[-8:]
        else:
            preroll_copy = list(self._preroll_frames)[-2:]
        self._preroll_frames.clear()

        now_mono = time.monotonic()
        self.vad_controller.reset_utterance(already_speaking=(source == "follow_up"), now=now_mono)

        with self._state_lock:
            self._session_id += 1
            active_sid = self._session_id
            self._wake_source = source
            self._wake_mono = now_mono
            self._dg_first_text_mono = 0.0
            self._last_ui_caption = ("", "")
            self._follow_up_speech_frames = 0
            q_cnt = self._follow_up_queued
            self.is_awake = True

        hints = self.vocab_manager.get_vocab_hints()
        dg_session = self.deepgram_stt.start_session(
            session_id=active_sid,
            vocab_hints=hints,
            on_transcript=self._on_dg_transcript,
        )
        if dg_session is None:
            with self._state_lock:
                self.is_awake = False
            if self.use_azure_wake and source == "wake":
                self._start_azure_listening()
            return

        for frame in preroll_copy:
            dg_session.send_audio(frame)

        with self._state_lock:
            self._active_dg_session = dg_session

        logger.info(
            f"👂 Live listening started | engine=deepgram:{self.deepgram_stt.model} | "
            f"source={source} | matched='{matched_text}' | preroll={len(preroll_copy)}"
        )
        self._set_status("listening", "", queued=q_cnt, session_id=active_sid)

    def _handoff_active_session(self, abort_only: bool = False, voiced_s: float = 0.0, voiced_frames: int = 0):
        with self._state_lock:
            if not self.is_awake:
                return
            self.is_awake = False
            dg_session = self._active_dg_session
            self._active_dg_session = None
            sid = self._session_id
            wake_source = self._wake_source
            q_cnt = self._follow_up_queued
            last_final, last_interim = self._last_ui_caption
            self._last_ui_caption = ("", "")
            if not abort_only and dg_session is not None:
                self._in_flight_finalizers += 1

        self._preroll_frames.clear()
        self.vad_controller.reset_idle()

        if abort_only or dg_session is None:
            if dg_session is not None:
                dg_session.abort()
            interrupt.clear_interrupt()
            with self._state_lock:
                in_fup = self._follow_up_active
                fup_deadline = self._follow_up_deadline
            if wake_source == "follow_up" and in_fup and time.monotonic() < fup_deadline and not self._is_tts_speaking():
                rem_ms = max(1000, int((fup_deadline - time.monotonic()) * 1000.0))
                self._follow_up_popup_visible = True
                self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)
            else:
                if in_fup:
                    self.close_follow_up_window(hide_popup=True)
                else:
                    self._set_status("idle", "")
                if self.use_azure_wake and not self._azure_running:
                    self._start_azure_listening()
            return

        preview_text = f"{last_final} {last_interim}".strip()
        self._set_status("understanding", preview_text, queued=q_cnt)
        self._finalize_queue.put((sid, dg_session, wake_source, float(voiced_s), int(voiced_frames)))

    def _finalize_worker_loop(self):
        while self.running:
            try:
                job = self._finalize_queue.get(timeout=0.4)
            except queue.Empty:
                continue
            if job is None:
                break
            sid, dg_session, wake_source, voiced_s, voiced_frames = job
            try:
                self._finalize_session_job(sid, dg_session, wake_source, voiced_s, voiced_frames)
            except Exception as e:
                logger.error(f"STT finalize worker error: {e}")
            finally:
                with self._state_lock:
                    self._in_flight_finalizers = max(0, self._in_flight_finalizers - 1)
                try:
                    self._finalize_queue.task_done()
                except ValueError:
                    pass

    def _passes_hallucination_gate(self, normalized_cmd: str, quality: dict, voiced_s: float, voiced_frames: int) -> tuple:
        tokens = [t for t in normalized_cmd.split() if t]
        word_count = len(tokens)
        if word_count == 0:
            return False, "empty"

        if word_count >= 4 and len(set(tokens)) == 1:
            return False, "repetitive_stutter"

        avg_conf = float(quality.get("avg_confidence", -1.0))
        langs = quality.get("languages") or []

        if avg_conf >= 0.0:
            min_req = max(STT_MIN_CONFIDENCE, 0.58) if word_count == 1 else STT_MIN_CONFIDENCE
            if avg_conf < min_req:
                return False, f"low_confidence({avg_conf:.2f}<{min_req:.2f})"

        if langs and not any(lg in _ALLOWED_STT_LANGS for lg in langs):
            if avg_conf < 0.86 or voiced_s < 0.35:
                return False, f"unexpected_lang({','.join(langs)},conf={avg_conf:.2f})"

        if self.silero_vad.available and voiced_s < STT_MIN_VOICED_S:
            soft_conf_req = 0.85 if word_count == 1 else 0.78
            if avg_conf < soft_conf_req:
                return False, f"low_voiced({voiced_s:.2f}s,frames={voiced_frames},conf={avg_conf:.2f})"

        return True, "ok"

    def _finalize_session_job(self, sid: int, dg_session, wake_source: str, voiced_s: float = 0.0, voiced_frames: int = 0):
        raw_text = dg_session.finish_and_collect(timeout=DEEPGRAM_FINALIZE_TIMEOUT)
        quality = dg_session.get_quality_metrics()

        if not self.running or self._is_input_popup_active():
            self._set_status("idle", "")
            interrupt.clear_interrupt()
            return

        repaired = self.vocab_manager.repair_transcript(raw_text)
        stripped = self._strip_wake_prefix(repaired, strip_tail=(wake_source == "wake"))
        full_command = stripped.strip()
        normalized_cmd = _CMD_PUNCT_RE.sub("", full_command.lower()).strip()
        if normalized_cmd in ("stop", "ruko", "रुको"):
            full_command = "stop"
            normalized_cmd = "stop"

        avg_conf = float(quality.get("avg_confidence", -1.0))
        langs_str = ",".join(quality.get("languages") or []) or "-"
        logger.info(
            f"📝 Transcript finalized (source={wake_source}, sid={sid}, conf={avg_conf:.2f}, "
            f"lang={langs_str}, voiced={voiced_s:.2f}s): '{full_command}'"
        )

        with self._state_lock:
            in_fup = self._follow_up_active
            fup_deadline = self._follow_up_deadline
            q_cnt = self._follow_up_queued

        interrupt.clear_interrupt()

        if wake_source == "follow_up" and normalized_cmd in self.FOLLOW_UP_DISMISS_WORDS:
            logger.info(f"🛑 Follow-up dismissed by user: '{full_command}'")
            self.close_follow_up_window(hide_popup=True)
            if self.use_azure_wake and not self._azure_running:
                self._start_azure_listening()
            self.command_queue.put("")
            return

        is_basic_valid = bool(full_command) and (normalized_cmd not in self.IGNORE_COMMANDS) and (len(normalized_cmd) >= 2)
        gate_ok, gate_reason = (
            self._passes_hallucination_gate(normalized_cmd, quality, voiced_s, voiced_frames)
            if is_basic_valid
            else (False, "empty/ignore-list/too_short")
        )

        if is_basic_valid and gate_ok:
            logger.info(f"✅ Valid command accepted -> '{full_command}'")
            with self._state_lock:
                self._follow_up_empty_streak = 0
                if in_fup:
                    self._follow_up_deadline = max(self._follow_up_deadline, time.monotonic() + 7.0)
            self._set_status("transcribed", full_command, queued=q_cnt)
            self.command_queue.put(full_command)
            if self.use_azure_wake and not in_fup and not self._azure_running:
                self._start_azure_listening()
        else:
            logger.info(f"🚫 Command rejected ({gate_reason}).")
            now_mono = time.monotonic()
            with self._state_lock:
                if wake_source == "follow_up":
                    self._follow_up_empty_streak += 1
                empty_streak = self._follow_up_empty_streak

            if wake_source == "follow_up" and in_fup and now_mono < fup_deadline and empty_streak < 2:
                if self._is_tts_speaking():
                    self._follow_up_popup_visible = False
                    self._set_status("idle", "")
                else:
                    rem_ms = max(1000, int((fup_deadline - now_mono) * 1000.0))
                    self._follow_up_popup_visible = True
                    self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)
            else:
                if in_fup:
                    self.close_follow_up_window(hide_popup=True)
                else:
                    self._set_status("idle", "")
                if self.use_azure_wake and not self._azure_running:
                    self._start_azure_listening()
            self.command_queue.put("")

    def _force_sleep_reset(self):
        logger.warning("🔄 Force sleep reset triggered. Returning to wake word mode.")
        with self._state_lock:
            self.is_awake = False
            self._session_id += 1
            dg = self._active_dg_session
            self._active_dg_session = None
            self._last_ui_caption = ("", "")
            self._follow_up_active = False
            self._follow_up_deadline = 0.0
            self._follow_up_empty_streak = 0
            self._follow_up_popup_visible = False

        if dg is not None:
            dg.abort()
        interrupt.clear_interrupt()
        self._flush_audio_buffer()
        self.audio_frontend.reset()
        self.vad_controller.reset_idle()
        if self.silero_vad.available:
            self.silero_vad.reset()
        if self.vosk_recognizer:
            self.vosk_recognizer.Reset()
        if self.use_azure_wake and not self._azure_running:
            self._start_azure_listening()
        self._set_status("idle", "")
        logger.info("💤 Back to idle. Listening for wake word...")

    def _audio_loop(self):
        if not self.mic_available:
            return

        if self.use_azure_wake:
            self._start_azure_listening()

        while self.running:
            if self._sleep_recovery_event.is_set():
                self._sleep_recovery_event.clear()
                self._recover_audio_stream()
                if self.use_azure_wake:
                    self._stop_azure_listening(async_stop=False)
                    with self._state_lock:
                        can_start_azure = self.running and (not self.is_awake) and (not self._follow_up_active)
                    if can_start_azure:
                        self._start_azure_listening()
                continue

            try:
                if self.stream is None:
                    if not self._recover_audio_stream():
                        continue
                pcm_data = self.stream.read(self.CHUNK, exception_on_overflow=False)
                self._consecutive_stream_errors = 0
            except Exception as e:
                if not self.running:
                    break
                self._consecutive_stream_errors += 1
                if self._consecutive_stream_errors == 1 or self._consecutive_stream_errors % 5 == 0:
                    logger.warning(f"Audio stream read error ({self._consecutive_stream_errors}): {e}")
                if self._consecutive_stream_errors >= 5:
                    self._recover_audio_stream()
                else:
                    time.sleep(0.02)
                continue

            try:
                with self._state_lock:
                    awake_now = self.is_awake
                    in_flight = self._in_flight_finalizers > 0

                if not awake_now:
                    popup_open = self._is_input_popup_active()
                    tts_speaking = self._is_tts_speaking()
                    active_brain = self._get_active_brain()

                    if popup_open:
                        if self._follow_up_active:
                            self.close_follow_up_window(hide_popup=True)
                        if self._manual_wake_event.is_set():
                            self._manual_wake_event.clear()
                        if not self._was_system_busy:
                            self._was_system_busy = True
                            if self.use_azure_wake:
                                self._pause_azure_warm()
                        self._preroll_frames.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        continue

                    if self._manual_wake_event.is_set() and not in_flight:
                        self._manual_wake_event.clear()
                        self._was_system_busy = False
                        self._tts_echo_guard_until = 0.0
                        self._begin_listening_session(source="manual", matched_text="hotkey")
                        continue

                    if active_brain == "agentic":
                        if self._follow_up_active:
                            self.close_follow_up_window(hide_popup=True)
                        if not self._was_system_busy:
                            self._was_system_busy = True
                            if self.use_azure_wake:
                                self._pause_azure_warm()
                        self._preroll_frames.clear()
                        self.azure_wake_detected.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        continue

                    if tts_speaking:
                        now_tts = time.monotonic()
                        self._tts_echo_guard_until = now_tts + STT_POST_TTS_GUARD_S
                        with self._state_lock:
                            if self._follow_up_active and self._follow_up_deadline < now_tts + 6.5:
                                self._follow_up_deadline = now_tts + 6.5
                        if self._follow_up_popup_visible:
                            self._follow_up_popup_visible = False
                            self._set_status("idle", "")
                        if not self._was_system_busy:
                            self._was_system_busy = True
                            if self.use_azure_wake:
                                self._pause_azure_warm()
                        self._preroll_frames.clear()
                        self.azure_wake_detected.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        continue

                    if self._was_system_busy:
                        self._was_system_busy = False
                        self._flush_audio_buffer()
                        self.audio_frontend.reset()
                        self.vad_controller.reset_idle()
                        self._preroll_frames.clear()
                        if self.silero_vad.available:
                            self.silero_vad.reset()
                        if self.vosk_recognizer:
                            self.vosk_recognizer.Reset()
                        with self._azure_lock:
                            self._azure_paused = False
                        with self._state_lock:
                            in_fup = self._follow_up_active
                        if self.use_azure_wake and not in_fup and not self._azure_running:
                            self._start_azure_listening()
                        continue

                    clean_pcm, rms = self.audio_frontend.process_pcm(pcm_data)
                    prob = self.vad_controller.score_frame(clean_pcm, fallback_vad=self.strict_vad)
                    now_mono = time.monotonic()
                    self.vad_controller.observe_idle(prob, rms, now=now_mono)
                    self._preroll_frames.append(clean_pcm)

                    if in_flight:
                        self.azure_wake_detected.clear()
                        continue

                    with self._state_lock:
                        in_follow_up = self._follow_up_active
                        fup_deadline = self._follow_up_deadline
                        q_cnt = self._follow_up_queued

                    if in_follow_up:
                        if now_mono < self._tts_echo_guard_until:
                            self._follow_up_speech_frames = 0
                            continue

                        if active_brain == "fast":
                            with self._state_lock:
                                if self._follow_up_deadline < now_mono + 6.5:
                                    self._follow_up_deadline = now_mono + 6.5
                                    fup_deadline = self._follow_up_deadline
                            if not self._follow_up_popup_visible:
                                self._follow_up_popup_visible = True
                                self._set_status("follow_up", "", ttl_ms=6500, queued=q_cnt)
                        elif now_mono >= fup_deadline:
                            self.close_follow_up_window(hide_popup=True)
                            with self._azure_lock:
                                self._azure_paused = False
                            if self.use_azure_wake and not self._azure_running:
                                self._start_azure_listening()
                            continue
                        elif not self._follow_up_popup_visible:
                            rem_ms = max(1000, int((fup_deadline - now_mono) * 1000.0))
                            self._follow_up_popup_visible = True
                            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

                        self._emit_live_audio_visuals(pcm_data)

                        if self.vad_controller.is_followup_speech(prob, rms):
                            self._follow_up_speech_frames += 1
                        else:
                            self._follow_up_speech_frames = max(0, self._follow_up_speech_frames - 1)

                        req_frames = 4 if self.silero_vad.available else 5
                        if self._follow_up_speech_frames >= req_frames:
                            self._begin_listening_session(source="follow_up", matched_text="follow_up_vad")
                        continue

                    if active_brain == "fast":
                        continue

                    if now_mono < self._tts_echo_guard_until:
                        self.azure_wake_detected.clear()
                        continue

                    triggered = False
                    matched_text = ""

                    if self.use_azure_wake:
                        if self.azure_needs_restart.is_set():
                            self.azure_needs_restart.clear()
                            self._stop_azure_listening(async_stop=True)
                            self._start_azure_listening()
                        elif not self._azure_running:
                            self._start_azure_listening()

                        if self.use_azure_wake:
                            write_failed = False
                            with self._azure_lock:
                                self._azure_paused = False
                                if self.azure_push_stream is not None:
                                    try:
                                        self.azure_push_stream.write(clean_pcm)
                                    except Exception as e:
                                        logger.error(f"Azure push stream write failed: {e}")
                                        write_failed = True
                            if write_failed:
                                self._stop_azure_listening(async_stop=True)
                                self._start_azure_listening()
                                continue

                            if self.azure_wake_detected.is_set():
                                triggered = True
                                with self._state_lock:
                                    matched_text = self.azure_matched_text
                                self.azure_wake_detected.clear()
                    else:
                        if self.vosk_recognizer is None:
                            time.sleep(0.03)
                            continue

                        is_vocal = (prob >= 0.32) and (rms >= 40.0)
                        if is_vocal:
                            self._vosk_silence_frames = 0
                            self._vosk_speech_frames += 1
                            if self.vosk_recognizer.AcceptWaveform(clean_pcm):
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.Result())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_partial_matched = False
                            else:
                                try:
                                    pres = json.loads(self.vosk_recognizer.PartialResult())
                                    ptext = pres.get("partial", "")
                                except Exception:
                                    ptext = ""
                                if self._check_wake_word(ptext):
                                    self._vosk_partial_matched = True
                        elif self._vosk_speech_frames > 0 and self._vosk_silence_frames < 14:
                            self._vosk_silence_frames += 1
                            if self.vosk_recognizer.AcceptWaveform(clean_pcm):
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.Result())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_silence_frames = 14
                                self._vosk_partial_matched = False
                            elif (self._vosk_silence_frames >= 4 and self._vosk_partial_matched) or self._vosk_silence_frames >= 12:
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.FinalResult())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_silence_frames = 14
                                self._vosk_partial_matched = False

                    if triggered:
                        logger.info(f"🎯 Wake word detected | matched_text='{matched_text}'")
                        self._begin_listening_session(source="wake", matched_text=matched_text)
                else:
                    if self._is_input_popup_active():
                        self._force_sleep_reset()
                        continue

                    self._emit_live_audio_visuals(pcm_data)

                    clean_pcm, rms = self.audio_frontend.process_pcm(pcm_data)
                    prob = self.vad_controller.score_frame(clean_pcm, fallback_vad=self.strict_vad)
                    now_mono = time.monotonic()
                    vad_state = self.vad_controller.update_capture(prob, rms, now=now_mono)

                    with self._state_lock:
                        dg_session = self._active_dg_session
                        wake_mono = self._wake_mono
                        wake_source = self._wake_source
                        dg_first_text_mono = self._dg_first_text_mono

                    if dg_session is None:
                        self._handoff_active_session(abort_only=True)
                        continue

                    dg_session.send_audio(clean_pcm)

                    raw_final, raw_interim, dg_speech_final = dg_session.get_snapshot()
                    strip_tail = wake_source == "wake"
                    has_meaningful_text = bool(
                        self._strip_wake_prefix(raw_final, strip_tail=strip_tail)
                        or self._strip_wake_prefix(raw_interim, strip_tail=strip_tail)
                    )
                    eff_silence = self.vad_controller.get_silence_timeout(
                        voiced_s=vad_state["voiced_s"],
                        dg_speech_final=dg_speech_final,
                        has_transcript=has_meaningful_text,
                    )

                    if wake_source == "follow_up" and self._is_tts_speaking():
                        if vad_state["voiced_frames"] < 8:
                            logger.info("🔇 TTS started during brief follow-up noise. Aborting.")
                            self._handoff_active_session(abort_only=True)
                            continue
                        try:
                            from core.voice import tts
                            tts.stop_speaking()
                        except Exception:
                            pass

                    if (now_mono - wake_mono) > STT_MAX_DURATION_S:
                        logger.info("⏱️ Max command duration reached. Finalizing Deepgram stream.")
                        self._handoff_active_session(
                            abort_only=False,
                            voiced_s=vad_state["voiced_s"],
                            voiced_frames=vad_state["voiced_frames"],
                        )
                    elif not vad_state["has_spoken"] and not has_meaningful_text and (now_mono - wake_mono) > STT_MAX_WAIT_S:
                        logger.info("⏱️ No speech detected within timeout after wake. Ending capture.")
                        self._handoff_active_session(abort_only=True)
                    elif vad_state["has_spoken"] and not vad_state["in_speech"] and vad_state["silence_s"] >= eff_silence:
                        logger.info(
                            f"⏱️ End-of-speech reached (voiced={vad_state['voiced_s']:.2f}s, "
                            f"silence={vad_state['silence_s']:.2f}s, dg_sf={dg_speech_final}). Finalizing."
                        )
                        self._handoff_active_session(
                            abort_only=False,
                            voiced_s=vad_state["voiced_s"],
                            voiced_frames=vad_state["voiced_frames"],
                        )
                    elif (
                        not vad_state["has_spoken"]
                        and has_meaningful_text
                        and dg_speech_final
                        and dg_first_text_mono > 0.0
                        and (now_mono - dg_first_text_mono) >= 0.75
                    ):
                        logger.info("⏱️ Deepgram speech_final confirmed soft speech. Finalizing.")
                        self._handoff_active_session(
                            abort_only=False,
                            voiced_s=vad_state["voiced_s"],
                            voiced_frames=vad_state["voiced_frames"],
                        )

            except Exception as e:
                if not self.running:
                    break
                logger.error(f"Audio loop error: {e}")
                time.sleep(0.01)

    def get_command(self, is_retry=False):
        command = None
        while self.running:
            try:
                command = self.command_queue.get(timeout=0.5)
                break
            except queue.Empty:
                continue

        if not self.running or command is None:
            return ""

        if command:
            logger.info(f"📤 Command delivered to processor: '{command}'")

        return command

    def stop(self):
        logger.info("🛑 Stopping voice engine...")
        with self._state_lock:
            self.running = False
            self.is_awake = False
            self._follow_up_active = False
            self._follow_up_popup_visible = False
            self._session_id += 1
            dg = self._active_dg_session
            self._active_dg_session = None

        if dg is not None:
            dg.abort()
        try:
            self._finalize_queue.put_nowait(None)
        except Exception:
            pass
        interrupt.clear_interrupt()

        if (
            self.listen_thread is not None
            and self.listen_thread.is_alive()
            and threading.current_thread() is not self.listen_thread
        ):
            self.listen_thread.join(timeout=2.5)

        if (
            self._finalize_thread is not None
            and self._finalize_thread.is_alive()
            and threading.current_thread() is not self._finalize_thread
        ):
            self._finalize_thread.join(timeout=1.5)

        self._stop_azure_listening(async_stop=False)
        self.deepgram_stt.shutdown()
        self._close_audio_stream()
        logger.info("✅ Voice engine stopped.")


try:
    engine = UnifiedVoiceAssistant()
except Exception as e:
    logger.critical(f"Failed to initialize voice engine: {e}. Falling back to dummy engine.")

    class _DummyEngine:
        mic_available = False

        def __init__(self):
            self.mic_available = False
            self.running = False

        def start(self):
            pass

        def stop(self):
            pass

        def get_command(self, is_retry=False):
            return ""

        def trigger_manual_wake(self):
            return False

        def open_follow_up_window(self, duration_s=6.5, queued=0):
            pass

        def close_follow_up_window(self, hide_popup=True):
            pass

        def set_follow_up_queued_count(self, count=0):
            pass

        def is_capturing_speech(self):
            return False

        def recover_after_sleep(self):
            return False

    engine = _DummyEngine()


def start_background_wake_word_listener():
    engine.start()


def listen():
    if not getattr(engine, "mic_available", False):
        return ""
    return engine.get_command()


def trigger_manual_wake() -> bool:
    if not getattr(engine, "mic_available", False):
        return False
    return bool(engine.trigger_manual_wake())


def open_follow_up_window(duration_s: float = 6.5, queued: int = 0) -> None:
    if not getattr(engine, "mic_available", False):
        return
    engine.open_follow_up_window(duration_s=duration_s, queued=queued)


def close_follow_up_window(hide_popup: bool = True) -> None:
    engine.close_follow_up_window(hide_popup=hide_popup)


def set_follow_up_queued_count(count: int) -> None:
    if not getattr(engine, "mic_available", False):
        return
    engine.set_follow_up_queued_count(count)


def is_capturing_speech() -> bool:
    if not getattr(engine, "mic_available", False):
        return False
    return bool(engine.is_capturing_speech())


def recover_after_sleep() -> bool:
    if not getattr(engine, "mic_available", False):
        return False
    if hasattr(engine, "recover_after_sleep"):
        return bool(engine.recover_after_sleep())
    return False


if __name__ == "__main__":
    try:
        start_background_wake_word_listener()
        logger.info("Voice module ready")
        while True:
            command = listen()
            if command:
                pass
    except KeyboardInterrupt:
        engine.stop()
    except Exception as e:
        logger.error(f"Main loop fatal error: {e}", exc_info=True)
        engine.stop()
