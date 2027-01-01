import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import tiktoken

from core.brain.config import CONFIG, GUI_VISION_MODE
from core.logger.logger import logger
from core.brain.executor import execute_tool_calls_batch, consume_confirmation_wait_time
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

_REPEATABLE_POLL_TOOLS = frozenset({
    "gui_controller",
    "screen_canvas",
    "file_transfer_action",
})

_SPILL_DIR = os.path.join(tempfile.gettempdir(), "jarvis_agent_obs")
_MAX_INLINE_OBS_CHARS = 8000
_MAX_MESSAGES_CHARS = 110000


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
    "satisfied", "pleased", "informative", "upbeat", "bright",
})

_EMOTION_PREFIX_RE = re.compile(r"^\s*\[([a-zA-Z_-]{2,24})\]\s*(.+)", re.DOTALL)

_RAW_TOOL_MARKUP_RE = re.compile(
    r"(?:<\s*/?\s*(?:tool_call|function_call|invoke|thought|think)\b|\"tool_calls\"\s*:|\"function\"\s*:\s*\{)",
    re.IGNORECASE,
)

_STALLING_OR_PLANNING_RE = re.compile(
    r"(?:\b(?:let\s+me\s+(?!know\b)|now\s+let\s+me|going\s+to\s+(?:check|search|open|click|type|run|read|fetch|save|navigate|verify|inspect)|"
    r"i['’]ll\s+(?:check|find|run|fetch|search|read|open|look|retrieve|execute|inspect|verify|get|try|start|navigate|click|type|save)|"
    r"i\s+will\s+(?:check|find|run|fetch|search|read|open|look|retrieve|execute|inspect|verify|get|try|start|navigate|click|type|save)|"
    r"i\s+need\s+to\s+(?:check|find|run|fetch|search|read|open|call|use|inspect|verify|click|type|save)|"
    r"ek\s+second|ek\s+minute|thoda\s+ruko|check\s+kar\s+raha|dekh\s+raha|"
    r"dhoond\s+raha|nikal\s+raha|khol\s+raha|padh\s+raha|bhej\s+raha|"
    r"ab\s+(?:main\s+|mein\s+)?.{0,35}(?:karunga|karta\s+hoon|kar\s+deta\s+hoon|kar\s+raha\s+hoon|dekh\s+raha\s+hoon|kholunga|kholta\s+hoon|search\s+karta|check\s+karta)|"
    r"pehle\s+.{0,35}(?:karunga|karta\s+hoon|dekh\s+leta|dekhta\s+hoon|khol\s+leta|check\s+kar\s+leta)|"
    r"checking\s+now|searching\s+now|fetching\s+now|running\s+the|please\s+wait|one\s+moment|hold\s+on)\b|"
    r"(?:एक\s+second|एक\s+minute|थोड़ा\s+रुको|check\s+कर\s+रहा|देख\s+रहा|ढूँढ\s+रहा|खोल\s+रहा|पढ़\s+रहा|भेज\s+रहा|"
    r"पहले\s+.{0,35}(?:करूँगा|करता\s+हूँ|देख\s+लेता|check\s+कर\s+लेता)))",
    re.IGNORECASE,
)


def _looks_like_planning_or_stalling(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return True
    if stripped.startswith(("{", "[", "<")) or _RAW_TOOL_MARKUP_RE.search(stripped):
        return True
    if len(stripped) < 160:
        if stripped.endswith("..."):
            return True
        if _STALLING_OR_PLANNING_RE.search(stripped):
            return True
    else:
        head = stripped[:180]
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


def _is_natural_final_reply(
    raw_content: str,
    prev_no_tool_content: str,
    has_executed_tools: bool,
    consecutive_no_tool_steps: int,
) -> bool:
    stripped = (raw_content or "").strip()
    if not stripped:
        return False
    if _is_implicit_final_reply(stripped):
        return True
    body_for_check = stripped
    tag_match = _EMOTION_PREFIX_RE.match(stripped)
    if tag_match:
        tag = tag_match.group(1).strip().lower()
        if tag in _FINAL_EMOTION_TAGS:
            body_for_check = tag_match.group(2).strip()
    if not body_for_check or _looks_like_planning_or_stalling(body_for_check):
        return False
    if prev_no_tool_content:
        cur_norm = re.sub(r"\s+", " ", stripped).lower()
        prev_norm = re.sub(r"\s+", " ", prev_no_tool_content).lower()
        if cur_norm == prev_norm and len(body_for_check) >= 4:
            return True
    if has_executed_tools and len(body_for_check) >= 12:
        return True
    if len(body_for_check) >= 45 or (consecutive_no_tool_steps >= 1 and len(body_for_check) >= 12):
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
        "api error",
        "email fetch failed",
        "image generate failed",
        "image edit failed",
    )
    return head_lower.startswith(failure_markers)


_MCP_RESULT_SECTION_RE = re.compile(r"###\s*Result\s*\n(.*?)(?=\n###\s|\Z)", re.DOTALL | re.IGNORECASE)
_TRIVIAL_EMPTY_VALUES = frozenset({"", "[]", "{}", "null", "none", "undefined", "false", '""', "''"})
_LOW_YIELD_PHRASES = (
    "no results found",
    "found nothing",
    "found no matching",
    "no data found",
    "no matching",
    "empty result",
    "0 results",
    "returned empty",
)


def _is_low_yield_observation(obs_text: str) -> bool:
    payload = str(obs_text or "").strip()
    if not payload:
        return True
    if payload.startswith("Observation:"):
        payload = payload[len("Observation:"):].strip()
    payload = re.sub(r"^\[MCP(?::[^\]]+)?\]\s*", "", payload, flags=re.IGNORECASE).strip()
    if not payload:
        return True

    res_match = _MCP_RESULT_SECTION_RE.search(payload)
    core = res_match.group(1).strip() if res_match else payload
    core = re.sub(r"^```[a-zA-Z0-9_-]*\s*|\s*```$", "", core, flags=re.MULTILINE).strip()
    core_norm = re.sub(r"\s+", "", core).lower()
    if core_norm in _TRIVIAL_EMPTY_VALUES:
        return True
    if len(core) <= 220:
        low = core.lower()
        if any(phrase in low for phrase in _LOW_YIELD_PHRASES):
            return True
    return False


def _spill_text_to_file(text: str, spill_ctx: Dict[str, Any]) -> Optional[str]:
    try:
        os.makedirs(_SPILL_DIR, exist_ok=True)
        sid = re.sub(r"[^a-zA-Z0-9_-]", "", str(spill_ctx.get("session_id") or "s"))[:12]
        step_num = int(spill_ctx.get("step") or 0)
        call_idx = int(spill_ctx.get("idx") or 0)
        tool_slug = re.sub(r"[^a-zA-Z0-9_-]", "_", str(spill_ctx.get("tool") or "obs"))[:28]
        fname = f"{sid}_step{step_num}_{tool_slug}_{call_idx}.txt"
        fpath = os.path.join(_SPILL_DIR, fname)
        with open(fpath, "w", encoding="utf-8", errors="replace") as fp:
            fp.write(text)
        return fpath.replace("\\", "/")
    except Exception as e:
        logger.debug(f"Observation spill write skipped: {e}")
        return None


