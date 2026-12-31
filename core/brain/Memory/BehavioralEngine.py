from pathlib import Path

from core.brain.Memory.MemoryStore import UnifiedMemoryStore, memory_store


class BehavioralPatternEngine:
    def __init__(self, memory_dir=None, embed_fn=None, store: UnifiedMemoryStore = None):
        if store is not None:
            self._store = store
        elif memory_dir is not None or embed_fn is not None:
            target = Path(memory_dir) / "memories.jsonl" if memory_dir else "Data/jarvis_memory/memories.jsonl"
            self._store = UnifiedMemoryStore(store_path=target, embed_fn=embed_fn)
        else:
            self._store = memory_store

    @property
    def patterns(self) -> list:
        out = []
        for rec in self._store.get_active_records(kind="preference"):
            out.append({
                "id": rec["id"],
                "type": "preference",
                "scope": "global" if rec.get("tier") == "core" else "contextual",
                "domain": "general",
                "topic": "",
                "raw_statement": rec.get("source_message", ""),
                "meaning": rec.get("text", ""),
                "confidence": rec.get("confidence", 0.85),
                "evidence_count": rec.get("evidence_count", 1),
                "active": True,
                "first_mentioned": rec.get("created_at", ""),
                "last_mentioned": rec.get("updated_at", ""),
            })
        return out

    def get_active_patterns_summary(self, limit: int = 25) -> str:
        items = self._store.get_active_records(kind="preference")
        if not items:
            return "None"
        lines = [f"{r['id']} | {r['tier']} | {r['text']}" for r in items[:limit]]
        return "\n".join(lines)

    def _upsert_pattern(self, new_pattern: dict) -> dict:
        if not isinstance(new_pattern, dict):
            return {"status": "rejected", "id": "", "active": False, "reason": "invalid_payload"}
        meaning = str(new_pattern.get("meaning") or new_pattern.get("text") or "").strip()
        raw = str(new_pattern.get("raw_statement") or new_pattern.get("source_message") or "").strip()
        try:
            conf = float(new_pattern.get("confidence", 0.85))
        except (ValueError, TypeError):
            conf = 0.0
        if not meaning or conf < 0.65:
            return {"status": "rejected", "id": "", "active": False, "reason": "low_confidence"}

        scope = str(new_pattern.get("scope") or "").strip().lower()
        tier = "core" if scope == "global" or str(new_pattern.get("tier") or "").lower() == "core" else "contextual"
        action = str(new_pattern.get("action") or "ADD").strip().upper()
        target_id = str(new_pattern.get("target_id") or "").strip()

        if action == "REINFORCE" and target_id:
            res = self._store.reinforce_memory(target_id, text=meaning, confidence=conf, tier=tier, source_message=raw)
            if res:
                return {"status": "reinforced", "id": res["id"], "active": True, "reason": ""}
        if action == "SUPERSEDE" and target_id:
            res = self._store.replace_memory(
                target_id=target_id,
                text=meaning,
                kind="preference",
                tier=tier,
                entities=["User"],
                confidence=conf,
                source_message=raw,
            )
            if res:
                return {"status": "superseded", "id": res["id"], "active": True, "reason": ""}

        res = self._store.add_memory(
            text=meaning,
            kind="preference",
            tier=tier,
            entities=["User"],
            confidence=conf,
            source_message=raw,
        )
        return {"status": "active_new", "id": res.get("id", ""), "active": True, "reason": ""}

    def format_fast_ephemeral_details(self, current_command: str = "", english_query: str = "", domains=None) -> dict:
        det = self._store.get_fast_context_details(query_text=current_command, english_query=english_query)
        return {
            "block": det["prefs_block"],
            "total": det["beh_total"],
            "global_count": det["beh_global"],
            "ctx_count": det["beh_ctx"],
            "top_sim": det["top_sim"],
        }

    def format_fast_ephemeral_block(self, current_command: str = "", english_query: str = "", domains=None) -> tuple:
        det = self.format_fast_ephemeral_details(current_command=current_command, english_query=english_query, domains=domains)
        return det["block"], det["total"], det["top_sim"]

    def format_ephemeral_details(
        self,
        current_command: str = "",
        mode: str = "agentic",
        recent_context: str = "",
        english_query: str = "",
        domain: str = "",
        domains=None,
    ) -> dict:
        dom_list = list(domains or [])
        if domain and domain not in dom_list:
            dom_list.append(domain)
        det = self._store.get_agentic_context_details(
            query_text=current_command,
            english_query=english_query,
            domains=dom_list,
        )
        return {
            "block": det["prefs_block"],
            "total": det["beh_total"],
            "global_count": det["beh_global"],
            "ctx_count": det["beh_ctx"],
            "top_sim": det["top_sim"],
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
        det = self.format_ephemeral_details(
            current_command=current_command,
            mode=mode,
            recent_context=recent_context,
            english_query=english_query,
            domain=domain,
            domains=domains,
        )
        return det["block"], det["total"], det["top_sim"]

    def format_ephemeral_block(
        self,
        current_command: str = "",
        mode: str = "agentic",
        recent_context: str = "",
        english_query: str = "",
        domain: str = "",
        domains=None,
    ) -> str:
        det = self.format_ephemeral_details(
            current_command=current_command,
            mode=mode,
            recent_context=recent_context,
            english_query=english_query,
            domain=domain,
            domains=domains,
        )
        return det["block"]

    def search_patterns(self, query: str = "", domain: str = "", include_candidates: bool = False, limit: int = 12) -> str:
        return self._store.search_memory(query=query or "all", kind="preference", limit=limit)

    def get_all_patterns(self) -> list:
        return self.patterns

    def get_stats(self) -> dict:
        stats = self._store.get_stats()
        prefs = self._store.get_active_records(kind="preference")
        core_cnt = sum(1 for r in prefs if r.get("tier") == "core")
        reinforced = sum(1 for r in prefs if int(r.get("evidence_count", 1)) >= 2)
        return {
            "total_patterns": len(prefs),
            "active_patterns": len(prefs),
            "global_patterns": core_cnt,
            "contextual_patterns": max(0, len(prefs) - core_cnt),
            "reinforced_patterns": reinforced,
            "file_path": stats["file_path"],
        }

    def clear_all(self):
        self._store.clear_all()

    def shutdown(self):
        self._store.shutdown()


behavioral_pattern_engine = BehavioralPatternEngine(store=memory_store)
