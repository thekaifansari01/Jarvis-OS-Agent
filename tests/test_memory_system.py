import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT_DIR = str(Path(__file__).resolve().parents[1])
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import numpy as np
import pytest
import core.brain.Memory.BehavioralEngine as beh_mod
import core.brain.Memory.LifetimeMemory as ltm_mod
from core.brain.Memory.BehavioralEngine import BehavioralPatternEngine
from core.brain.Memory.LifetimeMemory import LifetimeMemoryEngine
from core.brain.Memory.Memory import ContextMemory
from core.brain.Processor.AgenticBrain import _execute_memory_action_local
from core.brain.Processor.FastBrain import build_fast_brain_context
from core.brain.Processor.Processor import _classify_local_route_confident
from core.brain.prompts import infer_domains_from_command


class _FakeCompletions:
    def __init__(self, payload_dict, captured_prompts):
        self._payload = payload_dict
        self._captured = captured_prompts

    def create(self, **kwargs):
        messages = kwargs.get("messages") or []
        if messages:
            self._captured.append(messages[-1].get("content", ""))
        content = json.dumps(self._payload)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


class _FakeOpenAIClient:
    def __init__(self, payload_dict):
        self.captured_prompts = []
        self.chat = SimpleNamespace(
            completions=_FakeCompletions(payload_dict, self.captured_prompts)
        )


@pytest.fixture(scope="session")
def shared_embedder():
    return ltm_mod.ltm_engine.embedder


@pytest.fixture
def isolated_engines(tmp_path, shared_embedder, monkeypatch):
    embed_counter = {"count": 0}

    ltm = LifetimeMemoryEngine(
        db_path=tmp_path / "lifetime_graph.json",
        embedder=shared_embedder,
        start_cleanup=False,
    )

    def _counting_embed(texts, is_query=False):
        embed_counter["count"] += 1
        return ltm.embed(texts, is_query=is_query)

    beh = BehavioralPatternEngine(
        memory_dir=tmp_path,
        embed_fn=_counting_embed,
    )

    monkeypatch.setattr(ltm_mod, "ltm_engine", ltm)
    monkeypatch.setattr(beh_mod, "behavioral_pattern_engine", beh)

    mem = ContextMemory(memory_path=tmp_path)
    mem.ltm_client = None
    mem.summary_client = None
    mem._get_wifi_ssid = lambda: "TestWiFi"
    mem._get_local_ip = lambda: "127.0.0.1"

    return SimpleNamespace(
        ltm=ltm,
        beh=beh,
        mem=mem,
        embed_counter=embed_counter,
        tmp_path=tmp_path,
    )


def test_ltm_exact_and_case_duplicate_prevention(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "DEVELOPS", "GhostVault")
    ltm.record_triplet("User", "DEVELOPS", "Ghostvault")
    ltm.record_triplet("User", "DEVELOPS", "ghostvault")

    ghost_nodes = [n for n in ltm.graph.nodes() if n.lower() == "ghostvault"]
    assert ghost_nodes == ["GhostVault"]
    edge_data = ltm.graph.edges["User", "GhostVault", "DEVELOPS"]
    assert edge_data["count"] == 3