def optimize_observation(
    text: str,
    max_chars: int = _MAX_INLINE_OBS_CHARS,
    spill_ctx: Optional[Dict[str, Any]] = None,
) -> str:
    if not text:
        return "Observation: Empty result."
    text_str = str(text)
    if len(text_str) <= max_chars:
        return text_str

    if _is_failure_prefix(text_str) and len(text_str) <= 5000:
        return text_str

    total_chars = len(text_str)
    total_lines = text_str.count("\n") + 1
    spill_path = _spill_text_to_file(text_str, spill_ctx) if isinstance(spill_ctx, dict) else None
    if spill_path and isinstance(spill_ctx, dict):
        spill_ctx["spill_path"] = spill_path

    if "Vault Search Results" in text_str:
        lines = text_str.split("\n")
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

        budget = max(400, max_chars - len(metadata_str) - 260)
        head_len = int(budget * 0.72)
        tail_len = max(120, budget - head_len)
        spill_note = (
            f"\n...[TRUNCATED {total_chars - head_len - tail_len} CHARS | FULL OUTPUT SAVED AT '{spill_path}' ({total_lines} lines)]...\n"
            if spill_path
            else f"\n...[TRUNCATED {len(content_str) - head_len - tail_len} CHARS]...\n"
        )
        return metadata_str + "\n" + content_str[:head_len] + spill_note + content_str[-tail_len:]

    head_budget = int((max_chars - 320) * 0.72)
    tail_budget = max(400, (max_chars - 320) - head_budget)
    omitted = max(0, total_chars - head_budget - tail_budget)

    if spill_path:
        if total_lines > 400 or total_chars > 20000:
            footer = (
                f"\n\n[OUTPUT SPILLED TO FILE: {total_chars} chars, {total_lines} lines -> '{spill_path}'. "
                f"Do NOT re-run this tool and do NOT paginate this huge file with file_operations(view). "
                f"Extract the exact matching items/prices/links in ONE step using run_python_code to read and filter '{spill_path}'.]"
            )
        else:
            footer = (
                f"\n\n[OUTPUT SPILLED TO FILE: {total_chars} chars, {total_lines} lines -> '{spill_path}'. "
                f"Do NOT re-run this tool for the same data; read or filter '{spill_path}' via run_python_code or file_operations(action='view').]"
            )
    else:
        footer = ""

    return (
        f"{text_str[:head_budget]}"
        f"\n\n...[OMITTED {omitted} MIDDLE CHARS OUT OF {total_chars} TOTAL]...\n\n"
        f"{text_str[-tail_budget:]}"
        f"{footer}"
    )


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
    r"(Detected Elements \(\d+[^\n]*\):|DETECTED ELEMENTS:)\n.*",
    re.DOTALL,
)


def _collapse_stale_gui_tool_messages(messages: List[Dict[str, Any]]) -> None:
    for msg in messages:
        if msg.get("role") == "tool" and msg.get("name") == "gui_controller":
            content = msg.get("content")
            if isinstance(content, str) and ("Detected Elements (" in content or "DETECTED ELEMENTS:" in content):
                msg["content"] = _GUI_ELEMENTS_BLOCK_RE.sub(
                    r"\1 [previous screen elements collapsed — use latest screen]",
                    content,
                )


def _collapse_old_visual_messages(messages: List[Dict[str, Any]], up_to_index: Optional[int] = None) -> None:
    limit = len(messages) if up_to_index is None else min(len(messages), int(up_to_index))
    for i in range(limit):
        msg = messages[i]
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        has_img = any(isinstance(p, dict) and p.get("type") == "image_url" for p in content)
        if not has_img:
            continue
        text_parts = [
            str(p.get("text") or "").strip()
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        ]
        merged = "\n".join(p for p in text_parts if p).strip()
        stub = "[Previous visual observation collapsed — rely on latest screen or tool results]"
        msg["content"] = f"{merged}\n{stub}".strip() if merged else stub


