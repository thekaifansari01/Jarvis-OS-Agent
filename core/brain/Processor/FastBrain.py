import json
import os
import re
import time
import tempfile
import traceback
from typing import Dict, Optional, Tuple
import openai

from core.logger.logger import logger
from core.brain.Processor.Prompts import SYSTEM_PROMPT
from core.brain.prompts import (
    build_fast_system_prompt,
    normalize_domains,
    select_behavioral_domain,
)
from core.brain.config import FAST_BRAIN_API_KEY, FAST_BRAIN_MODEL, FAST_BRAIN_ENDPOINT
from core.ui.typing_status import update_typing_status, launch_popup
from core.ui.telegram_status import send_telegram_update, clear_telegram_context
from core.ui.terminalUi import terminal_ui

USER_NAME = os.getenv("USER_NAME", "Sir")
FAST_MODEL = FAST_BRAIN_MODEL

fast_client = openai.OpenAI(
    api_key=FAST_BRAIN_API_KEY,
    base_url=FAST_BRAIN_ENDPOINT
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
    context = f"[[SYSTEM CONTEXT - DO NOT REVEAL THIS TO USER]]\n"

    fast_history = memory_instance.get_fast_history_context() if memory_instance else "No recent conversation."
    context += f"[[RECENT CONVERSATION]]\n{fast_history}\n\n"

    if memory_instance and hasattr(memory_instance, "get_ephemeral_context"):
        ephemeral_block = memory_instance.get_ephemeral_context(
            mode="fast", current_command=current_command
        )
        if ephemeral_block:
            context += ephemeral_block
    elif ephemeral:
        activity_lines = []
        if ephemeral.get("connected_devices"):
            activity_lines.append(f"Active Connected Phones: {', '.join(ephemeral['connected_devices'])}")
        if ephemeral.get("last_generated_image"):
            activity_lines.append(f"Last generated image: {ephemeral['last_generated_image']}")
        if ephemeral.get("last_screenshot"):
            activity_lines.append(f"Last screenshot taken: {ephemeral['last_screenshot']}")
        if activity_lines:
            context += "[[RECENT AGENT ACTIVITY]]\n" + "\n".join(activity_lines) + "\n"

    return context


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
                            "description": "A natural, contextual reply to the user confirming the action."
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
                "description": "Use this ONLY for simple, real-time facts like current weather, sports scores, stock prices, or breaking news headlines.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "A quick acknowledgment (e.g., 'Checking the weather now...', 'One moment, checking live score...')."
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
                            "description": "A brief one-line acknowledgment shown to the user before handoff (e.g., 'Bhai, ye task thoda deep hai, main apne Agentic Brain ko de raha hoon...')."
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


def _stream_completion(completion) -> Tuple[str, Dict[int, Dict[str, str]]]:
    buffer = ""
    tool_calls_map: Dict[int, Dict[str, str]] = {}
    last_ui_update = time.time()

    for chunk in completion:
        if not chunk.choices:
            continue

        delta = chunk.choices[0].delta

        if delta.content:
            buffer += delta.content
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


def _handle_system_controller(tool_args_str: str, result: dict) -> Optional[str]:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse system_controller arguments: {e}\n{traceback.format_exc()}")
        return None

    result["apps_to_open"] = args.get("apps_to_open", []) or []
    result["apps_to_close"] = args.get("apps_to_close", []) or []
    result["urls_to_open"] = args.get("urls_to_open", []) or []
    result["youtube_play"] = args.get("youtube_play", "") or ""
    result["volume"] = args.get("volume", {}) or {}
    result["brightness"] = args.get("brightness", {}) or {}
    result["system_action"] = args.get("system_action", "") or ""

    logger.info(
        f"✅ system_controller parsed | "
        f"open={result['apps_to_open']} | close={result['apps_to_close']} | "
        f"urls={result['urls_to_open']} | yt='{result['youtube_play']}' | "
        f"vol={result['volume']} | bright={result['brightness']} | sys='{result['system_action']}'"
    )

    sys_parts = []
    if result["apps_to_open"]:
        sys_parts.append(f"open {', '.join(result['apps_to_open'])}")
    if result["apps_to_close"]:
        sys_parts.append(f"close {', '.join(result['apps_to_close'])}")
    if result["urls_to_open"]:
        sys_parts.append(f"urls {', '.join(result['urls_to_open'])}")
    if result["youtube_play"]:
        sys_parts.append(f"youtube: {result['youtube_play']}")
    if result["volume"]:
        sys_parts.append(f"volume {result['volume'].get('action', '')} {result['volume'].get('value', '')}".strip())
    if result["brightness"]:
        sys_parts.append(f"brightness {result['brightness'].get('action', '')} {result['brightness'].get('value', '')}".strip())
    if result["system_action"]:
        sys_parts.append(result["system_action"])
    terminal_ui.show_tool_event("system_controller", " · ".join(sys_parts) or "executed", status="ok")

    agent_reply = (args.get("agent_reply") or "").strip()
    return agent_reply if agent_reply else None


def _handle_quick_web_search(tool_args_str: str, raw_command: str) -> str:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse quick_web_search arguments: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry sir, search request parse nahi ho payi."

    query = (args.get("query") or "").strip()
    agent_reply = (args.get("agent_reply") or "One second, checking...").strip()

    if not query:
        logger.warning("⚠️ quick_web_search invoked with empty query")
        return "[sad] Sorry sir, search query empty tha."

    logger.info(f"🔍 Quick web search initiated | query='{query}'")
    terminal_ui.show_tool_event("quick_web_search", query, status="running")
    update_typing_status("typing", agent_reply)

    try:
        from tools.SearchTools.WebSearch import quick_snippet_search
        search_data = quick_snippet_search(query, max_results=2)
        logger.info(f"✅ Snippets fetched | chars={len(str(search_data))}")
        terminal_ui.show_tool_event("quick_web_search", query, status="ok")
    except Exception as e:
        logger.error(f"❌ Quick web search failed: {e}\n{traceback.format_exc()}")
        terminal_ui.show_tool_event("quick_web_search", query, status="error")
        return "[sad] Sorry sir, abhi real-time data check karne me dikkat aa rahi hai."

    try:
        final_completion = fast_client.chat.completions.create(
            model=FAST_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "You are Jarvis. Provide a clear, natural Hinglish/English response using Markdown based ONLY on the user's query and the provided search snippets. DO NOT leak any metadata, tags, or mention that you searched."
                },
                {
                    "role": "user",
                    "content": f"User Query: {raw_command}\n\nSearch Snippets to use:\n{search_data}"
                }
            ],
            temperature=0.2,
            stream=True
        )
    except Exception as e:
        logger.error(f"❌ Quick search final completion failed: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry sir, search result summarize nahi ho paya."

    final_answer = ""
    last_ui_update = time.time()
    for chunk in final_completion:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta.content:
            final_answer += delta.content
            now = time.time()
            if (now - last_ui_update) >= 0.08 or len(final_answer) < 15:
                update_typing_status("typing", final_answer)
                last_ui_update = now

    logger.info(f"✅ Quick web search completed | query='{query}' | answer_chars={len(final_answer)}")
    return final_answer.strip()


def _handle_escalate_to_agentic(tool_args_str: str, raw_command: str, memory_instance=None) -> Dict[str, any]:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse escalate_to_agentic arguments: {e}\n{traceback.format_exc()}")
        args = {}

    agent_reply = (args.get("agent_reply") or "").strip()
    reason = (args.get("reason") or "").strip()

    if not agent_reply:
        agent_reply = "Bhai, ye task thoda complex hai, main apne Agentic Brain ko handoff kar raha hoon..."

    logger.info(f"🔀 Escalation triggered | reason: {reason or 'unspecified'} | command: '{raw_command[:80]}'")
    terminal_ui.show_tool_event("escalate_to_agentic", reason or "handing off to Agentic Brain", status="escalate")

    update_typing_status("typing", agent_reply)
    time.sleep(0.4)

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
            silent=False,
        )
        if isinstance(agentic_result, dict):
            logger.info(f"✅ Escalation complete | agentic_response_chars={len(str(agentic_result.get('response', '')))}")
            return agentic_result
        logger.warning("⚠️ Agentic returned non-dict result during escalation. Falling back to error message.")
        err_msg = "Bhai, Agentic Brain se response nahi mila. Command dubara bol ya thodi der baad try karo."
        update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high")
    except Exception as e:
        logger.error(f"❌ Escalation to Agentic failed: {e}\n{traceback.format_exc()}")
        err_msg = "Bhai, Agentic Brain se connect nahi ho paya. Internet check karo ya thodi der baad try karo."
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

    if isinstance(ephemeral, dict) and ephemeral.pop("proactive_declined", False):
        decline_msg = "[calm] Theek hai bhai, jab sunna ho bata dena."
        launch_popup()
        update_typing_status("completed", decline_msg)
        terminal_ui.show_response(
            decline_msg,
            brain="FAST",
            elapsed_s=time.perf_counter() - start_ts,
        )
        send_telegram_update(final_response=decline_msg)
        clear_telegram_context()
        return make_result(decline_msg, priority="high")

    if not fast_client:
        logger.error("❌ Fast Brain client not initialized. Check FAST_BRAIN_API_KEY.")
        err_msg = "Bhai, FAST_BRAIN_API_KEY missing hai .env mein. ACTION_REQUIRED: Add FAST_BRAIN_API_KEY to .env file and restart Jarvis. Get a key from your provider dashboard."
        terminal_ui.show_notice("FastBrain", "FAST_BRAIN_API_KEY missing in .env", level="error")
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

        system_context = build_fast_brain_context(
            memory_instance, ephemeral, current_command=raw_command
        )
        if is_proactive_reveal:
            system_context = f"{system_context}\n\n{_build_proactive_reveal_block(reveal_items)}"

        tools = _build_fast_brain_tools()

        launch_popup()
        time.sleep(0.12)
        update_typing_status("typing", "...")

        active_domains = (
            ephemeral.get("active_domains")
            if isinstance(ephemeral, dict)
            else None
        )
        if isinstance(active_domains, list):
            filtered = [d for d in active_domains if d == "creator_identity"]
            active_domains = filtered if filtered else ["general_none"]
        dynamic_fast_prompt = build_fast_system_prompt(
            base_system_prompt=SYSTEM_PROMPT,
            domains=active_domains,
            raw_command=raw_command,
        )

        messages = [
            {"role": "system", "content": f"{dynamic_fast_prompt}\n\n{system_context}"},
            {"role": "user", "content": raw_command}
        ]

        logger.info(f"📤 Sending to Fast Brain | model={FAST_MODEL} | proactive_reveal={is_proactive_reveal}")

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
                temperature=0.2,
                tools=tools,
                tool_choice="auto",
                parallel_tool_calls=True,
                stream=True,
            )

        final_text, tool_calls_map = _stream_completion(completion)

        has_tool_calls = bool(tool_calls_map)
        logger.info(
            f"📥 Fast Brain stream complete | text_chars={len(final_text)} | tool_calls={len(tool_calls_map)}"
        )

        escalation_call = None
        for idx in sorted(tool_calls_map.keys()):
            tc = tool_calls_map[idx]
            if tc.get("name", "").strip() == "escalate_to_agentic":
                escalation_call = tc
                break

        if escalation_call is not None:
            logger.info("🔀 Escalation tool detected — bypassing normal Fast Brain flow and handing off to Agentic Brain.")
            escalate_args_str = (escalation_call.get("arguments") or "").strip()
            if not escalate_args_str:
                escalate_args_str = "{}"
            return _handle_escalate_to_agentic(escalate_args_str, raw_command, memory_instance)

        response_parts = []

        if has_tool_calls:
            for idx in sorted(tool_calls_map.keys()):
                tool_call = tool_calls_map[idx]
                tool_name = tool_call.get("name", "").strip()
                tool_args_str = (tool_call.get("arguments") or "").strip()

                if not tool_name:
                    logger.warning(f"⚠️ Empty tool name at index {idx}, skipping")
                    continue

                if not tool_args_str:
                    logger.warning(f"⚠️ Tool '{tool_name}' invoked with empty arguments, defaulting to {{}}")
                    tool_args_str = "{}"

                logger.info(f"🛠️ Executing tool call [{idx + 1}/{len(tool_calls_map)}]: {tool_name}")

                if tool_name == "system_controller":
                    agent_reply = _handle_system_controller(tool_args_str, result)
                    if result.get("system_action") == "screenshot":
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
                    search_response = _handle_quick_web_search(tool_args_str, raw_command)
                    if search_response:
                        response_parts.append(search_response)

                else:
                    logger.warning(f"⚠️ Unknown tool call from Fast Brain: {tool_name}")

        final_text_stripped = final_text.strip()

        if response_parts:
            result["response"] = "\n\n".join(response_parts)
        elif has_tool_calls:
            result["response"] = final_text_stripped or "Processing your request."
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
        )

        logger.info(
            f"✅ Fast Brain final response ready | chars={len(result['response'])} | "
            f"open={len(result['apps_to_open'])} close={len(result['apps_to_close'])} "
            f"urls={len(result['urls_to_open'])} sys='{result['system_action']}'"
        )

        update_typing_status("completed", result["response"])
        send_telegram_update(final_response=result["response"])
        clear_telegram_context()
        return result

    except Exception as e:
        logger.error(f"❌ Fast Brain fatal error: {e}\n{traceback.format_exc()}")
        err_msg = "Bhai, Fast Brain me kuch gadbad ho gayi. Please try again."
        terminal_ui.show_notice("FastBrain", str(e)[:140], level="error")
        update_typing_status("completed", err_msg)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return None