def test_ltm_partial_name_containment_and_ambiguity(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("Sahil Ali", "HAS_PHONE", "9876543210")
    ltm.record_triplet("User", "DEVELOPS", "Jarvis OS Agent")
    ltm.record_triplet("Rahul Sharma", "HAS_PHONE", "9000000001")
    ltm.record_triplet("Rahul Verma", "HAS_PHONE", "9000000002")

    sahil_res = ltm.search_lifetime_memory([{"entity": "Sahil"}])
    assert "Sahil Ali" in sahil_res
    assert "9876543210" in sahil_res

    jarvis_res = ltm.search_lifetime_memory([{"entity": "Jarvis"}])
    assert "Jarvis OS Agent" in jarvis_res

    rahul_res = ltm.search_lifetime_memory([{"entity": "Rahul"}])
    assert "Rahul Sharma" in rahul_res
    assert "Rahul Verma" in rahul_res


def test_ltm_fuzzy_stt_typo_resolution(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    ltm.record_triplet("Sahil Ali", "LIVES_IN", "Kandhla")

    city_res = ltm.search_lifetime_memory([{"entity": "Muzafarnagar"}])
    assert "Muzaffarnagar" in city_res

    town_res = ltm.search_lifetime_memory([{"entity": "Kandla"}])
    assert "Kandhla" in town_res


def test_ltm_singular_vs_multivalue_and_explicit_replace(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "LIVES_IN", "Shamli", is_singular=True)
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar", is_singular=True)

    city_res = ltm.search_lifetime_memory([{"entity": "User", "relation": "LIVES_IN"}])
    assert "Muzaffarnagar" in city_res
    assert "Shamli" not in city_res

    ltm.record_triplet("User", "HAS_EMAIL", "primary@example.com", is_singular=True)
    ltm.record_triplet("User", "HAS_EMAIL", "work@example.com", is_singular=True)
    email_res = ltm.search_lifetime_memory([{"entity": "User", "relation": "HAS_EMAIL"}])
    assert "primary@example.com" in email_res
    assert "work@example.com" in email_res

    ltm.record_triplet("User", "HAS_EMAIL", "newonly@example.com", replace_existing=True)
    replaced_res = ltm.search_lifetime_memory([{"entity": "User", "relation": "HAS_EMAIL"}])
    assert "newonly@example.com" in replaced_res
    assert "primary@example.com" not in replaced_res
    assert "work@example.com" not in replaced_res


def test_ltm_full_user_profile_recall(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    ltm.record_triplet("User", "DEGREE", "BCA")
    ltm.record_triplet("User", "DEVELOPS", "Jarvis OS Agent")

    res_empty_rel = ltm.search_lifetime_memory([{"entity": "User"}])
    res_all_rel = ltm.search_lifetime_memory([{"entity": "User", "relation": "ALL"}])

    for res in (res_empty_rel, res_all_rel):
        assert "Kaif Ansari" in res
        assert "Muzaffarnagar" in res
        assert "BCA" in res
        assert "Jarvis OS Agent" in res


def test_ltm_core_identity_cache_and_invalidation(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "LIVES_IN", "Kandhla")

    first_block = ltm.get_core_identity_block(limit=5)
    assert "Kaif Ansari" in first_block
    assert "Kandhla" in first_block
    assert ltm._core_identity_cache is not None

    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    assert ltm._core_identity_cache is None

    updated_block = ltm.get_core_identity_block(limit=5)
    assert "Muzaffarnagar" in updated_block
    assert "Kandhla" not in updated_block


def test_ltm_zero_embed_query_entity_and_weather_trigger(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    ltm.record_triplet("Sahil Ali", "HAS_PHONE", "9876543210")

    weather_facts = ltm.get_query_relevant_facts("Aaj ka mausam kaisa hai")
    assert any("Muzaffarnagar" in f for f in weather_facts)

    sahil_facts = ltm.get_query_relevant_facts("Sahil ko WhatsApp bhej do")
    assert any("Sahil Ali" in f and "9876543210" in f for f in sahil_facts)


def test_ltm_semantic_spam_and_rag_minibatch_compatibility(isolated_engines):
    ltm = isolated_engines.ltm
    vec = ltm._get_embedding("50% off mega clearance sale")
    assert isinstance(vec, np.ndarray)
    assert vec.shape == (384,)
    assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-3

    chunks = [f"document paragraph number {i} for indexing" for i in range(12)]
    embs = ltm.embed(chunks, is_query=False)
    assert isinstance(embs, list)
    assert len(embs) == 12
    assert isinstance(embs[0], list)
    assert len(embs[0]) == 384


def test_ltm_persistence_roundtrip(isolated_engines, shared_embedder):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("Sahil Ali", "HAS_EMAIL", "sahil@example.com")

    reloaded = LifetimeMemoryEngine(
        db_path=isolated_engines.tmp_path / "lifetime_graph.json",
        embedder=shared_embedder,
        start_cleanup=False,
    )
    res = reloaded.search_lifetime_memory([{"entity": "Sahil"}])
    assert "sahil@example.com" in res
    assert "Kaif Ansari" in reloaded.get_core_identity_block()


def test_behavioral_activation_candidate_and_reinforcement(isolated_engines):
    beh = isolated_engines.beh

    strong = beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Mujhe dark mode pasand hai",
        "meaning": "User prefers dark mode UI",
        "trigger_contexts": "web dashboards, websites, apps",
        "confidence": 0.84,
    })
    assert strong["status"] == "active_new"
    assert strong["active"] is True
    assert strong["id"].startswith("bp_")

    weak = beh._upsert_pattern({
        "type": "preference",
        "scope": "contextual",
        "domain": "scheduling",
        "topic": "break_style",
        "raw_statement": "Short breaks feel okay",
        "meaning": "User may prefer short breaks during study",
        "trigger_contexts": "study schedules, timetables",
        "confidence": 0.70,
    })
    assert weak["status"] == "candidate_new"
    assert weak["active"] is False

    promoted = beh._upsert_pattern({
        "type": "preference",
        "scope": "contextual",
        "domain": "scheduling",
        "topic": "break_style",
        "raw_statement": "Short breaks help me focus",
        "meaning": "User prefers short breaks during study sessions",
        "trigger_contexts": "study schedules, timetables",
        "confidence": 0.74,
    })
    assert promoted["status"] == "reinforced"
    assert promoted["active"] is True


def test_behavioral_explicit_permanent_and_rejection_gate(isolated_engines):
    beh = isolated_engines.beh

    explicit_res = beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "communication",
        "topic": "reply_length",
        "raw_statement": "Hamesha short replies dena",
        "meaning": "User wants concise short replies",
        "trigger_contexts": "general answers, explanations",
        "confidence": 0.62,
        "is_explicit_permanent": True,
    })
    assert explicit_res["status"] == "active_new"
    assert explicit_res["active"] is True

    rejected = beh._upsert_pattern({
        "type": "preference",
        "scope": "contextual",
        "domain": "lifestyle",
        "topic": "drink_choice",
        "raw_statement": "Maybe tea sometimes",
        "meaning": "User sometimes drinks tea",
        "trigger_contexts": "diet advice",
        "confidence": 0.45,
    })
    assert rejected["status"] == "rejected"


