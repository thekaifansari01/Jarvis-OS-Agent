import os
import re
import sys
import time
import math
import array
import shutil
import zipfile
import operator
import threading
import queue
import urllib.request
import pyaudio
import json
import requests
import webrtcvad
from collections import deque
from vosk import Model as VoskModel, KaldiRecognizer, SetLogLevel
from dotenv import load_dotenv

try:
    import numpy as np
except Exception:
    np = None

from core.logger.logger import logger
from core.voice.stt_status import update_stt_status, update_stt_audio
from core.voice.stt_engines import SileroVadOnnx, GroqWhisperSTT, AmbientNoiseTracker
from core.voice import interrupt
from deepgram import DeepgramClient, LiveTranscriptionEvents, LiveOptions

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
AZURE_TTS_VOICE = "hi-IN-MadhurNeural"

DEEPGRAM_API_KEY = (os.getenv("DEEPGRAM_API_KEY") or "").strip()
STT_PROVIDER = (os.getenv("STT_PROVIDER") or "auto").strip().lower()

if not DEEPGRAM_API_KEY:
    logger.warning("DEEPGRAM_API_KEY missing in .env file.")
else:
    logger.info("Deepgram API Key found.")

deepgram = DeepgramClient(DEEPGRAM_API_KEY) if DEEPGRAM_API_KEY else None
update_stt_status("idle", "")

VOSK_MODEL_NAME = "vosk-model-small-en-in-0.4"
VOSK_MODEL_URL = f"https://alphacephei.com/vosk/models/{VOSK_MODEL_NAME}.zip"
VOSK_MODEL_PATH = "Data/model/vosk-model-small"
VOSK_DOWNLOAD_DIR = "Data/model/_download"

MEMORY_DIR_PATH = "Data/jarvis_memory"
LTM_GRAPH_PATH = os.path.join(MEMORY_DIR_PATH, "lifetime_graph.json")
CHAT_HISTORY_PATH = os.path.join(MEMORY_DIR_PATH, "master_chat_history.jsonl")
DAILY_SUMMARIES_PATH = os.path.join(MEMORY_DIR_PATH, "daily_summaries.jsonl")

_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:hey\s+|ok(?:ay)?\s+|हे\s+|ओके\s+)?(?:jarvis|जार्विस|जर्विस)[\s,!.:;।-]+(.+)$",
    re.IGNORECASE,
)
_CMD_PUNCT_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥]+")


