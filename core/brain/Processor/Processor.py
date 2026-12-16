import os
import re
import json
import time
from typing import Any, Dict, List, Optional
import requests
from dotenv import load_dotenv

from core.logger.logger import logger
from core.utils.utils import resolve_pronouns
from core.ui.terminalUi import terminal_ui
from core.brain.Processor.FastBrain import fetch_from_groq, make_result, clean_json_string
from core.brain.Processor.AgenticBrain import run_agentic_loop
from core.brain.prompts import (
    VALID_PROMPT_DOMAINS,
    infer_domains_from_command,
    normalize_domains,
    select_behavioral_domain,
)
from core.brain.config import (
    ROUTER_API_KEY,
    ROUTER_MODEL,
    ROUTER_ENDPOINT,
    FAST_BRAIN_API_KEY,
    FAST_BRAIN_MODEL,
    FAST_BRAIN_ENDPOINT,
)

load_dotenv()

VALID_DOMAINS = VALID_PROMPT_DOMAINS


class GenericSemanticRouter:
    def __init__(self):
        self.api_key = ROUTER_API_KEY
        self.base_url = ROUTER_ENDPOINT
        self.model = ROUTER_MODEL
        self.session = requests.Session()
        if self.api_key:
            self.session.headers.update({
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            })
        self.timeout = 5.0

    @staticmethod
    def _safe_parse_json(raw_text: str) -> Optional[dict]:
        if not raw_text:
            return None
        text = clean_json_string(raw_text)
        try:
            return json.loads(text)
        except Exception:
            pass
        try:
            from json_repair import repair_json
            repaired = repair_json(text, return_objects=False)
            if isinstance(repaired, str):
                return json.loads(repaired)
            if isinstance(repaired, dict):
                return repaired
        except Exception:
            pass
        try:
            depth = 0
            in_str = False
            esc = False
            for i, ch in enumerate(text):
                if esc:
                    esc = False
                    continue
                if ch == "\\":
                    esc = True
                    continue
                if ch == '"':
                    in_str = not in_str
                    continue
                if in_str:
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return json.loads(text[: i + 1])
            if depth > 0:
                text = text + ("}" * depth)
            return json.loads(text)
        except Exception:
            return None

    @staticmethod
    def _parse_router_payload(data: dict, command: str) -> Dict[str, Any]:
        route = "AGENTIC" if str(data.get("route", "FAST")).strip().upper() == "AGENTIC" else "FAST"
        eng_q = str(data.get("english_query") or command).strip()

        raw_domains: List[str] = []
        if isinstance(data.get("domains"), list):
            raw_domains.extend(str(x) for x in data["domains"] if x)
        if data.get("domain"):
            raw_domains.append(str(data["domain"]))

        active_domains = normalize_domains(raw_domains, command)
        behavioral_domain = select_behavioral_domain(active_domains)
        primary_domain = active_domains[0] if active_domains else "general_none"

        return {
            "route": route,
            "english_query": eng_q,
            "domain": behavioral_domain,
            "primary_domain": primary_domain,
            "domains": active_domains,
        }

    def analyze_route_full(self, command: str, history_context: str = "") -> Optional[Dict[str, Any]]:
        if not self.api_key:
            terminal_ui.show_verbose("Router", "ROUTER_API_KEY missing — using local regex router", level="warning")
            return None

        trimmed_history = history_context[-800:].strip() if history_context else "No recent history."

        system_prompt = (
            "You are an enterprise AI semantic router. Classify the CURRENT user command into strict JSON "
            "with three keys:\n"
            "1. 'route': Either 'FAST' or 'AGENTIC'.\n"
            "2. 'english_query': A concise 4-10 word pure English translation of the user's core intent (strip Hinglish/fillers).\n"
            "3. 'domains': An array of 1 or 2 matching domain modules from: "
            "['coding', 'ui_design', 'gui_automation', 'communication', 'scheduling', 'lifestyle', 'research_memory', 'system_mobile', 'creator_identity', 'general_none'].\n"
            "   - 'coding': Writing/debugging code, scripts, backend, APIs, Python, Rust, PHP, JS, C++, SQL.\n"
            "   - 'ui_design': Web pages, dashboards, HTML/CSS/Tailwind/React, frontend layouts.\n"
            "   - 'gui_automation': Visually operating desktop apps, browser UI, Windows Settings, installers, clicking buttons, typing in UI fields, downloading/installing via UI, or managing open windows.\n"
            "   - 'communication': Drafting/sending/reading emails, WhatsApp, or Telegram messages.\n"
            "   - 'scheduling': Study plans, timetables, routines, productivity schedules, or Google Calendar events.\n"
            "   - 'lifestyle': Workout, diet, health, or daily habit advice.\n"
            "   - 'research_memory': Recalling personal facts/memories, searching local vault notes, ArXiv papers, YouTube transcripts, or deep research.\n"
            "   - 'system_mobile': Terminal/CMD commands, pip/npm/git, Android phone/Termux control, PC-mobile file transfer, clipboard, or AI image generation.\n"
            "   - 'creator_identity': Questions about who created/built Jarvis, Kaif Ansari, or Mindly.\n"
            "   - 'general_none': Casual chat, greetings, weather, live scores, volume/brightness, or simple app launching.\n\n"
            "CRITICAL RULE: Evaluate ONLY the [USER COMMAND] for routing. Use [RECENT CONVERSATION HISTORY] purely for context. "
            "If the new command contains MULTIPLE intents requiring tools outside Fast Brain, ALWAYS route to 'AGENTIC' and include all relevant domains in 'domains'.\n\n"
            "### FAST BRAIN RULES (ROUTE TO 'FAST' ONLY IF STRICTLY THESE)\n"
            "- Casual conversation, greetings, jokes, time, date, creator questions ('tumhe kisne banaya?'), or personal chit-chat.\n"
            "- Simple hardware controls: volume up/down/mute, brightness, screen lock, sleep, or screenshots.\n"
            "- Simple app/web launching or closing: 'Open Chrome', 'Close Notepad', 'Launch YouTube'.\n"
            "- Direct media playback: 'Play [song/video] on YouTube'.\n"
            "- Simple real-time web lookups: weather forecasts, live scores, quick definitions, or breaking news.\n"
            "- Simple factual 'How-to' queries: 'How to boil an egg', 'How to tie a tie'.\n\n"
            "### AGENTIC BRAIN RULES (ROUTE TO 'AGENTIC' IF REQUIRED)\n"
            "- Technical/Complex 'How-to' queries: 'How does my database work', 'How to code this script'.\n"
            "- Mobile Device Control & File Transfers.\n"
            "- Email, WhatsApp, or Telegram messaging.\n"
            "- File system CRUD operations or code writing/debugging.\n"
            "- Terminal commands, pip/npm, or git.\n"
            "- Long-term memory retrieval: searching personal facts, notes, vault, or calendar.\n"
            "- Advanced research: webpage scraping, arxiv search, YouTube transcript analysis, or deep research.\n"
            "- GUI desktop/browser automation (clicking, typing, downloading/installing apps via UI, navigating Windows Settings or app menus), image generation/editing, or image/screen visual analysis.\n\n"
            "### FEW-SHOT EXAMPLES\n"
            "User: 'Hello Jarvis, tumhe kisne banaya hai?' -> {\"route\": \"FAST\", \"english_query\": \"who created jarvis\", \"domains\": [\"creator_identity\"]}\n"
            "User: 'Hi Jarvis, volume badha do' -> {\"route\": \"FAST\", \"english_query\": \"increase system volume\", \"domains\": [\"general_none\"]}\n"
            "User: 'Mera 7 din ka study plan banao' -> {\"route\": \"AGENTIC\", \"english_query\": \"create a 7 day study schedule plan\", \"domains\": [\"scheduling\"]}\n"
            "User: 'Jarvis, Kaif ko email bhej do ki main late aaunga' -> {\"route\": \"AGENTIC\", \"english_query\": \"send email to Kaif about being late\", \"domains\": [\"communication\"]}\n"
            "User: 'Mere liye ek portfolio dashboard banao' -> {\"route\": \"AGENTIC\", \"english_query\": \"build a portfolio web dashboard\", \"domains\": [\"ui_design\", \"coding\"]}\n"
            "User: 'Mere father ka naam kya hai?' -> {\"route\": \"AGENTIC\", \"english_query\": \"what is my father name\", \"domains\": [\"research_memory\"]}\n\n"
            "### AUTH-AWARE ROUTING\n"
            "If the user command requires a tool that depends on OAuth or API keys (email, calendar, telegram, whatsapp, Tavily-based search, image generation), STILL route to AGENTIC regardless of whether the service is currently connected. The Agentic Brain will surface any missing-auth message directly to the user."
        )

        try:
            from core.mcp.MCPManager import mcp_manager
            mcp_hint = mcp_manager.get_router_hint()
            if mcp_hint:
                system_prompt += f"\n\n### LIVE MCP SERVERS\n{mcp_hint}"
        except Exception:
            pass

        user_content = f"[RECENT CONVERSATION HISTORY]\n{trimmed_history}\n\n[USER COMMAND]\n\"{command}\""

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": "{\"route\": "}
            ],
            "temperature": 0.0,
            "max_tokens": 600
        }

        try:
            start_ts = time.perf_counter()
            response = self.session.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                timeout=self.timeout
            )
            latency_ms = (time.perf_counter() - start_ts) * 1000

            if response.status_code == 200:
                message_obj = response.json()["choices"][0]["message"]
                raw_json = message_obj.get("content") or ""
                if not raw_json.strip():
                    raw_json = message_obj.get("reasoning_content") or ""
                data = self._safe_parse_json(raw_json)
                if not data:
                    logger.warning(f"Router Tier1 JSON unparseable | raw_preview='{str(raw_json)[:150]}'")
                    raise ValueError("Tier1 router JSON parse failed")
                parsed = self._parse_router_payload(data, command)
                parsed["latency_ms"] = latency_ms
                parsed["source"] = "tier1"
                logger.info(
                    f"[ROUTER_TELEMETRY] source=tier1 | latency_ms={latency_ms:.1f} | "
                    f"route={parsed['route']} | domains={parsed['domains']} | "
                    f"behavioral={parsed['domain']} | eng='{parsed['english_query'][:60]}' | "
                    f"cmd='{command[:80]}'"
                )
                return parsed
            else:
                raise RuntimeError(f"HTTP {response.status_code}: {response.text[:100]}")

        except Exception as e:
            logger.warning(f"Router API failed ({e}). Attempting Fast Brain (Tier 2) fallback...")
            try:
                if FAST_BRAIN_API_KEY:
                    fallback_session = requests.Session()
                    fallback_session.headers.update({
                        "Authorization": f"Bearer {FAST_BRAIN_API_KEY}",
                        "Content-Type": "application/json"
                    })

                    fallback_payload = {
                        "model": FAST_BRAIN_MODEL,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content},
                            {"role": "assistant", "content": "{\"route\": "}
                        ],
                        "temperature": 0.0,
                        "max_tokens": 600
                    }

                    start_ts_fb = time.perf_counter()
                    response_fb = fallback_session.post(
                        f"{FAST_BRAIN_ENDPOINT}/chat/completions",
                        json=fallback_payload,
                        timeout=self.timeout
                    )
                    latency_ms_fb = (time.perf_counter() - start_ts_fb) * 1000

                    if response_fb.status_code == 200:
                        message_obj_fb = response_fb.json()["choices"][0]["message"]
                        raw_json_fb = message_obj_fb.get("content") or ""
                        if not raw_json_fb.strip():
                            raw_json_fb = message_obj_fb.get("reasoning_content") or ""
                        data_fb = self._safe_parse_json(raw_json_fb)
                        if not data_fb:
                            logger.warning(f"Router Tier2 JSON unparseable | raw_preview='{str(raw_json_fb)[:150]}'")
                            raise ValueError("Tier2 router JSON parse failed")
                        parsed_fb = self._parse_router_payload(data_fb, command)
                        parsed_fb["latency_ms"] = latency_ms_fb
                        parsed_fb["source"] = "tier2"
                        logger.info(
                            f"[ROUTER_TELEMETRY] source=tier2 | latency_ms={latency_ms_fb:.1f} | "
                            f"route={parsed_fb['route']} | domains={parsed_fb['domains']} | "
                            f"behavioral={parsed_fb['domain']} | eng='{parsed_fb['english_query'][:60]}' | "
                            f"cmd='{command[:80]}'"
                        )
                        return parsed_fb
                    else:
                        logger.warning(f"Tier 2 Router API non-200 status ({response_fb.status_code}): {response_fb.text[:100]}")
            except Exception as e2:
                logger.warning(f"Tier 2 Router API failed ({e2}). Switching to Local Regex Fallback (Tier 3).")

        return None

    def analyze_route(self, command: str, history_context: str = "") -> Optional[str]:
        res = self.analyze_route_full(command, history_context)
        return res["route"] if res else None