def test_behavioral_mem0_reinforce_and_supersede(isolated_engines):
    beh = isolated_engines.beh

    created = beh._upsert_pattern({
        "action": "ADD",
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Mujhe dark mode pasand hai",
        "meaning": "User prefers dark mode UI",
        "trigger_contexts": "web apps, dashboards",
        "confidence": 0.88,
    })
    pid = created["id"]

    reinforced = beh._upsert_pattern({
        "action": "REINFORCE",
        "target_id": pid,
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Hamesha dark theme use karo",
        "meaning": "User strongly prefers dark mode UI",
        "trigger_contexts": "web apps, dashboards",
        "confidence": 0.90,
    })
    assert reinforced["status"] == "reinforced"
    assert reinforced["id"] == pid

    superseded = beh._upsert_pattern({
        "action": "SUPERSEDE",
        "target_id": pid,
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Ab se light mode rakhna",
        "meaning": "User switched preference to light mode UI",
        "trigger_contexts": "web apps, dashboards",
        "confidence": 0.92,
    })
    assert superseded["status"] == "superseded"
    assert superseded["id"] == pid
    assert len(beh.patterns) == 1
    assert "light mode" in beh.patterns[0]["meaning"].lower()


def test_behavioral_auto_contradiction_without_target_id(isolated_engines):
    beh = isolated_engines.beh

    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Code mein inline comments mat daalna",
        "meaning": "User wants production code without inline comments",
        "trigger_contexts": "writing code, scripts",
        "confidence": 0.90,
    })
    res = beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Always include detailed comments in code",
        "meaning": "User prefers detailed comments included in code",
        "trigger_contexts": "writing code, scripts",
        "confidence": 0.90,
    })
    assert res["status"] == "superseded"
    assert len(beh.patterns) == 1
    assert "included" in beh.patterns[0]["meaning"].lower()


