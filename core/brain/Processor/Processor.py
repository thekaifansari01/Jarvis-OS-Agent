import os
import re
import json
import time
import tempfile
import threading
from typing import Any, Dict, List, Optional
import requests
from requests.adapters import HTTPAdapter
from dotenv import load_dotenv

from core.logger.logger import logger
from core.utils.utils import resolve_pronouns
from core.ui.terminalUi import terminal_ui
from core.ui.typing_status import update_typing_status, is_popup_running, launch_popup
from core.ui.agent_status import update_fast_status
from core.ui.telegram_status import send_telegram_update, clear_telegram_context
from core.brain.Processor.FastBrain import (
    fetch_from_groq,
    make_result,
    clean_json_string,
    is_live_vision_active,
    set_live_vision_mode,
    is_live_vision_query,
)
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
    FAST_GUI_ENABLED,
    FAST_LOCAL_REFLEX_ENABLED,
)

load_dotenv()

VALID_DOMAINS = VALID_PROMPT_DOMAINS
VALID_INTENT_TYPES = {"action", "query", "statement", "mixed"}

_INTENT_EXPLICIT_REMEMBER_RE = re.compile(
    r"\b(ya+d\s*rakhna|remember\s*that|don'?t\s*forget|bhoolna\s*mat|note\s+kar\s*(?:lo|le|lena))\b",
    re.IGNORECASE,
)

_INTENT_QUESTION_RE = re.compile(
    r"\?\s*$|^\s*(?:kya|kab|kaise|kahan|kaun|kisne|kisko|kitna|kitne|kyu|kyun|"
    r"what|who|when|where|why|how|which|can\s+you|could\s+you|will\s+you|do\s+you|is\s+there|tell\s+me)\b|"
    r"\b(?:kya\s+(?:kya\s+)?(?:hai|hain|tha|thi|ya+d|pata|naam|nam|number|email|mail|preferences?|habits?|patterns?)|"
    r"kaun\s+hai|kahan\s+hai|kab\s+hai|kaisa\s+hai|kaisi\s+hai|(?:ye|yeh|wo|woh|mujhe)\s+bata(?:o|en|\s*do)?(?:\s+ki)?)\b",
    re.IGNORECASE,
)

_INTENT_ACTION_VERB_RE = re.compile(
    r"\b(open|close|launch|start|play|chalao|bajao|kholo|khol|band\s*kar|send|bhejo|bhej|"
    r"create|make|build|generate|write|likho|banao|bnao|bana|edit|fix|debug|run|execute|"
    r"install|download|delete|remove|click|type|scroll|press|hotkey|draw|circle|highlight|"
    r"screenshot|volume|brightness|lock|sleep|mute|unmute|search|fetch|scrape|summarize|"
    r"transfer|call|dial|ring|set\s+wallpaper|schedule|remind)\b",
    re.IGNORECASE,
)

_INTENT_STATEMENT_CUE_RE = re.compile(
    r"\b(hamesha|always|never|kabhi\s*mat|kabhi\s*nahi|from\s*now\s*on|aage\s*se|ab\s+se|"
    r"pasand|prefer|prefers|like\s+to|love\s+to|hate|dislike|avoid|aadat|routine|habit|"
    r"favorite|favourite|comments?\s+mat|no\s+comments?|without\s+comments?|bina\s+comments?|"
    r"(?:mera|meri|mere|my)\s+(?:naam|nam|email|mail|number|phone|city|college|school|degree|laptop|dost|bhai|behen|father|papa|mother|mummy|favorite|favourite)|"
    r"correction|actually|nahi\s+(?:bhai|bhaee|bro|sir)?\s*(?:ye|yeh)\s+hai)\b|"
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)


def _infer_local_intent_type(command: str, route: str = "FAST", domains: Optional[List[str]] = None) -> str:
    clean = (command or "").strip()
    if not clean:
        return "query"
    has_action = bool(_INTENT_ACTION_VERB_RE.search(clean))
    has_statement = bool(_INTENT_STATEMENT_CUE_RE.search(clean))
    if _INTENT_EXPLICIT_REMEMBER_RE.search(clean):
        return "mixed" if has_action else "statement"
    if _INTENT_QUESTION_RE.search(clean):
        if has_action:
            return "action"
        return "query"
    if has_action and has_statement:
        return "mixed"
    if has_statement:
        return "statement"
    if has_action:
        return "action"
    return "query" if route == "FAST" else "action"


