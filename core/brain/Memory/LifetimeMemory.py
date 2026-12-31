import difflib
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import networkx as nx
import numpy as np
from sentence_transformers import SentenceTransformer

from core.logger.logger import logger

CANONICAL_RELATIONS = {
    "HAS_NAME": "HAS_NAME",
    "NAME": "HAS_NAME",
    "CALLED": "HAS_NAME",
    "NAMED": "HAS_NAME",
    "FULL_NAME": "HAS_NAME",
    "USERNAME": "HAS_NAME",
    "HOMETOWN": "LIVES_IN",
    "HOME_CITY": "LIVES_IN",
    "FROM_CITY": "LIVES_IN",
    "CURRENT_CITY": "LIVES_IN",
    "CITY": "LIVES_IN",
    "LIVES_AT": "LIVES_IN",
    "STAYS_IN": "LIVES_IN",
    "RESIDES_IN": "LIVES_IN",
    "LOCATED_IN": "LIVES_IN",
    "BASED_IN": "LIVES_IN",
    "AGE": "HAS_AGE",
    "YEARS_OLD": "HAS_AGE",
    "OLD": "HAS_AGE",
    "DATE_OF_BIRTH": "DOB",
    "BIRTHDAY": "DOB",
    "BIRTH_DATE": "DOB",
    "BORN_ON": "DOB",
    "BIRTH": "DOB",
    "DAD": "FATHER",
    "PAPA": "FATHER",
    "HAS_FATHER": "FATHER",
    "FATHER_NAME": "FATHER",
    "DADS_NAME": "FATHER",
    "MOM": "MOTHER",
    "MUMMY": "MOTHER",
    "HAS_MOTHER": "MOTHER",
    "MOTHER_NAME": "MOTHER",
    "MOMS_NAME": "MOTHER",
    "HAS_BROTHER": "BROTHER",
    "BROTHER_NAME": "BROTHER",
    "HAS_SISTER": "SISTER",
    "SISTER_NAME": "SISTER",
    "WIFE": "SPOUSE",
    "HUSBAND": "SPOUSE",
    "MARRIED_TO": "SPOUSE",
    "PARTNER": "SPOUSE",
    "FRIEND": "HAS_FRIEND",
    "BEST_FRIEND": "HAS_FRIEND",
    "COMPANY": "WORKS_AT",
    "EMPLOYER": "WORKS_AT",
    "EMPLOYED_AT": "WORKS_AT",
    "WORKING_AT": "WORKS_AT",
    "JOB_AT": "WORKS_AT",
    "PROFESSION": "WORKS_AS",
    "OCCUPATION": "WORKS_AS",
    "ROLE": "WORKS_AS",
    "JOB": "WORKS_AS",
    "JOB_TITLE": "WORKS_AS",
    "DESIGNATION": "WORKS_AS",
    "STUDIES_AT": "COLLEGE",
    "SCHOOL": "COLLEGE",
    "UNIVERSITY": "COLLEGE",
    "INSTITUTE": "COLLEGE",
    "STUDYING_AT": "COLLEGE",
    "COLLEGE_NAME": "COLLEGE",
    "COURSE": "DEGREE",
    "MAJOR": "DEGREE",
    "BRANCH": "DEGREE",
    "STUDIES": "DEGREE",
    "FIELD_OF_STUDY": "DEGREE",
    "CURRENT_PROJECT": "DEVELOPS",
    "PROJECT": "DEVELOPS",
    "PROJECTS": "DEVELOPS",
    "BUILDS": "DEVELOPS",
    "BUILDING": "DEVELOPS",
    "WORKING_ON": "DEVELOPS",
    "CREATED": "DEVELOPS",
    "AUTHOR_OF": "DEVELOPS",
    "PHONE": "HAS_PHONE",
    "PHONE_NUMBER": "HAS_PHONE",
    "MOBILE": "HAS_PHONE",
    "MOBILE_NUMBER": "HAS_PHONE",
    "MOBILE_NO": "HAS_PHONE",
    "CONTACT": "HAS_PHONE",
    "CONTACT_NUMBER": "HAS_PHONE",
    "WHATSAPP": "HAS_PHONE",
    "WHATSAPP_NUMBER": "HAS_PHONE",
    "CELL": "HAS_PHONE",
    "EMAIL": "HAS_EMAIL",
    "EMAIL_ADDRESS": "HAS_EMAIL",
    "GMAIL": "HAS_EMAIL",
    "MAIL": "HAS_EMAIL",
    "EMAIL_ID": "HAS_EMAIL",
    "LAPTOP": "USES_LAPTOP",
    "HAS_LAPTOP": "USES_LAPTOP",
    "LAPTOP_MODEL": "USES_LAPTOP",
    "LAPTOP_NAME": "USES_LAPTOP",
    "USES_PC": "USES_LAPTOP",
    "PC": "USES_LAPTOP",
    "COMPUTER": "USES_LAPTOP",
    "DESKTOP": "USES_LAPTOP",
    "DEVICE": "HAS_DEVICE",
    "PHONE_MODEL": "HAS_DEVICE",
    "MOBILE_MODEL": "HAS_DEVICE",
    "SMARTPHONE": "HAS_DEVICE",
    "LOVES": "LIKES",
    "PREFERS": "LIKES",
    "FAVORITE": "LIKES",
    "FAVOURITE": "LIKES",
    "INTERESTED_IN": "LIKES",
    "ENJOYS": "LIKES",
    "HATES": "DISLIKES",
    "AVOIDS": "DISLIKES",
    "DOES_NOT_LIKE": "DISLIKES",
    "NOT_FOND_OF": "DISLIKES",
}

