import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import core.brain.Memory.BehavioralEngine as beh_mod
import core.brain.Memory.LifetimeMemory as ltm_mod
import core.brain.Memory.MemoryStore as store_mod
import core.brain.Processor.FastBrain as fast_mod
from core.brain.Memory.BehavioralEngine import BehavioralPatternEngine
from core.brain.Memory.LifetimeMemory import LifetimeMemoryEngine
from core.brain.Memory.Memory import ContextMemory
from core.brain.Memory.MemoryStore import UnifiedMemoryStore
from core.brain.Processor.AgenticBrain import _execute_memory_action_local
from core.brain.Processor.FastBrain import build_fast_brain_context, fetch_from_groq
from core.brain.Processor.Processor import (
    GenericSemanticRouter,
    _classify_local_route_confident,
    _infer_local_intent_type,
)


class _FakeSequentialCompletions:
    def __init__(self, responses, call_log):
        self._responses = list(responses)
        self._call_log = call_log

    def create(self, **kwargs):
        self._call_log.append(kwargs)
        if not self._responses:
            payload = {"memories": []}
        else:
            payload = self._responses.pop(0)
        if isinstance(payload, Exception):
            raise payload
        content = payload if isinstance(payload, str) else json.dumps(payload)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


class _FakeSequentialClient:
    def __init__(self, responses):
        self.call_log = []
        self.chat = SimpleNamespace(
            completions=_FakeSequentialCompletions(responses, self.call_log)
        )


@pytest.fixture(scope="session")
def shared_embedder():
    return store_mod.memory_store.embedder


@pytest.fixture
def isolated_env(tmp_path, shared_embedder, monkeypatch):
    embed_counter = {"count": 0}

    store = UnifiedMemoryStore(
        store_path=tmp_path / "memories.jsonl",
        embedder=shared_embedder,
    )
    orig_embed = store.embed

    def _counting_embed(texts, is_query=False):
        embed_counter["count"] += 1
        return orig_embed(texts, is_query=is_query)

    monkeypatch.setattr(store, "embed", _counting_embed)

    ltm = LifetimeMemoryEngine(store=store)
    beh = BehavioralPatternEngine(store=store)

    monkeypatch.setattr(store_mod, "memory_store", store)
    monkeypatch.setattr(ltm_mod, "ltm_engine", ltm)
    monkeypatch.setattr(beh_mod, "behavioral_pattern_engine", beh)

    mem = ContextMemory(memory_path=tmp_path)
    mem.ltm_client = None
    mem.summary_client = None
    mem._net_info_cache["ssid"] = "TestWiFi"
    mem._net_info_expiry["ssid"] = time.time() + 600
    mem._net_info_cache["ip"] = "127.0.0.1"
    mem._net_info_expiry["ip"] = time.time() + 600

    return SimpleNamespace(
        store=store,
        ltm=ltm,
        beh=beh,
        mem=mem,
        embed_counter=embed_counter,
        tmp_path=tmp_path,
    )


def test_store_add_dedupe_reinforce_and_persistence(isolated_env, shared_embedder):
    store = isolated_env.store

    rec1 = store.add_memory(
        text="User's name is Kaif Ansari.",
        kind="fact",
        tier="core",
        entities=["User", "Kaif Ansari"],
        confidence=0.95,
    )
    rec2 = store.add_memory(
        text="User's name is Kaif Ansari.",
        kind="fact",
        tier="core",
        entities=["User", "Kaif Ansari"],
        confidence=0.96,
    )
    assert rec1["id"] == rec2["id"]
    assert rec2["evidence_count"] == 2

    reloaded = UnifiedMemoryStore(
        store_path=isolated_env.tmp_path / "memories.jsonl",
        embedder=shared_embedder,
    )
    active = reloaded.get_active_records()
    assert len(active) == 1
    assert active[0]["text"] == "User's name is Kaif Ansari."
    assert active[0]["evidence_count"] == 2


def test_store_replace_is_immutable_and_soft_archives(isolated_env):
    store = isolated_env.store

    old_rec = store.add_memory(
        text="User prefers dark mode for UI.",
        kind="preference",
        tier="core",
        entities=["User"],
        confidence=0.95,
    )
    new_rec = store.replace_memory(
        target_id=old_rec["id"],
        text="User prefers light mode for UI.",
        kind="preference",
        tier="core",
        entities=["User"],
        confidence=0.96,
    )

    active = store.get_active_records(kind="preference")
    assert len(active) == 1
    assert active[0]["id"] == new_rec["id"]
    assert "light mode" in active[0]["text"].lower()

    stats = store.get_stats()
    assert stats["active_records"] == 1
    assert stats["superseded_records"] == 1
    archived_item = next(r for r in store.records if r["id"] == old_rec["id"])
    assert archived_item["status"] == "superseded"
    assert archived_item["superseded_by"] == new_rec["id"]


