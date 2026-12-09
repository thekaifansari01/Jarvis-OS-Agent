import json
import os
import re
import time
import tempfile
import traceback
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import openai

from core.logger.logger import logger
from core.brain.Processor.Prompts import SYSTEM_PROMPT
from core.brain.prompts import (
    normalize_domains,
    select_behavioral_domain,
)
from core.brain.config import FAST_BRAIN_API_KEY, FAST_BRAIN_MODEL, FAST_BRAIN_ENDPOINT
from core.ui.typing_status import update_typing_status, launch_popup
from core.ui.telegram_status import send_telegram_update, clear_telegram_context
from core.ui.terminalUi import terminal_ui

USER_NAME = os.getenv("USER_NAME", "Sir")
FAST_MODEL = FAST_BRAIN_MODEL

FAST_SEARCH_SUMMARY_PROMPT = (
    "You are Jarvis, an ultra-fast, sharp, witty AI assistant built by Kaif Ansari (Mindly). "
    "Answer the user's query using ONLY the provided [LIVE FACTS] and current time context. "
    "RULES: "
    "1. Strictly natural Hinglish/English (Roman script, NO Devanagari). "
    "2. Start with EXACTLY ONE emotion tag (e.g., [cheerful], [calm], [focused]). "
    "3. Keep it ultra-crisp: strictly 2-3 short, voice-friendly lines with the exact key numbers/facts. "
    "4. No URLs, no markdown tables, no source tags, and never say you searched the web."
)

fast_client = openai.OpenAI(
    api_key=FAST_BRAIN_API_KEY,
    base_url=FAST_BRAIN_ENDPOINT,
    timeout=20.0,
    max_retries=1,
) if FAST_BRAIN_API_KEY else None


def make_result(response, **kwargs):
    base = {
        "response": response,
        "apps_to_open": [],
        "apps_to_close": [],
        "urls_to_open": [],
        "youtube_play": "",
        "volume": {},
        "brightness": {},
        "system_action": "",
        "priority": "high"
    }
    base.update(kwargs)
    return base


def clean_json_string(raw_text: str) -> str:
    json_match = re.search(r'(\{.*\})', raw_text, re.DOTALL)
    if json_match:
        return json_match.group(1).strip()
    return re.sub(r'^```json\n|```$', '', raw_text, flags=re.MULTILINE).strip()


def build_fast_brain_context(memory_instance=None, ephemeral: dict = None, current_command: str = "") -> str:
    if memory_instance and hasattr(memory_instance, "get_ephemeral_context"):
        ephemeral_block = memory_instance.get_ephemeral_context(
            mode="fast", current_command=current_command
        )
        if ephemeral_block:
            return ephemeral_block.strip()

    now_str = datetime.now().strftime("%A, %d %B %Y | %I:%M %p")
    return f"[IDENTITY] User Name: {USER_NAME}\n[RUNTIME] Time: {now_str}"


