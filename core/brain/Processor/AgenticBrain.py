import json
import os
import re
import time
import tempfile
from typing import Dict, Optional
import tiktoken
from core.brain.config import CONFIG, GUI_VISION_MODE
from core.logger.logger import logger
from core.brain.executor import execute_single_tool_sync
from core.ui.agent_status import update_agent_status
from core.brain.Providers import get_primary_provider, get_fallback_provider
from core.brain.Processor.Prompts import AGENT_SYSTEM_PROMPT, get_native_tools, get_all_tools
from core.brain.prompts import build_agentic_system_prompt
from core.brain.Processor.FastBrain import make_result, clean_json_string
from core.ui.typing_status import launch_popup, update_typing_status
from core.utils.shutdown import is_shutdown
from core.ui.telegram_status import send_telegram_update, clear_telegram_context
from core.ui.terminalUi import terminal_ui

try:
    TOKENIZER = tiktoken.get_encoding("cl100k_base")
except Exception:
    TOKENIZER = None


_SECRET_PATTERNS = [
    (re.compile(r'\b(sk-[A-Za-z0-9_\-]{20,})'), 8, 4),
    (re.compile(r'\b(gsk_[A-Za-z0-9_\-]{20,})'), 8, 4),
    (re.compile(r'\b(sk_[A-Za-z0-9_\-]{20,})'), 8, 4),
    (re.compile(r'\b(b10_[A-Za-z0-9._\-]{20,})'), 8, 4),
    (re.compile(r'\b(tvly-dev-[A-Za-z0-9_\-]{20,})'), 12, 4),
    (re.compile(r'\b(tvly-[A-Za-z0-9_\-]{20,})'), 8, 4),
    (re.compile(r'\b(AQ\.[A-Za-z0-9_\-]{20,})'), 12, 4),
    (re.compile(r'\b([A-Fa-f0-9]{40,})'), 8, 4),
]


def mask_secrets_in_text(text: str) -> str:
    if not text:
        return text
    masked = text
    for pattern, head_len, tail_len in _SECRET_PATTERNS:
        def _mask(match, hl=head_len, tl=tail_len):
            full = match.group(1)
            if len(full) <= hl + tl + 3:
                return "***REDACTED***"
            return f"{full[:hl]}...{full[-tl:]}"
        masked = pattern.sub(_mask, masked)
    return masked


_FINAL_EMOTION_TAGS = frozenset({
    "cheerful", "calm", "focused", "sad", "happy", "excited", "serious",
    "curious", "confident", "friendly", "warm", "helpful", "neutral",
    "thoughtful", "apologetic", "playful", "proud", "empathetic",
    "reassuring", "enthusiastic", "concerned", "witty", "direct",
    "analytical", "sharp", "polite", "professional", "relieved",
    "grateful", "encouraging", "gentle", "firm", "alert",
})

_EMOTION_PREFIX_RE = re.compile(r"^\s*\[([a-zA-Z_-]{2,24})\]\s*(.+)", re.DOTALL)

_RAW_TOOL_MARKUP_RE = re.compile(
    r"(?:<\s*/?\s*(?:tool_call|function_call|invoke|thought|think)\b|\"tool_calls\"\s*:|\"function\"\s*:\s*\{)",
    re.IGNORECASE,
)

_STALLING_OR_PLANNING_RE = re.compile(
    r"(?:\b(?:let\s+me\s+(?!know\b)|now\s+let\s+me|i['’]ll\s+(?:check|find|run|fetch|search|read|open|look|retrieve|execute|inspect|verify|get|try)|"
    r"i\s+will\s+(?:check|find|run|fetch|search|read|open|look|retrieve|execute|inspect|verify|get|try)|"
    r"i\s+need\s+to\s+(?:check|find|run|fetch|search|read|open|call|use|inspect|verify)|"
    r"ek\s+second|ek\s+minute|thoda\s+ruko|check\s+kar\s+raha|dekh\s+raha|"
    r"dhoond\s+raha|nikal\s+raha|khol\s+raha|padh\s+raha|bhej\s+raha|"
    r"checking\s+now|searching\s+now|fetching\s+now|running\s+the|please\s+wait|one\s+moment|hold\s+on)\b)",
    re.IGNORECASE,
)


