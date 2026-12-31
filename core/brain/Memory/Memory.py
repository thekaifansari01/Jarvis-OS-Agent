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
        r"^\s*(?:(?:jarvis|bhai|bhaee|bro|sir|boss|hey|hi|hello|listen|sun|suno|dekh|dekho|please|plz|ek\s+kaam\s+kar(?:o|na)?)\b[\s,!.:-]*)+",
        re.IGNORECASE,
    )

    _TRIVIAL_ACK_RE = re.compile(
        r"^(?:hi|hello|hey|namaste|sup|whatsup|what'?s\s+up|hola|salam|"
        r"good\s+(?:morning|evening|afternoon|night)|"
        r"ok|okay|sure|cool|nice|thanks|thank\s+you|thik\s+hai|theek\s+hai|"
        r"accha|acha|hmm|done|got\s+it|samajh\s+gaya|haan|han|nahi|yes|no|"
        r"yeah|yup|nope|right|correct|stop|cancel|clear|bye|goodbye)[\s!?.,]*$",
        re.IGNORECASE,
    )

    _EXPLICIT_REMEMBER_PATTERN = re.compile(
        r"\b(ya+d\s*rakhna|remember\s*that|don'?t\s*forget|bhoolna\s*mat|"
        r"memory\s+mein\s+(?:save|daal|rakh)|save\s+(?:this|it)\s+(?:in|to)\s+memory|"
        r"note\s+kar\s*(?:lo|le|lena))\b",
        re.IGNORECASE,
    )

    _TEMPORARY_ONE_OFF_PATTERN = re.compile(
        r"\b(sirf\s+abhi\s+ke\s+liye|abhi\s+ke\s+liye\s+bas|just\s+this\s+once|"
        r"only\s+for\s+(?:now|this\s+one|today)|is\s+baar\s+ke\s+liye\s+sirf|temporarily)\b",
        re.IGNORECASE,
    )

    _QUESTION_STARTERS = re.compile(
        r"^\s*(?:kya|kab|kaise|kahan|kaun|kisne|kisko|kitna|kitne|kyu|kyun|"
        r"what|who|when|where|why|how|which|can\s+you|could\s+you|will\s+you|do\s+you|is\s+there|tell\s+me)\b",
        re.IGNORECASE,
    )

    _INLINE_QUESTION_PATTERN = re.compile(
        r"\b(?:kya\s+(?:kya\s+)?(?:hai|hain|tha|thi|ya+d|pata|naam|nam|number|email|mail|preferences?|habits?|patterns?)|"
        r"kaun\s+hai|kahan\s+hai|kab\s+hai|kitna\s+hai|"
        r"(?:ye|yeh|wo|woh|mujhe)\s+bata(?:o|en|\s*do)?(?:\s+ki)?)\b",
        re.IGNORECASE,
    )

    _DURABLE_CUE_PATTERN = re.compile(
        r"\b(hamesha|always|never|kabhi\s*mat|kabhi\s*nahi|from\s*now\s*on|aage\s*se|ab\s+se|"
        r"pasand|prefer|prefers|like\s+to|love\s+to|hate|dislike|avoid|aadat|routine|habit|"
        r"favorite|favourite|comments?\s+mat|no\s+comments?|without\s+comments?|bina\s+comments?|"
        r"mera\s+(?:naam|nam|email|mail|number|phone|city|college|school|degree|laptop|dost|bhai|behen|father|papa|mother|mummy)|"
        r"my\s+(?:name|email|phone|number|city|college|degree|laptop|friend|brother|sister|father|mother)|"
        r"correction|actually|nahi\s+(?:bhai|bhaee|bro|sir)?\s*(?:ye|yeh)\s+hai)\b",
        re.IGNORECASE,
    )

    _EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", re.IGNORECASE)
    _STRICT_EMAIL_RE = re.compile(
        r"^[A-Za-z0-9_%+\-](?:[A-Za-z0-9._%+\-]*[A-Za-z0-9_%+\-])?@"
        r"[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?"
        r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,}$"
    )
    _PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-().]{8,16}\d)(?!\d)")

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
        self._json_mode_supported = True

        try:
            self.ltm_client = openai.OpenAI(
                api_key=LTM_EXTRACTION_API_KEY,
                base_url=LTM_EXTRACTION_ENDPOINT,
            ) if LTM_EXTRACTION_API_KEY else None
        except Exception as e:
            logger.error(f"Failed to initialize memory extraction client: {e}")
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

    @classmethod
    def _has_contact_value(cls, text: str) -> bool:
        raw = text or ""
        if cls._EMAIL_RE.search(raw):
            return True
        for m in cls._PHONE_RE.finditer(raw):
            if sum(1 for c in m.group(0) if c.isdigit()) >= 10:
                return True
        return False

    @classmethod
    def _is_trivial_message(cls, message: str) -> bool:
        if not message or not message.strip():
            return True
        low = message.lower().strip()
        cleaned = cls._LEADING_FILLERS.sub("", low).strip()
        if not cleaned:
            return True
        if cls._TRIVIAL_ACK_RE.match(cleaned):
            return True
        return False

    @classmethod
    def _is_valid_memory_text(cls, text: str) -> bool:
        clean = str(text or "").strip()
        if len(clean) < 6:
            return False
        if not any(c.isascii() and c.isalnum() for c in clean):
            return False
        if cls._TEMPORARY_ONE_OFF_PATTERN.search(clean):
            return False
        for token in re.findall(r"\S+@\S+", clean):
            candidate = token.strip(".,;:!?\"'()[]<>")
            if not cls._STRICT_EMAIL_RE.match(candidate):
                logger.debug(f"Rejecting memory with malformed email token: '{candidate}'")
                return False
            local_part, domain_part = candidate.split("@", 1)
            if ".." in local_part or domain_part.lower().startswith(("therate", "attherate")):
                logger.debug(f"Rejecting memory with STT email artifact: '{candidate}'")
                return False
        return True

    def _decide_extraction_mode(self, message: str, intent_type: str = "") -> str:
        if self._is_trivial_message(message):
            return "skip"

        low = message.lower().strip()
        cleaned = self._LEADING_FILLERS.sub("", low).strip()
        intent = str(intent_type or "").strip().lower()

        if self._EXPLICIT_REMEMBER_PATTERN.search(cleaned):
            return "force"

        if intent == "reflex":
            return "skip"

        if intent == "query":
            return "skip"

        if intent in ("statement", "mixed"):
            return "async"

        if intent == "action":
            if self._DURABLE_CUE_PATTERN.search(cleaned) or self._has_contact_value(cleaned):
                return "async"
            return "skip"

        is_question = (
            bool(cleaned.endswith("?"))
            or bool(self._QUESTION_STARTERS.search(cleaned))
            or bool(self._INLINE_QUESTION_PATTERN.search(cleaned))
        )
        if is_question:
            if self._has_contact_value(cleaned) and self._DURABLE_CUE_PATTERN.search(cleaned):
                return "async"
            return "skip"

        return "async"

    def trigger_extraction(self, message: str, intent_type: str = "mixed", defer_verify: bool = True) -> str:
        if not message or not message.strip():
            return "skip"

        mode = self._decide_extraction_mode(message, intent_type=intent_type)
        logger.info(
            f"[MEM_TELEMETRY] extract={mode} | intent={intent_type or 'auto'} | msg='{message[:80]}'"
        )

        if mode == "skip":
            return "skip"

        if mode == "force":
            if defer_verify:
                self._start_deferred_extract(message)
            else:
                self._sync_extract_and_verify(message, set_ephemeral_flag=True)
            return "force"

        self._async_extract_and_reconcile(message)
        return "async"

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

    def _call_extraction_llm(self, system_prompt: str, user_prompt: str, max_tokens: int = 900) -> dict:
        if not self.ltm_client:
            raise RuntimeError("no_ltm_client")

        last_err = None
        for attempt in range(3):
            use_json_mode = self._json_mode_supported
            try:
                req_kwargs = {
                    "model": LTM_EXTRACTION_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": max(max_tokens, 1400),
                }
                ep_low = str(LTM_EXTRACTION_ENDPOINT or "").lower()
                mod_low = str(LTM_EXTRACTION_MODEL or "").lower()
                if "api.groq.com" in ep_low:
                    if "gpt-oss" in mod_low:
                        req_kwargs["extra_body"] = {"reasoning_effort": "low"}
                    elif "qwen" in mod_low:
                        req_kwargs["extra_body"] = {"reasoning_effort": "none"}
                if use_json_mode:
                    req_kwargs["response_format"] = {"type": "json_object"}
                response = self.ltm_client.chat.completions.create(**req_kwargs)
                msg_obj = response.choices[0].message
                raw_text = (getattr(msg_obj, "content", None) or "").strip()
                if not raw_text:
                    raw_text = (
                        getattr(msg_obj, "reasoning_content", None)
                        or getattr(msg_obj, "reasoning", None)
                        or ""
                    ).strip()
                logger.info(f"Memory LLM output (first 600 chars): {raw_text[:600]}")
                try:
                    return self._safe_parse_extraction_json(raw_text)
                except Exception:
                    logger.error(f"Memory LLM unparseable raw output: {raw_text[:1600]}")
                    raise
            except Exception as e:
                last_err = e
                err_low = str(e).lower()
                if use_json_mode and (
                    "failed to generate json" in err_low
                    or "failed to validate json" in err_low
                    or "json_validate_failed" in err_low
                    or "response_format" in err_low
                ):
                    self._json_mode_supported = False
                    logger.info("Memory extraction provider rejected response_format; switching permanently to repair mode.")
                    continue
                logger.error(f"Memory extraction LLM error (attempt {attempt + 1}/3): {e}")
                if attempt < 2:
                    sleep_s = 2.0 if "429" in err_low or "rate limit" in err_low else 1.0
                    time.sleep(sleep_s)

        raise RuntimeError(f"api_error: {str(last_err)[:200]}")

    def _get_recent_context_excluding_latest(self, latest_message: str, max_items: int = 4) -> str:
        with self._lock:
            hist = list(self.master_history[-(max_items + 2):])
        if hist:
            last = hist[-1]
            if (
                str(last.get("role", "")).upper() == "USER"
                and str(last.get("message", "")).strip() == latest_message.strip()
            ):
                hist = hist[:-1]
        trimmed = hist[-max_items:]
        if not trimmed:
            return "No recent history."
        lines = []
        for msg in trimmed:
            role = str(msg.get("role", "")).strip()
            text = str(msg.get("message", "")).strip()[:300]
            if text:
                lines.append(f"{role}: {text}")
        return "\n".join(lines) if lines else "No recent history."

    def _extract_stage_a(self, message: str, recent_history: str) -> list:
        prompt = f"""Extract durable personal facts and preferences about the user from the latest message (using recent conversation context to resolve short replies or corrections).

RULES:
1. Output strictly valid JSON: {{"memories": [...]}}. Return {{"memories": []}} if there are no durable facts or preferences (e.g. pure commands, questions, greetings, temporary one-off moods like "sirf abhi ke liye" / "just this once").
2. Each memory MUST be a single, self-contained, clear English sentence.
   - Good: "User's name is Kaif Ansari."
   - Good: "User lives in Muzaffarnagar."
   - Good: "User's friend Sahil has phone number 9876543210."
   - Good: "User prefers dark mode for UI."
   - Good: "User wants zero inline comments in code."
   - Good: "User's favorite code editor is VS Code."
3. If the message has multiple facts or preferences, emit one item per atomic fact/preference. Do NOT combine unrelated facts into one sentence.
4. Normalize obvious voice-STT phonetic spellings of well-known cities or tools (e.g., "muzaphpharangar" -> "Muzaffarnagar", "VSCode" -> "VS Code") and clean phone spacing. Skip clearly broken STT emails (e.g. leading dot or "@therate").
5. Never treat casual addressing ("bhai", "bro") as a family/friend relation, and never store Jarvis as a person.
6. Field definitions:
   - "kind": "fact" (identity, location, contacts, family, friends, devices, projects, education, work) OR "preference" (UI theme, coding style, reply tone/length, language, routines, favorite tools).
   - "tier": "core" (name, city, profession/degree, primary device, universal style rules like theme/code comments/reply length/favorite editor) OR "contextual" (specific friends/contacts, secondary emails, situational habits).
   - "entities": short array of proper nouns involved, always including "User" when relevant (e.g. ["User", "Sahil"]).
   - "confidence": float between 0.0 and 1.0.

[Recent Context]:
{recent_history}

[Latest User Message]:
"{message}"

Return ONLY JSON:
{{"memories": [{{"text": "...", "kind": "fact|preference", "tier": "core|contextual", "entities": ["User"], "confidence": 0.95}}]}}"""

        data = self._call_extraction_llm(
            system_prompt="You are a concise, accurate memory extractor. Output strictly valid JSON only.",
            user_prompt=prompt,
            max_tokens=900,
        )
        raw_items = data.get("memories")
        if not isinstance(raw_items, list):
            return []

        valid_items = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            try:
                conf = float(item.get("confidence", 0.0))
            except (ValueError, TypeError):
                conf = 0.0
            if conf < 0.65:
                continue
            if not self._is_valid_memory_text(text):
                continue
            kind = str(item.get("kind") or "fact").strip().lower()
            if kind not in ("fact", "preference"):
                kind = "fact"
            tier = str(item.get("tier") or "contextual").strip().lower()
            if tier not in ("core", "contextual"):
                tier = "contextual"
            entities = item.get("entities")
            if not isinstance(entities, list) or not entities:
                entities = ["User"]
            valid_items.append({
                "text": text,
                "kind": kind,
                "tier": tier,
                "entities": [str(e).strip() for e in entities if str(e).strip()],
                "confidence": conf,
            })
        return valid_items

    def _reconcile_stage_b(self, candidate: dict, existing_candidates: list, message: str, recent_history: str) -> dict:
        numbered_lines = []
        for idx, ex in enumerate(existing_candidates, 1):
            numbered_lines.append(f"#{idx}: [{ex['kind']}/{ex['tier']}] {ex['text']}")
        existing_block = "\n".join(numbered_lines)

        prompt = f"""Decide how a NEW memory relates to the EXISTING memories listed below.

RULES:
- "NOOP": The new memory says the exact same thing as one of the existing memories (set target_index to that #).
- "REPLACE": The new memory explicitly updates, corrects, or contradicts ONE specific existing memory (set target_index to that exact #). Example: switching dark mode to light mode, changing city, or correcting a specific wrong email/number. NEVER replace an unrelated memory or a primary email when only a secondary email is being corrected.
- "ADD": The new memory is a distinct additional fact or preference (e.g. a second email address, a different friend, or a different coding rule). Set target_index to 0.
- Optional "merged_text": If REPLACE, write the clean updated English sentence (or leave empty to use the new memory text verbatim).

[Existing Memories]:
{existing_block}

[Recent Context]:
{recent_history}

[User's Latest Message]:
"{message}"

[New Memory]:
[{candidate['kind']}/{candidate['tier']}] {candidate['text']}

Return ONLY JSON:
{{"action": "ADD|NOOP|REPLACE", "target_index": 0, "merged_text": ""}}"""

        data = self._call_extraction_llm(
            system_prompt="You are a strict memory reconciler. Output strictly valid JSON only.",
            user_prompt=prompt,
            max_tokens=200,
        )
        action = str(data.get("action") or "ADD").strip().upper()
        if action not in ("ADD", "NOOP", "REPLACE"):
            action = "ADD"
        try:
            target_idx = int(data.get("target_index", 0))
        except (ValueError, TypeError):
            target_idx = 0
        merged_text = str(data.get("merged_text") or "").strip()
        return {
            "action": action,
            "target_index": target_idx,
            "merged_text": merged_text,
        }

    def _extract_and_reconcile(self, message: str, is_force: bool = False) -> dict:
        if not self.ltm_client:
            return {
                "saved": 0,
                "added": 0,
                "reinforced": 0,
                "replaced": 0,
                "skipped": True,
                "reason": "no_ltm_client",
            }

        if self._TEMPORARY_ONE_OFF_PATTERN.search(message or ""):
            return {
                "saved": 0,
                "added": 0,
                "reinforced": 0,
                "replaced": 0,
                "skipped": True,
                "reason": "temporary_one_off",
            }

        result = {
            "saved": 0,
            "added": 0,
            "reinforced": 0,
            "replaced": 0,
            "skipped": False,
            "reason": "",
        }

        with self._extract_lock:
            recent_history = self._get_recent_context_excluding_latest(message, max_items=4)
            try:
                extracted = self._extract_stage_a(message, recent_history)
            except Exception as e:
                result["reason"] = str(e)
                if is_force:
                    raise
                return result

            if not extracted:
                result["skipped"] = True
                result["reason"] = "no_durable_memories"
                return result

            from core.brain.Memory.MemoryStore import memory_store

            for cand in extracted:
                try:
                    existing_cands, cand_emb = memory_store.find_reconcile_candidates(
                        text=cand["text"],
                        kind=cand["kind"],
                        entities=cand["entities"],
                        max_candidates=3,
                    )

                    if not existing_cands:
                        memory_store.add_memory(
                            text=cand["text"],
                            kind=cand["kind"],
                            tier=cand["tier"],
                            entities=cand["entities"],
                            confidence=cand["confidence"],
                            source_message=message,
                            embedding=cand_emb,
                        )
                        result["added"] += 1
                        result["saved"] += 1
                        continue

                    try:
                        decision = self._reconcile_stage_b(cand, existing_cands, message, recent_history)
                    except Exception as rec_err:
                        logger.warning(f"Stage B reconcile fallback ({rec_err}): applying safe local decision.")
                        if existing_cands[0]["similarity"] >= 0.92:
                            decision = {"action": "NOOP", "target_index": 1, "merged_text": ""}
                        else:
                            decision = {"action": "ADD", "target_index": 0, "merged_text": ""}

                    act = decision["action"]
                    t_idx = decision["target_index"]
                    merged = decision["merged_text"]

                    if act == "NOOP":
                        pick = existing_cands[t_idx - 1] if 1 <= t_idx <= len(existing_cands) else existing_cands[0]
                        memory_store.reinforce_memory(
                            mem_id=pick["id"],
                            confidence=cand["confidence"],
                            tier=cand["tier"],
                            entities=cand["entities"],
                            source_message=message,
                        )
                        result["reinforced"] += 1
                        result["saved"] += 1
                    elif act == "REPLACE" and 1 <= t_idx <= len(existing_cands):
                        pick = existing_cands[t_idx - 1]
                        final_text = merged if (merged and self._is_valid_memory_text(merged)) else cand["text"]
                        use_emb = None if final_text != cand["text"] else cand_emb
                        memory_store.replace_memory(
                            target_id=pick["id"],
                            text=final_text,
                            kind=cand["kind"],
                            tier=cand["tier"],
                            entities=cand["entities"],
                            confidence=cand["confidence"],
                            source_message=message,
                            embedding=use_emb,
                        )
                        result["replaced"] += 1
                        result["saved"] += 1
                    else:
                        memory_store.add_memory(
                            text=cand["text"],
                            kind=cand["kind"],
                            tier=cand["tier"],
                            entities=cand["entities"],
                            confidence=cand["confidence"],
                            source_message=message,
                            embedding=cand_emb,
                        )
                        result["added"] += 1
                        result["saved"] += 1
                except Exception as item_err:
                    logger.error(f"Memory reconcile save error for '{cand.get('text', '')[:60]}': {item_err}")

            logger.info(
                f"Unified Memory Write | extracted={len(extracted)} | "
                f"added={result['added']} | reinforced={result['reinforced']} | replaced={result['replaced']}"
            )
            return result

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
                val = self._probe_wifi_ssid_sync() if key == "ssid" else self._probe_local_ip_sync()
                now = time.time()
                with self._lock:
                    self._net_info_cache[key] = val
                    self._net_info_expiry[key] = now + 120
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
            beh_total = 0
            beh_global = 0
            beh_ctx = 0
            top_sim = 0.0

            if not is_proactive_reveal:
                try:
                    from core.brain.Memory.MemoryStore import memory_store
                    det = memory_store.get_fast_context_details(
                        query_text=current_command,
                        english_query=english_query,
                    )
                    if det["facts_block"]:
                        blocks.append(det["facts_block"])
                    if det["prefs_block"]:
                        blocks.append(det["prefs_block"])
                    ltm_count = det["ltm_count"]
                    beh_total = det["beh_total"]
                    beh_global = det["beh_global"]
                    beh_ctx = det["beh_ctx"]
                    top_sim = det["top_sim"]
                except Exception as e:
                    logger.error(f"Unified memory inject error (fast): {e}")

            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            logger.info(
                f"[MEM_TELEMETRY] mode=fast | ltm_injected={ltm_count} | "
                f"beh_injected={beh_total} (global={beh_global}, ctx={beh_ctx}, top_sim={top_sim:.2f}) | "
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

        facts_block = ""
        prefs_block = ""
        ltm_count = 0
        beh_total = 0
        beh_global = 0
        beh_ctx = 0
        top_sim = 0.0
        dom_list = active_domains or ([domain] if domain else ["general_none"])

        try:
            from core.brain.Memory.MemoryStore import memory_store
            det = memory_store.get_agentic_context_details(
                query_text=current_command,
                english_query=english_query,
                domains=dom_list,
            )
            facts_block = det["facts_block"]
            prefs_block = det["prefs_block"]
            ltm_count = det["ltm_count"]
            beh_total = det["beh_total"]
            beh_global = det["beh_global"]
            beh_ctx = det["beh_ctx"]
            top_sim = det["top_sim"]
        except Exception as e:
            logger.error(f"Unified memory inject error ({mode}): {e}")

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
        if prefs_block:
            blocks.append(prefs_block)
        if facts_block:
            blocks.append(facts_block)

        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        logger.info(
            f"[MEM_TELEMETRY] mode=agentic | domains={dom_list} | "
            f"ltm_injected={ltm_count} | beh_injected={beh_total} "
            f"(global={beh_global}, ctx={beh_ctx}, top_sim={top_sim:.2f}) | "
            f"latency_ms={elapsed_ms:.2f}"
        )
        return "\n\n".join(blocks)

    def get_static_ephemeral_context(self, current_command: str = "") -> str:
        with self._lock:
            self._prune_expired_ephemeral()
            self.sync_connected_devices()
            english_query = self.ephemeral.get("current_english_query", "")
            active_domains = list(self.ephemeral.get("active_domains") or [])

        sys_info = self._gather_system_info()
        facts_block = ""
        prefs_block = ""
        try:
            from core.brain.Memory.MemoryStore import memory_store
            det = memory_store.get_agentic_context_details(
                query_text=current_command,
                english_query=english_query,
                domains=active_domains,
            )
            facts_block = det["facts_block"]
            prefs_block = det["prefs_block"]
        except Exception as e:
            logger.error(f"Unified memory inject error (static): {e}")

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
        if prefs_block:
            blocks.append(prefs_block)
        if facts_block:
            blocks.append(facts_block)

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
            pending_summary = pending_data.get("proactive_question") if isinstance(pending_data, dict) else None
            confirm_str = pending_summary or "Active — awaiting user reply"
        else:
            confirm_str = "None"

        now = datetime.now()
        time_str = now.strftime("%A, %d %B %Y | %I:%M %p")

        facts_block = ""
        try:
            from core.brain.Memory.MemoryStore import memory_store
            det = memory_store.get_fast_context_details(
                query_text=current_command,
                english_query=english_query,
            )
            facts_block = det["facts_block"]
        except Exception as e:
            logger.error(f"Unified memory inject error (dynamic): {e}")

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
        if facts_block:
            blocks.append(facts_block)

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
                res = self._extract_and_reconcile(message, is_force=True)
                if res.get("saved", 0) > 0 or res.get("skipped"):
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

    def _async_extract_and_reconcile(self, message: str):
        def _worker():
            try:
                res = self._extract_and_reconcile(message, is_force=False)
                if res and str(res.get("reason", "")).startswith("api_error"):
                    self._queue_for_retry(message, res.get("reason"))
            except Exception as e:
                logger.error(f"Async memory extraction worker failed: {e}")
                self._queue_for_retry(message, f"async_error: {str(e)[:150]}")

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as e:
            logger.error(f"Memory worker start error: {e}")
            self._queue_for_retry(message, f"thread_error: {str(e)[:150]}")

    def _sync_extract_and_verify(self, message: str, set_ephemeral_flag: bool = True) -> bool:
        is_explicit_rem = bool(self._EXPLICIT_REMEMBER_PATTERN.search(message or ""))
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(self._extract_and_reconcile, message, True)

        try:
            res = future.result(timeout=10.0)
        except concurrent.futures.TimeoutError:
            logger.warning(f"Force memory extraction timeout after 10s: '{message[:80]}'")
            if set_ephemeral_flag and is_explicit_rem:
                self.ephemeral["extraction_failed"] = message
            self._queue_for_retry(message, "force_timeout")
            future.add_done_callback(lambda f: self._on_late_extraction(f, message))
            return False
        except Exception as e:
            logger.error(f"Force memory extraction raised: {e}")
            if set_ephemeral_flag and is_explicit_rem:
                self.ephemeral["extraction_failed"] = message
            self._queue_for_retry(message, f"force_raised: {str(e)[:150]}")
            return False
        finally:
            executor.shutdown(wait=False)

        if res and (res.get("saved", 0) > 0 or res.get("reason") == "temporary_one_off"):
            if set_ephemeral_flag:
                self.ephemeral.pop("extraction_failed", None)
            return True

        if res and res.get("reason") == "no_durable_memories":
            logger.info(f"Force extraction found no durable memory in message: '{message[:80]}'")
            return True

        if set_ephemeral_flag and is_explicit_rem:
            self.ephemeral["extraction_failed"] = message
        self._queue_for_retry(message, f"force_empty: {(res or {}).get('reason', '')}")
        return False

    def _start_deferred_extract(self, message: str):
        state = {
            "event": threading.Event(),
            "message": message,
            "failed": False,
            "explicit_remember": bool(self._EXPLICIT_REMEMBER_PATTERN.search(message or "")),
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
                logger.error(f"Deferred memory extraction worker failed: {e}")
                state["failed"] = True
            finally:
                state["event"].set()

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception as e:
            logger.error(f"Failed to start deferred memory extraction thread: {e}")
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
            res = future.result(timeout=30)
            if res and res.get("saved", 0) > 0:
                logger.info(f"Late memory extraction succeeded for: '{message[:80]}'")
                if self.ephemeral.get("extraction_failed") == message:
                    self.ephemeral.pop("extraction_failed", None)
                self._remove_from_retry_queue(message)
        except Exception as e:
            logger.warning(f"Late memory extraction failed: {e}")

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

    def add_message(
        self,
        role,
        message,
        metadata=None,
        defer_force_verify: bool = False,
        auto_extract: bool = True,
    ):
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

            if role == "USER":
                self._track_session_state(message)
                if auto_extract:
                    self.trigger_extraction(
                        message,
                        intent_type="",
                        defer_verify=defer_force_verify,
                    )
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