class GenericSemanticRouter:
    def __init__(self):
        self.api_key = ROUTER_API_KEY
        self.base_url = ROUTER_ENDPOINT
        self.model = ROUTER_MODEL
        self._tier1_lock = threading.Lock()
        self._tier1_cooldown_until = 0.0

        self.session = requests.Session()
        adapter1 = HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
        self.session.mount("https://", adapter1)
        self.session.mount("http://", adapter1)
        if self.api_key:
            self.session.headers.update({
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            })

        self.fallback_session = requests.Session()
        adapter2 = HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
        self.fallback_session.mount("https://", adapter2)
        self.fallback_session.mount("http://", adapter2)
        if FAST_BRAIN_API_KEY:
            self.fallback_session.headers.update({
                "Authorization": f"Bearer {FAST_BRAIN_API_KEY}",
                "Content-Type": "application/json",
            })

        self.timeout = (2.0, 3.5)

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

        raw_intent = str(data.get("intent_type") or "").strip().lower()
        intent_type = (
            raw_intent
            if raw_intent in VALID_INTENT_TYPES
            else _infer_local_intent_type(command, route, active_domains)
        )

        return {
            "route": route,
            "intent_type": intent_type,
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
            "with four keys:\n"
            "1. 'route': Either 'FAST' or 'AGENTIC'.\n"
            "2. 'intent_type': Exactly one of 'action', 'query', 'statement', or 'mixed'.\n"
            "   - 'statement': User is sharing a personal fact, contact info, correction, or preference without asking for an immediate tool action (e.g. 'mera naam X hai', 'ab se mujhe light mode pasand hai', 'mera editor VS Code hai'). ALWAYS route pure statements to 'FAST', use ['general_none'] unless creator_identity applies, and NEVER paraphrase a preference statement into an action command like 'switch to light mode'.\n"
            "   - 'query': User is asking a question or recalling information.\n"
            "   - 'action': User wants a tool/task executed with no personal fact or preference stated.\n"
            "   - 'mixed': User requests an action AND also states a durable fact or preference in the same message.\n"
            "3. 'english_query': A concise 4-10 word pure English translation of the user's core intent (strip Hinglish/fillers).\n"
            "4. 'domains': An array of 1 or 2 matching domain modules from: "
            "['coding', 'ui_design', 'gui_automation', 'screen_canvas', 'communication', 'scheduling', 'lifestyle', 'research_memory', 'system_mobile', 'creator_identity', 'general_none'].\n"
            "   - 'coding': Writing/debugging code, scripts, backend, APIs, Python, Rust, PHP, JS, C++, SQL.\n"
            "   - 'ui_design': Web pages, dashboards, HTML/CSS/Tailwind/React, frontend layouts.\n"
            "   - 'gui_automation': Visually operating desktop apps, browser UI, Windows Settings, installers, clicking buttons, typing in UI fields, downloading/installing via UI, or managing open windows.\n"
            "   - 'screen_canvas': Drawing flowcharts/architecture diagrams, custom SVG art/graphs, floating code/diff cards, live widgets (scoreboard, checklist, timer, progress, metric, sparkline), multi-step visual tutorials, or restyling/updating canvas items.\n"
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
            "- Simple factual 'How-to' queries: 'How to boil an egg', 'How to tie a tie'.\n"
            "- Quick 1-6 step active-screen GUI actions: clicking a visible button/link, typing into a search/input box, scrolling, pressing shortcuts/tabs, toggling a UI switch, or switching/focusing an open window.\n"
            "- Quick 1-shot on-screen pointing/annotations (screen_draw): circling or highlighting a button/error, pointing with an arrow/laser/ripple, spotlighting a target, or clearing screen drawings.\n"
            "- Live active-screen visual Q&A: reading or explaining errors, code, charts, UI, or pages currently visible on screen (without editing files or running terminal commands).\n\n"
            "### AGENTIC BRAIN RULES (ROUTE TO 'AGENTIC' IF REQUIRED)\n"
            "- Technical/Complex 'How-to' queries: 'How does my database work', 'How to code this script'.\n"
            "- Mobile Device Control & File Transfers.\n"
            "- Email, WhatsApp, or Telegram messaging.\n"
            "- File system CRUD operations or code writing/debugging.\n"
            "- Terminal commands, pip/npm, or git.\n"
            "- Long-term memory retrieval: searching personal facts, notes, vault, or calendar.\n"
            "- Advanced research: webpage scraping, arxiv search, YouTube transcript analysis, or deep research.\n"
            "- Complex GUI workflows (downloading/installing apps, setup wizards, long multi-page forms, multi-app pipelines), image generation/editing, or inspecting saved local image files.\n"
            "- Rich on-screen visual studio (screen_canvas): drawing flowcharts/architecture diagrams, custom SVG art/graphs, floating code/diff cards, live widgets (scoreboard, checklist, timer, progress, metric, sparkline), multi-step visual tutorials, or restyling/updating existing canvas items.\n\n"
            "### FEW-SHOT EXAMPLES\n"
            "User: 'Hello Jarvis, tumhe kisne banaya hai?' -> {\"route\": \"FAST\", \"intent_type\": \"query\", \"english_query\": \"who created jarvis\", \"domains\": [\"creator_identity\"]}\n"
            "User: 'Ab se mujhe light mode pasand hai' -> {\"route\": \"FAST\", \"intent_type\": \"statement\", \"english_query\": \"user prefers light mode from now on\", \"domains\": [\"general_none\"]}\n"
            "User: 'Screen pe ye kya error aa raha hai samjhao' -> {\"route\": \"FAST\", \"intent_type\": \"query\", \"english_query\": \"explain the error currently visible on screen\", \"domains\": [\"general_none\"]}\n"
            "User: 'Hi Jarvis, volume badha do' -> {\"route\": \"FAST\", \"intent_type\": \"action\", \"english_query\": \"increase system volume\", \"domains\": [\"general_none\"]}\n"
            "User: 'Mera 7 din ka study plan banao' -> {\"route\": \"AGENTIC\", \"intent_type\": \"action\", \"english_query\": \"create a 7 day study schedule plan\", \"domains\": [\"scheduling\"]}\n"
            "User: 'Jarvis, Kaif ko email bhej do ki main late aaunga' -> {\"route\": \"AGENTIC\", \"intent_type\": \"action\", \"english_query\": \"send email to Kaif about being late\", \"domains\": [\"communication\"]}\n"
            "User: 'Mere liye ek portfolio dashboard banao, mujhe dark mode pasand hai' -> {\"route\": \"AGENTIC\", \"intent_type\": \"mixed\", \"english_query\": \"build a dark mode portfolio web dashboard\", \"domains\": [\"ui_design\", \"coding\"]}\n"
            "User: 'Meri screen par quantum computer ka architecture diagram banao' -> {\"route\": \"AGENTIC\", \"intent_type\": \"action\", \"english_query\": \"draw quantum computer architecture diagram on screen\", \"domains\": [\"screen_canvas\"]}\n"
            "User: 'Mere father ka naam kya hai?' -> {\"route\": \"AGENTIC\", \"intent_type\": \"query\", \"english_query\": \"what is my father name\", \"domains\": [\"research_memory\"]}\n\n"
            "### EXPLICIT AGENTIC & AUTH-AWARE ROUTING\n"
            "If the user explicitly addresses 'agentic' or asks the agent to draw a diagram/architecture/widget or run a deep task, ALWAYS route to AGENTIC.\n"
            "If the user command requires a tool that depends on OAuth or API keys (email, calendar, telegram, whatsapp, Tavily-based search, image generation), STILL route to AGENTIC regardless of whether the service is currently connected. The Agentic Brain will surface any missing-auth message directly to the user.\n"
            "Return ONLY a raw single-line JSON object with keys 'route', 'intent_type', 'english_query', and 'domains'. No markdown fences, no commentary."
        )

        try:
            from core.mcp.MCPManager import mcp_manager
            mcp_hint = mcp_manager.get_router_hint()
            if mcp_hint:
                system_prompt += f"\n\n### LIVE MCP SERVERS\n{mcp_hint}"
        except Exception:
            pass

        canvas_summary = _get_active_canvas_router_hint()
        canvas_part = f"\n\n[ACTIVE_SCREEN_CANVAS]\n{canvas_summary}" if canvas_summary else ""
        user_content = f"[RECENT CONVERSATION HISTORY]\n{trimmed_history}{canvas_part}\n\n[USER COMMAND]\n\"{command}\""

        def _post_router_call(session_obj, endpoint_url, model_name):
            req_body = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.0,
                "max_tokens": 512,
            }
            model_l = str(model_name or "").lower()
            ep_l = str(endpoint_url or "").lower()
            used_extra = False
            if any(tag in model_l for tag in ("deepseek", "qwen3", "qwen-3", "qwen4", "qwen-4", "gemma-4", "gemma4")):
                req_body["chat_template_kwargs"] = {"enable_thinking": False}
                used_extra = True
            elif "api.groq.com" in ep_l and "qwen" in model_l:
                req_body["reasoning_effort"] = "none"
                used_extra = True
            resp = session_obj.post(
                f"{str(endpoint_url).rstrip('/')}/chat/completions",
                json=req_body,
                timeout=self.timeout,
            )
            if resp.status_code == 400 and used_extra:
                req_body.pop("chat_template_kwargs", None)
                req_body.pop("reasoning_effort", None)
                resp = session_obj.post(
                    f"{str(endpoint_url).rstrip('/')}/chat/completions",
                    json=req_body,
                    timeout=self.timeout,
                )
            return resp

        with self._tier1_lock:
            tier1_cooling = time.monotonic() < self._tier1_cooldown_until

        if not tier1_cooling:
            try:
                start_ts = time.perf_counter()
                response = _post_router_call(self.session, self.base_url, self.model)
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
                        f"route={parsed['route']} | intent={parsed['intent_type']} | domains={parsed['domains']} | "
                        f"behavioral={parsed['domain']} | eng='{parsed['english_query'][:60]}' | "
                        f"cmd='{command[:80]}'"
                    )
                    return parsed
                else:
                    if response.status_code in (401, 402, 403):
                        with self._tier1_lock:
                            self._tier1_cooldown_until = time.monotonic() + 300.0
                    elif response.status_code in (429, 500, 502, 503, 504):
                        with self._tier1_lock:
                            self._tier1_cooldown_until = time.monotonic() + 45.0
                    raise RuntimeError(f"HTTP {response.status_code}: {response.text[:100]}")

            except Exception as e:
                if isinstance(e, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
                    with self._tier1_lock:
                        self._tier1_cooldown_until = max(self._tier1_cooldown_until, time.monotonic() + 45.0)
                logger.warning(f"Router API failed ({e}). Attempting Fast Brain (Tier 2) fallback...")
        else:
            logger.info("Skipping Tier 1 Router (cooldown active) -> Fast Brain (Tier 2) fallback.")

        try:
            from core.brain.Processor.FastBrain import is_provider_in_cooldown, mark_provider_cooldown
            if FAST_BRAIN_API_KEY and is_provider_in_cooldown(FAST_BRAIN_ENDPOINT, FAST_BRAIN_MODEL):
                logger.info("Skipping Tier 2 Router (Fast Brain provider in cooldown) -> Local Regex Fallback.")
            elif FAST_BRAIN_API_KEY:
                start_ts_fb = time.perf_counter()
                response_fb = _post_router_call(self.fallback_session, FAST_BRAIN_ENDPOINT, FAST_BRAIN_MODEL)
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
                        f"route={parsed_fb['route']} | intent={parsed_fb['intent_type']} | domains={parsed_fb['domains']} | "
                        f"behavioral={parsed_fb['domain']} | eng='{parsed_fb['english_query'][:60]}' | "
                        f"cmd='{command[:80]}'"
                    )
                    return parsed_fb
                else:
                    if response_fb.status_code == 402 or "daily token limit" in (response_fb.text or "").lower():
                        mark_provider_cooldown(FAST_BRAIN_ENDPOINT, FAST_BRAIN_MODEL, 600.0)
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