def test_store_search_broad_partial_and_fuzzy_stt(isolated_env):
    store = isolated_env.store
    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])
    store.add_memory("User lives in Muzaffarnagar.", kind="fact", tier="core", entities=["User", "Muzaffarnagar"])
    store.add_memory("User's friend Sahil Ali has phone number 9876543210.", kind="fact", tier="contextual", entities=["User", "Sahil Ali"])
    store.add_memory("User wants zero inline comments in code.", kind="preference", tier="core", entities=["User"])

    broad = store.search_memory("all", kind="all")
    assert "Kaif Ansari" in broad
    assert "Sahil Ali" in broad
    assert "zero inline comments" in broad

    partial = store.search_memory("Sahil", kind="fact")
    assert "9876543210" in partial

    fuzzy = store.search_memory("Muzafarnagar", kind="fact")
    assert "Muzaffarnagar" in fuzzy

    prefs_only = store.search_memory("all", kind="preference")
    assert "zero inline comments" in prefs_only
    assert "9876543210" not in prefs_only


def test_store_core_cache_and_invalidation(isolated_env):
    store = isolated_env.store
    rec = store.add_memory("User lives in Shamli.", kind="fact", tier="core", entities=["User", "Shamli"])

    first = store.get_core_context_details()
    assert any("Shamli" in txt for _, txt in first["core_facts"])
    assert store._core_cache is not None

    store.replace_memory(rec["id"], "User lives in Muzaffarnagar.", kind="fact", tier="core", entities=["User", "Muzaffarnagar"])
    assert store._core_cache is None

    updated = store.get_core_context_details()
    assert any("Muzaffarnagar" in txt for _, txt in updated["core_facts"])
    assert not any("Shamli" in txt for _, txt in updated["core_facts"])


def test_store_fast_context_zero_embeddings_and_weather_location(isolated_env):
    store = isolated_env.store
    counter = isolated_env.embed_counter

    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])
    store.add_memory("User lives in Muzaffarnagar.", kind="fact", tier="contextual", entities=["User", "Muzaffarnagar"])
    store.add_memory("User's friend Sahil Ali has phone number 9876543210.", kind="fact", tier="contextual", entities=["User", "Sahil Ali"])
    store.add_memory("User wants zero inline comments in code.", kind="preference", tier="core", entities=["User"])

    before = counter["count"]
    weather_det = store.get_fast_context_details(query_text="Aaj ka mausam kaisa hai")
    sahil_det = store.get_fast_context_details(query_text="Sahil ko message bhej do")
    after = counter["count"]

    assert after == before
    assert "Muzaffarnagar" in weather_det["facts_block"]
    assert "9876543210" in sahil_det["facts_block"]
    assert "zero inline comments" in weather_det["prefs_block"]
    assert weather_det["beh_global"] == 1
    assert weather_det["beh_ctx"] == 0


def test_store_agentic_lazy_short_circuit_zero_embed_when_only_core(isolated_env):
    store = isolated_env.store
    counter = isolated_env.embed_counter

    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])
    store.add_memory("User prefers dark mode for UI.", kind="preference", tier="core", entities=["User"])
    store.add_memory("User wants zero inline comments in code.", kind="preference", tier="core", entities=["User"])

    before = counter["count"]
    det = store.get_agentic_context_details(
        query_text="Ek Python script bana do jo palindrome check kare",
        english_query="create a python palindrome script",
        domains=["coding"],
    )
    after = counter["count"]

    assert after == before
    assert det["ltm_count"] == 1
    assert det["beh_global"] == 2
    assert det["beh_ctx"] == 0
    assert "zero inline comments" in det["prefs_block"]