router_engine = GenericSemanticRouter()


def infer_local_domain(command: str) -> str:
    domains = infer_domains_from_command(command)
    return select_behavioral_domain(domains)


def get_local_fallback_route(command: str) -> str:
    cmd_lower = command.lower().strip()

    try:
        from core.mcp.MCPManager import mcp_manager
        if mcp_manager.matches_command(cmd_lower):
            return "AGENTIC"
    except Exception:
        pass

    sensitive_patterns = [
        r'\b(api\s*key|api_key|apikey)\b',
        r'\b(password|passwd|passcode)\b',
        r'\b(secret|token|credential|credentials)\b',
        r'\b(meri|mera|my)\s+(key|token|password|secret|credential)\b',
        r'\b(\.env|environment\s+variable)\b',
        r'\b(vault|keychain|keyring)\s+(se|mein|from|me)\b',
    ]

    for pattern in sensitive_patterns:
        if re.search(pattern, cmd_lower):
            return "AGENTIC"

    absolute_fast_patterns = [
        r'\b(volume|awaaz|sound|brightness|screenshot|lock|sleep|mute)\b',
        r'\b(open|kholo|close|band|start|launch)\b',
        r'\b(play|chalao|song|gana|music|youtube)\b',
        r'\b(weather|mausam|time|date|score|news|joke)\b',
        r'\b(hi|hello|hey|kaise ho|what is up|good morning|good evening)\b',
        r'\b(kisne banaya|who made you|who created you|tumhara creator)\b',
        r'^\s*(what is|kya hai|kya hota hai|who is|kaun hai)\s+\w+\s*$'
    ]

    agentic_strict_patterns = [
        r'\b(write|run|execute|create|make|generate|edit|banao|likho|chalao).{0,30}(python|rust|php|html|css|js|script|code|file|folder|dir|react|app|server|image|photo|picture|pic|wallpaper|logo|poster|art|illustration)\b',
        r'\b(image|photo|picture|pic|wallpaper|logo|poster|art|illustration).{0,30}(generate|create|make|edit|banao|bana do|bnado)\b',
        r'\b(send|write|bhejo|read|check|karo).{0,30}(email|mail|gmail|whatsapp|msg|message|telegram)\b',
        r'\b(analyze|analyse|read|describe|explain|dekho|dikhao).{0,30}(image|photo|picture|screenshot|screen)\b',
        r'\b(search|find|check|yaad|recall|batao|kahan).{0,30}(memory|history|vault|notes|kal|aaj)\b',
        r'\b(terminal|cmd|powershell|pip install|npm install|git clone|subprocess)\b',
        r'\b(arxiv|vault|deep research|scrape|webpage)\b',
        r'\b(calendar|reminder|event|schedule)\b',
        r'\b(read|send|check|search|find|ring|call|dial|set|open|record|dismiss|transfer|bhejo|lagao|dekho|batao).{0,30}(mobile|phone|smartphone|sms|otp|contact|contacts|call\s*log|missed\s*call|wallpaper|notification)\b',
        r'\b(mobile|phone).{0,30}(control|connect|sms|call|contact|contacts|notification|wallpaper|battery|location|ring|find|transfer|file|photo|screenshot)\b',
        r'\b(click|double\s*click|right\s*click|scroll|drag|gui|button|dropdown|checkbox|toggle|cursor|mouse|focus\s+window|switch\s+window|windows\s+settings|settings\s+mein|dark\s+mode|light\s+mode|installer|setup\s+wizard)\b',
        r'\b(download|install)\b',
        r'\b(how to).{0,30}(code|build|fix|error|debug|install)\b',
        r'\b(kaise).{0,30}(code|banayein|fix|error|install)\b'
    ]

    for pattern in agentic_strict_patterns:
        if re.search(pattern, cmd_lower):
            return "AGENTIC"

    if re.search(r'\b(then|phir|baad\s+mein|uske\s+baad)\b', cmd_lower):
        return "AGENTIC"

    for pattern in absolute_fast_patterns:
        if re.search(pattern, cmd_lower):
            return "FAST"

    action_words = re.findall(r'\b(and|aur)\b', cmd_lower)
    if len(action_words) > 0:
        return "AGENTIC"

    return "FAST"


