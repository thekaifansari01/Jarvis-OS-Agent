import json
import os
import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np

from core.logger.logger import logger

VALID_BEHAVIORAL_DOMAINS = {"coding", "scheduling", "communication", "ui_design", "lifestyle"}
VALID_BEHAVIORAL_SCOPES = {"global", "contextual"}

GLOBAL_TOPICS = {
    "communication_style",
    "reply_length",
    "response_language",
    "code_comments",
    "ui_theme",
    "tone_style",
}

COMPATIBLE_DOMAIN_PAIRS = {
    frozenset({"coding", "ui_design"}),
    frozenset({"ui_design", "screen_canvas"}),
    frozenset({"coding", "system_mobile"}),
    frozenset({"scheduling", "lifestyle"}),
    frozenset({"communication", "scheduling"}),
}

EXPLICIT_PERMANENT_REGEX = re.compile(
    r"\b(hamesha|always|never|kabhi\s*nahi|kabhi\s*mat|yaad\s*rakhna|remember\s*that|"
    r"from\s*now\s*on|aage\s*se|roz|rozana|daily|every\s*day|every\s*morning|"
    r"every\s*night|aadat|routine|usually|aksar|meri\s*aadat|strictly|by\s*default)\b",
    re.IGNORECASE,
)

OPPOSITION_GROUPS = [
    ({"dark", "black", "amoled", "obsidian"}, {"light", "white", "bright"}),
    ({"short", "concise", "brief", "compact", "minimal", "crisp"}, {"long", "detailed", "verbose", "elaborate", "comprehensive"}),
    ({"morning", "subah", "early", "dawn"}, {"night", "raat", "late", "midnight", "evening", "shaam"}),
    ({"formal", "professional", "polite"}, {"casual", "informal", "friendly", "chill", "frank"}),
    ({"modular", "split", "multi-file", "separate"}, {"monolithic", "single-file", "one-file", "inline"}),
    ({"vanilla", "zero-dependency", "lightweight"}, {"react", "next", "nextjs", "angular", "heavy"}),
]

NEGATION_TOKENS = {
    "no", "not", "never", "without", "avoid", "dislike", "hate", "zero",
    "dont", "don't", "mat", "nahi", "na", "skip", "omit", "remove", "disable", "free",
}

AFFIRMATIVE_TOKENS = {
    "always", "prefer", "like", "love", "include", "add", "use",
    "with", "keep", "enable", "hamesha", "pasand", "chahiye", "want", "rakhna",
}

STOPWORDS = {
    "user", "prefers", "likes", "wants", "always", "never", "when", "while",
    "the", "and", "for", "with", "without", "that", "this", "from", "into",
    "should", "must", "applicable", "requests", "asking", "tasks", "general",
    "strictly", "only", "very", "more", "most", "some", "any", "all", "are",
    "was", "were", "have", "has", "can", "will", "would", "could", "about",
    "mera", "meri", "mere", "mujhe", "mujhko", "hai", "hain", "karo", "kro",
    "kardo", "banao", "bnao", "batao", "bhai", "bro", "sir", "jarvis", "mein",
    "liye", "kya", "nahi", "mat", "aur", "par", "ek", "ko", "ka", "ki", "ke",
    "please", "help", "give", "make", "create", "build", "write", "check",
}

_GLOBAL_TEXT_SIGNALS = (
    "short", "concise", "brief", "crisp", "detailed", "verbose", "tone",
    "hinglish", "english", "language", "reply", "replies", "response",
    "comment", "comments", "inline comment", "docstring",
    "dark mode", "light mode", "glassmorphism", "minimal",
)


def _to_unit_vector(vec) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        return arr / norm
    return arr


def _cosine_sim(vec_a, vec_b) -> float:
    a = _to_unit_vector(vec_a)
    b = _to_unit_vector(vec_b)
    return float(np.dot(a, b))


def _extract_lexical_tokens(text: str) -> set:
    tokens = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
    out = set()
    for t in tokens:
        if len(t) < 3 or t in STOPWORDS:
            continue
        out.add(t)
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            out.add(t[:-1])
    return out