_REFLEX_MULTI_INTENT_RE = re.compile(
    r"\b(and|aur|then|phir|fir|baad\s+mein|uske\s+baad|bhi|also)\b|[,;&]",
    re.IGNORECASE,
)

_REFLEX_PREFIX_RE = re.compile(
    r"^\s*(?:(?:jarvis|bhai|bro|sir|boss|hey|please|plz|zara|ek\s+kaam\s+k(?:a)?r(?:o|na)?)\b[\s,!.:-]*)+",
    re.IGNORECASE,
)

_REFLEX_EXCLUDE_SCREENSHOT_RE = re.compile(
    r"\b(analyze|analyse|read|describe|explain|dekho|dikhao|send|bhejo|bhej|whatsapp|telegram|email|mail|edit|mobile|phone)\b",
    re.IGNORECASE,
)

_REFLEX_APP_COMPLEX_RE = re.compile(
    r"\b(then|phir|fir|baad\s+mein|uske\s+baad|type|likho|click|search|play|scroll|"
    r"youtube|google|github|gmail|instagram|facebook|twitter|reddit|amazon|flipkart|netflix|"
    r"weather|email|mail|whatsapp|telegram|file|folder|code|script|url|http|www\.|"
    r"about|dark\s+mode|light\s+mode|volume|brightness|screenshot)\b|\.[a-z]{2,4}\b",
    re.IGNORECASE,
)

_REFLEX_APP_BLOCKLIST = {
    "tab", "new tab", "last tab", "this tab", "current tab", "window", "this window",
    "menu", "link", "button", "video", "page", "file", "folder", "dialog", "popup",
    "screen", "pc", "laptop", "system", "computer", "volume", "sound", "brightness",
    "it", "this", "that", "ye", "wo", "app", "apps", "all", "sab", "everything",
}

_REFLEX_APP_FILLER_RE = re.compile(
    r"^(?:the|my|mera|meri|mere|app|apps|application|ko)\s+|\s+(?:app|apps|dono|both|ko|please|pls|plz)$",
    re.IGNORECASE,
)

_TIER1_SENSITIVE_PATTERNS = [
    r'\b(api\s*key|api_key|apikey)\b',
    r'\b(password|passwd|passcode)\b',
    r'\b(secret|token|credential|credentials)\b',
    r'\b(meri|mera|my)\s+(key|token|password|secret|credential)\b',
    r'\b(\.env|environment\s+variable)\b',
    r'\b(vault|keychain|keyring)\s+(se|mein|from|me)\b',
]

_TIER1_AGENTIC_PATTERNS = [
    r'\b(write|run|execute|create|make|generate|edit|banao|likho|chalao|build|fix|debug).{0,35}(python|rust|php|html|css|js|javascript|typescript|script|code|file|folder|dir|react|app|server|api|backend|dashboard|website|image|photo|picture|pic|wallpaper|logo|poster|art|illustration)\b',
    r'\b(python|rust|php|html|css|js|javascript|typescript|script|code|file|folder|dir|react|server|api|backend|dashboard|website).{0,35}(write|run|execute|create|make|generate|edit|banao|likho|chalao|build|fix|debug|modify|refactor)\b',
    r'\b(image|photo|picture|pic|wallpaper|logo|poster|art|illustration).{0,30}(generate|create|make|edit|banao|bana\s*do|bnado)\b',
    r'\b(send|write|bhejo|bhej|read|check|fetch|draft|reply).{0,30}(email|mail|gmail|whatsapp|msg|message|telegram|inbox|chat)\b',
    r'\b(email|mail|gmail|whatsapp|telegram).{0,30}(bhejo|bhej|send|check|padho|read|fetch|dikhao|history)\b',
    r'\b(analyze|analyse|read|describe|explain|dekho|dikhao|batao).{0,30}(?:this\s+|saved\s+|last\s+)?(image|photo|picture|pic)\b',
    r'\b(image|photo|picture|pic).{0,30}(analyze|analyse|read|describe|explain|dekho|dikhao|batao)\b',
    r'\b(search|find|check|yaad|recall|batao|kahan).{0,30}(memory|history|vault|notes|kal|parso|pichle|last\s+week|preferences?|habits?|patterns?|aadat)\b',
    r'\b(mere|mera|meri|my)\s+(father|papa|mother|mummy|brother|bhai|sister|behen|friend|dost|college|school|degree|course|number|phone|email|birthday|dob|city|address|laptop|project|profile|preferences?|habits?|aadat|coding\s+style|ba?are\s+mein)\b',
    r'\b(terminal|cmd|powershell|pip\s+install|npm\s+install|git\s+(?:clone|pull|push|commit|status)|subprocess)\b',
    r'\b(arxiv|vault|deep\s+research|scrape|webpage|youtube\s+transcript|summarize\s+(?:this\s+)?(?:video|link|url|article))\b',
    r'\b(calendar|reminder|event|schedule|timetable|time\s+table|study\s+plan)\b',
    r'\b(read|send|check|search|find|ring|call|dial|set|open|record|dismiss|transfer|bhejo|lagao|dekho|batao).{0,30}(mobile|phone|smartphone|sms|otp|contact|contacts|call\s*log|missed\s*call|wallpaper|notification)\b',
    r'\b(mobile|phone).{0,30}(control|connect|sms|call|contact|contacts|notification|wallpaper|battery|location|ring|find|transfer|file|photo|screenshot)\b',
    r'\b(clipboard|copy\s+kar|copied)\b',
    r'\b(download|install|installer|setup\s+wizard|uninstall)\b',
    r'\b(how\s+to).{0,30}(code|build|fix|error|debug|install)\b',
    r'\b(kaise).{0,30}(code|banayein|fix|error|install)\b',
    r'\bhttps?://\S+\b.{0,30}\b(read|summarize|scrape|explain|padho)\b',
    r'\b(flowchart|architecture\s+diagram|system\s+diagram|mind\s*map|sequence\s+diagram|er\s+diagram|uml\s+diagram|venn\s+diagram|bar\s+chart|pie\s+chart|line\s+graph|svg|wireframe|pomodoro|countdown\s+timer|stopwatch|scoreboard|checklist|sparkline|progress\s+bar|sticky\s+note|diff\s+card|step\s*\d+\s*badge)\b',
    r'\b(architecture)\b.{0,35}\b(banao|bnao|bana\s*do|bnado|bna\s*do|draw|diagram|screen|samjhao|explain)\b',
    r'\b(diagram|flowchart|widget|card|graph|chart|plot|timeline|table|equation|formula|uml|wireframe|sketch)\b.{0,45}\b(screen\s+(?:pe|par)|on\s+(?:my\s+|the\s+)?screen|banao|bnao|bana\s*do|bnado|bna\s*do|draw|dikhao|dikha\s*do)\b',
    r'\b(timer|stopwatch)\b.{0,35}\b(laga\s*do|lagado|lagao|banao|bnao|bana\s*do|bnado|start|set|reset|pause|resume|hata|hta|remove|band|minute|min|sec|top|bottom|screen)\b',
    r'\b(screen\s+(?:pe|par)|on\s+(?:my\s+|the\s+)?screen).{0,45}\b(architecture|diagram|flowchart|widget|timer|stopwatch|scoreboard|checklist|card|graph|chart|plot|timeline|table|equation|formula|sketch|tutorial|step\s+by\s+step)\b',
    r'\b(restyle|update|change\s+color|move|rename|reset|pause|resume|tick|done\s+mark|mark\s+done|hata|hta|remove).{0,30}\b(card|widget|scoreboard|checklist|timer|stopwatch|diagram|chart|graph|canvas|overlay)\b',
    r'\b(card|widget|scoreboard|checklist|timer|stopwatch|diagram|chart|graph)\b.{0,35}\b(done\s+mark|mark\s+done|tick|update|restyle|color|hata|hta|remove|reset|pause|resume)\b',
]