def test_behavioral_hinglish_hybrid_retrieval(isolated_engines):
    beh = isolated_engines.beh

    beh._upsert_pattern({
        "type": "preference",
        "scope": "contextual",
        "domain": "ui_design",
        "topic": "frontend_stack",
        "raw_statement": "Website ke liye hamesha vanilla js aur tailwind use karna",
        "meaning": "User prefers zero-dependency Vanilla JavaScript and Tailwind CSS for websites",
        "trigger_contexts": "building websites, portfolio pages, dashboards, landing pages",
        "confidence": 0.90,
    })

    matches = beh.get_relevant_patterns(
        query_text="Mere liye ek portfolio website bana do",
        english_query="Mere liye ek portfolio website bana do",
        domains=["ui_design", "coding"],
    )
    assert len(matches) >= 1
    assert matches[0]["pattern"]["topic"] == "frontend_stack"


def test_behavioral_multi_domain_soft_affinity_and_general_none(isolated_engines):
    beh = isolated_engines.beh

    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "communication",
        "topic": "communication_style",
        "raw_statement": "Short concise replies do",
        "meaning": "User prefers short concise replies without fluff",
        "trigger_contexts": "all replies, explanations, summaries",
        "confidence": 0.90,
    })

    block_coding, cnt_coding, _ = beh.format_ephemeral_block_with_meta(
        current_command="Python script fix karo",
        domains=["coding"],
    )
    assert cnt_coding >= 1
    assert "short concise replies" in block_coding.lower()

    block_gen, cnt_gen, _ = beh.format_ephemeral_block_with_meta(
        current_command="Hello bhai",
        domains=["general_none"],
    )
    assert cnt_gen >= 1
    assert "short concise replies" in block_gen.lower()


def test_behavioral_research_memory_returns_all_active(isolated_engines):
    beh = isolated_engines.beh

    beh._upsert_pattern({
        "type": "routine",
        "scope": "contextual",
        "domain": "scheduling",
        "topic": "coding_schedule",
        "raw_statement": "Main raat ko coding karta hoon",
        "meaning": "User prefers coding late at night",
        "trigger_contexts": "daily schedule, study plans",
        "confidence": 0.88,
    })
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "No inline comments in code",
        "meaning": "User wants clean code without inline comments",
        "trigger_contexts": "writing scripts, refactoring",
        "confidence": 0.92,
    })

    block, cnt, _ = beh.format_ephemeral_block_with_meta(
        current_command="Meri habits aur preferences kya hain",
        domains=["research_memory"],
    )
    assert cnt == 2
    assert "late at night" in block.lower()
    assert "without inline comments" in block.lower()


def test_behavioral_fast_block_zero_embeddings_guarantee(isolated_engines):
    beh = isolated_engines.beh
    counter = isolated_engines.embed_counter

    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "communication",
        "topic": "communication_style",
        "raw_statement": "Short replies do",
        "meaning": "User prefers crisp short replies",
        "trigger_contexts": "all chats",
        "confidence": 0.90,
    })
    beh._upsert_pattern({
        "type": "preference",
        "scope": "contextual",
        "domain": "ui_design",
        "topic": "frontend_stack",
        "raw_statement": "Website ke liye vanilla js use karna",
        "meaning": "User prefers Vanilla JavaScript for websites",
        "trigger_contexts": "websites, dashboards",
        "confidence": 0.88,
    })

    before = counter["count"]
    block, cnt, _ = beh.format_fast_ephemeral_block(
        current_command="Website design ke liye suggestion do",
        domains=["ui_design"],
    )
    after = counter["count"]

    assert after == before
    assert cnt >= 1
    assert "crisp short replies" in block.lower()