_PROACTIVE_DECLINE_RE = re.compile(
    r"(?:^\s*na\s*[.!?]*$|"
    r"\b(?:nahi|nah|no|nope|rehne\s*de|rehne\s*do|rhne\s*de|chhod|chhodo|chod|chodo|"
    r"mat\s*batao|mat\s*bata|mat\s*sunao|mat\s*padho|baad\s*mein|baad\s*me|bad\s*me|"
    r"later|ignore|skip|cancel|not\s*now)\b)",
    re.IGNORECASE,
)

_PROACTIVE_REVEAL_RE = re.compile(
    r"\b(?:haa|ha|han|haan|yes|yup|yeah|sure|ok|okay|bilkul|zaroor|"
    r"theek\s*hai|thik\s*hai|batao|bata|bata\s*de|bata\s*do|btado|btao|"
    r"sunao|suna\s*do|suna\s*de|padho|padh\s*ke\s*sunao|padh\s*do|padh\s*de|"
    r"kya\s*hai|kya\s*aaya|kya\s*likha|dikhao|read|tell\s*me|show\s*me)\b",
    re.IGNORECASE,
)

_PROACTIVE_ACTION_OVERRIDE_RE = re.compile(
    r"\b(?:reply|bhej|bhejo|send|forward|delete|hata|calendar|schedule|remind|"
    r"khol|kholo|open|download|save|call)\b",
    re.IGNORECASE,
)