_ACTIVE_CANVAS_FOLLOWUP_RE = re.compile(
    r'\b(pause|resume|restyle|recolor|reposition|resize|relocate|'
    r'color\s+(?:change|badal|badlo|kar|kr)|rang\s+(?:badal|badlo|change)|'
    r'(?:cyan|violet|purple|green|mint|amber|red|coral|blue|yellow|gold|pink|white)\s+(?:kar|kr|bana|color)|'
    r'score\s+(?:badha|kam|update|change|kar|kr|\+|-|\d)|'
    r'(?:done|tick|check|uncheck|complete)\s+(?:mark|kar|kr)|mark\s+(?:as\s+)?(?:done|complete)|'
    r'(?:left|right|center|centre|top|bottom|upar|neeche|niche|side)\s+(?:mein|me|pe|par)?\s*(?:move|shift|khiska|rakh|le\s*ja|kar|kr)|'
    r'(?:ise|isko|isse|ye|yeh|usko|use|isey)\s+(?:thoda\s+)?(?:bada|chota|chhota|hata|hta|remove|delete|pause|resume|reset|update|move|shift|hide|show|chupa|dikha))\b',
    re.IGNORECASE,
)

_ACTIVE_CANVAS_EXCLUDE_RE = re.compile(
    r'\b(volume|awaaz|sound|brightness|window|tab|tabs|chrome|brave|notepad|vscode|spotify|youtube|video|song|music|gana|track)\b',
    re.IGNORECASE,
)


def _get_active_canvas_router_hint() -> str:
    try:
        from tools.SystemTools.ScreenCanvasTool import get_canvas_state_snapshot
        snap = get_canvas_state_snapshot()
        count = int(snap.get("count") or 0)
        if count <= 0:
            return ""
        summaries = [it.get("summary", it.get("id", "")) for it in (snap.get("items") or [])[:5]]
        return f"{count} active item(s): {', '.join(summaries)}"
    except Exception:
        return ""


def _is_active_canvas_followup(cmd_lower: str) -> bool:
    if not cmd_lower or _ACTIVE_CANVAS_EXCLUDE_RE.search(cmd_lower):
        return False
    if not _ACTIVE_CANVAS_FOLLOWUP_RE.search(cmd_lower):
        return False
    return bool(_get_active_canvas_router_hint())

_TIER1_EXPLICIT_AGENTIC_RE = re.compile(
    r'\bagentic\b|'
    r'\bagent\s+(?:bhai|bro|sir|se|ko)\b.{0,45}\b(banao|bnao|bana\s*do|bnado|draw|diagram|architecture|flowchart|code|fix|build|create|write|search|check|find|samjhao|explain)\b|'
    r'\b(banao|bnao|bana\s*do|bnado|draw|diagram|architecture|flowchart|code|fix|build|create|write|samjhao|explain)\b.{0,50}\bagent\b',
    re.IGNORECASE,
)

_TIER1_FAST_PATTERNS = [
    r'\b(volume|awaaz|sound|brightness|screenshot|lock\s*(?:pc|screen|computer)|sleep\s*(?:pc|computer)|mute|unmute)\b',
    r'^\s*(?:please\s+|jarvis\s+|bhai\s+)?(open|kholo|khol\s*do|close|band\s*kar(?:o|do)?|start|launch)\b',
    r'\b(play|chalao|bajao)\b.{0,45}\b(youtube|song|gana|music|video)\b',
    r'\b(youtube)\b.{0,30}\b(play|chalao|pe\s+chalao|kholo)\b',
    r'\b(weather|mausam|temperature|forecast|live\s+score|match\s+score|cricket\s+score|bitcoin\s+price|btc\s+price|gold\s+price|stock\s+price|breaking\s+news|latest\s+news)\b',
    r'^\s*(?:jarvis\s+|bhai\s+)?(what(?:\'s|\s+is)\s+the\s+(?:time|date)|time\s+kya|kya\s+time|aaj\s+ki\s+date|date\s+kya|tell\s+me\s+a\s+joke|joke\s+sunao)\b',
    r'^\s*(hi|hello|hey|namaste|salam|kaise\s+ho|kya\s+haal|what(?:\'s|\s+is)\s+up|good\s+(?:morning|evening|afternoon|night))[\s!?.,]*$',
    r'\b(kisne\s+banaya|who\s+(?:made|created|built)\s+you|tumhara\s+creator|tera\s+creator)\b',
    r'^\s*(what\s+is|kya\s+hai|kya\s+hota\s+hai|who\s+is|kaun\s+hai)\s+[\w\s]{2,35}\??\s*$',
]

_TIER1_FAST_GUI_PATTERNS = [
    r'\b(click|double\s*click|right\s*click|tap\s+on|scroll\s*(?:down|up|neeche|niche|upar)|press\s+(?:enter|esc|escape|tab|space|f5)|hotkey|shortcut)\b',
    r'\b(focus\s+window|switch\s+(?:window|to)|list\s+windows|minimize|maximize|close\s+tab|new\s+tab|next\s+tab|previous\s+tab|reopen\s+tab|refresh\s+page|reload\s+page)\b',
    r'\b(search\s+box|address\s+bar|input\s+box|button|checkbox|toggle|dropdown)\b',
    r'\b(?:toggle|switch|enable|disable|turn\s+(?:on|off)|set|change|apply)\b.{0,20}\b(?:dark|light)\s+mode\b|\b(?:dark|light)\s+mode\b.{0,20}\b(?:kar\s*do|kardo|karo|kr\s*do|krdo|chalu|band|on|off|toggle|switch|enable|disable|laga\s*do|lagao|apply)\b',
    r'\b(type|likho|likh\s*do)\b.{0,45}\b(enter|search|box|bar|field|mein|me|par|pe)\b',
    r'\bsave\s+(?:it|this|that)\b',
    r'\b(circle|rectangle|rect|square|box|highlight|spotlight|point\s+(?:to|at|out)|arrow|laser|ripple|show\s+me\s+where)\b.{0,45}\b(button|icon|link|box|bar|error|bug|line|here|there|screen|tab|menu|option|setting|settings|heading|title|kahan|yahan|wahan|ispe|uspe)\b',
    r'\b(kahan\s+hai|where\s+is)\b.{0,35}\b(button|icon|option|setting|settings|search|tab|menu|link|error)\b',
    r'\b(draw\s+(?:again|dobara|dubara)|(?:draw|circle|rectangle|rect|square|box|highlight|spotlight|point|arrow|laser|ripple)\s+(?:a\s+|an\s+)?(?:circle|rectangle|rect|square|box|arrow|highlight|spotlight|ripple|laser|karo|kro|kar\s*do|kardo|kr\s*do|krdo|lagao|laga\s*do|lagado|banao|bnao|it|that|this))\b',
]


def _classify_local_route_confident(command: str) -> Optional[str]:
    cmd_lower = command.lower().strip()
    if not cmd_lower:
        return "FAST"

    try:
        from core.mcp.MCPManager import mcp_manager
        if mcp_manager.matches_command(cmd_lower):
            return "AGENTIC"
    except Exception:
        pass

    if _TIER1_EXPLICIT_AGENTIC_RE.search(cmd_lower):
        return "AGENTIC"

    for pattern in _TIER1_SENSITIVE_PATTERNS:
        if re.search(pattern, cmd_lower):
            return "AGENTIC"

    for pattern in _TIER1_AGENTIC_PATTERNS:
        if re.search(pattern, cmd_lower):
            return "AGENTIC"

    if _is_active_canvas_followup(cmd_lower):
        return "AGENTIC"

    has_chain = bool(re.search(r'\b(then|phir|fir|baad\s+mein|uske\s+baad)\b', cmd_lower))
    if has_chain and len(cmd_lower) > 95:
        return None

    for pattern in _TIER1_FAST_PATTERNS:
        if re.search(pattern, cmd_lower):
            if not has_chain and len(cmd_lower) <= 130:
                return "FAST"
            return None

    if is_live_vision_query(cmd_lower) and not has_chain and len(cmd_lower) <= 180:
        return "FAST"

    if FAST_GUI_ENABLED and len(cmd_lower) <= 130:
        for pattern in _TIER1_FAST_GUI_PATTERNS:
            if re.search(pattern, cmd_lower):
                return "FAST"

    return None