def test_behavioral_search_patterns_and_persistence(isolated_engines):
    beh = isolated_engines.beh
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Comments mat daalna",
        "meaning": "User wants code strictly free of inline comments",
        "trigger_contexts": "coding, python, javascript",
        "confidence": 0.91,
    })

    all_out = beh.search_patterns("all")
    assert "strictly free of inline comments" in all_out.lower()

    topic_out = beh.search_patterns("coding comments")
    assert "strictly free of inline comments" in topic_out.lower()

    reloaded = BehavioralPatternEngine(
        memory_dir=isolated_engines.tmp_path,
        embed_fn=isolated_engines.ltm.embed,
    )
    assert len(reloaded.patterns) == 1
    assert reloaded.patterns[0]["scope"] == "global"
    assert reloaded.patterns[0]["active"] is True


def test_memory_priority_funnel_hinglish_and_english(isolated_engines):
    mem = isolated_engines.mem

    assert mem._classify_message_priority("hi") == "skip"
    assert mem._classify_message_priority("ok") == "skip"
    assert mem._classify_message_priority("Chrome kholo") == "skip"
    assert mem._classify_message_priority("What is the weather today?") == "skip"

    assert mem._classify_message_priority("Mera naam Kaif Ansari hai") == "force"
    assert mem._classify_message_priority("Dark mode hi rakhna") == "force"
    assert mem._classify_message_priority("Code mein inline comments mat daalna") == "force"
    assert mem._classify_message_priority("I prefer vanilla JS over React") == "force"
    assert mem._classify_message_priority("Mere liye ek dashboard banao, mujhe dark mode pasand hai") == "force"

    assert mem._is_force_include("Mere father ka naam kya hai?") is False


def test_memory_extraction_mixed_task_preference_survives(isolated_engines):
    mem = isolated_engines.mem
    beh = isolated_engines.beh

    fake_payload = {
        "reasoning": "Mixed task and dark mode preference",
        "is_current_task_instruction": True,
        "is_task_only": False,
        "has_ltm_facts": True,
        "ltm_triplets": [
            {
                "source": "User",
                "relation": "DEVELOPS",
                "target": "GhostVault",
                "is_singular": False,
                "replace_existing": False,
                "metadata": {"confidence": 0.92, "source_message": "GhostVault dashboard"},
            }
        ],
        "has_behavioral_patterns": True,
        "behavioral_patterns": [
            {
                "action": "ADD",
                "target_id": "",
                "type": "preference",
                "scope": "global",
                "domain": "ui_design",
                "topic": "ui_theme",
                "is_explicit_permanent": False,
                "raw_statement": "mujhe dark mode pasand hai",
                "meaning": "User prefers dark mode UI for dashboards",
                "trigger_contexts": "dashboards, web apps, ui design",
                "confidence": 0.88,
            }
        ],
    }
    mem.ltm_client = _FakeOpenAIClient(fake_payload)

    res = mem._extract_hybrid_memory_ai(
        "Mera GhostVault dashboard banao, mujhe dark mode pasand hai",
        is_force=True,
    )
    assert res["ltm_saved"] == 1
    assert res["behavioral_saved"] == 1
    assert len(beh.patterns) == 1
    assert beh.patterns[0]["active"] is True


def test_memory_extraction_skips_temporary_one_off_and_passes_existing_patterns(isolated_engines):
    mem = isolated_engines.mem
    beh = isolated_engines.beh

    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Mujhe dark mode pasand hai",
        "meaning": "User prefers dark mode UI",
        "trigger_contexts": "dashboards, websites",
        "confidence": 0.90,
    })

    fake_payload = {
        "reasoning": "Temporary light mode request",
        "is_current_task_instruction": True,
        "is_task_only": False,
        "has_ltm_facts": False,
        "ltm_triplets": [],
        "has_behavioral_patterns": True,
        "behavioral_patterns": [
            {
                "action": "SUPERSEDE",
                "target_id": beh.patterns[0]["id"],
                "type": "preference",
                "scope": "global",
                "domain": "ui_design",
                "topic": "ui_theme",
                "is_explicit_permanent": False,
                "raw_statement": "sirf abhi ke liye light mode rakhna",
                "meaning": "User wants light mode temporarily",
                "trigger_contexts": "current page",
                "confidence": 0.85,
            }
        ],
    }
    fake_client = _FakeOpenAIClient(fake_payload)
    mem.ltm_client = fake_client

    res = mem._extract_hybrid_memory_ai(
        "Sirf abhi ke liye light mode rakhna is demo mein",
        is_force=False,
    )
    assert res["behavioral_saved"] == 0
    assert "dark mode" in beh.patterns[0]["meaning"].lower()
    assert fake_client.captured_prompts
    assert beh.patterns[0]["id"] in fake_client.captured_prompts[0]