SINGULAR_RELATIONS = {
    "HAS_NAME",
    "LIVES_IN",
    "HAS_AGE",
    "DOB",
    "FATHER",
    "MOTHER",
    "SPOUSE",
    "WORKS_AT",
    "WORKS_AS",
    "COLLEGE",
    "DEGREE",
}

MULTI_VALUE_RELATIONS = {
    "HAS_PHONE",
    "HAS_EMAIL",
    "DEVELOPS",
    "USES_LAPTOP",
    "HAS_DEVICE",
    "HAS_FRIEND",
    "BROTHER",
    "SISTER",
    "LIKES",
    "DISLIKES",
}

TWO_HOP_PROFILE_RELATIONS = {
    "HAS_FRIEND",
    "FATHER",
    "MOTHER",
    "BROTHER",
    "SISTER",
    "SPOUSE",
}

CORE_IDENTITY_PRIORITY = (
    "HAS_NAME",
    "LIVES_IN",
    "WORKS_AS",
    "DEGREE",
    "COLLEGE",
    "WORKS_AT",
    "USES_LAPTOP",
    "HAS_AGE",
    "DOB",
    "HAS_DEVICE",
    "DEVELOPS",
)

CORE_SKIP_DEFAULT_RELATIONS = {
    "HAS_PHONE",
    "HAS_EMAIL",
}

QUERY_RELATION_TRIGGERS = {
    "HAS_EMAIL": {"email", "gmail", "mail"},
    "HAS_PHONE": {"phone", "mobile", "number", "contact", "whatsapp", "call", "sms"},
    "FATHER": {"father", "papa", "dad", "abbu"},
    "MOTHER": {"mother", "mummy", "mom", "ammi"},
    "BROTHER": {"brother", "bhaiya"},
    "SISTER": {"sister", "behen", "didi"},
    "SPOUSE": {"wife", "husband", "spouse", "partner"},
    "HAS_FRIEND": {"friend", "dost", "batchmate"},
    "DOB": {"birthday", "dob", "janamdin", "janmdin", "born"},
    "HAS_AGE": {"age", "umar"},
    "LIVES_IN": {"city", "shehar", "hometown", "address", "weather", "mausam", "temperature", "forecast", "rehta"},
    "COLLEGE": {"college", "university", "school", "institute", "campus"},
    "DEGREE": {"degree", "course", "branch", "semester", "exam", "bca"},
    "WORKS_AT": {"company", "office", "employer", "workplace"},
    "WORKS_AS": {"job", "profession", "role", "occupation", "career"},
    "USES_LAPTOP": {"laptop", "specs", "hardware", "ram", "cpu", "probook"},
    "HAS_DEVICE": {"smartphone", "vivo", "android", "device"},
    "DEVELOPS": {"project", "projects", "repo", "github", "portfolio", "app"},
}

RELATION_STOP_TOKENS = {
    "HAS", "IS", "THE", "FOR", "WITH", "FROM", "IN", "AT", "TO", "OF", "ON", "BY",
    "WORKS", "LIVES", "STUDIES", "USES", "GOES", "PLAYS", "MAKES", "DOES", "HAVE",
}

OPPOSITE_RELATION_PAIRS = [
    ({"FATHER", "DAD"}, {"MOTHER", "MOM"}),
    ({"BROTHER"}, {"SISTER"}),
    ({"SON"}, {"DAUGHTER"}),
    ({"UNCLE"}, {"AUNT"}),
    ({"HUSBAND"}, {"WIFE"}),
    ({"LIKES", "LOVES", "PREFERS"}, {"DISLIKES", "HATES", "AVOIDS"}),
    ({"WORKS_AT"}, {"WORKS_AS"}),
]

PRESERVE_UPPER_ACRONYMS = {
    "AI", "ML", "DL", "LLM", "RAG", "API", "UI", "UX", "OS", "PC", "RAM",
    "SSD", "HDD", "CPU", "GPU", "BCA", "BSC", "MSC", "MBA", "BTECH", "MTECH",
    "HP", "DELL", "ASUS", "ACER", "USB", "SSH", "ADB", "CLI", "GUI", "SQL",
    "HTML", "CSS", "JS", "TS", "PHP", "CPP", "QT", "SEO", "URL", "PDF", "JSON",
}

SELF_ENTITY_ALIASES = {"user", "mai", "main", "mein", "me", "myself", "i", "self"}

QUERY_SCAN_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "what", "who", "when",
    "where", "why", "how", "can", "could", "will", "would", "should", "have",
    "has", "had", "are", "was", "were", "you", "your", "our", "their", "about",
    "please", "tell", "show", "give", "make", "create", "build", "write", "open",
    "close", "send", "check", "find", "search", "help", "just", "now", "today",
    "kal", "aaj", "parso", "abhi", "kya", "hai", "hain", "tha", "thi", "the",
    "karo", "kro", "kardo", "kar", "karna", "batao", "bata", "btao", "btado",
    "dikhao", "dikha", "bhejo", "bhej", "kholo", "khol", "band", "banao", "bnao",
    "likho", "likh", "mera", "meri", "mere", "mujhe", "mujhko", "apna", "apni",
    "apne", "tum", "tumhe", "tumhara", "tera", "teri", "tere", "bhai", "bro",
    "sir", "boss", "jarvis", "yaar", "ek", "aur", "par", "mein", "liye", "se",
    "ko", "ka", "ki", "ke", "nahi", "mat", "haan", "han", "theek", "thik",
    "user", "new", "old", "all", "sab", "kuch", "group", "india", "pro", "app",
    "web", "code", "file", "folder", "page", "screen", "window", "mode", "dark",
    "light", "system", "agent", "assistant", "project", "college", "school",
}