def get_local_fallback_route(command: str) -> str:
    confident = _classify_local_route_confident(command)
    if confident:
        return confident

    cmd_lower = command.lower().strip()
    if re.search(r'\b(then|phir|baad\s+mein|uske\s+baad)\b', cmd_lower):
        return "AGENTIC"

    if len(re.findall(r'\b(and|aur)\b', cmd_lower)) > 0:
        return "AGENTIC"

    return "FAST"


def _finalize_reflex_response(
    reply: str,
    start_ts: float,
    tool_name: str,
    tool_detail: str,
    memory_instance=None,
    metadata: Optional[dict] = None,
    show_popup: bool = True,
    emit_route: bool = True,
    tool_status: str = "ok",
    error_detail: str = "",
) -> Dict[str, Any]:
    ephemeral = memory_instance.ephemeral if (memory_instance and hasattr(memory_instance, "ephemeral")) else {}
    is_remote_silent = bool(isinstance(ephemeral, dict) and ephemeral.get("force_silent_agentic", False))
    cmd_source = str(ephemeral.get("command_source") or "").strip() if isinstance(ephemeral, dict) else ""
    mute_voice = bool(ephemeral.get("command_mute_voice", False)) if isinstance(ephemeral, dict) else False
    tags = ["reflex"]
    if cmd_source == "telegram_bot":
        tags.append("telegram")
    if mute_voice:
        tags.append("silent")

    elapsed_s = time.perf_counter() - start_ts
    if emit_route:
        terminal_ui.show_route("FAST", domains=["local_reflex"], latency_ms=elapsed_s * 1000.0, source="reflex")
    terminal_ui.show_tool_event(
        tool_name,
        tool_detail,
        status=tool_status,
        duration_s=elapsed_s,
        error_detail=error_detail,
    )
    terminal_ui.show_response(reply, brain="FAST", elapsed_s=elapsed_s, tags=tags)

    if not is_remote_silent:
        update_fast_status(
            "error" if tool_status == "error" else "reflex",
            "Error" if tool_status == "error" else "Reflex",
            tool_detail,
            elapsed_s=elapsed_s,
            show_esc=False,
            aura=False,
            auto_hide_ms=1600 if tool_status == "error" else 950,
        )
        if show_popup or is_popup_running():
            if not is_popup_running():
                launch_popup()
            update_typing_status("completed", reply)

    send_telegram_update(final_response=reply)
    clear_telegram_context()

    if memory_instance and hasattr(memory_instance, "get_and_clear_feedback"):
        memory_instance.get_and_clear_feedback()

    return make_result(
        reply,
        priority="high",
        agent_executed=True,
        metadata=metadata or {},
    )


def _parse_reflex_app_targets(raw_segment: str) -> Optional[List[str]]:
    parts = [p.strip() for p in re.split(r"\s*(?:,|\band\b|\baur\b|&)\s*", raw_segment) if p.strip()]
    if not parts or len(parts) > 4:
        return None
    apps: List[str] = []
    seen = set()
    for part in parts:
        token = _REFLEX_APP_FILLER_RE.sub("", part).strip()
        token = _REFLEX_APP_FILLER_RE.sub("", token).strip()
        if not token or token in _REFLEX_APP_BLOCKLIST:
            return None
        if len(token.split()) > 3 or not re.match(r"^[a-z0-9][a-z0-9 +._-]{0,28}$", token):
            return None
        if token not in seen:
            apps.append(token)
            seen.add(token)
    return apps if apps else None


def _try_reflex_open_close_apps(
    cleaned: str,
    start_ts: float,
    memory_instance=None,
) -> Optional[Dict[str, Any]]:
    if len(cleaned) > 58 or len(cleaned.split()) > 8 or _REFLEX_APP_COMPLEX_RE.search(cleaned):
        return None

    mode = None
    target_segment = ""

    m_open_en = re.match(r"^(?:open|launch|start)\s+(.+)$", cleaned)
    m_open_hi = re.match(r"^(.+?)\s+(?:kholo|khol\s*do|kholdo|open\s*k(?:a)?r(?:o|do)?|chalu\s*k(?:a)?r(?:o|do)?)$", cleaned)
    m_close_en = re.match(r"^(?:close|quit|exit|kill)\s+(.+)$", cleaned)
    m_close_hi = re.match(r"^(.+?)\s+(?:band\s*k(?:a)?r(?:o|do)?|close\s*k(?:a)?r(?:o|do)?)$", cleaned)

    if m_open_en:
        mode, target_segment = "open", m_open_en.group(1)
    elif m_open_hi:
        mode, target_segment = "open", m_open_hi.group(1)
    elif m_close_en:
        mode, target_segment = "close", m_close_en.group(1)
    elif m_close_hi:
        mode, target_segment = "close", m_close_hi.group(1)
    else:
        return None

    apps = _parse_reflex_app_targets(target_segment)
    if not apps:
        return None

    if mode == "open":
        from tools.OpenCloseApps.open_any import open_any_app
        opened = open_any_app(apps)
        if not opened:
            return None
        try:
            from tools.SystemTools.GuiTools import clear_prewarmed_hwnd
            clear_prewarmed_hwnd()
        except Exception:
            pass
        names_str = ", ".join(opened)
        reply = f"[cheerful] {names_str} khol diya." if len(opened) == 1 else f"[cheerful] {names_str} khol diye."
        return _finalize_reflex_response(
            reply,
            start_ts,
            "system_controller",
            f"open {names_str}",
            memory_instance=memory_instance,
            metadata={"apps_opened": list(opened), "apps_closed": [], "files_touched": [], "system_events": []},
            show_popup=False,
        )

    from tools.OpenCloseApps.close_any import close_any_app_detailed
    close_rep = close_any_app_detailed(apps)
    closed = close_rep.get("closed") or []
    pending_save = close_rep.get("pending_save") or []
    if pending_save:
        p_str = ", ".join(pending_save)
        closed_part = f" {', '.join(closed)} band kar diya, lekin" if closed else ""
        reply = f"[calm]{closed_part} {p_str} mein unsaved changes hain — screen pe Save / Don't Save dialog khul gaya hai."
        return _finalize_reflex_response(
            reply,
            start_ts,
            "system_controller",
            f"close {p_str} (unsaved prompt)",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": list(closed), "files_touched": [], "system_events": [f"Unsaved Prompt: {p_str}"]},
            show_popup=False,
        )
    if closed:
        names_str = ", ".join(closed)
        reply = f"[calm] {names_str} band kar diya." if len(closed) == 1 else f"[calm] {names_str} band kar diye."
        return _finalize_reflex_response(
            reply,
            start_ts,
            "system_controller",
            f"close {names_str}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": list(closed), "files_touched": [], "system_events": []},
            show_popup=False,
        )

    req_str = ", ".join(apps)
    return _finalize_reflex_response(
        f"[calm] {req_str} abhi open nahi tha.",
        start_ts,
        "system_controller",
        f"close {req_str} (not running)",
        memory_instance=memory_instance,
        metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": []},
        show_popup=False,
    )


_LV_TARGET = r"(?:live\s+vision(?:\s+mode)?|screen\s+vision(?:\s+mode)?|live\s+screen(?:\s+mode)?|live\s+mode|screen\s+(?:co-?pilot|mode)|vision\s+mode|लाइव\s+वि[जज़]न(?:\s+मोड)?|लाइव\s+मोड)"

_LIVE_VISION_ON_RE = re.compile(
    rf"^(?:(?:turn\s+on|switch\s+on|start|enable|activate|on|own|one|chalu\s+(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo))\s+{_LV_TARGET}|"
    rf"{_LV_TARGET}\s+(?:on|own|one|start|chalu|enable|activate|shuru|ओन|ऑन|चालू|शुरू)(?:\s*(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo|करो|कर\s*दो))?)$",
    re.IGNORECASE,
)