def _build_fast_brain_tools() -> list:
    return [
        {
            "type": "function",
            "function": {
                "name": "system_controller",
                "description": "Use this tool to control system (volume, brightness, power, screenshot) or open/close apps and urls.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "A crisp natural reply starting with one emotion tag (e.g., '[cheerful] Chrome khol raha hoon.')."
                        },
                        "apps_to_open": {"type": "array", "items": {"type": "string"}},
                        "apps_to_close": {"type": "array", "items": {"type": "string"}},
                        "urls_to_open": {"type": "array", "items": {"type": "string"}},
                        "youtube_play": {"type": "string"},
                        "volume": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'set', 'increase', 'decrease'"},
                                "value": {"type": "integer"}
                            }
                        },
                        "brightness": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'set', 'increase', 'decrease'"},
                                "value": {"type": "integer"}
                            }
                        },
                        "system_action": {"type": "string", "description": "'lock', 'sleep', 'screenshot'"}
                    }
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "quick_web_search",
                "description": "Use this ONLY for simple, real-time facts like current weather, live sports scores, stock/crypto prices, or breaking news headlines.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "A short acknowledgment (e.g., '[focused] Ek second, Mumbai ka weather check kar raha hoon...')."
                        },
                        "query": {
                            "type": "string",
                            "description": "Clean, concise search keywords (e.g., 'Mumbai weather today', 'IND vs AUS live score')."
                        }
                    },
                    "required": ["query"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "escalate_to_agentic",
                "description": "Use this tool when the user's task is outside Fast Brain's scope (code writing, file operations, terminal commands, emails, WhatsApp, Telegram, memory recall, calendar, image generation/analysis, mobile device control, deep research, or any complex multi-step workflow). This hands off the FULL command to the Agentic Brain which will execute it end-to-end. When calling this tool, your main text response MUST be empty and you must NOT call any other tool in the same response.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "A brief one-line acknowledgment starting with one emotion tag (e.g., '[focused] Bhai, ye task deep hai, Agentic Brain ko handoff kar raha hoon...')."
                        },
                        "reason": {
                            "type": "string",
                            "description": "Internal one-line reason for escalation (used for logging only, not shown to user)."
                        }
                    },
                    "required": ["agent_reply"]
                }
            }
        }
    ]


def _stream_completion(completion, is_remote_silent: bool = False) -> Tuple[str, Dict[int, Dict[str, str]]]:
    buffer = ""
    tool_calls_map: Dict[int, Dict[str, str]] = {}
    last_ui_update = time.time()

    for chunk in completion:
        if not chunk.choices:
            continue

        delta = chunk.choices[0].delta

        if delta.content:
            buffer += delta.content
            if not is_remote_silent:
                now = time.time()
                if (now - last_ui_update) >= 0.08 or len(buffer) < 15:
                    update_typing_status("typing", buffer)
                    last_ui_update = now

        if delta.tool_calls:
            for tc in delta.tool_calls:
                idx = tc.index
                if idx not in tool_calls_map:
                    tool_calls_map[idx] = {"name": "", "arguments": ""}
                if tc.function:
                    if tc.function.name and not tool_calls_map[idx]["name"]:
                        tool_calls_map[idx]["name"] = tc.function.name
                    if tc.function.arguments:
                        tool_calls_map[idx]["arguments"] += tc.function.arguments

    return buffer, tool_calls_map


def _merge_unique_list(target: list, additions: list) -> None:
    existing = set(target)
    for item in additions:
        val = str(item or "").strip()
        if val and val not in existing:
            target.append(val)
            existing.add(val)