_EMBED_MINI_BATCH_SIZE = 8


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


def _tokenize_alnum(text: str, min_len: int = 2) -> list:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) >= min_len]


def _singularize_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and not tok.endswith(("ses", "xes", "zes")):
        return tok[:-1]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


class LifetimeMemoryEngine:
    def __init__(self, db_path="Data/jarvis_memory/lifetime_graph.json", embedder=None, start_cleanup=True):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.graph = nx.MultiDiGraph()
        self._lock = threading.RLock()
        self._embed_lock = threading.RLock()

        if embedder is not None:
            self.embedder = embedder
        else:
            logger.info("Loading Semantic Embedding Model (BAAI/bge-small-en-v1.5) for LTM...")
            self.embedder = SentenceTransformer("BAAI/bge-small-en-v1.5")

        self.node_embeddings = {}
        self.relation_embeddings = {}
        self._node_lower_map = {}
        self._node_tokens = {}
        self._token_to_nodes = {}
        self._core_cache_lock = threading.RLock()
        self._core_identity_cache = None

        self._load_graph()
        if embedder is None:
            self._warmup_embedder()
        if start_cleanup:
            self._start_auto_cleanup()

    def _warmup_embedder(self):
        try:
            self.embedder.encode(
                ["warmup text for latency reduction"],
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            logger.info("LTM embedder warmed up (latency preloaded).")
        except Exception as e:
            logger.warning(f"LTM embedder warmup failed (non-fatal): {e}")

    def _invalidate_caches(self):
        with self._core_cache_lock:
            self._core_identity_cache = None

    def _index_single_node_locked(self, node: str):
        self._node_lower_map[node.lower()] = node
        if node == "User":
            return
        toks = _tokenize_alnum(node, min_len=2)
        if not toks:
            return
        self._node_tokens[node] = toks
        for tok in toks:
            if len(tok) >= 3 and tok not in QUERY_SCAN_STOPWORDS:
                self._token_to_nodes.setdefault(tok, set()).add(node)
                stem = _singularize_token(tok)
                if stem != tok and len(stem) >= 3 and stem not in QUERY_SCAN_STOPWORDS:
                    self._token_to_nodes.setdefault(stem, set()).add(node)

    def _rebuild_indexes_locked(self):
        self._node_lower_map = {}
        self._node_tokens = {}
        self._token_to_nodes = {}
        for node in self.graph.nodes():
            self._index_single_node_locked(node)
        self._invalidate_caches()

    @staticmethod
    def _canonicalize_relation(raw_rel) -> str:
        if not raw_rel:
            return ""
        clean = re.sub(r"[^A-Z0-9]+", "_", str(raw_rel).upper().strip()).strip("_")
        return CANONICAL_RELATIONS.get(clean, clean)

    def _normalize_entity(self, raw_entity: str) -> str:
        s = str(raw_entity or "").strip()
        if not s:
            return ""
        if not any(c.isascii() and c.isalnum() for c in s):
            return ""
        low = s.lower()
        if low in SELF_ENTITY_ALIASES:
            return "User"

        with self._lock:
            existing = self._node_lower_map.get(low)
            if existing is not None:
                return existing

        if "@" in s and " " not in s:
            s = re.sub(r"[^\x20-\x7E]", "", s).strip()
            if not s or "@" not in s:
                return ""
            res = s.lower()
        elif "://" in s or s.startswith("/") or "\\" in s:
            res = s
        elif " " not in s and ("_" in s or any(ch.isdigit() for ch in s) or (not s.islower() and not s.isupper())):
            res = s
        else:
            words = s.split()
            norm_words = []
            for w in words:
                w_clean = re.sub(r"[^A-Za-z0-9]", "", w)
                if w_clean.upper() in PRESERVE_UPPER_ACRONYMS:
                    norm_words.append(w.upper())
                elif any(ch.isdigit() for ch in w) or (not w.islower() and not w.isupper()):
                    norm_words.append(w)
                else:
                    norm_words.append(w.capitalize())
            res = " ".join(norm_words)

        with self._lock:
            existing_res = self._node_lower_map.get(res.lower())
            if existing_res is not None:
                return existing_res
        return res

    @staticmethod
    def _are_relations_opposite(rel_a: str, rel_b: str) -> bool:
        a_clean = LifetimeMemoryEngine._canonicalize_relation(rel_a)
        b_clean = LifetimeMemoryEngine._canonicalize_relation(rel_b)
        a_tokens = set(a_clean.split("_")) | {a_clean}
        b_tokens = set(b_clean.split("_")) | {b_clean}
        for group_1, group_2 in OPPOSITE_RELATION_PAIRS:
            if (a_tokens & group_1 and b_tokens & group_2) or (a_tokens & group_2 and b_tokens & group_1):
                return True
        return False

    def _compute_all_embeddings(self):
        nodes = list(self.graph.nodes())
        if nodes:
            with self._embed_lock:
                embeddings = self.embedder.encode(
                    nodes,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
            for node, emb in zip(nodes, embeddings):
                self.node_embeddings[node] = _to_unit_vector(emb)

        unique_relations = set()
        for _, _, data in self.graph.edges(data=True):
            if "relation" in data and data["relation"]:
                unique_relations.add(str(data["relation"]).upper())

        if unique_relations:
            rel_list = list(unique_relations)
            with self._embed_lock:
                rel_embeddings = self.embedder.encode(
                    [r.replace("_", " ") for r in rel_list],
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
            for rel, emb in zip(rel_list, rel_embeddings):
                self.relation_embeddings[rel] = _to_unit_vector(emb)

    def _get_embedding(self, text: str):
        with self._embed_lock:
            raw = self.embedder.encode(
                [str(text)],
                normalize_embeddings=True,
                show_progress_bar=False,
            )[0]
        return _to_unit_vector(raw)

    def embed(self, texts, is_query=False):
        if texts is None:
            return None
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
            if len(processed) <= _EMBED_MINI_BATCH_SIZE:
                with self._embed_lock:
                    embeddings = self.embedder.encode(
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
                    chunk_embs = self.embedder.encode(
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
            logger.error(f"LTM embed failed: {e}")
            return None

    @staticmethod
    def _is_token_match(query_str: str, target_str: str) -> bool:
        q_clean = query_str.strip().lower()
        t_clean = target_str.strip().lower()
        if not q_clean or not t_clean:
            return False
        if q_clean == t_clean:
            return True
        q_tokens = {_singularize_token(tok) for tok in _tokenize_alnum(q_clean, min_len=2)}
        t_tokens = {_singularize_token(tok) for tok in _tokenize_alnum(t_clean, min_len=2)}
        if not q_tokens or not t_tokens:
            return False
        if q_tokens == t_tokens:
            return True
        if q_tokens.issubset(t_tokens) or t_tokens.issubset(q_tokens):
            return True
        overlap = len(q_tokens & t_tokens)
        min_len = min(len(q_tokens), len(t_tokens))
        if overlap > 0 and (overlap / min_len) >= 0.70:
            return True
        return False

    def _relation_matches(self, edge_rel: str, requested_rel: str, threshold: float = 0.72) -> bool:
        if not requested_rel or str(requested_rel).strip().upper() == "ALL":
            return True
        e_rel = self._canonicalize_relation(edge_rel)
        r_rel = self._canonicalize_relation(requested_rel)
        if not e_rel:
            return False
        if e_rel == r_rel:
            return True
        if self._are_relations_opposite(e_rel, r_rel):
            return False

        e_tokens = {t for t in e_rel.split("_") if len(t) >= 3 and t not in RELATION_STOP_TOKENS}
        r_tokens = {t for t in re.split(r"[_\s]+", r_rel) if len(t) >= 3 and t not in RELATION_STOP_TOKENS}
        if e_tokens and r_tokens and (e_tokens == r_tokens or e_tokens.issubset(r_tokens) or r_tokens.issubset(e_tokens)):
            return True

        try:
            e_emb = self.relation_embeddings.get(e_rel)
            if e_emb is None:
                e_emb = self._get_embedding(e_rel.replace("_", " "))
                self.relation_embeddings[e_rel] = e_emb
            r_emb = self.relation_embeddings.get(r_rel)
            if r_emb is None:
                r_emb = self._get_embedding(r_rel.replace("_", " "))
                self.relation_embeddings[r_rel] = r_emb
            sim = _cosine_sim(e_emb, r_emb)
            return sim >= threshold
        except Exception:
            return False

    def get_all_node_names(self, limit=100):
        with self._lock:
            nodes = sorted(self.graph.degree, key=lambda x: x[1], reverse=True)
            return [n[0] for n in nodes[:limit]]

    def get_all_relations(self, limit=50):
        with self._lock:
            relations = set()
            for _, _, data in self.graph.edges(data=True):
                if not data.get("archived", False) and "relation" in data:
                    relations.add(data["relation"])
            return list(relations)[:limit]

    def _collect_core_identity_entries_locked(self, limit=5):
        if "User" not in self.graph.nodes:
            return []

        by_relation = {}
        for _, v, _, data in self.graph.out_edges("User", keys=True, data=True):
            if data.get("archived", False) or data.get("inverse_of"):
                continue
            rel = data.get("relation", "")
            if not rel or rel == "HAS_RELATION":
                continue
            weight = float(data.get("weight", 1))
            count = int(data.get("count", 1))
            score = weight * min(2.0, 1.0 + (count - 1) * 0.15)
            prev = by_relation.get(rel)
            if prev is None or score > prev[0]:
                by_relation[rel] = (score, rel, v)

        selected = []
        used_rels = set()

        for prio_rel in CORE_IDENTITY_PRIORITY:
            if prio_rel in by_relation:
                _, rel, tgt = by_relation[prio_rel]
                selected.append((rel, tgt))
                used_rels.add(rel)
                if len(selected) >= limit:
                    return selected

        remaining = [
            item for rel, item in by_relation.items()
            if rel not in used_rels and rel not in CORE_SKIP_DEFAULT_RELATIONS
        ]
        remaining.sort(key=lambda x: x[0], reverse=True)
        for _, rel, tgt in remaining:
            selected.append((rel, tgt))
            if len(selected) >= limit:
                break

        return selected

    def get_top_relations_for_user(self, limit=5):
        with self._lock:
            entries = self._collect_core_identity_entries_locked(limit=limit)
            return [f"{rel.replace('_', ' ').title()}: {tgt}" for rel, tgt in entries]

    def get_core_identity_facts(self, limit=5):
        with self._core_cache_lock:
            if self._core_identity_cache is not None and self._core_identity_cache[0] == limit:
                return list(self._core_identity_cache[1])

        with self._lock:
            entries = self._collect_core_identity_entries_locked(limit=limit)
            facts = [f"{rel.replace('_', ' ').title()}: {tgt}" for rel, tgt in entries]

        with self._core_cache_lock:
            self._core_identity_cache = (limit, tuple(facts))
        return facts

    def get_core_identity_block(self, limit=5) -> str:
        facts = self.get_core_identity_facts(limit=limit)
        if not facts:
            return ""
        lines = ["[LTM_KNOWN_FACTS]"]
        for fact in facts:
            lines.append(f"- {fact}")
        return "\n".join(lines)

    def get_query_relevant_facts(self, query_text: str, limit: int = 5, exclude_relations=None):
        clean_q = (query_text or "").strip()
        if not clean_q:
            return []

        q_tokens = _tokenize_alnum(clean_q, min_len=3)
        if not q_tokens:
            return []

        q_token_set = set(q_tokens)
        q_stem_set = {_singularize_token(t) for t in q_tokens}
        q_all = q_token_set | q_stem_set
        q_non_stop = {t for t in q_all if t not in QUERY_SCAN_STOPWORDS}

        excluded = set(exclude_relations or ())
        today = datetime.now().date()
        scored_facts = []
        seen_edge_keys = set()

        with self._lock:
            if self.graph.number_of_edges() == 0:
                return []

            matched_nodes = {}
            for tok in q_non_stop:
                direct_nodes = self._token_to_nodes.get(tok)
                if direct_nodes:
                    for node in direct_nodes:
                        matched_nodes[node] = matched_nodes.get(node, 0.0) + 1.0

            if len(self._node_tokens) <= 600 and q_non_stop:
                for node, n_toks in self._node_tokens.items():
                    if node in matched_nodes:
                        continue
                    for nt in n_toks:
                        if len(nt) < 4 or nt in QUERY_SCAN_STOPWORDS:
                            continue
                        for qt in q_non_stop:
                            if len(qt) < 4:
                                continue
                            if abs(len(qt) - len(nt)) <= 2 and difflib.SequenceMatcher(None, qt, nt).ratio() >= 0.86:
                                matched_nodes[node] = max(matched_nodes.get(node, 0.0), 0.85)
                                break
                        if node in matched_nodes:
                            break

            valid_nodes = []
            for node, hit_count in matched_nodes.items():
                n_toks = self._node_tokens.get(node) or []
                distinctive = [t for t in n_toks if len(t) >= 3 and t not in QUERY_SCAN_STOPWORDS]
                if not distinctive:
                    continue
                if len(distinctive) == 1:
                    valid_nodes.append((node, hit_count + 1.0))
                else:
                    first_tok = distinctive[0]
                    first_hit = first_tok in q_non_stop or _singularize_token(first_tok) in q_non_stop
                    if hit_count >= 2 or (first_hit and len(first_tok) >= 4):
                        valid_nodes.append((node, hit_count + (0.6 if first_hit else 0.0)))

            valid_nodes.sort(key=lambda x: x[1], reverse=True)

            def _score_edge(u, v, data, base_boost):
                if data.get("archived", False):
                    return
                if data.get("inverse_of") and u != "User":
                    return
                rel = data.get("relation", "")
                if not rel or rel == "HAS_RELATION":
                    return
                if u == "User" and rel in excluded:
                    return
                ek = (u, rel, v)
                if ek in seen_edge_keys:
                    return
                seen_edge_keys.add(ek)

                weight = float(data.get("weight", 1))
                count = int(data.get("count", 1))
                last_seen = data.get("last_seen", data.get("date", ""))
                days_diff = 0
                if last_seen:
                    try:
                        days_diff = (today - datetime.strptime(last_seen, "%Y-%m-%d").date()).days
                    except Exception:
                        pass
                time_penalty = 0.6 if days_diff > 180 else 1.0
                count_boost = min(1.0 + (count - 1) * 0.15, 2.0)
                final_score = base_boost * weight * count_boost * time_penalty
                if u == "User":
                    fact_str = f"{rel.replace('_', ' ').title()}: {v}"
                else:
                    fact_str = f"[{u}] --({rel})--> [{v}]"
                scored_facts.append((final_score, fact_str))

            for node, node_score in valid_nodes[:4]:
                for u, v, data in self.graph.out_edges(node, data=True):
                    _score_edge(u, v, data, 2.0 + node_score)
                for u, v, data in self.graph.in_edges(node, data=True):
                    _score_edge(u, v, data, 1.5 + node_score)

            if "User" in self.graph.nodes:
                triggered_rels = set()
                for rel, trigger_words in QUERY_RELATION_TRIGGERS.items():
                    if q_all & trigger_words:
                        triggered_rels.add(rel)

                if triggered_rels:
                    for u, v, data in self.graph.out_edges("User", data=True):
                        if data.get("archived", False) or data.get("inverse_of"):
                            continue
                        rel = data.get("relation", "")
                        if rel in triggered_rels:
                            _score_edge(u, v, data, 2.2)

        scored_facts.sort(key=lambda x: x[0], reverse=True)
        unique_facts = []
        seen_texts = set()
        for _, text in scored_facts:
            if text not in seen_texts:
                seen_texts.add(text)
                unique_facts.append(text)
                if len(unique_facts) >= limit:
                    break
        return unique_facts

    def _deduplicate_relation(self, rel, threshold=0.85):
        if not rel:
            return rel
        rel = self._canonicalize_relation(rel)
        if not rel:
            return rel

        with self._lock:
            if rel in self.relation_embeddings or rel in SINGULAR_RELATIONS or rel in MULTI_VALUE_RELATIONS:
                if rel not in self.relation_embeddings:
                    self.relation_embeddings[rel] = self._get_embedding(rel.replace("_", " "))
                return rel

            rel_emb = self._get_embedding(rel.replace("_", " "))
            best_match = None
            best_sim = -1.0

            for ex_rel, ex_emb in self.relation_embeddings.items():
                if self._are_relations_opposite(rel, ex_rel):
                    continue
                sim = _cosine_sim(rel_emb, ex_emb)
                if sim > best_sim:
                    best_sim = sim
                    best_match = ex_rel

            if best_match and best_sim >= threshold:
                logger.info(f"LTM Semantic Deduplication: Merged '{rel}' -> '{best_match}' (Sim: {best_sim:.2f})")
                return best_match

            self.relation_embeddings[rel] = rel_emb
            return rel

    def _load_graph(self):
        if self.db_path.exists():
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                loaded_g = nx.node_link_graph(data)
                if isinstance(loaded_g, nx.MultiDiGraph):
                    self.graph = loaded_g
                else:
                    self.graph = nx.MultiDiGraph()
                    for n, n_data in loaded_g.nodes(data=True):
                        self.graph.add_node(n, **(n_data or {}))
                    for u, v, e_data in loaded_g.edges(data=True):
                        rel_key = str((e_data or {}).get("relation", "RELATES_TO")).upper()
                        self.graph.add_edge(u, v, key=rel_key, **(e_data or {}))
            except Exception as e:
                logger.error(f"Error loading graph: {e}")
                self.graph = nx.MultiDiGraph()
        else:
            self.graph = nx.MultiDiGraph()

        with self._lock:
            self._rebuild_indexes_locked()
        self._compute_all_embeddings()

    def _save_graph(self):
        with self._lock:
            try:
                tmp_path = self.db_path.with_suffix(".json.tmp")
                data = nx.node_link_data(self.graph)
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                os.replace(tmp_path, self.db_path)
            except Exception as e:
                logger.error(f"Error saving graph: {e}")

    def _start_auto_cleanup(self):
        def cleanup_loop():
            while True:
                time.sleep(86400)
                self._archive_old_edges()

        threading.Thread(target=cleanup_loop, daemon=True).start()

    def _archive_old_edges(self):
        with self._lock:
            now = datetime.now()
            archived_any = False
            for _, _, _, data in self.graph.edges(keys=True, data=True):
                if data.get("archived", False):
                    continue
                last_seen = data.get("last_seen")
                if last_seen:
                    try:
                        last_date = datetime.strptime(last_seen, "%Y-%m-%d")
                        if (now - last_date).days > 365:
                            data["archived"] = True
                            archived_any = True
                    except Exception as e:
                        logger.error(f"Date parse error in archive: {e}")
            if archived_any:
                self._invalidate_caches()
                self._save_graph()

    def _upsert_single_edge(self, src: str, rel: str, tgt: str, date_str: str, metadata=None, inverse_of: str = None):
        if self.graph.has_edge(src, tgt, key="HAS_RELATION") and rel != "HAS_RELATION":
            self.graph.remove_edge(src, tgt, key="HAS_RELATION")

        if self.graph.has_edge(src, tgt, key=rel):
            edge_data = self.graph.edges[src, tgt, rel]
            edge_data["weight"] = edge_data.get("weight", 1) + 1
            edge_data["count"] = edge_data.get("count", 1) + 1
            edge_data["last_seen"] = date_str
            if metadata:
                edge_data["metadata"] = metadata
            if inverse_of:
                edge_data["inverse_of"] = inverse_of
            if "first_seen" not in edge_data:
                edge_data["first_seen"] = date_str
            edge_data.pop("archived", None)
        else:
            edge_attrs = {
                "relation": rel,
                "date": date_str,
                "weight": 1,
                "count": 1,
                "first_seen": date_str,
                "last_seen": date_str,
                "metadata": metadata,
            }
            if inverse_of:
                edge_attrs["inverse_of"] = inverse_of
            self.graph.add_edge(src, tgt, key=rel, **edge_attrs)

    def record_triplet(
        self,
        source,
        relation,
        target,
        date_str=None,
        metadata=None,
        inverse=None,
        is_singular: bool = False,
        replace_existing: bool = False,
    ):
        if not source or not relation or not target:
            return

        src = self._normalize_entity(source)
        tgt = self._normalize_entity(target)
        rel = self._deduplicate_relation(str(relation).strip())

        if not src or not rel or not tgt or src.lower() == tgt.lower():
            return

        date_str = date_str or datetime.now().strftime("%Y-%m-%d")
        singular_flag = bool(
            replace_existing
            or (rel in SINGULAR_RELATIONS)
            or (bool(is_singular) and rel not in MULTI_VALUE_RELATIONS)
        )

        with self._lock:
            if src not in self.node_embeddings:
                self.node_embeddings[src] = self._get_embedding(src)
            if tgt not in self.node_embeddings:
                self.node_embeddings[tgt] = self._get_embedding(tgt)

            if singular_flag and self.graph.has_node(src):
                for _, old_tgt, _, old_data in list(self.graph.out_edges(src, keys=True, data=True)):
                    if old_tgt != tgt and old_data.get("relation") == rel and not old_data.get("archived", False):
                        old_data["archived"] = True
                        logger.info(
                            f"LTM Conflict Resolved: Archived outdated [{src}] --({rel})--> [{old_tgt}] in favor of [{tgt}]"
                        )
                        if self.graph.has_node(old_tgt):
                            for _, inv_v, _, inv_data in list(self.graph.out_edges(old_tgt, keys=True, data=True)):
                                if inv_v == src and not inv_data.get("archived", False):
                                    if inv_data.get("inverse_of") == rel or len(self.graph[old_tgt][src]) == 1:
                                        inv_data["archived"] = True

            self._upsert_single_edge(src, rel, tgt, date_str, metadata=metadata)
            self._index_single_node_locked(src)
            self._index_single_node_locked(tgt)

            if inverse and isinstance(inverse, dict):
                inv_tgt_raw = inverse.get("target") or src
                inv_tgt = self._normalize_entity(inv_tgt_raw)
                inv_rel = self._deduplicate_relation(str(inverse.get("relation", "")).strip())

                if inv_rel and inv_tgt and tgt.lower() != inv_tgt.lower():
                    if inv_tgt not in self.node_embeddings:
                        self.node_embeddings[inv_tgt] = self._get_embedding(inv_tgt)
                    self._upsert_single_edge(
                        tgt,
                        inv_rel,
                        inv_tgt,
                        date_str,
                        metadata=metadata,
                        inverse_of=rel,
                    )
                    self._index_single_node_locked(inv_tgt)

            self._invalidate_caches()

        self._save_graph()

    def _find_matching_nodes(self, entity_str: str, threshold: float = 0.72, max_matches: int = 5):
        raw_clean = str(entity_str or "").strip()
        if not raw_clean:
            return []

        ent_clean = self._normalize_entity(raw_clean)
        if not ent_clean:
            return []

        ent_low = ent_clean.lower()
        exact = self._node_lower_map.get(ent_low)
        if exact is not None and exact in self.graph.nodes:
            return [exact]

        q_tokens = _tokenize_alnum(ent_clean, min_len=2)
        q_stems = {_singularize_token(t) for t in q_tokens}
        matched = {}

        for node in self.graph.nodes():
            n_low = node.lower()
            if n_low == ent_low:
                return [node]

            if len(ent_low) >= 3 and (ent_low in n_low or n_low in ent_low):
                shorter = min(len(ent_low), len(n_low))
                longer = max(len(ent_low), len(n_low))
                if ent_low in n_low and re.search(rf"(?:^|\b){re.escape(ent_low)}", n_low):
                    matched[node] = max(matched.get(node, 0.0), 0.94 + 0.04 * (shorter / longer))
                elif (shorter / longer) >= 0.50:
                    matched[node] = max(matched.get(node, 0.0), 0.90 + 0.04 * (shorter / longer))

            if q_stems:
                n_toks = self._node_tokens.get(node) or _tokenize_alnum(node, min_len=2)
                n_stems = {_singularize_token(t) for t in n_toks}
                if n_stems:
                    if q_stems.issubset(n_stems):
                        matched[node] = max(matched.get(node, 0.0), 0.93 + 0.04 * (len(q_stems) / len(n_stems)))
                    elif n_stems.issubset(q_stems):
                        matched[node] = max(matched.get(node, 0.0), 0.91 + 0.04 * (len(n_stems) / len(q_stems)))
                    else:
                        overlap = len(q_stems & n_stems)
                        min_s = min(len(q_stems), len(n_stems))
                        if overlap > 0 and (overlap / min_s) >= 0.70:
                            matched[node] = max(matched.get(node, 0.0), 0.88 + 0.05 * (overlap / max(len(q_stems), len(n_stems))))

        if matched:
            ranked = sorted(matched.items(), key=lambda x: x[1], reverse=True)
            return [m[0] for m in ranked[:max_matches]]

        for node in self.graph.nodes():
            if node == "User":
                continue
            n_low = node.lower()
            full_ratio = difflib.SequenceMatcher(None, ent_low, n_low).ratio()
            if full_ratio >= 0.84:
                matched[node] = max(matched.get(node, 0.0), 0.82 + 0.10 * full_ratio)
                continue
            if len(q_tokens) == 1 and len(q_tokens[0]) >= 4:
                n_toks = self._node_tokens.get(node) or _tokenize_alnum(node, min_len=3)
                for nt in n_toks:
                    if len(nt) >= 4 and abs(len(nt) - len(q_tokens[0])) <= 2:
                        tok_ratio = difflib.SequenceMatcher(None, q_tokens[0], nt).ratio()
                        if tok_ratio >= 0.84:
                            matched[node] = max(matched.get(node, 0.0), 0.80 + 0.10 * tok_ratio)
                            break

        if matched:
            ranked = sorted(matched.items(), key=lambda x: x[1], reverse=True)
            return [m[0] for m in ranked[:max_matches]]

        try:
            ent_emb = self._get_embedding(ent_clean)
        except Exception:
            return []

        for node, node_emb in self.node_embeddings.items():
            if node == "User" or node not in self.graph.nodes:
                continue
            sim = _cosine_sim(ent_emb, node_emb)
            if sim >= threshold:
                matched[node] = sim

        ranked = sorted(matched.items(), key=lambda x: x[1], reverse=True)
        return [m[0] for m in ranked[:max_matches]]

    def search_lifetime_memory(self, queries, top_k=5, threshold=0.72):
        if not queries:
            return "Observation: Query empty."

        query_items = []
        if isinstance(queries, str):
            query_items.append({"entity": queries.strip(), "relation": ""})
        elif isinstance(queries, list):
            for q in queries:
                if isinstance(q, dict):
                    ent = str(q.get("entity") or "").strip()
                    rel = str(q.get("relation") or "").strip()
                    if ent or rel:
                        query_items.append({"entity": ent, "relation": rel})
                elif str(q).strip():
                    query_items.append({"entity": str(q).strip(), "relation": ""})

        if not query_items:
            return "Observation: No clear entities provided."

        has_non_user_entity = any(
            self._normalize_entity(item["entity"]) != "User" and item["entity"] != ""
            for item in query_items
        )

        results = []
        today = datetime.now().date()
        is_full_user_profile = False

        with self._lock:
            for item in query_items:
                ent = item["entity"]
                req_rel = item["relation"]
                norm_ent = self._normalize_entity(ent) if ent else ""
                is_all_rel = req_rel.strip().upper() == "ALL"

                if norm_ent == "User" and not req_rel and has_non_user_entity:
                    continue

                if norm_ent == "User" and (not req_rel or is_all_rel):
                    is_full_user_profile = True
                    candidate_edges = []
                    two_hop_targets = []
                    if "User" in self.graph.nodes:
                        for u, v, data in self.graph.out_edges("User", data=True):
                            if not data.get("inverse_of"):
                                candidate_edges.append((u, v, data))
                                if (
                                    not data.get("archived", False)
                                    and data.get("relation") in TWO_HOP_PROFILE_RELATIONS
                                    and v != "User"
                                    and v not in two_hop_targets
                                ):
                                    two_hop_targets.append(v)
                    for rel_node in two_hop_targets[:6]:
                        added_for_node = 0
                        for u2, v2, data2 in self.graph.out_edges(rel_node, data=True):
                            if data2.get("archived", False) or data2.get("inverse_of") or v2 == "User":
                                continue
                            candidate_edges.append((u2, v2, data2))
                            added_for_node += 1
                            if added_for_node >= 2:
                                break
                else:
                    matched_nodes = self._find_matching_nodes(ent, threshold=threshold) if ent else []
                    candidate_edges = []

                    if matched_nodes:
                        for m_node in matched_nodes:
                            for u, v, data in self.graph.out_edges(m_node, data=True):
                                candidate_edges.append((u, v, data))
                            for u, v, data in self.graph.in_edges(m_node, data=True):
                                candidate_edges.append((u, v, data))
                    elif not ent and req_rel:
                        for u, v, data in self.graph.edges(data=True):
                            candidate_edges.append((u, v, data))
                    elif ent and not req_rel:
                        for u, v, data in self.graph.edges(data=True):
                            if self._relation_matches(data.get("relation", ""), ent, threshold=0.78):
                                candidate_edges.append((u, v, data))

                effective_rel = "" if is_all_rel else req_rel

                for u, v, data in candidate_edges:
                    if data.get("archived", False):
                        continue

                    edge_rel = data.get("relation", "RELATES_TO")

                    if effective_rel and not self._relation_matches(edge_rel, effective_rel, threshold=0.72):
                        continue

                    weight = float(data.get("weight", 1))
                    count = int(data.get("count", 1))
                    last_seen = data.get("last_seen", data.get("date", ""))
                    metadata = data.get("metadata") or {}
                    source_msg = metadata.get("source_message", "")

                    days_diff = 0
                    if last_seen:
                        try:
                            last_date = datetime.strptime(last_seen, "%Y-%m-%d").date()
                            days_diff = (today - last_date).days
                        except Exception:
                            pass

                    time_penalty = 0.5 if days_diff > 180 else 1.0
                    count_boost = min(1.0 + (count - 1) * 0.15, 2.0)
                    rel_boost = 2.0 if (effective_rel and self._relation_matches(edge_rel, effective_rel, threshold=0.78)) else 1.0

                    adjusted_weight = weight * time_penalty * count_boost * rel_boost

                    res_text = f"[{u}] --({edge_rel})--> [{v}]"
                    if source_msg:
                        res_text += f" (Context: {source_msg})"

                    results.append({
                        "text": res_text,
                        "weight": adjusted_weight,
                    })

        if not results:
            return "Observation: Found nothing in Graph Memory for these entities/relations."

        results.sort(key=lambda x: x["weight"], reverse=True)
        unique = []
        seen = set()
        for r in results:
            if r["text"] not in seen:
                seen.add(r["text"])
                unique.append(r["text"])

        if is_full_user_profile:
            max_items = 24
        else:
            max_items = 10 if len(query_items) == 1 else 14
        res_str = "\n".join(unique[:max_items])
        return f"Observation: Found relations in Graph Memory:\n{res_str}"


ltm_engine = LifetimeMemoryEngine()
