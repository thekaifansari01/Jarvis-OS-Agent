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
_LEAD_PUNCT_RE = re.compile(r"^[.,!?;:\"'`~()\[\]{}\-—–।॥]+")
_TRAIL_PUNCT_RE = re.compile(r"[.,!?;:\"'`~()\[\]{}\-—–।॥]+$")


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
    }

    DEVANAGARI_TECH_MAP = {
        "जार्विस": "jarvis",
        "जर्विस": "jarvis",
        "कैफ": "kaif",
        "कैफ़": "kaif",
        "अंसारी": "ansari",
        "क्रोम": "chrome",
        "ब्रेव": "brave",
        "नोटपैड": "notepad",
        "यूट्यूब": "youtube",
        "युटुब": "youtube",
        "व्हाट्सएप": "whatsapp",
        "व्हाट्सऐप": "whatsapp",
        "वाट्सएप": "whatsapp",
        "टेलीग्राम": "telegram",
        "जीमेल": "gmail",
        "गूगल": "google",
        "गिटहब": "github",
        "वीएसकोड": "vscode",
        "सेटिंग्स": "settings",
        "सेटिंग": "settings",
        "कैलेंडर": "calendar",
        "पायथन": "python",
        "टरमक्स": "termux",
        "टर्मिनल": "terminal",
        "जेमिनी": "gemini",
        "माइंडली": "mindly",
        "डेस्कटॉप": "desktop",
        "डॉक्यूमेंट्स": "documents",
        "डाउनलोड्स": "downloads",
        "स्क्रीनशॉट": "screenshot",
        "ब्राइटनेस": "brightness",
        "वॉल्यूम": "volume",
        "ब्लूटूथ": "bluetooth",
        "वाईफाई": "wifi",
        "वाई-फाई": "wifi",
        "टैब": "tab",
        "विंडो": "window",
        "फोल्डर": "folder",
        "फाइल": "file",
        "फ़ाइल": "file",
        "स्क्रॉल": "scroll",
        "क्लिक": "click",
        "सर्च": "search",
        "डार्क": "dark",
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
        "फिक्स": "fix",
        "एडिट": "edit",
        "यह": "ye",
        "ये": "ye",
        "इस": "is",
        "उस": "us",
        "उसमें": "usmein",
        "इसमें": "ismein",
        "में": "mein",
        "पर": "par",
        "पे": "pe",
        "को": "ko",
        "से": "se",
        "का": "ka",
        "की": "ki",
        "के": "ke",
        "और": "aur",
        "क्या": "kya",
        "क्यों": "kyun",
        "कैसा": "kaisa",
        "कैसी": "kaisi",
        "कैसे": "kaise",
        "कहाँ": "kahan",
        "कहां": "kahan",
        "लग": "lag",
        "रहा": "raha",
        "रही": "rahi",
        "रहे": "rahe",
        "है": "hai",
        "हैं": "hain",
        "था": "tha",
        "थी": "thi",
        "करो": "karo",
        "कर": "kar",
        "दो": "do",
        "करदो": "kardo",
        "खोलो": "kholo",
        "खोल": "khol",
        "बंद": "band",
        "चालू": "chalu",
        "शुरू": "shuru",
        "चलाओ": "chalao",
        "बजाओ": "bajao",
        "बढ़ाओ": "badhao",
        "कम": "kam",
        "नीचे": "neeche",
        "ऊपर": "upar",
        "दिख": "dikh",
        "दिखाओ": "dikhao",
        "देखो": "dekho",
        "बताओ": "batao",
        "समझाओ": "samjhao",
        "पढ़ो": "padho",
        "लिखा": "likha",
        "यहाँ": "yahan",
        "यहां": "yahan",
        "वहाँ": "wahan",
        "वहां": "wahan",
        "अभी": "abhi",
        "पहले": "pehle",
        "बदला": "badla",
        "नया": "naya",
    }

    PHRASE_PHONETIC_REPAIRS = (
        (re.compile(r"\bown\s+(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\b", re.IGNORECASE), r"on \1"),
        (re.compile(r"\b(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\s+own\b", re.IGNORECASE), r"\1 on"),
        (re.compile(r"\b(live\s+vision|screen\s+vision|live\s+screen|screen\s+mode|vision\s+mode)\s+of\b", re.IGNORECASE), r"\1 off"),
    )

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
        self._merged_hints = []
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

        sorted_dynamic = sorted(
            dynamic_items.values(),
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )[:18]
        sorted_tier0 = sorted(
            tier0_items.values(),
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )[:18]

        merged = sorted(
            sorted_dynamic + sorted_tier0,
            key=lambda item: (item[1], len(item[0])),
            reverse=True
        )
        self._merged_hints = [w for w, _ in merged[:24]]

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

    def get_vocab_hints(self):
        self.refresh_if_needed()
        with self._lock:
            return list(self._merged_hints)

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
                m_pre = _LEAD_PUNCT_RE.match(tok)
                prefix = m_pre.group(0) if m_pre else ""
                m_suf = _TRAIL_PUNCT_RE.search(tok[len(prefix):])
                suffix = m_suf.group(0) if m_suf else ""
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
            m_pre = _LEAD_PUNCT_RE.match(raw_tok)
            prefix = m_pre.group(0) if m_pre else ""
            rest = raw_tok[len(prefix):]
            m_suf = _TRAIL_PUNCT_RE.search(rest)
            suffix = m_suf.group(0) if m_suf else ""
            core = rest[:len(rest) - len(suffix)] if suffix else rest
            low = core.lower()

            if not low:
                repaired.append(raw_tok)
                continue

            clean_suffix = suffix.replace("।", ".").replace("॥", ".")

            if low in self.DEVANAGARI_TECH_MAP:
                fixed = self.DEVANAGARI_TECH_MAP[low]
                repaired.append(f"{prefix}{fixed}{clean_suffix}")
                continue

            if not (low.isascii() and low.isalpha()):
                repaired.append(f"{prefix}{core}{clean_suffix}")
                continue

            if low in self.DIRECT_PHONETIC_ALIASES:
                fixed = self.DIRECT_PHONETIC_ALIASES[low]
                repaired.append(f"{prefix}{fixed}{suffix}")
                continue

            prev_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 1].lower()).strip() if i > 0 else ""
            prev2_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 2].lower()).strip() if i > 1 else ""
            prev3_low = _CMD_PUNCT_RE.sub("", raw_tokens[i - 3].lower()).strip() if i > 2 else ""
            next_low = _CMD_PUNCT_RE.sub("", raw_tokens[i + 1].lower()).strip() if (i + 1) < n else ""

            is_name_context = (
                (prev_low in ("naam", "नाम") and prev2_low in ("mera", "apna", "मेरा", "अपना"))
                or (prev_low == "is" and prev2_low == "name" and prev3_low == "my")
                or next_low in ("ansari", "ansaree", "ansary", "अंसारी")
            )

            if is_name_context and (low in self.NAME_CONTEXT_TRIGGERS or self._edit_distance(low, "kaif") <= 1):
                repaired.append(f"{prefix}kaif{suffix}")
                continue

            repaired.append(raw_tok)

        repaired = self._resolve_word_vs_world(repaired)
        merged = " ".join(repaired).strip()
        for pat, repl in self.PHRASE_PHONETIC_REPAIRS:
            merged = pat.sub(repl, merged)
        return merged.strip()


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

    WHISPER_HALLUCINATION_PHRASES = (
        "thank you for watching",
        "thanks for watching",
        "please subscribe",
        "subscribe to my channel",
        "like and subscribe",
        "subtitles by",
        "translated by",
        "amara.org",
        "mbc news",
        "देखने के लिए धन्यवाद",
        "चैनल को सब्सक्राइब",
    )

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

        self._groq_audio_frames = []
        self._groq_speech_frames = 0
        self._groq_first_speech_idx = -1
        self._groq_last_speech_idx = -1
        self._preroll_frames = deque(maxlen=16)

        self.is_awake = False
        self._wake_source = "wake"
        self._finalizing = False
        self._session_id = 0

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
        self._cmd_hp_prev_x = 0.0
        self._cmd_hp_prev_y = 0.0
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

        if not self.groq_stt.api_key:
            logger.warning("GROQ_API_KEY missing in .env file — voice transcription disabled.")
        groq_info = (
            f"{self.groq_stt.model} (fallback={self.groq_stt.fallback_model})"
            if self.groq_stt.api_key
            else "NO API KEY"
        )
        vad_name = "Silero ONNX" if self.silero_vad.available else "WebRTC"
        logger.info(f"STT Engine ready | engine=Groq Whisper {groq_info} | vad={vad_name}")

        try:
            self.vad = webrtcvad.Vad(2)
            self.strict_vad = webrtcvad.Vad(3)
            self.MAX_SILENCE_TIMEOUT_SHORT = 1.15
            self.MAX_SILENCE_TIMEOUT_LONG = 0.90
            self.MAX_WAIT_TIMEOUT = 4.2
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

            self.command_done = threading.Event()
            self.last_speech_time = 0.0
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
                        or session_id != self._session_id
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

    def _highpass_filter_audio(self, pcm_data):
        samples = array.array("h")
        samples.frombytes(pcm_data)
        n_samples = len(samples)
        if n_samples == 0:
            return pcm_data

        with self._dsp_lock:
            hp_prev_x = self._cmd_hp_prev_x
            hp_prev_y = self._cmd_hp_prev_y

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
            self._cmd_hp_prev_x = hp_prev_x
            self._cmd_hp_prev_y = hp_prev_y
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
            sid = self._session_id

        if awake:
            self._set_status("listening", "", queued=q_cnt, session_id=sid)
        elif active and not self._is_tts_speaking():
            rem_ms = max(1000, int((deadline - time.monotonic()) * 1000.0))
            self._follow_up_popup_visible = True
            self._set_status("follow_up", "", ttl_ms=rem_ms, queued=q_cnt)

    def is_capturing_speech(self) -> bool:
        now = time.time()
        with self._state_lock:
            if self._finalizing:
                return self._groq_speech_frames >= 5
            if not self.is_awake:
                return False
            if self._groq_speech_frames >= 5:
                return True
            return self._wake_source != "follow_up" and (now - self.wake_time) <= 1.5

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

    def _begin_listening_session(self, source: str = "wake", matched_text: str = ""):
        if not self.groq_stt.api_key:
            logger.warning("Cannot start voice capture: GROQ_API_KEY is not configured.")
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
            self._cmd_hp_prev_x = 0.0
            self._cmd_hp_prev_y = 0.0

        if source == "follow_up":
            preroll_copy = list(self._preroll_frames)
        elif source == "manual":
            preroll_copy = list(self._preroll_frames)[-6:]
        else:
            preroll_copy = []
        self._preroll_frames.clear()

        now_ts = time.time()
        with self._state_lock:
            self._session_id += 1
            active_sid = self._session_id
            self._finalizing = False
            self.command_done.clear()
            self._wake_source = source
            self.wake_time = now_ts
            self.first_speech_time = now_ts if source == "follow_up" else 0.0
            self.last_speech_time = now_ts
            self.has_spoken = (source == "follow_up")
            self.is_awake = True
            self._follow_up_speech_frames = 0
            self._groq_speech_frames = 4 if source == "follow_up" else 0
            self._groq_audio_frames = [self._highpass_filter_audio(c) for c in preroll_copy]
            if source == "follow_up" and self._groq_audio_frames:
                self._groq_first_speech_idx = 0
                self._groq_last_speech_idx = len(self._groq_audio_frames) - 1
            else:
                self._groq_first_speech_idx = -1
                self._groq_last_speech_idx = -1
            q_cnt = self._follow_up_queued

        logger.info(
            f"👂 Instant listening started | engine=groq | source={source} | matched='{matched_text}' | preroll={len(preroll_copy)}"
        )
        self._set_status("listening", "", queued=q_cnt, session_id=active_sid)

    def _check_wake_word(self, text):
        clean_text = (text or "").lower().strip()
        if not clean_text:
            return False
        return bool(re.search(r"\bjarvis\b", clean_text))

    def _is_hallucinated_transcript(self, text: str) -> bool:
        clean = _CMD_PUNCT_RE.sub(" ", str(text or "").lower()).strip()
        if not clean:
            return False
        words = clean.split()
        if len(words) <= 12 and any(phrase in clean for phrase in self.WHISPER_HALLUCINATION_PHRASES):
            return True
        if len(words) >= 3:
            consec = 1
            for i in range(1, len(words)):
                if words[i] == words[i - 1]:
                    consec += 1
                    if consec >= 3:
                        return True
                else:
                    consec = 1
        if len(words) >= 6:
            bigram_counts = {}
            for i in range(len(words) - 1):
                bg = (words[i], words[i + 1])
                bigram_counts[bg] = bigram_counts.get(bg, 0) + 1
                if bigram_counts[bg] >= 3:
                    return True
        if len(words) >= 10:
            unique_ratio = len(set(words)) / float(len(words))
            if unique_ratio < 0.48:
                return True
        return False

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
                            self._groq_speech_frames += 1
                            cur_idx = len(self._groq_audio_frames)
                            if self._groq_first_speech_idx < 0:
                                self._groq_first_speech_idx = cur_idx
                            self._groq_last_speech_idx = cur_idx

                        has_spoken = self.has_spoken
                        wake_time = self.wake_time
                        last_speech_time = self.last_speech_time
                        wake_source = self._wake_source
                        groq_speech_frames = self._groq_speech_frames

                    eff_silence_timeout = (
                        self.MAX_SILENCE_TIMEOUT_LONG
                        if groq_speech_frames >= 50
                        else self.MAX_SILENCE_TIMEOUT_SHORT
                    )

                    if wake_source == "follow_up" and groq_speech_frames < 8 and self._is_tts_speaking():
                        logger.info("🔇 TTS started during brief follow-up noise. Aborting.")
                        self.command_done.set()
                    elif (current_time - wake_time) > self.MAX_COMMAND_DURATION:
                        logger.info("⏱️ Max command duration reached. Finalizing command.")
                        self.command_done.set()
                    elif not has_spoken and (current_time - wake_time > self.MAX_WAIT_TIMEOUT):
                        logger.info("⏱️ No speech detected within timeout after wake. Ending capture.")
                        self.command_done.set()
                    elif has_spoken and (current_time - last_speech_time > eff_silence_timeout):
                        logger.info("⏱️ End-of-speech silence reached. Transcribing via Groq Whisper.")
                        self.command_done.set()

                    if not self.command_done.is_set():
                        clean_pcm = self._highpass_filter_audio(pcm_data)
                        with self._state_lock:
                            if len(self._groq_audio_frames) < 900:
                                self._groq_audio_frames.append(clean_pcm)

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
            self._session_id += 1
            self._groq_audio_frames = []
            self._groq_speech_frames = 0
            self._groq_first_speech_idx = -1
            self._groq_last_speech_idx = -1
            self._follow_up_active = False
            self._follow_up_deadline = 0.0
            self._follow_up_empty_streak = 0
            self._follow_up_popup_visible = False
            self._last_reset_time = time.time()

        self.command_done.clear()
        interrupt.clear_interrupt()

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
            wake_source = self._wake_source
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
            hints = self.vocab_manager.get_vocab_hints()
            raw_live, _ = self.groq_stt.transcribe_pcm(pcm_blob, vocab_hints=hints)

        with self._state_lock:
            self._finalizing = False
            self._session_id += 1
            self.command_done.clear()
            in_fup = self._follow_up_active
            fup_deadline = self._follow_up_deadline
            q_cnt = self._follow_up_queued

        repaired_text = self._strip_wake_prefix(self.vocab_manager.repair_transcript(raw_live))
        full_command = repaired_text.lower().strip()
        normalized_cmd = _CMD_PUNCT_RE.sub("", full_command).strip()
        if normalized_cmd in ("stop", "रुको"):
            full_command = "stop"
            normalized_cmd = "stop"

        logger.info(f"📝 Raw transcript received (source={wake_source}): '{full_command}'")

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

        is_hallucinated = bool(full_command) and self._is_hallucinated_transcript(full_command)
        if is_hallucinated:
            logger.warning(f"🚫 Rejected Whisper hallucination loop -> '{full_command}'")

        if full_command and not is_hallucinated and normalized_cmd not in self.IGNORE_COMMANDS and len(normalized_cmd) >= 2:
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
            self._session_id += 1

        self.command_done.set()
        interrupt.clear_interrupt()

        if (
            self.listen_thread is not None
            and self.listen_thread.is_alive()
            and threading.current_thread() is not self.listen_thread
        ):
            self.listen_thread.join(timeout=2.5)

        self._stop_azure_listening(async_stop=False)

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