def test_memory_extraction_reject_does_not_inflate_saved_count(isolated_engines):
    mem = isolated_engines.mem
    fake_payload = {
        "reasoning": "Very weak signal",
        "is_current_task_instruction": False,
        "is_task_only": False,
        "has_ltm_facts": False,
        "ltm_triplets": [],
        "has_behavioral_patterns": True,
        "behavioral_patterns": [
            {
                "action": "ADD",
                "target_id": "",
                "type": "preference",
                "scope": "contextual",
                "domain": "lifestyle",
                "topic": "random_note",
                "is_explicit_permanent": False,
                "raw_statement": "maybe coffee later",
                "meaning": "User might drink coffee",
                "trigger_contexts": "drinks",
                "confidence": 0.40,
            }
        ],
    }
    mem.ltm_client = _FakeOpenAIClient(fake_payload)

    res = mem._extract_hybrid_memory_ai("maybe coffee later", is_force=False)
    assert res["behavioral_saved"] == 0
    assert len(isolated_engines.beh.patterns) == 0


def test_memory_two_tier_fast_and_agentic_injection_no_duplicate_headers(isolated_engines):
    ltm = isolated_engines.ltm
    beh = isolated_engines.beh
    mem = isolated_engines.mem

    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    ltm.record_triplet("Sahil Ali", "HAS_PHONE", "9876543210")

    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Code mein comments mat daalna",
        "meaning": "User strictly prefers production code with zero inline comments",
        "trigger_contexts": "python, javascript, coding",
        "confidence": 0.92,
    })

    mem.ephemeral["active_domains"] = ["coding", "communication"]
    mem.ephemeral["current_domain"] = "coding"
    mem.ephemeral["current_english_query"] = "send python script to Sahil"

    fast_ctx = mem.get_ephemeral_context(mode="fast", current_command="Aaj ka mausam kaisa hai")
    assert "[LTM_KNOWN_FACTS]" in fast_ctx
    assert "Muzaffarnagar" in fast_ctx
    assert "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]" in fast_ctx
    assert fast_ctx.count("[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]") == 1

    agentic_ctx = mem.get_ephemeral_context(mode="agentic", current_command="Sahil ko python script bhej do")
    assert "[LTM_KNOWN_FACTS]" in agentic_ctx
    assert "Sahil Ali" in agentic_ctx
    assert "9876543210" in agentic_ctx
    assert agentic_ctx.count("[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]") == 1
    assert "zero inline comments" in agentic_ctx.lower()


def test_memory_fast_chain_deferred_tracking_explicit_only(isolated_engines, monkeypatch):
    mem = isolated_engines.mem
    monkeypatch.setattr(mem, "_sync_extract_and_verify", lambda msg, set_ephemeral_flag=True: False)

    mem._start_deferred_force_extract("Mujhe dark mode pasand hai")
    mem._start_deferred_force_extract("Yaad rakhna mera backup code alpha hai")

    with mem._deferred_extract_lock:
        assert len(mem._deferred_extract_states) == 2

    warning = mem.consume_deferred_extraction_warning(timeout=2.0)
    assert warning == "Yaad rakhna mera backup code alpha hai"

    mem._start_deferred_force_extract("Mujhe short answers pasand hain")
    no_warning = mem.consume_deferred_extraction_warning(timeout=2.0)
    assert no_warning is None


