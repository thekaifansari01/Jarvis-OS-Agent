from pathlib import Path

from core.brain.Memory.MemoryStore import UnifiedMemoryStore, memory_store

_CORE_RELATIONS = {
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
    "HAS_EMAIL",
    "HAS_PHONE",
}

_SINGULAR_RELATIONS = {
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

_RELATION_SENTENCE_TEMPLATES = {
    "HAS_NAME": "{src}'s name is {tgt}.",
    "LIVES_IN": "{src} lives in {tgt}.",
    "HAS_AGE": "{src} is {tgt} years old.",
    "DOB": "{src}'s date of birth is {tgt}.",
    "FATHER": "{src}'s father is {tgt}.",
    "MOTHER": "{src}'s mother is {tgt}.",
    "BROTHER": "{src}'s brother is {tgt}.",
    "SISTER": "{src}'s sister is {tgt}.",
    "SPOUSE": "{src}'s spouse is {tgt}.",
    "HAS_FRIEND": "{src}'s friend is {tgt}.",
    "WORKS_AT": "{src} works at {tgt}.",
    "WORKS_AS": "{src} works as {tgt}.",
    "COLLEGE": "{src} studies at {tgt}.",
    "DEGREE": "{src} is pursuing {tgt}.",
    "DEVELOPS": "{src} develops {tgt}.",
    "HAS_PHONE": "{src}'s phone number is {tgt}.",
    "HAS_EMAIL": "{src}'s email address is {tgt}.",
    "USES_LAPTOP": "{src} uses laptop {tgt}.",
    "HAS_DEVICE": "{src} uses device {tgt}.",
    "LIKES": "{src} likes {tgt}.",
    "DISLIKES": "{src} dislikes {tgt}.",
}


class _GraphCompatProxy:
    def __init__(self, store: UnifiedMemoryStore):
        self._store = store

    def number_of_edges(self) -> int:
        return len(self._store.get_active_records(kind="fact"))

    def nodes(self):
        return self._store.get_all_entity_names(limit=500)


class LifetimeMemoryEngine:
    def __init__(
        self,
        db_path=None,
        embedder=None,
        start_cleanup=False,
        store: UnifiedMemoryStore = None,
    ):
        if store is not None:
            self._store = store
            if store is memory_store:
                self._store.preload_embedder()
        elif db_path is not None or embedder is not None:
            target = Path(db_path).with_name("memories.jsonl") if db_path else "Data/jarvis_memory/memories.jsonl"
            self._store = UnifiedMemoryStore(store_path=target, embedder=embedder)
        else:
            self._store = memory_store
            self._store.preload_embedder()
        self.graph = _GraphCompatProxy(self._store)

    @property
    def embedder(self):
        return self._store.embedder

    def _get_embedding(self, text: str):
        return self._store._get_embedding(text)

    def embed(self, texts, is_query=False):
        return self._store.embed(texts, is_query=is_query)

    def _save_graph(self):
        self._store.save()

    @staticmethod
    def _triplet_to_sentence(source: str, relation: str, target: str) -> str:
        rel_up = str(relation or "").strip().upper().replace(" ", "_")
        src = str(source or "User").strip()
        tgt = str(target or "").strip()
        tpl = _RELATION_SENTENCE_TEMPLATES.get(rel_up)
        if tpl:
            return tpl.format(src=src, tgt=tgt)
        pretty_rel = rel_up.replace("_", " ").lower()
        return f"{src} {pretty_rel} {tgt}."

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
        src = str(source).strip()
        rel = str(relation).strip().upper()
        tgt = str(target).strip()
        sentence = self._triplet_to_sentence(src, rel, tgt)
        entities = [src, tgt] if src.lower() != tgt.lower() else [src]
        tier = "core" if (src.lower() == "user" and rel in _CORE_RELATIONS) else "contextual"
        meta = metadata if isinstance(metadata, dict) else {}
        conf = float(meta.get("confidence", 0.90))
        src_msg = str(meta.get("source_message") or "")

        if replace_existing or rel in _SINGULAR_RELATIONS:
            candidates, cand_emb = self._store.find_reconcile_candidates(
                sentence,
                kind="fact",
                entities=entities,
                max_candidates=3,
            )
            if candidates and candidates[0]["similarity"] >= 0.68:
                self._store.replace_memory(
                    target_id=candidates[0]["id"],
                    text=sentence,
                    kind="fact",
                    tier=tier,
                    entities=entities,
                    confidence=conf,
                    source_message=src_msg,
                    embedding=cand_emb,
                )
                return

        self._store.add_memory(
            text=sentence,
            kind="fact",
            tier=tier,
            entities=entities,
            confidence=conf,
            source_message=src_msg,
        )

    def search_lifetime_memory(self, queries, top_k=12, threshold=0.48) -> str:
        if not queries:
            return "Observation: Query empty."
        if isinstance(queries, str):
            return self._store.search_memory(query=queries, kind="fact", limit=top_k)
        if isinstance(queries, list):
            parts = []
            for item in queries:
                if isinstance(item, dict):
                    ent = str(item.get("entity") or "").strip()
                    rel = str(item.get("relation") or "").strip()
                    if ent.lower() == "user" and (not rel or rel.upper() == "ALL"):
                        return self._store.search_memory(query="all", kind="fact", limit=max(top_k, 20))
                    q_piece = f"{ent} {rel.replace('_', ' ')}".strip()
                    if q_piece:
                        parts.append(q_piece)
                elif str(item).strip():
                    parts.append(str(item).strip())
            if not parts:
                return "Observation: No clear entities provided."
            combined = " ".join(parts)
            return self._store.search_memory(query=combined, kind="fact", limit=top_k)
        return "Observation: No clear entities provided."

    def get_all_node_names(self, limit=100):
        return self._store.get_all_entity_names(limit=limit)

    def get_all_relations(self, limit=50):
        return []

    def get_top_relations_for_user(self, limit=5):
        core = self._store.get_core_context_details(max_facts=limit, max_prefs=0)
        return [txt for _, txt in core["core_facts"]]

    def get_core_identity_facts(self, limit=5):
        return self.get_top_relations_for_user(limit=limit)

    def get_core_identity_block(self, limit=5) -> str:
        facts = self.get_core_identity_facts(limit=limit)
        if not facts:
            return ""
        return "\n".join(["[LTM_KNOWN_FACTS]"] + [f"- {f}" for f in facts])

    def get_query_relevant_facts(self, query_text: str, limit: int = 5, exclude_relations=None):
        det = self._store.get_fast_context_details(query_text=query_text)
        block = det["facts_block"]
        if not block:
            return []
        return [ln[2:] for ln in block.splitlines()[1:limit + 1] if ln.startswith("- ")]

    def shutdown(self):
        self._store.shutdown()


ltm_engine = LifetimeMemoryEngine(store=memory_store)