def _looks_like_planning_or_stalling(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return True
    if stripped.startswith(("{", "[", "<")) or _RAW_TOOL_MARKUP_RE.search(stripped):
        return True
    if len(stripped) < 140:
        if stripped.endswith("..."):
            return True
        if _STALLING_OR_PLANNING_RE.search(stripped):
            return True
    else:
        head = stripped[:160]
        if re.match(r"^(?:i\s+need\s+to|first,\s+i\s+(?:need|will|'ll)|my\s+plan\s+is|step\s+1\s*:)", head, re.IGNORECASE):
            return True
    return False


def _is_implicit_final_reply(raw_content: str) -> bool:
    stripped = (raw_content or "").strip()
    if not stripped:
        return False
    match = _EMOTION_PREFIX_RE.match(stripped)
    if not match:
        return False
    tag = match.group(1).strip().lower()
    body = match.group(2).strip()
    if tag not in _FINAL_EMOTION_TAGS or len(body) < 4:
        return False
    if _looks_like_planning_or_stalling(body):
        return False
    return True


def _is_persistent_plain_reply(raw_content: str, prev_no_tool_content: str, has_executed_tools: bool) -> bool:
    stripped = (raw_content or "").strip()
    if not stripped or _looks_like_planning_or_stalling(stripped):
        return False
    if prev_no_tool_content:
        cur_norm = re.sub(r"\s+", " ", stripped).lower()
        prev_norm = re.sub(r"\s+", " ", prev_no_tool_content).lower()
        if cur_norm == prev_norm and len(stripped) >= 4:
            return True
    if len(stripped) >= 60 and (has_executed_tools or "\n" in stripped):
        return True
    return False


def count_tokens(text: str) -> int:
    if not text:
        return 0
    if TOKENIZER:
        try:
            return len(TOKENIZER.encode(str(text)))
        except Exception:
            pass
    return len(str(text)) // 4


def optimize_observation(text: str, max_chars: int = 10000) -> str:
    if not text:
        return "Observation: Empty result."
    text_str = str(text)
    if len(text_str) <= max_chars:
        return text_str

    if _is_failure_prefix(text_str) and len(text_str) <= 5000:
        return text_str

    if "Vault Search Results" in text_str:
        lines = text_str.split('\n')
        metadata_lines = []
        content_lines = []
        in_content = False
        for line in lines:
            if "CONTENT:" in line:
                in_content = True
                metadata_lines.append(line)
                continue
            if in_content:
                content_lines.append(line)
            else:
                metadata_lines.append(line)

        metadata_str = "\n".join(metadata_lines)
        content_str = "\n".join(content_lines)

        if len(metadata_str) + len(content_str) <= max_chars:
            return text_str

        half = (max_chars - len(metadata_str) - 50) // 2
        if half > 0:
            content_truncated = f"{content_str[:half]}\n...[TRUNCATED {len(content_str) - (half*2)} CHARS]...\n{content_str[-half:]}"
        else:
            content_truncated = content_str[:100] + "...[TRUNCATED]..."

        return metadata_str + "\n" + content_truncated

    if "=== DAILY SUMMARIES" in text_str:
        idx = text_str.index("=== DAILY SUMMARIES")
        raw_part = text_str[:idx].rstrip()
        summary_part = text_str[idx:]

        summary_budget = min(len(summary_part), max_chars // 2)
        if len(summary_part) > summary_budget:
            summary_part = summary_part[:summary_budget] + "\n...[SUMMARIES TRUNCATED]..."

        raw_budget = max_chars - len(summary_part) - 50
        if raw_budget < 500:
            raw_budget = 500

        if len(raw_part) > raw_budget:
            head = raw_budget // 2
            tail = raw_budget - head - 40
            raw_part = (
                raw_part[:head]
                + f"\n...[TRUNCATED {len(raw_part) - raw_budget} CHARS]...\n"
                + raw_part[-tail:]
            )

        return raw_part + "\n\n" + summary_part

    if "=== RECENT MESSAGES" in text_str:
        half = max_chars // 2
        return text_str[:half] + "\n...[TRUNCATED]...\n" + text_str[-half:]

    half = max_chars // 2
    return (
        f"{text_str[:half]}\n...[TRUNCATED {len(text_str) - max_chars} CHARS]...\n{text_str[-half:]}"
    )


def _is_failure_prefix(text: str) -> bool:
    payload = str(text or "").strip()
    if not payload:
        return True

    if payload.startswith("[") and " Result]:" in payload[:80]:
        _, sep, rest = payload.partition("]:")
        payload = rest.strip() if sep else payload

    if payload.startswith("Observation:"):
        payload = payload[len("Observation:"):].strip()

    if not payload:
        return True

    mcp_tag_match = re.match(r"^\[MCP(?::[^\]]+)?\]\s*", payload, re.IGNORECASE)
    if mcp_tag_match:
        mcp_inner = payload[mcp_tag_match.end():].strip()
        if not mcp_inner:
            return True
        inner_head = mcp_inner[:200].lower()
        if re.match(r"^#{1,6}\s*error\b", inner_head) or inner_head.startswith(
            (
                "[error]",
                "[failed]",
                "error:",
                "error ->",
                "<error>",
                "traceback (most recent call last):",
            )
        ):
            return True
        return False

    lower_payload = payload.lower()
    head_lower = lower_payload[:200]

    if "action_required:" in head_lower or "do not retry" in head_lower:
        return True

    if payload.startswith("Error ->") or payload.startswith("Error:"):
        return True

    if lower_payload.startswith("<error>"):
        return True

    failure_markers = (
        "[error]",
        "[failed]",
        "[critical syntax error",
        "traceback (most recent call last)",
        "error ->",
        "failed to ",
        "could not ",
        "cannot ",
        "can't ",
        "unavailable",
        "not connected",
        "not found",
        "not available",
        "timed out",
        "timeout",
        "missing",
        "❌",
        "🚫",
        "python script failed",
        "python code blocked",
        "python script timed out",
        "python execution crashed",
        "terminal execution crashed",
        "terminal command timed out",
        "ssh command timed out",
        "ssh execution crashed",
    )
    return head_lower.startswith(failure_markers)


def update_confirmed_facts(
    facts_ledger: Dict[str, str], action_key: str, action_detail: str, observation: str
) -> None:
    obs_str = str(observation).strip()
    if not obs_str or _is_failure_prefix(obs_str):
        return

    if action_key == "execute_terminal_command":
        facts_ledger[f"Terminal ({action_detail[:30]})"] = (
            obs_str[:150].replace("\n", " ").strip()
        )
    elif action_key == "memory_actions":
        clean_mem = obs_str.replace("Observation:", "").replace("\n", " | ").strip()
        facts_ledger[f"Memory ({action_detail[:35]})"] = clean_mem[:350]
    elif action_key == "search_actions":
        facts_ledger[f"Search ({action_detail[:30]})"] = (
            obs_str[:150].replace("\n", " ").strip()
        )
    elif action_key == "file_operations":
        facts_ledger[f"File Op ({action_detail[:30]})"] = (
            obs_str[:100].replace("\n", " ").strip()
        )
    elif action_key == "run_python_code":
        facts_ledger["Last Python Output"] = obs_str[:150].replace("\n", " ").strip()
    elif action_key in ("email_action", "whatsapp_action", "telegram_action"):
        clean_summary = obs_str.replace("Observation:", "").replace("\n", " ").strip()
        facts_ledger[f"Communication ({action_key} {action_detail[:25]})"] = clean_summary[:300]
    elif action_key == "mobile_action":
        clean_mob = obs_str.replace("Observation:", "").replace("\n", " | ").strip()
        facts_ledger[f"Mobile ({action_detail[:35]})"] = clean_mob[:350]
    elif action_key == "file_transfer_action":
        clean_xfer = obs_str.replace("Observation:", "").replace("\n", " ").strip()
        facts_ledger[f"File Transfer ({action_detail[:30]})"] = clean_xfer[:250]
    elif action_key == "screen_canvas":
        try:
            from tools.SystemTools.ScreenCanvasTool import get_canvas_state_snapshot
            snap = get_canvas_state_snapshot()
            cnt = int(snap.get("count") or 0)
            if cnt == 0:
                facts_ledger["Screen Canvas State"] = (
                    f"Empty (0 active | visible={snap.get('visible', True)} | "
                    f"capture_excluded={snap.get('exclude_from_capture', True)})"
                )
            else:
                summaries = [it.get("summary", it.get("id", "")) for it in (snap.get("items") or [])[:8]]
                extra = f" (+{cnt - 8} more)" if cnt > 8 else ""
                facts_ledger["Screen Canvas State"] = (
                    f"{cnt} active (visible={snap.get('visible', True)}, "
                    f"capture_excluded={snap.get('exclude_from_capture', True)}): "
                    f"{', '.join(summaries)}{extra}"
                )[:360]
        except Exception:
            clean_cv = obs_str.replace("Observation:", "").replace("\n", " | ").strip()
            facts_ledger["Screen Canvas State"] = clean_cv[:320]
    elif action_key == "ask_user":
        clean_ans = obs_str.replace("Observation:", "").replace("\n", " ").strip()
        facts_ledger[f"User Clarified ({action_detail[:35]})"] = clean_ans[:350]
    elif action_key.startswith("mcp__"):
        clean_mcp = obs_str.replace("Observation:", "").replace("\n", " ").strip()
        facts_ledger[f"MCP ({action_key[:40]})"] = clean_mcp[:300]


def _extract_error_summary(obs: object, max_len: int = 140) -> str:
    text = str(obs or "").strip()
    if not text:
        return ""
    if text.startswith("[") and " Result]:" in text[:80]:
        _, _, rest = text.partition("]:")
        text = rest.strip()
    if text.startswith("Observation:"):
        text = text[len("Observation:"):].strip()
    non_empty = [line.strip() for line in text.splitlines() if line.strip()]
    if not non_empty:
        return mask_secrets_in_text(text)[:max_len]
    first = non_empty[0]
    if len(non_empty) > 1 and re.search(r"#{1,6}\s*error\s*$", first, re.IGNORECASE):
        combined = f"{first} {non_empty[1]}"
        return mask_secrets_in_text(combined)[:max_len]
    return mask_secrets_in_text(first)[:max_len]


_GUI_ELEMENTS_BLOCK_RE = re.compile(
    r"(Detected Elements \(\d+[^\n]*\):|DETECTED ELEMENTS:)\n.*?(?=\n\[[A-Za-z0-9_]+ Result\]:|\s*</Result>)",
    re.DOTALL,
)


def _compress_stale_gui_observations(scratchpad: str) -> str:
    if not scratchpad or ("Detected Elements (" not in scratchpad and "DETECTED ELEMENTS:" not in scratchpad):
        return scratchpad
    return _GUI_ELEMENTS_BLOCK_RE.sub(
        r"\1 [stale element list collapsed — use only the latest step]",
        scratchpad,
    )


_STEP_BLOCK_RE = re.compile(r'(?m)^<Step number="(\d+)">\n(.*?)\n</Step>', re.DOTALL)
_RESULT_TAG_RE = re.compile(r"<Result>(.*?)</Result>", re.DOTALL)
_THOUGHT_TAG_RE = re.compile(r"<Thought>(.*?)</Thought>", re.DOTALL)


def _compact_old_scratchpad_steps(scratchpad: str, keep_recent: int = 10, max_chars: int = 120000) -> str:
    if not scratchpad or len(scratchpad) <= max_chars:
        return scratchpad
    matches = list(_STEP_BLOCK_RE.finditer(scratchpad))
    if len(matches) <= keep_recent:
        return scratchpad

    older_matches = matches[:-keep_recent]
    parts = []
    cursor = 0
    for m in older_matches:
        parts.append(scratchpad[cursor:m.start()])
        step_num = m.group(1)
        body = m.group(2)

        def _trim_thought(tm):
            t = tm.group(1).strip()
            if len(t) <= 260:
                return tm.group(0)
            return f"<Thought>{t[:240]}... [compacted]</Thought>"

        def _trim_result(rm):
            r = rm.group(1).strip()
            if len(r) <= 360:
                return rm.group(0)
            return f"<Result>{r[:320]}... [compacted {len(r)} chars]</Result>"

        body = _THOUGHT_TAG_RE.sub(_trim_thought, body, count=1)
        body = _RESULT_TAG_RE.sub(_trim_result, body, count=1)
        parts.append(f'<Step number="{step_num}">\n{body}\n</Step>')
        cursor = m.end()

    parts.append(scratchpad[cursor:])
    return "".join(parts)


_PROVIDER_COOLDOWN_UNTIL: Dict[tuple, float] = {}


def _provider_cache_key(provider) -> tuple:
    return (
        provider.__class__.__name__,
        str(getattr(provider, "base_url", "") or ""),
        str(getattr(provider, "model", "") or ""),
    )


def _is_provider_in_cooldown(provider) -> bool:
    if provider is None:
        return False
    key = _provider_cache_key(provider)
    until = _PROVIDER_COOLDOWN_UNTIL.get(key)
    if until is None:
        return False
    if time.monotonic() >= until:
        _PROVIDER_COOLDOWN_UNTIL.pop(key, None)
        return False
    return True


def _mark_provider_cooldown(provider, ttl_seconds: float, reason: str = "") -> None:
    if provider is None:
        return
    key = _provider_cache_key(provider)
    _PROVIDER_COOLDOWN_UNTIL[key] = time.monotonic() + max(30.0, float(ttl_seconds))
    logger.warning(
        f"Provider {provider.__class__.__name__} ({getattr(provider, 'model', '')}) "
        f"placed in {int(ttl_seconds)}s cooldown ({reason or 'failure'})."
    )


def _is_billing_error_text(error_msg: str) -> bool:
    lower = str(error_msg or "").lower()
    return (
        " 402" in error_msg
        or "http 402" in lower
        or '"code":"402"' in lower
        or '"code": "402"' in lower
        or "trial_expired" in lower
        or "trial has expired" in lower
        or "payment required" in lower
        or "insufficient_quota" in lower
        or "insufficient_balance" in lower
        or "credit balance" in lower
        or "billing" in lower
    )


def _sync_gui_vision_mode(provider) -> bool:
    if GUI_VISION_MODE == "off":
        enabled = False
    elif GUI_VISION_MODE == "on":
        enabled = True
    else:
        enabled = bool(provider.supports_vision()) if hasattr(provider, "supports_vision") else True
    try:
        from tools.SystemTools.GuiTools import set_gui_vision_enabled
        set_gui_vision_enabled(enabled)
    except Exception:
        pass
    return enabled


def _describe_agentic_gui_action(value: dict) -> str:
    if not isinstance(value, dict):
        return "GUI"
    gui_action = value.get("action", "")
    if gui_action == "observe":
        return "Observing Screen"
    if gui_action in ["click_by_id", "double_click_by_id", "right_click_by_id"]:
        return f"Clicking #{value.get('element_id', '?')}"
    if gui_action == "type":
        return "Typing Text"
    if gui_action == "sequence":
        seq_steps = value.get("steps") or []
        return f"GUI Sequence ({len(seq_steps)} steps)"
    if gui_action == "focus_window":
        return f"Focus: {str(value.get('window_title') or '')[:35]}"
    if gui_action == "list_windows":
        return "Listing Open Windows"
    if gui_action == "wait":
        return f"Waiting {value.get('wait_seconds') or value.get('wait_after_action') or 2}s"
    if gui_action == "zoom_region":
        return f"Zooming {value.get('region') or 'region'}"
    if gui_action == "drag_and_drop":
        return "Dragging"
    if gui_action in ["press_key", "hotkey"]:
        return "Pressing Keys"
    if gui_action in ["scroll_down", "scroll_up"]:
        return "Scrolling"
    return f"GUI: {gui_action}"


def run_agentic_loop(
    raw_command: str, context: str, memory_instance=None, silent: bool = False
) -> Dict[str, any]:
    try:
        from core.main.CommandHandler import set_active_brain, drain_fast_chain_to_feedback
        set_active_brain("agentic")
        drain_fast_chain_to_feedback(memory_instance)
    except Exception:
        pass
    try:
        from core.voice.stt import close_follow_up_window
        close_follow_up_window(hide_popup=True)
    except Exception:
        pass

    gui_session_state = {"guard_started": False, "aura_active": False}
    try:
        return _run_agentic_loop_core(
            raw_command=raw_command,
            context=context,
            memory_instance=memory_instance,
            silent=silent,
            gui_session_state=gui_session_state,
        )
    finally:
        if gui_session_state.get("guard_started"):
            try:
                from tools.SystemTools.GuiTools import stop_gui_abort_guard
                stop_gui_abort_guard()
            except Exception:
                pass
            gui_session_state["guard_started"] = False
        if gui_session_state.get("aura_active"):
            try:
                from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                sync_gui_aura_for_foreground(active=False, owner="agentic")
            except Exception:
                pass
            gui_session_state["aura_active"] = False


def _run_agentic_loop_core(
    raw_command: str,
    context: str,
    memory_instance=None,
    silent: bool = False,
    gui_session_state: Optional[Dict[str, bool]] = None,
) -> Dict[str, any]:
    if gui_session_state is None:
        gui_session_state = {"guard_started": False, "aura_active": False}
    logger.info("🤖 AGENTIC LOOP INITIATED (Primary: PrimaryProvider | Fallback: FallbackProvider)...")
    try:
        primary_provider = get_primary_provider()
        fallback_provider = get_fallback_provider()
        current_provider = primary_provider
        logger.info(f"✅ Primary provider loaded: {primary_provider.__class__.__name__}")
    except Exception as e:
        logger.error(f"❌ Failed to initialize primary provider: {e}")
        try:
            current_provider = get_fallback_provider()
            fallback_provider = current_provider
            logger.info(f"🔄 Using fallback provider: {current_provider.__class__.__name__}")
        except Exception as e2:
            logger.error(f"❌ All providers failed to initialize: {e2}", extra={"ui_shown": True})
            msg = "Bhai, AI provider start nahi ho pa raha. Check API keys."
            terminal_ui.show_notice("Agentic", msg, level="error")
            send_telegram_update(final_response=msg)
            clear_telegram_context()
            return make_result(msg, priority="high", is_agentic=True, agent_executed=True)

    if (
        _is_provider_in_cooldown(current_provider)
        and fallback_provider is not None
        and fallback_provider is not current_provider
        and not _is_provider_in_cooldown(fallback_provider)
    ):
        logger.info(
            f"Skipping {current_provider.__class__.__name__} (cooldown active) -> starting on {fallback_provider.__class__.__name__}"
        )
        current_provider = fallback_provider

    _sync_gui_vision_mode(current_provider)

    recent_context_xml = (
        memory_instance.get_agentic_fast_context()
        if memory_instance
        else "<Recent_Context>\nNo recent conversation.\n</Recent_Context>"
    )

    static_snapshot = ""
    if memory_instance and hasattr(memory_instance, "get_static_ephemeral_context"):
        try:
            static_snapshot = memory_instance.get_static_ephemeral_context(
                current_command=raw_command
            )
        except Exception as e:
            logger.warning(f"Static ephemeral snapshot failed: {e}")
            static_snapshot = ""

    if static_snapshot:
        scratchpad = f"""<Mission>
User Command: "{raw_command}"
</Mission>

{recent_context_xml}

<System_Snapshot>
{static_snapshot}
</System_Snapshot>

<Thought_Trail>
"""
    else:
        scratchpad = f"""<Mission>
User Command: "{raw_command}"
</Mission>

{recent_context_xml}

<Thought_Trail>
"""

    _raw_max_steps = CONFIG.get("AGENT_MAX_STEPS", 200)
    try:
        _config_max_steps = int(_raw_max_steps)
    except (ValueError, TypeError):
        logger.warning(f"Invalid AGENT_MAX_STEPS='{_raw_max_steps}', defaulting to 200.")
        _config_max_steps = 200
    max_steps = max(10, min(_config_max_steps, 200))
    if _config_max_steps > 200:
        logger.warning(f"AGENT_MAX_STEPS={_config_max_steps} exceeds safe limit. Capping to 200.")
    timeout_seconds = CONFIG.get("AGENT_TIMEOUT", 300)
    retry_limit = CONFIG.get("AGENT_RETRY_LIMIT", 2)
    step = 0
    total_loop_tokens = 0
    start_time = time.time()

    completed_actions = set()
    confirmed_facts = {}
    pending_image_payloads = []

    metadata_tracker = {
        "apps_opened": [],
        "apps_closed": [],
        "files_touched": [],
        "system_events": [],
    }
    all_executed_tools = []
    had_system_failure = False
    had_live_override = False
    had_user_cancel = False
    had_major_edit = False

    if memory_instance and not hasattr(memory_instance, "ephemeral"):
        memory_instance.ephemeral = {}
    ephemeral = memory_instance.ephemeral if memory_instance else {}

    cmd_source = str(ephemeral.get("command_source") or "").strip() if isinstance(ephemeral, dict) else ""
    mute_voice = bool(ephemeral.get("command_mute_voice", False)) if isinstance(ephemeral, dict) else False
    response_tags = []
    if cmd_source == "telegram_bot":
        response_tags.append("telegram")
    elif silent:
        response_tags.append("silent")
    if mute_voice and "silent" not in response_tags:
        response_tags.append("silent")

    native_tools = get_all_tools()
    zero_arg_tools = set()
    for _tool_wrapper in native_tools:
        for _fn_decl in getattr(_tool_wrapper, "function_declarations", None) or []:
            _fn_name = getattr(_fn_decl, "name", "")
            _fn_params = getattr(_fn_decl, "parameters", None)
            _fn_req = getattr(_fn_params, "required", None) if _fn_params is not None else None
            _fn_props = getattr(_fn_params, "properties", None) if _fn_params is not None else None
            if _fn_name and not _fn_req and (_fn_name.startswith("mcp__") or not _fn_props):
                zero_arg_tools.add(_fn_name)

    panic_step = max_steps - 2
    active_domains = ephemeral.get("active_domains") or [
        ephemeral.get("current_domain", "general_none")
    ]
    dynamic_agent_prompt = build_agentic_system_prompt(
        base_agent_prompt=AGENT_SYSTEM_PROMPT,
        domains=active_domains,
        raw_command=raw_command,
        context=context,
        max_steps=max_steps,
        panic_step=panic_step,
    )
    try:
        from core.mcp.MCPManager import mcp_manager
        mcp_summary = mcp_manager.get_prompt_summary()
        if mcp_summary:
            dynamic_agent_prompt = f"{dynamic_agent_prompt}\n\n{mcp_summary}"
    except Exception:
        pass

    consecutive_provider_failures = 0
    consecutive_no_tool_steps = 0
    last_no_tool_content = ""

    while step < max_steps:
        elapsed = time.time() - start_time
        if elapsed > timeout_seconds:
            logger.warning(f"⏰ Agent loop timeout after {elapsed:.1f} seconds", extra={"ui_shown": True})
            timeout_msg = mask_secrets_in_text("Task was taking too long and timed out. Please try again or provide a simpler command.")
            terminal_ui.show_notice("Agentic", f"Task timed out after {elapsed:.0f}s", level="error")
            if not silent:
                update_agent_status(
                    step=0,
                    total_steps=max_steps,
                    thought="Task timed out",
                    action="",
                    action_detail="",
                    tokens=total_loop_tokens,
                )
                launch_popup()
                update_typing_status("completed", timeout_msg)
            send_telegram_update(final_response=timeout_msg)
            clear_telegram_context()
            return make_result(timeout_msg, priority="high", is_agentic=True, agent_executed=True)

        if is_shutdown():
            logger.warning("🛑 Shutdown signal detected. Aborting Agentic Loop immediately.", extra={"ui_shown": True})
            msg = "Shutdown signal received. Task aborted."
            if not silent:
                update_agent_status(
                    step=0,
                    total_steps=max_steps,
                    thought="Shutdown requested",
                    action="ABORT",
                    action_detail="",
                    tokens=total_loop_tokens,
                )
            send_telegram_update(final_response=msg)
            clear_telegram_context()
            return make_result(msg, priority="high", is_agentic=True, agent_executed=True)

        logger.info(
            f"🔄 Agent Loop Step {step + 1}/{max_steps} (Provider: {current_provider.__class__.__name__})"
        )

        live_feedback = ""
        override_block = "[⚡ LIVE OVERRIDES]\nNone"

        if memory_instance and hasattr(memory_instance, "get_and_clear_feedback"):
            live_feedback = memory_instance.get_and_clear_feedback()

        if live_feedback:
            had_live_override = True
            logger.warning(f"🚨 User injected live feedback: {live_feedback}", extra={"ui_shown": True})
            terminal_ui.show_notice("Live Override", live_feedback[:120], level="info")
            override_block = (
                f"[⚡ LIVE OVERRIDES]\n🛑 CRITICAL USER UPDATE: {live_feedback}"
            )
            scratchpad += f"\n[⚡ SYSTEM EVENT: User provided live feedback -> '{live_feedback}'. Adapting strategy.]\n"

        panic_warning = (
            f"⚠️ WARNING: You are running out of steps! Execute final action NOW."
            if step + 1 >= max_steps - 1
            else ""
        )
        completed_list = (
            "\n".join([f"- {act}" for act in completed_actions])
            if completed_actions
            else "None yet."
        )

        facts_list = (
            "\n".join([f"- {k}: {v}" for k, v in confirmed_facts.items()])
            if confirmed_facts
            else "No confirmed facts pinned yet."
        )

        if memory_instance and hasattr(memory_instance, "get_dynamic_ephemeral_context"):
            ephemeral_prompt = memory_instance.get_dynamic_ephemeral_context(
                current_command=raw_command
            )
        elif memory_instance and hasattr(memory_instance, "get_ephemeral_context"):
            try:
                ephemeral_prompt = memory_instance.get_ephemeral_context(
                    mode="agentic", current_command=raw_command
                )
            except TypeError:
                ephemeral_prompt = memory_instance.get_ephemeral_context(mode="agentic")
        else:
            ephemeral_prompt = ""
            if ephemeral.get("connected_devices"):
                ephemeral_prompt += f"\n[EPHEMERAL: Active Connected Phones = {', '.join(ephemeral['connected_devices'])}]"
            if ephemeral.get("last_generated_image"):
                ephemeral_prompt += f"\n[EPHEMERAL: Last generated image = {ephemeral['last_generated_image']}]"
            if ephemeral.get("last_screenshot"):
                ephemeral_prompt += f"\n[EPHEMERAL: Last screenshot taken = {ephemeral['last_screenshot']}]"

        prompt = f"""[BUDGET TRACKER]
Current Step: {step + 1} out of {max_steps}. {panic_warning}

<Confirmed_Facts>
{facts_list}
</Confirmed_Facts>

[COMPLETED ACTIONS (DO NOT REPEAT)]
{completed_list}

[MEMORY & CONTEXT]
{context}

{ephemeral_prompt}

{override_block}

[SCRATCHPAD]
{scratchpad}

=========================================
[🛑 CURRENT STATE & DIRECTIVE]
Based on the <Mission>, <Confirmed_Facts>, [LIVE OVERRIDES], and the <Thought_Trail> above, determine your absolute next step natively.
The <System_Snapshot> inside the scratchpad is the FROZEN system state captured at Step 1 (identity, paths, preferences). The [NETWORK] and [RUNTIME] blocks above show the LIVE current values — always prefer those for time, WiFi, IP, phone connections, and pending confirmations.
If the <Mission> is fully complete, call 'complete_task'.
"""

        try:
            if not silent:
                update_agent_status(
                    step=step + 1,
                    total_steps=max_steps,
                    thought="Thinking...",
                    action="THINKING",
                    action_detail="",
                    tokens=total_loop_tokens,
                )

            ai_response = {}
            step_raw_content = ""
            step_images = list(pending_image_payloads)
            max_api_retries = 10
            provider_switched = (current_provider is fallback_provider)
            for attempt in range(max_api_retries):
                vision_allowed = _sync_gui_vision_mode(current_provider)
                use_images = bool(step_images and vision_allowed)
                try:
                    if use_images:
                        user_content = [{"type": "text", "text": prompt}] + step_images
                        messages = [
                            {"role": "system", "content": dynamic_agent_prompt},
                            {"role": "user", "content": user_content}
                        ]
                    else:
                        effective_prompt = prompt
                        if step_images and not vision_allowed:
                            effective_prompt = (
                                prompt
                                + "\n[SYSTEM NOTICE: Active model is text-only (vision disabled). "
                                "No image is attached. Rely on the text Detected Elements list, "
                                "states, zones, and keyboard shortcuts.]"
                            )
                        messages = [
                            {"role": "system", "content": dynamic_agent_prompt},
                            {"role": "user", "content": effective_prompt}
                        ]

                    if hasattr(current_provider, "generate_stream"):
                        raw_thought_text = ""
                        content_text = ""
                        tool_delta_text = ""
                        rc_pending = ""
                        ct_pending = ""
                        tcd_pending = ""
                        thought_tokens = 0
                        content_tokens = 0
                        tool_delta_tokens = 0
                        streaming_tool_names = []
                        ui_dirty = False
                        tool_calls = []
                        last_finish_reason = ""
                        last_ui_update = 0.0
                        for chunk in current_provider.generate_stream(
                            messages=messages,
                            tools=native_tools,
                            temperature=0.1,
                            max_tokens=16384,
                        ):
                            if chunk.get("error"):
                                raise Exception(chunk["error"])

                            fr = chunk.get("finish_reason", "")
                            if fr:
                                last_finish_reason = str(fr)

                            rc = chunk.get("reasoning_content", "")
                            if rc:
                                raw_thought_text += rc
                                rc_pending += rc
                                ui_dirty = True

                            ct = chunk.get("content", "")
                            if ct:
                                content_text += ct
                                ct_pending += ct
                                ui_dirty = True

                            tcd = chunk.get("tool_call_delta", "")
                            if tcd:
                                tool_delta_text += tcd
                                tcd_pending += tcd
                                ui_dirty = True

                            active_tools = chunk.get("active_tools")
                            if active_tools:
                                streaming_tool_names = active_tools
                                ui_dirty = True

                            if ui_dirty and not silent:
                                now = time.monotonic()
                                if (now - last_ui_update) >= 0.08:
                                    if rc_pending:
                                        thought_tokens += count_tokens(rc_pending)
                                        rc_pending = ""
                                    if ct_pending:
                                        content_tokens += count_tokens(ct_pending)
                                        ct_pending = ""
                                    if tcd_pending:
                                        tool_delta_tokens += count_tokens(tcd_pending)
                                        tcd_pending = ""
                                    live_tokens = (
                                        total_loop_tokens
                                        + thought_tokens
                                        + content_tokens
                                        + tool_delta_tokens
                                    )
                                    live_thought = raw_thought_text.strip() or content_text.strip()
                                    if live_thought:
                                        display_thought = mask_secrets_in_text(live_thought)
                                    elif streaming_tool_names:
                                        display_thought = f"Preparing tool: {', '.join(streaming_tool_names)}..."
                                    else:
                                        display_thought = "Thinking..."
                                    update_agent_status(
                                        step=step + 1,
                                        total_steps=max_steps,
                                        thought=display_thought,
                                        action="THINKING",
                                        action_detail=", ".join(streaming_tool_names) if streaming_tool_names else "",
                                        tokens=live_tokens,
                                    )
                                    last_ui_update = now
                                    ui_dirty = False

                            tc = chunk.get("tool_calls", [])
                            if tc:
                                tool_calls = tc

                        thought_tokens = count_tokens(raw_thought_text)
                        content_tokens = count_tokens(content_text)
                        tool_tokens = (
                            count_tokens(tool_delta_text)
                            if tool_delta_text
                            else (count_tokens(json.dumps(tool_calls)) if tool_calls else 0)
                        )
                        output_tokens = thought_tokens + content_tokens + tool_tokens
                        total_loop_tokens += output_tokens

                        thought_text = raw_thought_text.strip() or content_text.strip() or "Analyzing context..."

                        if not silent and ui_dirty:
                            if raw_thought_text.strip() or content_text.strip():
                                final_display_thought = mask_secrets_in_text(thought_text)
                            elif streaming_tool_names:
                                final_display_thought = f"Preparing tool: {', '.join(streaming_tool_names)}..."
                            else:
                                final_display_thought = "Thinking..."
                            update_agent_status(
                                step=step + 1,
                                total_steps=max_steps,
                                thought=final_display_thought,
                                action="THINKING",
                                action_detail=", ".join(streaming_tool_names) if streaming_tool_names else "",
                                tokens=total_loop_tokens,
                            )

                        response = {
                            "content": content_text,
                            "reasoning_content": thought_text,
                            "tool_calls": tool_calls,
                            "error": None,
                            "finish_reason": last_finish_reason,
                        }
                    else:
                        response = current_provider.generate(
                            messages=messages,
                            tools=native_tools,
                            temperature=0.1,
                            max_tokens=16384,
                            stream=False,
                        )
                        if response.get("error"):
                            raise Exception(response["error"])

                        output_tokens = (
                            count_tokens(response.get("reasoning_content", ""))
                            + count_tokens(response.get("content", ""))
                            + count_tokens(json.dumps(response.get("tool_calls", [])))
                        )
                        total_loop_tokens += output_tokens

                    thought_text = response.get("reasoning_content") or response.get("content", "")
                    if thought_text is None:
                        thought_text = ""
                    thought_text = thought_text.strip() or "Analyzing context..."

                    tool_calls = response.get("tool_calls", [])
                    ordered_tool_calls = []
                    if tool_calls:
                        for tc in tool_calls:
                            func_name = tc["function"]["name"]
                            func_args = tc["function"]["arguments"]
                            if func_name == "complete_task":
                                ai_response["is_task_complete"] = True
                                ai_response["response"] = (
                                    func_args.get("response", "Task completed sir.")
                                    if isinstance(func_args, dict)
                                    else "Task completed sir."
                                )
                            else:
                                ai_response[func_name] = func_args
                                ordered_tool_calls.append((func_name, func_args))
                    if ordered_tool_calls:
                        ai_response["_ordered_tool_calls"] = ordered_tool_calls

                    ai_response["thought"] = thought_text

                    raw_content = response.get("content", "") or ""
                    step_raw_content = raw_content
                    raw_finish_reason = str(response.get("finish_reason", "") or "").lower()
                    raw_tool_calls = response.get("tool_calls", []) or []
                    
                    truncation_reasons = []
                    
                    if raw_finish_reason in ("length", "max_tokens", "token_limit"):
                        truncation_reasons.append(f"finish_reason={raw_finish_reason}")
                    
                    for tc in raw_tool_calls:
                        if not isinstance(tc, dict):
                            continue
                        func_block = tc.get("function")
                        if not isinstance(func_block, dict):
                            continue
                        tc_name = func_block.get("name", "?")
                        tc_args = func_block.get("arguments", "")
                        is_zero_arg = tc_name in zero_arg_tools
                        if isinstance(tc_args, dict):
                            if not tc_args and not is_zero_arg:
                                truncation_reasons.append(
                                    f"tool_call '{tc_name}' has EMPTY dict args — server returned unparsed args"
                                )
                            continue
                        if tc_args is None and is_zero_arg:
                            ai_response[tc_name] = {}
                            continue
                        if not isinstance(tc_args, str):
                            truncation_reasons.append(
                                f"tool_call '{tc_name}' args non-string type={type(tc_args).__name__}"
                            )
                            continue
                        stripped_args = tc_args.strip()
                        if stripped_args in ("", "{}", "null", "None"):
                            if is_zero_arg:
                                ai_response[tc_name] = {}
                                continue
                            truncation_reasons.append(
                                f"tool_call '{tc_name}' has EMPTY/void args (len={len(tc_args)}) — likely truncated upstream"
                            )
                            continue
                        if not stripped_args.endswith("}"):
                            truncation_reasons.append(
                                f"tool_call '{tc_name}' args not closed (len={len(tc_args)})"
                            )
                        try:
                            json.loads(tc_args)
                        except json.JSONDecodeError as jde:
                            truncation_reasons.append(
                                f"tool_call '{tc_name}' JSON invalid: {jde}"
                            )
                    
                    if ordered_tool_calls:
                        normalized_ordered = []
                        for o_name, o_args in ordered_tool_calls:
                            if not isinstance(o_args, dict) and o_name in zero_arg_tools:
                                normalized_ordered.append((o_name, {}))
                            else:
                                normalized_ordered.append((o_name, o_args))
                        ai_response["_ordered_tool_calls"] = normalized_ordered

                    if raw_content.strip():
                        lower_raw = raw_content.lower()
                        text_markers = [
                            "unterminated string",
                            "json decode failed",
                            "json decode error",
                            "failed to parse tool arguments",
                            "output was truncated",
                            "max_tokens",
                        ]
                        for marker in text_markers:
                            if marker in lower_raw:
                                truncation_reasons.append(f"text_marker='{marker}'")
                                break
                    
                    if truncation_reasons:
                        ai_response["_truncation_detected"] = True
                        ai_response["_truncation_reasons"] = truncation_reasons
                        ai_response.pop("is_task_complete", None)
                        ai_response.pop("response", None)
                        for k in list(ai_response.keys()):
                            if k not in ("thought", "_truncation_detected", "_truncation_reasons"):
                                ai_response.pop(k, None)
                        logger.warning(
                            f"🚨 TRUNCATION DETECTED | reasons={truncation_reasons} | "
                            f"content_chars={len(raw_content)} | tool_calls={len(raw_tool_calls)}"
                        )

                    pending_image_payloads = []
                    break

                except Exception as api_err:
                    error_msg = str(api_err)
                    error_lower = error_msg.lower()

                    is_vision_err = (
                        use_images
                        and GUI_VISION_MODE == "auto"
                        and hasattr(current_provider, "is_vision_unsupported_error")
                        and current_provider.is_vision_unsupported_error(error_msg)
                    )
                    if is_vision_err:
                        if hasattr(current_provider, "mark_non_vision"):
                            current_provider.mark_non_vision()
                        _sync_gui_vision_mode(current_provider)
                        model_name = getattr(current_provider, "model", current_provider.__class__.__name__)
                        logger.warning(
                            f"Provider model '{model_name}' rejected image input. Switching GUI to spatial text-only mode and retrying immediately.",
                            extra={"ui_shown": True},
                        )
                        terminal_ui.show_notice(
                            "Vision Fallback",
                            f"{model_name} is text-only — switched GUI to spatial text mode",
                            level="info",
                        )
                        continue

                    is_billing_error = _is_billing_error_text(error_msg)

                    is_quota_error = (
                        not is_billing_error
                        and (
                            "429" in error_msg
                            or "RESOURCE_EXHAUSTED" in error_msg
                            or "quota" in error_lower
                            or "rate limit" in error_lower
                        )
                    )

                    is_permanent_failure = (
                        is_billing_error
                        or "getaddrinfo failed" in error_lower
                        or "name or service not known" in error_lower
                        or "nodename nor servname" in error_lower
                        or "temporary failure in name resolution" in error_lower
                        or "name resolution" in error_lower
                        or "connection refused" in error_lower
                        or "invalid api key" in error_lower
                        or "unauthorized" in error_lower
                        or "model_not_found" in error_lower
                        or " 401" in error_msg
                        or " 403" in error_msg
                        or " 404" in error_msg
                    )

                    should_switch_provider = (not provider_switched) and (
                        is_quota_error or is_permanent_failure or attempt >= 2
                    )
                    should_abort = provider_switched and (is_quota_error or is_permanent_failure)

                    if should_switch_provider:
                        failed_provider = current_provider
                        if is_billing_error:
                            switch_reason = "billing/trial expired"
                            _mark_provider_cooldown(failed_provider, 600.0, switch_reason)
                        elif is_quota_error:
                            switch_reason = "quota limit"
                            _mark_provider_cooldown(failed_provider, 120.0, switch_reason)
                        elif is_permanent_failure:
                            switch_reason = "permanent failure"
                            _mark_provider_cooldown(failed_provider, 300.0, switch_reason)
                        else:
                            switch_reason = "repeated transient failures"
                        logger.warning(
                            f"Provider {failed_provider.__class__.__name__} hit {switch_reason}. Switching to fallback...",
                            extra={"ui_shown": True},
                        )
                        try:
                            current_provider = fallback_provider
                            provider_switched = True
                            _sync_gui_vision_mode(current_provider)
                            logger.info(
                                f"Switched to fallback provider: {current_provider.__class__.__name__}"
                            )
                            terminal_ui.show_notice(
                                "Provider",
                                f"Switched to {current_provider.__class__.__name__} ({switch_reason})",
                                level="warning",
                            )
                            continue
                        except Exception as switch_err:
                            logger.error(f"Failed to switch to fallback: {switch_err}")
                            raise api_err

                    elif should_abort:
                        logger.error(
                            f"All providers failed with fatal errors. Last: {api_err}"
                        )
                        raise api_err

                    elif attempt < max_api_retries - 1:
                        logger.warning(
                            f"API Generation failed (Attempt {attempt + 1}/{max_api_retries}): {api_err}. Retrying in 2 seconds..."
                        )
                        time.sleep(2)
                    else:
                        logger.error(
                            f"API failed completely after {max_api_retries} attempts."
                        )
                        raise api_err

            consecutive_provider_failures = 0

            masked_thought = mask_secrets_in_text(ai_response.get("thought", "Thinking..."))
            logger.info(f"🧠 Agent Thought: {masked_thought}")
            terminal_ui.show_thought(masked_thought, step=step + 1, total_steps=max_steps)

            if ai_response.get("_truncation_detected"):
                reasons_list = ai_response.get("_truncation_reasons", ["unknown"])
                reasons_str = "\n".join([f"  - {r}" for r in reasons_list])
                truncation_observation = (
                    "Observation: [CRITICAL - OUTPUT TRUNCATION DETECTED]\n"
                    "The LLM server physically stopped your output before it finished. This is a "
                    "SERVER-SIDE truncation, NOT a syntax error, NOT a missing parameter, NOT a logic error.\n\n"
                    f"EXACT SERVER-SIDE SIGNALS (ground truth, no interpretation):\n{reasons_str}\n\n"
                    "CONSEQUENCES:\n"
                    "- Any partial JSON tool arguments were discarded (no tool ran).\n"
                    "- Any 'Unknown file action None' or 'Invalid JSON' error you saw was a SYMPTOM of "
                    "this truncation, not a separate bug.\n"
                    "- Triple-quoted strings (''' or \"\"\") inside generated code were left UNCLOSED.\n\n"
                    "MANDATORY NEXT ACTION:\n"
                    "1. NEVER retry the same large tool call. It will truncate again.\n"
                    "2. Reduce TOTAL tool call size to < 2500 characters this turn.\n"
                    "3. For multi-file projects: ONE file per step, max 50 lines each, minimal skeleton only.\n"
                    "4. NEVER use triple-quoted strings for HTML/CSS/JS content. Use file_operations 'create' "
                    "with short single-file content.\n"
                    "5. If ONE file alone exceeds 2500 chars, split it across multiple steps using "
                    "'replace_block' to append pieces.\n"
                )
                scratchpad += f"""
<Step number="{step+1}">
  <Thought>{mask_secrets_in_text(ai_response.get('thought', 'Output truncated by server.'))}</Thought>
  <Executed_Tool>NONE (LLM output was truncated before tool call completed)</Executed_Tool>
  <Result>{truncation_observation}</Result>
</Step>
"""
                logger.warning(
                    "🚨 Truncation observation injected. Forcing agent to reduce output size on next attempt.",
                    extra={"ui_shown": True},
                )
                if not silent:
                    update_agent_status(
                        step=step + 1,
                        total_steps=max_steps,
                        thought=mask_secrets_in_text(ai_response.get("thought", "")),
                        action="THINKING",
                        action_detail="",
                        observation="Provider truncated output — retrying smaller payload",
                        tokens=total_loop_tokens,
                    )
                terminal_ui.show_notice("Agentic", "Provider truncated output — retrying smaller payload", level="warning")
                step += 1
                time.sleep(1.0)
                continue

            ignore_keys = [
                "thought",
                "is_task_complete",
                "response",
                "_truncation_detected",
                "_truncation_reasons",
                "_ordered_tool_calls",
            ]
            executed_tools = []
            action_details_list = []
            tool_details_map = {}

            if ai_response:
                for key, value in ai_response.items():
                    if key not in ignore_keys:
                        executed_tools.append(key)
                        current_detail = f"Running {key}"
                        
                        if key == "memory_actions" and isinstance(value, dict):
                            if value.get("recent_logs"):
                                current_detail = "Fetching 15-Day Recent Logs"
                            elif value.get("lifetime_recall"):
                                recall_val = value.get("lifetime_recall")
                                if isinstance(recall_val, list):
                                    parsed_entities = []
                                    for item in recall_val:
                                        if isinstance(item, dict):
                                            entity = item.get('entity', '')
                                            relation = item.get('relation', '')
                                            if entity and relation:
                                                parsed_entities.append(f"{entity} ({relation})")
                                            elif entity:
                                                parsed_entities.append(entity)
                                        elif isinstance(item, str):
                                            parsed_entities.append(item)
                                    current_detail = f"Recalling LTM: {', '.join(parsed_entities)}"
                                else:
                                    current_detail = f"Recalling LTM: {recall_val}"
                        elif key == "search_actions" and isinstance(value, dict):
                            current_detail = (value.get("web", "") or value.get("youtube", "") or value.get("arxiv", "") or value.get("vault", "") or value.get("read_webpage", ""))
                        elif key == "execute_terminal_command" and isinstance(value, dict):
                            current_detail = value.get("command", "")
                        elif key == "run_python_code" and isinstance(value, dict):
                            code = value.get("code_string", "").strip()
                            if code:
                                emoji_map = {"✅": "[OK]", "❌": "[ERR]", "🎉": "[DONE]", "✨": "[STAR]", "🔥": "[FIRE]", "🚀": "[ROCKET]", "✓": "[V]", "✔": "[V]", "✗": "[X]", "✘": "[X]", "\\u2705": "[OK]", "\\u274C": "[ERR]", "\\u2713": "[V]", "\\u2717": "[X]"}
                                for emoji, text in emoji_map.items(): code = code.replace(emoji, text)
                                ai_response["run_python_code"]["code_string"] = code
                            current_detail = code.split("\n")[0][:60] if code else "Running Script"
                        elif key == "deep_research" and isinstance(value, dict):
                            current_detail = value.get("topic", "")
                        elif key == "email_action" and isinstance(value, dict):
                            if value.get('action') == 'fetch':
                                fetch_start = value.get('start_date', '')
                                fetch_end = value.get('end_date') or fetch_start
                                current_detail = f"Fetching Emails: {fetch_start} to {fetch_end}"
                            else:
                                current_detail = f"To: {value.get('to', '')}"
                        elif key == "whatsapp_action" and isinstance(value, dict):
                            current_detail = f"To: {value.get('to', '')}"
                        elif key == "telegram_action" and isinstance(value, dict):
                            current_detail = f"To: {value.get('to', '')}"
                        elif key == "image_command" and isinstance(value, dict):
                            current_detail = value.get("prompt", "")
                        elif key == "calendar_action" and isinstance(value, dict):
                            current_detail = f"{value.get('action', '').capitalize()} Calendar"
                        elif key == "clipboard_action" and isinstance(value, dict):
                            current_detail = f"{value.get('action', '').upper()} Clipboard"
                        elif key == "vision" and isinstance(value, dict):
                            current_detail = value.get("query", "Inspecting media")
                        elif key == "file_operations" and isinstance(value, dict):
                            current_detail = value.get("action", "File operation")
                        elif key == "gui_controller" and isinstance(value, dict):
                            ordered_gui_vals = [
                                o_args
                                for o_name, o_args in (ai_response.get("_ordered_tool_calls") or [])
                                if o_name == "gui_controller" and isinstance(o_args, dict)
                            ]
                            if len(ordered_gui_vals) > 1:
                                current_detail = " -> ".join(
                                    _describe_agentic_gui_action(gv) for gv in ordered_gui_vals[:4]
                                )
                            else:
                                current_detail = _describe_agentic_gui_action(value)
                        elif key == "screen_canvas" and isinstance(value, dict):
                            ordered_cv_vals = [
                                o_args
                                for o_name, o_args in (ai_response.get("_ordered_tool_calls") or [])
                                if o_name == "screen_canvas" and isinstance(o_args, dict)
                            ]
                            if len(ordered_cv_vals) > 1:
                                cv_parts = []
                                for cv_v in ordered_cv_vals[:4]:
                                    cv_a = str(cv_v.get("action") or "draw").strip().lower()
                                    cv_parts.append(cv_a)
                                current_detail = f"Canvas: {' -> '.join(cv_parts)}"
                            else:
                                c_act = str(value.get("action") or "draw").strip().lower()
                                if c_act == "draw":
                                    c_items = value.get("items") if isinstance(value.get("items"), list) else []
                                    current_detail = f"Canvas: draw ({len(c_items) or 1} item(s))"
                                elif c_act in ("update", "restyle"):
                                    c_upds = value.get("updates") if isinstance(value.get("updates"), list) else []
                                    current_detail = f"Canvas: update ({len(c_upds) or 1})"
                                else:
                                    current_detail = f"Canvas: {c_act}"
                        elif key == "mobile_action" and isinstance(value, dict):
                            mob_act = str(value.get("action") or "").strip()
                            if mob_act == "raw_command" or (not mob_act and value.get("termux_command")):
                                current_detail = f"Phone Shell: {str(value.get('termux_command', ''))[:50]}"
                            else:
                                mob_target = (
                                    value.get("query")
                                    or value.get("phone_number")
                                    or value.get("target")
                                    or value.get("url")
                                    or value.get("path")
                                    or ""
                                )
                                suffix = f" ({str(mob_target)[:35]})" if mob_target else ""
                                current_detail = f"Phone: {mob_act or 'action'}{suffix}"
                        elif key == "file_transfer_action" and isinstance(value, dict):
                            if value.get("job_id") and not value.get("file_paths"):
                                prefix = "Cancel Transfer" if value.get("cancel") else "Transfer Status"
                                current_detail = f"{prefix}: {value.get('job_id')}"
                            else:
                                f_count = len(value.get("file_paths") or [])
                                current_detail = f"Transfer ({value.get('direction', '')}): {f_count} file(s)"
                        elif key == "ask_user" and isinstance(value, dict):
                            current_detail = f"Asking User: {value.get('question', '')[:60]}"
                        elif key.startswith("mcp__"):
                            parts = key.split("__", 2)
                            if len(parts) == 3:
                                current_detail = f"MCP [{parts[1]}]: {parts[2]}"
                            else:
                                current_detail = f"MCP: {key}"
                        
                        tool_details_map[key] = current_detail
                        action_details_list.append(current_detail)

            if not executed_tools and not ai_response.get("is_task_complete") and step_raw_content.strip():
                if _is_implicit_final_reply(step_raw_content):
                    ai_response["is_task_complete"] = True
                    ai_response["response"] = step_raw_content.strip()
                    logger.info("ℹ️ Implicit final response detected (emotion-tagged content); completing task.")
                elif consecutive_no_tool_steps >= 1 and _is_persistent_plain_reply(
                    step_raw_content, last_no_tool_content, bool(all_executed_tools)
                ):
                    ai_response["is_task_complete"] = True
                    ai_response["response"] = step_raw_content.strip()
                    logger.info("ℹ️ Implicit final response detected (persistent plain-text reply); completing task.")

            action_key = " | ".join(executed_tools) if executed_tools else ""
            action_detail = " | ".join(action_details_list) if action_details_list else ""

            if not silent:
                update_agent_status(
                    step=step + 1,
                    total_steps=max_steps,
                    thought=mask_secrets_in_text(ai_response.get("thought", "")),
                    action=action_key,
                    action_detail=mask_secrets_in_text(action_detail),
                    tokens=total_loop_tokens,
                )
            send_telegram_update(
                step=f"{step + 1}/{max_steps}",
                thought=mask_secrets_in_text(ai_response.get("thought", "")),
                action=mask_secrets_in_text(f"{action_key} ({action_detail})") if action_key else "Thinking..."
            )

            if ai_response.get("is_task_complete"):
                logger.info("✅ Agent declared task complete!")
                ai_response.pop("_ordered_tool_calls", None)
                final_text = ai_response.pop("response", "Task completed sir.")
                final_text = mask_secrets_in_text(final_text)

                if not silent:
                    update_agent_status(
                        step=0,
                        total_steps=max_steps,
                        thought="Task completed",
                        action="",
                        action_detail="",
                        tokens=total_loop_tokens,
                    )
                    launch_popup()
                    update_typing_status("completed", final_text)

                terminal_ui.show_response(
                    final_text,
                    brain="AGENTIC",
                    steps=step + 1,
                    tokens=total_loop_tokens,
                    elapsed_s=time.time() - start_time,
                    tags=response_tags,
                )
                send_telegram_update(final_response=final_text)
                clear_telegram_context()

                return make_result(
                    final_text,
                    is_agentic=True,
                    agent_executed=True,
                    metadata=metadata_tracker,
                    **ai_response,
                )

            if executed_tools and "gui_controller" not in executed_tools and gui_session_state.get("aura_active"):
                try:
                    from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                    sync_gui_aura_for_foreground(active=False, owner="agentic")
                except Exception:
                    pass
                gui_session_state["aura_active"] = False

            observation = None
            step_failed = False
            for attempt in range(retry_limit):
                per_tool_reported = False
                mem_duration = None
                try:
                    if not executed_tools:
                        consecutive_no_tool_steps += 1
                        last_no_tool_content = step_raw_content.strip()
                        logger.info(f"Step {step+1}: No tool call issued. Agent is reasoning. (consecutive={consecutive_no_tool_steps})")
                        terminal_ui.show_verbose(
                            "Agentic",
                            f"Step {step + 1}/{max_steps}: reasoning only (no tool call)",
                        )
                        if consecutive_no_tool_steps >= 2:
                            observation = (
                                "Observation: [CRITICAL — NO ACTION TAKEN]\n"
                                f"You have spent {consecutive_no_tool_steps} consecutive steps thinking without calling any tool. "
                                "Plain text is NOT visible to the user.\n\n"
                                "MANDATORY NEXT ACTION:\n"
                                "1. If you have your answer or a partial answer — call 'complete_task' IMMEDIATELY with your best response.\n"
                                "2. If you truly need more data — call exactly ONE tool (e.g., 'search_actions' or 'file_operations') this step.\n"
                                "3. Do NOT write plain text replies or think out loud anymore. Act now."
                            )
                        else:
                            observation = (
                                "Observation: No tool call was issued. Plain text is NOT shown to the user. "
                                "If you need more data or an action, call the required tool now; "
                                "if your final answer is ready, call 'complete_task' immediately with your response."
                            )
                        break
                    mem_obs = None
                    if "memory_actions" in executed_tools:
                        t_mem_start = time.perf_counter()
                        terminal_ui.show_tool_event(
                            "memory_actions",
                            mask_secrets_in_text(tool_details_map.get("memory_actions", "")),
                            status="running",
                            step=step + 1,
                            total_steps=max_steps,
                        )
                        mem_data = ai_response.get("memory_actions", {})

                        if isinstance(mem_data, dict) and mem_data.get("recent_logs"):
                            if memory_instance:
                                query_value = mem_data.get("recent_logs")
                                logger.info(
                                    f"🧠 Agent requested Conversation Memory (query='{query_value}')."
                                )
                                history_data = memory_instance.get_chat_history_for_tool(
                                    query=query_value
                                )
                                mem_obs = (
                                    f"Observation: Retrieved conversation memory:\n\n{history_data}"
                                )
                            else:
                                mem_obs = "Observation: Error -> Memory system instance is offline."

                        elif isinstance(mem_data, dict) and mem_data.get("lifetime_recall"):
                            query = mem_data.get("lifetime_recall")
                            logger.info(
                                f"🧠 Agent requesting LTM Recall for: {query}"
                            )
                            try:
                                from core.brain.Memory.LifetimeMemory import (
                                    ltm_engine,
                                )

                                mem_obs = (
                                    ltm_engine.search_lifetime_memory(query)
                                )
                            except Exception as e:
                                logger.error(
                                    f"❌ LTM Recall tool crashed: {e}",
                                    extra={"ui_shown": True},
                                )
                                mem_obs = (
                                    f"Observation: LTM Recall error -> {e}"
                                )
                        else:
                            mem_obs = "Observation: No valid memory target provided. Use 'recent_logs' or 'lifetime_recall'."
                        mem_duration = time.perf_counter() - t_mem_start
                        mem_failed = _is_failure_prefix(str(mem_obs or ""))
                        terminal_ui.show_tool_event(
                            "memory_actions",
                            mask_secrets_in_text(tool_details_map.get("memory_actions", "")),
                            status="error" if mem_failed else "ok",
                            step=step + 1,
                            total_steps=max_steps,
                            duration_s=mem_duration,
                            error_detail=_extract_error_summary(mem_obs) if mem_failed else "",
                        )
                        per_tool_reported = True

                    non_memory_tools = [t for t in executed_tools if t != "memory_actions"]
                    other_obs = None

                    if "ask_user" in non_memory_tools and silent:
                        other_obs = (
                            "Observation: [SILENT/REMOTE MODE ACTIVE] Desktop input popup cannot be shown while running in background/remote mode. "
                            "Call 'complete_task' to ask the user your question directly."
                        )
                        terminal_ui.show_tool_event(
                            "ask_user",
                            "remote mode — asking directly in reply",
                            status="cancelled",
                            step=step + 1,
                            total_steps=max_steps,
                        )
                        per_tool_reported = True
                    elif non_memory_tools:
                        from core.brain.executor import execute_tools_parallel, consume_confirmation_wait_time

                        exec_payload = ai_response
                        if "memory_actions" in executed_tools:
                            exec_payload = {k: v for k, v in ai_response.items() if k != "memory_actions"}
                            if isinstance(exec_payload.get("_ordered_tool_calls"), list):
                                exec_payload["_ordered_tool_calls"] = [
                                    (o_n, o_a) for o_n, o_a in exec_payload["_ordered_tool_calls"]
                                    if o_n != "memory_actions"
                                ]

                        def _on_tool_start(t_name):
                            if t_name == "ask_user":
                                return
                            terminal_ui.show_tool_event(
                                t_name,
                                mask_secrets_in_text(tool_details_map.get(t_name, "")),
                                status="running",
                                step=step + 1,
                                total_steps=max_steps,
                            )

                        def _on_tool_done(t_name, t_res, t_dur):
                            if isinstance(t_res, dict) and t_res.get("type") == "image_payload":
                                terminal_ui.show_tool_event(
                                    t_name,
                                    mask_secrets_in_text(tool_details_map.get(t_name, "")),
                                    status="ok",
                                    step=step + 1,
                                    total_steps=max_steps,
                                    duration_s=t_dur,
                                )
                                return
                            res_str = str(t_res or "")
                            if "[USER_CANCELLED]" in res_str or "[SAFETY_BRAKE]" in res_str:
                                if t_name != "ask_user":
                                    terminal_ui.show_tool_event(
                                        t_name,
                                        mask_secrets_in_text(tool_details_map.get(t_name, "")),
                                        status="cancelled",
                                        step=step + 1,
                                        total_steps=max_steps,
                                        duration_s=t_dur,
                                    )
                                return
                            failed = _is_failure_prefix(res_str)
                            if t_name == "ask_user" and not failed:
                                return
                            terminal_ui.show_tool_event(
                                t_name,
                                mask_secrets_in_text(tool_details_map.get(t_name, "")),
                                status="error" if failed else "ok",
                                step=step + 1,
                                total_steps=max_steps,
                                duration_s=t_dur,
                                error_detail=_extract_error_summary(res_str) if failed else "",
                            )

                        has_gui_tool = "gui_controller" in non_memory_tools
                        if has_gui_tool:
                            from tools.SystemTools.GuiTools import (
                                start_gui_abort_guard,
                                stop_gui_abort_guard,
                                sync_gui_aura_for_foreground,
                            )
                            gui_val = exec_payload.get("gui_controller")
                            gui_scope = str(gui_val.get("scope") or "auto") if isinstance(gui_val, dict) else "auto"
                            if not silent:
                                sync_gui_aura_for_foreground(
                                    active=True,
                                    mode="agentic_gui",
                                    owner="agentic",
                                    scope=gui_scope,
                                )
                                gui_session_state["aura_active"] = True
                            start_gui_abort_guard()
                            gui_session_state["guard_started"] = True
                            try:
                                other_obs = execute_tools_parallel(
                                    exec_payload,
                                    on_tool_start=_on_tool_start,
                                    on_tool_done=_on_tool_done,
                                )
                            finally:
                                stop_gui_abort_guard()
                                gui_session_state["guard_started"] = False
                        else:
                            other_obs = execute_tools_parallel(
                                exec_payload,
                                on_tool_start=_on_tool_start,
                                on_tool_done=_on_tool_done,
                            )
                        per_tool_reported = True
                        start_time += consume_confirmation_wait_time()

                    if mem_obs is not None and other_obs is not None:
                        if isinstance(other_obs, dict) and other_obs.get("type") == "image_payload":
                            merged_obs = dict(other_obs)
                            merged_obs["observation"] = f"[memory_actions Result]: {mem_obs}\n\n{other_obs.get('observation', '')}".strip()
                            observation = merged_obs
                        else:
                            observation = f"[memory_actions Result]: {mem_obs}\n\n{other_obs}"
                    elif mem_obs is not None:
                        observation = mem_obs
                    else:
                        observation = other_obs

                    if observation:
                        if isinstance(observation, dict) and observation.get("type") == "image_payload":
                            for img in observation.get("data", []):
                                pending_image_payloads.append({
                                    "type": "image_url",
                                    "image_url": {"url": f"data:{img['mime_type']};base64,{img['data']}"}
                                })
                            observation = observation.get("observation", "Observation: [Media Loaded Inline] -> Images ready for inspection.")

                        obs_full_str = str(observation)
                        if "[GUI_ABORTED]" in obs_full_str:
                            had_user_cancel = True
                            if gui_session_state.get("aura_active"):
                                try:
                                    from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                                    sync_gui_aura_for_foreground(active=False, owner="agentic")
                                except Exception:
                                    pass
                                gui_session_state["aura_active"] = False
                            abort_msg = "[calm] Theek hai bhai, GUI automation rok diya."
                            if not silent:
                                update_agent_status(
                                    step=0,
                                    total_steps=max_steps,
                                    thought="Stopped by user override",
                                    action="ABORT",
                                    action_detail="",
                                    tokens=total_loop_tokens,
                                )
                                launch_popup()
                                update_typing_status("completed", abort_msg)
                            terminal_ui.show_response(
                                abort_msg,
                                brain="AGENTIC",
                                steps=step + 1,
                                tokens=total_loop_tokens,
                                elapsed_s=time.time() - start_time,
                                tags=response_tags,
                            )
                            send_telegram_update(final_response=abort_msg)
                            clear_telegram_context()
                            return make_result(
                                abort_msg,
                                priority="high",
                                is_agentic=True,
                                agent_executed=True,
                                metadata=metadata_tracker,
                            )

                        if "[SAFETY_BRAKE]" in obs_full_str and not silent:
                            try:
                                from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                                sync_gui_aura_for_foreground(active=True, mode="warning", owner="agentic")
                                gui_session_state["aura_active"] = True
                            except Exception:
                                pass

                        if "ACTION_REQUIRED:" in obs_full_str:
                            obs_clean = obs_full_str
                            if obs_clean.startswith("Observation:"):
                                obs_clean = obs_clean[len("Observation:"):].strip()
                            observation = (
                                "Observation: [AUTH OR API BLOCKER — TOOL CANNOT COMPLETE] "
                                f"{obs_clean} "
                                "MANDATORY NEXT ACTION: Call 'complete_task' immediately with a clear Hinglish message. "
                                "Explain to the user: (1) What is not connected or missing. "
                                "(2) The exact command they must run in a NEW terminal after closing Jarvis. "
                                "(3) Any URL where they can obtain the required API key. "
                                "Do NOT retry this tool. Do NOT claim task completion."
                            )
                            logger.warning(f"🚨 AUTH/API BLOCKER detected: {obs_clean[:200]}")

                        is_failure = _is_failure_prefix(str(observation))

                        if not is_failure:
                            consecutive_no_tool_steps = 0
                            last_no_tool_content = ""
                            obs_text = str(observation)
                            is_user_cancelled = "[USER_CANCELLED]" in obs_text
                            is_user_edited = "[NOTE: User explicitly edited" in obs_text
                            if is_user_cancelled:
                                had_user_cancel = True
                            if is_user_edited:
                                had_major_edit = True
                            for t_key in executed_tools:
                                if t_key not in all_executed_tools:
                                    all_executed_tools.append(t_key)
                                t_val = ai_response.get(t_key, {})
                                if not isinstance(t_val, dict):
                                    t_val = {}
                                action_fingerprint = f"{t_key}:{str(t_val)[:100]}"
                                if is_user_cancelled:
                                    completed_actions.add(f"{action_fingerprint} -> [CANCELLED BY USER - DO NOT RETRY]")
                                    confirmed_facts[f"User Cancelled ({t_key})"] = "User explicitly cancelled sending this message from the UI preview. Do NOT retry."
                                elif is_user_edited:
                                    completed_actions.add(f"{action_fingerprint} -> [SUCCESS - USER EDITED CONTENT IN UI AND SENT, DO NOT RESEND]")
                                    update_confirmed_facts(confirmed_facts, t_key, action_detail, observation)
                                else:
                                    if t_key not in ("gui_controller", "screen_canvas"):
                                        completed_actions.add(f"{action_fingerprint} -> [SUCCESS]")
                                    update_confirmed_facts(confirmed_facts, t_key, action_detail, observation)

                                try:
                                    if t_key == "system_controller":
                                        if t_val.get("apps_to_open"):
                                            metadata_tracker["apps_opened"].extend(t_val["apps_to_open"])
                                        if t_val.get("apps_to_close"):
                                            metadata_tracker["apps_closed"].extend(t_val["apps_to_close"])
                                        if t_val.get("urls_to_open"):
                                            metadata_tracker["system_events"].append(f"Opened URLs: {', '.join(t_val['urls_to_open'])}")
                                        if t_val.get("system_action"):
                                            metadata_tracker["system_events"].append(f"System Action: {t_val['system_action']}")
                                            if t_val.get("system_action") == "screenshot":
                                                shot_match = re.search(r"ScreenshotPath:\s*(.+?)(?:\.?\s*Screenshot taken|\n|$)", obs_text)
                                                shot_path = shot_match.group(1).strip() if shot_match else t_val.get("screenshot_filename", "")
                                                if shot_path:
                                                    if shot_path not in metadata_tracker["files_touched"]:
                                                        metadata_tracker["files_touched"].append(shot_path)
                                                    if memory_instance and hasattr(memory_instance, "set_last_artifact"):
                                                        memory_instance.set_last_artifact("last_screenshot", shot_path)
                                                    else:
                                                        ephemeral["last_screenshot"] = shot_path
                                    elif t_key == "image_command":
                                        img_match = re.search(r"at absolute path:\s*(.+?)\.(?:\s|\n|$)", obs_text)
                                        img_path = img_match.group(1).strip() if img_match else t_val.get("filename", "")
                                        if img_path:
                                            if img_path not in metadata_tracker["files_touched"]:
                                                metadata_tracker["files_touched"].append(img_path)
                                            if memory_instance and hasattr(memory_instance, "set_last_artifact"):
                                                memory_instance.set_last_artifact("last_generated_image", img_path)
                                            else:
                                                ephemeral["last_generated_image"] = img_path
                                        metadata_tracker["system_events"].append(f"Image {t_val.get('action', 'generate')}: {img_path or t_val.get('prompt', '')[:40]}")
                                    elif t_key == "file_operations":
                                        touched = []
                                        if t_val.get("file_path"):
                                            touched.append(str(t_val["file_path"]))
                                        if isinstance(t_val.get("file_paths"), list):
                                            touched.extend(str(p) for p in t_val["file_paths"] if p)
                                        if isinstance(t_val.get("files"), list):
                                            touched.extend(str(item.get("file_path")) for item in t_val["files"] if isinstance(item, dict) and item.get("file_path"))
                                        for p in touched:
                                            if p not in metadata_tracker["files_touched"]:
                                                metadata_tracker["files_touched"].append(p)
                                        metadata_tracker["system_events"].append(f"File Op ({t_val.get('action', '')})")
                                    elif t_key == "file_transfer_action":
                                        if isinstance(t_val.get("file_paths"), list):
                                            for p in t_val["file_paths"]:
                                                if p and str(p) not in metadata_tracker["files_touched"]:
                                                    metadata_tracker["files_touched"].append(str(p))
                                        if t_val.get("job_id") and not t_val.get("file_paths"):
                                            metadata_tracker["system_events"].append(f"File Transfer Job Check ({t_val.get('job_id')})")
                                        else:
                                            metadata_tracker["system_events"].append(f"File Transfer ({t_val.get('direction', '')})")
                                    elif t_key == "mobile_action":
                                        mob_act = str(t_val.get("action") or "raw_command")
                                        mob_to = str(t_val.get("phone_number") or t_val.get("query") or "")
                                        if is_user_cancelled:
                                            evt_desc = f"mobile_action ({mob_act} cancelled by user)" + (f" -> {mob_to}" if mob_to else "")
                                        elif is_user_edited:
                                            evt_desc = f"mobile_action ({mob_act})" + (f" -> {mob_to}" if mob_to else "") + " [User Edited in UI]"
                                        else:
                                            evt_desc = f"mobile_action ({mob_act})" + (f" -> {mob_to}" if mob_to else "")
                                        metadata_tracker["system_events"].append(evt_desc)
                                    elif t_key in ["email_action", "whatsapp_action", "telegram_action"]:
                                        act_mode = t_val.get("action", "send")
                                        target_to = t_val.get("to", "")
                                        if is_user_cancelled:
                                            evt_desc = f"{t_key} ({act_mode} cancelled by user)" + (f" -> {target_to}" if target_to else "")
                                        elif is_user_edited:
                                            edit_match = re.search(r"\[NOTE: User explicitly edited.*?\]", obs_text, flags=re.DOTALL)
                                            edit_info = f" {edit_match.group(0)}" if edit_match else " [User Edited in UI]"
                                            evt_desc = f"{t_key} ({act_mode})" + (f" -> {target_to}" if target_to else "") + edit_info
                                        else:
                                            evt_desc = f"{t_key} ({act_mode})" + (f" -> {target_to}" if target_to else "")
                                        metadata_tracker["system_events"].append(evt_desc)
                                        if not is_user_cancelled and t_val.get("file_path") and str(t_val["file_path"]) not in metadata_tracker["files_touched"]:
                                            metadata_tracker["files_touched"].append(str(t_val["file_path"]))
                                    elif t_key == "execute_terminal_command":
                                        metadata_tracker["system_events"].append(f"Terminal Command: {t_val.get('command', '')}")
                                    elif t_key == "run_python_code":
                                        metadata_tracker["system_events"].append("Executed Python Code Script")
                                    else:
                                        metadata_tracker["system_events"].append(f"Executed {t_key}")
                                except Exception as meta_err:
                                    logger.error(f"⚠️ Error tracking metadata: {meta_err}")

                            clean_ui_obs = re.sub(
                                r"\s*\[NOTE: User explicitly edited.*?\]",
                                " (Edited by User)",
                                str(observation),
                                flags=re.DOTALL,
                            ).strip()[:200]
                            clean_ui_obs = mask_secrets_in_text(clean_ui_obs)
                            if not silent:
                                update_agent_status(
                                    step=step + 1,
                                    total_steps=max_steps,
                                    thought=mask_secrets_in_text(ai_response.get("thought", "")),
                                    action=action_key,
                                    action_detail=mask_secrets_in_text(action_detail),
                                    observation=clean_ui_obs,
                                    tokens=total_loop_tokens,
                                )
                            if not per_tool_reported:
                                terminal_ui.show_tool_event(
                                    action_key,
                                    mask_secrets_in_text(action_detail),
                                    status="cancelled" if is_user_cancelled else "ok",
                                    step=step + 1,
                                    total_steps=max_steps,
                                    duration_s=mem_duration,
                                )
                            send_telegram_update(observation=clean_ui_obs)
                            break
                        else:
                            had_system_failure = True
                            step_failed = True
                            obs_str = str(observation).strip()
                            obs_preview = obs_str.replace("\n", " ")[:200]
                            logger.warning(
                                f"⚠️ Tool execution error detected | prefix-based | preview: {obs_preview}",
                                extra={"ui_shown": True},
                            )
                            logger.debug(f"Full observation for self-correction:\n{obs_str[:2000]}")
                            clean_err_obs = mask_secrets_in_text(obs_preview)
                            if not silent:
                                update_agent_status(
                                    step=step + 1,
                                    total_steps=max_steps,
                                    thought=mask_secrets_in_text(ai_response.get("thought", "")),
                                    action=action_key,
                                    action_detail=mask_secrets_in_text(action_detail),
                                    observation=clean_err_obs,
                                    tokens=total_loop_tokens,
                                )
                            if not per_tool_reported:
                                terminal_ui.show_tool_event(
                                    action_key,
                                    mask_secrets_in_text(action_detail),
                                    status="error",
                                    step=step + 1,
                                    total_steps=max_steps,
                                    duration_s=mem_duration,
                                    error_detail=_extract_error_summary(obs_str),
                                )
                            break
                    elif attempt < retry_limit - 1:
                        logger.warning(
                            f"⚠️ Tool attempt {attempt+1} failed: {observation}. Retrying in 2s..."
                        )
                        time.sleep(2)
                except Exception as tool_err:
                    had_system_failure = True
                    step_failed = True
                    observation = (
                        f"Observation: Tool execution error - {tool_err}"
                    )
                    clean_err_obs = mask_secrets_in_text(str(observation).replace("\n", " ")[:200])
                    if not silent:
                        update_agent_status(
                            step=step + 1,
                            total_steps=max_steps,
                            thought=mask_secrets_in_text(ai_response.get("thought", "")),
                            action=action_key,
                            action_detail=mask_secrets_in_text(action_detail),
                            observation=clean_err_obs,
                            tokens=total_loop_tokens,
                        )
                    if not per_tool_reported:
                        terminal_ui.show_tool_event(
                            action_key or "tool",
                            mask_secrets_in_text(action_detail),
                            status="error",
                            step=step + 1,
                            total_steps=max_steps,
                            error_detail=str(tool_err)[:140],
                        )
                    break
            else:
                had_system_failure = True
                step_failed = True
                action_fingerprint = f"{action_key}:{str(ai_response.get(action_key, ''))[:100]}"
                if "gui_controller" not in executed_tools:
                    completed_actions.add(
                        f"{action_fingerprint} -> [FAILED: After {retry_limit} retries]"
                    )
                observation = f"Observation: Tool failed after {retry_limit} retries. Try a different approach."

            thought_str = mask_secrets_in_text(ai_response.get("thought", "Thinking..."))
            action_str = (
                f"{action_key} ({action_detail})"
                if action_key
                else "None (Missed Tool Call)"
            )
            optimized_obs = optimize_observation(observation, max_chars=10000)

            if "gui_controller" in executed_tools and (
                "Detected Elements (" in optimized_obs or "DETECTED ELEMENTS:" in optimized_obs
            ):
                scratchpad = _compress_stale_gui_observations(scratchpad)

            scratchpad += f"""
<Step number="{step+1}">
  <Thought>{thought_str}</Thought>
  <Executed_Tool>{action_str}</Executed_Tool>
  <Result>{optimized_obs}</Result>
</Step>
"""
            _scratchpad_cap = max(
                20000,
                min(int(CONFIG.get("AGENT_SCRATCHPAD_MAX_CHARS", 1000000) or 1000000), 120000),
            )
            scratchpad = _compact_old_scratchpad_steps(
                scratchpad,
                keep_recent=10,
                max_chars=_scratchpad_cap,
            )

            step += 1
            if "gui_controller" in executed_tools and not step_failed:
                time.sleep(0.05)
            else:
                time.sleep(0.5)

        except Exception as e:
            had_system_failure = True
            error_msg = str(e)
            error_lower = error_msg.lower()

            is_quota_error = (
                "429" in error_msg
                or "RESOURCE_EXHAUSTED" in error_msg
                or "quota" in error_lower
                or "rate limit" in error_lower
            )

            is_permanent_failure = (
                _is_billing_error_text(error_msg)
                or "getaddrinfo failed" in error_lower
                or "name or service not known" in error_lower
                or "nodename nor servname" in error_lower
                or "temporary failure in name resolution" in error_lower
                or "name resolution" in error_lower
                or "connection refused" in error_lower
                or "invalid api key" in error_lower
                or "unauthorized" in error_lower
                or "model_not_found" in error_lower
                or " 401" in error_msg
                or " 403" in error_msg
                or " 404" in error_msg
            )

            consecutive_provider_failures += 1

            if is_quota_error or is_permanent_failure or consecutive_provider_failures >= 3:
                if is_quota_error:
                    fail_msg = "Bhai, saare AI providers ki limit khatam ho gayi. Thoda ruko aur phir try karo."
                elif is_permanent_failure:
                    fail_msg = f"Bhai, AI provider se connect nahi ho pa raha. Internet check karo ya .env mein provider URL verify karo. Error: {error_msg[:150]}"
                else:
                    fail_msg = f"Bhai, provider baar baar fail ho raha hai. Last error: {error_msg[:150]}"

                logger.error(f"Agent loop aborting: {fail_msg}", extra={"ui_shown": True})
                terminal_ui.show_notice("Agentic", fail_msg, level="error")
                if not silent:
                    update_agent_status(
                        step=0,
                        total_steps=max_steps,
                        thought="All providers failed",
                        action="",
                        action_detail="",
                        tokens=total_loop_tokens,
                    )
                    launch_popup()
                    update_typing_status("completed", fail_msg)
                send_telegram_update(final_response=fail_msg)
                clear_telegram_context()

                return make_result(fail_msg, priority="high", is_agentic=True, agent_executed=True)

            logger.error(f"Agent Loop Error (recoverable): {e}")
            time.sleep(2)

            scratchpad += f"""
<Step number="{step+1}">
  <Thought>Recoverable error occurred.</Thought>
  <Executed_Tool>System Error</Executed_Tool>
  <Result>{str(e)[:500]}. Skipping this step and continuing.</Result>
</Step>
"""
            step += 1

    limit_msg = mask_secrets_in_text(f"I have reached the maximum steps ({max_steps}). The task has hit the loop limit. Please provide a simpler command.")
    if not silent:
        update_agent_status(
            step=0,
            total_steps=max_steps,
            thought="Max steps reached",
            action="",
            action_detail="",
            tokens=total_loop_tokens,
        )
        launch_popup()
        update_typing_status("completed", limit_msg)
    terminal_ui.show_response(
        limit_msg,
        brain="AGENTIC",
        steps=max_steps,
        tokens=total_loop_tokens,
        elapsed_s=time.time() - start_time,
        tags=response_tags,
    )
    send_telegram_update(final_response=limit_msg)
    clear_telegram_context()

    return make_result(
        limit_msg,
        priority="high",
        is_agentic=True,
        agent_executed=True,
        metadata=metadata_tracker,
    )