def _strip_images_for_text_only(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            text_parts = [
                str(p.get("text") or "").strip()
                for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            merged = "\n".join(p for p in text_parts if p).strip()
            notice = (
                "[SYSTEM NOTICE: Active model is text-only (vision disabled). "
                "No image is attached. Rely on text observations, Detected Elements, states, zones, and keyboard shortcuts.]"
            )
            new_msg = dict(msg)
            new_msg["content"] = f"{merged}\n{notice}".strip() if merged else notice
            cleaned.append(new_msg)
        else:
            cleaned.append(msg)
    return cleaned


def _append_user_message(messages: List[Dict[str, Any]], content: Any) -> None:
    if not messages or messages[-1].get("role") != "user":
        messages.append({"role": "user", "content": content})
        return

    prev = messages[-1].get("content")
    if isinstance(prev, list) or isinstance(content, list):
        prev_parts = prev if isinstance(prev, list) else ([{"type": "text", "text": str(prev)}] if prev else [])
        new_parts = content if isinstance(content, list) else ([{"type": "text", "text": str(content)}] if content else [])
        messages[-1]["content"] = list(prev_parts) + list(new_parts)
    else:
        prev_str = str(prev or "").strip()
        new_str = str(content or "").strip()
        messages[-1]["content"] = f"{prev_str}\n\n{new_str}".strip() if prev_str else new_str


def _estimate_messages_chars(messages: List[Dict[str, Any]]) -> int:
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    if part.get("type") == "text":
                        total += len(str(part.get("text") or ""))
                    elif part.get("type") == "image_url":
                        total += 1500
        tcs = msg.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                fn = tc.get("function") if isinstance(tc, dict) else None
                if isinstance(fn, dict):
                    total += len(str(fn.get("name") or "")) + len(str(fn.get("arguments") or ""))
    return total


def _compact_old_tool_messages(
    messages: List[Dict[str, Any]],
    max_total_chars: int = _MAX_MESSAGES_CHARS,
    keep_recent_tools: int = 8,
) -> None:
    if _estimate_messages_chars(messages) <= max_total_chars:
        return
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tools:
        return
    for idx in tool_indices[:-keep_recent_tools]:
        content = messages[idx].get("content")
        if isinstance(content, str) and len(content) > 650:
            messages[idx]["content"] = (
                f"{content[:420].rstrip()}\n...[earlier tool output compacted from {len(content)} chars]"
            )
        if _estimate_messages_chars(messages) <= max_total_chars:
            break


def _canonical_args_hash(args: Any) -> str:
    try:
        serialized = json.dumps(args if isinstance(args, dict) else {}, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(args)
    return hashlib.md5(serialized.encode("utf-8", errors="ignore")).hexdigest()[:12]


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
    if gui_action in ("click_by_id", "double_click_by_id", "right_click_by_id"):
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
    if gui_action in ("press_key", "hotkey"):
        return "Pressing Keys"
    if gui_action in ("scroll_down", "scroll_up"):
        return "Scrolling"
    return f"GUI: {gui_action}"


def _describe_tool_call(key: str, value: Any) -> str:
    if not isinstance(value, dict):
        return f"Running {key}"
    if key == "memory_actions":
        if value.get("search_memory"):
            sm = value.get("search_memory")
            if isinstance(sm, dict):
                q = str(sm.get("query") or "all")[:36]
                k = str(sm.get("kind") or "all")
                return f"Searching Memory ({k}): {q}"
            return f"Searching Memory: {str(sm)[:40]}"
        if value.get("recent_logs"):
            return "Fetching 15-Day Recent Logs"
        if value.get("behavioral_recall"):
            return f"Recalling Preferences: {str(value.get('behavioral_recall'))[:40]}"
        recall_val = value.get("lifetime_recall")
        if recall_val:
            if isinstance(recall_val, list):
                parsed = []
                for item in recall_val:
                    if isinstance(item, dict):
                        ent = item.get("entity", "")
                        rel = item.get("relation", "")
                        if ent and rel:
                            parsed.append(f"{ent} ({rel})")
                        elif ent:
                            parsed.append(ent)
                    elif isinstance(item, str):
                        parsed.append(item)
                return f"Recalling LTM: {', '.join(parsed)}"
            return f"Recalling LTM: {recall_val}"
        return "Memory lookup"
    if key == "search_actions":
        return str(
            value.get("web", "")
            or value.get("youtube", "")
            or value.get("arxiv", "")
            or value.get("vault", "")
            or value.get("read_webpage", "")
            or "Search"
        )[:64]
    if key == "execute_terminal_command":
        return str(value.get("command", ""))[:64]
    if key == "run_python_code":
        code = str(value.get("code_string", "")).strip()
        return code.split("\n")[0][:60] if code else "Running Script"
    if key == "deep_research":
        return str(value.get("topic", ""))[:64]
    if key == "email_action":
        if value.get("action") == "fetch":
            s_d = value.get("start_date", "")
            e_d = value.get("end_date") or s_d
            return f"Fetching Emails: {s_d} to {e_d}"
        return f"To: {value.get('to', '')}"
    if key in ("whatsapp_action", "telegram_action"):
        return f"To: {value.get('to', '')}"
    if key == "image_command":
        return str(value.get("prompt", ""))[:64]
    if key == "calendar_action":
        return f"{str(value.get('action', '')).capitalize()} Calendar"
    if key == "clipboard_action":
        return f"{str(value.get('action', '')).upper()} Clipboard"
    if key == "file_operations":
        act = str(value.get("action") or "File operation")
        fp = value.get("file_path")
        return f"{act}: {os.path.basename(str(fp))}" if fp else act
    if key == "gui_controller":
        return _describe_agentic_gui_action(value)
    if key == "screen_canvas":
        c_act = str(value.get("action") or "draw").strip().lower()
        if c_act == "draw":
            c_items = value.get("items") if isinstance(value.get("items"), list) else []
            return f"Canvas: draw ({len(c_items) or 1} item(s))"
        if c_act in ("update", "restyle"):
            c_upds = value.get("updates") if isinstance(value.get("updates"), list) else []
            return f"Canvas: update ({len(c_upds) or 1})"
        return f"Canvas: {c_act}"
    if key == "system_controller":
        parts = []
        if value.get("apps_to_open"):
            parts.append(f"open {', '.join(str(a) for a in value['apps_to_open'][:3])}")
        if value.get("apps_to_close"):
            parts.append(f"close {', '.join(str(a) for a in value['apps_to_close'][:3])}")
        if value.get("urls_to_open"):
            parts.append(f"url {str(value['urls_to_open'][0])[:36]}")
        if value.get("youtube_play"):
            parts.append(f"youtube: {str(value['youtube_play'])[:30]}")
        if value.get("system_action"):
            parts.append(str(value["system_action"]))
        if value.get("volume_action"):
            parts.append(f"vol {value.get('volume_action')}")
        if value.get("brightness_action"):
            parts.append(f"bright {value.get('brightness_action')}")
        return " · ".join(parts) if parts else "System Control"
    if key == "mobile_action":
        mob_act = str(value.get("action") or "").strip()
        if mob_act == "raw_command" or (not mob_act and value.get("termux_command")):
            return f"Phone Shell: {str(value.get('termux_command', ''))[:50]}"
        mob_target = (
            value.get("query")
            or value.get("phone_number")
            or value.get("target")
            or value.get("url")
            or value.get("path")
            or ""
        )
        suffix = f" ({str(mob_target)[:35]})" if mob_target else ""
        return f"Phone: {mob_act or 'action'}{suffix}"
    if key == "file_transfer_action":
        if value.get("job_id") and not value.get("file_paths"):
            prefix = "Cancel Transfer" if value.get("cancel") else "Transfer Status"
            return f"{prefix}: {value.get('job_id')}"
        f_count = len(value.get("file_paths") or [])
        return f"Transfer ({value.get('direction', '')}): {f_count} file(s)"
    if key == "ask_user":
        return f"Asking User: {str(value.get('question', ''))[:60]}"
    if key.startswith("mcp__"):
        parts = key.split("__", 2)
        if len(parts) == 3:
            return f"MCP [{parts[1]}]: {parts[2]}"
        return f"MCP: {key}"
    return f"Running {key}"


def _sanitize_python_emojis(t_val: dict) -> None:
    code = str(t_val.get("code_string") or "").strip()
    if not code:
        return
    emoji_map = {
        "✅": "[OK]", "❌": "[ERR]", "🎉": "[DONE]", "✨": "[STAR]",
        "🔥": "[FIRE]", "🚀": "[ROCKET]", "✓": "[V]", "✔": "[V]",
        "✗": "[X]", "✘": "[X]", "\\u2705": "[OK]", "\\u274C": "[ERR]",
        "\\u2713": "[V]", "\\u2717": "[X]",
    }
    for em, repl in emoji_map.items():
        if em in code:
            code = code.replace(em, repl)
    t_val["code_string"] = code


def _track_tool_metadata(
    t_key: str,
    t_val: dict,
    obs_text: str,
    metadata_tracker: dict,
    memory_instance,
    ephemeral: dict,
) -> None:
    is_user_cancelled = "[USER_CANCELLED]" in obs_text
    is_user_edited = "[NOTE: User explicitly edited" in obs_text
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
            metadata_tracker["system_events"].append(
                f"Image {t_val.get('action', 'generate')}: {img_path or str(t_val.get('prompt', ''))[:40]}"
            )
        elif t_key == "file_operations":
            touched = []
            if t_val.get("file_path"):
                touched.append(str(t_val["file_path"]))
            if isinstance(t_val.get("file_paths"), list):
                touched.extend(str(p) for p in t_val["file_paths"] if p)
            if isinstance(t_val.get("files"), list):
                touched.extend(
                    str(item.get("file_path"))
                    for item in t_val["files"]
                    if isinstance(item, dict) and item.get("file_path")
                )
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
        elif t_key in ("email_action", "whatsapp_action", "telegram_action"):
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
            if not is_user_cancelled:
                if t_val.get("file_path") and str(t_val["file_path"]) not in metadata_tracker["files_touched"]:
                    metadata_tracker["files_touched"].append(str(t_val["file_path"]))
                if isinstance(t_val.get("file_paths"), list):
                    for fp in t_val["file_paths"]:
                        if fp and str(fp) not in metadata_tracker["files_touched"]:
                            metadata_tracker["files_touched"].append(str(fp))
        elif t_key == "execute_terminal_command":
            metadata_tracker["system_events"].append(f"Terminal Command: {t_val.get('command', '')}")
        elif t_key == "run_python_code":
            metadata_tracker["system_events"].append("Executed Python Code Script")
        else:
            metadata_tracker["system_events"].append(f"Executed {t_key}")
    except Exception as meta_err:
        logger.error(f"⚠️ Error tracking metadata: {meta_err}")


def _build_runtime_footer(step_num: int, max_steps: int, panic_step: int) -> str:
    parts = [f"Step {step_num}/{max_steps}", f"Time: {datetime.now().strftime('%I:%M %p')}"]
    try:
        from tools.SystemTools.ScreenCanvasTool import get_canvas_state_snapshot
        snap = get_canvas_state_snapshot()
        cnt = int(snap.get("count") or 0)
        if cnt > 0:
            ids = ", ".join(it.get("summary", it.get("id", "")) for it in (snap.get("items") or [])[:5])
            extra = f" (+{cnt - 5} more)" if cnt > 5 else ""
            parts.append(f"Canvas({cnt}): {ids}{extra}")
    except Exception:
        pass
    if step_num >= panic_step:
        parts.append("WARNING: Step budget nearly exhausted — deliver your final answer now.")
    return f"\n\n[RUNTIME_STATE] {' | '.join(parts)}"


def _execute_memory_action_local(mem_data: dict, memory_instance) -> str:
    if not isinstance(mem_data, dict):
        return "Observation: Error -> Invalid memory_actions payload."

    outputs: List[str] = []

    if mem_data.get("search_memory") is not None:
        sm = mem_data.get("search_memory")
        if isinstance(sm, dict):
            query = str(sm.get("query") or "all").strip()
            kind = str(sm.get("kind") or "all").strip().lower()
        else:
            query = str(sm or "all").strip()
            kind = "all"
        logger.info(f"🧠 Agent requesting Unified Memory Search (kind={kind}, query='{query}')")
        try:
            from core.brain.Memory.MemoryStore import memory_store
            outputs.append(str(memory_store.search_memory(query=query, kind=kind)))
        except Exception as e:
            logger.error(f"❌ Unified Memory Search crashed: {e}", extra={"ui_shown": True})
            outputs.append(f"Observation: Error -> Memory search error: {e}")

    if mem_data.get("recent_logs"):
        if memory_instance:
            query_value = mem_data.get("recent_logs")
            logger.info(f"🧠 Agent requested Conversation Memory (query='{query_value}').")
            history_data = memory_instance.get_chat_history_for_tool(query=query_value)
            outputs.append(f"Observation: Retrieved conversation memory:\n\n{history_data}")
        else:
            outputs.append("Observation: Error -> Memory system instance is offline.")

    if mem_data.get("lifetime_recall"):
        query = mem_data.get("lifetime_recall")
        logger.info(f"🧠 Agent requesting LTM Recall for: {query}")
        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine
            outputs.append(str(ltm_engine.search_lifetime_memory(query)))
        except Exception as e:
            logger.error(f"❌ LTM Recall tool crashed: {e}", extra={"ui_shown": True})
            outputs.append(f"Observation: Error -> LTM Recall error: {e}")

    if mem_data.get("behavioral_recall"):
        query = str(mem_data.get("behavioral_recall") or "").strip()
        logger.info(f"🧠 Agent requesting Behavioral Recall for: {query}")
        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            outputs.append(str(behavioral_pattern_engine.search_patterns(query=query)))
        except Exception as e:
            logger.error(f"❌ Behavioral Recall tool crashed: {e}", extra={"ui_shown": True})
            outputs.append(f"Observation: Error -> Behavioral Recall error: {e}")

    if not outputs:
        return "Observation: Error -> No valid memory target provided. Use 'search_memory' or 'recent_logs'."

    if len(outputs) == 1:
        return outputs[0]

    cleaned_parts = [outputs[0]]
    for part in outputs[1:]:
        stripped = part[len("Observation:"):].strip() if part.startswith("Observation:") else part.strip()
        cleaned_parts.append(stripped)
    return "\n\n".join(cleaned_parts)


def run_agentic_loop(
    raw_command: str, context: str, memory_instance=None, silent: bool = False
) -> Dict[str, Any]:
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
) -> Dict[str, Any]:
    if gui_session_state is None:
        gui_session_state = {"guard_started": False, "aura_active": False}

    logger.info("🤖 AGENTIC LOOP INITIATED (Native Multi-Turn | Primary -> Fallback)...")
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

    _raw_max_steps = CONFIG.get("AGENT_MAX_STEPS", 200)
    try:
        _config_max_steps = int(_raw_max_steps)
    except (ValueError, TypeError):
        logger.warning(f"Invalid AGENT_MAX_STEPS='{_raw_max_steps}', defaulting to 200.")
        _config_max_steps = 200
    max_steps = max(10, min(_config_max_steps, 200))
    timeout_seconds = CONFIG.get("AGENT_TIMEOUT", 300)
    panic_step = max_steps - 2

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

    recent_context_xml = (
        memory_instance.get_agentic_fast_context()
        if memory_instance
        else "<Recent_Context>\nNo recent conversation.\n</Recent_Context>"
    )

    env_block = ""
    if memory_instance and hasattr(memory_instance, "get_ephemeral_context"):
        try:
            env_block = memory_instance.get_ephemeral_context(mode="agentic", current_command=raw_command)
        except TypeError:
            env_block = memory_instance.get_ephemeral_context(mode="agentic")
    elif memory_instance and hasattr(memory_instance, "get_static_ephemeral_context"):
        try:
            env_block = memory_instance.get_static_ephemeral_context(current_command=raw_command)
        except Exception:
            env_block = ""

    initial_parts = [f'<Mission>\nUser Command: "{raw_command}"\n</Mission>']
    if recent_context_xml:
        initial_parts.append(recent_context_xml)
    if context and context.strip():
        initial_parts.append(f"[HANDOFF & CONTEXT]\n{context.strip()}")
    if env_block and env_block.strip():
        initial_parts.append(f"<System_Snapshot>\n{env_block.strip()}\n</System_Snapshot>")

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": dynamic_agent_prompt},
        {"role": "user", "content": "\n\n".join(initial_parts)},
    ]

    session_id = uuid.uuid4().hex[:8]
    step = 0
    total_loop_tokens = 0
    start_time = time.time()
    metadata_tracker = {
        "apps_opened": [],
        "apps_closed": [],
        "files_touched": [],
        "system_events": [],
    }
    all_executed_tools: List[str] = []
    call_history: List[Tuple[int, str, str, bool]] = []
    consecutive_errors_by_tool: Dict[str, int] = {}
    consecutive_low_yield_by_tool: Dict[str, int] = {}
    same_tool_streak_name = ""
    same_tool_streak_count = 0
    last_spilled_file = ""
    consecutive_provider_failures = 0
    consecutive_no_tool_steps = 0
    last_no_tool_content = ""

    def _finalize_answer(final_text: str, steps_taken: int) -> Dict[str, Any]:
        safe_final = mask_secrets_in_text(final_text or "Task completed sir.")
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
            update_typing_status("completed", safe_final)
        terminal_ui.show_response(
            safe_final,
            brain="AGENTIC",
            steps=steps_taken,
            tokens=total_loop_tokens,
            elapsed_s=time.time() - start_time,
            tags=response_tags,
        )
        send_telegram_update(final_response=safe_final)
        clear_telegram_context()
        return make_result(
            safe_final,
            is_agentic=True,
            agent_executed=True,
            metadata=metadata_tracker,
        )

    while step < max_steps:
        elapsed = time.time() - start_time
        if elapsed > timeout_seconds:
            logger.warning(f"⏰ Agent loop timeout after {elapsed:.1f} seconds", extra={"ui_shown": True})
            timeout_msg = mask_secrets_in_text(
                "Task was taking too long and timed out. Please try again or provide a simpler command."
            )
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

        if memory_instance and hasattr(memory_instance, "get_and_clear_feedback"):
            live_feedback = memory_instance.get_and_clear_feedback()
            if live_feedback:
                logger.warning(f"🚨 User injected live feedback: {live_feedback}", extra={"ui_shown": True})
                terminal_ui.show_notice("Live Override", live_feedback[:120], level="info")
                _append_user_message(
                    messages,
                    f"[⚡ LIVE OVERRIDE]\nUser live update: {live_feedback}\nAdapt your next step immediately.",
                )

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

            response = None
            max_api_retries = 10
            provider_switched = (current_provider is fallback_provider)

            for attempt in range(max_api_retries):
                vision_allowed = _sync_gui_vision_mode(current_provider)
                has_any_image = any(
                    isinstance(m.get("content"), list)
                    and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
                    for m in messages
                )
                req_messages = (
                    _strip_images_for_text_only(messages)
                    if (has_any_image and not vision_allowed)
                    else messages
                )

                try:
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
                        streaming_tool_names: List[str] = []
                        ui_dirty = False
                        tool_calls: List[Dict[str, Any]] = []
                        last_finish_reason = ""
                        last_ui_update = 0.0

                        rem_budget_s = max(20.0, float(timeout_seconds) - (time.time() - start_time))
                        turn_wall_timeout = min(120.0, rem_budget_s)
                        stream_gen = current_provider.generate_stream(
                            messages=req_messages,
                            tools=native_tools,
                            temperature=0.1,
                            max_tokens=16384,
                            wall_timeout=turn_wall_timeout,
                        )
                        try:
                            for chunk in stream_gen:
                                if is_shutdown():
                                    break
                                if (time.time() - start_time) > timeout_seconds:
                                    raise TimeoutError("Agent loop timeout exceeded during stream")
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
                        finally:
                            try:
                                stream_gen.close()
                            except Exception:
                                pass

                        if is_shutdown():
                            response = None
                            break

                        thought_tokens = count_tokens(raw_thought_text)
                        content_tokens = count_tokens(content_text)
                        tool_tokens = (
                            count_tokens(tool_delta_text)
                            if tool_delta_text
                            else (count_tokens(json.dumps(tool_calls, default=str)) if tool_calls else 0)
                        )
                        total_loop_tokens += thought_tokens + content_tokens + tool_tokens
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
                            messages=req_messages,
                            tools=native_tools,
                            temperature=0.1,
                            max_tokens=16384,
                            stream=False,
                        )
                        if response.get("error"):
                            raise Exception(response["error"])

                        total_loop_tokens += (
                            count_tokens(response.get("reasoning_content", ""))
                            + count_tokens(response.get("content", ""))
                            + count_tokens(json.dumps(response.get("tool_calls", []), default=str))
                        )
                    break

                except Exception as api_err:
                    if is_shutdown() or (time.time() - start_time) > timeout_seconds:
                        response = None
                        break
                    error_msg = str(api_err)
                    error_lower = error_msg.lower()

                    is_vision_err = (
                        has_any_image
                        and vision_allowed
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
                        current_provider = fallback_provider
                        provider_switched = True
                        _sync_gui_vision_mode(current_provider)
                        logger.info(f"Switched to fallback provider: {current_provider.__class__.__name__}")
                        terminal_ui.show_notice(
                            "Provider",
                            f"Switched to {current_provider.__class__.__name__} ({switch_reason})",
                            level="warning",
                        )
                        continue
                    elif should_abort:
                        logger.error(f"All providers failed with fatal errors. Last: {api_err}")
                        raise api_err
                    elif attempt < max_api_retries - 1:
                        logger.warning(
                            f"API Generation failed (Attempt {attempt + 1}/{max_api_retries}): {api_err}. Retrying in 2 seconds..."
                        )
                        time.sleep(2)
                    else:
                        logger.error(f"API failed completely after {max_api_retries} attempts.")
                        raise api_err

            if response is None:
                continue

            consecutive_provider_failures = 0
            _collapse_old_visual_messages(messages)

            thought_text = (response.get("reasoning_content") or response.get("content") or "").strip() or "Analyzing context..."
            raw_content = str(response.get("content") or "")
            raw_finish_reason = str(response.get("finish_reason") or "").lower()
            raw_tool_calls = response.get("tool_calls") or []

            masked_thought = mask_secrets_in_text(thought_text)
            logger.info(f"🧠 Agent Thought: {masked_thought}")
            terminal_ui.show_thought(masked_thought, step=step + 1, total_steps=max_steps)

            truncation_reasons: List[str] = []
            if raw_finish_reason in ("length", "max_tokens", "token_limit"):
                truncation_reasons.append(f"finish_reason={raw_finish_reason}")

            parsed_calls: List[Dict[str, Any]] = []
            complete_task_call: Optional[Dict[str, Any]] = None
            used_turn_ids = set()

            for idx, tc in enumerate(raw_tool_calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function")
                if not isinstance(fn, dict):
                    continue
                tc_name = str(fn.get("name") or "").strip()
                if not tc_name:
                    continue
                tc_id = str(tc.get("id") or f"call_s{step + 1}_{idx}")
                if tc_id in used_turn_ids:
                    tc_id = f"{tc_id}_s{step + 1}_{idx}"
                used_turn_ids.add(tc_id)
                tc_args = fn.get("arguments")
                tc_raw = fn.get("raw_arguments")
                is_zero_arg = tc_name in zero_arg_tools

                if isinstance(tc_args, dict):
                    if not tc_args and not is_zero_arg:
                        truncation_reasons.append(
                            f"tool_call '{tc_name}' has EMPTY dict args — server returned unparsed args"
                        )
                        continue
                    norm_args = tc_args
                elif tc_args is None and is_zero_arg:
                    norm_args = {}
                elif isinstance(tc_args, str):
                    stripped_args = tc_args.strip()
                    if stripped_args in ("", "{}", "null", "None"):
                        if is_zero_arg:
                            norm_args = {}
                        else:
                            truncation_reasons.append(
                                f"tool_call '{tc_name}' has EMPTY/void args (len={len(tc_args)})"
                            )
                            continue
                    else:
                        try:
                            loaded = json.loads(tc_args)
                            if isinstance(loaded, dict):
                                norm_args = loaded
                            else:
                                truncation_reasons.append(f"tool_call '{tc_name}' args JSON is not an object")
                                continue
                        except json.JSONDecodeError as jde:
                            truncation_reasons.append(f"tool_call '{tc_name}' JSON invalid: {jde}")
                            continue
                else:
                    truncation_reasons.append(f"tool_call '{tc_name}' args invalid type={type(tc_args).__name__}")
                    continue

                entry = {
                    "id": tc_id,
                    "name": tc_name,
                    "arguments": norm_args,
                    "raw_arguments": tc_raw if isinstance(tc_raw, str) and tc_raw.strip() else json.dumps(norm_args, ensure_ascii=False),
                }
                if tc_name == "complete_task":
                    complete_task_call = entry
                else:
                    parsed_calls.append(entry)

            if raw_content.strip() and not parsed_calls and complete_task_call is None:
                lower_raw = raw_content.lower()
                for marker in (
                    "unterminated string",
                    "json decode failed",
                    "json decode error",
                    "failed to parse tool arguments",
                    "output was truncated",
                ):
                    if marker in lower_raw:
                        truncation_reasons.append(f"text_marker='{marker}'")
                        break

            if truncation_reasons:
                reasons_str = "\n".join(f"  - {r}" for r in truncation_reasons)
                trunc_notice = (
                    "[CRITICAL - OUTPUT TRUNCATION DETECTED]\n"
                    f"Server truncated your previous tool call:\n{reasons_str}\n"
                    "No tool executed. Reduce total tool call size below 2500 characters "
                    "(create ONE file per step or append via replace_block) and retry."
                )
                _append_user_message(messages, trunc_notice)
                logger.warning(
                    f"🚨 TRUNCATION DETECTED | reasons={truncation_reasons}",
                    extra={"ui_shown": True},
                )
                if not silent:
                    update_agent_status(
                        step=step + 1,
                        total_steps=max_steps,
                        thought=masked_thought,
                        action="THINKING",
                        action_detail="",
                        observation="Provider truncated output — retrying smaller payload",
                        tokens=total_loop_tokens,
                    )
                terminal_ui.show_notice("Agentic", "Provider truncated output — retrying smaller payload", level="warning")
                step += 1
                time.sleep(0.8)
                continue

            if complete_task_call is not None and not parsed_calls:
                logger.info("✅ Agent declared task complete!")
                final_reply = str(complete_task_call["arguments"].get("response") or "Task completed sir.")
                return _finalize_answer(final_reply, step + 1)

            if not parsed_calls and complete_task_call is None:
                if _is_natural_final_reply(
                    raw_content,
                    last_no_tool_content,
                    bool(all_executed_tools),
                    consecutive_no_tool_steps,
                ):
                    logger.info("✅ Natural final response detected (no tool calls); completing task.")
                    return _finalize_answer(raw_content.strip(), step + 1)

                consecutive_no_tool_steps += 1
                last_no_tool_content = raw_content.strip()
                logger.info(f"Step {step + 1}: No tool call issued (consecutive={consecutive_no_tool_steps}).")
                terminal_ui.show_verbose("Agentic", f"Step {step + 1}/{max_steps}: reasoning only (no tool call)")

                if raw_content.strip():
                    messages.append({"role": "assistant", "content": raw_content.strip()})

                if consecutive_no_tool_steps >= 2:
                    nudge = (
                        "[NO ACTION TAKEN] You spent consecutive steps without invoking a tool or delivering a final answer. "
                        "Either call the required tool right now, or deliver your complete final response directly to the user."
                    )
                else:
                    nudge = (
                        "If you need more data or an action, invoke the required tool now; "
                        "otherwise deliver your final user-facing answer directly."
                    )
                _append_user_message(messages, nudge)
                step += 1
                time.sleep(0.3)
                continue

            consecutive_no_tool_steps = 0
            last_no_tool_content = ""

            for c in parsed_calls:
                if c["name"] == "run_python_code":
                    _sanitize_python_emojis(c["arguments"])

            unique_tool_names: List[str] = []
            details_list: List[str] = []
            tool_details_map: Dict[str, str] = {}
            for c in parsed_calls:
                tn = c["name"]
                det = _describe_tool_call(tn, c["arguments"])
                if tn not in unique_tool_names:
                    unique_tool_names.append(tn)
                    tool_details_map[tn] = det
                else:
                    tool_details_map[tn] = f"{tool_details_map[tn]} -> {det}"[:120]
                details_list.append(det)

            action_key = " | ".join(unique_tool_names)
            action_detail = " | ".join(details_list[:4])

            if not silent:
                update_agent_status(
                    step=step + 1,
                    total_steps=max_steps,
                    thought=masked_thought,
                    action=action_key,
                    action_detail=mask_secrets_in_text(action_detail),
                    tokens=total_loop_tokens,
                )
            send_telegram_update(
                step=f"{step + 1}/{max_steps}",
                thought=masked_thought,
                action=mask_secrets_in_text(f"{action_key} ({action_detail})"),
            )

            if "gui_controller" not in unique_tool_names and gui_session_state.get("aura_active"):
                try:
                    from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                    sync_gui_aura_for_foreground(active=False, owner="agentic")
                except Exception:
                    pass
                gui_session_state["aura_active"] = False

            results_by_id: Dict[str, Dict[str, Any]] = {}
            batch_to_run: List[Dict[str, Any]] = []

            for c in parsed_calls:
                cid = c["id"]
                tn = c["name"]
                targs = c["arguments"]
                ahash = _canonical_args_hash(targs)

                if tn not in ("ask_user", "complete_task"):
                    if tn not in _REPEATABLE_POLL_TOOLS and consecutive_low_yield_by_tool.get(tn, 0) >= 4:
                        spill_hint = (
                            f" Full output is already saved at '{last_spilled_file}' — parse it in one step with run_python_code."
                            if last_spilled_file
                            else ""
                        )
                        guard_msg = (
                            f"Observation: [LOOP_GUARD] Blocked '{tn}' after {consecutive_low_yield_by_tool[tn]} consecutive empty/low-yield results. "
                            f"Stop iterating on '{tn}'. Switch tool/strategy or deliver your verified answer now.{spill_hint}"
                        )
                        results_by_id[cid] = {
                            "id": cid,
                            "name": tn,
                            "observation": guard_msg,
                            "images": [],
                            "guarded": True,
                        }
                        terminal_ui.show_tool_event(
                            tn,
                            f"blocked low-yield loop ({mask_secrets_in_text(_describe_tool_call(tn, targs))})",
                            status="cancelled",
                            step=step + 1,
                            total_steps=max_steps,
                        )
                        continue

                    same_failures = [
                        i for i, (_, p_tn, p_h, p_err) in enumerate(call_history)
                        if p_tn == tn and p_h == ahash and p_err
                    ]
                    prev_failed = None
                    if same_failures:
                        last_fail_idx = same_failures[-1]
                        intervening_success = any(
                            not p_err and p_tn != tn
                            for _, p_tn, _, p_err in call_history[last_fail_idx + 1:]
                        )
                        if (not intervening_success) or len(same_failures) >= 2:
                            prev_failed = call_history[last_fail_idx][0]
                    if prev_failed is not None:
                        guard_msg = (
                            f"Observation: [LOOP_GUARD] Blocked identical retry — '{tn}' with these exact arguments "
                            f"already failed at Step {prev_failed}. Change the arguments/selector or pivot to an alternative approach."
                        )
                        results_by_id[cid] = {
                            "id": cid,
                            "name": tn,
                            "observation": guard_msg,
                            "images": [],
                            "guarded": True,
                        }
                        terminal_ui.show_tool_event(
                            tn,
                            f"blocked duplicate retry ({mask_secrets_in_text(_describe_tool_call(tn, targs))})",
                            status="cancelled",
                            step=step + 1,
                            total_steps=max_steps,
                        )
                        continue

                    if tn not in _REPEATABLE_POLL_TOOLS:
                        prev_success_steps = [
                            s_num for (s_num, p_tn, p_h, p_err) in call_history
                            if p_tn == tn and p_h == ahash and not p_err
                        ]
                        last_was_same = bool(
                            call_history
                            and call_history[-1][1] == tn
                            and call_history[-1][2] == ahash
                            and not call_history[-1][3]
                        )
                        if last_was_same or len(prev_success_steps) >= 2:
                            guard_msg = (
                                f"Observation: [LOOP_GUARD] Skipped duplicate call — you already ran '{tn}' "
                                f"with identical arguments at Step {prev_success_steps[-1]} and it succeeded. "
                                f"Use the existing result, change parameters, or deliver the final answer."
                            )
                            results_by_id[cid] = {
                                "id": cid,
                                "name": tn,
                                "observation": guard_msg,
                                "images": [],
                                "guarded": True,
                            }
                            terminal_ui.show_tool_event(
                                tn,
                                f"skipped duplicate ({mask_secrets_in_text(_describe_tool_call(tn, targs))})",
                                status="cancelled",
                                step=step + 1,
                                total_steps=max_steps,
                            )
                            continue

                if tn == "memory_actions":
                    t_mem_start = time.perf_counter()
                    det = _describe_tool_call(tn, targs)
                    terminal_ui.show_tool_event(
                        tn,
                        mask_secrets_in_text(det),
                        status="running",
                        step=step + 1,
                        total_steps=max_steps,
                    )
                    mem_obs = _execute_memory_action_local(targs, memory_instance)
                    mem_dur = time.perf_counter() - t_mem_start
                    mem_failed = _is_failure_prefix(mem_obs)
                    terminal_ui.show_tool_event(
                        tn,
                        mask_secrets_in_text(det),
                        status="error" if mem_failed else "ok",
                        step=step + 1,
                        total_steps=max_steps,
                        duration_s=mem_dur,
                        error_detail=_extract_error_summary(mem_obs) if mem_failed else "",
                    )
                    results_by_id[cid] = {
                        "id": cid,
                        "name": tn,
                        "observation": mem_obs,
                        "images": [],
                        "duration_s": mem_dur,
                    }
                elif tn == "ask_user" and silent:
                    silent_obs = (
                        "Observation: [SILENT/REMOTE MODE ACTIVE] Desktop input popup cannot be shown while running "
                        "in background/remote mode. Ask the user your question directly in your final reply."
                    )
                    terminal_ui.show_tool_event(
                        "ask_user",
                        "remote mode — asking directly in reply",
                        status="cancelled",
                        step=step + 1,
                        total_steps=max_steps,
                    )
                    results_by_id[cid] = {
                        "id": cid,
                        "name": tn,
                        "observation": silent_obs,
                        "images": [],
                    }
                else:
                    batch_to_run.append(c)

            if batch_to_run:
                def _on_tool_start(t_name: str) -> None:
                    if t_name == "ask_user":
                        return
                    terminal_ui.show_tool_event(
                        t_name,
                        mask_secrets_in_text(tool_details_map.get(t_name, "")),
                        status="running",
                        step=step + 1,
                        total_steps=max_steps,
                    )

                def _on_tool_done(t_name: str, t_res: Any, t_dur: float) -> None:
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

                has_gui_tool = any(c["name"] == "gui_controller" for c in batch_to_run)
                if has_gui_tool:
                    from tools.SystemTools.GuiTools import (
                        start_gui_abort_guard,
                        stop_gui_abort_guard,
                        sync_gui_aura_for_foreground,
                    )
                    first_gui = next(c for c in batch_to_run if c["name"] == "gui_controller")
                    gui_scope = str(first_gui["arguments"].get("scope") or "auto")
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
                        batch_results = execute_tool_calls_batch(
                            batch_to_run,
                            on_tool_start=_on_tool_start,
                            on_tool_done=_on_tool_done,
                        )
                    finally:
                        stop_gui_abort_guard()
                        gui_session_state["guard_started"] = False
                else:
                    batch_results = execute_tool_calls_batch(
                        batch_to_run,
                        on_tool_start=_on_tool_start,
                        on_tool_done=_on_tool_done,
                    )

                start_time += consume_confirmation_wait_time()
                for item_res in batch_results:
                    results_by_id[item_res["id"]] = item_res

            step_aborted = False
            step_any_failure = False
            step_any_blocker = False
            step_images: List[Dict[str, Any]] = []
            step_ui_obs_parts: List[str] = []
            has_new_gui_elements = False

            assistant_tool_calls_payload: List[Dict[str, Any]] = []
            tool_result_messages: List[Dict[str, Any]] = []

            for call_idx, c in enumerate(parsed_calls):
                cid = c["id"]
                tn = c["name"]
                targs = c["arguments"]
                res_entry = results_by_id.get(cid) or {
                    "id": cid,
                    "name": tn,
                    "observation": "Observation: [ERROR] No tool result returned.",
                    "images": [],
                }
                raw_obs = str(res_entry.get("observation") or "Observation: Empty result.")
                is_guarded = bool(res_entry.get("guarded", False))

                if "[GUI_ABORTED]" in raw_obs:
                    step_aborted = True

                if "[SAFETY_BRAKE]" in raw_obs and not silent:
                    try:
                        from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                        sync_gui_aura_for_foreground(active=True, mode="warning", owner="agentic")
                        gui_session_state["aura_active"] = True
                    except Exception:
                        pass

                if "ACTION_REQUIRED:" in raw_obs:
                    step_any_blocker = True
                    obs_clean = raw_obs[len("Observation:"):].strip() if raw_obs.startswith("Observation:") else raw_obs
                    raw_obs = (
                        "Observation: [AUTH OR API BLOCKER — TOOL CANNOT COMPLETE] "
                        f"{obs_clean} "
                        "MANDATORY NEXT ACTION: Deliver a clear message (Hindi in Devanagari + English tech terms/commands/URLs) explaining: "
                        "(1) What is not connected or missing. "
                        "(2) The exact command to run in a NEW terminal after closing Jarvis. "
                        "(3) Any URL where they can obtain the required API key. "
                        "Do NOT retry this tool and do NOT claim task completion."
                    )
                    logger.warning(f"🚨 AUTH/API BLOCKER detected: {obs_clean[:200]}")

                is_failure = _is_failure_prefix(raw_obs)
                is_cancelled = "[USER_CANCELLED]" in raw_obs or "[SAFETY_BRAKE]" in raw_obs

                if not is_guarded:
                    call_history.append((step + 1, tn, _canonical_args_hash(targs), bool(is_failure and not is_cancelled)))

                is_low_yield = (not is_guarded) and (not is_failure) and (not is_cancelled) and (not (res_entry.get("images") or [])) and _is_low_yield_observation(raw_obs)

                if is_failure and not is_cancelled:
                    step_any_failure = True
                    if not is_guarded:
                        consecutive_errors_by_tool[tn] = consecutive_errors_by_tool.get(tn, 0) + 1
                        if consecutive_errors_by_tool[tn] >= 2:
                            raw_obs += (
                                f"\n\n[TWO_STRIKE_PIVOT] '{tn}' has failed {consecutive_errors_by_tool[tn]} times in a row. "
                                f"Abandon this failing approach immediately and switch to an alternative strategy or tool."
                            )
                elif not is_guarded:
                    consecutive_errors_by_tool[tn] = 0
                    if tn not in all_executed_tools:
                        all_executed_tools.append(tn)
                    _track_tool_metadata(tn, targs, raw_obs, metadata_tracker, memory_instance, ephemeral)

                    if is_low_yield and tn not in _REPEATABLE_POLL_TOOLS:
                        consecutive_low_yield_by_tool[tn] = consecutive_low_yield_by_tool.get(tn, 0) + 1
                        if consecutive_low_yield_by_tool[tn] >= 2:
                            spill_hint = (
                                f" Full page/output is already saved at '{last_spilled_file}' — parse and filter it in ONE step using run_python_code."
                                if last_spilled_file
                                else ""
                            )
                            raw_obs += (
                                f"\n\n[LOW_YIELD_PIVOT] '{tn}' returned empty/no-match results {consecutive_low_yield_by_tool[tn]} times in a row. "
                                f"Stop guessing selector/query variations on '{tn}'. Switch strategy or deliver the verified results you already have.{spill_hint}"
                            )
                    else:
                        if tn in consecutive_low_yield_by_tool:
                            consecutive_low_yield_by_tool[tn] = 0
                        if any(k in tn for k in ("navigate", "click", "type", "gui_controller", "execute_terminal_command")):
                            consecutive_low_yield_by_tool.clear()

                if not is_guarded:
                    if tn == same_tool_streak_name:
                        same_tool_streak_count += 1
                    else:
                        same_tool_streak_name = tn
                        same_tool_streak_count = 1
                    if (
                        same_tool_streak_count >= 4
                        and tn not in ("gui_controller", "file_operations", "screen_canvas")
                        and "[LOW_YIELD_PIVOT]" not in raw_obs
                        and "[TWO_STRIKE_PIVOT]" not in raw_obs
                    ):
                        spill_hint = (
                            f" Extract directly from saved file '{last_spilled_file}' using run_python_code."
                            if last_spilled_file
                            else ""
                        )
                        raw_obs += (
                            f"\n\n[THRASH_GUARD] You have invoked '{tn}' {same_tool_streak_count} consecutive times without finishing. "
                            f"Pivot to a more direct tool/method or return your verified answer now.{spill_hint}"
                        )

                if tn == "gui_controller" and ("Detected Elements (" in raw_obs or "DETECTED ELEMENTS:" in raw_obs):
                    has_new_gui_elements = True

                for img in res_entry.get("images") or []:
                    if isinstance(img, dict) and img.get("data"):
                        step_images.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{img.get('mime_type', 'image/jpeg')};base64,{img['data']}"},
                        })

                dur_ms = int(round(float(res_entry.get("duration_s") or 0.0) * 1000.0))
                status_lbl = (
                    "GUARDED" if is_guarded else (
                        "ERROR" if (is_failure and not is_cancelled) else (
                            "CANCELLED" if is_cancelled else ("LOW_YIELD" if is_low_yield else "OK")
                        )
                    )
                )
                args_preview = mask_secrets_in_text(json.dumps(targs, ensure_ascii=False, default=str))[:180]
                obs_preview = mask_secrets_in_text(raw_obs.replace("\n", " "))[:160]
                logger.info(
                    f"🔧 Tool [{tn}] status={status_lbl} | dur={dur_ms}ms | obs_chars={len(raw_obs)} | args={args_preview} | obs={obs_preview}"
                )

                spill_ctx = {
                    "session_id": session_id,
                    "step": step + 1,
                    "tool": tn,
                    "idx": call_idx,
                }
                opt_obs = optimize_observation(
                    raw_obs,
                    max_chars=_MAX_INLINE_OBS_CHARS,
                    spill_ctx=spill_ctx,
                )
                if spill_ctx.get("spill_path"):
                    last_spilled_file = str(spill_ctx["spill_path"])

                clean_ui_piece = re.sub(
                    r"\s*\[NOTE: User explicitly edited.*?\]",
                    " (Edited by User)",
                    raw_obs,
                    flags=re.DOTALL,
                ).strip()[:160]
                step_ui_obs_parts.append(mask_secrets_in_text(clean_ui_piece))

                assistant_tool_calls_payload.append({
                    "id": cid,
                    "type": "function",
                    "function": {
                        "name": tn,
                        "arguments": json.dumps(targs, ensure_ascii=False),
                    },
                })
                tool_result_messages.append({
                    "role": "tool",
                    "tool_call_id": cid,
                    "name": tn,
                    "content": opt_obs,
                })

            if step_aborted:
                if gui_session_state.get("aura_active"):
                    try:
                        from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
                        sync_gui_aura_for_foreground(active=False, owner="agentic")
                    except Exception:
                        pass
                    gui_session_state["aura_active"] = False
                abort_msg = "[calm] ठीक है भाई, GUI automation रोक दिया।"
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

            combined_ui_obs = " | ".join(step_ui_obs_parts)[:200]
            if not silent:
                update_agent_status(
                    step=step + 1,
                    total_steps=max_steps,
                    thought=masked_thought,
                    action=action_key,
                    action_detail=mask_secrets_in_text(action_detail),
                    observation=combined_ui_obs,
                    tokens=total_loop_tokens,
                )
            if not step_any_failure:
                send_telegram_update(observation=combined_ui_obs)

            if complete_task_call is not None:
                if not step_any_failure and not step_any_blocker:
                    logger.info("✅ Companion tools succeeded; finalizing with complete_task.")
                    final_reply = str(complete_task_call["arguments"].get("response") or "Task completed sir.")
                    return _finalize_answer(final_reply, step + 1)
                assistant_tool_calls_payload.append({
                    "id": complete_task_call["id"],
                    "type": "function",
                    "function": {
                        "name": "complete_task",
                        "arguments": json.dumps(complete_task_call["arguments"], ensure_ascii=False),
                    },
                })
                tool_result_messages.append({
                    "role": "tool",
                    "tool_call_id": complete_task_call["id"],
                    "name": "complete_task",
                    "content": "Observation: Deferred complete_task because a companion tool call failed or requires user action. Resolve it first.",
                })

            if has_new_gui_elements:
                _collapse_stale_gui_tool_messages(messages)

            if tool_result_messages:
                tool_result_messages[-1]["content"] += _build_runtime_footer(step + 1, max_steps, panic_step)

            messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": assistant_tool_calls_payload,
            })
            messages.extend(tool_result_messages)

            if step_images:
                messages.append({
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "[VISUAL_OBSERVATION] Attached image(s) from the tool call(s) above. Inspect directly and continue.",
                        }
                    ] + step_images,
                })

            _compact_old_tool_messages(messages, max_total_chars=_MAX_MESSAGES_CHARS, keep_recent_tools=8)

            step += 1
            if "gui_controller" in unique_tool_names and not step_any_failure:
                time.sleep(0.05)
            else:
                time.sleep(0.25)

        except Exception as e:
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
            _append_user_message(
                messages,
                f"[SYSTEM ERROR] Recoverable error occurred: {str(e)[:400]}. Continue from the last valid state.",
            )
            step += 1

    limit_msg = mask_secrets_in_text(
        f"I have reached the maximum steps ({max_steps}). The task has hit the loop limit. Please provide a simpler command."
    )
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