_LIVE_VISION_OFF_RE = re.compile(
    rf"^(?:(?:turn\s+off|switch\s+off|stop|disable|deactivate|close|off|of|band\s+(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo))\s+{_LV_TARGET}|"
    rf"{_LV_TARGET}\s+(?:off|of|stop|band|disable|deactivate|close|ऑफ|ऑफ़|बंद)(?:\s*(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo|करो|कर\s*दो))?)$",
    re.IGNORECASE,
)

_CANVAS_CLEAR_RE = re.compile(
    r"^(?:(?:clear|remove|hide|erase|wipe|delete|dismiss|hatao|htao|hata\s*do|hta\s*do|hatado|htado|saaf\s*(?:kar|kr)(?:o|\s*do)?|band\s*(?:kar|kr)(?:o|\s*do)?)\s+"
    r"(?:the\s+|all\s+|my\s+|ye\s+|sab\s+)?(?:screen\s+)?(?:canvas|overlay|drawing|drawings|annotations?|highlights?|spotlight|spotlights|circles?|arrows?|diagram|diagrams)|"
    r"(?:the\s+|all\s+|ye\s+|sab\s+)?(?:screen\s+)?(?:canvas|overlay|drawing|drawings|annotations?|highlights?|spotlight|spotlights|circles?|arrows?|diagram|diagrams)\s+"
    r"(?:clear|remove|hide|erase|wipe|hatao|htao|hata\s*do|hta\s*do|hatado|htado|saaf|band)(?:\s*(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo))?|"
    r"(?:clear\s+(?:the\s+)?screen|screen\s+(?:clear|saaf)(?:\s*(?:kar(?:o|\s*do)?|kardo|kro|kr\s*do|krdo))?))$",
    re.IGNORECASE,
)

_ENG_LIVE_VISION_ON_RE = re.compile(
    r"\b(?:(?:turn\s+on|switch\s+on|activate|enable|start)\s+(?:the\s+)?(?:live\s+(?:screen\s+)?vision|screen\s+vision|live\s+screen|live\s+mode|vision\s+mode|screen\s+mode|screen\s+co-?pilot)|"
    r"(?:start|begin)\s+(?:watching|seeing|looking\s+at)\s+(?:my\s+|the\s+)?screen)\b",
    re.IGNORECASE,
)

_ENG_LIVE_VISION_OFF_RE = re.compile(
    r"\b(?:(?:turn\s+off|switch\s+off|deactivate|disable|stop|close)\s+(?:the\s+)?(?:live\s+(?:screen\s+)?vision|screen\s+vision|live\s+screen|live\s+mode|vision\s+mode|screen\s+mode|screen\s+co-?pilot)|"
    r"stop\s+(?:watching|seeing|looking\s+at)\s+(?:my\s+|the\s+)?screen)\b",
    re.IGNORECASE,
)


def _execute_live_vision_toggle(
    enable: bool,
    start_ts: float,
    memory_instance=None,
    emit_route: bool = True,
) -> Dict[str, Any]:
    if enable:
        ok, status_code = set_live_vision_mode(True)
        if ok:
            try:
                ephemeral = memory_instance.ephemeral if (memory_instance and hasattr(memory_instance, "ephemeral")) else {}
                if isinstance(ephemeral, dict) and ephemeral.get("command_source") == "voice" and not ephemeral.get("command_mute_voice"):
                    from core.voice.stt import open_follow_up_window
                    open_follow_up_window(duration_s=10.0)
            except Exception:
                pass
            return _finalize_reflex_response(
                "[cheerful] Live screen vision on kar diya — ab jo screen pe dikh raha hai seedha poochho.",
                start_ts,
                "live_vision",
                "live vision on",
                memory_instance=memory_instance,
                metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Live Vision ON"]},
                show_popup=False,
                emit_route=emit_route,
            )
        reason_reply = (
            "[calm] Bhai, LIVE_VISION_ENABLED .env mein off hai."
            if status_code == "disabled"
            else f"[sad] Bhai, tera configured Fast Brain model ({FAST_BRAIN_MODEL}) vision support nahi karta. Live Vision ke liye .env mein vision-capable FAST_BRAIN_MODEL set karo."
        )
        return _finalize_reflex_response(
            reason_reply,
            start_ts,
            "live_vision",
            f"live vision unavailable ({status_code})",
            memory_instance=memory_instance,
            show_popup=False,
            emit_route=emit_route,
        )

    set_live_vision_mode(False)
    return _finalize_reflex_response(
        "[calm] Live screen vision band kar diya.",
        start_ts,
        "live_vision",
        "live vision off",
        memory_instance=memory_instance,
        metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Live Vision OFF"]},
        show_popup=False,
        emit_route=emit_route,
    )