def test_router_and_domain_inference_for_memory_and_weather():
    assert _classify_local_route_confident("Meri preferences aur habits batao") == "AGENTIC"
    assert _classify_local_route_confident("Mera profile kya hai") == "AGENTIC"
    assert _classify_local_route_confident("Aaj ka weather kaisa hai") == "FAST"

    domains = infer_domains_from_command("Mera coding style aur preferences kya hain")
    assert "research_memory" in domains


def test_agentic_memory_tool_behavioral_and_full_profile(isolated_engines):
    ltm = isolated_engines.ltm
    beh = isolated_engines.beh
    mem = isolated_engines.mem

    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "DEGREE", "BCA")
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "ui_design",
        "topic": "ui_theme",
        "raw_statement": "Dark mode hi rakhna",
        "meaning": "User prefers dark mode theme",
        "trigger_contexts": "ui, websites",
        "confidence": 0.90,
    })

    beh_obs = _execute_memory_action_local({"behavioral_recall": "all"}, mem)
    assert "dark mode theme" in beh_obs.lower()

    prof_obs = _execute_memory_action_local(
        {"lifetime_recall": [{"entity": "User", "relation": "ALL"}]},
        mem,
    )
    assert "Kaif Ansari" in prof_obs
    assert "BCA" in prof_obs


def test_fast_brain_context_proactive_reveal_bypass(isolated_engines):
    ltm = isolated_engines.ltm
    beh = isolated_engines.beh
    mem = isolated_engines.mem

    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "communication",
        "topic": "communication_style",
        "raw_statement": "Short replies do",
        "meaning": "User prefers concise replies",
        "trigger_contexts": "all replies",
        "confidence": 0.90,
    })

    normal_ctx = build_fast_brain_context(
        mem,
        current_command="Aaj ka weather batao",
        is_proactive_reveal=False,
    )
    assert "[LTM_KNOWN_FACTS]" in normal_ctx
    assert "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]" in normal_ctx

    reveal_ctx = build_fast_brain_context(
        mem,
        current_command="Haan batao kya message aaya",
        is_proactive_reveal=True,
    )
    assert "[LTM_KNOWN_FACTS]" not in reveal_ctx
    assert "[BEHAVIORAL_PATTERNS — VERIFIED USER PREFERENCES]" not in reveal_ctx


def test_fast_brain_context_latency_budget(isolated_engines):
    ltm = isolated_engines.ltm
    beh = isolated_engines.beh
    mem = isolated_engines.mem
    counter = isolated_engines.embed_counter

    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "LIVES_IN", "Muzaffarnagar")
    ltm.record_triplet("Sahil Ali", "HAS_PHONE", "9876543210")
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "communication",
        "topic": "communication_style",
        "raw_statement": "Short replies do",
        "meaning": "User prefers concise replies",
        "trigger_contexts": "all replies",
        "confidence": 0.90,
    })

    build_fast_brain_context(mem, current_command="Sahil ko message bhejo", is_proactive_reveal=False)
    embeds_before = counter["count"]

    t0 = time.perf_counter()
    for _ in range(20):
        build_fast_brain_context(mem, current_command="Sahil ko message bhejo", is_proactive_reveal=False)
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / 20.0

    assert counter["count"] == embeds_before
    assert avg_ms < 10.0


def test_ltm_full_profile_includes_two_hop_relationships(isolated_engines):
    ltm = isolated_engines.ltm
    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "HAS_FRIEND", "Sahil")
    ltm.record_triplet("Sahil", "HAS_PHONE", "9876543210")
    ltm.record_triplet("RandomEntity", "HAS_PHONE", "1111111111")

    prof = ltm.search_lifetime_memory([{"entity": "User", "relation": "ALL"}])
    assert "Kaif Ansari" in prof
    assert "[User] --(HAS_FRIEND)--> [Sahil]" in prof
    assert "[Sahil] --(HAS_PHONE)--> [9876543210]" in prof
    assert "1111111111" not in prof