class BehavioralPatternEngine:
    def __init__(self, memory_dir="Data/jarvis_memory", embed_fn=None):
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.patterns_file = self.memory_dir / "behavioral_patterns.jsonl"
        self._lock = threading.RLock()
        self._embed_fn = embed_fn

        self.dedupe_threshold = 0.80
        self.conflict_sim_threshold = 0.68
        self.similarity_threshold = 0.54
        self.min_confidence_gate = 0.65
        self.direct_active_confidence = 0.78
        self.top_k = 4
        self.max_global_directives = 6
        self.recency_decay_days = 180
        self.candidate_ttl_days = 60

        self._last_cache_key = None
        self._last_ephemeral_block = ""
        self._global_block_cache = None
        self._query_embed_cache = OrderedDict()
        self._query_embed_cache_max = 64

        self.patterns = self._load_patterns()
        self._prune_stale_candidates()

        logger.info(
            f"BehavioralPatternEngine ready | patterns_loaded={len(self.patterns)} "
            f"| active={sum(1 for p in self.patterns if p.get('active', True))} "
            f"| global={sum(1 for p in self.patterns if p.get('active', True) and p.get('scope') == 'global')}"
        )

    def _call_embed(self, texts, is_query=False):
        if self._embed_fn is not None:
            return self._embed_fn(texts, is_query=is_query)
        from core.brain.Memory.LifetimeMemory import ltm_engine
        return ltm_engine.embed(texts, is_query=is_query)

    def _get_cached_query_embedding(self, search_text: str):
        key = search_text.strip().lower()
        with self._lock:
            cached = self._query_embed_cache.get(key)
            if cached is not None:
                self._query_embed_cache.move_to_end(key)
                return cached

        raw = self._call_embed(search_text, is_query=True)
        if raw is None:
            return None
        vec = _to_unit_vector(raw)

        with self._lock:
            self._query_embed_cache[key] = vec
            if len(self._query_embed_cache) > self._query_embed_cache_max:
                self._query_embed_cache.popitem(last=False)
        return vec

    @staticmethod
    def _normalize_topic(topic: str, meaning: str = "", domain: str = "") -> str:
        clean = re.sub(r"[^a-z0-9_]+", "_", (topic or "").strip().lower()).strip("_")
        if clean and len(clean) >= 3:
            return clean
        low = (meaning or "").lower()
        if any(w in low for w in ("dark mode", "light mode", "theme", "glassmorphism", "color", "palette")):
            return "ui_theme"
        if any(w in low for w in ("comment", "comments", "docstring")):
            return "code_comments"
        if any(w in low for w in ("short", "concise", "brief", "detailed", "length", "reply", "tone")):
            return "communication_style"
        if any(w in low for w in ("hinglish", "english", "hindi", "language")):
            return "response_language"
        if any(w in low for w in ("morning", "night", "subah", "raat", "schedule", "slot", "wake", "sleep")):
            return f"{domain or 'general'}_timing"
        return ""

    @staticmethod
    def _infer_scope(scope: str, domain: str, topic: str, meaning: str, raw_statement: str) -> str:
        clean_scope = str(scope or "").strip().lower()
        if clean_scope in VALID_BEHAVIORAL_SCOPES:
            return clean_scope
        if topic in GLOBAL_TOPICS:
            return "global"
        low = f"{meaning or ''} {raw_statement or ''}".lower()
        if domain == "communication" and any(w in low for w in ("tone", "short", "concise", "brief", "detailed", "hinglish", "english", "reply", "formal", "casual")):
            return "global"
        if any(sig in low for sig in _GLOBAL_TEXT_SIGNALS):
            return "global"
        return "contextual"

    @staticmethod
    def _build_embed_text(pattern_entry: dict) -> str:
        meaning = (pattern_entry.get("meaning") or "").strip().rstrip(".")
        triggers = (pattern_entry.get("trigger_contexts") or "").strip().rstrip(".")
        topic = (pattern_entry.get("topic") or "").replace("_", " ").strip()
        raw = (pattern_entry.get("raw_statement") or "").strip().rstrip(".")

        parts = []
        if meaning:
            parts.append(meaning)
        if triggers:
            parts.append(f"Applies to: {triggers}")
        if topic:
            parts.append(f"Topic: {topic}")
        if raw and raw.lower() != meaning.lower():
            parts.append(f"Quote: {raw}")
        return ". ".join(parts)

    @staticmethod
    def _build_lexical_tokens(pattern_entry: dict) -> set:
        blob = " ".join([
            str(pattern_entry.get("meaning") or ""),
            str(pattern_entry.get("trigger_contexts") or ""),
            str(pattern_entry.get("topic") or "").replace("_", " "),
            str(pattern_entry.get("raw_statement") or ""),
            str(pattern_entry.get("domain") or "").replace("_", " "),
        ])
        return _extract_lexical_tokens(blob)

    @staticmethod
    def _infer_domain_from_text(text: str) -> str:
        low = (text or "").lower()
        if any(w in low for w in ("schedule", "timetable", "study", "morning", "night", "8 pm", "hour", "slot", "routine", "wake", "sleep")):
            return "scheduling"
        if any(w in low for w in ("dark mode", "light mode", "glassmorphism", "ui", "css", "dashboard", "theme", "frontend", "layout", "design")):
            return "ui_design"
        if any(w in low for w in ("code", "coding", "python", "script", "comment", "modular", "ide", "react", "vanilla", "javascript", "programming")):
            return "coding"
        if any(w in low for w in ("email", "mail", "whatsapp", "telegram", "message", "tone", "formal", "reply", "short", "concise", "hinglish")):
            return "communication"
        return "lifestyle"

    @staticmethod
    def _extract_content_tokens(text: str) -> set:
        tokens = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
        return {
            t for t in tokens
            if len(t) >= 3 and t not in STOPWORDS and t not in NEGATION_TOKENS and t not in AFFIRMATIVE_TOKENS
        }

    @classmethod
    def _is_contradictory(cls, old_entry: dict, new_entry: dict) -> bool:
        old_text = f"{old_entry.get('meaning', '')} {old_entry.get('raw_statement', '')}".lower()
        new_text = f"{new_entry.get('meaning', '')} {new_entry.get('raw_statement', '')}".lower()

        old_words = set(re.findall(r"[a-z0-9'-]+", old_text))
        new_words = set(re.findall(r"[a-z0-9'-]+", new_text))

        for side_a, side_b in OPPOSITION_GROUPS:
            if (old_words & side_a and new_words & side_b) or (old_words & side_b and new_words & side_a):
                return True

        old_type = str(old_entry.get("type", "preference")).lower()
        new_type = str(new_entry.get("type", "preference")).lower()
        old_neg = bool(old_words & NEGATION_TOKENS) or old_type == "dislike"
        new_neg = bool(new_words & NEGATION_TOKENS) or new_type == "dislike"

        if old_neg != new_neg:
            old_content = cls._extract_content_tokens(old_entry.get("meaning", ""))
            new_content = cls._extract_content_tokens(new_entry.get("meaning", ""))
            if old_content and new_content and (old_content & new_content):
                return True

        old_topic = old_entry.get("topic", "")
        new_topic = new_entry.get("topic", "")
        if old_topic and new_topic and old_topic == new_topic and old_neg != new_neg:
            return True

        return False

    def _invalidate_cache(self):
        with self._lock:
            self._last_cache_key = None
            self._last_ephemeral_block = ""
            self._global_block_cache = None

    def _prune_stale_candidates(self):
        with self._lock:
            if not self.patterns:
                return
            now = datetime.now()
            kept = []
            removed = 0
            for p in self.patterns:
                if p.get("active", True):
                    kept.append(p)
                    continue
                try:
                    last_dt = datetime.fromisoformat(p.get("last_mentioned", ""))
                    if (now - last_dt).days > self.candidate_ttl_days:
                        removed += 1
                        continue
                except Exception:
                    pass
                kept.append(p)
            if removed > 0:
                self.patterns = kept
                self._invalidate_cache()
                self._save_patterns()
                logger.info(f"BehavioralPatternEngine pruned {removed} expired candidate patterns.")

    def _load_patterns(self):
        if not self.patterns_file.exists():
            return []
        loaded = []
        try:
            with open(self.patterns_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if isinstance(entry, dict) and entry.get("raw_statement"):
                            entry.pop("_embedding", None)
                            entry.pop("_lex_tokens", None)
                            if not entry.get("id"):
                                entry["id"] = f"bp_{uuid.uuid4().hex[:6]}"
                            if "domain" not in entry or entry["domain"] not in VALID_BEHAVIORAL_DOMAINS:
                                combined = f"{entry.get('meaning', '')} {entry.get('trigger_contexts', '')}"
                                entry["domain"] = self._infer_domain_from_text(combined)
                            entry["topic"] = self._normalize_topic(
                                entry.get("topic", ""),
                                entry.get("meaning", ""),
                                entry["domain"],
                            )
                            entry["scope"] = self._infer_scope(
                                entry.get("scope", ""),
                                entry["domain"],
                                entry["topic"],
                                entry.get("meaning", ""),
                                entry.get("raw_statement", ""),
                            )
                            if "active" not in entry:
                                count = int(entry.get("evidence_count", 1))
                                conf = float(entry.get("confidence", 0.7))
                                raw_s = entry.get("raw_statement", "")
                                is_perm = bool(EXPLICIT_PERMANENT_REGEX.search(raw_s))
                                entry["active"] = bool(count >= 2 or is_perm or conf >= self.direct_active_confidence)
                            entry["_lex_tokens"] = self._build_lexical_tokens(entry)
                            loaded.append(entry)
                    except json.JSONDecodeError:
                        continue
        except Exception as e:
            logger.error(f"BehavioralPatternEngine load error: {e}")
            return []
        if loaded:
            self._refresh_embeddings(loaded)
        return loaded

    def _refresh_embeddings(self, patterns_list):
        if not patterns_list:
            return
        try:
            texts = [self._build_embed_text(p) for p in patterns_list]
            embs = self._call_embed(texts, is_query=False)
            if embs and len(embs) == len(patterns_list):
                for p, emb in zip(patterns_list, embs):
                    p["_embedding"] = _to_unit_vector(emb)
        except Exception as e:
            logger.error(f"BehavioralPatternEngine embed refresh error: {e}")

    def _save_patterns(self):
        with self._lock:
            try:
                tmp_path = self.patterns_file.with_suffix(".jsonl.tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    for p in self.patterns:
                        clean = {k: v for k, v in p.items() if not k.startswith("_")}
                        f.write(json.dumps(clean, ensure_ascii=False) + "\n")
                os.replace(tmp_path, self.patterns_file)
            except Exception as e:
                logger.error(f"BehavioralPatternEngine save error: {e}")

    def get_active_patterns_summary(self, limit: int = 25) -> str:
        with self._lock:
            items = [p for p in self.patterns if p.get("active", True)]
            if not items:
                return "None"
            items.sort(
                key=lambda x: (
                    1 if x.get("scope") == "global" else 0,
                    int(x.get("evidence_count", 1)),
                    float(x.get("confidence", 0.0)),
                ),
                reverse=True,
            )
            lines = []
            for p in items[:limit]:
                lines.append(
                    f"{p.get('id', '')} | {p.get('scope', 'contextual')} | {p.get('domain', 'lifestyle')} | "
                    f"{p.get('topic', '')} | {p.get('meaning', '')}"
                )
            return "\n".join(lines)

    def _upsert_pattern(self, new_pattern: dict) -> dict:
        if not isinstance(new_pattern, dict):
            return {"status": "rejected", "id": "", "active": False, "reason": "invalid_payload"}

        raw = (new_pattern.get("raw_statement") or "").strip()
        meaning = (new_pattern.get("meaning") or "").strip()
        triggers = (new_pattern.get("trigger_contexts") or "").strip()
        try:
            conf = float(new_pattern.get("confidence", 0.0))
        except (ValueError, TypeError):
            conf = 0.0

        if not raw or len(raw.split()) < 2 or not meaning:
            return {"status": "rejected", "id": "", "active": False, "reason": "empty_or_short"}

        is_explicit_perm = bool(
            new_pattern.get("is_explicit_permanent", False)
            or EXPLICIT_PERMANENT_REGEX.search(raw)
        )

        if conf < self.min_confidence_gate:
            if not (is_explicit_perm and conf >= 0.55):
                logger.debug(
                    f"Behavioral pattern rejected by confidence gate ({conf:.2f} < {self.min_confidence_gate}): '{raw[:45]}'"
                )
                return {"status": "rejected", "id": "", "active": False, "reason": "low_confidence"}

        domain = str(new_pattern.get("domain") or "").strip().lower()
        if domain not in VALID_BEHAVIORAL_DOMAINS:
            domain = self._infer_domain_from_text(f"{meaning} {triggers} {raw}")

        topic = self._normalize_topic(new_pattern.get("topic", ""), meaning, domain)
        scope = self._infer_scope(new_pattern.get("scope", ""), domain, topic, meaning, raw)
        action_hint = str(new_pattern.get("action") or "").strip().upper()
        target_id = str(new_pattern.get("target_id") or "").strip()

        normalized_payload = {
            "type": str(new_pattern.get("type") or "preference").strip().lower(),
            "domain": domain,
            "topic": topic,
            "scope": scope,
            "raw_statement": raw,
            "meaning": meaning,
            "trigger_contexts": triggers,
            "confidence": conf,
        }

        embed_text = self._build_embed_text(normalized_payload)
        try:
            raw_emb = self._call_embed(embed_text, is_query=False)
        except Exception as e:
            logger.warning(f"BehavioralPatternEngine embed new pattern error: {e}")
            raw_emb = None

        new_emb = _to_unit_vector(raw_emb) if raw_emb is not None else None
        new_lex_tokens = self._build_lexical_tokens(normalized_payload)

        with self._lock:
            explicit_idx = -1
            if target_id:
                for idx, ex in enumerate(self.patterns):
                    if ex.get("id") == target_id:
                        explicit_idx = idx
                        break

            best_idx = -1
            best_sim = 0.0
            topic_match_idx = -1

            for idx, ex in enumerate(self.patterns):
                if topic and ex.get("topic") == topic and (
                    ex.get("domain") == domain
                    or frozenset({ex.get("domain", ""), domain}) in COMPATIBLE_DOMAIN_PAIRS
                    or topic in GLOBAL_TOPICS
                ):
                    topic_match_idx = idx

                ex_emb = ex.get("_embedding")
                if new_emb is None or ex_emb is None:
                    continue
                try:
                    sim = _cosine_sim(new_emb, ex_emb)
                except Exception:
                    continue
                if sim > best_sim:
                    best_sim = sim
                    best_idx = idx

            now_iso = datetime.now().isoformat()

            target_idx = -1
            if explicit_idx >= 0 and action_hint in ("REINFORCE", "SUPERSEDE"):
                target_idx = explicit_idx
            elif topic_match_idx >= 0:
                target_idx = topic_match_idx
            elif best_idx >= 0 and best_sim >= self.dedupe_threshold:
                target_idx = best_idx
            elif (
                best_idx >= 0
                and best_sim >= self.conflict_sim_threshold
                and self.patterns[best_idx].get("domain") == domain
                and self._is_contradictory(self.patterns[best_idx], normalized_payload)
            ):
                target_idx = best_idx

            if target_idx >= 0:
                ex = self.patterns[target_idx]
                should_supersede = (
                    action_hint == "SUPERSEDE"
                    or self._is_contradictory(ex, normalized_payload)
                )
                if should_supersede:
                    ex["type"] = normalized_payload["type"]
                    ex["domain"] = domain
                    ex["scope"] = scope
                    ex["topic"] = topic or ex.get("topic", "")
                    ex["raw_statement"] = raw
                    ex["meaning"] = meaning
                    if triggers:
                        ex["trigger_contexts"] = triggers
                    ex["confidence"] = round(max(conf, 0.86), 3)
                    ex["evidence_count"] = 1
                    ex["active"] = True
                    ex["first_mentioned"] = now_iso
                    ex["last_mentioned"] = now_iso
                    if new_emb is not None:
                        ex["_embedding"] = new_emb
                    ex["_lex_tokens"] = new_lex_tokens
                    status = "superseded"
                    logger.info(
                        f"Behavioral pattern SUPERSEDED [id={ex['id']} | scope={scope} | domain={domain} | topic={ex['topic']}]: '{meaning[:50]}'"
                    )
                else:
                    ex["evidence_count"] = int(ex.get("evidence_count", 1)) + 1
                    ex["last_mentioned"] = now_iso
                    old_conf = float(ex.get("confidence", 0.8))
                    ex["confidence"] = round(min(0.99, max(old_conf, conf) + 0.05), 3)
                    ex["active"] = True
                    ex["type"] = normalized_payload["type"] or ex.get("type", "preference")
                    ex["domain"] = domain
                    if scope == "global":
                        ex["scope"] = "global"
                    if topic:
                        ex["topic"] = topic
                    ex["raw_statement"] = raw
                    ex["meaning"] = meaning
                    if triggers:
                        ex["trigger_contexts"] = triggers
                    if new_emb is not None:
                        ex["_embedding"] = new_emb
                    ex["_lex_tokens"] = new_lex_tokens
                    status = "reinforced"
                    logger.info(
                        f"Behavioral pattern reinforced & ACTIVE [id={ex['id']}]: '{meaning[:50]}' "
                        f"(sim={best_sim:.2f}, count={ex['evidence_count']}, conf={ex['confidence']})"
                    )
                res = {"status": status, "id": ex["id"], "active": True, "reason": ""}
            else:
                is_active_immediately = bool(is_explicit_perm or conf >= self.direct_active_confidence)
                new_id = f"bp_{uuid.uuid4().hex[:6]}"
                entry = {
                    "id": new_id,
                    "type": normalized_payload["type"],
                    "scope": scope,
                    "domain": domain,
                    "topic": topic,
                    "raw_statement": raw,
                    "meaning": meaning,
                    "trigger_contexts": triggers,
                    "confidence": round(conf, 3),
                    "evidence_count": 1,
                    "active": is_active_immediately,
                    "first_mentioned": now_iso,
                    "last_mentioned": now_iso,
                    "_embedding": new_emb,
                    "_lex_tokens": new_lex_tokens,
                }
                self.patterns.append(entry)
                state_label = "ACTIVE" if is_active_immediately else "CANDIDATE"
                logger.info(
                    f"Behavioral pattern stored [{state_label} | id={new_id} | scope={scope} | domain={domain} | topic={topic}]: '{meaning[:50]}'"
                )
                res = {
                    "status": "active_new" if is_active_immediately else "candidate_new",
                    "id": new_id,
                    "active": is_active_immediately,
                    "reason": "",
                }

            self._invalidate_cache()
            self._save_patterns()
            return res

    def _get_active_global_patterns_locked(self, limit: int = None):
        max_n = limit or self.max_global_directives
        now = datetime.now()
        globals_scored = []
        for p in self.patterns:
            if not p.get("active", True):
                continue
            if p.get("scope") != "global":
                continue
            conf = float(p.get("confidence", 0.85))
            count = int(p.get("evidence_count", 1))
            decay = 1.0
            try:
                days_old = max(0, (now - datetime.fromisoformat(p.get("last_mentioned", ""))).days)
                decay = max(0.7, 1.0 - (days_old / self.recency_decay_days) * 0.3)
            except Exception:
                pass
            score = conf * min(1.5, 1.0 + (count - 1) * 0.12) * decay
            globals_scored.append((score, p))

        globals_scored.sort(key=lambda x: x[0], reverse=True)
        selected = []
        seen_topics = set()
        for _, p in globals_scored:
            topic = p.get("topic", "")
            if topic and topic in seen_topics:
                continue
            if topic:
                seen_topics.add(topic)
            selected.append(p)
            if len(selected) >= max_n:
                break
        return selected

    def get_global_directives_block(self) -> str:
        with self._lock:
            if self._global_block_cache is not None:
                return self._global_block_cache
            globals_list = self._get_active_global_patterns_locked()
            if not globals_list:
                self._global_block_cache = ""
                return ""
            lines = [
                "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]",
                "Apply the following verified user preferences SILENTLY when they fit the request:",
            ]
            for p in globals_list:
                p_dom = p.get("domain", "general").upper()
                meaning = p.get("meaning", "")
                lines.append(f"- [GLOBAL/{p_dom}] {meaning}")
            self._global_block_cache = "\n".join(lines)
            return self._global_block_cache

    @staticmethod
    def _normalize_domain_set(domain: str = "", domains=None) -> set:
        out = set()
        if isinstance(domains, (list, tuple, set)):
            for d in domains:
                clean = str(d or "").strip().lower()
                if clean and clean != "general_none":
                    out.add(clean)
        elif isinstance(domains, str):
            clean = domains.strip().lower()
            if clean and clean != "general_none":
                out.add(clean)
        clean_single = str(domain or "").strip().lower()
        if clean_single and clean_single != "general_none":
            out.add(clean_single)
        return out

    def get_relevant_patterns(
        self,
        query_text: str,
        mode: str = "agentic",
        english_query: str = "",
        domain: str = "",
        domains=None,
        top_k: int = None,
        use_embeddings: bool = True,
        exclude_ids=None,
    ):
        if not self.patterns:
            return []

        active_domains = self._normalize_domain_set(domain=domain, domains=domains)
        search_text = (english_query or query_text or "").strip()
        combined_query = f"{query_text or ''} {english_query or ''}".strip()
        if not combined_query:
            return []

        q_tokens = _extract_lexical_tokens(combined_query)
        query_emb = None
        if use_embeddings and search_text:
            try:
                query_emb = self._get_cached_query_embedding(search_text)
            except Exception as e:
                logger.warning(f"BehavioralPatternEngine query embed error: {e}")
                query_emb = None

        excluded = set(exclude_ids or ())
        now = datetime.now()
        scored = []
        limit_k = top_k or self.top_k

        with self._lock:
            for p in self.patterns:
                if not p.get("active", True):
                    continue
                if p.get("id") in excluded:
                    continue

                p_domain = p.get("domain", "")
                p_scope = p.get("scope", "contextual")
                is_exact_domain = bool(active_domains and p_domain in active_domains)
                is_compatible_domain = bool(
                    active_domains
                    and not is_exact_domain
                    and any(frozenset({ad, p_domain}) in COMPATIBLE_DOMAIN_PAIRS for ad in active_domains)
                )

                p_tokens = p.get("_lex_tokens")
                if p_tokens is None:
                    p_tokens = self._build_lexical_tokens(p)
                    p["_lex_tokens"] = p_tokens

                overlap_cnt = len(q_tokens & p_tokens) if (q_tokens and p_tokens) else 0
                lex_score = min(1.0, overlap_cnt / max(1, min(len(q_tokens), 4))) if overlap_cnt > 0 else 0.0

                sem_sim = 0.0
                emb = p.get("_embedding")
                if query_emb is not None and emb is not None:
                    try:
                        sem_sim = _cosine_sim(query_emb, emb)
                    except Exception:
                        sem_sim = 0.0

                domain_boost = 0.10 if is_exact_domain else (0.05 if is_compatible_domain else 0.0)

                if use_embeddings and query_emb is not None:
                    hybrid_sim = max(sem_sim, sem_sim * 0.78 + lex_score * 0.34) + domain_boost
                    if is_exact_domain:
                        eff_threshold = self.similarity_threshold - 0.04
                    elif is_compatible_domain or p_scope == "global":
                        eff_threshold = self.similarity_threshold
                    else:
                        eff_threshold = self.similarity_threshold + 0.04

                    lexical_rescue = bool(overlap_cnt >= 2 or (overlap_cnt >= 1 and is_exact_domain and lex_score >= 0.45))
                    if hybrid_sim < eff_threshold and not lexical_rescue:
                        continue
                    match_sim = min(1.0, hybrid_sim)
                else:
                    if not (overlap_cnt >= 2 or (overlap_cnt >= 1 and (is_exact_domain or p_scope == "global") and lex_score >= 0.35)):
                        continue
                    match_sim = min(1.0, lex_score + domain_boost)

                conf = float(p.get("confidence", 0.85))
                score = match_sim * (0.75 + 0.25 * conf)

                try:
                    last_dt = datetime.fromisoformat(p.get("last_mentioned", ""))
                    days_old = max(0, (now - last_dt).days)
                    decay = max(0.65, 1.0 - (days_old / self.recency_decay_days) * 0.35)
                    score *= decay
                except Exception:
                    pass

                scored.append({
                    "pattern": p,
                    "score": round(score, 3),
                    "similarity": round(match_sim, 3),
                    "semantic": round(sem_sim, 3),
                    "lexical": round(lex_score, 3),
                })

        scored.sort(key=lambda x: x["score"], reverse=True)
        selected = []
        seen_topics = set()
        for item in scored:
            p_topic = item["pattern"].get("topic", "")
            if p_topic and p_topic in seen_topics:
                continue
            if p_topic:
                seen_topics.add(p_topic)
            selected.append(item)
            if len(selected) >= limit_k:
                break
        return selected

    def format_fast_ephemeral_details(
        self,
        current_command: str = "",
        english_query: str = "",
        domains=None,
    ) -> dict:
        with self._lock:
            globals_list = self._get_active_global_patterns_locked(limit=self.max_global_directives)

        global_ids = {p.get("id") for p in globals_list if p.get("id")}
        contextual_matches = []
        if current_command or english_query:
            contextual_matches = self.get_relevant_patterns(
                query_text=current_command,
                mode="fast",
                english_query=english_query,
                domains=domains,
                top_k=2,
                use_embeddings=False,
                exclude_ids=global_ids,
            )

        if not globals_list and not contextual_matches:
            return {"block": "", "total": 0, "global_count": 0, "ctx_count": 0, "top_sim": 0.0}

        lines = [
            "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]",
            "Apply the following verified user preferences SILENTLY when they fit the request:",
        ]
        for p in globals_list:
            p_dom = p.get("domain", "general").upper()
            lines.append(f"- [GLOBAL/{p_dom}] {p.get('meaning', '')}")

        top_sim = 0.0
        for m in contextual_matches:
            p = m["pattern"]
            p_dom = p.get("domain", "general").upper()
            sim = m["similarity"]
            if sim > top_sim:
                top_sim = sim
            lines.append(f"- [{p_dom}] {p.get('meaning', '')}")

        g_cnt = len(globals_list)
        c_cnt = len(contextual_matches)
        return {
            "block": "\n".join(lines).rstrip(),
            "total": g_cnt + c_cnt,
            "global_count": g_cnt,
            "ctx_count": c_cnt,
            "top_sim": round(top_sim, 2),
        }

    def format_fast_ephemeral_block(
        self,
        current_command: str = "",
        english_query: str = "",
        domains=None,
    ) -> tuple:
        details = self.format_fast_ephemeral_details(
            current_command=current_command,
            english_query=english_query,
            domains=domains,
        )
        return details["block"], details["total"], details["top_sim"]

    def format_ephemeral_details(
        self,
        current_command: str = "",
        mode: str = "agentic",
        recent_context: str = "",
        english_query: str = "",
        domain: str = "",
        domains=None,
    ) -> dict:
        query_text = (current_command or "").strip()
        active_domains = self._normalize_domain_set(domain=domain, domains=domains)

        if "research_memory" in active_domains:
            with self._lock:
                all_active = [p for p in self.patterns if p.get("active", True)]
            if not all_active:
                return {"block": "", "total": 0, "global_count": 0, "ctx_count": 0, "top_sim": 0.0}
            shown = all_active[:12]
            lines = [
                "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]",
                "All verified user preferences and habits currently stored:",
            ]
            g_cnt = 0
            for p in shown:
                p_dom = p.get("domain", "general").upper()
                p_scope = p.get("scope", "contextual").upper()
                if p_scope == "GLOBAL":
                    g_cnt += 1
                lines.append(
                    f"- [{p_scope}/{p_dom}] {p.get('meaning', '')} (User stated: \"{p.get('raw_statement', '')}\")"
                )
            return {
                "block": "\n".join(lines).rstrip(),
                "total": len(shown),
                "global_count": g_cnt,
                "ctx_count": len(shown) - g_cnt,
                "top_sim": 1.0,
            }

        with self._lock:
            globals_list = self._get_active_global_patterns_locked(limit=self.max_global_directives)

        global_ids = {p.get("id") for p in globals_list if p.get("id")}

        matches = []
        if query_text or english_query:
            matches = self.get_relevant_patterns(
                query_text=query_text,
                mode=mode,
                english_query=english_query,
                domain=domain,
                domains=domains,
                top_k=self.top_k,
                use_embeddings=True,
                exclude_ids=global_ids,
            )

        if not globals_list and not matches:
            return {"block": "", "total": 0, "global_count": 0, "ctx_count": 0, "top_sim": 0.0}

        lines = [
            "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]",
            "Apply the following verified user preferences SILENTLY if they directly fit the current <Mission>:",
        ]

        for p in globals_list:
            p_dom = p.get("domain", "general").upper()
            raw = p.get("raw_statement", "")
            meaning = p.get("meaning", "")
            lines.append(f'- [GLOBAL/{p_dom}] {meaning} (User previously stated: "{raw}")')

        top_sim = 0.0
        for m in matches:
            p = m["pattern"]
            raw = p.get("raw_statement", "")
            meaning = p.get("meaning", "")
            p_dom = p.get("domain", "general").upper()
            sim = m["similarity"]
            if sim > top_sim:
                top_sim = sim
            lines.append(
                f'- [{p_dom}] {meaning} (User previously stated: "{raw}" | Match: {sim:.2f})'
            )

        g_cnt = len(globals_list)
        c_cnt = len(matches)
        return {
            "block": "\n".join(lines).rstrip(),
            "total": g_cnt + c_cnt,
            "global_count": g_cnt,
            "ctx_count": c_cnt,
            "top_sim": round(top_sim, 2),
        }

    def format_ephemeral_block_with_meta(
        self,
        current_command: str = "",
        mode: str = "agentic",
        recent_context: str = "",
        english_query: str = "",
        domain: str = "",
        domains=None,
    ) -> tuple:
        details = self.format_ephemeral_details(
            current_command=current_command,
            mode=mode,
            recent_context=recent_context,
            english_query=english_query,
            domain=domain,
            domains=domains,
        )
        return details["block"], details["total"], details["top_sim"]

    def format_ephemeral_block(
        self,
        current_command: str = "",
        mode: str = "agentic",
        recent_context: str = "",
        english_query: str = "",
        domain: str = "",
        domains=None,
    ) -> str:
        norm_domains = sorted(self._normalize_domain_set(domain=domain, domains=domains))
        cache_key = f"{current_command}||{english_query}||{','.join(norm_domains)}||{mode}"
        with self._lock:
            if cache_key == self._last_cache_key:
                return self._last_ephemeral_block

        block, _, _ = self.format_ephemeral_block_with_meta(
            current_command=current_command,
            mode=mode,
            recent_context=recent_context,
            english_query=english_query,
            domain=domain,
            domains=domains,
        )
        with self._lock:
            self._last_cache_key = cache_key
            self._last_ephemeral_block = block
        return block

    def search_patterns(self, query: str = "", domain: str = "", include_candidates: bool = False, limit: int = 12) -> str:
        clean_q = (query or "").strip().lower()
        show_all = (
            not clean_q
            or clean_q in {"all", "preferences", "habits", "patterns", "routine", "routines", "style", "everything"}
        )

        with self._lock:
            pool = [
                p for p in self.patterns
                if (include_candidates or p.get("active", True))
                and (not domain or p.get("domain") == domain.strip().lower())
            ]

        if not pool:
            return "Observation: No behavioral preferences or habits are stored yet."

        if show_all:
            lines = []
            for p in pool[:limit]:
                p_scope = p.get("scope", "contextual").upper()
                p_dom = p.get("domain", "general").upper()
                state = "ACTIVE" if p.get("active", True) else "CANDIDATE"
                lines.append(
                    f"- [{state} | {p_scope}/{p_dom}] {p.get('meaning', '')} "
                    f'(Quoted: "{p.get("raw_statement", "")}")'
                )
            return "Observation: Stored Behavioral Patterns:\n" + "\n".join(lines)

        matches = self.get_relevant_patterns(
            query_text=query,
            mode="agentic",
            english_query=query,
            domain=domain,
            top_k=limit,
            use_embeddings=True,
        )
        if not matches:
            return f"Observation: No matching behavioral preferences found for '{query}'."

        lines = []
        for m in matches:
            p = m["pattern"]
            p_scope = p.get("scope", "contextual").upper()
            p_dom = p.get("domain", "general").upper()
            lines.append(
                f"- [{p_scope}/{p_dom} | Match: {m['similarity']:.2f}] {p.get('meaning', '')} "
                f'(Quoted: "{p.get("raw_statement", "")}")'
            )
        return "Observation: Matching Behavioral Patterns:\n" + "\n".join(lines)

    def get_all_patterns(self):
        with self._lock:
            return [
                {k: v for k, v in p.items() if not k.startswith("_")}
                for p in self.patterns
            ]

    def get_stats(self):
        with self._lock:
            total = len(self.patterns)
            active = sum(1 for p in self.patterns if p.get("active", True))
            global_cnt = sum(1 for p in self.patterns if p.get("active", True) and p.get("scope") == "global")
            reinforced = sum(1 for p in self.patterns if int(p.get("evidence_count", 1)) >= 2)
            return {
                "total_patterns": total,
                "active_patterns": active,
                "global_patterns": global_cnt,
                "contextual_patterns": max(0, active - global_cnt),
                "reinforced_patterns": reinforced,
                "file_path": str(self.patterns_file),
            }

    def clear_all(self):
        with self._lock:
            self.patterns = []
            self._invalidate_cache()
            self._save_patterns()
            logger.warning("BehavioralPatternEngine: all patterns cleared.")

    def shutdown(self):
        try:
            self._prune_stale_candidates()
            self._save_patterns()
            logger.info("BehavioralPatternEngine shutdown complete.")
        except Exception as e:
            logger.error(f"BehavioralPatternEngine shutdown error: {e}")


behavioral_pattern_engine = BehavioralPatternEngine()