def test_store_agentic_retrieves_contextual_memories(isolated_env):
    store = isolated_env.store
    store.add_memory(
        text="User prefers coding late at night after 10 PM.",
        kind="preference",
        tier="contextual",
        entities=["User"],
        confidence=0.90,
    )
    store.add_memory(
        text="User's friend Sahil Ali has phone number 9876543210.",
        kind="fact",
        tier="contextual",
        entities=["User", "Sahil Ali"],
        confidence=0.95,
    )

    sched_det = store.get_agentic_context_details(
        query_text="Mera daily coding schedule banao",
        english_query="create my daily coding schedule timetable",
        domains=["scheduling"],
    )
    assert sched_det["beh_ctx"] == 1
    assert "10 PM" in sched_det["prefs_block"]

    sahil_det = store.get_agentic_context_details(
        query_text="Sahil ko call karo",
        english_query="call Sahil",
        domains=["communication"],
    )
    assert "9876543210" in sahil_det["facts_block"]


def test_two_stage_direct_local_add_skips_stage_b_when_no_candidates(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])

    fake_client = _FakeSequentialClient([
        {
            "memories": [
                {
                    "text": "User prefers dark mode for UI.",
                    "kind": "preference",
                    "tier": "core",
                    "entities": ["User"],
                    "confidence": 0.95,
                }
            ]
        }
    ])
    mem.ltm_client = fake_client

    res = mem._extract_and_reconcile("Mujhe dark mode pasand hai", is_force=True)
    assert res["added"] == 1
    assert res["replaced"] == 0
    assert len(fake_client.call_log) == 1
    assert len(store.get_active_records()) == 2