def download_vosk_model():
    os.makedirs(VOSK_DOWNLOAD_DIR, exist_ok=True)
    zip_path = os.path.join(VOSK_DOWNLOAD_DIR, f"{VOSK_MODEL_NAME}.zip")

    logger.info(f"Downloading Vosk model from {VOSK_MODEL_URL} ...")

    try:
        req = urllib.request.Request(VOSK_MODEL_URL, headers={"User-Agent": "Jarvis-STT/1.0"})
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
                        bar_length = 30
                        filled = int(bar_length * percent // 100)
                        bar = "█" * filled + "░" * (bar_length - filled)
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
        "Kaif": 4,
        "Ansari": 4,
        "Mindly": 3,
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
        "Desktop": 2,
        "Documents": 2,
        "Downloads": 2,
        "Screenshot": 2,
        "Brightness": 2,
        "Volume": 2,
        "Bluetooth": 2,
        "WiFi": 2,
        "Kandhla": 3,
        "Muzaffarnagar": 2,
        "Shamli": 2,
        "Karo": 2,
        "Kholo": 2,
    }

    DIRECT_PHONETIC_ALIASES = {
        "kaf": "kaif",
        "caf": "kaif",
        "kayf": "kaif",
        "qaif": "kaif",
        "kef": "kaif",
        "caif": "kaif",
        "kaiph": "kaif",
        "kefh": "kaif",
        "caff": "kaif",
        "kaff": "kaif",
        "ansaree": "ansari",
        "ansary": "ansari",
        "unsari": "ansari",
        "ansarii": "ansari",
        "jarviz": "jarvis",
        "jarves": "jarvis",
        "jaarvis": "jarvis",
        "watsapp": "whatsapp",
        "whatsap": "whatsapp",
        "githab": "github",
        "termax": "termux",
    }

    NAME_CONTEXT_TRIGGERS = {
        "cap", "cab", "calf", "cave", "chef", "safe", "case", "cash",
        "cast", "care", "camp", "cake", "cafe", "half", "kept", "cat"
    }

    PROTECTED_WORDS = {
        "the", "and", "for", "with", "this", "that", "from", "have", "what",
        "when", "where", "which", "who", "whom", "whose", "why", "how", "can",
        "cat", "car", "cap", "cab", "calf", "call", "care", "case", "cash",
        "cast", "card", "cart", "calm", "came", "camp", "cake", "cafe", "half",
        "safe", "save", "same", "name", "game", "time", "file", "files", "line",
        "code", "word", "words", "world", "worlds", "work", "works", "walk",
        "wall", "want", "warm", "wash", "watch", "water", "wave", "way", "week",
        "well", "went", "were", "west", "wheel", "while", "white", "whole",
        "wide", "wife", "wild", "will", "wind", "wine", "wing", "winter",
        "wire", "wise", "wish", "woman", "women", "wonder", "wood", "wool",
        "yard", "year", "yellow", "yes", "yesterday", "yet", "you", "young",
        "your", "zero", "zone", "open", "close", "start", "stop", "run", "make",
        "create", "delete", "remove", "send", "read", "write", "check", "find",
        "search", "play", "pause", "mute", "unmute", "lock", "unlock", "mail",
        "email", "message", "folder", "project", "app", "application", "system",
        "agent", "user", "info", "data", "unknown", "today", "tomorrow", "thing",
        "stuff", "hello", "okay", "thanks", "thank", "please", "sorry", "help",
        "actually", "however", "nothing", "someone", "something", "everyone",
        "anyone", "always", "never", "maybe", "really", "pretty", "already",
        "because", "before", "after", "during", "without", "between", "through",
        "another", "should", "would", "could", "might", "still", "there",
        "their", "these", "those", "about", "above", "below", "under", "again",
        "being", "doing", "going", "coming", "getting", "trying", "using",
        "running", "working", "looking", "waiting", "thinking", "talking",
        "listening", "speaking", "morning", "evening", "night", "welcome",
        "great", "awesome", "perfect", "alright", "sure", "right", "wrong",
        "first", "second", "third", "every", "other", "different", "important",
        "possible", "available", "general", "current", "default", "example",
        "problem", "question", "answer", "result", "status", "error", "warning",
        "debug", "update", "change", "reset", "false", "true", "none", "null",
        "mera", "meri", "mere", "naam", "hai", "hain", "hoon", "tha", "thi",
        "aur", "par", "lekin", "kya", "kaise", "kab", "kahan", "kyun", "isko",
        "usko", "apna", "apni", "bhai", "yaar", "ek", "do", "teen", "bhi", "toh",
        "nahi", "mat", "kar", "karo", "karna", "kardo", "bolo", "batao", "dekho",
        "suno", "chalo", "abhi", "aaj", "kal", "wala", "wali", "wale", "acha",
        "theek", "haan", "bhej", "bhejo", "khol", "kholo", "band", "chala", "chalao"
    }

    WORLD_LEFT_CONTEXT = {
        "hello", "whole", "real", "wide", "modern", "virtual", "digital",
        "entire", "outside", "around", "across", "save", "change", "rule",
        "open", "new", "old", "third", "first", "free", "material", "natural",
        "physical", "under", "dream", "fantasy", "future", "ancient", "best",
        "biggest", "largest", "fastest", "richest", "most"
    }

    WORLD_RIGHT_CONTEXT = {
        "cup", "war", "map", "record", "records", "wide", "bank", "health",
        "trade", "series", "tour", "champion", "championship", "peace",
        "population", "history", "economy", "news", "leader", "leaders",
        "order", "view", "famous", "class", "largest", "biggest", "best",
        "worst", "ending"
    }

    WORD_LEFT_CONTEXT = {
        "microsoft", "ms", "wake", "key", "pass", "code", "single", "every",
        "last", "one", "english", "hindi", "root", "buzz", "cross", "sight",
        "spoken", "written", "exact", "right", "wrong", "bad", "good", "swear",
        "curse", "magic", "secret", "another", "other", "each", "vocabulary"
    }

    WORD_RIGHT_CONTEXT = {
        "file", "files", "document", "documents", "doc", "docs", "docx",
        "count", "meaning", "meanings", "definition", "processor", "processing",
        "pad", "press", "wordpress", "list", "play", "search", "limit",
        "length", "boundary", "embeddings", "embedding", "vector", "token",
        "tokens", "level", "choice", "game", "puzzle", "format", "app"
    }

    def __init__(self):
        self._lock = threading.RLock()
        self._ltm_mtime = -1.0
        self._history_mtime = -1.0
        self._summary_mtime = -1.0
        self._ltm_entities = {}
        self._history_entities = {}
        self._summary_entities = {}
        self._merged_keywords = []
        self._merged_keyterms = []
        self._known_proper_nouns = {}
        self._rebuild_merged_state()

    @staticmethod
    def _edit_distance(s1, s2):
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
                insertions = prev_row[j + 1] + 1
                deletions = curr_row[j] + 1
                substitutions = prev_row[j] + (c1 != c2)
                curr_row.append(min(insertions, deletions, substitutions))
            prev_row = curr_row
        return prev_row[-1]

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
        if low in self.PROTECTED_WORDS:
            return False
        if low.isdigit():
            return False
        if low.startswith(("open", "close", "click", "scroll")):
            return False
        return True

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

    def _extract_from_text_into(self, text, target_dict, base_boost=3):
        if not text or not isinstance(text, str):
            return

        patterns = [
            r"(?:mera\s+naam|my\s+name\s+is|i\s+am|main\s+hoon|call\s+me)\s+([A-Za-z]{3,18}(?:\s+[A-Za-z]{3,18})?)",
            r"(?:mail|email|whatsapp|message|call)\s+(?:to\s+|karo\s+|kardo\s+)?([A-Za-z]{3,18})",
            r"([A-Za-z]{3,18})\s+(?:ko\s+mail|ko\s+whatsapp|ko\s+message|ko\s+call)",
        ]

        for pat in patterns:
            for match in re.finditer(pat, text, flags=re.IGNORECASE):
                group_val = match.group(1)
                for token in re.findall(r"[A-Za-z]{3,18}", group_val):
                    if self._is_valid_entity_token(token):
                        canon = token.capitalize()
                        target_dict[canon] = max(target_dict.get(canon, 0), base_boost)

        for cap_word in re.findall(r"(?<=[a-z0-9,]\s)\b[A-Z][a-z]{2,17}\b", text):
            if self._is_valid_entity_token(cap_word):
                target_dict[cap_word] = max(target_dict.get(cap_word, 0), 2)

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
        tier0_items = {}
        for word, boost in self.TIER_0_SEEDS.items():
            tier0_items[word.lower()] = (word, int(boost))

        dynamic_items = {}
        for source_dict in (self._ltm_entities, self._history_entities, self._summary_entities):
            for word, boost in source_dict.items():
                low = word.lower()
                if low in tier0_items:
                    prev_word, prev_boost = tier0_items[low]
                    tier0_items[low] = (prev_word, max(prev_boost, int(boost)))
                elif low in dynamic_items:
                    prev_word, prev_boost = dynamic_items[low]
                    dynamic_items[low] = (prev_word, max(prev_boost, int(boost)))
                else:
                    dynamic_items[low] = (word, int(boost))

        sorted_tier0 = sorted(
            tier0_items.values(),
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )
        remaining_slots = max(0, 60 - len(sorted_tier0))
        sorted_dynamic = sorted(
            dynamic_items.values(),
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )[:remaining_slots]

        sorted_items = sorted(
            sorted_tier0 + sorted_dynamic,
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )[:60]

        self._merged_keywords = [f"{w}:{b}" for w, b in sorted_items]
        self._merged_keyterms = [w for w, _ in sorted_items[:36]]
        self._known_proper_nouns = {w.lower(): b for w, b in sorted_items}

    def refresh_if_needed(self):
        with self._lock:
            changed = False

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

    def get_deepgram_keywords(self):
        self.refresh_if_needed()
        with self._lock:
            return list(self._merged_keywords)

    def get_deepgram_keyterms(self):
        self.refresh_if_needed()
        with self._lock:
            return list(self._merged_keyterms)

    def select_best_transcript(self, alternatives):
        if not alternatives:
            return "", 0.0
        primary = getattr(alternatives[0], "transcript", "") or ""
        primary_conf = getattr(alternatives[0], "confidence", None)
        primary_conf_f = float(primary_conf) if primary_conf is not None else 0.85
        if not primary.strip() or len(alternatives) == 1:
            return primary, primary_conf_f

        with self._lock:
            known = dict(self._known_proper_nouns)

        def _score_candidate(alt, idx):
            txt = (getattr(alt, "transcript", "") or "").strip()
            if not txt:
                return -999.0
            raw_conf = getattr(alt, "confidence", None)
            conf = float(raw_conf) if raw_conf is not None else 0.85
            tokens = re.findall(r"[a-zA-Z]+", txt.lower())
            entity_bonus = 0.0
            for t in tokens:
                if t in known:
                    entity_bonus += 0.06 * known[t]
                elif t in self.DIRECT_PHONETIC_ALIASES:
                    entity_bonus -= 0.05
            rank_penalty = idx * 0.03
            return conf + entity_bonus - rank_penalty

        best_alt = max(
            enumerate(alternatives[:3]),
            key=lambda item: _score_candidate(item[1], item[0])
        )[1]
        best_txt = getattr(best_alt, "transcript", "") or primary
        best_c = getattr(best_alt, "confidence", None)
        best_conf = float(best_c) if best_c is not None else primary_conf_f
        return best_txt, best_conf

    def _resolve_word_vs_world(self, tokens):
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
                if next_w not in self.WORD_RIGHT_CONTEXT:
                    target_base = "world"

            if target_base is None:
                if prev_w in self.WORLD_LEFT_CONTEXT or next_w in self.WORLD_RIGHT_CONTEXT:
                    target_base = "world"
                elif prev_w in self.WORD_LEFT_CONTEXT or next_w in self.WORD_RIGHT_CONTEXT:
                    target_base = "word"

            if target_base is not None:
                replacement = target_base + ("s" if is_plural else "")
                prefix = re.match(r"^[^a-zA-Z]*", tok).group(0)
                suffix = re.search(r"[^a-zA-Z]*$", tok).group(0)
                out[i] = f"{prefix}{replacement}{suffix}"

        return out

    def repair_transcript(self, text):
        if not text or not text.strip():
            return ""

        raw_tokens = text.strip().split()
        if not raw_tokens:
            return ""

        repaired = []
        n = len(raw_tokens)

        for i, raw_tok in enumerate(raw_tokens):
            prefix = re.match(r"^[^a-zA-Z0-9]*", raw_tok).group(0)
            suffix = re.search(r"[^a-zA-Z0-9]*$", raw_tok).group(0)
            core = raw_tok[len(prefix):len(raw_tok) - len(suffix)] if (len(prefix) + len(suffix)) < len(raw_tok) else raw_tok
            low = core.lower()

            if not low or not low.isalpha():
                repaired.append(raw_tok)
                continue

            if low in self.DIRECT_PHONETIC_ALIASES:
                fixed = self.DIRECT_PHONETIC_ALIASES[low]
                repaired.append(f"{prefix}{fixed}{suffix}")
                continue

            prev_low = re.sub(r"[^a-z]", "", raw_tokens[i - 1].lower()) if i > 0 else ""
            prev2_low = re.sub(r"[^a-z]", "", raw_tokens[i - 2].lower()) if i > 1 else ""
            prev3_low = re.sub(r"[^a-z]", "", raw_tokens[i - 3].lower()) if i > 2 else ""
            next_low = re.sub(r"[^a-z]", "", raw_tokens[i + 1].lower()) if (i + 1) < n else ""

            is_name_context = (
                (prev_low == "naam" and prev2_low in ("mera", "apna"))
                or (prev_low == "is" and prev2_low == "name" and prev3_low == "my")
                or next_low in ("ansari", "ansaree", "ansary")
            )

            if is_name_context and (low in self.NAME_CONTEXT_TRIGGERS or self._edit_distance(low, "kaif") <= 1):
                repaired.append(f"{prefix}kaif{suffix}")
                continue

            repaired.append(raw_tok)

        repaired = self._resolve_word_vs_world(repaired)
        return " ".join(repaired).strip()