def _try_local_reflex(command: str, memory_instance=None) -> Optional[Dict[str, Any]]:
    if not FAST_LOCAL_REFLEX_ENABLED:
        return None

    raw = (command or "").strip()
    if not raw or len(raw) > 65:
        return None

    cleaned = _REFLEX_PREFIX_RE.sub("", raw.lower()).strip(" ?!.,।॥")
    if not cleaned:
        return None

    start_ts = time.perf_counter()

    if _LIVE_VISION_ON_RE.match(cleaned):
        return _execute_live_vision_toggle(True, start_ts, memory_instance, emit_route=True)

    if _LIVE_VISION_OFF_RE.match(cleaned):
        return _execute_live_vision_toggle(False, start_ts, memory_instance, emit_route=True)

    if _CANVAS_CLEAR_RE.match(cleaned):
        from tools.SystemTools.ScreenCanvasTool import clear_screen_canvas
        clr = clear_screen_canvas(immediate=False)
        removed_cnt = int(clr.get("removed_count") or 0)
        reply = "[calm] Screen canvas saaf kar diya." if removed_cnt > 0 else "[calm] Screen pehle se saaf hai."
        return _finalize_reflex_response(
            reply,
            start_ts,
            "screen_draw",
            "clear canvas",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Screen Canvas Cleared"]},
            show_popup=False,
        )

    app_reflex = _try_reflex_open_close_apps(cleaned, start_ts, memory_instance)
    if app_reflex is not None:
        return app_reflex

    if _REFLEX_MULTI_INTENT_RE.search(cleaned):
        return None

    def _is_sys_err(res_msg: Any) -> bool:
        return str(res_msg or "").strip().lower().startswith("observation: error")

    if re.match(r"^(?:volume|awaaz|sound)\s+(?:unmute|chalu(?:\s+kar(?:o|do)?)?|on(?:\s+kar(?:o|do)?)?)$|^unmute(?:\s+(?:volume|sound|awaaz))?(?:\s+kar(?:o|\s*do)?)?$", cleaned):
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.set_speaker_mute(False)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Volume unmute karne mein error aa gaya.",
                start_ts,
                "system_controller",
                "volume unmute",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Volume unmute kar diya.",
            start_ts,
            "system_controller",
            "volume unmute",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Volume unmuted"]},
        )

    if re.match(r"^(?:volume|awaaz|sound)\s+(?:mute|band(?:\s+kar(?:o|do)?)?|zero|0)$|^mute(?:\s+(?:volume|sound|awaaz))?(?:\s+kar(?:o|\s*do)?)?$", cleaned):
        from tools.SystemTools.SystemTools import SystemController
        is_zero_cmd = bool(re.search(r"\b(?:zero|0)$", cleaned))
        res_msg = SystemController.change_volume(0, False) if is_zero_cmd else SystemController.set_speaker_mute(True)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Volume mute karne mein error aa gaya.",
                start_ts,
                "system_controller",
                "volume mute",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Volume 0% set kar diya." if is_zero_cmd else "[calm] Volume mute kar diya.",
            start_ts,
            "system_controller",
            "volume set 0" if is_zero_cmd else "volume mute",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Volume set 0%" if is_zero_cmd else "Volume muted"]},
        )

    vol_set = re.match(
        r"^(?:set\s+)?(?:volume|awaaz|sound)\s+(?:to\s+|set\s+|pe\s+|par\s+)?(\d{1,3})\s*%?(?:\s*(?:kar\s*do|kardo|karo|rakh\s*do|set\s*kar\s*do))?$",
        cleaned,
    )
    if vol_set:
        val = max(0, min(100, int(vol_set.group(1))))
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_volume(val, False)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Volume change karne mein error aa gaya.",
                start_ts,
                "system_controller",
                f"volume set {val}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            f"[calm] Volume {val}% set kar diya.",
            start_ts,
            "system_controller",
            f"volume set {val}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Volume set {val}%"]},
        )

    vol_up = re.match(
        r"^(?:(?:increase|raise|up|badha(?:o|\s*do)?)\s+(?:the\s+)?(?:volume|awaaz|sound)|(?:volume|awaaz|sound)\s+(?:up|increase|badha(?:o|\s*do)?|tez\s*kar(?:o|\s*do)?))(?:\s+(?:by\s+)?(\d{1,2})\s*%?)?$",
        cleaned,
    )
    if vol_up:
        step = max(2, min(50, int(vol_up.group(1)))) if vol_up.group(1) else 10
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_volume(step, True)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Volume badhane mein error aa gaya.",
                start_ts,
                "system_controller",
                f"volume +{step}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Volume badha diya.",
            start_ts,
            "system_controller",
            f"volume +{step}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Volume +{step}"]},
        )

    vol_down = re.match(
        r"^(?:(?:decrease|lower|down|reduce|kam\s*kar(?:o|\s*do)?)\s+(?:the\s+)?(?:volume|awaaz|sound)|(?:volume|awaaz|sound)\s+(?:down|decrease|lower|kam\s*kar(?:o|\s*do)?|slow\s*kar(?:o|\s*do)?))(?:\s+(?:by\s+)?(\d{1,2})\s*%?)?$",
        cleaned,
    )
    if vol_down:
        step = max(2, min(50, int(vol_down.group(1)))) if vol_down.group(1) else 10
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_volume(-step, True)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Volume kam karne mein error aa gaya.",
                start_ts,
                "system_controller",
                f"volume -{step}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Volume kam kar diya.",
            start_ts,
            "system_controller",
            f"volume -{step}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Volume -{step}"]},
        )

    br_set = re.match(
        r"^(?:set\s+)?brightness\s+(?:to\s+|set\s+|pe\s+|par\s+)?(\d{1,3})\s*%?(?:\s*(?:kar\s*do|kardo|karo|rakh\s*do|set\s*kar\s*do))?$",
        cleaned,
    )
    if br_set:
        val = max(0, min(100, int(br_set.group(1))))
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_brightness(val, False)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Brightness change nahi ho payi — lagta hai ye monitor brightness control support nahi karta.",
                start_ts,
                "system_controller",
                f"brightness set {val}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            f"[calm] Brightness {val}% set kar di.",
            start_ts,
            "system_controller",
            f"brightness set {val}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Brightness set {val}%"]},
        )

    br_up = re.match(
        r"^(?:(?:increase|raise|up|badha(?:o|\s*do)?)\s+(?:the\s+)?brightness|brightness\s+(?:up|increase|badha(?:o|\s*do)?|full\s*kar(?:o|\s*do)?))(?:\s+(?:by\s+)?(\d{1,2})\s*%?)?$",
        cleaned,
    )
    if br_up:
        if "full" in cleaned:
            from tools.SystemTools.SystemTools import SystemController
            res_msg = SystemController.change_brightness(100, False)
            if _is_sys_err(res_msg):
                return _finalize_reflex_response(
                    "[sad] Brightness change nahi ho payi — lagta hai ye monitor brightness control support nahi karta.",
                    start_ts,
                    "system_controller",
                    "brightness set 100",
                    memory_instance=memory_instance,
                    tool_status="error",
                    error_detail=str(res_msg)[:140],
                )
            return _finalize_reflex_response(
                "[calm] Brightness full kar di.",
                start_ts,
                "system_controller",
                "brightness set 100",
                memory_instance=memory_instance,
                metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["Brightness 100%"]},
            )
        step = max(5, min(50, int(br_up.group(1)))) if br_up.group(1) else 15
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_brightness(step, True)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Brightness change nahi ho payi — lagta hai ye monitor brightness control support nahi karta.",
                start_ts,
                "system_controller",
                f"brightness +{step}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Brightness badha di.",
            start_ts,
            "system_controller",
            f"brightness +{step}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Brightness +{step}"]},
        )

    br_down = re.match(
        r"^(?:(?:decrease|lower|down|reduce|kam\s*kar(?:o|\s*do)?)\s+(?:the\s+)?brightness|brightness\s+(?:down|decrease|lower|kam\s*kar(?:o|\s*do)?))(?:\s+(?:by\s+)?(\d{1,2})\s*%?)?$",
        cleaned,
    )
    if br_down:
        step = max(5, min(50, int(br_down.group(1)))) if br_down.group(1) else 15
        from tools.SystemTools.SystemTools import SystemController
        res_msg = SystemController.change_brightness(-step, True)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Brightness change nahi ho payi — lagta hai ye monitor brightness control support nahi karta.",
                start_ts,
                "system_controller",
                f"brightness -{step}",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        return _finalize_reflex_response(
            "[calm] Brightness kam kar di.",
            start_ts,
            "system_controller",
            f"brightness -{step}",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Brightness -{step}"]},
        )

    if (
        re.match(r"^(?:take\s+(?:a\s+)?)?screenshot(?:\s+(?:le\s*lo|lo|lelo|capture\s*kar(?:o|do)?|khinch(?:o|\s*lo)?))?$", cleaned)
        and not _REFLEX_EXCLUDE_SCREENSHOT_RE.search(cleaned)
    ):
        from tools.SystemTools.SystemTools import SystemController
        shot_name = f"jarvis_screenshot_{int(time.time())}.png"
        temp_dir = tempfile.gettempdir()
        shot_full_path = os.path.join(temp_dir, shot_name)
        res_msg = SystemController.capture_screenshot(filename=shot_name, save_dir=temp_dir)
        if _is_sys_err(res_msg):
            return _finalize_reflex_response(
                "[sad] Screenshot save karne mein error aa gaya.",
                start_ts,
                "system_controller",
                "screenshot",
                memory_instance=memory_instance,
                tool_status="error",
                error_detail=str(res_msg)[:140],
            )
        if memory_instance and hasattr(memory_instance, "set_last_artifact"):
            memory_instance.set_last_artifact("last_screenshot", shot_full_path)
        elif memory_instance and hasattr(memory_instance, "ephemeral"):
            memory_instance.ephemeral["last_screenshot"] = shot_full_path
        return _finalize_reflex_response(
            "[cheerful] Screenshot save kar diya.",
            start_ts,
            "system_controller",
            "screenshot",
            memory_instance=memory_instance,
            metadata={
                "apps_opened": [],
                "apps_closed": [],
                "files_touched": [shot_full_path],
                "system_events": ["System Action: screenshot"],
            },
        )

    if re.match(r"^(?:lock\s+(?:the\s+)?(?:pc|screen|laptop|computer|system)|(?:pc|screen|laptop|system)\s+lock(?:\s+kar(?:o|\s*do)?)?)$", cleaned):
        from tools.SystemTools.SystemTools import SystemController
        timer = threading.Timer(0.8, SystemController.lock_pc)
        timer.daemon = True
        timer.start()
        return _finalize_reflex_response(
            "[calm] PC lock kar raha hoon.",
            start_ts,
            "system_controller",
            "lock",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["System Action: lock"]},
        )

    if re.match(r"^(?:sleep\s+(?:the\s+)?(?:pc|laptop|computer|system)|(?:pc|laptop|computer|system)\s+sleep(?:\s+kar(?:o|\s*do)?)?)$", cleaned):
        from tools.SystemTools.SystemTools import SystemController
        timer = threading.Timer(0.8, SystemController.sleep_pc)
        timer.daemon = True
        timer.start()
        return _finalize_reflex_response(
            "[calm] System sleep mode mein daal raha hoon.",
            start_ts,
            "system_controller",
            "sleep",
            memory_instance=memory_instance,
            metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": ["System Action: sleep"]},
        )

    if FAST_GUI_ENABLED:
        gui_reflex_map = [
            (r"^(?:scroll\s+down|(?:neeche|niche)\s+scroll(?:\s+kar(?:o|\s*do)?)?)$", {"action": "scroll_down", "scroll_amount": 600, "is_final": True}, "scroll_down", "[calm] Neeche scroll kar diya."),
            (r"^(?:scroll\s+up|upar\s+scroll(?:\s+kar(?:o|\s*do)?)?)$", {"action": "scroll_up", "scroll_amount": 600, "is_final": True}, "scroll_up", "[calm] Upar scroll kar diya."),
            (r"^(?:close\s+(?:this\s+|current\s+)?tab|tab\s+band(?:\s+kar(?:o|\s*do)?)?)$", {"action": "hotkey", "keys": ["ctrl", "w"], "is_final": True}, "hotkey ctrl+w", "[calm] Tab band kar diya."),
            (r"^(?:(?:open\s+)?new\s+tab|naya\s+tab(?:\s+khol(?:o|\s*do)?)?)$", {"action": "hotkey", "keys": ["ctrl", "t"], "is_final": True}, "hotkey ctrl+t", "[calm] Naya tab khol diya."),
            (r"^(?:next\s+tab|agla\s+tab)$", {"action": "hotkey", "keys": ["ctrl", "tab"], "is_final": True}, "hotkey ctrl+tab", "[calm] Next tab pe shift kar diya."),
            (r"^(?:previous\s+tab|prev\s+tab|pichla\s+tab)$", {"action": "hotkey", "keys": ["ctrl", "shift", "tab"], "is_final": True}, "hotkey ctrl+shift+tab", "[calm] Previous tab pe aa gaya."),
            (r"^(?:reopen\s+(?:last\s+)?tab|last\s+tab\s+wapas(?:\s+khol(?:o|\s*do)?)?)$", {"action": "hotkey", "keys": ["ctrl", "shift", "t"], "is_final": True}, "hotkey ctrl+shift+t", "[calm] Closed tab wapas khol diya."),
            (r"^(?:refresh(?:\s+page)?|reload(?:\s+page)?|page\s+refresh(?:\s+kar(?:o|\s*do)?)?)$", {"action": "press_key", "key": "f5", "is_final": True}, "press f5", "[calm] Page refresh kar diya."),
            (r"^(?:go\s+back|page\s+back|peeche\s+jao)$", {"action": "hotkey", "keys": ["alt", "left"], "is_final": True}, "hotkey alt+left", "[calm] Back chala gaya."),
        ]
        for pat, gui_cmd, detail, reply_msg in gui_reflex_map:
            if re.match(pat, cleaned):
                from tools.SystemTools.GuiTools import execute_fast_gui_action
                res = execute_fast_gui_action(gui_cmd, allow_vision=False)
                if res.get("ok"):
                    return _finalize_reflex_response(
                        reply_msg,
                        start_ts,
                        "fast_gui",
                        detail,
                        memory_instance=memory_instance,
                        metadata={"apps_opened": [], "apps_closed": [], "files_touched": [], "system_events": [f"Fast GUI: {detail}"]},
                        show_popup=False,
                    )
                break

    return None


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

    t_local = time.perf_counter()
    local_confident_route = _classify_local_route_confident(command)
    if local_confident_route:
        local_ms = (time.perf_counter() - t_local) * 1000.0
        local_domains = normalize_domains(None, command)
        if local_confident_route == "AGENTIC" and _is_active_canvas_followup(cmd_lower):
            if "screen_canvas" not in local_domains:
                local_domains = ["screen_canvas"] + [d for d in local_domains if d != "general_none"]
        local_intent = _infer_local_intent_type(command, local_confident_route, local_domains)
        if memory_instance and hasattr(memory_instance, "ephemeral"):
            memory_instance.ephemeral["current_english_query"] = command
            memory_instance.ephemeral["current_domain"] = select_behavioral_domain(local_domains)
            memory_instance.ephemeral["active_domains"] = local_domains
            memory_instance.ephemeral["current_intent_type"] = local_intent
        logger.info(
            f"[ROUTER_TELEMETRY] source=local_tier1 | latency_ms={local_ms:.2f} | "
            f"route={local_confident_route} | intent={local_intent} | domains={local_domains} | cmd='{command[:80]}'"
        )
        terminal_ui.show_route(
            local_confident_route,
            domains=local_domains,
            latency_ms=local_ms,
            source="local",
        )
        return local_confident_route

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
            memory_instance.ephemeral["current_intent_type"] = cloud_result.get("intent_type", "mixed")
        terminal_ui.show_route(
            cloud_result["route"],
            domains=cloud_result.get("domains"),
            latency_ms=cloud_result.get("latency_ms"),
            source=cloud_result.get("source", ""),
        )
        return cloud_result["route"]

    logger.info("Using Local Rule-Based Fallback Router...")
    fallback_route = get_local_fallback_route(command)
    local_domains = normalize_domains(None, command)
    fallback_intent = _infer_local_intent_type(command, fallback_route, local_domains)
    logger.info(
        f"[ROUTER_TELEMETRY] source=regex | route={fallback_route} | intent={fallback_intent} | "
        f"cmd='{command[:80]}'"
    )
    if memory_instance and hasattr(memory_instance, "ephemeral"):
        memory_instance.ephemeral["current_english_query"] = command
        memory_instance.ephemeral["current_domain"] = select_behavioral_domain(local_domains)
        memory_instance.ephemeral["active_domains"] = local_domains
        memory_instance.ephemeral["current_intent_type"] = fallback_intent
    terminal_ui.show_route(fallback_route, domains=local_domains, source="regex")
    return fallback_route