_DELAYED_REVEAL_REF_RE = re.compile(
    r"\b(?:message|msg|mail|email|gmail|whatsapp|telegram|alert|notification|"
    r"sms|otp|call|missed\s+call|phone|"
    r"wo\s+wala|woh\s+wala|abhi\s+wala|jo\s+aaya|jo\s+abhi)\b",
    re.IGNORECASE,
)

_DELAYED_REVEAL_EXCLUDE_RE = re.compile(
    r"\b(?:kal|parso|yesterday|last\s*week|is\s*hafte|saari|saare|"
    r"all\s*emails|all\s*messages|history|purana|purane|fetch|search|202\d)\b",
    re.IGNORECASE,
)


def _select_proactive_items(items: List[Dict[str, Any]], cmd_lower: str) -> List[Dict[str, Any]]:
    if not items or len(items) == 1:
        return list(items)

    matched = []
    for item in items:
        sender = str(item.get("sender") or "").lower().strip()
        source = str(item.get("source") or "").lower().strip()

        source_aliases = [source] if source else []
        if source == "gmail":
            source_aliases.extend(["email", "mail"])
        elif source == "whatsapp":
            source_aliases.append("wa")
        elif source == "telegram":
            source_aliases.append("tg")
        elif source == "phone sms":
            source_aliases.extend(["sms", "text", "phone", "otp"])
        elif source == "phone call":
            source_aliases.extend(["call", "missed", "phone"])
        elif source == "phone notification":
            source_aliases.extend(["notification", "notif", "phone", "alert", "otp"])

        sender_tokens = [tok for tok in re.findall(r"[a-z0-9]+", sender) if len(tok) >= 3]
        hit = any(re.search(rf"\b{re.escape(tok)}\b", cmd_lower) for tok in sender_tokens)
        if not hit:
            hit = any(re.search(rf"\b{re.escape(alias)}\b", cmd_lower) for alias in source_aliases if alias)
        if hit:
            matched.append(item)

    if matched and len(matched) < len(items):
        return matched
    return list(items)