def test_two_stage_vscode_never_overwrites_code_comments(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    comments_rec = store.add_memory(
        text="User wants zero inline comments in code.",
        kind="preference",
        tier="core",
        entities=["User"],
        confidence=0.95,
    )

    fake_client = _FakeSequentialClient([
        {
            "memories": [
                {
                    "text": "User's favorite code editor is VS Code.",
                    "kind": "preference",
                    "tier": "core",
                    "entities": ["User", "VS Code"],
                    "confidence": 0.95,
                }
            ]
        },
        {
            "action": "ADD",
            "target_index": 0,
            "merged_text": "",
        },
    ])
    mem.ltm_client = fake_client

    res = mem._extract_and_reconcile("Mera favorite code editor VSCode hai", is_force=True)
    assert res["added"] == 1
    assert res["replaced"] == 0

    active_prefs = store.get_active_records(kind="preference")
    assert len(active_prefs) == 2
    assert any(r["id"] == comments_rec["id"] for r in active_prefs)
    assert any("VS Code" in r["text"] for r in active_prefs)


def test_two_stage_replace_secondary_email_preserves_primary(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    e1 = store.add_memory(
        text="User's primary email is kaif.ansari.global@gmail.com.",
        kind="fact",
        tier="core",
        entities=["User"],
        confidence=0.95,
    )
    e2 = store.add_memory(
        text="User's secondary work email is work.demo@gmail.com.",
        kind="fact",
        tier="contextual",
        entities=["User"],
        confidence=0.95,
    )

    cands, _ = store.find_reconcile_candidates(
        "User's secondary work email is fixed.demo@gmail.com.",
        kind="fact",
        entities=["User"],
        max_candidates=3,
    )
    e2_index = next(i for i, c in enumerate(cands, 1) if c["id"] == e2["id"])

    fake_client = _FakeSequentialClient([
        {
            "memories": [
                {
                    "text": "User's secondary work email is fixed.demo@gmail.com.",
                    "kind": "fact",
                    "tier": "contextual",
                    "entities": ["User"],
                    "confidence": 0.95,
                }
            ]
        },
        {
            "action": "REPLACE",
            "target_index": e2_index,
            "merged_text": "User's secondary work email is fixed.demo@gmail.com.",
        },
    ])
    mem.ltm_client = fake_client

    res = mem._extract_and_reconcile('nahi bhai ye hai "fixed.demo@gmail.com"', is_force=True)
    assert res["replaced"] == 1

    active_texts = [r["text"] for r in store.get_active_records(kind="fact")]
    assert any("kaif.ansari.global@gmail.com" in t for t in active_texts)
    assert any("fixed.demo@gmail.com" in t for t in active_texts)
    assert not any("work.demo@gmail.com" in t for t in active_texts)
    assert any(r["id"] == e1["id"] and r["status"] == "active" for r in store.records)
    assert any(r["id"] == e2["id"] and r["status"] == "superseded" for r in store.records)


def test_two_stage_noop_reinforces_existing_memory(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    rec = store.add_memory(
        text="User prefers dark mode for UI.",
        kind="preference",
        tier="core",
        entities=["User"],
        confidence=0.88,
    )

    fake_client = _FakeSequentialClient([
        {
            "memories": [
                {
                    "text": "User likes dark theme in UI.",
                    "kind": "preference",
                    "tier": "core",
                    "entities": ["User"],
                    "confidence": 0.92,
                }
            ]
        },
        {
            "action": "NOOP",
            "target_index": 1,
            "merged_text": "",
        },
    ])
    mem.ltm_client = fake_client

    res = mem._extract_and_reconcile("Hamesha dark theme hi rakhna", is_force=True)
    assert res["reinforced"] == 1
    assert len(store.get_active_records(kind="preference")) == 1
    stored = store.get_active_records(kind="preference")[0]
    assert stored["id"] == rec["id"]
    assert stored["evidence_count"] == 2


def test_two_stage_rejects_temporary_and_stt_broken_emails(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    assert mem._is_valid_memory_text("User's email is .ansari.global@therategmail.com") is False
    assert mem._is_valid_memory_text("User's email is a..b@gmail.com") is False
    assert mem._is_valid_memory_text("User's email is kaif.ansari.global@gmail.com.") is True

    fake_client = _FakeSequentialClient([
        {
            "memories": [
                {
                    "text": "User's email is .ansari.global@therategmail.com.",
                    "kind": "fact",
                    "tier": "core",
                    "entities": ["User"],
                    "confidence": 0.95,
                }
            ]
        }
    ])
    mem.ltm_client = fake_client
    res1 = mem._extract_and_reconcile("mera male .Ansari.Global@therateGmail.com", is_force=False)
    assert res1["saved"] == 0
    assert len(store.get_active_records()) == 0

    res2 = mem._extract_and_reconcile("Sirf abhi ke liye light mode rakhna", is_force=False)
    assert res2["skipped"] is True
    assert res2["reason"] == "temporary_one_off"


def test_json_mode_auto_downgrades_permanently_on_400(isolated_env):
    mem = isolated_env.mem
    assert mem._json_mode_supported is True

    fake_client = _FakeSequentialClient([
        Exception("Error code: 400 - Failed to validate JSON."),
        '```json\n{"memories": [{"text": "User lives in Muzaffarnagar.", "kind": "fact", "tier": "core", "entities": ["User", "Muzaffarnagar"], "confidence": 0.95}]}\n```',
        {"memories": []},
    ])
    mem.ltm_client = fake_client

    res = mem._extract_and_reconcile("Main Muzaffarnagar mein rehta hoon", is_force=True)
    assert res["added"] == 1
    assert mem._json_mode_supported is False
    assert "response_format" in fake_client.call_log[0]
    assert "response_format" not in fake_client.call_log[1]

    mem._extract_and_reconcile("Mera naam test hai", is_force=False)
    assert "response_format" not in fake_client.call_log[2]


def test_extraction_decision_modes_intent_driven(isolated_env):
    mem = isolated_env.mem

    assert mem._decide_extraction_mode("hi", "query") == "skip"
    assert mem._decide_extraction_mode("ok", "statement") == "skip"
    assert mem._decide_extraction_mode("Volume badha do", "reflex") == "skip"
    assert mem._decide_extraction_mode("Aaj ka mausam kaisa hai?", "query") == "skip"
    assert mem._decide_extraction_mode("Mere baare mein kya yaad hai?", "query") == "skip"
    assert mem._decide_extraction_mode("Chrome kholo", "action") == "skip"

    assert mem._decide_extraction_mode("Ab se mujhe light mode pasand hai", "statement") == "async"
    assert mem._decide_extraction_mode("Landing page banao, dark mode pasand hai", "mixed") == "async"
    assert mem._decide_extraction_mode("Yaad rakhna mera city Muzaffarnagar hai?", "query") == "force"
    assert mem._decide_extraction_mode("yad rakhna mera favorite editor VS Code hai", "statement") == "force"


def test_add_message_auto_extract_false_prevents_duplicate_trigger(isolated_env, monkeypatch):
    mem = isolated_env.mem
    calls = []
    monkeypatch.setattr(
        mem,
        "trigger_extraction",
        lambda msg, intent_type="mixed", defer_verify=True: calls.append((msg, intent_type)),
    )

    mem.add_message("USER", "Mera naam Kaif Ansari hai", auto_extract=False)
    assert calls == []

    mem.add_message("USER", "Mera naam Kaif Ansari hai", auto_extract=True)
    assert len(calls) == 1


def test_fast_chain_deferred_tracking_explicit_only(isolated_env, monkeypatch):
    mem = isolated_env.mem
    monkeypatch.setattr(mem, "_sync_extract_and_verify", lambda msg, set_ephemeral_flag=True: False)

    mem._start_deferred_extract("Mujhe dark mode pasand hai")
    mem._start_deferred_extract("Yaad rakhna mera backup code alpha hai")

    with mem._deferred_extract_lock:
        assert len(mem._deferred_extract_states) == 2

    warning = mem.consume_deferred_extraction_warning(timeout=2.0)
    assert warning == "Yaad rakhna mera backup code alpha hai"

    mem._start_deferred_extract("Mujhe short replies pasand hain")
    assert mem.consume_deferred_extraction_warning(timeout=2.0) is None


def test_stale_while_revalidate_wifi_cache_never_blocks(isolated_env):
    mem = ContextMemory(memory_path=isolated_env.tmp_path)
    mem.ltm_client = None
    mem.summary_client = None
    mem._net_info_cache["ssid"] = "OldWiFi"
    mem._net_info_expiry["ssid"] = time.time() - 10.0

    def _slow_probe():
        time.sleep(0.25)
        return "FreshWiFi"

    mem._probe_wifi_ssid_sync = _slow_probe

    t0 = time.perf_counter()
    first = mem._get_wifi_ssid()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert first == "OldWiFi"
    assert elapsed_ms < 40.0

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if mem._net_info_cache.get("ssid") == "FreshWiFi":
            break
        time.sleep(0.05)

    assert mem._get_wifi_ssid() == "FreshWiFi"


def test_router_intent_type_and_payload_parsing():
    assert _infer_local_intent_type("Ab se mujhe light mode pasand hai", "FAST") == "statement"
    assert _infer_local_intent_type("Mera naam Kaif Ansari hai", "FAST") == "statement"
    assert _infer_local_intent_type("Aaj ka mausam kaisa hai?", "FAST") == "query"
    assert _infer_local_intent_type("Mere baare mein kya yaad hai?", "AGENTIC") == "query"
    assert _infer_local_intent_type("Mere liye landing page banao, dark mode pasand hai", "AGENTIC") == "mixed"
    assert _infer_local_intent_type("Chrome kholo", "FAST") == "action"

    parsed = GenericSemanticRouter._parse_router_payload(
        {
            "route": "FAST",
            "intent_type": "statement",
            "english_query": "user prefers light mode from now on",
            "domains": ["general_none"],
        },
        "Ab se mujhe light mode pasand hai",
    )
    assert parsed["route"] == "FAST"
    assert parsed["intent_type"] == "statement"

    assert _classify_local_route_confident("Meri preferences aur habits batao") == "AGENTIC"
    assert _classify_local_route_confident("Aaj ka weather kaisa hai") == "FAST"


def test_fast_brain_statement_disables_tools_and_gui_snapshot(isolated_env, monkeypatch):
    mem = isolated_env.mem
    store = isolated_env.store
    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])

    mem.ephemeral["current_intent_type"] = "statement"
    mem.ephemeral["current_english_query"] = "switch to light mode"
    mem.ephemeral["active_domains"] = ["gui_automation"]
    mem.ephemeral["current_domain"] = "gui_automation"

    captured = {}

    def _fake_invoke(**kwargs):
        captured["tools"] = kwargs.get("tools")
        captured["messages"] = kwargs.get("messages")
        return "[cheerful] Got it Kaif, ab se light mode preference note kar li.", {}, False

    monkeypatch.setattr(fast_mod, "_PROVIDER_POOL", [(object(), "https://mock", "mock-model", "fast")])
    monkeypatch.setattr(fast_mod, "_invoke_fast_llm", _fake_invoke)
    monkeypatch.setattr(fast_mod, "update_fast_status", lambda *a, **kw: None)
    monkeypatch.setattr(fast_mod, "update_fast_reply", lambda *a, **kw: None)
    monkeypatch.setattr(fast_mod, "hide_fast_hud", lambda *a, **kw: None)
    monkeypatch.setattr(fast_mod, "send_telegram_update", lambda *a, **kw: None)
    monkeypatch.setattr(fast_mod, "clear_telegram_context", lambda *a, **kw: None)
    monkeypatch.setattr(fast_mod.terminal_ui, "show_response", lambda *a, **kw: None)

    res = fetch_from_groq(
        "bhaee ek update hai ki ab se mujhe light mode pasand hai bahut.",
        memory_instance=mem,
        ephemeral=mem.ephemeral,
    )
    assert res is not None
    assert "light mode" in res["response"].lower()
    assert captured["tools"] is None
    last_user_msg = captured["messages"][-1]["content"]
    assert isinstance(last_user_msg, str)
    assert "[ACTIVE_SCREEN]" not in last_user_msg


def test_fast_brain_context_proactive_reveal_bypass_and_latency(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store
    counter = isolated_env.embed_counter

    store.add_memory("User lives in Muzaffarnagar.", kind="fact", tier="core", entities=["User", "Muzaffarnagar"])
    store.add_memory("User wants crisp replies.", kind="preference", tier="core", entities=["User"])

    normal = build_fast_brain_context(mem, current_command="Aaj ka weather batao", is_proactive_reveal=False)
    assert "[LTM_KNOWN_FACTS]" in normal
    assert "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]" in normal

    reveal = build_fast_brain_context(mem, current_command="Haan batao kya message aaya", is_proactive_reveal=True)
    assert "[LTM_KNOWN_FACTS]" not in reveal
    assert "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]" not in reveal

    before = counter["count"]
    t0 = time.perf_counter()
    for _ in range(20):
        build_fast_brain_context(mem, current_command="Aaj ka weather batao", is_proactive_reveal=False)
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / 20.0

    assert counter["count"] == before
    assert avg_ms < 10.0


def test_agentic_memory_action_unified_and_legacy_compat(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])
    store.add_memory("User's friend Sahil has phone number 9876543210.", kind="fact", tier="contextual", entities=["User", "Sahil"])
    store.add_memory("User prefers light mode for UI.", kind="preference", tier="core", entities=["User"])

    all_obs = _execute_memory_action_local({"search_memory": {"query": "all", "kind": "all"}}, mem)
    assert "Kaif Ansari" in all_obs
    assert "9876543210" in all_obs
    assert "light mode" in all_obs

    sahil_obs = _execute_memory_action_local({"search_memory": {"query": "Sahil phone", "kind": "fact"}}, mem)
    assert "9876543210" in sahil_obs

    pref_obs = _execute_memory_action_local({"search_memory": {"query": "UI theme", "kind": "preference"}}, mem)
    assert "light mode" in pref_obs

    legacy_ltm = _execute_memory_action_local({"lifetime_recall": [{"entity": "User", "relation": "ALL"}]}, mem)
    assert "Kaif Ansari" in legacy_ltm

    legacy_beh = _execute_memory_action_local({"behavioral_recall": "all"}, mem)
    assert "light mode" in legacy_beh


def test_ltm_and_behavioral_facades_for_rag_spam_and_shutdown(isolated_env):
    ltm = isolated_env.ltm
    beh = isolated_env.beh

    vec = ltm._get_embedding("50% off mega clearance sale")
    assert isinstance(vec, np.ndarray)
    assert vec.shape == (384,)
    assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-3

    chunks = [f"document chunk {i} for local indexing" for i in range(12)]
    embs = ltm.embed(chunks, is_query=False)
    assert isinstance(embs, list)
    assert len(embs) == 12
    assert len(embs[0]) == 384

    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    beh._upsert_pattern({
        "meaning": "User prefers clean code without comments.",
        "scope": "global",
        "confidence": 0.92,
    })

    assert ltm.graph.number_of_edges() >= 1
    stats = beh.get_stats()
    assert stats["active_patterns"] == 1
    assert stats["global_patterns"] == 1

    ltm._save_graph()
    beh.shutdown()


def test_cold_session_context_injection_no_duplicate_headers(isolated_env):
    mem = isolated_env.mem
    store = isolated_env.store

    store.add_memory("User's name is Kaif Ansari.", kind="fact", tier="core", entities=["User", "Kaif Ansari"])
    store.add_memory("User lives in Muzaffarnagar.", kind="fact", tier="core", entities=["User", "Muzaffarnagar"])
    store.add_memory("User wants zero inline comments in code.", kind="preference", tier="core", entities=["User"])

    mem.master_history = []
    mem.ephemeral["active_domains"] = ["coding"]
    mem.ephemeral["current_domain"] = "coding"

    ctx = mem.get_ephemeral_context(mode="agentic", current_command="Ek Python script bana do")
    assert ctx.count("[LTM_KNOWN_FACTS]") == 1
    assert ctx.count("[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]") == 1
    assert "Muzaffarnagar" in ctx
    assert "zero inline comments" in ctx
