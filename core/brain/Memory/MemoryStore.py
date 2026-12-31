import difflib
import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np

from core.logger.logger import logger

VALID_KINDS = {"fact", "preference"}
VALID_TIERS = {"core", "contextual"}
VALID_STATUSES = {"active", "superseded"}

_EMBED_MODEL_NAME = "BAAI/bge-small-en-v1.5"
_EMBED_MINI_BATCH_SIZE = 8

_STOPWORDS = {
    "the", "and", "for", "with", "without", "from", "into", "that", "this",
    "what", "who", "when", "where", "why", "how", "which", "can", "could",
    "will", "would", "should", "must", "have", "has", "had", "are", "was",
    "were", "been", "being", "you", "your", "our", "their", "they", "them",
    "about", "please", "tell", "show", "give", "make", "create", "build",
    "write", "open", "close", "send", "check", "find", "search", "help",
    "just", "now", "today", "user", "prefers", "likes", "wants", "always",
    "never", "very", "more", "most", "some", "any", "all", "new", "old",
    "kal", "aaj", "parso", "abhi", "kya", "hai", "hain", "tha", "thi", "the",
    "karo", "kro", "kardo", "kar", "karna", "batao", "bata", "btao", "btado",
    "dikhao", "dikha", "bhejo", "bhej", "kholo", "khol", "band", "banao",
    "bnao", "likho", "likh", "mera", "meri", "mere", "mujhe", "mujhko",
    "apna", "apni", "apne", "tum", "tumhe", "tumhara", "tera", "teri", "tere",
    "bhai", "bhaee", "bro", "sir", "boss", "jarvis", "yaar", "ek", "aur",
    "par", "mein", "liye", "se", "ko", "ka", "ki", "ke", "nahi", "mat",
    "haan", "han", "theek", "thik", "sab", "kuch", "use", "using", "based",
}

_BROAD_RECALL_QUERIES = {
    "", "all", "everything", "profile", "about", "about me", "summary",
    "memory", "memories", "facts", "preferences", "habits", "patterns",
    "routine", "routines", "style", "user", "user profile",
}

_LOCATION_TRIGGER_WORDS = {
    "weather", "mausam", "temperature", "forecast", "climate", "rain",
    "barish", "city", "shehar", "hometown", "location", "address", "rehta",
}

_LOCATION_RECORD_WORDS = {
    "lives", "city", "hometown", "located", "resides", "stays", "from", "address",
}

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)\+?\d[\d\s\-().]{6,16}\d(?!\d)")


def _to_unit_vector(vec) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        return arr / norm
    return arr


def _cosine_sim(vec_a, vec_b) -> float:
    return float(np.dot(_to_unit_vector(vec_a), _to_unit_vector(vec_b)))