def _match_delayed_proactive_reveal(items: List[Dict[str, Any]], cmd_lower: str) -> Optional[List[Dict[str, Any]]]:
    if not items:
        return None
    if _PROACTIVE_DECLINE_RE.search(cmd_lower) or _PROACTIVE_ACTION_OVERRIDE_RE.search(cmd_lower):
        return None
    if _DELAYED_REVEAL_EXCLUDE_RE.search(cmd_lower):
        return None
    if not _PROACTIVE_REVEAL_RE.search(cmd_lower):
        return None

    has_ref = bool(_DELAYED_REVEAL_REF_RE.search(cmd_lower))
    if not has_ref:
        for item in items:
            sender = str(item.get("sender") or "").lower().strip()
            for tok in re.findall(r"[a-z0-9]+", sender):
                if len(tok) >= 3 and re.search(rf"\b{re.escape(tok)}\b", cmd_lower):
                    has_ref = True
                    break
            if has_ref:
                break

    if not has_ref:
        return None
    return _select_proactive_items(items, cmd_lower)


def get_route_decision(command: str, memory_instance=None) -> str:
    cmd_lower = command.lower().strip()

    if memory_instance and hasattr(memory_instance, "ephemeral"):
        if memory_instance.ephemeral.get("waiting_for_confirmation"):
            confirm_mode = memory_instance.ephemeral.get("confirmation_mode", "")

            if confirm_mode == "proactive_inbox":
                pending_items = (
                    memory_instance.get_pending_proactive_items(include_revealed=False)
                    if hasattr(memory_instance, "get_pending_proactive_items")
                    else []
                )

                if _PROACTIVE_DECLINE_RE.search(cmd_lower):
                    if hasattr(memory_instance, "dismiss_proactive_confirmation"):
                        memory_instance.dismiss_proactive_confirmation()
                    else:
                        memory_instance.ephemeral["waiting_for_confirmation"] = False
                    memory_instance.ephemeral["proactive_declined"] = True
                    logger.info("Proactive Teaser declined by user -> Instant FAST acknowledgment")
                    terminal_ui.show_route("FAST", domains=["proactive_decline"], source="confirm")
                    return "FAST"

                if pending_items and _PROACTIVE_ACTION_OVERRIDE_RE.search(cmd_lower):
                    selected = _select_proactive_items(pending_items, cmd_lower)
                    if hasattr(memory_instance, "mark_proactive_items_revealed"):
                        memory_instance.mark_proactive_items_revealed([it.get("id") for it in selected if it.get("id")])
                    elif hasattr(memory_instance, "dismiss_proactive_confirmation"):
                        memory_instance.dismiss_proactive_confirmation()
                    has_phone_item = any(
                        str(it.get("source") or "").lower().startswith("phone")
                        for it in selected
                        if isinstance(it, dict)
                    )
                    override_domains = ["communication", "system_mobile"] if has_phone_item else ["communication"]
                    memory_instance.ephemeral["proactive_action_items"] = selected
                    memory_instance.ephemeral["current_english_query"] = command
                    memory_instance.ephemeral["current_domain"] = "communication"
                    memory_instance.ephemeral["active_domains"] = override_domains
                    logger.info("Proactive Action Override detected -> Routing directly to AGENTIC")
                    terminal_ui.show_route("AGENTIC", domains=override_domains, source="proactive_action")
                    return "AGENTIC"

                if pending_items and _PROACTIVE_REVEAL_RE.search(cmd_lower):
                    selected = _select_proactive_items(pending_items, cmd_lower)
                    memory_instance.ephemeral["proactive_reveal_items"] = selected
                    memory_instance.ephemeral["current_english_query"] = command
                    memory_instance.ephemeral["current_domain"] = "general_none"
                    memory_instance.ephemeral["active_domains"] = ["general_none"]
                    logger.info(f"Proactive Reveal confirmed ({len(selected)} item(s)) -> Routing directly to FAST")
                    terminal_ui.show_route("FAST", domains=["proactive_reveal"], source="confirm")
                    return "FAST"

                if hasattr(memory_instance, "dismiss_proactive_confirmation"):
                    memory_instance.dismiss_proactive_confirmation()
                else:
                    memory_instance.ephemeral["waiting_for_confirmation"] = False
            else:
                confirm_pattern = r'\b(haa|ha|han|yes|yup|yeah|sure|ok|okay|bilkul|zaroor|theek hai|thik hai|do it|kar do|kardo|krdo|kar de|krde|bhej do|update kar do)\b'
                if re.search(confirm_pattern, cmd_lower):
                    memory_instance.ephemeral["waiting_for_confirmation"] = False
                    memory_instance.ephemeral["proactive_confirmed"] = True
                    memory_instance.ephemeral["current_english_query"] = command
                    memory_instance.ephemeral["current_domain"] = "general_none"
                    memory_instance.ephemeral["active_domains"] = normalize_domains(None, command)
                    logger.info("Proactive Confirmation detected -> Routing directly to AGENTIC")
                    terminal_ui.show_route("AGENTIC", domains=["proactive"], source="confirm")
                    return "AGENTIC"
                else:
                    if hasattr(memory_instance, "clear_pending_confirmation"):
                        memory_instance.clear_pending_confirmation()
                    else:
                        memory_instance.ephemeral["waiting_for_confirmation"] = False
                        memory_instance.ephemeral.pop("pending_task_data", None)

        elif hasattr(memory_instance, "get_pending_proactive_items"):
            unrevealed = memory_instance.get_pending_proactive_items(include_revealed=False)
            delayed_selected = _match_delayed_proactive_reveal(unrevealed, cmd_lower)
            if delayed_selected:
                memory_instance.ephemeral["proactive_reveal_items"] = delayed_selected
                memory_instance.ephemeral["current_english_query"] = command
                memory_instance.ephemeral["current_domain"] = "general_none"
                memory_instance.ephemeral["active_domains"] = ["general_none"]
                logger.info(f"Delayed Proactive Reveal matched ({len(delayed_selected)} item(s)) -> Routing directly to FAST")
                terminal_ui.show_route("FAST", domains=["proactive_reveal"], source="proactive_inbox")
                return "FAST"

    history_context = ""
    if memory_instance and hasattr(memory_instance, "get_fast_history_context"):
        try:
            history_context = memory_instance.get_fast_history_context()
        except Exception:
            history_context = ""

    cloud_result = router_engine.analyze_route_full(command, history_context)
    if cloud_result:
        if memory_instance and hasattr(memory_instance, "ephemeral"):
            memory_instance.ephemeral["current_english_query"] = cloud_result.get("english_query", command)
            memory_instance.ephemeral["current_domain"] = cloud_result.get("domain", "general_none")
            memory_instance.ephemeral["active_domains"] = cloud_result.get("domains", ["general_none"])
        terminal_ui.show_route(
            cloud_result["route"],
            domains=cloud_result.get("domains"),
            latency_ms=cloud_result.get("latency_ms"),
            source=cloud_result.get("source", ""),
        )
        return cloud_result["route"]

    logger.info("Using Local Rule-Based Fallback Router...")
    fallback_route = get_local_fallback_route(command)
    logger.info(
        f"[ROUTER_TELEMETRY] source=regex | route={fallback_route} | "
        f"cmd='{command[:80]}'"
    )
    local_domains = normalize_domains(None, command)
    if memory_instance and hasattr(memory_instance, "ephemeral"):
        memory_instance.ephemeral["current_english_query"] = command
        memory_instance.ephemeral["current_domain"] = select_behavioral_domain(local_domains)
        memory_instance.ephemeral["active_domains"] = local_domains
    terminal_ui.show_route(fallback_route, domains=local_domains, source="regex")
    return fallback_route