def test_memory_question_first_skips_recall_queries_without_blocking_corrections(isolated_engines):
    mem = isolated_engines.mem

    assert mem._classify_message_priority(
        "bhaee ye bata ki too mere bare mein kya kya yad hai aur meri preferences kya hain?"
    ) == "skip"
    assert mem._classify_message_priority("ye bata mere bare mein kya yaad hai") == "skip"
    assert mem._classify_message_priority("Mere father ka naam kya hai?") == "skip"
    assert mem._classify_message_priority('nahi bhai ye hai "kaif.ansari.global@gmail.com"') == "force"
    assert mem._classify_message_priority("Yaad rakhna mera city Muzaffarnagar hai?") == "force"


def test_memory_stale_while_revalidate_wifi_never_blocks(isolated_engines):
    mem = ContextMemory(memory_path=isolated_engines.tmp_path)
    mem.ltm_client = None
    mem.summary_client = None
    mem._net_info_cache["ssid"] = "OldWiFi"
    mem._net_info_expiry["ssid"] = time.time() - 10.0

    def _slow_probe():
        time.sleep(0.25)
        return "FreshWiFi"

    mem._probe_wifi_ssid_sync = _slow_probe

    t0 = time.perf_counter()
    first_val = mem._get_wifi_ssid()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert first_val == "OldWiFi"
    assert elapsed_ms < 40.0

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if mem._net_info_cache.get("ssid") == "FreshWiFi":
            break
        time.sleep(0.05)

    assert mem._get_wifi_ssid() == "FreshWiFi"


def test_behavioral_details_global_vs_ctx_telemetry_split(isolated_engines):
    beh = isolated_engines.beh
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Code mein comments mat daalna",
        "meaning": "User wants zero inline comments in code",
        "trigger_contexts": "python, javascript, coding",
        "confidence": 0.92,
    })
    beh._upsert_pattern({
        "type": "routine",
        "scope": "contextual",
        "domain": "scheduling",
        "topic": "coding_schedule",
        "raw_statement": "Main raat ko coding schedule rakhta hoon",
        "meaning": "User prefers scheduling coding sessions at night",
        "trigger_contexts": "study timetable, daily schedule, night routine",
        "confidence": 0.88,
    })

    fast_det = beh.format_fast_ephemeral_details(current_command="Aaj ka weather batao")
    assert fast_det["global_count"] == 1
    assert fast_det["ctx_count"] == 0
    assert fast_det["total"] == 1

    ag_det = beh.format_ephemeral_details(
        current_command="Mera night coding schedule timetable banao",
        english_query="create my night coding schedule timetable",
        domains=["scheduling"],
    )
    assert ag_det["global_count"] == 1
    assert ag_det["ctx_count"] == 1
    assert ag_det["total"] == 2


def test_cold_session_recall_with_empty_recent_history(isolated_engines):
    ltm = isolated_engines.ltm
    beh = isolated_engines.beh
    mem = isolated_engines.mem

    ltm.record_triplet("User", "HAS_NAME", "Kaif Ansari")
    ltm.record_triplet("User", "HAS_EMAIL", "kaif.ansari.global@gmail.com")
    ltm.record_triplet("User", "HAS_FRIEND", "Sahil")
    ltm.record_triplet("Sahil", "HAS_PHONE", "9876543210")
    beh._upsert_pattern({
        "type": "preference",
        "scope": "global",
        "domain": "coding",
        "topic": "code_comments",
        "raw_statement": "Code mein comments mat daalna",
        "meaning": "User wants clean production code with zero inline comments",
        "trigger_contexts": "python, coding",
        "confidence": 0.95,
    })

    mem.master_history = []
    obs = _execute_memory_action_local(
        {"lifetime_recall": [{"entity": "User", "relation": "ALL"}]},
        mem,
    )
    assert "Kaif Ansari" in obs
    assert "kaif.ansari.global@gmail.com" in obs
    assert "Sahil" in obs
    assert "9876543210" in obs

    ctx = mem.get_ephemeral_context(mode="agentic", current_command="Ek Python script bana do")
    assert "zero inline comments" in ctx.lower()