def _handle_system_controller(tool_args_str: str, result: dict) -> Tuple[Optional[str], bool]:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(
            f"❌ Failed to parse system_controller arguments: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        terminal_ui.show_tool_event(
            "system_controller",
            "invalid arguments",
            status="error",
            error_detail=str(e)[:140],
        )
        return None, False

    if not isinstance(args, dict):
        return None, False

    open_apps = args.get("apps_to_open") or []
    close_apps = args.get("apps_to_close") or []
    urls = args.get("urls_to_open") or []
    yt_play = str(args.get("youtube_play") or "").strip()
    vol = args.get("volume") or {}
    bright = args.get("brightness") or {}
    sys_act = str(args.get("system_action") or "").strip()

    if isinstance(open_apps, list) and open_apps:
        _merge_unique_list(result["apps_to_open"], open_apps)
    if isinstance(close_apps, list) and close_apps:
        _merge_unique_list(result["apps_to_close"], close_apps)
    if isinstance(urls, list) and urls:
        _merge_unique_list(result["urls_to_open"], urls)
    if yt_play:
        result["youtube_play"] = yt_play
    if isinstance(vol, dict) and vol:
        result["volume"] = vol
    if isinstance(bright, dict) and bright:
        result["brightness"] = bright
    if sys_act:
        result["system_action"] = sys_act

    logger.info(
        f"✅ system_controller parsed | "
        f"open={result['apps_to_open']} | close={result['apps_to_close']} | "
        f"urls={result['urls_to_open']} | yt='{result['youtube_play']}' | "
        f"vol={result['volume']} | bright={result['brightness']} | sys='{result['system_action']}'"
    )

    sys_parts = []
    if open_apps:
        sys_parts.append(f"open {', '.join(str(x) for x in open_apps)}")
    if close_apps:
        sys_parts.append(f"close {', '.join(str(x) for x in close_apps)}")
    if urls:
        sys_parts.append(f"urls {', '.join(str(x) for x in urls)}")
    if yt_play:
        sys_parts.append(f"youtube: {yt_play}")
    if isinstance(vol, dict) and vol:
        sys_parts.append(f"volume {vol.get('action', '')} {vol.get('value', '')}".strip())
    if isinstance(bright, dict) and bright:
        sys_parts.append(f"brightness {bright.get('action', '')} {bright.get('value', '')}".strip())
    if sys_act:
        sys_parts.append(sys_act)
    terminal_ui.show_tool_event("system_controller", " · ".join(sys_parts) or "executed", status="ok")

    agent_reply = str(args.get("agent_reply") or "").strip()
    return (agent_reply if agent_reply else None), (sys_act == "screenshot")