class UnifiedVoiceAssistant:
    IGNORE_COMMANDS = {
        "", "okay", "ok", "jarvis", "hey jarvis", "thanks", "thank you",
        "hmm", "hm", "haan", "ha", "ah", "uh", "um", "er", "oh",
        "theek hai", "hello", "hi", "also", "so", "the", "yeah",
        "yes", "no", "you", "and", "or", "but", "well", "huh", "wow",
        "हाँ", "हां", "ठीक है", "ओके", "जार्विस", "हे जार्विस", "धन्यवाद", "शुक्रिया"
    }

    FOLLOW_UP_DISMISS_WORDS = {
        "bas", "bas karo", "rehne do", "kuch nahi", "nothing",
        "thats all", "that s all", "nevermind", "never mind",
        "done", "okay done", "ok done", "theek hai bas",
        "chhod do", "no thanks", "nahi", "khatam",
        "बस", "बस करो", "रहने दो", "कुछ नहीं", "छोड़ दो", "नहीं", "खत्म", "ठीक है बस"
    }

    CONNECTOR_TAIL_WORDS = {
        "aur", "and", "phir", "fir", "then", "ke", "ki", "ka", "ko",
        "mein", "me", "par", "pe", "se", "to", "toh", "ya", "or",
        "with", "for", "of", "in", "on", "uske", "usme", "iske", "isme",
        "wala", "wali", "kar", "karke", "baad",
        "और", "फिर", "के", "की", "का", "को", "में", "पर", "से", "तो", "या"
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
        self._dsp_lock = threading.RLock()
        self._dg_send_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._azure_lock = threading.RLock()
        self._azure_teardown_lock = threading.Lock()
        self._start_lock = threading.Lock()

        self.mic_available = False
        self.running = True
        self.listen_thread = None
        self.command_queue = queue.Queue()
        self.vosk_model = None
        self.vosk_recognizer = None
        self.audio = None
        self.stream = None

        self.stt_provider = STT_PROVIDER if STT_PROVIDER in ("auto", "groq", "deepgram") else "auto"
        self._active_stt_mode = "groq"
        self._groq_audio_frames = []
        self._groq_speech_frames = 0
        self._groq_first_speech_idx = -1
        self._groq_last_speech_idx = -1

        self.dg_connection = None
        self._dg_ready = False
        self._dg_connected_at = 0.0
        self._dg_connect_failed = False
        self._dg_connect_event = threading.Event()
        self._pending_dg_audio = deque(maxlen=180)
        self._preroll_frames = deque(maxlen=16)

        self.is_awake = False
        self._wake_source = "wake"
        self._finalizing = False
        self._dg_finalized = False
        self._dg_flush_event = threading.Event()
        self.connection_established = False
        self._dg_session_id = 0

        self._follow_up_active = False
        self._follow_up_deadline = 0.0
        self._follow_up_speech_frames = 0
        self._follow_up_queued = 0
        self._follow_up_empty_streak = 0
        self._follow_up_popup_visible = False
        self._tts_echo_guard_until = 0.0
        self._manual_wake_event = threading.Event()

        self._vosk_silence_frames = 15
        self._vosk_speech_frames = 0
        self._vosk_partial_matched = False
        self._was_system_busy = False
        self._non_speech_frames = 0
        self.RATE = 16000
        self.CHUNK = 480

        self.use_azure_wake = False
        self._azure_running = False
        self.azure_speechsdk = None
        self.azure_speech_config = None
        self.azure_keyword_model = None
        self.azure_recognizer = None
        self.azure_push_stream = None
        self.azure_wake_detected = threading.Event()
        self.azure_needs_restart = threading.Event()
        self.azure_matched_text = "jarvis (azure)"

        self.frame_history = deque(maxlen=45)
        self._hp_prev_x = 0.0
        self._hp_prev_y = 0.0
        self._pre_prev_y = 0.0
        self._dg_hp_prev_x = 0.0
        self._dg_hp_prev_y = 0.0
        self._noise_floor_rms = 60.0
        self._agc_gain = 1.2
        self._last_reset_time = 0.0
        self._vis_noise_floor = 0.0025
        self._vis_peak = 0.025
        self._vis_bands_state = [0.0] * 5
        self._prepare_vis_fft()
        self.vocab_manager = DynamicVocabularyManager()
        self.ambient_tracker = AmbientNoiseTracker(window_size=80, initial_floor=85.0)
        self.silero_vad = SileroVadOnnx(sample_rate=self.RATE)
        self.groq_stt = GroqWhisperSTT(sample_rate=self.RATE)

        primary_name = (
            f"Groq Whisper ({self.groq_stt.model})"
            if (self.stt_provider in ("auto", "groq") and self.groq_stt.is_available())
            else "Deepgram nova-2 (multi)"
        )
        vad_name = "Silero ONNX" if self.silero_vad.available else "WebRTC"
        logger.info(f"STT Hybrid Engine ready | primary={primary_name} | vad={vad_name} | provider={self.stt_provider}")

        try:
            self.vad = webrtcvad.Vad(2)
            self.strict_vad = webrtcvad.Vad(3)
            self.MAX_SILENCE_TIMEOUT = 1.15
            self.MAX_WAIT_TIMEOUT = 4.2
            self.MAX_TRANSCRIPT_IDLE_TIMEOUT = 1.85
            self.MAX_COMMAND_DURATION = 25.0

            self.WAKE_WORDS = ["jarvis", "hey jarvis"]
            self.DECOY_WORDS = [
                "hello", "computer", "hi", "okay", "yes", "no", "stop",
                "test", "mike", "testing", "one",
                "two", "three", "alpha", "beta", "noise", "background", "something"
            ]

            self._init_wake_engine()

            self.audio = pyaudio.PyAudio()
            self.stream = self.audio.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK
            )

            self.current_transcript = ""
            self.interim_text = ""
            self.live_text = ""
            self.command_done = threading.Event()
            self.last_speech_time = 0.0
            self.last_transcript_time = 0.0
            self.wake_time = 0.0
            self.first_speech_time = 0.0
            self.has_spoken = False

            self.mic_available = True
            logger.info("Microphone initialized successfully. Voice input ENABLED.")

        except Exception as e:
            self.mic_available = False
            logger.warning(f"Microphone not available — voice input DISABLED. Reason: {e}")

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
                raw_rms = self._compute_raw_rms(pcm_data) / 32768.0
                norm_e = math.tanh(max(0.0, raw_rms - 0.004) * 22.0)
                update_stt_audio(norm_e, [norm_e * 0.65, norm_e * 0.88, norm_e, norm_e * 0.88, norm_e * 0.65])
        except Exception:
            pass

    def _set_status(self, status, text, interim="", ttl_ms=0, queued=0, session_id=None):
        with self._status_lock:
            if session_id is not None:
                with self._state_lock:
                    if (
                        not self.is_awake
                        or self._finalizing
                        or self.command_done.is_set()
                        or session_id != self._dg_session_id
                    ):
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
    def _strip_wake_prefix(text: str) -> str:
        s = str(text or "").strip()
        if not s:
            return ""
        m = _WAKE_PREFIX_RE.match(s)
        if m:
            rest = m.group(1).strip()
            if rest:
                return rest
        return s

    def _ends_with_connector(self, text: str) -> bool:
        cleaned = _CMD_PUNCT_RE.sub(" ", str(text or "").lower()).strip()
        words = cleaned.split()
        if not words:
            return False
        return words[-1] in self.CONNECTOR_TAIL_WORDS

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
                    region=AZURE_SPEECH_REGION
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

    def _reset_dsp_state(self):
        with self._dsp_lock:
            self._hp_prev_x = 0.0
            self._hp_prev_y = 0.0
            self._pre_prev_y = 0.0
            self._non_speech_frames = 0
            self.frame_history.clear()
            for _ in range(10):
                self.frame_history.append((False, False, 0.0, 0.0, 0.0))
        self._vosk_silence_frames = 15
        self._vosk_speech_frames = 0
        self._vosk_partial_matched = False

    @staticmethod
    def _compute_raw_rms(pcm_data):
        samples = array.array("h")
        samples.frombytes(pcm_data)
        n_samples = len(samples)
        if n_samples == 0:
            return 0.0
        sum_sq = sum(map(operator.mul, samples, samples))
        return math.sqrt(sum_sq / float(n_samples))

    def _condition_deepgram_audio(self, pcm_data):
        samples = array.array("h")
        samples.frombytes(pcm_data)
        n_samples = len(samples)
        if n_samples == 0:
            return pcm_data

        with self._dsp_lock:
            hp_prev_x = self._dg_hp_prev_x
            hp_prev_y = self._dg_hp_prev_y

        hp_alpha = 0.967
        out_samples = array.array("h", [0] * n_samples)

        for i in range(n_samples):
            x = float(samples[i])
            hp_y = hp_alpha * (hp_prev_y + x - hp_prev_x)
            hp_prev_x = x
            hp_prev_y = hp_y
            iv = int(hp_y)
            if iv > 32767:
                iv = 32767
            elif iv < -32768:
                iv = -32768
            out_samples[i] = iv

        with self._dsp_lock:
            self._dg_hp_prev_x = hp_prev_x
            self._dg_hp_prev_y = hp_prev_y
        return out_samples.tobytes()

    def _analyze_and_condition_audio(self, pcm_data):
        try:
            is_speech_v2 = self.vad.is_speech(pcm_data, self.RATE)
        except Exception:
            is_speech_v2 = False

        try:
            is_speech_v3 = self.strict_vad.is_speech(pcm_data, self.RATE)
        except Exception:
            is_speech_v3 = False

        samples = array.array("h")
        samples.frombytes(pcm_data)
        n_samples = len(samples)
        if n_samples == 0:
            return pcm_data

        with self._dsp_lock:
            hp_prev_x = self._hp_prev_x
            hp_prev_y = self._hp_prev_y
            pre_prev_y = self._pre_prev_y
            noise_floor = self._noise_floor_rms
            agc_gain = self._agc_gain
            non_speech_frames = self._non_speech_frames

        sum_sq = sum(map(operator.mul, samples, samples))
        zero_crossings = 0
        prev_raw = samples[0]

        hp_alpha = 0.967
        pre_coeff = 0.14
        filtered = [0.0] * n_samples

        for i in range(n_samples):
            s = samples[i]
            if (s >= 0 and prev_raw < 0) or (s < 0 and prev_raw >= 0):
                zero_crossings += 1
            prev_raw = s

            x = float(s)
            hp_y = hp_alpha * (hp_prev_y + x - hp_prev_x)
            hp_prev_x = x
            hp_prev_y = hp_y

            out_y = hp_y - pre_coeff * pre_prev_y
            pre_prev_y = hp_y
            filtered[i] = out_y

        raw_rms = math.sqrt(sum_sq / float(n_samples))
        zcr = zero_crossings / float(n_samples)
        self.ambient_tracker.update(raw_rms)

        if not is_speech_v3:
            non_speech_frames += 1
            if raw_rms < noise_floor:
                noise_floor = (0.94 * noise_floor) + (0.06 * max(25.0, raw_rms))
            elif raw_rms < max(450.0, noise_floor * 1.8):
                noise_floor = (0.96 * noise_floor) + (0.04 * max(25.0, raw_rms))
            elif non_speech_frames >= 25 and raw_rms < 2500.0:
                noise_floor = (0.95 * noise_floor) + (0.05 * max(25.0, raw_rms))
        else:
            non_speech_frames = 0

        if is_speech_v3 or raw_rms > (noise_floor * 1.4):
            if raw_rms > 60.0:
                desired_gain = 2300.0 / raw_rms
                desired_gain = max(1.0, min(2.6, desired_gain))
                agc_gain = (0.75 * agc_gain) + (0.25 * desired_gain)
        else:
            agc_gain = (0.90 * agc_gain) + (0.10 * 1.0)

        out_samples = array.array("h", [0] * n_samples)

        for i in range(n_samples):
            val = int(filtered[i] * agc_gain)
            if val > 32767:
                val = 32767
            elif val < -32768:
                val = -32768
            out_samples[i] = val

        cond_sum_sq = sum(map(operator.mul, out_samples, out_samples))
        cond_rms = math.sqrt(cond_sum_sq / float(n_samples))

        with self._dsp_lock:
            self._hp_prev_x = hp_prev_x
            self._hp_prev_y = hp_prev_y
            self._pre_prev_y = pre_prev_y
            self._noise_floor_rms = noise_floor
            self._agc_gain = agc_gain
            self._non_speech_frames = non_speech_frames
            self.frame_history.append((is_speech_v2, is_speech_v3, raw_rms, cond_rms, zcr))

        return out_samples.tobytes()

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
        now = time.time()
        with self._state_lock:
            last_reset = self._last_reset_time
        if (now - last_reset) < 0.75:
            logger.debug("Wake rejected: post-reset cooldown active.")
            return False

        clean_text = (text or "").strip().lower()
        if clean_text and "jarvis" not in clean_text:
            logger.debug(f"Wake rejected: mismatched keyword text '{clean_text}'.")
            return False

        if duration_ms > 0.0 and (duration_ms < 210.0 or duration_ms > 1950.0):
            logger.debug(f"Wake rejected: invalid duration {duration_ms:.1f}ms.")
            return False

        with self._dsp_lock:
            frames = list(self.frame_history)
            noise_floor = self._noise_floor_rms

        if len(frames) < 6:
            return False

        v2_count = 0
        v3_count = 0
        max_contiguous_v2 = 0
        current_run = 0
        gap_allowance = 0
        speech_rms_values = []
        speech_zcr_values = []

        for is_v2, is_v3, raw_rms, cond_rms, zcr in frames:
            is_real_vocal = is_v3 or (is_v2 and raw_rms > max(110.0, noise_floor * 1.25))
            if is_real_vocal:
                v2_count += 1
                current_run += 1
                gap_allowance = 0
                speech_rms_values.append(raw_rms)
                speech_zcr_values.append(zcr)
                if current_run > max_contiguous_v2:
                    max_contiguous_v2 = current_run
            else:
                if current_run > 0 and gap_allowance == 0:
                    gap_allowance = 1
                else:
                    current_run = 0
                    gap_allowance = 0
            if is_v3 and raw_rms > max(120.0, noise_floor * 1.30):
                v3_count += 1

        if v2_count < 6 or v3_count < 2 or max_contiguous_v2 < 4:
            logger.debug(
                f"Wake rejected: insufficient VAD density "
                f"(v2={v2_count}, v3={v3_count}, run={max_contiguous_v2})."
            )
            return False

        if not speech_rms_values:
            return False

        peak_rms = max(speech_rms_values)
        mean_rms = sum(speech_rms_values) / len(speech_rms_values)
        mean_zcr = sum(speech_zcr_values) / len(speech_zcr_values)

        min_peak_required = max(145.0, noise_floor * 1.40)
        min_mean_required = max(95.0, noise_floor * 1.18)

        if peak_rms < min_peak_required or mean_rms < min_mean_required:
            logger.debug(
                f"Wake rejected: low vocal SNR "
                f"(peak={peak_rms:.1f}, mean={mean_rms:.1f}, floor={noise_floor:.1f})."
            )
            return False

        if mean_zcr < 0.012 or mean_zcr > 0.46:
            logger.debug(f"Wake rejected: out-of-bounds ZCR ({mean_zcr:.3f}).")
            return False

        return True

    def _verify_azure_wake(self, text, duration_ms):
        return self._verify_wake_acoustics(text, duration_ms)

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
                logger.debug(f"Vosk wake rejected: low confidence ({conf:.2f}) for '{text}'.")
                return False, ""

        if self._vosk_speech_frames < 6:
            logger.debug(f"Vosk wake rejected: too few vocal frames ({self._vosk_speech_frames}).")
            return False, ""

        if not self._verify_wake_acoustics(text, duration_ms):
            return False, ""

        return True, text

    def _start_azure_listening(self):
        with self._azure_lock:
            if not self.use_azure_wake or self.azure_speechsdk is None or self._azure_running:
                return
            try:
                self._reset_dsp_state()
                audio_format = self.azure_speechsdk.audio.AudioStreamFormat(
                    samples_per_second=self.RATE,
                    bits_per_sample=16,
                    channels=1
                )
                self.azure_push_stream = self.azure_speechsdk.audio.PushAudioInputStream(stream_format=audio_format)
                audio_config = self.azure_speechsdk.AudioConfig(stream=self.azure_push_stream)

                self.azure_recognizer = self.azure_speechsdk.SpeechRecognizer(
                    speech_config=self.azure_speech_config,
                    audio_config=audio_config
                )

                def on_recognized(evt):
                    try:
                        with self._state_lock:
                            if self.is_awake or not self.running or self._follow_up_active:
                                return
                        if evt.result.reason == self.azure_speechsdk.ResultReason.RecognizedKeyword:
                            detected_text = getattr(evt.result, "text", "") or "jarvis"
                            duration_ms = self._extract_duration_ms(evt.result)
                            if self._verify_azure_wake(detected_text, duration_ms):
                                with self._state_lock:
                                    self.azure_matched_text = f"{detected_text} (azure)"
                                logger.info(
                                    f"🎯 Azure wake word detected | text='{detected_text}' | duration={duration_ms:.0f}ms"
                                )
                                self.azure_wake_detected.set()
                            else:
                                self.azure_needs_restart.set()
                    except Exception as e:
                        logger.debug(f"Azure recognized callback error: {e}")

                def on_canceled(evt):
                    try:
                        cancellation = evt.result.cancellation_details
                        logger.debug(f"Azure keyword canceled | reason={cancellation.reason}")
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

                silence_preroll = b"\x00" * (self.CHUNK * 2 * 6)
                self.azure_push_stream.write(silence_preroll)
                logger.info("🎧 Azure keyword recognition started.")
            except Exception as e:
                logger.error(f"❌ Azure keyword recognition start failed: {e}")
                self._stop_azure_listening()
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
            rec = self.azure_recognizer
            push_stream = self.azure_push_stream
            self.azure_recognizer = None
            self.azure_push_stream = None
            self._azure_running = False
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
            self.listen_thread = threading.Thread(target=self._audio_loop, daemon=True)
            self.listen_thread.start()
            engine_name = "Azure (on-device)" if self.use_azure_wake else "Vosk"
            logger.info(f"✅ Wake word listener active | engine={engine_name} | word='Jarvis' / 'Hey Jarvis'")

    def play_wake_sound(self):
        try:
            play_ui_sfx("wake")
        except Exception:
            pass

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
            q_cnt = self._follow_up_queued

        if self.use_azure_wake:
            self._stop_azure_listening(async_stop=True)

        if not currently_awake and not self._is_tts_speaking():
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

        if hide_popup and not currently_awake and was_vis:
            self._set_status("idle", "")

    def set_follow_up_queued_count(self, count: int) -> None:
        with self._state_lock:
            self._follow_up_queued = max(0, int(count or 0))
            active = self._follow_up_active
            awake = self.is_awake
            deadline = self._follow_up_deadline
            q_cnt = self._follow_up_queued
            cur_fin = self.current_transcript
            cur_int = self.interim_text
            sid = self._dg_session_id

        if awake:
            self._set_status("listening", cur_fin, interim=cur_int, queued=q_cnt, session_id=sid)
        elif active and not self._is_tts_speaking():
            rem_ms = max(1000, int((deadline - time.monotonic()) * 1000.0))
            self._follow_up_popup_visible = True
            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

    def is_capturing_speech(self) -> bool:
        now = time.time()
        with self._state_lock:
            if self._active_stt_mode == "groq":
                if self._finalizing:
                    return self._groq_speech_frames >= 5
                if not self.is_awake:
                    return False
                if self._groq_speech_frames >= 5:
                    return True
                return self._wake_source != "follow_up" and (now - self.wake_time) <= 1.5

            has_text = bool(self.live_text.strip())
            if self._finalizing:
                return has_text
            if not self.is_awake:
                return False
            if has_text:
                return True
            if self._wake_source == "follow_up":
                return (now - self.wake_time) <= 1.6 and (now - self.last_speech_time) <= 0.55
            return False

    def _flush_audio_buffer(self):
        if not self.stream:
            return
        try:
            chunks_drained = 0
            while chunks_drained < 50:
                available = self.stream.get_read_available()
                if available < self.CHUNK:
                    break
                self.stream.read(self.CHUNK, exception_on_overflow=False)
                chunks_drained += 1
        except Exception as e:
            logger.error(f"Buffer flush error: {e}")

    def _transcribe_deepgram_rest(self, pcm_bytes: bytes) -> str:
        if not DEEPGRAM_API_KEY or not pcm_bytes:
            return ""
        try:
            norm_pcm = self.groq_stt._normalize_pcm(pcm_bytes)
            wav_bytes = self.groq_stt._pcm_to_wav_bytes(norm_pcm)
            t0 = time.perf_counter()
            resp = requests.post(
                "https://api.deepgram.com/v1/listen",
                params={
                    "model": "nova-2",
                    "language": "multi",
                    "smart_format": "true",
                },
                headers={
                    "Authorization": f"Token {DEEPGRAM_API_KEY}",
                    "Content-Type": "audio/wav",
                },
                data=wav_bytes,
                timeout=(3.0, 8.0),
            )
            if resp.status_code == 200:
                data = resp.json()
                alts = (
                    ((data.get("results") or {}).get("channels") or [{}])[0]
                    .get("alternatives") or []
                )
                if alts:
                    txt = str(alts[0].get("transcript") or "").strip()
                    conf = float(alts[0].get("confidence", 0.85) or 0.0)
                    ms = int((time.perf_counter() - t0) * 1000)
                    if len(txt.split()) <= 1 and conf < 0.68:
                        logger.info(f"Deepgram REST filtered low-conf single word ({conf:.2f}): '{txt}'")
                        return ""
                    logger.info(f"Deepgram REST fallback transcribed ({ms}ms, conf={conf:.2f}): '{txt}'")
                    return txt
        except Exception as e:
            logger.warning(f"Deepgram REST fallback failed: {e}")
        return ""

    def _create_deepgram_connection(self, active_session_id: int):
        if deepgram is None:
            logger.error("❌ Deepgram client not initialized (missing DEEPGRAM_API_KEY).")
            return None

        assistant = self

        def _attach_handlers(dg_conn):
            def on_message(dg_self, result, **kwargs):
                try:
                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if not assistant.is_awake and not assistant._finalizing:
                            return
                        if assistant.command_done.is_set() and not assistant._finalizing:
                            return

                    alternatives = getattr(result.channel, "alternatives", None)
                    if not alternatives:
                        return
                    sentence, conf = assistant.vocab_manager.select_best_transcript(alternatives)
                    if not sentence:
                        if getattr(result, "speech_final", False):
                            with assistant._state_lock:
                                if active_session_id != assistant._dg_session_id:
                                    return
                                if assistant._finalizing:
                                    assistant._dg_flush_event.set()
                                elif assistant.is_awake and assistant.live_text.strip():
                                    if not assistant._ends_with_connector(assistant.live_text):
                                        assistant._dg_finalized = True
                                        assistant.command_done.set()
                        return

                    is_final = bool(getattr(result, "is_final", False))
                    speech_final = bool(getattr(result, "speech_final", False))

                    if is_final and len(sentence.strip().split()) <= 1 and conf < 0.68:
                        return

                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if not assistant.is_awake and not assistant._finalizing:
                            return
                        base_text = assistant.current_transcript
                        q_cnt = assistant._follow_up_queued

                    repaired_seg = assistant.vocab_manager.repair_transcript(sentence)
                    if is_final:
                        new_final = assistant._strip_wake_prefix((base_text + " " + repaired_seg).strip())
                        new_interim = ""
                    else:
                        new_final = assistant._strip_wake_prefix(base_text)
                        cand_full = assistant._strip_wake_prefix((base_text + " " + repaired_seg).strip())
                        if new_final and cand_full.lower().startswith(new_final.lower()):
                            new_interim = cand_full[len(new_final):].strip()
                        else:
                            new_interim = repaired_seg

                    combined_clean = f"{new_final} {new_interim}".strip() if (new_final and new_interim) else (new_final or new_interim)

                    ui_payload = None
                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if not assistant.is_awake and not assistant._finalizing:
                            return
                        prev_live = assistant.live_text
                        assistant.current_transcript = new_final
                        assistant.interim_text = new_interim
                        assistant.live_text = combined_clean

                        if assistant.live_text.strip() and assistant.live_text != prev_live:
                            now_ts = time.time()
                            assistant.last_transcript_time = now_ts
                            assistant.last_speech_time = now_ts
                            assistant.has_spoken = True

                        if assistant._finalizing and (is_final or speech_final):
                            assistant._dg_flush_event.set()
                        elif assistant.is_awake:
                            ui_payload = (new_final, new_interim, q_cnt)
                            if speech_final and assistant.live_text.strip():
                                if not assistant._ends_with_connector(assistant.live_text):
                                    assistant._dg_finalized = True
                                    assistant.command_done.set()

                    if ui_payload is not None:
                        assistant._set_status(
                            "listening",
                            ui_payload[0],
                            interim=ui_payload[1],
                            queued=ui_payload[2],
                            session_id=active_session_id,
                        )
                except Exception as e:
                    logger.error(f"Deepgram on_message error: {e}")

            def on_utterance_end(dg_self, utterance_end, **kwargs):
                try:
                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if assistant._finalizing:
                            assistant._dg_flush_event.set()
                            return
                        if not assistant.is_awake or assistant.command_done.is_set():
                            return
                        if assistant.live_text.strip():
                            if not assistant._ends_with_connector(assistant.live_text):
                                assistant._dg_finalized = True
                                assistant.command_done.set()
                except Exception as e:
                    logger.error(f"Deepgram on_utterance_end error: {e}")

            def on_error(dg_self, error, **kwargs):
                try:
                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if assistant._finalizing:
                            assistant._dg_flush_event.set()
                            return
                        if not assistant.is_awake:
                            return
                        logger.error(f"Deepgram Error: {error}")
                        assistant.command_done.set()
                except Exception as e:
                    logger.error(f"Deepgram on_error handler exception: {e}")

            def on_close(dg_self, close, **kwargs):
                try:
                    with assistant._state_lock:
                        if active_session_id != assistant._dg_session_id:
                            return
                        if assistant._finalizing:
                            assistant._dg_flush_event.set()
                            return
                        if assistant.is_awake and not assistant.command_done.is_set():
                            assistant.command_done.set()
                except Exception as e:
                    logger.debug(f"Deepgram on_close handler exception: {e}")

            dg_conn.on(LiveTranscriptionEvents.Transcript, on_message)
            dg_conn.on(LiveTranscriptionEvents.UtteranceEnd, on_utterance_end)
            dg_conn.on(LiveTranscriptionEvents.Error, on_error)
            dg_conn.on(LiveTranscriptionEvents.Close, on_close)

        keywords = self.vocab_manager.get_deepgram_keywords()
        attempts = [
            ("nova-2", "multi", keywords),
            ("nova-2", "en-IN", keywords),
        ]

        for model_name, lang_code, vocab_list in attempts:
            try:
                dg_conn = deepgram.listen.websocket.v("1")
                _attach_handlers(dg_conn)

                options = LiveOptions(
                    model=model_name,
                    language=lang_code,
                    keywords=vocab_list,
                    smart_format=True,
                    interim_results=True,
                    vad_events=True,
                    endpointing=700,
                    utterance_end_ms="1000",
                    encoding="linear16",
                    channels=1,
                    sample_rate=self.RATE,
                )

                if dg_conn.start(options):
                    logger.info(f"🔗 Deepgram connected | model={model_name} | lang={lang_code} | vocab={len(vocab_list)}")
                    return dg_conn
            except Exception as e:
                logger.error(f"❌ Deepgram setup exception ({model_name}/{lang_code}): {e}", exc_info=True)

        return None

    def _connect_deepgram_async(self, active_session_id: int):
        dg_conn = self._create_deepgram_connection(active_session_id)

        if dg_conn is None:
            with self._state_lock:
                if active_session_id == self._dg_session_id:
                    self._dg_connect_failed = True
                    self._dg_connect_event.set()
            return

        with self._state_lock:
            still_valid = (
                active_session_id == self._dg_session_id
                and (self.is_awake or self._finalizing)
            )
            if not still_valid:
                self._dg_connect_event.set()

        if not still_valid:
            try:
                dg_conn.finish()
            except Exception:
                pass
            return

        try:
            with self._dg_send_lock:
                buffered = list(self._pending_dg_audio)
                self._pending_dg_audio.clear()
                for chunk in buffered:
                    dg_conn.send(chunk)
                with self._state_lock:
                    if active_session_id != self._dg_session_id:
                        valid_after = False
                    else:
                        self.dg_connection = dg_conn
                        self._dg_ready = True
                        self._dg_connected_at = time.time()
                        self.connection_established = True
                        valid_after = True
            if not valid_after:
                try:
                    dg_conn.finish()
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"❌ Deepgram burst send failed: {e}")
            with self._state_lock:
                if active_session_id == self._dg_session_id:
                    self._dg_connect_failed = True
            try:
                dg_conn.finish()
            except Exception:
                pass
        finally:
            self._dg_connect_event.set()

    def _select_session_mode(self) -> str:
        if self.stt_provider == "deepgram":
            if deepgram is not None:
                return "deepgram"
            if self.groq_stt.is_available():
                return "groq"
            return "deepgram"
        if self.groq_stt.is_available():
            return "groq"
        return "deepgram"

    def _begin_listening_session(self, source: str = "wake", matched_text: str = ""):
        active_brain = self._get_active_brain()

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
            if self.silero_vad.available:
                self.silero_vad.reset()

        if self.use_azure_wake:
            self._stop_azure_listening(async_stop=True)

        if self.vosk_recognizer:
            self.vosk_recognizer.Reset()
        self._vosk_speech_frames = 0
        self._vosk_silence_frames = 15
        self._vosk_partial_matched = False

        with self._dsp_lock:
            self._dg_hp_prev_x = 0.0
            self._dg_hp_prev_y = 0.0

        if source == "follow_up":
            preroll_copy = list(self._preroll_frames)
        elif source == "manual":
            preroll_copy = list(self._preroll_frames)[-6:]
        else:
            preroll_copy = []
        self._preroll_frames.clear()

        mode = self._select_session_mode()
        now_ts = time.time()
        with self._state_lock:
            self._dg_session_id += 1
            active_sid = self._dg_session_id
            self._active_stt_mode = mode
            self.current_transcript = ""
            self.interim_text = ""
            self.live_text = ""
            self._finalizing = False
            self._dg_finalized = False
            self._dg_ready = False
            self._dg_connected_at = 0.0
            self._dg_connect_failed = False
            self.connection_established = False
            self.dg_connection = None
            self._dg_connect_event.clear()
            self._dg_flush_event.clear()
            self.command_done.clear()
            self._wake_source = source
            self.wake_time = now_ts
            self.first_speech_time = now_ts if source == "follow_up" else 0.0
            self.last_speech_time = now_ts
            self.last_transcript_time = 0.0
            self.has_spoken = (source == "follow_up")
            self.is_awake = True
            self._follow_up_speech_frames = 0
            self._groq_speech_frames = 4 if source == "follow_up" else 0
            self._groq_audio_frames = [self._condition_deepgram_audio(c) for c in preroll_copy]
            if source == "follow_up" and self._groq_audio_frames:
                self._groq_first_speech_idx = 0
                self._groq_last_speech_idx = len(self._groq_audio_frames) - 1
            else:
                self._groq_first_speech_idx = -1
                self._groq_last_speech_idx = -1
            q_cnt = self._follow_up_queued

        logger.info(
            f"👂 Instant listening started | mode={mode} | source={source} | matched='{matched_text}' | preroll={len(preroll_copy)}"
        )
        self._set_status("listening", "", queued=q_cnt, session_id=active_sid)

        if mode == "deepgram":
            with self._dg_send_lock:
                self._pending_dg_audio.clear()
                for c in self._groq_audio_frames:
                    self._pending_dg_audio.append(c)
            threading.Thread(
                target=self._connect_deepgram_async,
                args=(active_sid,),
                daemon=True,
                name="DeepgramConnect",
            ).start()

    def _check_wake_word(self, text):
        clean_text = (text or "").lower().strip()
        if not clean_text:
            return False
        return bool(re.search(r"\bjarvis\b", clean_text))

    def _is_frame_clear_speech(self, pcm_data: bytes, raw_rms: float, strict: bool = False) -> bool:
        ambient = self.ambient_tracker.floor
        if self.silero_vad.available:
            prob = self.silero_vad.process_pcm(pcm_data)
            if strict:
                return (prob >= 0.68) and (raw_rms > max(205.0, ambient * 2.0))
            return (prob >= 0.44) and (raw_rms > max(125.0, ambient * 1.35))

        try:
            is_v3 = self.strict_vad.is_speech(pcm_data, self.RATE)
        except Exception:
            is_v3 = False
        if strict:
            return is_v3 and (raw_rms > max(260.0, ambient * 2.25))
        return is_v3 and (raw_rms > max(145.0, ambient * 1.45))

    def _audio_loop(self):
        if not self.mic_available:
            return

        if self.use_azure_wake:
            self._start_azure_listening()

        while self.running:
            try:
                pcm_data = self.stream.read(self.CHUNK, exception_on_overflow=False)

                with self._state_lock:
                    awake_now = self.is_awake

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
                                self._stop_azure_listening(async_stop=True)
                        self._preroll_frames.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        with self._state_lock:
                            self._last_reset_time = time.time()
                        continue

                    if self._manual_wake_event.is_set():
                        self._manual_wake_event.clear()
                        self._was_system_busy = False
                        self._begin_listening_session(source="manual", matched_text="hotkey")
                        continue

                    if active_brain == "agentic":
                        if self._follow_up_active:
                            self.close_follow_up_window(hide_popup=True)
                        if not self._was_system_busy:
                            self._was_system_busy = True
                            if self.use_azure_wake:
                                self._stop_azure_listening(async_stop=True)
                        self._preroll_frames.clear()
                        if self.azure_wake_detected.is_set():
                            self.azure_wake_detected.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        with self._state_lock:
                            self._last_reset_time = time.time()
                        continue

                    if tts_speaking:
                        self._tts_echo_guard_until = time.monotonic() + 0.42
                        if self._follow_up_popup_visible:
                            self._follow_up_popup_visible = False
                            self._set_status("idle", "")
                        if not self._was_system_busy:
                            self._was_system_busy = True
                            if self.use_azure_wake:
                                self._stop_azure_listening(async_stop=True)
                        self._preroll_frames.clear()
                        if self.azure_wake_detected.is_set():
                            self.azure_wake_detected.clear()
                        if self.vosk_recognizer and (self._vosk_speech_frames > 0 or self._vosk_silence_frames < 15):
                            self.vosk_recognizer.Reset()
                        self._vosk_speech_frames = 0
                        self._vosk_silence_frames = 15
                        self._vosk_partial_matched = False
                        with self._state_lock:
                            self._last_reset_time = time.time()
                        continue

                    if self._was_system_busy:
                        self._was_system_busy = False
                        self._flush_audio_buffer()
                        self._reset_dsp_state()
                        self._preroll_frames.clear()
                        if self.silero_vad.available:
                            self.silero_vad.reset()
                        if self.vosk_recognizer:
                            self.vosk_recognizer.Reset()
                        with self._state_lock:
                            self._last_reset_time = time.time()
                            in_fup = self._follow_up_active
                        if self.use_azure_wake and not in_fup:
                            self._start_azure_listening()
                        continue

                    self._preroll_frames.append(pcm_data)
                    conditioned_pcm = self._analyze_and_condition_audio(pcm_data)

                    with self._state_lock:
                        in_follow_up = self._follow_up_active
                        fup_deadline = self._follow_up_deadline
                        q_cnt = self._follow_up_queued
                        last_reset = self._last_reset_time

                    if in_follow_up:
                        now_mono = time.monotonic()
                        if now_mono < self._tts_echo_guard_until or (time.time() - last_reset) < 0.70:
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
                            if self.use_azure_wake:
                                self._start_azure_listening()
                            continue
                        elif not self._follow_up_popup_visible:
                            rem_ms = max(1000, int((fup_deadline - now_mono) * 1000.0))
                            self._follow_up_popup_visible = True
                            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

                        self._emit_live_audio_visuals(pcm_data)

                        with self._dsp_lock:
                            _, _, raw_rms, _, _ = self.frame_history[-1]

                        is_clear_voice = self._is_frame_clear_speech(pcm_data, raw_rms, strict=True)
                        if is_clear_voice:
                            self._follow_up_speech_frames += 1
                        else:
                            self._follow_up_speech_frames = max(0, self._follow_up_speech_frames - 1)

                        req_frames = 5 if self.silero_vad.available else 6
                        if self._follow_up_speech_frames >= req_frames:
                            self._begin_listening_session(source="follow_up", matched_text="follow_up_vad")
                        continue

                    if active_brain == "fast":
                        continue

                    if (time.time() - last_reset) < 0.75:
                        if self.azure_wake_detected.is_set():
                            self.azure_wake_detected.clear()
                        continue

                    triggered = False
                    matched_text = ""

                    if self.use_azure_wake:
                        if not self._azure_running:
                            self._start_azure_listening()
                        if self.azure_needs_restart.is_set():
                            self.azure_needs_restart.clear()
                            self._stop_azure_listening(async_stop=True)
                            self._start_azure_listening()

                        if self.use_azure_wake:
                            write_failed = False
                            with self._azure_lock:
                                if self.azure_push_stream is not None:
                                    try:
                                        self.azure_push_stream.write(conditioned_pcm)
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
                            time.sleep(0.05)
                            continue

                        with self._dsp_lock:
                            is_v2, is_v3, raw_rms, cond_rms, zcr = self.frame_history[-1]
                            noise_floor = self._noise_floor_rms
                        is_vocal_frame = is_v3 or (is_v2 and raw_rms > max(125.0, noise_floor * 1.35))

                        if is_vocal_frame:
                            self._vosk_silence_frames = 0
                            self._vosk_speech_frames += 1
                            if self.vosk_recognizer.AcceptWaveform(conditioned_pcm):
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
                        elif self._vosk_speech_frames > 0 and self._vosk_silence_frames < 15:
                            self._vosk_silence_frames += 1
                            if self.vosk_recognizer.AcceptWaveform(conditioned_pcm):
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.Result())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_silence_frames = 15
                                self._vosk_partial_matched = False
                            elif self._vosk_silence_frames >= 4 and self._vosk_partial_matched:
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.FinalResult())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_silence_frames = 15
                                self._vosk_partial_matched = False
                            elif self._vosk_silence_frames >= 12:
                                ok, matched = self._evaluate_vosk_result_json(self.vosk_recognizer.FinalResult())
                                if ok:
                                    triggered = True
                                    matched_text = matched
                                self.vosk_recognizer.Reset()
                                self._vosk_speech_frames = 0
                                self._vosk_silence_frames = 15
                                self._vosk_partial_matched = False

                    if triggered:
                        logger.info(f"🎯 Wake word detected | matched_text='{matched_text}'")
                        self._begin_listening_session(source="wake", matched_text=matched_text)
                else:
                    if self._is_input_popup_active():
                        self._force_sleep_reset()
                        continue

                    with self._state_lock:
                        mode_now = self._active_stt_mode
                        connect_failed = self._dg_connect_failed

                    if mode_now == "deepgram" and connect_failed:
                        logger.warning("⚠️ Deepgram async connection failed. Returning to wake mode.")
                        self._force_sleep_reset()
                        continue

                    self._emit_live_audio_visuals(pcm_data)

                    raw_rms = self._compute_raw_rms(pcm_data)
                    is_speech = self._is_frame_clear_speech(pcm_data, raw_rms, strict=False)
                    if not is_speech:
                        self.ambient_tracker.update(raw_rms)
                    current_time = time.time()

                    with self._state_lock:
                        if is_speech:
                            if not self.has_spoken:
                                self.first_speech_time = current_time
                            self.last_speech_time = current_time
                            self.has_spoken = True
                            if mode_now == "groq":
                                self._groq_speech_frames += 1
                                cur_idx = len(self._groq_audio_frames)
                                if self._groq_first_speech_idx < 0:
                                    self._groq_first_speech_idx = cur_idx
                                self._groq_last_speech_idx = cur_idx

                        live_snapshot = self.live_text.strip()
                        has_transcript = bool(live_snapshot)
                        has_spoken = self.has_spoken
                        wake_time = self.wake_time
                        first_speech_time = self.first_speech_time
                        last_speech_time = self.last_speech_time
                        last_transcript_time = self.last_transcript_time
                        dg_ready = self._dg_ready
                        dg_connected_at = self._dg_connected_at
                        wake_source = self._wake_source
                        groq_speech_frames = self._groq_speech_frames

                    if mode_now == "groq":
                        if wake_source == "follow_up" and groq_speech_frames < 8 and self._is_tts_speaking():
                            logger.info("🔇 TTS started during brief follow-up noise. Aborting.")
                            self.command_done.set()
                        elif (current_time - wake_time) > self.MAX_COMMAND_DURATION:
                            logger.info("⏱️ Max command duration reached. Finalizing command.")
                            self.command_done.set()
                        elif not has_spoken and (current_time - wake_time > self.MAX_WAIT_TIMEOUT):
                            logger.info("⏱️ No speech detected within timeout after wake. Ending capture.")
                            self.command_done.set()
                        elif has_spoken and (current_time - last_speech_time > self.MAX_SILENCE_TIMEOUT):
                            logger.info("⏱️ End-of-speech silence reached. Transcribing via Groq Whisper.")
                            self.command_done.set()

                        if not self.command_done.is_set():
                            clean_pcm = self._condition_deepgram_audio(pcm_data)
                            with self._state_lock:
                                if len(self._groq_audio_frames) < 900:
                                    self._groq_audio_frames.append(clean_pcm)
                    else:
                        grace = 0.55 if (has_transcript and self._ends_with_connector(live_snapshot)) else 0.0
                        eff_silence_timeout = 1.05 + grace
                        eff_idle_timeout = self.MAX_TRANSCRIPT_IDLE_TIMEOUT + grace

                        if wake_source == "follow_up" and not has_transcript and self._is_tts_speaking():
                            logger.info("🔇 TTS started during empty follow-up capture. Aborting ghost session.")
                            self.command_done.set()

                        elif (current_time - wake_time) > self.MAX_COMMAND_DURATION:
                            logger.info("⏱️ Max command duration reached. Finalizing command.")
                            self.command_done.set()

                        elif (
                            wake_source == "follow_up"
                            and not has_transcript
                            and dg_ready
                            and dg_connected_at > 0.0
                            and (current_time - dg_connected_at > 2.2)
                        ):
                            logger.info("⏱️ Empty follow-up capture timed out post-connect. Ending capture.")
                            self.command_done.set()

                        elif not has_transcript and not has_spoken and (current_time - wake_time > self.MAX_WAIT_TIMEOUT):
                            logger.info("⏱️ No speech detected within timeout after wake. Ending capture.")
                            self.command_done.set()

                        elif not has_transcript and has_spoken and dg_ready and (current_time - last_speech_time > 2.0):
                            logger.info("⏱️ Speech ended without transcript. Ending capture.")
                            self.command_done.set()

                        elif (
                            not has_transcript
                            and has_spoken
                            and first_speech_time > 0.0
                            and dg_ready
                            and (current_time - max(first_speech_time, dg_connected_at) > 4.2)
                        ):
                            logger.info("⏱️ Audio detected without transcript. Ending capture.")
                            self.command_done.set()

                        elif has_transcript and (current_time - last_speech_time > eff_silence_timeout):
                            logger.info("⏱️ Silence timeout reached after speech. Finalizing command.")
                            self.command_done.set()

                        elif (
                            has_transcript
                            and last_transcript_time > 0.0
                            and (current_time - last_transcript_time > eff_idle_timeout)
                        ):
                            logger.info("⏱️ Transcript idle timeout reached. Finalizing command.")
                            self.command_done.set()

                        if not self.command_done.is_set():
                            clean_dg_pcm = self._condition_deepgram_audio(pcm_data)
                            send_failed = False
                            with self._dg_send_lock:
                                if self._dg_ready and self.dg_connection is not None:
                                    try:
                                        self.dg_connection.send(clean_dg_pcm)
                                    except Exception as e:
                                        logger.error(f"❌ Lost Deepgram connection while sending audio: {e}")
                                        send_failed = True
                                else:
                                    self._pending_dg_audio.append(clean_dg_pcm)
                            if send_failed:
                                self._force_sleep_reset()
                                continue

                    if self.command_done.is_set():
                        self.process_final_command()

            except Exception as e:
                if not self.running:
                    break
                logger.error(f"Audio loop error: {e}")
                time.sleep(0.01)

    def _force_sleep_reset(self):
        logger.warning("🔄 Force sleep reset triggered. Returning to wake word mode.")
        with self._state_lock:
            self.is_awake = False
            self._finalizing = False
            self._dg_finalized = False
            self._dg_ready = False
            self._dg_connected_at = 0.0
            self._dg_connect_failed = False
            self._dg_session_id += 1
            self.live_text = ""
            self.current_transcript = ""
            self.interim_text = ""
            self._groq_audio_frames = []
            self._groq_speech_frames = 0
            self._groq_first_speech_idx = -1
            self._groq_last_speech_idx = -1
            dg_conn = self.dg_connection
            self.dg_connection = None
            self.connection_established = False
            self._follow_up_active = False
            self._follow_up_deadline = 0.0
            self._follow_up_empty_streak = 0
            self._follow_up_popup_visible = False
            self._last_reset_time = time.time()

        with self._dg_send_lock:
            self._pending_dg_audio.clear()

        self.command_done.clear()
        self._dg_connect_event.set()
        self._dg_flush_event.set()
        interrupt.clear_interrupt()

        if dg_conn:
            try:
                dg_conn.finish()
            except Exception:
                pass

        self._flush_audio_buffer()
        self._reset_dsp_state()

        if self.silero_vad.available:
            self.silero_vad.reset()

        if self.vosk_recognizer:
            self.vosk_recognizer.Reset()

        if self.use_azure_wake:
            self._stop_azure_listening(async_stop=True)
            self._start_azure_listening()

        with self._state_lock:
            self._last_reset_time = time.time()

        self._set_status("idle", "")
        logger.info("💤 Back to idle. Listening for wake word...")

    def process_final_command(self):
        with self._state_lock:
            self.is_awake = False
            self._finalizing = True
            mode_now = self._active_stt_mode
            wake_source = self._wake_source
            preview_live = self.live_text.strip()
            q_cnt = self._follow_up_queued
            groq_frames = list(self._groq_audio_frames)
            groq_speech_frames = self._groq_speech_frames
            groq_first_idx = self._groq_first_speech_idx
            groq_last_idx = self._groq_last_speech_idx
            self._groq_audio_frames = []
            self._groq_speech_frames = 0
            self._groq_first_speech_idx = -1
            self._groq_last_speech_idx = -1

        raw_live = ""

        if mode_now == "groq":
            logger.info(f"🛑 Capture stopped (groq) | frames={len(groq_frames)} | speech_frames={groq_speech_frames}")
            if groq_speech_frames >= 5 and groq_frames:
                self._set_status("understanding", "", queued=q_cnt)
                if groq_first_idx >= 0 and groq_last_idx >= groq_first_idx:
                    start_idx = max(0, groq_first_idx - 10)
                    end_idx = min(len(groq_frames), groq_last_idx + 13)
                    trimmed_frames = groq_frames[start_idx:end_idx]
                else:
                    trimmed_frames = groq_frames
                pcm_blob = b"".join(trimmed_frames)
                hints = self.vocab_manager.get_deepgram_keyterms()
                raw_live, ok = self.groq_stt.transcribe_pcm(pcm_blob, vocab_hints=hints)
                if not ok and DEEPGRAM_API_KEY and self.running:
                    raw_live = self._transcribe_deepgram_rest(pcm_blob)
            with self._state_lock:
                self._finalizing = False
                self._dg_session_id += 1
                self.live_text = ""
                self.current_transcript = ""
                self.interim_text = ""
                self.command_done.clear()
                in_fup = self._follow_up_active
                fup_deadline = self._follow_up_deadline
                q_cnt = self._follow_up_queued
        else:
            with self._state_lock:
                dg_ready = self._dg_ready
                dg_failed = self._dg_connect_failed

            if preview_live:
                self._set_status("understanding", preview_live, queued=q_cnt)

            if not dg_ready and not dg_failed:
                self._dg_connect_event.wait(timeout=0.95)

            with self._state_lock:
                already_dg_final = self._dg_finalized
                dg_conn = self.dg_connection
                self.dg_connection = None
                self._dg_ready = False
                self._dg_connected_at = 0.0
                self.connection_established = False
                self._dg_flush_event.clear()

            logger.info("🛑 User command listening STOPPED (deepgram). Processing transcript...")

            if dg_conn:
                try:
                    dg_conn.finish()
                except Exception as e:
                    logger.error(f"❌ Error finishing Deepgram connection: {e}")
                if not already_dg_final:
                    self._dg_flush_event.wait(timeout=0.58)

            with self._state_lock:
                self._finalizing = False
                self._dg_finalized = False
                self._dg_session_id += 1
                raw_live = self.live_text
                self.live_text = ""
                self.current_transcript = ""
                self.interim_text = ""
                self.command_done.clear()
                in_fup = self._follow_up_active
                fup_deadline = self._follow_up_deadline
                q_cnt = self._follow_up_queued

            with self._dg_send_lock:
                self._pending_dg_audio.clear()

        repaired_text = self._strip_wake_prefix(self.vocab_manager.repair_transcript(raw_live))
        full_command = repaired_text.lower().strip()
        normalized_cmd = _CMD_PUNCT_RE.sub("", full_command).strip()

        logger.info(f"📝 Raw transcript received (mode={mode_now}, source={wake_source}): '{full_command}'")

        self._flush_audio_buffer()
        self._reset_dsp_state()

        if self.silero_vad.available:
            self.silero_vad.reset()

        if self.vosk_recognizer:
            self.vosk_recognizer.Reset()

        with self._state_lock:
            self._last_reset_time = time.time()

        interrupt.clear_interrupt()

        if not self.running:
            self._set_status("idle", "")
            return

        if wake_source == "follow_up" and normalized_cmd in self.FOLLOW_UP_DISMISS_WORDS:
            logger.info(f"🛑 Follow-up dismissed by user: '{full_command}'")
            self.close_follow_up_window(hide_popup=True)
            if self.use_azure_wake:
                self._start_azure_listening()
            self.command_queue.put("")
            return

        if full_command and normalized_cmd not in self.IGNORE_COMMANDS and len(normalized_cmd) >= 2:
            logger.info(f"✅ Valid command accepted -> '{full_command}'")
            with self._state_lock:
                self._follow_up_empty_streak = 0
                if in_fup:
                    self._follow_up_deadline = max(self._follow_up_deadline, time.monotonic() + 7.0)
            self._set_status("transcribed", full_command, queued=q_cnt)
            self.command_queue.put(full_command)
            if self.use_azure_wake and not in_fup:
                self._start_azure_listening()
        else:
            logger.info("🚫 Command rejected (empty/ignore-list/too short).")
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
                if self.use_azure_wake:
                    self._start_azure_listening()
            self.command_queue.put("")

        logger.info("💤 Listening cycle ready...")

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
            self._finalizing = False
            self._follow_up_active = False
            self._follow_up_popup_visible = False
            self._dg_session_id += 1
            dg_conn = self.dg_connection
            self.dg_connection = None
            self._dg_ready = False
            self.connection_established = False

        self.command_done.set()
        self._dg_connect_event.set()
        self._dg_flush_event.set()
        interrupt.clear_interrupt()

        if (
            self.listen_thread is not None
            and self.listen_thread.is_alive()
            and threading.current_thread() is not self.listen_thread
        ):
            self.listen_thread.join(timeout=2.5)

        self._stop_azure_listening(async_stop=False)

        if dg_conn:
            try:
                dg_conn.finish()
            except Exception:
                pass
        try:
            if self.stream:
                self.stream.stop_stream()
                self.stream.close()
                self.stream = None
        except Exception:
            pass
        try:
            if self.audio:
                self.audio.terminate()
                self.audio = None
        except Exception:
            pass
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