def _singularize(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and not tok.endswith(("ses", "xes", "zes")):
        return tok[:-1]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _tokenize(text: str, min_len: int = 3, strip_stop: bool = True) -> set:
    out = set()
    for raw in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(raw) < min_len:
            continue
        if strip_stop and raw in _STOPWORDS:
            continue
        out.add(raw)
        stem = _singularize(raw)
        if stem != raw and len(stem) >= min_len and (not strip_stop or stem not in _STOPWORDS):
            out.add(stem)
    return out


def _normalize_entities(entities) -> list:
    if not entities:
        return ["User"]
    if isinstance(entities, str):
        entities = [entities]
    cleaned = []
    seen = set()
    for item in entities:
        s = str(item or "").strip()
        if not s:
            continue
        low = s.lower()
        if low in {"user", "mai", "main", "mein", "me", "myself", "i", "self"}:
            s = "User"
            low = "user"
        if low not in seen:
            seen.add(low)
            cleaned.append(s)
    return cleaned if cleaned else ["User"]


class UnifiedMemoryStore:
    def __init__(
        self,
        store_path="Data/jarvis_memory/memories.jsonl",
        embedder=None,
        embed_fn=None,
    ):
        self.store_path = Path(store_path)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._embed_lock = threading.RLock()
        self._embed_init_lock = threading.Lock()
        self._embedder = embedder
        self._embed_fn = embed_fn

        self.records = []
        self._records_by_id = {}
        self._entity_token_index = {}
        self._lex_token_index = {}
        self._query_embed_cache = OrderedDict()
        self._query_embed_cache_max = 64
        self._core_cache = None

        self._load()
        logger.info(
            f"UnifiedMemoryStore ready | total={len(self.records)} "
            f"| active={sum(1 for r in self.records if r.get('status') == 'active')}"
        )

    @property
    def embedder(self):
        return self._ensure_embedder()

    def _ensure_embedder(self):
        if self._embedder is not None:
            return self._embedder
        with self._embed_init_lock:
            if self._embedder is not None:
                return self._embedder
            from sentence_transformers import SentenceTransformer
            logger.info(f"Loading Semantic Embedding Model ({_EMBED_MODEL_NAME}) for UnifiedMemoryStore...")
            model = SentenceTransformer(_EMBED_MODEL_NAME)
            try:
                model.encode(
                    ["warmup text for latency reduction"],
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
            except Exception as e:
                logger.warning(f"MemoryStore embedder warmup failed (non-fatal): {e}")
            self._embedder = model
            logger.info("UnifiedMemoryStore embedder warmed up (latency preloaded).")
            return self._embedder

    def preload_embedder(self):
        if self._embed_fn is None:
            self._ensure_embedder()
        self._ensure_record_embeddings()

    def _get_embedding(self, text: str) -> np.ndarray:
        if self._embed_fn is not None:
            vec = self._embed_fn(str(text), is_query=False)
            return _to_unit_vector(vec)
        model = self._ensure_embedder()
        with self._embed_lock:
            raw = model.encode(
                [str(text)],
                normalize_embeddings=True,
                show_progress_bar=False,
            )[0]
        return _to_unit_vector(raw)

    def embed(self, texts, is_query=False):
        if texts is None:
            return None
        if self._embed_fn is not None:
            return self._embed_fn(texts, is_query=is_query)
        single = isinstance(texts, str)
        if single:
            texts = [texts]
        if not texts:
            return [] if not single else None

        prefix = "Represent this sentence for searching relevant passages: "
        processed = []
        for t in texts:
            if t is None or not str(t).strip():
                processed.append(" ")
            elif is_query:
                processed.append(prefix + str(t))
            else:
                processed.append(str(t))

        try:
            model = self._ensure_embedder()
            if len(processed) <= _EMBED_MINI_BATCH_SIZE:
                with self._embed_lock:
                    embeddings = model.encode(
                        processed,
                        normalize_embeddings=True,
                        show_progress_bar=False,
                        batch_size=_EMBED_MINI_BATCH_SIZE,
                    )
                if single:
                    return np.asarray(embeddings[0], dtype=np.float32).tolist()
                return [np.asarray(e, dtype=np.float32).tolist() for e in embeddings]

            all_vectors = []
            for start in range(0, len(processed), _EMBED_MINI_BATCH_SIZE):
                chunk = processed[start:start + _EMBED_MINI_BATCH_SIZE]
                with self._embed_lock:
                    chunk_embs = model.encode(
                        chunk,
                        normalize_embeddings=True,
                        show_progress_bar=False,
                        batch_size=_EMBED_MINI_BATCH_SIZE,
                    )
                for emb in chunk_embs:
                    all_vectors.append(np.asarray(emb, dtype=np.float32).tolist())
                if start + _EMBED_MINI_BATCH_SIZE < len(processed):
                    time.sleep(0.001)
            return all_vectors
        except Exception as e:
            logger.error(f"UnifiedMemoryStore embed failed: {e}")
            return None

    def get_cached_query_embedding(self, query_text: str):
        key = (query_text or "").strip().lower()
        if not key:
            return None
        with self._lock:
            cached = self._query_embed_cache.get(key)
            if cached is not None:
                self._query_embed_cache.move_to_end(key)
                return cached

        raw = self.embed(query_text, is_query=True)
        if raw is None:
            return None
        vec = _to_unit_vector(raw)
        with self._lock:
            self._query_embed_cache[key] = vec
            if len(self._query_embed_cache) > self._query_embed_cache_max:
                self._query_embed_cache.popitem(last=False)
        return vec

    def _invalidate_caches_locked(self):
        self._core_cache = None

    def _prepare_runtime_fields(self, rec: dict):
        entities = rec.get("entities") or ["User"]
        ent_lowers = {str(e).strip().lower() for e in entities if str(e).strip()}
        ent_tokens = set()
        for e in entities:
            if str(e).strip().lower() == "user":
                continue
            ent_tokens.update(_tokenize(str(e), min_len=3, strip_stop=True))
        lex_blob = " ".join([
            str(rec.get("text") or ""),
            " ".join(str(e) for e in entities),
            str(rec.get("source_message") or ""),
        ])
        rec["_entity_lowers"] = ent_lowers
        rec["_entity_tokens"] = ent_tokens
        rec["_lex_tokens"] = _tokenize(lex_blob, min_len=3, strip_stop=True)

    def _rebuild_indexes_locked(self):
        self._records_by_id = {}
        self._entity_token_index = {}
        self._lex_token_index = {}
        for rec in self.records:
            rid = rec.get("id")
            if not rid:
                continue
            self._prepare_runtime_fields(rec)
            self._records_by_id[rid] = rec
            if rec.get("status") != "active":
                continue
            for tok in rec["_entity_tokens"]:
                self._entity_token_index.setdefault(tok, set()).add(rid)
            if rec.get("tier") == "contextual":
                for tok in rec["_lex_tokens"]:
                    self._lex_token_index.setdefault(tok, set()).add(rid)
        self._invalidate_caches_locked()

    def _ensure_record_embeddings(self):
        missing = []
        with self._lock:
            for rec in self.records:
                if rec.get("status") == "active" and rec.get("_embedding") is None:
                    missing.append((rec["id"], rec.get("text", "")))
        if not missing:
            return
        texts = [t for _, t in missing]
        embs = self.embed(texts, is_query=False)
        if not embs or len(embs) != len(missing):
            return
        with self._lock:
            for (rid, _), raw_emb in zip(missing, embs):
                rec = self._records_by_id.get(rid)
                if rec is not None and raw_emb is not None:
                    rec["_embedding"] = _to_unit_vector(raw_emb)

    def _load(self):
        if not self.store_path.exists():
            return
        loaded = []
        seen_ids = set()
        try:
            with open(self.store_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(raw, dict):
                        continue
                    text = str(raw.get("text") or "").strip()
                    if not text:
                        continue
                    rid = str(raw.get("id") or "").strip() or f"mem_{uuid.uuid4().hex[:8]}"
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    kind = str(raw.get("kind") or "fact").strip().lower()
                    if kind not in VALID_KINDS:
                        kind = "fact"
                    tier = str(raw.get("tier") or "contextual").strip().lower()
                    if tier not in VALID_TIERS:
                        tier = "contextual"
                    status = str(raw.get("status") or "active").strip().lower()
                    if status not in VALID_STATUSES:
                        status = "active"
                    now_iso = datetime.now().isoformat()
                    entry = {
                        "id": rid,
                        "text": text,
                        "kind": kind,
                        "tier": tier,
                        "entities": _normalize_entities(raw.get("entities")),
                        "confidence": round(float(raw.get("confidence", 0.85)), 3),
                        "evidence_count": max(1, int(raw.get("evidence_count", 1))),
                        "status": status,
                        "superseded_by": str(raw.get("superseded_by") or ""),
                        "source_message": str(raw.get("source_message") or ""),
                        "created_at": str(raw.get("created_at") or now_iso),
                        "updated_at": str(raw.get("updated_at") or now_iso),
                    }
                    loaded.append(entry)
        except Exception as e:
            logger.error(f"UnifiedMemoryStore load error: {e}")
            return

        with self._lock:
            self.records = loaded
            self._rebuild_indexes_locked()

    def save(self):
        with self._lock:
            try:
                tmp_path = self.store_path.with_suffix(".jsonl.tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    for rec in self.records:
                        clean = {k: v for k, v in rec.items() if not k.startswith("_")}
                        f.write(json.dumps(clean, ensure_ascii=False) + "\n")
                os.replace(tmp_path, self.store_path)
            except Exception as e:
                logger.error(f"UnifiedMemoryStore save error: {e}")

    def find_reconcile_candidates(
        self,
        text: str,
        kind: str = "fact",
        entities=None,
        max_candidates: int = 3,
    ) -> tuple:
        clean_text = str(text or "").strip()
        if not clean_text:
            return [], None

        norm_kind = str(kind or "fact").strip().lower()
        if norm_kind not in VALID_KINDS:
            norm_kind = "fact"
        norm_entities = _normalize_entities(entities)
        non_user_entities = {e.lower() for e in norm_entities if e.lower() != "user"}
        has_email = bool(_EMAIL_RE.search(clean_text))
        has_phone = bool(_PHONE_RE.search(clean_text))

        self._ensure_record_embeddings()
        raw_emb = self.embed(clean_text, is_query=False)
        cand_emb = _to_unit_vector(raw_emb) if raw_emb is not None else None

        scored = []
        with self._lock:
            for rec in self.records:
                if rec.get("status") != "active":
                    continue
                rec_kind = rec.get("kind", "fact")
                rec_text = rec.get("text", "")
                rec_emb = rec.get("_embedding")

                sim = 0.0
                if cand_emb is not None and rec_emb is not None:
                    sim = _cosine_sim(cand_emb, rec_emb)

                rec_non_user = {e for e in rec.get("_entity_lowers", set()) if e != "user"}
                shared_entity = bool(non_user_entities and (non_user_entities & rec_non_user))

                include = False
                if rec_kind == norm_kind:
                    if sim >= 0.72:
                        include = True
                    elif shared_entity and sim >= 0.56:
                        include = True
                    elif norm_kind == "fact" and has_email and bool(_EMAIL_RE.search(rec_text)):
                        if not non_user_entities or shared_entity:
                            include = True
                    elif norm_kind == "fact" and has_phone and bool(_PHONE_RE.search(rec_text)):
                        if (not non_user_entities and not rec_non_user) or shared_entity:
                            include = True
                else:
                    if sim >= 0.80:
                        include = True

                if include:
                    boost = 0.08 if shared_entity else 0.0
                    scored.append((sim + boost, sim, rec))

        scored.sort(key=lambda x: x[0], reverse=True)
        candidates = []
        for _, sim, rec in scored[:max_candidates]:
            candidates.append({
                "id": rec["id"],
                "text": rec["text"],
                "kind": rec["kind"],
                "tier": rec["tier"],
                "entities": list(rec.get("entities") or []),
                "similarity": round(sim, 3),
            })
        return candidates, cand_emb

    def add_memory(
        self,
        text: str,
        kind: str = "fact",
        tier: str = "contextual",
        entities=None,
        confidence: float = 0.85,
        source_message: str = "",
        embedding=None,
    ) -> dict:
        clean_text = str(text or "").strip()
        if not clean_text:
            return {}

        norm_kind = str(kind or "fact").strip().lower()
        if norm_kind not in VALID_KINDS:
            norm_kind = "fact"
        norm_tier = str(tier or "contextual").strip().lower()
        if norm_tier not in VALID_TIERS:
            norm_tier = "contextual"
        norm_entities = _normalize_entities(entities)
        conf_val = round(max(0.0, min(1.0, float(confidence))), 3)

        if embedding is None:
            raw_emb = self.embed(clean_text, is_query=False)
            vec = _to_unit_vector(raw_emb) if raw_emb is not None else None
        else:
            vec = _to_unit_vector(embedding)

        result = None
        with self._lock:
            for ex in self.records:
                if ex.get("status") != "active":
                    continue
                if ex.get("text", "").strip().lower() == clean_text.lower():
                    result = self._reinforce_locked(
                        ex,
                        confidence=conf_val,
                        tier=norm_tier,
                        entities=norm_entities,
                        source_message=source_message,
                    )
                    break
                if vec is not None and ex.get("_embedding") is not None and ex.get("kind") == norm_kind:
                    if _cosine_sim(vec, ex["_embedding"]) >= 0.96:
                        result = self._reinforce_locked(
                            ex,
                            confidence=conf_val,
                            tier=norm_tier,
                            entities=norm_entities,
                            source_message=source_message,
                        )
                        break

            if result is None:
                now_iso = datetime.now().isoformat()
                new_id = f"mem_{uuid.uuid4().hex[:8]}"
                entry = {
                    "id": new_id,
                    "text": clean_text,
                    "kind": norm_kind,
                    "tier": norm_tier,
                    "entities": norm_entities,
                    "confidence": conf_val,
                    "evidence_count": 1,
                    "status": "active",
                    "superseded_by": "",
                    "source_message": str(source_message or "").strip()[:300],
                    "created_at": now_iso,
                    "updated_at": now_iso,
                    "_embedding": vec,
                }
                self.records.append(entry)
                self._rebuild_indexes_locked()
                logger.info(
                    f"MemoryStore ADDED [id={new_id} | {norm_kind}/{norm_tier}]: '{clean_text[:80]}'"
                )
                result = {k: v for k, v in entry.items() if not k.startswith("_")}

        self.save()
        return result

    def _reinforce_locked(
        self,
        rec: dict,
        text: str = None,
        confidence: float = None,
        tier: str = None,
        entities=None,
        source_message: str = "",
        embedding=None,
    ) -> dict:
        rec["evidence_count"] = int(rec.get("evidence_count", 1)) + 1
        rec["updated_at"] = datetime.now().isoformat()
        if confidence is not None:
            old_c = float(rec.get("confidence", 0.8))
            rec["confidence"] = round(min(0.99, max(old_c, float(confidence)) + 0.03), 3)
        if tier == "core":
            rec["tier"] = "core"
        if entities:
            merged_ents = _normalize_entities(list(rec.get("entities") or []) + list(entities))
            rec["entities"] = merged_ents
        if text and str(text).strip():
            rec["text"] = str(text).strip()
        if embedding is not None:
            rec["_embedding"] = _to_unit_vector(embedding)
        if source_message:
            rec["source_message"] = str(source_message).strip()[:300]
        self._rebuild_indexes_locked()
        logger.info(
            f"MemoryStore REINFORCED [id={rec['id']} | count={rec['evidence_count']}]: '{rec['text'][:80]}'"
        )
        return {k: v for k, v in rec.items() if not k.startswith("_")}

    def reinforce_memory(
        self,
        mem_id: str,
        text: str = None,
        confidence: float = None,
        tier: str = None,
        entities=None,
        source_message: str = "",
        embedding=None,
    ):
        clean_text = str(text or "").strip() if text else None
        vec = None
        if clean_text and embedding is None:
            raw_emb = self.embed(clean_text, is_query=False)
            vec = _to_unit_vector(raw_emb) if raw_emb is not None else None
        elif embedding is not None:
            vec = _to_unit_vector(embedding)

        with self._lock:
            rec = self._records_by_id.get(mem_id)
            if rec is None or rec.get("status") != "active":
                return None
            out = self._reinforce_locked(
                rec,
                text=clean_text,
                confidence=confidence,
                tier=tier,
                entities=entities,
                source_message=source_message,
                embedding=vec,
            )
        self.save()
        return out

    def replace_memory(
        self,
        target_id: str,
        text: str,
        kind: str = None,
        tier: str = None,
        entities=None,
        confidence: float = 0.90,
        source_message: str = "",
        embedding=None,
    ) -> dict:
        clean_text = str(text or "").strip()
        if not clean_text:
            return {}

        if embedding is None:
            raw_emb = self.embed(clean_text, is_query=False)
            vec = _to_unit_vector(raw_emb) if raw_emb is not None else None
        else:
            vec = _to_unit_vector(embedding)

        with self._lock:
            target = self._records_by_id.get(target_id)
            resolved_kind = str(kind or (target.get("kind") if target else "fact")).strip().lower()
            if resolved_kind not in VALID_KINDS:
                resolved_kind = "fact"
            resolved_tier = str(tier or (target.get("tier") if target else "contextual")).strip().lower()
            if resolved_tier not in VALID_TIERS:
                resolved_tier = "contextual"
            resolved_entities = _normalize_entities(
                entities if entities else (target.get("entities") if target else ["User"])
            )

            now_iso = datetime.now().isoformat()
            new_id = f"mem_{uuid.uuid4().hex[:8]}"
            entry = {
                "id": new_id,
                "text": clean_text,
                "kind": resolved_kind,
                "tier": resolved_tier,
                "entities": resolved_entities,
                "confidence": round(max(0.0, min(1.0, float(confidence))), 3),
                "evidence_count": 1,
                "status": "active",
                "superseded_by": "",
                "source_message": str(source_message or "").strip()[:300],
                "created_at": now_iso,
                "updated_at": now_iso,
                "_embedding": vec,
            }
            if target is not None and target.get("status") == "active":
                target["status"] = "superseded"
                target["superseded_by"] = new_id
                target["updated_at"] = now_iso
                logger.info(
                    f"MemoryStore REPLACED [{target_id}] -> [{new_id}]: "
                    f"'{target.get('text', '')[:50]}' => '{clean_text[:50]}'"
                )
            else:
                logger.info(
                    f"MemoryStore ADDED (replace fallback) [id={new_id} | {resolved_kind}/{resolved_tier}]: '{clean_text[:80]}'"
                )
            self.records.append(entry)
            self._rebuild_indexes_locked()

        self.save()
        return {k: v for k, v in entry.items() if not k.startswith("_")}

    def get_core_context_details(self, max_facts: int = 8, max_prefs: int = 8) -> dict:
        with self._lock:
            if self._core_cache is not None and self._core_cache["limits"] == (max_facts, max_prefs):
                return dict(self._core_cache)

            core_facts = []
            core_prefs = []
            for rec in self.records:
                if rec.get("status") != "active" or rec.get("tier") != "core":
                    continue
                if rec.get("kind") == "fact":
                    core_facts.append(rec)
                else:
                    core_prefs.append(rec)

            sort_key = lambda r: (int(r.get("evidence_count", 1)), float(r.get("confidence", 0.0)), r.get("updated_at", ""))
            core_facts.sort(key=sort_key, reverse=True)
            core_prefs.sort(key=sort_key, reverse=True)

            core_facts = core_facts[:max_facts]
            core_prefs = core_prefs[:max_prefs]

            payload = {
                "limits": (max_facts, max_prefs),
                "core_facts": [(r["id"], r["text"]) for r in core_facts],
                "core_prefs": [(r["id"], r["text"]) for r in core_prefs],
            }
            self._core_cache = payload
            return dict(payload)

    def _scan_fast_contextual_locked(self, query_text: str, exclude_ids: set, max_facts: int = 4, max_prefs: int = 2):
        q_tokens = _tokenize(query_text, min_len=3, strip_stop=True)
        q_all_low = _tokenize(query_text, min_len=3, strip_stop=False)
        if not q_tokens and not q_all_low:
            return [], [], 0.0

        candidate_scores = {}

        for tok in q_tokens:
            for rid in self._entity_token_index.get(tok, ()):
                if rid not in exclude_ids:
                    candidate_scores[rid] = candidate_scores.get(rid, 0.0) + 1.5
            for rid in self._lex_token_index.get(tok, ()):
                if rid not in exclude_ids:
                    candidate_scores[rid] = candidate_scores.get(rid, 0.0) + 0.7

        if len(self._entity_token_index) <= 600 and q_tokens:
            for etok, rids in self._entity_token_index.items():
                if len(etok) < 4 or etok in q_tokens:
                    continue
                for qt in q_tokens:
                    if len(qt) >= 4 and abs(len(qt) - len(etok)) <= 2:
                        if difflib.SequenceMatcher(None, qt, etok).ratio() >= 0.85:
                            for rid in rids:
                                if rid not in exclude_ids:
                                    candidate_scores[rid] = max(candidate_scores.get(rid, 0.0), 1.2)
                            break

        if q_all_low & _LOCATION_TRIGGER_WORDS:
            for rec in self.records:
                if rec.get("status") != "active" or rec["id"] in exclude_ids:
                    continue
                if rec.get("kind") == "fact" and (rec.get("_lex_tokens", set()) & _LOCATION_RECORD_WORDS):
                    candidate_scores[rec["id"]] = max(candidate_scores.get(rec["id"], 0.0), 1.4)

        ctx_facts = []
        ctx_prefs = []
        top_sim = 0.0

        ranked = sorted(candidate_scores.items(), key=lambda x: x[1], reverse=True)
        for rid, score in ranked:
            rec = self._records_by_id.get(rid)
            if rec is None or rec.get("status") != "active":
                continue
            if score < 1.1:
                continue
            norm_sim = min(1.0, round(score / 2.2, 2))
            if rec.get("kind") == "fact":
                if len(ctx_facts) < max_facts:
                    ctx_facts.append((rid, rec["text"], norm_sim))
            else:
                if len(ctx_prefs) < max_prefs:
                    ctx_prefs.append((rid, rec["text"], norm_sim))
                    if norm_sim > top_sim:
                        top_sim = norm_sim
            if len(ctx_facts) >= max_facts and len(ctx_prefs) >= max_prefs:
                break

        return ctx_facts, ctx_prefs, top_sim

    @staticmethod
    def _format_blocks(facts_texts: list, core_prefs: list, ctx_prefs: list, mode: str) -> tuple:
        facts_block = ""
        if facts_texts:
            lines = ["[LTM_KNOWN_FACTS]"]
            for txt in facts_texts:
                lines.append(f"- {txt}")
            facts_block = "\n".join(lines)

        prefs_block = ""
        if core_prefs or ctx_prefs:
            directive = (
                "Apply the following verified user preferences SILENTLY when they fit the request:"
                if mode == "fast"
                else "Apply the following verified user preferences SILENTLY if they directly fit the current <Mission>:"
            )
            lines = [
                "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]",
                directive,
            ]
            for _, txt in core_prefs:
                lines.append(f"- [CORE] {txt}")
            for _, txt, sim in ctx_prefs:
                if mode == "fast":
                    lines.append(f"- {txt}")
                else:
                    lines.append(f"- {txt} (Match: {sim:.2f})")
            prefs_block = "\n".join(lines)

        return facts_block, prefs_block

    def get_fast_context_details(self, query_text: str = "", english_query: str = "") -> dict:
        core = self.get_core_context_details(max_facts=6, max_prefs=6)
        core_facts = core["core_facts"]
        core_prefs = core["core_prefs"]
        exclude_ids = {rid for rid, _ in core_facts} | {rid for rid, _ in core_prefs}

        combined_q = f"{query_text or ''} {english_query or ''}".strip()
        with self._lock:
            ctx_facts, ctx_prefs, top_sim = self._scan_fast_contextual_locked(
                combined_q,
                exclude_ids=exclude_ids,
                max_facts=3,
                max_prefs=2,
            )

        facts_texts = [txt for _, txt in core_facts] + [txt for _, txt, _ in ctx_facts]
        facts_block, prefs_block = self._format_blocks(facts_texts, core_prefs, ctx_prefs, mode="fast")
        return {
            "facts_block": facts_block,
            "prefs_block": prefs_block,
            "ltm_count": len(facts_texts),
            "beh_total": len(core_prefs) + len(ctx_prefs),
            "beh_global": len(core_prefs),
            "beh_ctx": len(ctx_prefs),
            "top_sim": round(top_sim, 2),
        }

    def get_agentic_context_details(
        self,
        query_text: str = "",
        english_query: str = "",
        domains=None,
    ) -> dict:
        dom_set = {str(d).strip().lower() for d in (domains or []) if d}
        core = self.get_core_context_details(max_facts=6, max_prefs=8)
        core_facts = core["core_facts"]
        core_prefs = core["core_prefs"]
        exclude_ids = {rid for rid, _ in core_facts} | {rid for rid, _ in core_prefs}

        if "research_memory" in dom_set:
            with self._lock:
                extra_prefs = [
                    (r["id"], r["text"], 1.0)
                    for r in self.records
                    if r.get("status") == "active"
                    and r.get("kind") == "preference"
                    and r["id"] not in exclude_ids
                ][:6]
                combined_q = f"{query_text or ''} {english_query or ''}".strip()
                ctx_facts, _, _ = self._scan_fast_contextual_locked(
                    combined_q,
                    exclude_ids=exclude_ids,
                    max_facts=4,
                    max_prefs=0,
                )
            facts_texts = [txt for _, txt in core_facts] + [txt for _, txt, _ in ctx_facts]
            facts_block, prefs_block = self._format_blocks(facts_texts, core_prefs, extra_prefs, mode="agentic")
            return {
                "facts_block": facts_block,
                "prefs_block": prefs_block,
                "ltm_count": len(facts_texts),
                "beh_total": len(core_prefs) + len(extra_prefs),
                "beh_global": len(core_prefs),
                "beh_ctx": len(extra_prefs),
                "top_sim": 1.0 if (core_prefs or extra_prefs) else 0.0,
            }

        with self._lock:
            has_contextual = any(
                r.get("status") == "active" and r["id"] not in exclude_ids
                for r in self.records
            )

        if not has_contextual:
            facts_texts = [txt for _, txt in core_facts]
            facts_block, prefs_block = self._format_blocks(facts_texts, core_prefs, [], mode="agentic")
            return {
                "facts_block": facts_block,
                "prefs_block": prefs_block,
                "ltm_count": len(facts_texts),
                "beh_total": len(core_prefs),
                "beh_global": len(core_prefs),
                "beh_ctx": 0,
                "top_sim": 0.0,
            }

        combined_q = f"{query_text or ''} {english_query or ''}".strip()
        search_q = (english_query or query_text or "").strip()
        q_tokens = _tokenize(combined_q, min_len=3, strip_stop=True)

        self._ensure_record_embeddings()
        query_emb = self.get_cached_query_embedding(search_q) if search_q else None

        scored_facts = []
        scored_prefs = []

        with self._lock:
            for rec in self.records:
                if rec.get("status") != "active" or rec["id"] in exclude_ids:
                    continue

                sem_sim = 0.0
                if query_emb is not None and rec.get("_embedding") is not None:
                    sem_sim = _cosine_sim(query_emb, rec["_embedding"])

                ent_overlap = len(q_tokens & rec.get("_entity_tokens", set()))
                lex_overlap = len(q_tokens & rec.get("_lex_tokens", set()))
                lex_score = min(1.0, lex_overlap / max(1, min(len(q_tokens), 4))) if lex_overlap > 0 else 0.0
                ent_boost = 0.28 if ent_overlap > 0 else 0.0

                fuzzy_ent = False
                if not ent_overlap and q_tokens and rec.get("_entity_tokens"):
                    for et in rec["_entity_tokens"]:
                        if len(et) < 4:
                            continue
                        for qt in q_tokens:
                            if len(qt) >= 4 and abs(len(qt) - len(et)) <= 2:
                                if difflib.SequenceMatcher(None, qt, et).ratio() >= 0.85:
                                    fuzzy_ent = True
                                    ent_boost = 0.22
                                    break
                        if fuzzy_ent:
                            break

                hybrid = max(sem_sim, sem_sim * 0.78 + lex_score * 0.32) + ent_boost
                passes = hybrid >= 0.52 or ent_overlap >= 1 or fuzzy_ent or lex_overlap >= 2
                if not passes:
                    continue

                conf = float(rec.get("confidence", 0.85))
                final_score = min(1.0, hybrid) * (0.75 + 0.25 * conf)
                item = (final_score, min(1.0, round(hybrid, 2)), rec["id"], rec["text"])
                if rec.get("kind") == "fact":
                    scored_facts.append(item)
                else:
                    scored_prefs.append(item)

        scored_facts.sort(key=lambda x: x[0], reverse=True)
        scored_prefs.sort(key=lambda x: x[0], reverse=True)

        ctx_facts = [(rid, txt, sim) for _, sim, rid, txt in scored_facts[:4]]
        ctx_prefs = [(rid, txt, sim) for _, sim, rid, txt in scored_prefs[:3]]
        top_sim = max((sim for _, _, sim in ctx_prefs), default=0.0)

        facts_texts = [txt for _, txt in core_facts] + [txt for _, txt, _ in ctx_facts]
        facts_block, prefs_block = self._format_blocks(facts_texts, core_prefs, ctx_prefs, mode="agentic")
        return {
            "facts_block": facts_block,
            "prefs_block": prefs_block,
            "ltm_count": len(facts_texts),
            "beh_total": len(core_prefs) + len(ctx_prefs),
            "beh_global": len(core_prefs),
            "beh_ctx": len(ctx_prefs),
            "top_sim": round(top_sim, 2),
        }

    def search_memory(self, query: str = "", kind: str = "all", limit: int = 16) -> str:
        norm_kind = str(kind or "all").strip().lower()
        if norm_kind not in ("all", "fact", "preference"):
            norm_kind = "all"

        clean_q = str(query or "").strip()
        q_low = clean_q.lower()
        is_broad = q_low in _BROAD_RECALL_QUERIES

        with self._lock:
            pool = [
                rec for rec in self.records
                if rec.get("status") == "active"
                and (norm_kind == "all" or rec.get("kind") == norm_kind)
            ]

        if not pool:
            return "Observation: No memories are stored yet."

        if is_broad:
            pool.sort(
                key=lambda r: (
                    1 if r.get("tier") == "core" else 0,
                    0 if r.get("kind") == "fact" else 1,
                    int(r.get("evidence_count", 1)),
                    r.get("updated_at", ""),
                ),
                reverse=True,
            )
            selected = pool[:max(limit, 24)]
            lines = []
            for rec in selected:
                tag = f"{rec['kind'].upper()}/{rec['tier'].upper()}"
                lines.append(f"- [{tag}] {rec['text']}")
            return "Observation: Stored Memories:\n" + "\n".join(lines)

        self._ensure_record_embeddings()
        query_emb = self.get_cached_query_embedding(clean_q)
        q_tokens = _tokenize(clean_q, min_len=2, strip_stop=True)

        scored = []
        with self._lock:
            for rec in pool:
                sem_sim = 0.0
                if query_emb is not None and rec.get("_embedding") is not None:
                    sem_sim = _cosine_sim(query_emb, rec["_embedding"])

                ent_hit = 0.0
                for ent in rec.get("entities") or []:
                    el = str(ent).strip().lower()
                    if el == "user":
                        continue
                    if q_low == el:
                        ent_hit = max(ent_hit, 1.0)
                    elif len(q_low) >= 3 and (q_low in el or el in q_low):
                        ent_hit = max(ent_hit, 0.92)
                    else:
                        el_toks = _tokenize(el, min_len=2, strip_stop=False)
                        if q_tokens and el_toks and (q_tokens & el_toks):
                            ent_hit = max(ent_hit, 0.88)
                        elif len(q_low) >= 4 and difflib.SequenceMatcher(None, q_low, el).ratio() >= 0.82:
                            ent_hit = max(ent_hit, 0.84)
                        else:
                            for qt in q_tokens:
                                if len(qt) < 4:
                                    continue
                                for et in el_toks:
                                    if len(et) >= 4 and abs(len(qt) - len(et)) <= 2:
                                        if difflib.SequenceMatcher(None, qt, et).ratio() >= 0.84:
                                            ent_hit = max(ent_hit, 0.82)
                                            break

                lex_tokens = rec.get("_lex_tokens", set())
                lex_overlap = len(q_tokens & lex_tokens) if q_tokens else 0
                lex_score = min(1.0, lex_overlap / max(1, min(len(q_tokens), 4))) if lex_overlap > 0 else 0.0

                fuzzy_text = 0.0
                if ent_hit == 0.0 and lex_overlap == 0 and q_tokens:
                    for qt in q_tokens:
                        if len(qt) < 4:
                            continue
                        for lt in lex_tokens:
                            if len(lt) >= 4 and abs(len(qt) - len(lt)) <= 2:
                                if difflib.SequenceMatcher(None, qt, lt).ratio() >= 0.84:
                                    fuzzy_text = 0.72
                                    break
                        if fuzzy_text > 0.0:
                            break

                combined = max(sem_sim, ent_hit, fuzzy_text, sem_sim * 0.75 + lex_score * 0.35)
                if combined < 0.48 and ent_hit == 0.0 and fuzzy_text == 0.0 and lex_overlap < 2:
                    continue

                scored.append((combined, rec))

        if not scored:
            return f"Observation: No matching memories found for '{clean_q}'."

        scored.sort(key=lambda x: x[0], reverse=True)
        lines = []
        for score, rec in scored[:limit]:
            tag = f"{rec['kind'].upper()}/{rec['tier'].upper()}"
            lines.append(f"- [{tag}] {rec['text']}")
        return "Observation: Matching Memories:\n" + "\n".join(lines)

    def get_active_records(self, kind: str = None) -> list:
        with self._lock:
            out = []
            for rec in self.records:
                if rec.get("status") != "active":
                    continue
                if kind and rec.get("kind") != kind:
                    continue
                out.append({k: v for k, v in rec.items() if not k.startswith("_")})
            return out

    def get_all_entity_names(self, limit: int = 100) -> list:
        with self._lock:
            counts = {}
            for rec in self.records:
                if rec.get("status") != "active":
                    continue
                for ent in rec.get("entities") or []:
                    counts[ent] = counts.get(ent, 0) + 1
            ranked = sorted(counts.items(), key=lambda x: x[1], reverse=True)
            return [name for name, _ in ranked[:limit]]

    def get_stats(self) -> dict:
        with self._lock:
            active = [r for r in self.records if r.get("status") == "active"]
            superseded = [r for r in self.records if r.get("status") == "superseded"]
            facts = [r for r in active if r.get("kind") == "fact"]
            prefs = [r for r in active if r.get("kind") == "preference"]
            core = [r for r in active if r.get("tier") == "core"]
            return {
                "total_records": len(self.records),
                "active_records": len(active),
                "superseded_records": len(superseded),
                "active_facts": len(facts),
                "active_preferences": len(prefs),
                "core_records": len(core),
                "contextual_records": len(active) - len(core),
                "file_path": str(self.store_path),
            }

    def clear_all(self):
        with self._lock:
            self.records = []
            self._rebuild_indexes_locked()
            self._query_embed_cache.clear()
        self.save()
        logger.warning("UnifiedMemoryStore: all memories cleared.")

    def shutdown(self):
        try:
            self.save()
            logger.info("UnifiedMemoryStore shutdown complete.")
        except Exception as e:
            logger.error(f"UnifiedMemoryStore shutdown error: {e}")


memory_store = UnifiedMemoryStore()
