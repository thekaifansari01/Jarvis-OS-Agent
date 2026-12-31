import concurrent.futures
import getpass
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import openai

from core.brain.config import (
    LTM_EXTRACTION_API_KEY,
    LTM_EXTRACTION_ENDPOINT,
    LTM_EXTRACTION_MODEL,
    MEMORY_RAW_RETENTION_DAYS,
    MEMORY_SUMMARY_API_KEY,
    MEMORY_SUMMARY_CATCHUP_ON_STARTUP,
    MEMORY_SUMMARY_ENDPOINT,
    MEMORY_SUMMARY_MAX_CATCHUP_DAYS,
    MEMORY_SUMMARY_MIN_MESSAGES,
    MEMORY_SUMMARY_MODEL,
    MEMORY_SUMMARY_RETENTION_DAYS,
)
from core.logger.logger import logger


class ContextMemory:
    _LEADING_FILLERS = re.compile(
        r"^\s*(?:(?:jarvis|bhai|bro|sir|boss|hey|hi|hello|listen|sun|suno|dekh|dekho|please|plz|ek\s+kaam\s+kar(?:o|na)?)\b[\s,!.:-]*)+",
        re.IGNORECASE,
    )

    _COMMAND_PREFIXES = (
        "open ", "close ", "play ", "kholo", "band ", "send ", "bhej",
        "write ", "run ", "execute ", "search ", "find ", "check ",
        "screenshot", "lock ", "sleep ", "volume", "brightness",
        "email ", "whatsapp ", "telegram ", "message ", "create ", "make ", "banao",
        "fix ", "debug ", "install ", "delete ", "remove ", "analyze ", "explain ",
    )

    _QUESTION_STARTERS = re.compile(
        r"^\s*(?:kya|kab|kaise|kahan|kaun|kisne|kisko|kitna|kitne|kyu|kyun|"
        r"what|who|when|where|why|how|which|can\s+you|could\s+you|will\s+you|do\s+you|is\s+there|tell\s+me)\b",
        re.IGNORECASE,
    )

    _INLINE_QUESTION_PATTERN = re.compile(
        r"\b(?:kya\s+(?:kya\s+)?(?:hai|hain|tha|thi|yaad|yad|pata|naam|nam|number|email|mail|preferences?|habits?|patterns?)|"
        r"kaun\s+hai|kahan\s+hai|kab\s+hai|kitna\s+hai|"
        r"(?:ye|yeh|wo|woh|mujhe)\s+bata(?:o|\s*do)?(?:\s+ki)?)\b",
        re.IGNORECASE,
    )

    _EXPLICIT_PERMANENT_PATTERN = re.compile(
        r"\b(yaad\s*rakhna|remember\s*that|don'?t\s*forget|bhoolna\s*mat|from\s*now\s*on|aage\s*se|"
        r"hamesha|always|never|kabhi\s*mat|kabhi\s*nahi|roz|rozana|daily|every\s*day|"
        r"every\s*morning|every\s*night|meri\s*aadat|usually|aksar|by\s*default|strictly)\b",
        re.IGNORECASE,
    )

    _EXPLICIT_REMEMBER_ONLY_PATTERN = re.compile(
        r"\b(yaad\s*rakhna|remember\s*that|don'?t\s*forget|bhoolna\s*mat|"
        r"memory\s+mein\s+(?:save|daal|rakh)|save\s+(?:this|it)\s+(?:in|to)\s+memory)\b",
        re.IGNORECASE,
    )

    _TEMPORARY_ONE_OFF_PATTERN = re.compile(
        r"\b(sirf\s+abhi\s+ke\s+liye|abhi\s+ke\s+liye\s+bas|just\s+this\s+once|"
        r"only\s+for\s+(?:now|this\s+one|today)|is\s+baar\s+ke\s+liye\s+sirf|temporarily)\b",
        re.IGNORECASE,
    )

    _PREFERENCE_SIGNAL_PATTERN = re.compile(
        r"\b(pasand|prefer|prefers|like\s+to|love\s+to|hate|dislike|avoid|aadat|routine|habit|"
        r"favorite|favourite|dark\s+mode|light\s+mode|glassmorph\w*|vanilla\s+js|zero[- ]dependency|"
        r"inline\s+comments?|no\s+comments?|without\s+comments?|bina\s+comments?|"
        r"comments?\s+mat|mat\s+(?:daalna|daal|likhna|likho|use\s+karna|use\s+karo|karna\s+use)|"
        r"use\s+mat\s+kar(?:na|o)?|hi\s+rakhna|rakhna\s+hamesha|"
        r"short\s+(?:reply|replies|answer|answers|mein)|concise|crisp\s+replies?|brief\s+answers?|"
        r"detailed\s+(?:reply|replies|answer|answers)|hinglish\s+mein|english\s+mein|"
        r"formal\s+tone|casual\s+tone|no\s+sugarcoating|direct\s+answer)\b",
        re.IGNORECASE,
    )

    _SELF_PRONOUN_PATTERN = re.compile(
        r"\b(mai|main|hum|mujhe|mera|meri|mere|hu|hun|hoon|i|my|me)\b",
        re.IGNORECASE,
    )

    _MEIN_SELF_PATTERN = re.compile(
        r"(?:^|[.!?,]\s*|\b(?:aur|and|lekin|but|ki|that)\s+)mein\b|"
        r"\bmein\s+(?:hu|hun|hoon|ek|a|rehta|rehti|padhta|padhti|kaam|karta|karti|kar\s+raha|kar\s+rahi|bana\s+raha|bana\s+rahi|se\s+hu|se\s+hun|se\s+hoon)\b",
        re.IGNORECASE,
    )

    _NON_FACT_SELF_PHRASES = re.compile(
        r"\b(?:mera|meri|mere|my)\s+(?:(?:is|ye|yeh|current|active|open|visible)\s+)?"
        r"(?:screen|desktop|window|tab|tabs|browser|page|site|website|button|box|bar|input|cursor|mouse|canvas|overlay)\b|"
        r"\b(?:mujhe|mujhko)\s+(?:batao|bata|btado|bata\s*do|bata\s+dena|dikhao|dikha|dikha\s*do|sunao|padho|de\s*do)\b",
        re.IGNORECASE,
    )

    _EMAIL_LIKE_PATTERN = re.compile(
        r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
        re.IGNORECASE,
    )

    _PHONE_LIKE_PATTERN = re.compile(
        r"(?<!\d)(?:\+?\d[\d\s\-().]{8,16}\d)(?!\d)",
    )

    _SEND_ACTION_PATTERN = re.compile(
        r"\b(?:send|bhej|bhejo|bhej\s*do|forward|reply)\b",
        re.IGNORECASE,
    )

    _CORRECTION_PATTERN = re.compile(
        r"\b(?:correction|actually|nahi\s+(?:bhai|bro|sir|yaar)?\s*(?:ye|yeh|wo|woh)\s+hai|"
        r"sahi\s+(?:wala|wali|email|mail|number|naam|name|city|address)|"
        r"galat\s+(?:hai|tha|save|ho\s+gaya)|"
        r"ab\s+se\s+(?:mera|meri|mere|mujhe)|"
        r"(?:email|mail|number|phone|naam|name|city)\s+(?:update|change|replace|correct)\s+kar)\b",
        re.IGNORECASE,
    )

    @classmethod
    def _has_contact_value(cls, text: str) -> bool:
        raw = text or ""
        if cls._EMAIL_LIKE_PATTERN.search(raw):
            return True
        for m in cls._PHONE_LIKE_PATTERN.finditer(raw):
            if sum(1 for c in m.group(0) if c.isdigit()) >= 10:
                return True
        return False

    def __init__(self, memory_path="Data/jarvis_memory"):
        self.memory_path = Path(memory_path)
        self.memory_path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._extract_lock = threading.Lock()
        self.master_history_file = self.memory_path / "master_chat_history.jsonl"
        self.daily_summaries_file = self.memory_path / "daily_summaries.jsonl"
        old_json_file = self.memory_path / "master_chat_history.json"

        if old_json_file.exists() and not self.master_history_file.exists():
            old_data = self._load_json(old_json_file, [])
            self._rewrite_history_jsonl(self.master_history_file, old_data)
            try:
                os.remove(old_json_file)
            except Exception as e:
                logger.error(f"Failed to remove old json file: {e}")

        self.master_history = self._load_history_jsonl(self.master_history_file)
        self.daily_summaries = self._load_daily_summaries()
        self.last_message_date = self._get_last_message_date()
        self.ephemeral = {}
        self._ephemeral_expiry = {}
        self._devices_cache = []
        self._devices_cache_mtime = 0.0
        self._devices_meta_cache = {}
        self._devices_meta_mtime = 0.0
        self._sys_info_cache = {}
        self._sys_info_expiry = {}
        self._net_info_cache = {}
        self._net_info_expiry = {}
        self._net_refresh_inflight = set()
        self.live_feedback_queue = []
        self.current_mode = "General Assistant"
        self.mode_timer = datetime.now()
        self._confirmation_timer = None
        self._pending_proactive_items = []
        self._proactive_inbox_ttl = 1200
        self._proactive_inbox_max = 10
        self._summary_generation_lock = threading.Lock()
        self._deferred_extract_lock = threading.Lock()
        self._deferred_extract_states = []

        try:
            self.ltm_client = openai.OpenAI(
                api_key=LTM_EXTRACTION_API_KEY,
                base_url=LTM_EXTRACTION_ENDPOINT,
            ) if LTM_EXTRACTION_API_KEY else None
        except Exception as e:
            logger.error(f"Failed to initialize LTM extraction client: {e}")
            self.ltm_client = None

        try:
            self.summary_client = openai.OpenAI(
                api_key=MEMORY_SUMMARY_API_KEY,
                base_url=MEMORY_SUMMARY_ENDPOINT,
            ) if MEMORY_SUMMARY_API_KEY else None
        except Exception as e:
            logger.error(f"Failed to initialize summary client: {e}")
            self.summary_client = None

        self._retry_queue_path = self.memory_path / "extraction_retry_queue.jsonl"
        self._retry_lock = threading.Lock()
        self._retry_queue = []
        try:
            self._retry_queue = self._load_retry_queue()
        except Exception as e:
            logger.error(f"Retry queue load failed at startup: {e}")

        self._start_retry_drainer()
        self._start_background_pruning()
        if not os.getenv("PYTEST_CURRENT_TEST"):
            self._start_network_prewarm()

    def _classify_message_priority(self, message: str) -> str:
        if self._is_hard_skip(message):
            return "skip"
        if self._is_force_include(message):
            return "force"
        return "llm"

    def _is_hard_skip(self, message: str) -> bool:
        if not message or not message.strip():
            return True

        low = message.lower().strip()
        cleaned = self._LEADING_FILLERS.sub("", low).strip()

        if not cleaned:
            return True

        if self._EXPLICIT_REMEMBER_ONLY_PATTERN.search(cleaned):
            return False

        is_question = (
            bool(cleaned.endswith("?"))
            or bool(self._QUESTION_STARTERS.search(cleaned))
            or bool(self._INLINE_QUESTION_PATTERN.search(cleaned))
        )

        if is_question:
            if self._has_contact_value(cleaned) and self._CORRECTION_PATTERN.search(cleaned):
                return False
            return True

        if self._EXPLICIT_PERMANENT_PATTERN.search(cleaned):
            return False

        if (
            self._PREFERENCE_SIGNAL_PATTERN.search(cleaned)
            or self._has_contact_value(cleaned)
            or self._CORRECTION_PATTERN.search(cleaned)
        ):
            return False

        cleaned_fact_view = self._NON_FACT_SELF_PHRASES.sub(" ", cleaned)
        has_self_ref = bool(
            self._SELF_PRONOUN_PATTERN.search(cleaned_fact_view)
            or self._MEIN_SELF_PATTERN.search(cleaned_fact_view)
        )

        if re.match(
            r"^(hi|hello|hey|namaste|sup|whatsup|what'?s\s+up|hola|salam|good\s+(morning|evening|afternoon|night))[\s!?.,]*$",
            cleaned,
        ):
            return True

        if re.match(
            r"^(ok|okay|sure|cool|nice|thanks|thank\s+you|thik\s+hai|theek\s+hai|accha|acha|hmm|done|got\s+it|samajh\s+gaya|haan|han|nahi|yes|no|yeah|yup|nope|right|correct)[\s!?.,]*$",
            cleaned,
        ):
            return True

        command_verb_pattern = re.compile(
            r"\b(open|kholo|khol|close|band|play|chalao|bajao|send|bhej\w*|write|likho|likh|"
            r"run|execute|search|find|check|screenshot|volume|brightness|lock|sleep|mute|unmute|"
            r"banao|bnao|bana|dikhao|dikha|lagao|laga|draw|circle|arrow|highlight|spotlight|"
            r"verify|pause|resume|reset|hatao|hata|clear|save|"
            r"click|type|enter|scroll|press|hotkey|focus|switch|tab|tabs|kro|karo|kardo|maar|daba|dabao|again|dobara|dubara)\b",
            re.IGNORECASE,
        )

        explicit_self_pattern = re.compile(
            r"\b(mera|meri|mere|mujhe|mujhko|my|me|myself|hu|hun|hoon|i\s+am|i'?m)\b",
            re.IGNORECASE,
        )

        if command_verb_pattern.search(cleaned):
            if self._is_force_include(message) or explicit_self_pattern.search(cleaned_fact_view):
                return False
            return True

        if has_self_ref:
            return False

        if is_question:
            return True

        if any(cleaned.startswith(prefix) for prefix in self._COMMAND_PREFIXES):
            return True

        return True

    def _is_force_include(self, message: str) -> bool:
        if not message or not message.strip():
            return False

        raw_msg = message.strip()
        low = raw_msg.lower()
        cleaned = self._LEADING_FILLERS.sub("", low).strip()
        clean_raw = self._LEADING_FILLERS.sub("", raw_msg).strip()

        if not cleaned:
            return False

        if self._EXPLICIT_REMEMBER_ONLY_PATTERN.search(cleaned):
            return True

        if self._has_contact_value(cleaned) and self._CORRECTION_PATTERN.search(cleaned):
            return True

        is_question = bool(cleaned.endswith("?")) or bool(self._QUESTION_STARTERS.search(cleaned))
        if is_question:
            return False

        profile_pattern = re.compile(
            r"\b(mera|meri|mere|mere\s+paas|my)\s+"
            r"(naam|name|age|umar|email|mail|gmail|number|phone|mobile|contact|whatsapp|telegram|"
            r"instagram|handle|username|laptop|computer|pc|device|model|college|school|university|"
            r"degree|course|city|shehar|gaon|village|job|kaam|profession|project|bhai|behen|dost|friend|"
            r"father|mother|papa|mummy|mom|dad|gf|bf|girlfriend|boyfriend|birthday|janamdin|"
            r"janmdin|anniversary|wife|husband|address|location|surname|sirname|nickname|roll|id)\b",
            re.IGNORECASE,
        )

        identity_pattern = re.compile(
            r"\b(mai|main|mein|i\s+am|i'?m)\s+"
            r"(?:\d+\s+(?:saal|year|years)|.{0,40}?\b(?:developer|engineer|student|designer|coder|"
            r"freelancer|teacher|doctor|manager|writer|artist|programmer|trader)\b)",
            re.IGNORECASE,
        )

        preference_pattern = re.compile(
            r"\b(mujhe|mujhko|mera|meri|mere)\s+.{1,40}?\b(pasand|nahi\s*pasand|prefer|like|love|hate|dislike)\b|"
            r"\bi\s+(?:always\s+|usually\s+|strictly\s+)?(?:prefer|like|love|hate|dislike|avoid)\b",
            re.IGNORECASE,
        )

        style_imperative_pattern = re.compile(
            r"\b(?:comments?\s+mat|no\s+inline\s+comments?|without\s+comments?|bina\s+comments?|"
            r"dark\s+mode\s+(?:hi\s+)?rakhna|light\s+mode\s+(?:hi\s+)?rakhna|"
            r"short\s+(?:reply|replies|answers?)\s+(?:do|dena|rakhna)|"
            r"use\s+mat\s+kar(?:na|o)?)\b",
            re.IGNORECASE,
        )

        has_profile = bool(profile_pattern.search(cleaned))
        has_identity = bool(identity_pattern.search(cleaned))
        has_preference = bool(preference_pattern.search(cleaned))
        has_style_imp = bool(style_imperative_pattern.search(cleaned))
        has_explicit_perm = bool(self._EXPLICIT_PERMANENT_PATTERN.search(cleaned))
        has_correction = bool(self._CORRECTION_PATTERN.search(cleaned))
        has_contact_fact = bool(
            self._has_contact_value(cleaned)
            and (
                not self._SEND_ACTION_PATTERN.search(cleaned)
                or has_correction
                or self._SELF_PRONOUN_PATTERN.search(cleaned)
            )
        )

        if (
            has_profile
            or has_identity
            or has_preference
            or has_style_imp
            or has_explicit_perm
            or has_correction
            or has_contact_fact
        ):
            return True

        project_verb = re.search(
            r"\b(mai|main|mein)\s+(\S+)\s+(bana|bana\s+raha|bana\s+rahi|develop|building|build)\b",
            clean_raw,
            re.IGNORECASE,
        )
        if project_verb:
            entity = project_verb.group(2)
            if entity and entity[0].isupper() and entity.lower() not in {
                "ek", "a", "an", "ye", "yeh", "wo", "woh", "kuch",
            }:
                return True

        return False

    def _is_valid_triplet(self, src, rel, tgt):
        if not src or not rel or not tgt:
            return False
        src_clean = str(src).strip()
        tgt_clean = str(tgt).strip()
        rel_clean = str(rel).strip().lower()

        if not src_clean or not tgt_clean or not rel_clean:
            return False

        if not any(c.isascii() and c.isalnum() for c in src_clean):
            return False
        if not any(c.isascii() and c.isalnum() for c in tgt_clean):
            return False

        email_relations = {
            "has_email", "email", "mail", "gmail", "email_address", "email_id",
        }
        phone_relations = {
            "has_phone", "phone", "mobile", "mobile_number", "contact",
            "whatsapp", "whatsapp_number", "contact_number", "phone_number",
        }

        if rel_clean in email_relations:
            clean_email = re.sub(r"\s+", "", tgt_clean)
            clean_email = re.sub(r"[^\x20-\x7E]", "", clean_email)
            if not re.match(
                r"^[A-Za-z0-9_%+\-](?:[A-Za-z0-9._%+\-]*[A-Za-z0-9_%+\-])?@"
                r"[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?"
                r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,}$",
                clean_email,
            ):
                logger.debug(f"Rejecting email triplet with invalid format: '{tgt_clean}'")
                return False
            local_part, domain_part = clean_email.split("@", 1)
            domain_low = domain_part.lower()
            if ".." in local_part or domain_low.startswith(("therate", "attherate")):
                logger.debug(f"Rejecting email triplet with malformed or STT artifact: '{tgt_clean}'")
                return False
        elif rel_clean in phone_relations:
            digits = sum(1 for c in tgt_clean if c.isdigit())
            if digits < 7:
                logger.debug(f"Rejecting phone triplet with invalid format: '{tgt_clean}'")
                return False

        invalid_entities = {
            "agent", "info", "system", "jarvis", "data", "unknown",
            "yes", "no", "today", "tomorrow", "now", "thing", "stuff",
            "morning", "evening", "night", "afternoon", "subah", "raat", "shaam",
            "none", "null", "true", "false", "bhai", "sir", "bro",
        }
        if src_clean.lower() in invalid_entities or tgt_clean.lower() in invalid_entities:
            return False
        if len(src_clean) < 2 or len(tgt_clean) < 2:
            return False
        if src_clean.lower() == tgt_clean.lower():
            return False

        family_relations = {
            "father", "mother", "brother", "sister", "son",
            "daughter", "spouse", "uncle", "aunt",
        }
        if rel_clean in family_relations:
            if len(src_clean.split()) > 4 or len(tgt_clean.split()) > 4:
                return False

        ephemeral_or_behavioral_relations = {
            "is_doing", "eating", "going", "will_give", "must_remember",
            "status_update", "remember", "searching", "asking", "said",
            "talking_to", "wants_to", "planning_to", "habit", "has_habit",
            "routine", "has_routine", "daily_routine", "prefers_time",
            "works_at_time", "coding_time", "schedule",
        }
        if rel_clean in ephemeral_or_behavioral_relations:
            return False
        return True

    def set_pending_confirmation(self, task_data=None, ttl_seconds=90):
        with self._lock:
            if self._confirmation_timer:
                try:
                    self._confirmation_timer.cancel()
                except Exception as e:
                    logger.error(f"Error cancelling confirmation timer: {e}")
                self._confirmation_timer = None
            self.ephemeral["waiting_for_confirmation"] = True
            self.ephemeral.pop("proactive_confirmed", None)
            if task_data is not None:
                self.ephemeral["pending_task_data"] = task_data

            def _auto_expire():
                with self._lock:
                    self.ephemeral["waiting_for_confirmation"] = False
                    self.ephemeral.pop("proactive_confirmed", None)
                    self.ephemeral.pop("pending_task_data", None)
                    self._confirmation_timer = None

            self._confirmation_timer = threading.Timer(ttl_seconds, _auto_expire)
            self._confirmation_timer.daemon = True
            self._confirmation_timer.start()

    def clear_pending_confirmation(self):
        with self._lock:
            if self._confirmation_timer:
                try:
                    self._confirmation_timer.cancel()
                except Exception as e:
                    logger.error(f"Error cancelling confirmation timer: {e}")
                self._confirmation_timer = None
            self.ephemeral["waiting_for_confirmation"] = False
            self.ephemeral.pop("proactive_confirmed", None)
            self.ephemeral.pop("pending_task_data", None)

    def consume_pending_confirmation(self):
        with self._lock:
            if self._confirmation_timer:
                try:
                    self._confirmation_timer.cancel()
                except Exception as e:
                    logger.error(f"Error cancelling confirmation timer: {e}")
                self._confirmation_timer = None
            self.ephemeral["waiting_for_confirmation"] = False
            self.ephemeral.pop("proactive_confirmed", None)
            return self.ephemeral.pop("pending_task_data", None)

    def _prune_pending_proactive_items_locked(self):
        cutoff = time.time() - self._proactive_inbox_ttl
        self._pending_proactive_items = [
            item for item in self._pending_proactive_items
            if float(item.get("timestamp_epoch", 0)) >= cutoff
        ]

    def add_pending_proactive_items(self, items, teaser_text="", confirmation_ttl=180, activate_confirmation=True):
        if not items or not isinstance(items, list):
            return
        with self._lock:
            self._prune_pending_proactive_items_locked()
            existing_ids = {item.get("id") for item in self._pending_proactive_items if item.get("id")}
            now_ts = time.time()
            for raw_item in items:
                if not isinstance(raw_item, dict):
                    continue
                item_id = str(raw_item.get("id") or "").strip()
                if item_id and item_id in existing_ids:
                    continue
                entry = dict(raw_item)
                entry.setdefault("timestamp_epoch", now_ts)
                entry.setdefault("revealed", False)
                self._pending_proactive_items.append(entry)
                if item_id:
                    existing_ids.add(item_id)

            if len(self._pending_proactive_items) > self._proactive_inbox_max:
                self._pending_proactive_items = self._pending_proactive_items[-self._proactive_inbox_max:]

            if activate_confirmation:
                if self._confirmation_timer:
                    try:
                        self._confirmation_timer.cancel()
                    except Exception as e:
                        logger.error(f"Error cancelling confirmation timer: {e}")
                    self._confirmation_timer = None

                self.ephemeral["waiting_for_confirmation"] = True
                self.ephemeral["confirmation_mode"] = "proactive_inbox"
                if teaser_text:
                    self.ephemeral["last_proactive_teaser"] = teaser_text
                self.ephemeral.pop("proactive_confirmed", None)

                def _auto_expire_prompt():
                    with self._lock:
                        if self.ephemeral.get("confirmation_mode") == "proactive_inbox":
                            self.ephemeral["waiting_for_confirmation"] = False
                            self.ephemeral.pop("confirmation_mode", None)
                            self.ephemeral.pop("proactive_confirmed", None)
                        self._confirmation_timer = None

                self._confirmation_timer = threading.Timer(confirmation_ttl, _auto_expire_prompt)
                self._confirmation_timer.daemon = True
                self._confirmation_timer.start()

    def get_pending_proactive_items(self, include_revealed=False):
        with self._lock:
            self._prune_pending_proactive_items_locked()
            return [
                dict(item) for item in self._pending_proactive_items
                if include_revealed or not item.get("revealed", False)
            ]

    def mark_proactive_items_revealed(self, item_ids=None):
        with self._lock:
            self._prune_pending_proactive_items_locked()
            target_ids = {str(x) for x in item_ids} if item_ids is not None else None
            for item in self._pending_proactive_items:
                if target_ids is None or str(item.get("id", "")) in target_ids:
                    item["revealed"] = True

            if self._confirmation_timer and self.ephemeral.get("confirmation_mode") == "proactive_inbox":
                try:
                    self._confirmation_timer.cancel()
                except Exception as e:
                    logger.error(f"Error cancelling confirmation timer: {e}")
                self._confirmation_timer = None

            if self.ephemeral.get("confirmation_mode") == "proactive_inbox":
                self.ephemeral["waiting_for_confirmation"] = False
                self.ephemeral.pop("confirmation_mode", None)
                self.ephemeral.pop("proactive_confirmed", None)

    def dismiss_proactive_confirmation(self):
        with self._lock:
            if self._confirmation_timer and self.ephemeral.get("confirmation_mode") == "proactive_inbox":
                try:
                    self._confirmation_timer.cancel()
                except Exception as e:
                    logger.error(f"Error cancelling confirmation timer: {e}")
                self._confirmation_timer = None
            if self.ephemeral.get("confirmation_mode") == "proactive_inbox":
                self.ephemeral["waiting_for_confirmation"] = False
                self.ephemeral.pop("confirmation_mode", None)
                self.ephemeral.pop("proactive_confirmed", None)

    def consume_silent_flag(self) -> bool:
        with self._lock:
            return bool(self.ephemeral.pop("force_silent_agentic", False))

    def set_last_artifact(self, key: str, file_path: str, ttl_seconds: int = 600):
        if not key or not file_path or not str(file_path).strip():
            return
        with self._lock:
            clean_path = str(file_path).strip()
            self.ephemeral[key] = clean_path
            self._ephemeral_expiry[key] = time.time() + ttl_seconds

    def _prune_expired_ephemeral(self):
        now = time.time()
        with self._lock:
            expired_keys = [
                k for k, exp_ts in list(self._ephemeral_expiry.items())
                if now >= exp_ts
            ]
            for k in expired_keys:
                self._ephemeral_expiry.pop(k, None)
                self.ephemeral.pop(k, None)

    def sync_connected_devices(self):
        with self._lock:
            try:
                devices_file = Path("Data/SessionCookies/connected_devices.json")
                if not devices_file.exists():
                    alt_file = Path(__file__).resolve().parents[3] / "Data" / "SessionCookies" / "connected_devices.json"
                    if alt_file.exists():
                        devices_file = alt_file

                if devices_file.exists():
                    mtime = devices_file.stat().st_mtime
                    if mtime != self._devices_cache_mtime:
                        with open(devices_file, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        self._devices_cache = data if isinstance(data, list) else []
                        self._devices_cache_mtime = mtime
                else:
                    self._devices_cache = []
                    self._devices_cache_mtime = 0.0

                meta_file = devices_file.parent / "connected_devices_meta.json"
                if meta_file.exists():
                    meta_mtime = meta_file.stat().st_mtime
                    if meta_mtime != self._devices_meta_mtime:
                        with open(meta_file, "r", encoding="utf-8") as mf:
                            mdata = json.load(mf)
                        self._devices_meta_cache = mdata if isinstance(mdata, dict) else {}
                        self._devices_meta_mtime = meta_mtime
                else:
                    self._devices_meta_cache = {}
                    self._devices_meta_mtime = 0.0

                if self._devices_cache:
                    self.ephemeral["connected_devices"] = list(self._devices_cache)
                    self.ephemeral["connected_devices_meta"] = dict(self._devices_meta_cache)
                else:
                    self.ephemeral.pop("connected_devices", None)
                    self.ephemeral.pop("connected_devices_meta", None)
            except Exception as e:
                logger.warning(f"Failed to sync connected devices: {e}")

    @staticmethod
    def _format_connected_phones(devices, devices_meta) -> str:
        if not devices:
            return "None"
        meta_map = devices_meta if isinstance(devices_meta, dict) else {}
        formatted = []
        for did in devices:
            did_str = str(did)
            info = meta_map.get(did_str)
            if not isinstance(info, dict):
                formatted.append(did_str)
                continue
            details = []
            bat = info.get("battery")
            if isinstance(bat, dict) and isinstance(bat.get("level"), int):
                chg = ", charging" if bat.get("charging") else ""
                details.append(f"bat:{bat['level']}%{chg}")
            sto = info.get("storage")
            if isinstance(sto, dict) and sto.get("free_gb") is not None:
                details.append(f"free:{sto['free_gb']}GB")
            caps = info.get("capabilities")
            if isinstance(caps, dict) and caps:
                enabled = [
                    k for k in (
                        "termux_api", "storage", "contacts", "sms",
                        "calls", "notifications", "wallpaper", "open_files",
                    ) if caps.get(k)
                ]
                if enabled:
                    details.append("caps:" + "/".join(enabled))
                else:
                    details.append("caps:none")
            formatted.append(f"{did_str} ({'; '.join(details)})" if details else did_str)
        return ", ".join(formatted)

    def set_ml_ephemeral(self, ml_payload: dict, ttl_seconds: int = 600):
        if not isinstance(ml_payload, dict) or not ml_payload:
            return
        with self._lock:
            exp_ts = time.time() + ttl_seconds
            self.ephemeral["ml_prediction"] = dict(ml_payload)
            self.ephemeral["predicted_mood"] = ml_payload.get("mood", "")
            self.ephemeral["recommended_emotion"] = ml_payload.get("recommended_emotion", "")
            self.ephemeral["predicted_apps"] = list(ml_payload.get("likely_apps", []))
            self.ephemeral["predicted_tools"] = list(ml_payload.get("preferred_tools", []))
            for k in ("ml_prediction", "predicted_mood", "recommended_emotion", "predicted_apps", "predicted_tools"):
                self._ephemeral_expiry[k] = exp_ts

    def _prune_expired_sys_net_cache(self):
        now = time.time()
        with self._lock:
            for k in list(self._sys_info_expiry.keys()):
                if now >= self._sys_info_expiry[k]:
                    self._sys_info_cache.pop(k, None)
                    self._sys_info_expiry.pop(k, None)

    def _start_network_prewarm(self):
        def _worker():
            try:
                ssid = self._probe_wifi_ssid_sync()
                ip = self._probe_local_ip_sync()
                now = time.time()
                with self._lock:
                    self._net_info_cache["ssid"] = ssid
                    self._net_info_expiry["ssid"] = now + 120
                    self._net_info_cache["ip"] = ip
                    self._net_info_expiry["ip"] = now + 120
            except Exception as e:
                logger.debug(f"Network cache prewarm skipped: {e}")

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception:
            pass

    def _trigger_net_refresh_async(self, key: str):
        with self._lock:
            if key in self._net_refresh_inflight:
                return
            self._net_refresh_inflight.add(key)

        def _worker():
            try:
                if key == "ssid":
                    val = self._probe_wifi_ssid_sync()
                    ttl = 120
                else:
                    val = self._probe_local_ip_sync()
                    ttl = 120
                now = time.time()
                with self._lock:
                    self._net_info_cache[key] = val
                    self._net_info_expiry[key] = now + ttl
            except Exception as e:
                logger.debug(f"Async network refresh failed ({key}): {e}")
            finally:
                with self._lock:
                    self._net_refresh_inflight.discard(key)

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception:
            with self._lock:
                self._net_refresh_inflight.discard(key)

    def _gather_system_info(self) -> dict:
        self._prune_expired_sys_net_cache()
        with self._lock:
            cached = dict(self._sys_info_cache)
        needed = (
            "os_name", "os_release", "username", "hostname",
            "home", "desktop", "downloads", "timezone", "python",
        )
        if all(k in cached for k in needed):
            return cached

        fresh = {}
        try:
            fresh["os_name"] = platform.system() or "Unknown"
            fresh["os_release"] = platform.release() or ""
            fresh["username"] = getpass.getuser() or "unknown"
            fresh["hostname"] = platform.node() or "Unknown"
            home_path = Path.home()
            fresh["home"] = str(home_path).replace("\\", "/")
            fresh["desktop"] = str(home_path / "Desktop").replace("\\", "/")
            fresh["downloads"] = str(home_path / "Downloads").replace("\\", "/")
            try:
                fresh["timezone"] = str(datetime.now().astimezone().tzinfo)
            except Exception:
                fresh["timezone"] = "Unknown"
            fresh["python"] = ".".join(str(x) for x in sys.version_info[:2])
        except Exception as e:
            logger.warning(f"System info gather failed: {e}")

        now = time.time()
        with self._lock:
            for k, v in fresh.items():
                self._sys_info_cache[k] = v
                self._sys_info_expiry[k] = now + 3600
            cached = dict(self._sys_info_cache)
        return cached

    def _probe_wifi_ssid_sync(self) -> str:
        ssid = None
        try:
            system = platform.system()
            if system == "Windows":
                try:
                    result = subprocess.run(
                        ["netsh", "wlan", "show", "interfaces"],
                        capture_output=True, text=True, timeout=3,
                        creationflags=0x08000000,
                    )
                    for line in result.stdout.splitlines():
                        if "SSID" in line and "BSSID" not in line:
                            parts = line.split(":", 1)
                            if len(parts) == 2:
                                candidate = parts[1].strip()
                                if candidate:
                                    ssid = candidate
                                    break
                except Exception:
                    pass
            elif system == "Linux":
                try:
                    result = subprocess.run(
                        ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
                        capture_output=True, text=True, timeout=3,
                    )
                    for line in result.stdout.splitlines():
                        if line.startswith("yes:"):
                            ssid = line.split(":", 1)[1].strip()
                            break
                except Exception:
                    pass
            elif system == "Darwin":
                try:
                    result = subprocess.run(
                        ["/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport", "-I"],
                        capture_output=True, text=True, timeout=3,
                    )
                    for line in result.stdout.splitlines():
                        if " SSID:" in line:
                            ssid = line.split("SSID:", 1)[1].strip()
                            break
                except Exception:
                    pass
        except Exception as e:
            logger.debug(f"WiFi detection failed: {e}")
        return ssid or "Unknown"

    def _get_wifi_ssid(self) -> str:
        now = time.time()
        with self._lock:
            cached = self._net_info_cache.get("ssid")
            expiry = self._net_info_expiry.get("ssid", 0.0)
        if cached is not None:
            if now >= expiry:
                self._trigger_net_refresh_async("ssid")
            return cached
        self._trigger_net_refresh_async("ssid")
        return "Unknown"

    def _probe_local_ip_sync(self) -> str:
        ip = "Unknown"
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
            finally:
                s.close()
        except Exception:
            try:
                ip = socket.gethostbyname(socket.gethostname())
            except Exception:
                ip = "Unknown"
        return ip

    def _get_local_ip(self) -> str:
        now = time.time()
        with self._lock:
            cached = self._net_info_cache.get("ip")
            expiry = self._net_info_expiry.get("ip", 0.0)
        if cached is not None:
            if now >= expiry:
                self._trigger_net_refresh_async("ip")
            return cached
        self._trigger_net_refresh_async("ip")
        return "Unknown"

    def _build_ltm_context_block(
        self,
        current_command: str = "",
        english_query: str = "",
        mode: str = "agentic",
    ) -> tuple:
        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine

            core_limit = 4 if mode == "fast" else 5
            query_limit = 3 if mode == "fast" else 5

            core_facts = ltm_engine.get_core_identity_facts(limit=core_limit)
            combined_query = f"{current_command or ''} {english_query or ''}".strip()
            query_facts = (
                ltm_engine.get_query_relevant_facts(combined_query, limit=query_limit)
                if combined_query
                else []
            )

            merged = []
            seen = set()
            for fact in core_facts:
                if fact not in seen:
                    seen.add(fact)
                    merged.append(fact)
            for fact in query_facts:
                if fact not in seen:
                    seen.add(fact)
                    merged.append(fact)

            if not merged:
                return "", 0

            lines = ["[LTM_KNOWN_FACTS]"]
            for fact in merged:
                lines.append(f"- {fact}")
            return "\n".join(lines), len(merged)
        except Exception as e:
            logger.warning(f"LTM facts block error ({mode}): {e}")
            return "", 0

    def _get_ltm_facts_block(self, current_command: str = "", english_query: str = "", mode: str = "agentic") -> str:
        block, _ = self._build_ltm_context_block(
            current_command=current_command,
            english_query=english_query,
            mode=mode,
        )
        return block

    def _get_active_canvas_block(self) -> str:
        try:
            from tools.SystemTools.ScreenCanvasTool import get_canvas_state_snapshot
            snap = get_canvas_state_snapshot()
            count = int(snap.get("count") or 0)
            if count <= 0:
                return ""
            items = snap.get("items") or []
            lines = [
                f"[ACTIVE_SCREEN_CANVAS] ({count} active | visible={snap.get('visible', True)} | capture_excluded={snap.get('exclude_from_capture', True)})"
            ]
            for it in items[:8]:
                ttl_s = it.get("ttl_remaining_s")
                ttl_tag = f"ttl={ttl_s}s" if ttl_s is not None else "sticky"
                lines.append(f"- {it.get('summary', it.get('id', 'item'))} [group={it.get('group', 'default')}, {ttl_tag}]")
            if count > 8:
                lines.append(f"- (+{count - 8} more items; call screen_canvas(action='list') for full list)")
            return "\n".join(lines)
        except Exception:
            return ""

    def get_ephemeral_context(
        self,
        mode: str = "agentic",
        current_command: str = "",
        is_proactive_reveal: bool = False,
    ) -> str:
        t_start = time.perf_counter()
        user_name = os.getenv("USER_NAME", "Sir")
        now = datetime.now()
        time_str = now.strftime("%A, %d %B %Y | %I:%M %p")

        if mode == "fast":
            with self._lock:
                self._prune_pending_proactive_items_locked()
                unrevealed_items = [
                    dict(item) for item in self._pending_proactive_items
                    if not item.get("revealed", False)
                ]
                english_query = self.ephemeral.get("current_english_query", "")
                active_domains = list(self.ephemeral.get("active_domains") or [])

            blocks = [
                f"[IDENTITY] User Name: {user_name}",
                f"[RUNTIME] Time: {time_str}",
            ]
            if unrevealed_items:
                inbox_summary = ", ".join(
                    f"{it.get('sender', 'Unknown')} ({it.get('source', 'Message')})"
                    for it in unrevealed_items[-5:]
                )
                blocks.append(
                    f"[PENDING_PROACTIVE_INBOX] {len(unrevealed_items)} unread alert(s): {inbox_summary}"
                )
            canvas_block = self._get_active_canvas_block()
            if canvas_block:
                blocks.append(canvas_block)

            ltm_count = 0
            beh_count = 0
            beh_global = 0
            beh_ctx = 0
            beh_top_sim = 0.0

            if not is_proactive_reveal:
                ltm_block, ltm_count = self._build_ltm_context_block(
                    current_command=current_command,
                    english_query=english_query,
                    mode="fast",
                )
                if ltm_block:
                    blocks.append(ltm_block)

                try:
                    from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
                    beh_det = behavioral_pattern_engine.format_fast_ephemeral_details(
                        current_command=current_command,
                        english_query=english_query,
                        domains=active_domains,
                    )
                    beh_block = beh_det["block"]
                    beh_count = beh_det["total"]
                    beh_global = beh_det["global_count"]
                    beh_ctx = beh_det["ctx_count"]
                    beh_top_sim = beh_det["top_sim"]
                    if beh_block:
                        blocks.append(beh_block)
                except Exception as e:
                    logger.error(f"Behavioral ephemeral inject error (fast): {e}")

            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            logger.info(
                f"[MEM_TELEMETRY] mode=fast | ltm_injected={ltm_count} | "
                f"beh_injected={beh_count} (global={beh_global}, ctx={beh_ctx}, top_sim={beh_top_sim:.2f}) | "
                f"latency_ms={elapsed_ms:.2f}"
            )
            return "\n\n".join(blocks)

        with self._lock:
            self._prune_expired_ephemeral()
            self.sync_connected_devices()
            self._prune_pending_proactive_items_locked()

            devices = self.ephemeral.get("connected_devices") or []
            devices_meta = self.ephemeral.get("connected_devices_meta") or {}
            english_query = self.ephemeral.get("current_english_query", "")
            domain = self.ephemeral.get("current_domain", "")
            active_domains = list(self.ephemeral.get("active_domains") or [])
            waiting_confirm = bool(self.ephemeral.get("waiting_for_confirmation"))
            confirm_mode = self.ephemeral.get("confirmation_mode", "")
            last_teaser = self.ephemeral.get("last_proactive_teaser", "")
            pending_data = self.ephemeral.get("pending_task_data") or {}
            current_mode = self.current_mode

        sys_info = self._gather_system_info()
        wifi_ssid = self._get_wifi_ssid()
        local_ip = self._get_local_ip()

        beh_block = ""
        beh_count = 0
        beh_global = 0
        beh_ctx = 0
        beh_top_sim = 0.0
        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            beh_det = behavioral_pattern_engine.format_ephemeral_details(
                current_command=current_command,
                mode=mode,
                english_query=english_query,
                domain=domain,
                domains=active_domains,
            )
            beh_block = beh_det["block"]
            beh_count = beh_det["total"]
            beh_global = beh_det["global_count"]
            beh_ctx = beh_det["ctx_count"]
            beh_top_sim = beh_det["top_sim"]
        except Exception as e:
            logger.error(f"Behavioral ephemeral inject error ({mode}): {e}")
            beh_block = ""

        ltm_block, ltm_count = self._build_ltm_context_block(
            current_command=current_command,
            english_query=english_query,
            mode="agentic",
        )

        tz_str = sys_info.get("timezone", "Unknown")
        os_line = f"{sys_info.get('os_name', 'Unknown')} {sys_info.get('os_release', '')}".strip()
        phones_str = self._format_connected_phones(devices, devices_meta)

        if waiting_confirm:
            if confirm_mode == "proactive_inbox":
                confirm_str = last_teaser or "Pending incoming message alert awaiting user confirmation"
            else:
                pending_summary = pending_data.get("proactive_question") if isinstance(pending_data, dict) else None
                confirm_str = pending_summary or "Active — awaiting user reply"
        else:
            confirm_str = "None"

        blocks = []
        blocks.append(
            "[IDENTITY]\n"
            f"- User Name: {user_name}\n"
            f"- OS Username: {sys_info.get('username', 'unknown')}\n"
            f"- Device: {sys_info.get('hostname', 'Unknown')}"
        )
        blocks.append(
            "[SYSTEM_ENVIRONMENT]\n"
            f"- OS: {os_line}\n"
            f"- Home: {sys_info.get('home', 'Unknown')}\n"
            f"- Desktop: {sys_info.get('desktop', 'Unknown')}\n"
            f"- Downloads: {sys_info.get('downloads', 'Unknown')}"
        )
        blocks.append(
            "[NETWORK]\n"
            f"- WiFi: {wifi_ssid}\n"
            f"- Local IP: {local_ip}\n"
            f"- Connected Phones: {phones_str}"
        )
        blocks.append(
            "[RUNTIME]\n"
            f"- Time: {time_str}\n"
            f"- Timezone: {tz_str}\n"
            f"- Mode: {current_mode}\n"
            f"- Pending Confirmation: {confirm_str}"
        )
        canvas_block = self._get_active_canvas_block()
        if canvas_block:
            blocks.append(canvas_block)
        if beh_block:
            blocks.append(beh_block)
        if ltm_block:
            blocks.append(ltm_block)

        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        logger.info(
            f"[MEM_TELEMETRY] mode=agentic | domains={active_domains or [domain or 'general_none']} | "
            f"ltm_injected={ltm_count} | beh_injected={beh_count} "
            f"(global={beh_global}, ctx={beh_ctx}, top_sim={beh_top_sim:.2f}) | "
            f"latency_ms={elapsed_ms:.2f}"
        )
        return "\n\n".join(blocks)

    def get_static_ephemeral_context(self, current_command: str = "") -> str:
        with self._lock:
            self._prune_expired_ephemeral()
            self.sync_connected_devices()
            english_query = self.ephemeral.get("current_english_query", "")
            domain = self.ephemeral.get("current_domain", "")
            active_domains = list(self.ephemeral.get("active_domains") or [])

        sys_info = self._gather_system_info()

        beh_block = ""
        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            beh_block = behavioral_pattern_engine.format_ephemeral_block(
                current_command=current_command,
                mode="agentic",
                english_query=english_query,
                domain=domain,
                domains=active_domains,
            )
        except Exception as e:
            logger.error(f"Behavioral ephemeral inject error (static): {e}")
            beh_block = ""

        ltm_block = self._get_ltm_facts_block(
            current_command=current_command,
            english_query=english_query,
            mode="agentic",
        )

        os_line = f"{sys_info.get('os_name', 'Unknown')} {sys_info.get('os_release', '')}".strip()
        user_name = os.getenv("USER_NAME", "Sir")

        blocks = []
        blocks.append(
            "[IDENTITY]\n"
            f"- User Name: {user_name}\n"
            f"- OS Username: {sys_info.get('username', 'unknown')}\n"
            f"- Device: {sys_info.get('hostname', 'Unknown')}"
        )
        blocks.append(
            "[SYSTEM_ENVIRONMENT]\n"
            f"- OS: {os_line}\n"
            f"- Home: {sys_info.get('home', 'Unknown')}\n"
            f"- Desktop: {sys_info.get('desktop', 'Unknown')}\n"
            f"- Downloads: {sys_info.get('downloads', 'Unknown')}"
        )
        if beh_block:
            blocks.append(beh_block)
        if ltm_block:
            blocks.append(ltm_block)

        return "\n\n".join(blocks)

    def get_dynamic_ephemeral_context(self, current_command: str = "") -> str:
        with self._lock:
            self._prune_expired_ephemeral()
            self.sync_connected_devices()
            devices = self.ephemeral.get("connected_devices") or []
            devices_meta = self.ephemeral.get("connected_devices_meta") or {}
            waiting_confirm = bool(self.ephemeral.get("waiting_for_confirmation"))
            pending_data = self.ephemeral.get("pending_task_data") or {}
            english_query = self.ephemeral.get("current_english_query", "")
            current_mode = self.current_mode

        wifi_ssid = self._get_wifi_ssid()
        local_ip = self._get_local_ip()
        phones_str = self._format_connected_phones(devices, devices_meta)
        tz_str = self._gather_system_info().get("timezone", "Unknown")

        if waiting_confirm:
            pending_summary = None
            if isinstance(pending_data, dict):
                pending_summary = pending_data.get("proactive_question")
            confirm_str = pending_summary or "Active — awaiting user reply"
        else:
            confirm_str = "None"

        now = datetime.now()
        time_str = now.strftime("%A, %d %B %Y | %I:%M %p")

        ltm_block = self._get_ltm_facts_block(
            current_command=current_command,
            english_query=english_query,
            mode="agentic",
        )

        blocks = []
        blocks.append(
            "[NETWORK]\n"
            f"- WiFi: {wifi_ssid}\n"
            f"- Local IP: {local_ip}\n"
            f"- Connected Phones: {phones_str}"
        )
        blocks.append(
            "[RUNTIME]\n"
            f"- Time: {time_str}\n"
            f"- Timezone: {tz_str}\n"
            f"- Mode: {current_mode}\n"
            f"- Pending Confirmation: {confirm_str}"
        )
        canvas_block = self._get_active_canvas_block()
        if canvas_block:
            blocks.append(canvas_block)
        if ltm_block:
            blocks.append(ltm_block)

        return "\n\n".join(blocks)

    def add_live_feedback(self, text):
        if text and text.strip():
            clean_text = text.strip()
            with self._lock:
                self.live_feedback_queue.append(clean_text)

    def get_and_clear_feedback(self):
        with self._lock:
            if not self.live_feedback_queue:
                return ""
            feedback = " | ".join(self.live_feedback_queue)
            self.live_feedback_queue.clear()
            return feedback

    def _load_json(self, file_path, default):
        try:
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            return default
        except Exception as e:
            logger.error(f"Failed to load JSON from {file_path}: {e}")
            return default

    def _load_history_jsonl(self, file_path):
        history = []
        if file_path.exists():
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            history.append(json.loads(line))
            except Exception as e:
                logger.error(f"Failed to load JSONL from {file_path}: {e}")
        return history

    def _append_history_jsonl(self, file_path, entry):
        with self._lock:
            try:
                with open(file_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception as e:
                logger.error(f"Failed to append to JSONL {file_path}: {e}")

    def _rewrite_history_jsonl(self, file_path, data_list):
        with self._lock:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    for entry in data_list:
                        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception as e:
                logger.error(f"Failed to rewrite JSONL {file_path}: {e}")

    def _load_daily_summaries(self):
        summaries = {}
        if self.daily_summaries_file.exists():
            try:
                with open(self.daily_summaries_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            entry = json.loads(line)
                            date_key = entry.get("date")
                            if date_key:
                                summaries[date_key] = {
                                    "summary": entry.get("summary", ""),
                                    "message_count": entry.get("message_count", 0),
                                    "generated_at": entry.get("generated_at", ""),
                                }
            except Exception as e:
                logger.error(f"Failed to load daily summaries: {e}")
        return summaries

    def _save_daily_summary(self, date_str, summary, message_count):
        with self._lock:
            try:
                entry = {
                    "date": date_str,
                    "summary": summary,
                    "message_count": message_count,
                    "generated_at": datetime.now().isoformat(),
                }
                with open(self.daily_summaries_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                self.daily_summaries[date_str] = {
                    "summary": summary,
                    "message_count": message_count,
                    "generated_at": entry["generated_at"],
                }
            except Exception as e:
                logger.error(f"Failed to save daily summary for {date_str}: {e}")

    def _rewrite_daily_summaries(self):
        with self._lock:
            try:
                with open(self.daily_summaries_file, "w", encoding="utf-8") as f:
                    for date_key in sorted(self.daily_summaries.keys()):
                        data = self.daily_summaries[date_key]
                        entry = {
                            "date": date_key,
                            "summary": data.get("summary", ""),
                            "message_count": data.get("message_count", 0),
                            "generated_at": data.get("generated_at", ""),
                        }
                        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception as e:
                logger.error(f"Failed to rewrite daily summaries: {e}")

    def _get_last_message_date(self):
        if not self.master_history:
            return datetime.now().strftime("%Y-%m-%d")
        try:
            last = self.master_history[-1]
            ts = datetime.fromisoformat(last.get("timestamp", ""))
            return ts.strftime("%Y-%m-%d")
        except Exception:
            return datetime.now().strftime("%Y-%m-%d")

    def _collect_messages_for_date(self, date_str):
        messages = []
        for msg in self.master_history:
            try:
                ts = datetime.fromisoformat(msg.get("timestamp", ""))
                if ts.strftime("%Y-%m-%d") == date_str:
                    messages.append(msg)
            except Exception:
                continue
        return messages

    def _generate_daily_summary(self, date_str, messages=None):
        if not self.summary_client:
            return None
        if date_str in self.daily_summaries:
            return self.daily_summaries[date_str].get("summary")

        with self._summary_generation_lock:
            if date_str in self.daily_summaries:
                return self.daily_summaries[date_str].get("summary")

            try:
                if messages is None:
                    messages = self._collect_messages_for_date(date_str)

                if len(messages) < MEMORY_SUMMARY_MIN_MESSAGES:
                    return None

                conversation_lines = []
                for msg in messages:
                    role = msg.get("role", "UNKNOWN")
                    message = msg.get("message", "")
                    if not message:
                        continue
                    conversation_lines.append(f"{role}: {message}")

                conversation_text = "\n".join(conversation_lines)
                if len(conversation_text) > 12000:
                    conversation_text = conversation_text[:12000] + "\n...[truncated]"

                prompt = (
                    f"You are summarizing one full day of conversation between a user and Jarvis (an AI assistant).\n"
                    f"Write a concise 2-4 sentence summary covering: key topics discussed, decisions made, important facts mentioned, and actions taken.\n"
                    f"Preserve important proper nouns exactly as they appear (people names, project names, place names).\n"
                    f"Respond in natural English/Hinglish (Roman script).\n"
                    f"Only include information clearly present in the conversation. Do not invent or infer.\n"
                    f"Output plain text only. No JSON, no markdown headers.\n\n"
                    f"Date: {date_str}\n\n"
                    f"Conversation:\n{conversation_text}\n\n"
                    f"Summary:"
                )

                response = self.summary_client.chat.completions.create(
                    model=MEMORY_SUMMARY_MODEL,
                    messages=[
                        {"role": "system", "content": "You are a precise, faithful conversation summarizer. Output plain text only."},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.0,
                    max_tokens=300,
                )

                summary = response.choices[0].message.content.strip()
                if not summary:
                    return None

                self._save_daily_summary(date_str, summary, len(messages))
                logger.info(f"Generated daily summary for {date_str} ({len(messages)} messages)")
                return summary

            except Exception as e:
                logger.error(f"Daily summary generation failed for {date_str}: {e}")
                return None

    def catchup_summaries(self):
        if not MEMORY_SUMMARY_CATCHUP_ON_STARTUP:
            return
        if not self.summary_client or not self.master_history:
            return
        try:
            today = datetime.now().date()
            day_groups = {}
            for msg in self.master_history:
                try:
                    ts = datetime.fromisoformat(msg.get("timestamp", ""))
                    msg_date = ts.date()
                    if msg_date < today:
                        day_key = msg_date.strftime("%Y-%m-%d")
                        day_groups.setdefault(day_key, []).append(msg)
                except Exception:
                    continue

            missing = []
            for day_key, msgs in day_groups.items():
                if day_key not in self.daily_summaries and len(msgs) >= MEMORY_SUMMARY_MIN_MESSAGES:
                    missing.append((day_key, msgs))

            missing.sort(key=lambda x: x[0])
            missing = missing[-MEMORY_SUMMARY_MAX_CATCHUP_DAYS:]

            if not missing:
                return

            logger.info(f"Memory catch-up: generating {len(missing)} missing daily summaries...")
            for day_key, msgs in missing:
                self._generate_daily_summary(day_key, msgs)
        except Exception as e:
            logger.error(f"Catchup summaries error: {e}")

    def _load_retry_queue(self):
        queue = []
        if not self._retry_queue_path.exists():
            return queue
        try:
            with open(self._retry_queue_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if isinstance(entry, dict) and entry.get("message"):
                            queue.append(entry)
                    except json.JSONDecodeError:
                        continue
        except Exception as e:
            logger.error(f"Retry queue load error: {e}")
        return queue

    def _save_retry_queue(self):
        with self._retry_lock:
            try:
                tmp_path = self._retry_queue_path.with_suffix(".jsonl.tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    for entry in self._retry_queue:
                        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                os.replace(tmp_path, self._retry_queue_path)
            except Exception as e:
                logger.error(f"Retry queue save error: {e}")

    def _queue_for_retry(self, message, reason):
        if not message:
            return
        with self._retry_lock:
            for entry in self._retry_queue:
                if entry.get("message") == message:
                    entry["attempts"] = int(entry.get("attempts", 1))
                    entry["last_attempt"] = datetime.now().isoformat()
                    entry["reason"] = reason
                    self._save_retry_queue()
                    return
            self._retry_queue.append({
                "message": message,
                "timestamp": datetime.now().isoformat(),
                "last_attempt": datetime.now().isoformat(),
                "attempts": 1,
                "reason": reason,
            })
            self._save_retry_queue()

    def _remove_from_retry_queue(self, message):
        with self._retry_lock:
            self._retry_queue = [e for e in self._retry_queue if e.get("message") != message]
            self._save_retry_queue()

    def _start_retry_drainer(self):
        def drain_loop():
            while True:
                time.sleep(300)
                try:
                    self._drain_retry_queue()
                except Exception as e:
                    logger.error(f"Retry drain error: {e}")

        threading.Thread(target=drain_loop, daemon=True).start()

    def _drain_retry_queue(self):
        with self._retry_lock:
            to_process = list(self._retry_queue)

        if not to_process:
            return

        logger.info(f"Draining extraction retry queue ({len(to_process)} items)...")

        remaining = []
        for entry in to_process:
            message = entry.get("message", "")
            attempts = int(entry.get("attempts", 1))
            reason = entry.get("reason", "unknown")

            if attempts >= 3:
                logger.warning(f"Dropping extraction retry (3 attempts exhausted): '{message[:80]}' | reason={reason}")
                continue

            try:
                result = self._extract_hybrid_memory_ai(message, is_force=True)
                ltm_saved = int(result.get("ltm_saved", 0)) if result else 0
                beh_saved = int(result.get("behavioral_saved", 0)) if result else 0
                if ltm_saved > 0 or beh_saved > 0 or bool(result and result.get("is_task_only")):
                    logger.info(f"Retry extraction resolved: '{message[:80]}'")
                    continue
            except Exception as e:
                logger.error(f"Retry extraction failed: {e}")

            entry["attempts"] = attempts + 1
            entry["last_attempt"] = datetime.now().isoformat()
            remaining.append(entry)

        with self._retry_lock:
            self._retry_queue = remaining
            self._save_retry_queue()

    def _async_extract_hybrid_memory(self, message):
        def _worker():
            try:
                result = self._extract_hybrid_memory_ai(message)
                if result and str(result.get("reason", "")).startswith("api_error"):
                    self._queue_for_retry(message, result.get("reason"))
            except Exception as e:
                logger.error(f"Async extraction worker failed: {e}")
                self._queue_for_retry(message, f"async_error: {str(e)[:150]}")

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as e:
            logger.error(f"Hybrid memory thread starting error: {e}")
            self._queue_for_retry(message, f"thread_error: {str(e)[:150]}")

    def _sync_extract_and_verify(self, message, set_ephemeral_flag: bool = True):
        is_explicit_rem = bool(self._EXPLICIT_REMEMBER_ONLY_PATTERN.search(message or ""))
        edges_before = -1
        patterns_before = -1

        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine
            edges_before = ltm_engine.graph.number_of_edges()
        except Exception:
            pass

        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            patterns_before = len(behavioral_pattern_engine.patterns)
        except Exception:
            pass

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(self._extract_hybrid_memory_ai, message, True)

        result = None
        try:
            result = future.result(timeout=8.0)
        except concurrent.futures.TimeoutError:
            logger.warning(f"Force extraction timeout after 8s: '{message[:80]}'")
            if set_ephemeral_flag and is_explicit_rem:
                self.ephemeral["extraction_failed"] = message
            self._queue_for_retry(message, "force_timeout")
            future.add_done_callback(lambda f: self._on_late_extraction(f, message))
            return False
        except Exception as e:
            logger.error(f"Force extraction raised: {e}")
            if set_ephemeral_flag and is_explicit_rem:
                self.ephemeral["extraction_failed"] = message
            self._queue_for_retry(message, f"force_raised: {str(e)[:150]}")
            return False
        finally:
            executor.shutdown(wait=False)

        ltm_saved = int(result.get("ltm_saved", 0)) if result else 0
        beh_saved = int(result.get("behavioral_saved", 0)) if result else 0
        reason = (result.get("reason", "") if result else "") or ""
        skipped = bool(result.get("skipped", False)) if result else False
        is_task_only = bool(result.get("is_task_only", False)) if result else False

        edges_after = edges_before
        patterns_after = patterns_before

        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine
            edges_after = ltm_engine.graph.number_of_edges()
        except Exception:
            pass

        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            patterns_after = len(behavioral_pattern_engine.patterns)
        except Exception:
            pass

        edges_delta = (edges_after - edges_before) if edges_before >= 0 else 0
        patterns_delta = (patterns_after - patterns_before) if patterns_before >= 0 else 0

        verified = (ltm_saved > 0) or (beh_saved > 0) or (edges_delta > 0) or (patterns_delta > 0)

        if verified:
            if set_ephemeral_flag:
                self.ephemeral.pop("extraction_failed", None)
            logger.info(
                f"Force extraction VERIFIED: ltm={ltm_saved} (delta_edges={edges_delta}) "
                f"behavioral={beh_saved} (delta_patterns={patterns_delta})"
            )
            return True

        if is_task_only:
            if set_ephemeral_flag:
                self.ephemeral.pop("extraction_failed", None)
            logger.info(
                f"Force extraction evaluated as pure task instruction (no durable facts): '{message[:80]}'"
            )
            return True

        if skipped:
            logger.warning(f"Force extraction skipped by LLM (reason={reason}): '{message[:80]}'")
        else:
            logger.warning(f"Force extraction completed empty: '{message[:80]}'")

        if set_ephemeral_flag and is_explicit_rem:
            self.ephemeral["extraction_failed"] = message
        self._queue_for_retry(message, f"force_empty: {reason}")
        return False

    def _start_deferred_force_extract(self, message: str):
        state = {
            "event": threading.Event(),
            "message": message,
            "failed": False,
            "explicit_remember": bool(self._EXPLICIT_REMEMBER_ONLY_PATTERN.search(message or "")),
        }
        with self._deferred_extract_lock:
            self._deferred_extract_states.append(state)
            if len(self._deferred_extract_states) > 12:
                self._deferred_extract_states = self._deferred_extract_states[-12:]

        def _worker():
            try:
                ok = self._sync_extract_and_verify(message, set_ephemeral_flag=False)
                if not ok:
                    state["failed"] = True
            except Exception as e:
                logger.error(f"Deferred force extraction worker failed: {e}")
                state["failed"] = True
            finally:
                state["event"].set()

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as e:
            logger.error(f"Failed to start deferred force extraction thread: {e}")
            state["failed"] = True
            state["event"].set()

    def consume_deferred_extraction_warning(self, timeout: float = 1.5):
        with self._deferred_extract_lock:
            states = list(self._deferred_extract_states)
            self._deferred_extract_states.clear()

        if states:
            deadline = time.monotonic() + max(0.0, float(timeout))
            for st in states:
                if not st.get("explicit_remember"):
                    continue
                rem = max(0.0, deadline - time.monotonic())
                completed = st["event"].wait(timeout=rem)
                if completed and st["failed"]:
                    return st["message"]
            return None

        with self._lock:
            return self.ephemeral.pop("extraction_failed", None)

    def _on_late_extraction(self, future, message):
        try:
            result = future.result(timeout=30)
            ltm_saved = int(result.get("ltm_saved", 0)) if result else 0
            beh_saved = int(result.get("behavioral_saved", 0)) if result else 0
            if ltm_saved > 0 or beh_saved > 0:
                logger.info(f"Late extraction succeeded for: '{message[:80]}'")
                if self.ephemeral.get("extraction_failed") == message:
                    self.ephemeral.pop("extraction_failed", None)
                self._remove_from_retry_queue(message)
        except Exception as e:
            logger.warning(f"Late extraction failed: {e}")

    @staticmethod
    def _safe_parse_extraction_json(raw_text: str):
        if not raw_text:
            raise ValueError("empty_llm_json")
        clean_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.MULTILINE).strip()
        json_match = re.search(r"(\{.*\})", clean_text, re.DOTALL)
        if json_match:
            clean_text = json_match.group(1).strip()
        try:
            parsed = json.loads(clean_text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        try:
            from json_repair import repair_json
            repaired = repair_json(clean_text, return_objects=False)
            if isinstance(repaired, str):
                parsed = json.loads(repaired)
                if isinstance(parsed, dict):
                    return parsed
            elif isinstance(repaired, dict):
                return repaired
        except Exception:
            pass
        depth = 0
        in_str = False
        esc = False
        for i, ch in enumerate(clean_text):
            if esc:
                esc = False
                continue
            if ch == "\\":
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    parsed = json.loads(clean_text[:i + 1])
                    if isinstance(parsed, dict):
                        return parsed
        if depth > 0:
            parsed = json.loads(clean_text + ("}" * depth))
            if isinstance(parsed, dict):
                return parsed
        raise ValueError("unparseable_extraction_json")

    def _extract_hybrid_memory_ai(self, message, is_force=False):
        if not self.ltm_client:
            return {
                "ltm_saved": 0,
                "behavioral_saved": 0,
                "skipped": True,
                "reason": "no_ltm_client",
            }

        result = {
            "ltm_saved": 0,
            "behavioral_saved": 0,
            "skipped": False,
            "is_task_only": False,
            "reason": "",
        }

        with self._extract_lock:
            recent_history = ""
            if self.master_history:
                recent_history = "\n".join([
                    f"{msg.get('role', '')}: {msg.get('message', '')}"
                    for msg in self.master_history[-6:]
                ])

            existing_nodes_str = "None"
            existing_relations_str = "None"
            existing_patterns_str = "None"
            try:
                from core.brain.Memory.LifetimeMemory import ltm_engine
                top_nodes = ltm_engine.get_all_node_names(limit=100)
                if top_nodes:
                    existing_nodes_str = ", ".join(top_nodes)

                top_relations = ltm_engine.get_all_relations(limit=50)
                if top_relations:
                    existing_relations_str = ", ".join(top_relations)
            except Exception as e:
                logger.error(f"Failed to fetch LTM nodes or relations: {e}")

            try:
                from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
                existing_patterns_str = behavioral_pattern_engine.get_active_patterns_summary(limit=25)
            except Exception as e:
                logger.error(f"Failed to fetch Behavioral patterns summary: {e}")

            ltm_confidence_gate = 0.60 if is_force else 0.66
            is_temp_only = bool(self._TEMPORARY_ONE_OFF_PATTERN.search(message or ""))

            prompt = f"""You are the Unified Hybrid Memory Extractor for Jarvis (an AI assistant).
Analyze the user's latest message using the recent conversation context and classify durable knowledge into TWO STRICTLY SEPARATE memory systems.

CRITICAL EXTRACTION RULES:
- Report your actual confidence between 0.0 and 1.0. Do NOT pre-filter based on confidence; the caller applies its own threshold.
- Set `is_task_only: true` ONLY when the message is a PURE action command with ZERO durable personal facts, relationships, preferences, or entities. Example: "Chrome kholo", "Screenshot lo", "Volume badha do". If TRUE, all other extraction fields MUST be false/empty.
- If the message is BOTH a task instruction AND contains a durable fact or preference (name, relationship, entity, project, UI/coding/reply preference), STILL extract it. Set `is_current_task_instruction: true` AND `is_task_only: false`, and extract the facts/patterns.
- Example 1 (pure task): "Chrome kholo" -> `is_task_only: true`, `has_ltm_facts: false`, `has_behavioral_patterns: false`.
- Example 2 (mixed fact): "Mera GhostVault project banao" -> `is_task_only: false`, `is_current_task_instruction: true`, `has_ltm_facts: true` ([User] --(DEVELOPS)--> [GhostVault]).
- Example 3 (mixed preference): "Mere liye ek dashboard banao, mujhe dark mode pasand hai" -> `is_task_only: false`, `is_current_task_instruction: true`, `has_behavioral_patterns: true` (scope: "global", domain: "ui_design", topic: "ui_theme", action: "ADD").
- Example 4 (style imperative): "Code mein inline comments mat daalna" -> `is_task_only: false`, `has_behavioral_patterns: true` (scope: "global", domain: "coding", topic: "code_comments", action: "ADD", confidence: 0.90).
- Example 5 (multi-fact with relationship link): "Mera naam Kaif Ansari hai, main Muzaffarnagar mein rehta hoon aur dost Sahil ka number 9876543210 hai" -> `is_task_only: false`, `has_ltm_facts: true` with 4 triplets: `[User] --(HAS_NAME)--> [Kaif Ansari]`, `[User] --(LIVES_IN)--> [Muzaffarnagar]`, `[User] --(HAS_FRIEND)--> [Sahil]`, `[Sahil] --(HAS_PHONE)--> [9876543210]`, `has_behavioral_patterns: false`.
- `is_current_task_instruction`, `is_task_only`, `has_ltm_facts`, and `has_behavioral_patterns` MUST always be JSON booleans `true` or `false` (never `null`).
- Questions and casual addressing ("bhai", "bro") are NOT facts. Never extract Jarvis as a brother or friend.
- Skip purely temporary one-off moods or phrasing like "sirf abhi ke liye" / "just this once".

SYSTEM 1: LTM GRAPH TRIPLETS (`ltm_triplets`) - Static entity facts:
- Always represent the user as the exact string "User" in `source`.
- Identity (name, age, city, college, degree, profession), Relationships (family, friends), Assets (laptop model, phone, vehicle), Projects, Contacts (emails, phone numbers of user or friends).
- RELATIONSHIP LINKING (MANDATORY): Whenever the message mentions a named friend, family member, or colleague (e.g., "mera dost Sahil", "mere papa X", "meri sister Y"), ALWAYS emit BOTH the relationship link from User (e.g., `[User] --(HAS_FRIEND)--> [Sahil]`, `[User] --(FATHER)--> [X]`) AND any attribute edge on that person (e.g., `[Sahil] --(HAS_PHONE)--> [9876543210]`). Never leave a named person disconnected from User.
- CONTACT INFO: Extract EVERY valid email as `[Entity] --(HAS_EMAIL)--> [actual_email]` and EVERY phone number (digits stripped of spaces/parens if needed) as `[Entity] --(HAS_PHONE)--> [actual_number]`. Emit ONE triplet per value. Skip obviously broken STT emails (leading dot or `@therate`).
- Set `is_singular: true` ONLY for strictly single-value facts (HAS_NAME, LIVES_IN, HAS_AGE, DOB, FATHER, MOTHER, SPOUSE, WORKS_AT, WORKS_AS, COLLEGE, DEGREE).
- Set `replace_existing: true` when the user explicitly corrects or replaces an earlier phone/email/device/city/name (e.g., "nahi bhai ye hai X", "mera naya number ab X hai"). Otherwise keep `replace_existing: false`.
- Omit `inverse` unless it adds real value, so JSON stays short and clean.
- If the message contains MULTIPLE distinct durable facts, emit ALL triplets in the same array.

SYSTEM 2: BEHAVIORAL PATTERNS (`behavioral_patterns`) - Recurring habits, style rules, and preferences:
- Coding rules, UI aesthetics, reply length/tone/language, scheduling/time routines, workflow habits.
- `domain` must be exactly one of: coding, scheduling, communication, ui_design, lifestyle.
- `scope` must be `"global"` (applies broadly: reply length, tone, language, no code comments, dark/light theme preference) OR `"contextual"` (specific scenarios: coding time slots, workout routines, specific stack/workflow).
- `topic` must be normalized snake_case (e.g., ui_theme, code_comments, communication_style, response_language, coding_schedule).
- CONSOLIDATION: Check [EXISTING BEHAVIORAL PATTERNS] below:
  - Use `"action": "ADD"` and `"target_id": ""` for a brand new preference.
  - Use `"action": "REINFORCE"` and `"target_id": "<existing_id>"` if the user restates or confirms an existing pattern.
  - Use `"action": "SUPERSEDE"` and `"target_id": "<existing_id>"` if the user changes or reverses an existing pattern (e.g., switching from dark mode to light mode).
- Set `is_explicit_permanent: true` if user used permanent words ("hamesha", "roz", "always", "never", "yaad rakhna", "from now on", "mat daalna", "rakhna", "strictly").
- Write `meaning` and `trigger_contexts` in PURE ENGLISH. Keep `raw_statement` verbatim.

[EXISTING GRAPH RELATIONS]: {existing_relations_str}
[EXISTING GRAPH NODES]: {existing_nodes_str}
[EXISTING BEHAVIORAL PATTERNS]:
{existing_patterns_str}
[Recent Conversation Context]:
{recent_history if recent_history else 'No recent history.'}
[User's Latest Message]: "{message}"

Return STRICT JSON:
{{
  "reasoning": "Brief explanation",
  "is_current_task_instruction": boolean,
  "is_task_only": boolean,
  "has_ltm_facts": boolean,
  "ltm_triplets": [
    {{
      "source": "User",
      "relation": "UPPERCASE_RELATION",
      "target": "Entity",
      "is_singular": boolean,
      "replace_existing": boolean,
      "metadata": {{
        "confidence": 0.0,
        "context": "Brief context",
        "source_message": "User snippet"
      }},
      "inverse": {{
        "relation": "INVERSE_RELATION",
        "target": "User"
      }}
    }}
  ],
  "has_behavioral_patterns": boolean,
  "behavioral_patterns": [
    {{
      "action": "ADD|REINFORCE|SUPERSEDE",
      "target_id": "",
      "type": "routine|preference|habit|dislike",
      "scope": "global|contextual",
      "domain": "coding|scheduling|communication|ui_design|lifestyle",
      "topic": "snake_case_slot",
      "is_explicit_permanent": boolean,
      "raw_statement": "Verbatim user quote",
      "meaning": "Pure English interpretation",
      "trigger_contexts": "4-6 scenarios",
      "confidence": 0.0
    }}
  ]
}}"""

            last_error = None
            use_json_mode = True

            for attempt in range(3):
                try:
                    req_kwargs = {
                        "model": LTM_EXTRACTION_MODEL,
                        "messages": [
                            {"role": "system", "content": "You are a precise hybrid memory extraction engine. Output strictly valid JSON."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.0,
                        "max_tokens": 1500,
                    }
                    if use_json_mode:
                        req_kwargs["response_format"] = {"type": "json_object"}
                    response = self.ltm_client.chat.completions.create(**req_kwargs)
                    raw_text = (response.choices[0].message.content or "").strip()
                    logger.info(f"Extraction raw LLM output (first 600 chars): {raw_text[:600]}")
                    try:
                        data = self._safe_parse_extraction_json(raw_text)
                    except Exception:
                        logger.error(f"Extraction unparseable raw output (first 1600 chars): {raw_text[:1600]}")
                        raise

                    is_task = data.get("is_current_task_instruction") is True
                    is_task_only = data.get("is_task_only") is True
                    result["is_task_only"] = is_task_only
                    triplets_raw = data.get("ltm_triplets")
                    patterns_raw = data.get("behavioral_patterns")
                    triplets_list = triplets_raw if isinstance(triplets_raw, list) else []
                    patterns_list = patterns_raw if isinstance(patterns_raw, list) else []
                    has_ltm = (data.get("has_ltm_facts") is True) or bool(triplets_list)
                    has_beh = (data.get("has_behavioral_patterns") is True) or bool(patterns_list)

                    logger.info(
                        f"Hybrid Extraction | task={is_task} | task_only={is_task_only} | "
                        f"LTM={has_ltm} ({len(triplets_list)}) | "
                        f"Behavioral={has_beh} ({len(patterns_list)})"
                    )

                    if has_ltm and triplets_list:
                        triplets = triplets_list
                        try:
                            from core.brain.Memory.LifetimeMemory import ltm_engine
                            for t in triplets:
                                if not isinstance(t, dict):
                                    continue
                                src = str(t.get("source", "")).strip()
                                rel = str(t.get("relation", "")).strip().upper()
                                tgt = str(t.get("target", "")).strip()
                                is_singular = bool(t.get("is_singular", False))
                                replace_existing = bool(t.get("replace_existing", False))
                                metadata = t.get("metadata", {}) or {}
                                try:
                                    conf = float(metadata.get("confidence", 0.0))
                                except (ValueError, TypeError):
                                    conf = 0.0
                                inverse = t.get("inverse")

                                if conf < ltm_confidence_gate:
                                    logger.debug(f"LTM Triplet rejected (conf={conf:.2f} < {ltm_confidence_gate}): [{src}] --({rel})--> [{tgt}]")
                                    continue

                                if not self._is_valid_triplet(src, rel, tgt):
                                    logger.debug(f"LTM Triplet invalid: [{src}] --({rel})--> [{tgt}]")
                                    continue

                                valid_inverse = None
                                if isinstance(inverse, dict):
                                    inv_rel = str(inverse.get("relation", "")).strip().upper()
                                    inv_tgt = str(inverse.get("target") or src).strip()
                                    if self._is_valid_triplet(tgt, inv_rel, inv_tgt):
                                        valid_inverse = {"relation": inv_rel, "target": inv_tgt}

                                ltm_engine.record_triplet(
                                    src,
                                    rel,
                                    tgt,
                                    metadata=metadata,
                                    inverse=valid_inverse,
                                    is_singular=is_singular,
                                    replace_existing=replace_existing,
                                )
                                result["ltm_saved"] += 1
                                try:
                                    src_disp = ltm_engine._normalize_entity(src) or "<empty>"
                                    tgt_disp = ltm_engine._normalize_entity(tgt) or "<empty>"
                                    rel_disp = ltm_engine._canonicalize_relation(rel) or "<empty>"
                                    logger.info(
                                        f"LTM Saved: [{src_disp}] --({rel_disp})--> [{tgt_disp}] "
                                        f"(conf={conf:.2f}, replace={replace_existing})"
                                    )
                                except Exception:
                                    logger.info(f"LTM Saved: [{src}] --({rel})--> [{tgt}] (conf={conf:.2f})")
                        except Exception as e:
                            logger.error(f"LTM Engine Save Error: {e}")

                    if has_beh and patterns_list and not is_temp_only:
                        patterns = patterns_list
                        try:
                            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
                            for p in patterns:
                                if not isinstance(p, dict):
                                    continue
                                if not p.get("raw_statement"):
                                    p["raw_statement"] = message.strip()
                                if self._TEMPORARY_ONE_OFF_PATTERN.search(str(p.get("raw_statement", ""))):
                                    logger.debug(f"Skipping temporary behavioral statement: {p.get('raw_statement', '')[:60]}")
                                    continue

                                up_res = behavioral_pattern_engine._upsert_pattern(p)
                                if isinstance(up_res, dict) and up_res.get("status") != "rejected":
                                    result["behavioral_saved"] += 1
                        except Exception as e:
                            logger.error(f"Behavioral Engine Save Error: {e}")

                    return result

                except Exception as e:
                    last_error = e
                    err_low = str(e).lower()
                    if use_json_mode and (
                        "failed to generate json" in err_low
                        or "failed to validate json" in err_low
                        or "json_validate_failed" in err_low
                        or "response_format" in err_low
                    ):
                        use_json_mode = False
                    logger.error(f"Hybrid Memory API error (attempt {attempt + 1}/3): {e}")
                    if attempt < 2:
                        time.sleep(1)

            result["reason"] = f"api_error: {str(last_error)[:200]}" if last_error else "api_error"
            if is_force:
                raise RuntimeError(result["reason"])
            return result

    def _start_background_pruning(self):
        try:
            threading.Thread(target=self._prune_old_messages, daemon=True).start()
            timer = threading.Timer(86400, self._start_background_pruning)
            timer.daemon = True
            timer.start()
        except Exception as e:
            logger.error(f"Pruning timer error: {e}")

    def _prune_old_messages(self):
        with self._lock:
            if not self.master_history:
                return
            history_snapshot = list(self.master_history)

        try:
            now = datetime.now()
            raw_cutoff = now - timedelta(days=MEMORY_RAW_RETENTION_DAYS)
            summary_cutoff = now - timedelta(days=MEMORY_SUMMARY_RETENTION_DAYS)

            day_groups = {}
            for msg in history_snapshot:
                try:
                    ts = datetime.fromisoformat(msg.get("timestamp", now.isoformat()))
                    if ts < raw_cutoff:
                        day_key = ts.strftime("%Y-%m-%d")
                        day_groups.setdefault(day_key, []).append(msg)
                except Exception:
                    continue

            for day_key, msgs in day_groups.items():
                if day_key not in self.daily_summaries and len(msgs) >= MEMORY_SUMMARY_MIN_MESSAGES:
                    self._generate_daily_summary(day_key, msgs)

            with self._lock:
                filtered_history = []
                for msg in self.master_history:
                    try:
                        msg_time = datetime.fromisoformat(msg.get("timestamp", now.isoformat()))
                        if msg_time >= raw_cutoff:
                            filtered_history.append(msg)
                    except Exception:
                        continue

                if len(filtered_history) < len(self.master_history):
                    removed = len(self.master_history) - len(filtered_history)
                    self.master_history = filtered_history
                    self._rewrite_history_jsonl(self.master_history_file, self.master_history)
                    logger.info(f"Pruned {removed} raw messages older than {MEMORY_RAW_RETENTION_DAYS} days")

            self._prune_old_summaries(summary_cutoff)
        except Exception as e:
            logger.error(f"Pruning history error: {e}")

    def _prune_old_summaries(self, cutoff):
        to_remove = []
        for date_key in list(self.daily_summaries.keys()):
            try:
                day = datetime.strptime(date_key, "%Y-%m-%d")
                if day < cutoff:
                    to_remove.append(date_key)
            except Exception:
                continue

        if not to_remove:
            return

        for key in to_remove:
            del self.daily_summaries[key]
        self._rewrite_daily_summaries()
        logger.info(f"Pruned {len(to_remove)} daily summaries older than {MEMORY_SUMMARY_RETENTION_DAYS} days")

    def _track_session_state(self, message):
        try:
            if (datetime.now() - self.mode_timer).total_seconds() / 60 > 30:
                self.current_mode = "General Assistant"
            msg_lower = message.lower()
            if any(w in msg_lower for w in ["code", "python", "error", "bug", "script", "terminal", "git"]):
                self.current_mode = "Technical"
                self.mode_timer = datetime.now()
            elif any(w in msg_lower for w in ["joke", "song", "play", "movie"]):
                self.current_mode = "Casual"
                self.mode_timer = datetime.now()
        except Exception as e:
            logger.error(f"Session state error: {e}")

    def add_message(self, role, message, metadata=None, defer_force_verify: bool = False):
        if not message or not message.strip():
            return
        try:
            if metadata and isinstance(metadata, dict):
                for key, value in metadata.items():
                    if isinstance(value, str) and len(value) > 2000:
                        metadata[key] = value[:2000] + "\n\n[...Data Truncated to save Memory]"

            now = datetime.now()
            today_key = now.strftime("%Y-%m-%d")

            new_entry = {
                "role": role,
                "message": message,
                "timestamp": now.isoformat(),
            }
            if metadata:
                new_entry["metadata"] = metadata

            with self._lock:
                self.master_history.append(new_entry)

            self._append_history_jsonl(self.master_history_file, new_entry)

            if self.last_message_date != today_key:
                old_date = self.last_message_date
                self.last_message_date = today_key
                if old_date and old_date not in self.daily_summaries:
                    threading.Thread(
                        target=self._generate_daily_summary,
                        args=(old_date,),
                        daemon=True,
                    ).start()

            ignore_words = {
                "ok", "okay", "yes", "no", "thanks", "thank you", "clear",
                "done", "nice", "cool", "hmm", "acha",
            }

            if role == "USER" and message.lower().strip() not in ignore_words:
                self._track_session_state(message)

                try:
                    priority = self._classify_message_priority(message)
                except Exception as e:
                    logger.error(f"Priority classification failed, defaulting to async: {e}")
                    priority = "llm"

                logger.info(f"[MEM_TELEMETRY] extract={priority} | msg='{message[:80]}'")

                if priority == "skip":
                    logger.debug(f"Memory extraction SKIP (hard filter): '{message[:80]}'")
                elif priority == "force":
                    if defer_force_verify:
                        self._start_deferred_force_extract(message)
                    else:
                        self._sync_extract_and_verify(message)
                else:
                    self._async_extract_hybrid_memory(message)
        except Exception as e:
            logger.error(f"Error adding message to memory: {e}")

    def _format_entry(self, entry, dt):
        time_str = dt.strftime("%d %b, %H:%M")
        role = entry.get("role", "UNKNOWN")
        message = entry.get("message", "")
        metadata = entry.get("metadata", {})

        if role == "CONVERSATION":
            block = f"[{time_str}]\n{message}"
        else:
            block = f"[{time_str}]\n<{role.capitalize()}>\n{message}"

        if metadata:
            log_content = []
            apps_opened = metadata.get("apps_opened", [])
            apps_closed = metadata.get("apps_closed", [])
            files_touched = metadata.get("files_touched", [])
            system_events = metadata.get("system_events", [])
            if apps_opened or apps_closed or files_touched or system_events:
                log_content.append("  ACTIONS TAKEN:")
                if apps_opened:
                    log_content.append(f"  - Opened Apps: {', '.join(apps_opened)}")
                if apps_closed:
                    log_content.append(f"  - Closed Apps: {', '.join(apps_closed)}")
                if files_touched:
                    log_content.append(f"  - Files Touched: {', '.join(files_touched)}")
                for evt in system_events:
                    log_content.append(f"  - System: {evt}")
            if log_content:
                xml_log = "\n<System_Execution_Log>\n" + "\n".join(log_content).strip() + "\n</System_Execution_Log>"
                block += xml_log

        if role != "CONVERSATION":
            block += f"\n</{role.capitalize()}>"
        return block

    def get_fast_history_context(self):
        with self._lock:
            if not self.master_history:
                return "No recent conversation."
            recent_entries = list(self.master_history[-10:])
        try:
            history_str = []
            for entry in recent_entries:
                time_str = datetime.fromisoformat(entry.get("timestamp", datetime.now().isoformat())).strftime("%H:%M")
                if entry.get("role") == "CONVERSATION":
                    line = f"[{time_str}] {entry.get('message', '')}"
                else:
                    line = f"[{time_str}] {entry.get('role', 'UNKNOWN')}: {entry.get('message', '')}"
                metadata = entry.get("metadata", {})
                if isinstance(metadata, dict):
                    meta_parts = []
                    if metadata.get("apps_opened"):
                        meta_parts.append(f"Opened: {', '.join(metadata['apps_opened'])}")
                    if metadata.get("apps_closed"):
                        meta_parts.append(f"Closed: {', '.join(metadata['apps_closed'])}")
                    if metadata.get("files_touched"):
                        meta_parts.append(f"Files: {', '.join(metadata['files_touched'])}")
                    if metadata.get("system_events"):
                        meta_parts.append(f"Events: {'; '.join(metadata['system_events'][:3])}")
                    if meta_parts:
                        line += f" [Actions: {' | '.join(meta_parts)}]"
                history_str.append(line)
            return "\n".join(history_str)
        except Exception as e:
            logger.error(f"Context retrieval error: {e}")
            return "Error retrieving history."

    def get_fast_messages(self, max_turns: int = 6, max_chars: int = 350, exclude_command: str = ""):
        with self._lock:
            if not self.master_history:
                return []
            recent_entries = list(self.master_history[-(max_turns * 3):])

        try:
            exclude_clean = (exclude_command or "").strip()
            if recent_entries and exclude_clean:
                last = recent_entries[-1]
                if (
                    str(last.get("role", "")).upper() == "USER"
                    and str(last.get("message", "")).strip() == exclude_clean
                ):
                    recent_entries = recent_entries[:-1]

            normalized = []
            for entry in recent_entries:
                raw_role = str(entry.get("role", "")).upper()
                text = str(entry.get("message", "")).strip()
                if not text:
                    continue

                if raw_role == "USER":
                    role = "user"
                elif raw_role == "JARVIS":
                    role = "assistant"
                elif raw_role == "PROACTIVE_REVEALED":
                    role = "assistant"
                    text = f"[Revealed Alert] {text}"
                else:
                    continue

                if len(text) > max_chars:
                    text = text[:max_chars].rstrip() + "..."

                if normalized and normalized[-1]["role"] == role:
                    merged = normalized[-1]["content"] + "\n" + text
                    if len(merged) > max_chars * 2:
                        merged = merged[-(max_chars * 2):]
                    normalized[-1]["content"] = merged
                else:
                    normalized.append({"role": role, "content": text})

            while normalized and normalized[0]["role"] != "user":
                normalized.pop(0)

            while normalized and normalized[-1]["role"] != "assistant":
                normalized.pop()

            if len(normalized) > max_turns:
                normalized = normalized[-max_turns:]
                while normalized and normalized[0]["role"] != "user":
                    normalized.pop(0)

            return normalized
        except Exception as e:
            logger.error(f"Fast messages retrieval error: {e}")
            return []

    def get_agentic_fast_context(self):
        with self._lock:
            if not self.master_history:
                return "<Recent_Context>\nNo recent conversation.\n</Recent_Context>"
            recent_entries = list(self.master_history[-10:])
        try:
            history_lines = ["<Recent_Context>"]
            for entry in recent_entries:
                dt = datetime.fromisoformat(entry.get("timestamp", datetime.now().isoformat()))
                time_str = dt.strftime("%H:%M")
                role = entry.get("role", "UNKNOWN")
                message = entry.get("message", "")
                metadata = entry.get("metadata", {})
                if role == "CONVERSATION":
                    block = f"[{time_str}]\n{message}"
                else:
                    block = f"[{time_str}]\n<{role.capitalize()}>\n{message}"
                if metadata:
                    log_content = []
                    apps_opened = metadata.get("apps_opened", [])
                    apps_closed = metadata.get("apps_closed", [])
                    files_touched = metadata.get("files_touched", [])
                    system_events = metadata.get("system_events", [])
                    if apps_opened or apps_closed or files_touched or system_events:
                        log_content.append("  ACTIONS TAKEN:")
                        if apps_opened:
                            log_content.append(f"  - Opened Apps: {', '.join(apps_opened)}")
                        if apps_closed:
                            log_content.append(f"  - Closed Apps: {', '.join(apps_closed)}")
                        if files_touched:
                            log_content.append(f"  - Files Touched: {', '.join(files_touched)}")
                        for evt in system_events:
                            log_content.append(f"  - System: {evt}")
                        log_content.append("")
                    if log_content:
                        xml_log = "\n<System_Execution_Log>\n" + "\n".join(log_content).strip() + "\n</System_Execution_Log>"
                        block += xml_log
                if role != "CONVERSATION":
                    block += f"\n</{role.capitalize()}>"
                history_lines.append(block)
            history_lines.append("</Recent_Context>")
            return "\n\n".join(history_lines)
        except Exception as e:
            logger.error(f"Agent context retrieval error: {e}")
            return "<Recent_Context>\nError retrieving history.\n</Recent_Context>"

    def get_chat_history_for_tool(self, query=None):
        try:
            today = datetime.now().date()
            raw_cutoff = today - timedelta(days=MEMORY_RAW_RETENTION_DAYS)
            raw_cutoff_str = raw_cutoff.strftime("%Y-%m-%d")

            query_terms = []
            if query and isinstance(query, str):
                query_terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]

            def matches(text):
                if not query_terms:
                    return True
                text_lower = str(text).lower()
                return any(term in text_lower for term in query_terms)

            recent_blocks = []
            for entry in self.master_history:
                try:
                    ts = datetime.fromisoformat(entry.get("timestamp", ""))
                    date_key = ts.strftime("%Y-%m-%d")
                    if date_key >= raw_cutoff_str:
                        message = entry.get("message", "")
                        if matches(message):
                            recent_blocks.append(self._format_entry(entry, ts))
                except Exception:
                    continue

            summary_blocks = []
            for date_key in sorted(self.daily_summaries.keys()):
                if date_key < raw_cutoff_str:
                    summary = self.daily_summaries[date_key].get("summary", "")
                    if matches(summary):
                        summary_blocks.append(f"[{date_key}]\n{summary}")

            if not recent_blocks and not summary_blocks:
                return "No matching conversation history found in the last 15 days."

            parts = []
            if recent_blocks:
                parts.append(
                    f"=== RECENT MESSAGES (last {MEMORY_RAW_RETENTION_DAYS} days) ===\n"
                    + "\n\n".join(recent_blocks)
                )
            if summary_blocks:
                parts.append(
                    f"=== DAILY SUMMARIES (older days, up to {MEMORY_SUMMARY_RETENTION_DAYS} days) ===\n"
                    + "\n\n".join(summary_blocks)
                )
            return "\n\n".join(parts)
        except Exception as e:
            logger.error(f"History for tool retrieval error: {e}")
            return "Error retrieving conversation history."