def _handle_quick_web_search(
    tool_args_str: str,
    raw_command: str,
    runtime_context: str = "",
    recent_messages: Optional[List[Dict[str, str]]] = None,
    reply_prefix: str = "",
    is_remote_silent: bool = False,
) -> str:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse quick_web_search arguments: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry bhai, search request parse nahi ho payi."

    query = str(args.get("query") or "").strip()
    agent_reply = str(args.get("agent_reply") or "[focused] Ek second, check kar raha hoon...").strip()

    if not query:
        logger.warning("⚠️ quick_web_search invoked with empty query")
        return "[sad] Sorry bhai, search query empty tha."

    t_search = time.perf_counter()
    logger.info(f"🔍 Quick web search initiated | query='{query}'")
    terminal_ui.show_tool_event("quick_web_search", query, status="running")

    if not is_remote_silent:
        ack_display = f"{reply_prefix}\n\n{agent_reply}" if reply_prefix else agent_reply
        update_typing_status("typing", ack_display)

    try:
        from tools.SearchTools.WebSearch import quick_snippet_search
        search_data = quick_snippet_search(query, max_results=2)
    except Exception as e:
        logger.error(
            f"❌ Quick web search failed: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        terminal_ui.show_tool_event(
            "quick_web_search",
            query,
            status="error",
            duration_s=time.perf_counter() - t_search,
            error_detail=str(e)[:140],
        )
        return "[sad] Sorry bhai, abhi live data fetch karne mein dikkat aa rahi hai."

    search_elapsed = time.perf_counter() - t_search
    search_text = str(search_data or "").strip()
    if (
        not search_text
        or search_text.startswith("Observation: Error")
        or "ACTION_REQUIRED:" in search_text
    ):
        logger.warning(
            f"⚠️ Quick web search returned error payload: {search_text[:160]}",
            extra={"ui_shown": True},
        )
        err_line = search_text.replace("Observation:", "").strip().splitlines()[0][:140] if search_text else "empty search response"
        terminal_ui.show_tool_event(
            "quick_web_search",
            query,
            status="error",
            duration_s=search_elapsed,
            error_detail=err_line,
        )
        if "TAVILY_API_KEY" in search_text:
            return "[sad] Bhai, TAVILY_API_KEY missing hai .env mein. https://tavily.com se free key add karke Jarvis restart karo."
        return "[sad] Sorry bhai, abhi live search response nahi aaya. Thodi der baad try karo."

    if search_text.startswith("Observation: Info"):
        terminal_ui.show_tool_event("quick_web_search", query, status="ok", duration_s=search_elapsed)
        return "[calm] Bhai, is query ke liye koi fresh live result nahi mila. Thoda specific pooch lo."

    logger.info(f"✅ Snippets fetched | chars={len(search_text)}")
    terminal_ui.show_tool_event("quick_web_search", query, status="ok", duration_s=search_elapsed)

    summary_messages = [{"role": "system", "content": FAST_SEARCH_SUMMARY_PROMPT}]
    if recent_messages:
        mini_history = list(recent_messages[-4:])
        while mini_history and mini_history[0].get("role") != "user":
            mini_history.pop(0)
        while mini_history and mini_history[-1].get("role") != "assistant":
            mini_history.pop()
        summary_messages.extend(mini_history)

    context_part = f"{runtime_context}\n\n" if runtime_context else ""
    summary_messages.append({
        "role": "user",
        "content": f"{context_part}[USER QUERY]\n{raw_command}\n\n[LIVE FACTS]\n{search_text}"
    })

    try:
        final_completion = fast_client.chat.completions.create(
            model=FAST_MODEL,
            messages=summary_messages,
            temperature=0.25,
            max_tokens=220,
            stream=True,
        )
    except Exception as e:
        logger.error(f"❌ Quick search final completion failed: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry bhai, search result summarize nahi ho paya."

    final_answer = ""
    last_ui_update = time.time()
    for chunk in final_completion:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta.content:
            final_answer += delta.content
            if not is_remote_silent:
                now = time.time()
                if (now - last_ui_update) >= 0.08 or len(final_answer) < 15:
                    display_text = f"{reply_prefix}\n\n{final_answer}" if reply_prefix else final_answer
                    update_typing_status("typing", display_text)
                    last_ui_update = now

    logger.info(f"✅ Quick web search completed | query='{query}' | answer_chars={len(final_answer)}")
    return final_answer.strip()


def _handle_escalate_to_agentic(tool_args_str: str, raw_command: str, memory_instance=None) -> Dict[str, any]:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse escalate_to_agentic arguments: {e}\n{traceback.format_exc()}")
        args = {}

    agent_reply = str(args.get("agent_reply") or "").strip()
    reason = str(args.get("reason") or "").strip()

    if not agent_reply:
        agent_reply = "[focused] Bhai, ye task thoda deep hai, Agentic Brain ko handoff kar raha hoon..."

    is_silent = False
    if memory_instance:
        if hasattr(memory_instance, "consume_silent_flag"):
            is_silent = memory_instance.consume_silent_flag()
        elif hasattr(memory_instance, "ephemeral") and isinstance(memory_instance.ephemeral, dict):
            is_silent = bool(memory_instance.ephemeral.pop("force_silent_agentic", False))

    logger.info(f"🔀 Escalation triggered | silent={is_silent} | reason: {reason or 'unspecified'} | command: '{raw_command[:80]}'")
    terminal_ui.show_tool_event("escalate_to_agentic", reason or "handing off to Agentic Brain", status="escalate")

    if not is_silent:
        update_typing_status("typing", agent_reply)

    try:
        if memory_instance and hasattr(memory_instance, "ephemeral"):
            existing_domains = memory_instance.ephemeral.get("active_domains")
            merged_domains = normalize_domains(existing_domains, raw_command)
            memory_instance.ephemeral["active_domains"] = merged_domains
            memory_instance.ephemeral["current_domain"] = select_behavioral_domain(merged_domains)

        from core.brain.Processor.AgenticBrain import run_agentic_loop
        agentic_result = run_agentic_loop(
            raw_command=raw_command,
            context="",
            memory_instance=memory_instance,
            silent=is_silent,
        )
        if isinstance(agentic_result, dict):
            logger.info(f"✅ Escalation complete | agentic_response_chars={len(str(agentic_result.get('response', '')))}")
            return agentic_result
        logger.warning("⚠️ Agentic returned non-dict result during escalation. Falling back to error message.")
        err_msg = "[sad] Bhai, Agentic Brain se response nahi mila. Command dubara try karo."
        if not is_silent:
            update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high")
    except Exception as e:
        logger.error(
            f"❌ Escalation to Agentic failed: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        terminal_ui.show_notice("FastBrain", f"Escalation failed: {str(e)[:120]}", level="error")
        err_msg = "[sad] Bhai, Agentic Brain se connect nahi ho paya. Internet check karo ya thodi der baad try karo."
        if not is_silent:
            update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high")


def _build_proactive_reveal_block(reveal_items: list) -> str:
    sections = []
    for idx, item in enumerate(reveal_items, 1):
        source = item.get("source", "Message")
        sender = item.get("sender", "Unknown")
        contact = item.get("sender_contact", "")
        subject = item.get("subject", "")
        received_at = item.get("received_at", "")
        body = str(item.get("body") or item.get("raw_data") or "").strip()
        if len(body) > 4000:
            body = body[:4000] + "\n...[truncated]"
        attachments = item.get("attachments") or []

        lines = [
            f"### Message {idx}",
            f"- Source: {source}",
            f"- Received At: {received_at}",
            f"- Sender: {sender}",
        ]
        if contact:
            lines.append(f"- Sender Contact: {contact}")
        if subject:
            lines.append(f"- Subject: {subject}")
        lines.append(f"- Content:\n{body}")
        if attachments:
            lines.append(f"- Saved Attachments: {', '.join(attachments)}")
        sections.append("\n".join(lines))

    return (
        "[[PROACTIVE_REVEAL_MODE - HIGHEST PRIORITY]]\n"
        "The user just asked to hear/read their pending incoming message(s) below.\n"
        "RULES:\n"
        "1. Answer ONLY using [PROACTIVE_REVEAL_PAYLOAD] below. Do NOT fabricate any detail.\n"
        "2. Present the message cleanly, concisely, and naturally in Hinglish/English (Roman script, NO Devanagari), starting with ONE emotion tag (e.g. [calm]).\n"
        "3. Clearly mention who sent it, via which platform, and the core message/OTP/alert details.\n"
        "4. If attachments were saved, mention that the file/media is saved.\n"
        "5. If multiple messages are listed and the user asked about a specific sender/channel, focus on that one.\n"
        "6. Keep it crisp and direct — no unnecessary filler.\n\n"
        "[PROACTIVE_REVEAL_PAYLOAD]\n"
        + "\n\n".join(sections)
    )


def fetch_from_groq(raw_command: str, memory_instance=None, ephemeral: dict = None) -> Optional[Dict[str, any]]:
    start_ts = time.perf_counter()
    is_remote_silent = bool(isinstance(ephemeral, dict) and ephemeral.get("force_silent_agentic", False))
    cmd_source = str(ephemeral.get("command_source") or "").strip() if isinstance(ephemeral, dict) else ""
    mute_voice = bool(ephemeral.get("command_mute_voice", False)) if isinstance(ephemeral, dict) else False
    response_tags = []
    if cmd_source == "telegram_bot":
        response_tags.append("telegram")
    if mute_voice:
        response_tags.append("silent")

    if isinstance(ephemeral, dict) and ephemeral.pop("proactive_declined", False):
        decline_msg = "[calm] Theek hai bhai, jab sunna ho bata dena."
        if not is_remote_silent:
            launch_popup()
            update_typing_status("completed", decline_msg)
        terminal_ui.show_response(
            decline_msg,
            brain="FAST",
            elapsed_s=time.perf_counter() - start_ts,
            tags=response_tags,
        )
        send_telegram_update(final_response=decline_msg)
        clear_telegram_context()
        return make_result(decline_msg, priority="high")

    if not fast_client:
        logger.error(
            "❌ Fast Brain client not initialized. Check FAST_BRAIN_API_KEY.",
            extra={"ui_shown": True},
        )
        err_msg = "[sad] Bhai, FAST_BRAIN_API_KEY missing hai .env mein. ACTION_REQUIRED: Add FAST_BRAIN_API_KEY to .env file and restart Jarvis."
        terminal_ui.show_notice("FastBrain", "FAST_BRAIN_API_KEY missing in .env", level="error")
        if not is_remote_silent:
            update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high")

    logger.info(f"⚡ Fast Brain invoked | command='{raw_command[:80]}'")

    result = make_result("")

    try:
        reveal_items = (
            ephemeral.pop("proactive_reveal_items", None)
            if isinstance(ephemeral, dict)
            else None
        )
        is_proactive_reveal = isinstance(reveal_items, list) and len(reveal_items) > 0

        runtime_context = build_fast_brain_context(
            memory_instance, ephemeral, current_command=raw_command
        )

        recent_messages: List[Dict[str, str]] = []
        if memory_instance and hasattr(memory_instance, "get_fast_messages"):
            recent_messages = memory_instance.get_fast_messages(
                max_turns=6, max_chars=350, exclude_command=raw_command
            )

        user_block_parts = []
        if runtime_context:
            user_block_parts.append(runtime_context)
        if is_proactive_reveal:
            user_block_parts.append(_build_proactive_reveal_block(reveal_items))
        user_block_parts.append(f"[USER MESSAGE]\n{raw_command}")

        messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT.strip()}]
        messages.extend(recent_messages)
        messages.append({"role": "user", "content": "\n\n".join(user_block_parts)})

        tools = _build_fast_brain_tools()

        if not is_remote_silent:
            launch_popup()
            update_typing_status("typing", "...")

        logger.info(
            f"📤 Sending to Fast Brain | model={FAST_MODEL} | history_turns={len(recent_messages)} | proactive_reveal={is_proactive_reveal}"
        )

        if is_proactive_reveal:
            completion = fast_client.chat.completions.create(
                model=FAST_MODEL,
                messages=messages,
                temperature=0.2,
                stream=True,
            )
        else:
            completion = fast_client.chat.completions.create(
                model=FAST_MODEL,
                messages=messages,
                temperature=0.45,
                tools=tools,
                tool_choice="auto",
                parallel_tool_calls=True,
                stream=True,
            )

        final_text, tool_calls_map = _stream_completion(completion, is_remote_silent=is_remote_silent)

        has_tool_calls = bool(tool_calls_map)
        logger.info(
            f"📥 Fast Brain stream complete | text_chars={len(final_text)} | tool_calls={len(tool_calls_map)}"
        )

        ordered_calls = [tool_calls_map[idx] for idx in sorted(tool_calls_map.keys())]

        for tc in ordered_calls:
            if tc.get("name", "").strip() == "escalate_to_agentic":
                logger.info("🔀 Escalation tool detected — handing off to Agentic Brain.")
                escalate_args_str = (tc.get("arguments") or "").strip() or "{}"
                return _handle_escalate_to_agentic(escalate_args_str, raw_command, memory_instance)

        response_parts: List[str] = []

        if has_tool_calls:
            sys_calls = [tc for tc in ordered_calls if tc.get("name", "").strip() == "system_controller"]
            other_calls = [tc for tc in ordered_calls if tc.get("name", "").strip() != "system_controller"]

            for idx, tool_call in enumerate(sys_calls + other_calls, 1):
                tool_name = tool_call.get("name", "").strip()
                tool_args_str = (tool_call.get("arguments") or "").strip() or "{}"

                if not tool_name:
                    logger.warning(f"⚠️ Empty tool name at position {idx}, skipping")
                    continue

                logger.info(f"🛠️ Executing tool call [{idx}/{len(ordered_calls)}]: {tool_name}")

                if tool_name == "system_controller":
                    agent_reply, is_screenshot = _handle_system_controller(tool_args_str, result)
                    if is_screenshot:
                        shot_name = f"jarvis_screenshot_{int(time.time())}.png"
                        shot_full_path = os.path.join(tempfile.gettempdir(), shot_name)
                        result["screenshot_filename"] = shot_name
                        if memory_instance and hasattr(memory_instance, "set_last_artifact"):
                            memory_instance.set_last_artifact("last_screenshot", shot_full_path)
                        elif isinstance(ephemeral, dict):
                            ephemeral["last_screenshot"] = shot_full_path
                    if agent_reply:
                        response_parts.append(agent_reply)

                elif tool_name == "quick_web_search":
                    prefix = "\n\n".join(response_parts)
                    search_response = _handle_quick_web_search(
                        tool_args_str=tool_args_str,
                        raw_command=raw_command,
                        runtime_context=runtime_context,
                        recent_messages=recent_messages,
                        reply_prefix=prefix,
                        is_remote_silent=is_remote_silent,
                    )
                    if search_response:
                        response_parts.append(search_response)

                else:
                    logger.warning(f"⚠️ Unknown tool call from Fast Brain: {tool_name}")

        final_text_stripped = final_text.strip()

        if response_parts:
            result["response"] = "\n\n".join(response_parts)
        elif has_tool_calls:
            result["response"] = final_text_stripped or "[calm] Done bhai."
        else:
            result["response"] = final_text_stripped

        if is_proactive_reveal and memory_instance:
            try:
                if hasattr(memory_instance, "mark_proactive_items_revealed"):
                    revealed_ids = [
                        it.get("id") for it in reveal_items
                        if isinstance(it, dict) and it.get("id")
                    ]
                    memory_instance.mark_proactive_items_revealed(revealed_ids)

                meta_files = []
                meta_events = []
                context_lines = []
                for it in reveal_items:
                    if not isinstance(it, dict):
                        continue
                    src = it.get("source", "Message")
                    sender = it.get("sender", "Unknown")
                    contact = it.get("sender_contact", "")
                    subj = it.get("subject", "")
                    atts = it.get("attachments") or []
                    meta_files.extend(atts)
                    contact_part = f" ({contact})" if contact else ""
                    subj_part = f" | Subject: {subj}" if subj else ""
                    meta_events.append(f"Revealed {src} from {sender}{contact_part}")
                    context_lines.append(f"{src} | Sender: {sender}{contact_part}{subj_part}")

                if context_lines and hasattr(memory_instance, "add_message"):
                    memory_instance.add_message(
                        "PROACTIVE_REVEALED",
                        "\n".join(context_lines),
                        metadata={
                            "files_touched": meta_files,
                            "system_events": meta_events,
                        },
                    )
            except Exception as rev_err:
                logger.warning(f"Failed to finalize proactive reveal metadata: {rev_err}")

        terminal_ui.show_response(
            result["response"] or "[silent execution]",
            brain="FAST",
            elapsed_s=time.perf_counter() - start_ts,
            tags=response_tags,
        )

        logger.info(
            f"✅ Fast Brain final response ready | chars={len(result['response'])} | "
            f"open={len(result['apps_to_open'])} close={len(result['apps_to_close'])} "
            f"urls={len(result['urls_to_open'])} sys='{result['system_action']}'"
        )

        if not is_remote_silent:
            update_typing_status("completed", result["response"])
        send_telegram_update(final_response=result["response"])
        clear_telegram_context()
        return result

    except Exception as e:
        logger.error(
            f"❌ Fast Brain fatal error: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        err_msg = "[sad] Bhai, Fast Brain mein kuch gadbad ho gayi. Please dubara try karo."
        terminal_ui.show_notice("FastBrain", str(e)[:140], level="error")
        if not is_remote_silent:
            update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high")