def fetch_hybrid_response(raw_command: str, memory_instance=None) -> Optional[Dict[str, any]]:
    try:
        decision = get_route_decision(raw_command, memory_instance)

        if decision == "AGENTIC":
            logger.info("Smart Router: AGENTIC (Deep Tasks, Memory, Comms & Visual Analysis)")
            context_blocks = []

            is_silent = False
            if memory_instance:
                if hasattr(memory_instance, "consume_silent_flag"):
                    is_silent = memory_instance.consume_silent_flag()
                elif hasattr(memory_instance, "ephemeral"):
                    is_silent = bool(memory_instance.ephemeral.pop("force_silent_agentic", False))

                if hasattr(memory_instance, "get_and_clear_feedback"):
                    memory_instance.get_and_clear_feedback()


                if hasattr(memory_instance, "ephemeral") and memory_instance.ephemeral.get("proactive_confirmed"):
                    pending_data = (
                        memory_instance.consume_pending_confirmation()
                        if hasattr(memory_instance, "consume_pending_confirmation")
                        else memory_instance.ephemeral.pop("pending_task_data", None)
                    )
                    memory_instance.ephemeral.pop("proactive_confirmed", None)
                    if isinstance(pending_data, dict):
                        proactive_block = (
                            "[CONFIRMED PROACTIVE TASK DETAILS]\n"
                            f"Original Proactive Instruction: {pending_data.get('agent_command', '')}\n"
                            f"Event Trigger Data:\n{pending_data.get('batched_data', '')}\n"
                            f"Question Asked to User: {pending_data.get('proactive_question', '')}\n"
                            "User has just confirmed this action. Execute the required tool now."
                        )
                        context_blocks.append(proactive_block)

                if hasattr(memory_instance, "ephemeral") and memory_instance.ephemeral.get("proactive_action_items"):
                    action_items = memory_instance.ephemeral.pop("proactive_action_items", None)
                    if isinstance(action_items, list) and action_items:
                        formatted_items = []
                        for idx, it in enumerate(action_items, 1):
                            att_line = f"\nAttachments: {', '.join(it.get('attachments', []))}" if it.get("attachments") else ""
                            subj_line = f"\nSubject: {it.get('subject')}" if it.get("subject") else ""
                            formatted_items.append(
                                f"Item {idx} | Source: {it.get('source', 'Message')} | Time: {it.get('received_at', '')}\n"
                                f"Sender: {it.get('sender', 'Unknown')} | Contact: {it.get('sender_contact', '')}"
                                f"{subj_line}\n"
                                f"Body: {str(it.get('body', ''))[:3000]}{att_line}"
                            )
                        context_blocks.append(
                            "[RECENT PROACTIVE MESSAGE CONTEXT]\n"
                            + "\n---\n".join(formatted_items)
                        )

            final_context = "\n".join(context_blocks)

            return run_agentic_loop(raw_command, final_context, memory_instance, silent=is_silent)
        else:
            logger.info("Smart Router: FAST (Direct Apps / Stateless Chat / Hardware)")

            if memory_instance and hasattr(memory_instance, 'get_and_clear_feedback'):
                cleared_feedback = memory_instance.get_and_clear_feedback()
                if cleared_feedback:
                    logger.info(f"Flushed pending live feedback: {cleared_feedback}")

            ephemeral = memory_instance.ephemeral if memory_instance and hasattr(memory_instance, "ephemeral") else None
            return fetch_from_groq(raw_command, memory_instance, ephemeral)

    except Exception as e:
        logger.error(f"Smart Router Error: {e}. Defaulting to Fast Brain.")

        if memory_instance and hasattr(memory_instance, 'get_and_clear_feedback'):
            memory_instance.get_and_clear_feedback()

        ephemeral = memory_instance.ephemeral if memory_instance and hasattr(memory_instance, "ephemeral") else None
        return fetch_from_groq(raw_command, memory_instance, ephemeral)


def process_command(raw_command: str, memory_instance=None) -> Dict[str, any]:
    resolved_command = resolve_pronouns(raw_command)
    result = fetch_hybrid_response(resolved_command, memory_instance)

    if not result:
        return make_result("Connection failed. Please check your internet connection.", priority="low")

    return result