def fetch_hybrid_response(raw_command: str, memory_instance=None) -> Optional[Dict[str, any]]:
    try:
        has_pending_confirm = bool(
            memory_instance
            and hasattr(memory_instance, "ephemeral")
            and memory_instance.ephemeral.get("waiting_for_confirmation")
        )
        if not has_pending_confirm:
            reflex_result = _try_local_reflex(raw_command, memory_instance)
            if reflex_result is not None:
                if memory_instance and hasattr(memory_instance, "trigger_extraction"):
                    memory_instance.trigger_extraction(raw_command, intent_type="reflex", defer_verify=True)
                return reflex_result

        t_route_start = time.perf_counter()
        decision = get_route_decision(raw_command, memory_instance)

        if not has_pending_confirm and memory_instance and hasattr(memory_instance, "ephemeral"):
            eng_q = str(memory_instance.ephemeral.get("current_english_query") or "").strip().lower()
            if eng_q and not re.match(r"^(?:how|what|why|when|can\s+you\s+explain)\b", eng_q):
                if _ENG_LIVE_VISION_ON_RE.search(eng_q):
                    logger.info(f"Live Vision ON intercepted via router english_query='{eng_q}'")
                    if hasattr(memory_instance, "trigger_extraction"):
                        memory_instance.trigger_extraction(raw_command, intent_type="reflex", defer_verify=True)
                    return _execute_live_vision_toggle(True, t_route_start, memory_instance, emit_route=False)
                if _ENG_LIVE_VISION_OFF_RE.search(eng_q):
                    logger.info(f"Live Vision OFF intercepted via router english_query='{eng_q}'")
                    if hasattr(memory_instance, "trigger_extraction"):
                        memory_instance.trigger_extraction(raw_command, intent_type="reflex", defer_verify=True)
                    return _execute_live_vision_toggle(False, t_route_start, memory_instance, emit_route=False)

        if memory_instance and hasattr(memory_instance, "trigger_extraction"):
            eph = getattr(memory_instance, "ephemeral", None)
            eph_dict = eph if isinstance(eph, dict) else {}
            is_proactive_flow = bool(
                eph_dict.get("proactive_reveal_items")
                or eph_dict.get("proactive_declined")
                or eph_dict.get("proactive_confirmed")
            )
            if not is_proactive_flow:
                intent_type = str(eph_dict.get("current_intent_type") or "mixed")
                memory_instance.trigger_extraction(
                    raw_command,
                    intent_type=intent_type,
                    defer_verify=True,
                )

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