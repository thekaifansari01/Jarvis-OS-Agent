import json
import os
import re
import time
import tempfile
import threading
import traceback
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import openai

from core.logger.logger import logger
from core.brain.Processor.Prompts import SYSTEM_PROMPT
from core.brain.prompts import (
    build_fast_system_prompt,
    normalize_domains,
    select_behavioral_domain,
)
from core.brain.config import (
    FAST_BRAIN_API_KEY,
    FAST_BRAIN_MODEL,
    FAST_BRAIN_ENDPOINT,
    FAST_BRAIN_THINKING_ENABLED,
    FAST_BRAIN_MAX_TOKENS,
    FAST_GUI_ENABLED,
    FAST_GUI_MAX_STEPS,
    FAST_GUI_VISION_MODE,
    FAST_PREWARM_ENABLED,
    DEEPGRAM_TTS_STREAMING_ENABLED,
    LIVE_VISION_ENABLED,
    LIVE_VISION_TTL_SECONDS,
    PRIMARY_API_KEY,
    PRIMARY_BASE_URL,
    PRIMARY_MODEL,
    FALLBACK_API_KEY,
    FALLBACK_BASE_URL,
    FALLBACK_MODEL,
)
from core.ui.agent_status import update_fast_status, update_fast_reply, hide_fast_hud
from core.ui.telegram_status import send_telegram_update, clear_telegram_context
from core.ui.terminalUi import terminal_ui

USER_NAME = os.getenv("USER_NAME", "Sir")
FAST_MODEL = FAST_BRAIN_MODEL

_STATE_LOCK = threading.Lock()
_THINKING_UNSUPPORTED_KEYS = set()
_VISION_UNSUPPORTED_KEYS = set()
_VISION_TOOLS_UNSUPPORTED_KEYS = set()
_PROVIDER_COOLDOWN_UNTIL: Dict[Tuple[str, str], float] = {}
_PROVIDER_COOLDOWN_SECONDS = 60.0
_BILLING_COOLDOWN_SECONDS = 600.0
_LIVE_VISION_UNTIL = 0.0
_LIVE_VISION_AURA_TIMER = None


class _FastVisionUnsupportedError(RuntimeError):
    pass

FAST_SEARCH_SUMMARY_PROMPT = (
    "You are Jarvis, an ultra-fast, sharp, witty AI assistant built by Kaif Ansari (Mindly). "
    "Answer the user's query using ONLY the provided [LIVE FACTS] and current time context. "
    "RULES: "
    "1. Match the user's language naturally: for Hindi/Hinglish, write Hindi words in Devanagari and keep English words, names, units, and numbers in English (never Romanized Hindi, never bookish Hindi); for pure English, reply in pure English. "
    "2. Start with EXACTLY ONE emotion tag (e.g., [cheerful], [calm], [focused]). "
    "3. Keep it ultra-crisp: strictly 2-3 short, conversational, spoken phrases with commas on direct address, `...` for natural pauses, no ALL CAPS or repeated `!!!`, and exact key numbers/facts. "
    "4. No URLs, no markdown tables, no source tags, and never say you searched the web."
)

_SCREEN_NEED_RE = re.compile(
    r"\b(click|double\s*click|right\s*click|tap|press|hotkey|shortcut|scroll|drag|"
    r"button|link|tab|tabs|window|windows|focus|switch\s+to|minimize|maximize|"
    r"search\s+box|search\s+bar|address\s+bar|input|checkbox|toggle|dropdown|menu|"
    r"settings|dialog|cursor|mouse|unstar|star|subscribe|unsubscribe|"
    r"(?:toggle|switch|enable|disable|turn\s+(?:on|off)|set|change|apply)\s+(?:the\s+)?(?:dark|light)\s+mode|"
    r"(?:dark|light)\s+mode\s+(?:kar\s*do|kardo|karo|kr\s*do|krdo|chalu|band|on|off|toggle|switch|enable|disable|laga\s*do|lagao|apply)|"
    r"save|copy|paste|undo|redo|cut|"
    r"type|likho|likh\s*do|enter\s+maar|dabao|daba\s*do|band\s+kar|is\s+par|ispe)\b",
    re.IGNORECASE,
)

_GUI_ACTION_VERB_RE = re.compile(
    r"\b(click|double\s*click|right\s*click|tap|press|hotkey|shortcut|scroll|drag|"
    r"focus|switch\s+to|minimize|maximize|toggle|type|likho|likh\s*do|enter\s+maar|"
    r"save|copy|paste|undo|redo|cut|"
    r"dabao|daba\s*do|unstar|star|subscribe|unsubscribe|select|check|uncheck|"
    r"close\s+tab|new\s+tab|next\s+tab|previous\s+tab|refresh|reload|go\s+back)\b",
    re.IGNORECASE,
)

_CANVAS_STUDIO_RE = re.compile(
    r"\b(flowchart|architecture\s+diagram|system\s+diagram|mind\s*map|sequence\s+diagram|er\s+diagram|uml\s+diagram|venn\s+diagram|wireframe|"
    r"pomodoro|countdown\s+timer|stopwatch|scoreboard|checklist|sparkline|progress\s+bar|sticky\s+note|diff\s+card|bar\s+chart|pie\s+chart|line\s+graph|svg|widget|step[_\s]?badge)\b|"
    r"\b(architecture)\b.{0,35}\b(banao|bnao|bana\s*do|bnado|bna\s*do|draw|diagram|screen|samjhao|explain)\b|"
    r"\b(screen|draw|banao|bnao)\b.{0,40}\b(architecture|diagram|flowchart|widget|scoreboard|checklist|chart|graph|plot|timeline|table|equation|formula|uml)\b|"
    r"\b(chart|graph|plot|timeline|table|equation|formula|uml)\b.{0,35}\b(screen\s+(?:pe|par)|on\s+(?:my\s+|the\s+)?screen|banao|bnao|bana\s*do|bnado|draw|dikhao)\b|"
    r"\b(timer|stopwatch|checklist|scoreboard|card|widget|diagram|chart|graph)\b.{0,35}\b(laga\s*do|lagado|lagao|banao|bnao|bana\s*do|bnado|bna\s*do|update|restyle|done|tick|mark|hata|hta|remove|reset|pause|resume)\b",
    re.IGNORECASE,
)

_ADDITIVE_DRAW_RE = re.compile(
    r"\b(also\s+(?:circle|highlight|point|mark|draw|add|show)|add\s+(?:another|one\s+more|a|an)|"
    r"ek\s+aur|saath\s+mein|bhi\s+(?:circle|highlight|point|mark|draw|laga|dikha|banao|bnao)|"
    r"(?:circle|highlight|arrow|box|spotlight)\s+bhi|keep\s+(?:the\s+)?(?:previous|old|existing|current))\b",
    re.IGNORECASE,
)

_DRAW_INTENT_RE = re.compile(
    r"\b(circle|rectangle|rect|square|highlight|spotlight|point\s+(?:to|at|out)|arrow|laser|ripple|focus\s*dot|"
    r"annotate|draw\s+(?:again|dobara|dubara)|"
    r"draw\s+(?:a\s+|an\s+)?(?:circle|rectangle|rect|square|box|arrow|highlight|spotlight|label|line|ripple|laser)|"
    r"show\s+me\s+where|kahan\s+hai\s+(?:wo\s+|ye\s+)?(?:button|icon|option|setting|settings|link|error|tab|menu)|"
    r"(?:button|icon|error|option|setting|settings)\s+dikhao|"
    r"(?:circle|rectangle|rect|square|box|highlight|spotlight|point|arrow|laser|ripple)\s+(?:karo|kro|kar\s*do|kardo|kr\s*do|krdo|lagao|laga\s*do|lagado|banao|bnao)|"
    r"clear\s+(?:canvas|overlay|drawing|drawings)|(?:drawing|overlay|canvas)\s+(?:hatao|htao|hata\s*do|hta\s*do|clear|saaf))\b",
    re.IGNORECASE,
)

_HALLUCINATED_ACTION_RE = re.compile(
    r"(?:\b(ho\s+gay[aei]|kar\s+diy[ae]|kardiy[ae]|kar\s+di|kar\s+raha|kar\s+rahi|maar\s+diy[ae]|de\s+diy[ae]|"
    r"laga\s+diy[ae]|laga\s+di|hata\s+diy[ae]|hata\s+di|bana\s+diy[ae]|bana\s+di|bna\s+diy[ae]|"
    r"khol\s+diy[ae]|khol\s+di|khol\s+raha|khol\s+rahi|band\s+kar\s+diy[ae]|band\s+kar\s+di|band\s+kar\s+raha|"
    r"chala\s+diy[ae]|chala\s+raha|set\s+kar\s+diy[ae]|set\s+kar\s+raha|badha\s+diy[ae]|badha\s+raha|"
    r"kam\s+kar\s+diy[ae]|kam\s+kar\s+raha|mute\s+kar\s+diy[ae]|mute\s+kar\s+raha|"
    r"agentic\s+(?:brain\s+)?ko\s+(?:de|bhej)\s+rah[aei]|hand(?:ing)?\s+off\s+to\s+agentic|handoff\s+kar\s+rah[aei]|"
    r"live\s+(?:screen\s+)?vision\s+(?:off|on|band|chalu)\s+kar\s+diy[ae]|"
    r"save\s+(?:as\s+)?dialog\s+khol\s+rah[aei]|save\s+kar\s+(?:rah[aei]|diy[ae]|denge)|"
    r"type\s+kar|click\s+kar|draw\s+kar|circle\s+kar|highlight\s+kar|mark\s+kar|circled|highlighted|pointed|drawn|spotlighted|"
    r"clicked|clicking|typed|typing|pressed|pressing|scrolled|scrolling|"
    r"launched|launching|opening|opened|closing|closed|muted|muting|unmuted|unmuting|"
    r"switched|switching|navigating|submitted|locked|locking|saved|captured|capturing|"
    r"playing|done\s+bhai|done\s+sir)\b|"
    r"(?:हो\s+गय[ाेई]|कर\s+दिय[ाे]|कर\s+दी|कर\s+रह[ाेई]|लगा\s+दिय[ाे]|हटा\s+दिय[ाे]|बना\s+दिय[ाे]|"
    r"खोल\s+दिय[ाे]|खोल\s+रह[ाेई]|बंद\s+कर\s+दिय[ाे]|बंद\s+कर\s+रह[ाेई]|चला\s+दिय[ाे]|"
    r"बढ़ा\s+दिय[ाे]|कम\s+कर\s+दिय[ाे]|भेज\s+रह[ाेई]|handoff\s+कर\s+रह[ाेई]|done\s+भाई))",
    re.IGNORECASE,
)

_EXPLICIT_FAKE_EXECUTION_RE = re.compile(
    r"(?:\b(agentic\s+(?:brain\s+)?ko\s+(?:de|bhej)\s+rah[aei]|hand(?:ing)?\s+off\s+to\s+agentic|handoff\s+kar\s+rah[aei]|"
    r"live\s+(?:screen\s+)?vision\s+(?:off|on|band|chalu)\s+kar\s+diy[ae]|"
    r"save\s+(?:as\s+)?dialog\s+khol\s+rah[aei]|"
    r"(?:notepad|chrome|brave|vscode|spotify|calculator|paint|cmd|terminal)\s+(?:khol|band\s+kar)\s+(?:rah[aei]|diy[ae])|"
    r"(?:rectangle|circle|box|arrow|highlight|spotlight)\s+(?:draw|mark|laga|bana)\s+(?:kar\s+)?diy[ae]|"
    r"draw\s+kar\s+diy[ae]|mark\s+kar\s+diy[ae]|click\s+kar\s+diy[ae]|type\s+kar\s+diy[ae])\b|"
    r"(?:agentic\s+(?:brain\s+)?को\s+(?:दे|भेज)\s+रह[ाेई]|handoff\s+कर\s+रह[ाेई]|"
    r"live\s+(?:screen\s+)?vision\s+(?:off|on|बंद|चालू)\s+कर\s+दिय[ाे]|"
    r"save\s+(?:as\s+)?dialog\s+खोल\s+रह[ाेई]|"
    r"(?:notepad|chrome|brave|vscode|spotify|calculator|paint|cmd|terminal)\s+(?:खोल|बंद\s+कर)\s+(?:रह[ाेई]|दिय[ाे])|"
    r"(?:draw|mark|click|type)\s+कर\s+दिय[ाे]))",
    re.IGNORECASE,
)

_FAKE_ESCALATION_RE = re.compile(
    r"(?:\b(agentic\s+(?:brain\s+)?ko\s+(?:de|bhej)\s+rah[aei]|hand(?:ing)?\s+off\s+to\s+agentic|"
    r"handoff\s+kar\s+rah[aei]|fast\s+brain\s+ke\s+scope\s+se\s+bahar)\b|"
    r"(?:agentic\s+(?:brain\s+)?को\s+(?:दे|भेज)\s+रह[ाेई]|handoff\s+कर\s+रह[ाेई]|fast\s+brain\s+के\s+scope\s+से\s+बाहर))",
    re.IGNORECASE,
)

_STALLING_ACTION_RE = re.compile(
    r"(?:\b(let\s+me\s+(?:fix|click|try|do|tap|press|type|unstar|star|open|close|scroll|select|retry)|"
    r"i(?:'ll|\s+will)\s+(?:fix|click|try|do|tap|press|type|unstar|star|open|close|scroll|select|retry)|"
    r"missed\s+the\s+(?:coordinates|element|button|target)|"
    r"abhi\s+(?:kar|fix|click|unstar|star|type)\s+rah[aei]|"
    r"right\s+now\s*[.!]*$|ek\s+second\s+ruk(?:na|o)?|one\s+second\s*[.!]*$)\b|"
    r"(?:अभी\s+(?:कर|fix|click|unstar|star|type)\s+रह[ाेई]|एक\s+second\s+रुक(?:ना|ो)?))",
    re.IGNORECASE,
)

_LEAKED_INTERNAL_TAG_RE = re.compile(
    r"\[(?:ACTIVE_SCREEN|ACTIVE_SCREEN_CANVAS|UPDATED_SCREEN|LIVE_VISION_SCREEN|LIVE_VISION_PREV_FRAME|CLEAN_INTENT|OPEN_WINDOWS|TEXT_ONLY_GUI|SYSTEM(?:\s+CORRECTION)?|USER\s+MESSAGE|LIVE\s+FACTS)\][^\n]*",
    re.IGNORECASE,
)

_VISION_QUERY_RE = re.compile(
    r"(?:\b(?:what(?:'s|\s+is)\s+on\s+(?:my\s+|the\s+)?screen|look\s+at\s+(?:my\s+|the\s+)?screen|can\s+you\s+see\s+(?:my\s+|the\s+)?screen|"
    r"what\s+(?:do|can|are)\s+you\s+see(?:ing)?(?:\s+on\s+(?:my\s+|the\s+)?screen)?|"
    r"(?:analyze|analyse|inspect|describe|review|rate|critique|feedback\s+on|summarize|explain)\s+(?:(?:my|this|the|current|visible|open)\s+){0,2}(?:screen|page|website|site|webpage|web\s+page|ui|design|layout|interface|tab|window|chart|graph|error)|"
    r"how\s+(?:does|is)\s+(?:this\s+|the\s+|my\s+)?(?:ui|design|layout|page|screen|website|site|interface)(?:\s+look(?:ing)?)?|"
    r"read\s+(?:(?:my|this|the|visible|current)\s+){0,2}(?:screen|page|website|site|error)|"
    r"what(?:'s|\s+is)\s+this\s+error|what(?:'s|\s+is)\s+wrong\s+(?:here|on\s+(?:my\s+)?screen)|"
    r"screen\s+pe\s+kya|screen\s+par\s+kya|screen\s+dekh|screen\s+padh|screen\s+samjha|screen\s+bata|"
    r"tumhe\s+screen\s+dikh|screen\s+dikh\s+rah[ai]|kya\s+dikh\s+raha\s+hai|kya\s+dekh\s+(?:pa\s+)?rah[aei]|yahan\s+kya\s+likha|"
    r"(?:ye|yeh|is)\s+(?:kya\s+)?error|error\s+(?:kya|kyun|samjha|bata)|"
    r"(?:(?:ye|yeh|is)\s+)?(?:ui|design|layout|page|website|site|webpage|chart|graph|tab|window)\s+(?:ko\s+)?(?:kaisa|kaisi|samjha|bata|summary|analyze|analyse|review|describe|explain|dekh|padh)|"
    r"abhi\s+jo\s+(?:error|popup|message)\s+aaya)\b)",
    re.IGNORECASE,
)

_VISION_PREV_FRAME_RE = re.compile(
    r"\b(abhi\s+jo|just\s+(?:popped|appeared|disappeared|flashed|changed)|gayab\s+ho\s+gaya|"
    r"kya\s+badla|what\s+changed|pehle\s+kya\s+tha|before\s+this)\b",
    re.IGNORECASE,
)


def _has_degenerate_output(text: str) -> bool:
    raw = str(text or "")
    if not raw:
        return False
    if _LEAKED_INTERNAL_TAG_RE.search(raw):
        return True
    counts: Dict[str, int] = {}
    for line in raw.splitlines():
        norm = re.sub(r"\s+", " ", line).strip().lower()
        if len(norm) >= 16:
            counts[norm] = counts.get(norm, 0) + 1
            if counts[norm] >= 3:
                return True
    return False


def _sanitize_fast_reply(text: str) -> str:
    raw = str(text or "")
    if not raw:
        return ""
    cleaned = _LEAKED_INTERNAL_TAG_RE.sub("", raw)
    out_lines = []
    seen_counts: Dict[str, int] = {}
    for line in cleaned.splitlines():
        norm = re.sub(r"\s+", " ", line).strip().lower()
        if len(norm) >= 16:
            c = seen_counts.get(norm, 0) + 1
            seen_counts[norm] = c
            if c >= 2:
                continue
        out_lines.append(line.rstrip())
    merged = "\n".join(out_lines).strip()
    merged = re.sub(r"\n{3,}", "\n\n", merged)
    return merged

_ACTION_INTENT_RE = re.compile(
    r"\b(open|launch|start|close|quit|exit|kholo|khol\s*do|khol\s*ke|khol\s*kar|band\s*k(?:a)?r(?:o|do)?|"
    r"save|live\s+vision|screen\s+vision|"
    r"volume|awaaz|sound|mute|unmute|brightness|screenshot|lock\s*(?:pc|screen|laptop|computer)|"
    r"sleep\s*(?:pc|laptop|computer)|play|chalao|bajao|youtube|weather|mausam|temperature|"
    r"live\s+score|match\s+score|price|latest\s+news|breaking\s+news)\b",
    re.IGNORECASE,
)

_GUI_FOLLOWUP_RE = re.compile(
    r"\b(again|dobara|dubara|phir\s+se|fir\s+se|same|wahi|wohi|uspe|us\s+pe|usme|us\s+mein|uski|iska|it|that)\b",
    re.IGNORECASE,
)

_APP_LAUNCH_FIRST_RE = re.compile(
    r"^\s*(?:(?:jarvis|bhai|bro|sir|boss|hey|please|plz|zara|ek\s+kaam\s+k(?:a)?r(?:o|na)?|ki)\b[\s,!.:-]*)*"
    r"(?:(?:open|launch|start|kholo|khol\s*do|khol\s*ke|khol\s*kar|kholkar)\s+"
    r"(?!(?:new\s+tab|tab|link|this|that|it|menu|button|video|result|first|second|third|dropdown|popup|ye|wo)\b)"
    r"[a-z0-9_. -]{2,32}?\s+(?:and|aur|then|phir|fir|ke|kar|karke|pe|par|mein|me)\b|"
    r"(?!(?:new\s+tab|tab|link|this|that|it|menu|button|video|result|first|second|third|dropdown|popup|ye|wo|is|us|yahan)\b)"
    r"[a-z0-9_. -]{2,32}?\s+(?:(?:open|launch|start)\s+k(?:a)?r(?:ke|kar)|khol\s*(?:ke|kar)|kholkar|"
    r"(?:open|launch|start|kholo|khol)\s*(?:k(?:a)?r(?:o|do)?|do)?\s+"
    r"(?:and|aur|then|phir|fir|uske|usme|us\s+mein|us\s+ke|pe|par|mein|me))\b)",
    re.IGNORECASE,
)

_FAST_TEXT_ONLY_NOTICE = (
    "[TEXT_ONLY_GUI] Active model is text-only (no screenshot attached). "
    "Rely strictly on element_id + expected_text from Detected Elements, states, zones, and keyboard shortcuts. "
    "Do NOT guess raw x,y coordinates. Call gui(action='re_observe', ocr='on') if a target label is missing."
)

_STALE_ELEMENTS_RE = re.compile(
    r"(Detected Elements \(\d+[^\n]*\):)\n.*",
    re.DOTALL,
)

_TOOL_NAME_ALIASES = {
    "gui": "gui",
    "fastgui": "gui",
    "fast_gui": "gui",
    "fast_gui_controller": "gui",
    "guicontroller": "gui",
    "gui_controller": "gui",
    "screendraw": "screen_draw",
    "screen_draw": "screen_draw",
    "draw": "screen_draw",
    "screencanvas": "screen_draw",
    "screen_canvas": "screen_draw",
    "systemcontroller": "system_controller",
    "system_controller": "system_controller",
    "quickwebsearch": "quick_web_search",
    "quick_web_search": "quick_web_search",
    "escalatetoagentic": "escalate_to_agentic",
    "escalate_to_agentic": "escalate_to_agentic",
}


def _build_provider_pool() -> List[Tuple[Any, str, str, str]]:
    pool: List[Tuple[Any, str, str, str]] = []
    seen = set()

    candidates = [
        ("fast", FAST_BRAIN_API_KEY, FAST_BRAIN_ENDPOINT, FAST_BRAIN_MODEL, 18.0),
        ("primary", PRIMARY_API_KEY, PRIMARY_BASE_URL, PRIMARY_MODEL, 18.0),
        ("fallback", FALLBACK_API_KEY, FALLBACK_BASE_URL, FALLBACK_MODEL, 18.0),
    ]

    for label, api_key, base_url, model, timeout_s in candidates:
        if not api_key or not base_url or not model:
            continue
        norm_url = str(base_url).rstrip("/")
        key = (norm_url.lower(), str(model).strip().lower())
        if key in seen:
            continue
        seen.add(key)
        try:
            client = openai.OpenAI(
                api_key=api_key,
                base_url=norm_url,
                timeout=timeout_s,
                max_retries=0,
            )
            pool.append((client, norm_url, str(model).strip(), label))
        except Exception as e:
            logger.warning(f"Failed initializing Fast Brain provider '{label}': {e}")

    return pool


_PROVIDER_POOL = _build_provider_pool()
fast_client = _PROVIDER_POOL[0][0] if _PROVIDER_POOL else None


def is_live_vision_query(command: str) -> bool:
    if not LIVE_VISION_ENABLED:
        return False
    cmd = command or ""
    if "http://" in cmd.lower() or "https://" in cmd.lower():
        return False
    return bool(_VISION_QUERY_RE.search(cmd))


def _wants_previous_vision_frame(command: str) -> bool:
    return bool(_VISION_PREV_FRAME_RE.search(command or ""))


def _get_ordered_vision_providers() -> List[Tuple[Any, str, str, str]]:
    if not _PROVIDER_POOL:
        return []
    fast_specs = [spec for spec in _PROVIDER_POOL if spec[3] == "fast"]
    if not fast_specs:
        return []
    with _STATE_LOCK:
        return [
            spec for spec in fast_specs
            if _provider_key(spec[1], spec[2]) not in _VISION_UNSUPPORTED_KEYS
        ]


def has_vision_provider() -> bool:
    return bool(_get_ordered_vision_providers())


def _expire_live_vision_aura() -> None:
    global _LIVE_VISION_UNTIL, _LIVE_VISION_AURA_TIMER
    expired = False
    with _STATE_LOCK:
        if time.monotonic() >= _LIVE_VISION_UNTIL:
            _LIVE_VISION_UNTIL = 0.0
            _LIVE_VISION_AURA_TIMER = None
            expired = True
    if expired:
        try:
            from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground
            sync_gui_aura_for_foreground(active=False, owner="live_vision")
        except Exception:
            pass


def is_live_vision_active() -> bool:
    if not LIVE_VISION_ENABLED:
        return False
    with _STATE_LOCK:
        return time.monotonic() < _LIVE_VISION_UNTIL


def set_live_vision_mode(enabled: bool, ttl_seconds: Optional[float] = None) -> Tuple[bool, str]:
    global _LIVE_VISION_UNTIL, _LIVE_VISION_AURA_TIMER
    if enabled:
        if not LIVE_VISION_ENABLED:
            return False, "disabled"
        if not has_vision_provider():
            return False, "no_provider"
        ttl = float(ttl_seconds or LIVE_VISION_TTL_SECONDS)
        with _STATE_LOCK:
            if _LIVE_VISION_AURA_TIMER is not None:
                try:
                    _LIVE_VISION_AURA_TIMER.cancel()
                except Exception:
                    pass
            _LIVE_VISION_UNTIL = time.monotonic() + ttl
            t = threading.Timer(ttl + 0.5, _expire_live_vision_aura)
            t.daemon = True
            t.start()
            _LIVE_VISION_AURA_TIMER = t
        try:
            from tools.SystemTools.GuiTools import prewarm_vision_frame, sync_gui_aura_for_foreground
            prewarm_vision_frame(async_run=True)
            sync_gui_aura_for_foreground(active=True, mode="search", owner="live_vision", scope="full")
        except Exception:
            pass
        logger.info(f"Live Screen Vision Co-Pilot ENABLED (ttl={int(ttl)}s).")
        return True, "on"

    with _STATE_LOCK:
        _LIVE_VISION_UNTIL = 0.0
        if _LIVE_VISION_AURA_TIMER is not None:
            try:
                _LIVE_VISION_AURA_TIMER.cancel()
            except Exception:
                pass
            _LIVE_VISION_AURA_TIMER = None
    try:
        from tools.SystemTools.GuiTools import sync_gui_aura_for_foreground, clear_vision_frame_buffer
        sync_gui_aura_for_foreground(active=False, owner="live_vision")
        clear_vision_frame_buffer()
    except Exception:
        pass
    logger.info("Live Screen Vision Co-Pilot DISABLED.")
    return True, "off"


def refresh_live_vision_ttl() -> None:
    global _LIVE_VISION_UNTIL, _LIVE_VISION_AURA_TIMER
    if not LIVE_VISION_ENABLED:
        return
    ttl = float(LIVE_VISION_TTL_SECONDS)
    with _STATE_LOCK:
        if time.monotonic() >= _LIVE_VISION_UNTIL:
            return
        if _LIVE_VISION_AURA_TIMER is not None:
            try:
                _LIVE_VISION_AURA_TIMER.cancel()
            except Exception:
                pass
        _LIVE_VISION_UNTIL = time.monotonic() + ttl
        t = threading.Timer(ttl + 0.5, _expire_live_vision_aura)
        t.daemon = True
        t.start()
        _LIVE_VISION_AURA_TIMER = t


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
        "priority": "high",
    }
    base.update(kwargs)
    return base


def clean_json_string(raw_text: str) -> str:
    json_match = re.search(r'(\{.*\})', raw_text, re.DOTALL)
    if json_match:
        return json_match.group(1).strip()
    return re.sub(r'^```json\n|```$', '', raw_text, flags=re.MULTILINE).strip()


def build_fast_brain_context(
    memory_instance=None,
    ephemeral: dict = None,
    current_command: str = "",
    is_proactive_reveal: bool = False,
) -> str:
    if memory_instance and hasattr(memory_instance, "get_ephemeral_context"):
        try:
            ephemeral_block = memory_instance.get_ephemeral_context(
                mode="fast",
                current_command=current_command,
                is_proactive_reveal=is_proactive_reveal,
            )
        except TypeError:
            ephemeral_block = memory_instance.get_ephemeral_context(
                mode="fast",
                current_command=current_command,
            )
        if ephemeral_block:
            return ephemeral_block.strip()

    now_str = datetime.now().strftime("%A, %d %B %Y | %I:%M %p")
    return f"[IDENTITY] User Name: {USER_NAME}\n[RUNTIME] Time: {now_str}"


def _normalize_fast_tool_name(name: str) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"[\s\-]+", "", raw).lower()
    if compact in _TOOL_NAME_ALIASES:
        return _TOOL_NAME_ALIASES[compact]
    no_under = compact.replace("_", "")
    if no_under in _TOOL_NAME_ALIASES:
        return _TOOL_NAME_ALIASES[no_under]
    return raw


def _provider_key(endpoint: str, model: str) -> Tuple[str, str]:
    return (str(endpoint).rstrip("/").lower(), str(model).strip().lower())


def _mark_provider_cooldown(endpoint: str, model: str, seconds: float = _PROVIDER_COOLDOWN_SECONDS) -> None:
    key = _provider_key(endpoint, model)
    with _STATE_LOCK:
        _PROVIDER_COOLDOWN_UNTIL[key] = time.monotonic() + float(seconds)


def mark_provider_cooldown(endpoint: str, model: str, seconds: float = _PROVIDER_COOLDOWN_SECONDS) -> None:
    _mark_provider_cooldown(endpoint, model, seconds)


def is_provider_in_cooldown(endpoint: str, model: str) -> bool:
    key = _provider_key(endpoint, model)
    with _STATE_LOCK:
        until = _PROVIDER_COOLDOWN_UNTIL.get(key, 0.0)
    return time.monotonic() < until


def _is_billing_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    return any(
        m in low
        for m in (
            "402",
            "payment required",
            "daily token limit",
            "trial_expired",
            "trial has expired",
            "insufficient_quota",
            "insufficient_balance",
            "credit balance",
            "billing",
        )
    )


def _get_ordered_providers() -> List[Tuple[Any, str, str, str]]:
    if not _PROVIDER_POOL:
        return []
    now = time.monotonic()
    healthy = []
    cooling = []
    with _STATE_LOCK:
        for spec in _PROVIDER_POOL:
            until = _PROVIDER_COOLDOWN_UNTIL.get(_provider_key(spec[1], spec[2]), 0.0)
            if now < until:
                cooling.append((until, spec))
            else:
                healthy.append(spec)
    cooling.sort(key=lambda item: item[0])
    return healthy + [spec for _, spec in cooling]


def _can_use_fast_vision(endpoint: Optional[str] = None, model: Optional[str] = None) -> bool:
    if FAST_GUI_VISION_MODE == "off":
        return False
    if endpoint is None or model is None:
        ordered = _get_ordered_providers()
        if not ordered:
            return False
        endpoint, model = ordered[0][1], ordered[0][2]
    with _STATE_LOCK:
        return _provider_key(endpoint, model) not in _VISION_UNSUPPORTED_KEYS


def _mark_fast_vision_unsupported(endpoint: str, model: str, force: bool = False) -> None:
    if FAST_GUI_VISION_MODE == "on" and not force:
        return
    with _STATE_LOCK:
        _VISION_UNSUPPORTED_KEYS.add(_provider_key(endpoint, model))


def _is_vision_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    markers = (
        "image_url",
        "does not support image",
        "does not support vision",
        "vision is not supported",
        "multimodal",
        "cannot read image",
        "invalid content type",
        "content must be a string",
        "expected string",
        "unsupported image",
    )
    return any(m in low for m in markers)


def _is_thinking_param_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    markers = (
        "reasoning",
        "thinking",
        "chat_template_kwargs",
        "extra_body",
        "unrecognized",
        "unknown field",
        "unknown parameter",
        "not permitted",
        "unexpected keyword",
    )
    return any(m in low for m in markers)


def _is_tool_validation_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    markers = (
        "tool call validation failed",
        "was not in request.tools",
        "failed to call a function",
        "tool_use_failed",
        "invalid function",
        "unknown tool",
    )
    return any(m in low for m in markers)


def _is_failover_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    markers = (
        "429",
        "rate limit",
        "rate_limit",
        "too many requests",
        "quota",
        "resource_exhausted",
        "500",
        "502",
        "503",
        "504",
        "402",
        "timed out",
        "timeout",
        "connection",
        "incomplete chunked read",
        "remoteprotocolerror",
        "peer closed",
        "overloaded",
    )
    return any(m in low for m in markers)


def _get_thinking_extra_body(endpoint: str, model: str) -> Optional[dict]:
    if FAST_BRAIN_THINKING_ENABLED:
        return None
    key = _provider_key(endpoint, model)
    with _STATE_LOCK:
        if key in _THINKING_UNSUPPORTED_KEYS:
            return None

    endpoint_l = str(endpoint or "").lower()
    model_l = str(model or "").lower()

    if "generativelanguage.googleapis.com" in endpoint_l:
        return {"google": {"thinking_config": {"thinking_budget": 0}}}
    if "openrouter.ai" in endpoint_l:
        return {"reasoning": {"effort": "none", "exclude": True}}
    if "api.groq.com" in endpoint_l:
        if "qwen" in model_l:
            return {"reasoning_effort": "none"}
        if "gpt-oss" in model_l:
            return {"reasoning_effort": "low"}
        return None
    if any(tag in model_l for tag in ("gemma-4", "gemma4", "qwen3", "qwen-3", "qwen4", "qwen-4", "deepseek", "minicpm")):
        return {"chat_template_kwargs": {"enable_thinking": False}}
    return None


def _needs_screen_context(command: str) -> bool:
    if not FAST_GUI_ENABLED:
        return False
    return bool(_SCREEN_NEED_RE.search(command or ""))


def _is_app_launch_first(command: str) -> bool:
    return bool(_APP_LAUNCH_FIRST_RE.search(command or ""))


def _needs_action_tool(command: str) -> bool:
    return bool(_ACTION_INTENT_RE.search(command or ""))


def _strip_images_from_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            text_parts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            merged = "\n".join(p for p in text_parts if p).strip() or "Continue using the text element list."
            if "[TEXT_ONLY_GUI]" not in merged and ("[ACTIVE_SCREEN]" in merged or "[UPDATED_SCREEN]" in merged):
                merged = f"{merged}\n{_FAST_TEXT_ONLY_NOTICE}"
            new_msg = dict(msg)
            new_msg["content"] = merged
            cleaned.append(new_msg)
        else:
            cleaned.append(msg)
    return cleaned


def _compress_stale_fast_tool_messages(messages: List[Dict[str, Any]]) -> None:
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "tool" and isinstance(content, str) and "Detected Elements (" in content:
            msg["content"] = _STALE_ELEMENTS_RE.sub(
                r"\1 [previous screen elements collapsed — use latest screen]",
                content,
            )
        elif role == "user" and isinstance(content, list):
            text_parts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            merged = "\n".join(p for p in text_parts if p).strip()
            if "[ACTIVE_SCREEN]" in merged or "[UPDATED_SCREEN]" in merged:
                merged = _STALE_ELEMENTS_RE.sub(
                    r"\1 [previous screen elements collapsed — use latest screen]",
                    merged,
                )
                msg["content"] = merged
        elif role == "user" and isinstance(content, str) and "[ACTIVE_SCREEN]" in content and "Detected Elements (" in content:
            msg["content"] = _STALE_ELEMENTS_RE.sub(
                r"\1 [previous screen elements collapsed — use latest screen]",
                content,
            )


def _build_fast_draw_tool() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "screen_draw",
            "description": (
                "Draw fast 1-shot click-through visual pointers on screen (circle, box, arrow, highlight, "
                "spotlight, label, ripple, laser, focus_dot) or clear drawings. "
                "Prefer element_id + expected_text from [ACTIVE_SCREEN] for 1-pixel anchoring, or coord_mode='norm' (0-1000) "
                "when pointing visually on [LIVE_VISION_SCREEN]. Max 5 items; auto-fades in ~14s. "
                "For diagrams, SVGs, cards, widgets, timers, scoreboards, or restyling, call escalate_to_agentic."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "'draw' or 'clear'.",
                    },
                    "coord_mode": {
                        "type": "string",
                        "description": "'px' (default for element_id) or 'norm' (0-1000 normalized screen space for visual coords).",
                    },
                    "clear_first": {
                        "type": "boolean",
                        "description": "Clear previous canvas items before drawing.",
                    },
                    "keep_existing": {
                        "type": "boolean",
                        "description": "Set true to add new pointers without replacing previous fast_draw items.",
                    },
                    "ttl_seconds": {
                        "type": "number",
                        "description": "Optional auto-fade duration in seconds (default 14, max 60).",
                    },
                    "stagger_ms": {
                        "type": "number",
                        "description": "Optional stagger delay in ms between items (e.g. 60).",
                    },
                    "items": {
                        "type": "array",
                        "description": "1 to 5 visual annotation items.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "description": "One of: 'circle', 'box', 'arrow', 'highlight', 'spotlight', 'label', 'ripple', 'laser', 'focus_dot'.",
                                },
                                "element_id": {"type": "integer"},
                                "expected_text": {"type": "string"},
                                "from_element_id": {"type": "integer"},
                                "to_element_id": {"type": "integer"},
                                "x": {"type": "number"},
                                "y": {"type": "number"},
                                "w": {"type": "number"},
                                "h": {"type": "number"},
                                "r": {"type": "number"},
                                "from_x": {"type": "number"},
                                "from_y": {"type": "number"},
                                "to_x": {"type": "number"},
                                "to_y": {"type": "number"},
                                "anchor": {"type": "string"},
                                "color": {"type": "string", "description": "e.g. 'cyan', 'violet', 'amber', 'coral', 'mint', or hex."},
                                "label": {"type": "string"},
                                "text": {"type": "string"},
                                "pulse": {"type": "boolean"},
                                "ripple": {"type": "boolean"},
                            },
                            "required": ["type"],
                        },
                    },
                    "is_final": {
                        "type": "boolean",
                        "description": "Default true. Speaks agent_reply immediately after drawing.",
                    },
                    "agent_reply": {
                        "type": "string",
                        "description": "Crisp reply starting with one emotion tag (e.g. '[cheerful] Settings button circle कर दिया।').",
                    },
                },
                "required": ["action"],
            },
        },
    }


def _build_fast_brain_tools() -> list:
    tools = [
        {
            "type": "function",
            "function": {
                "name": "system_controller",
                "description": "Control system hardware (volume, brightness, lock, sleep, screenshot) or open/close desktop apps, open URLs, and play YouTube.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "Crisp reply starting with one emotion tag (e.g., '[cheerful] Chrome खोल रहा हूँ।').",
                        },
                        "is_final": {
                            "type": "boolean",
                            "description": "Default true. Set false only if you need to run gui on the newly opened app in the next step.",
                        },
                        "apps_to_open": {"type": "array", "items": {"type": "string"}},
                        "apps_to_close": {"type": "array", "items": {"type": "string"}},
                        "urls_to_open": {"type": "array", "items": {"type": "string"}},
                        "youtube_play": {"type": "string"},
                        "volume": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'set', 'increase', 'decrease', 'mute', 'unmute'"},
                                "value": {"type": "integer"},
                            },
                        },
                        "brightness": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'set', 'increase', 'decrease'"},
                                "value": {"type": "integer"},
                            },
                        },
                        "system_action": {"type": "string", "description": "'lock', 'sleep', 'screenshot'"},
                        "live_vision": {"type": "string", "description": "'on' or 'off' to enable or disable Live Screen Vision mode."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "quick_web_search",
                "description": "Use ONLY for simple real-time facts like current weather, live sports scores, stock/crypto prices, or breaking news headlines.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "Short acknowledgment (e.g., '[focused] एक second, weather check कर रहा हूँ...').",
                        },
                        "query": {
                            "type": "string",
                            "description": "Clean concise search keywords.",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "escalate_to_agentic",
                "description": f"Hand off the command to Agentic Brain for coding, files, terminal, email, WhatsApp, Telegram, memory recall, calendar, image gen/analysis, mobile control, deep research, installers, or workflows exceeding {FAST_GUI_MAX_STEPS} fast UI steps. Keep main text EMPTY and call ALONE.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_reply": {
                            "type": "string",
                            "description": "Brief one-line acknowledgment starting with one emotion tag.",
                        },
                        "reason": {
                            "type": "string",
                            "description": "Internal one-line reason for logging.",
                        },
                    },
                    "required": ["agent_reply"],
                },
            },
        },
    ]

    if FAST_GUI_ENABLED:
        tools.insert(
            1,
            {
                "type": "function",
                "function": {
                    "name": "gui",
                    "description": (
                        f"Execute fast 1-{FAST_GUI_MAX_STEPS} step UI actions on the active desktop/browser window. "
                        "If no target app is focused, call focus_window first using [OPEN_WINDOWS]. "
                        "Use element_id + expected_text directly from [ACTIVE_SCREEN]. "
                        "Set is_final=true whenever this call finishes the user's goal so post-scan is skipped."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "description": (
                                    "One of: 'click_by_id', 'double_click_by_id', 'right_click_by_id', "
                                    "'click', 'double_click', 'right_click', 'type', 'press_key', 'hotkey', "
                                    "'scroll_down', 'scroll_up', 'focus_window', 'list_windows', "
                                    "'sequence', 'wait', 're_observe'."
                                ),
                            },
                            "element_id": {"type": "integer", "description": "Numbered element ID from [ACTIVE_SCREEN]."},
                            "expected_text": {"type": "string", "description": "Exact label text of element_id for safety and auto-recovery."},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "text": {"type": "string", "description": "Text to type for action='type'."},
                            "clear_first": {"type": "boolean", "description": "Select all and clear field before typing."},
                            "press_enter": {"type": "boolean", "description": "Press Enter right after typing."},
                            "key": {"type": "string", "description": "Single key for press_key (e.g., 'enter', 'esc', 'tab', 'f5')."},
                            "keys": {"type": "array", "items": {"type": "string"}, "description": "Keys for hotkey (e.g., ['ctrl', 'l'])."},
                            "scroll_amount": {"type": "integer"},
                            "window_title": {"type": "string", "description": "Partial window title or process name for focus_window."},
                            "maximize": {"type": "boolean"},
                            "wait_seconds": {"type": "number"},
                            "scope": {"type": "string", "description": "'auto', 'window', or 'full'."},
                            "ocr": {"type": "string", "description": "'auto', 'on', or 'off'."},
                            "steps": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "action": {"type": "string"},
                                        "element_id": {"type": "integer"},
                                        "expected_text": {"type": "string"},
                                        "x": {"type": "integer"},
                                        "y": {"type": "integer"},
                                        "text": {"type": "string"},
                                        "clear_first": {"type": "boolean"},
                                        "press_enter": {"type": "boolean"},
                                        "key": {"type": "string"},
                                        "keys": {"type": "array", "items": {"type": "string"}},
                                        "scroll_amount": {"type": "integer"},
                                        "wait_seconds": {"type": "number"},
                                        "window_title": {"type": "string"},
                                    },
                                    "required": ["action"],
                                },
                                "description": "2-5 deterministic micro-steps for action='sequence'.",
                            },
                            "confirmed_risky": {
                                "type": "boolean",
                                "description": "Default false. Set true ONLY after SAFETY_BRAKE fired and the user explicitly confirmed the risky action.",
                            },
                            "is_final": {
                                "type": "boolean",
                                "description": "Set true when this action completes the user's request; false if another UI step is needed.",
                            },
                            "agent_reply": {
                                "type": "string",
                                "description": "Crisp reply starting with one emotion tag (spoken immediately when is_final=true).",
                            },
                        },
                        "required": ["action"],
                    },
                },
            },
        )

    tools.append(_build_fast_draw_tool())
    return tools


def _extract_non_stream_response(completion) -> Tuple[str, Dict[int, Dict[str, str]]]:
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return "", {}
    msg = getattr(choices[0], "message", None)
    if msg is None:
        return "", {}

    text = str(getattr(msg, "content", None) or "")
    tool_calls_map: Dict[int, Dict[str, str]] = {}
    raw_tcs = getattr(msg, "tool_calls", None) or []
    for idx, tc in enumerate(raw_tcs):
        fn = getattr(tc, "function", None)
        if fn is None:
            continue
        raw_args = getattr(fn, "arguments", "")
        if isinstance(raw_args, dict):
            args_str = json.dumps(raw_args)
        else:
            args_str = str(raw_args or "")
        tool_calls_map[idx] = {
            "id": str(getattr(tc, "id", "") or f"fast_call_{idx}"),
            "name": _normalize_fast_tool_name(getattr(fn, "name", "")),
            "arguments": args_str,
        }
    return text, tool_calls_map


def _has_incomplete_emotion_tag(text: str) -> bool:
    stripped = str(text or "").lstrip()
    if not stripped.startswith("["):
        return False
    return ("]" not in stripped) and (len(stripped) < 28)


def _stream_completion(
    completion,
    is_remote_silent: bool = False,
    allow_live_popup: bool = True,
    reply_prefix: str = "",
    check_abort: bool = False,
    tts_stream=None,
) -> Tuple[str, Dict[int, Dict[str, str]], bool]:
    buffer = ""
    tool_calls_map: Dict[int, Dict[str, str]] = {}
    last_ui_update = time.time()
    aborted = False
    active_tts = tts_stream

    if check_abort:
        from tools.SystemTools.GuiTools import is_fast_gui_aborted
    else:
        is_fast_gui_aborted = None

    for chunk in completion:
        if is_fast_gui_aborted is not None and is_fast_gui_aborted():
            aborted = True
            if active_tts is not None:
                active_tts.cancel()
                active_tts = None
            try:
                if hasattr(completion, "close"):
                    completion.close()
            except Exception:
                pass
            break

        if not chunk.choices:
            continue

        delta = chunk.choices[0].delta

        if delta.tool_calls:
            if active_tts is not None:
                active_tts.cancel()
                active_tts = None
            for tc in delta.tool_calls:
                idx = tc.index
                if idx not in tool_calls_map:
                    tool_calls_map[idx] = {"id": "", "name": "", "arguments": ""}
                if getattr(tc, "id", None) and not tool_calls_map[idx]["id"]:
                    tool_calls_map[idx]["id"] = str(tc.id)
                if tc.function:
                    if tc.function.name and not tool_calls_map[idx]["name"]:
                        tool_calls_map[idx]["name"] = tc.function.name
                    if tc.function.arguments:
                        tool_calls_map[idx]["arguments"] += tc.function.arguments

        if delta.content:
            buffer += delta.content
            if _has_degenerate_output(buffer) and not tool_calls_map:
                if active_tts is not None:
                    active_tts.cancel()
                    active_tts = None
                try:
                    if hasattr(completion, "close"):
                        completion.close()
                except Exception:
                    pass
                break
            if active_tts is not None and not tool_calls_map:
                active_tts.push_token(delta.content)
            if not is_remote_silent and allow_live_popup:
                display_text = f"{reply_prefix}\n\n{buffer}" if reply_prefix else buffer
                if not _has_incomplete_emotion_tag(display_text):
                    now = time.time()
                    if (now - last_ui_update) >= 0.075 or len(buffer) < 16:
                        safe_display = _sanitize_fast_reply(display_text)
                        if safe_display:
                            update_fast_reply(safe_display, streaming=True)
                        last_ui_update = now

    for tc in tool_calls_map.values():
        if tc.get("name"):
            tc["name"] = _normalize_fast_tool_name(tc["name"])

    return buffer, tool_calls_map, aborted


def _is_tools_unsupported_error(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    markers = (
        "does not support tools",
        "tool use is not supported",
        "function calling is not supported",
        "tools are not supported",
        "unsupported parameter: tools",
        "no endpoints found that support tool use",
    )
    return any(m in low for m in markers)


def _invoke_fast_llm(
    messages: List[Dict[str, Any]],
    tools: Optional[list] = None,
    temperature: float = 0.3,
    max_tokens: Optional[int] = FAST_BRAIN_MAX_TOKENS,
    use_stream: bool = True,
    is_remote_silent: bool = False,
    allow_live_popup: bool = True,
    reply_prefix: str = "",
    check_abort: bool = False,
    tool_choice: str = "auto",
    prefer_vision_pool: bool = False,
    tts_stream=None,
) -> Tuple[str, Dict[int, Dict[str, str]], bool]:
    if prefer_vision_pool:
        ordered_specs = _get_ordered_vision_providers()
        if not ordered_specs:
            raise _FastVisionUnsupportedError(FAST_MODEL)
    else:
        ordered_specs = _get_ordered_providers()
    if not ordered_specs:
        raise RuntimeError("No Fast Brain provider client configured.")

    if check_abort:
        from tools.SystemTools.GuiTools import is_fast_gui_aborted
    else:
        is_fast_gui_aborted = None

    last_err = None
    total_specs = len(ordered_specs)

    for spec_idx, (client_obj, endpoint, model, label) in enumerate(ordered_specs):
        if is_fast_gui_aborted is not None and is_fast_gui_aborted():
            return "", {}, True

        working_messages = messages
        if not prefer_vision_pool and not _can_use_fast_vision(endpoint, model) and any(isinstance(m.get("content"), list) for m in working_messages):
            working_messages = _strip_images_from_messages(working_messages)

        endpoint_l = endpoint.lower()
        supports_parallel_flag = ("api.groq.com" in endpoint_l) or ("api.openai.com" in endpoint_l)
        tool_retry_done = False
        active_tool_choice = tool_choice
        with _STATE_LOCK:
            allow_tools_for_spec = _provider_key(endpoint, model) not in _VISION_TOOLS_UNSUPPORTED_KEYS
        active_tools = tools if (tools is not None and (not prefer_vision_pool or allow_tools_for_spec)) else None

        for _ in range(3):
            if is_fast_gui_aborted is not None and is_fast_gui_aborted():
                return "", {}, True

            req_kwargs: Dict[str, Any] = {
                "model": model,
                "messages": working_messages,
                "temperature": 0.1 if tool_retry_done else temperature,
                "stream": use_stream,
            }
            if max_tokens is not None:
                req_kwargs["max_tokens"] = max_tokens
            if active_tools is not None:
                req_kwargs["tools"] = active_tools
                req_kwargs["tool_choice"] = active_tool_choice
                if supports_parallel_flag:
                    req_kwargs["parallel_tool_calls"] = True

            extra_body = _get_thinking_extra_body(endpoint, model)
            if extra_body:
                req_kwargs["extra_body"] = extra_body

            try:
                completion = client_obj.chat.completions.create(**req_kwargs)
                if use_stream:
                    text, tcs, aborted = _stream_completion(
                        completion,
                        is_remote_silent=is_remote_silent,
                        allow_live_popup=allow_live_popup,
                        reply_prefix=reply_prefix,
                        check_abort=check_abort,
                        tts_stream=tts_stream,
                    )
                    return text, tcs, aborted

                if is_fast_gui_aborted is not None and is_fast_gui_aborted():
                    return "", {}, True

                text, tcs = _extract_non_stream_response(completion)
                return text, tcs, False

            except Exception as e:
                if tts_stream is not None:
                    tts_stream.cancel()
                    tts_stream = None
                if is_fast_gui_aborted is not None and is_fast_gui_aborted():
                    return "", {}, True

                last_err = e
                err_str = str(e)

                if active_tool_choice != "auto" and ("tool_choice" in err_str.lower() or "required" in err_str.lower()):
                    active_tool_choice = "auto"
                    logger.info(f"Fast Brain ({model}) ignored tool_choice='{tool_choice}' — falling back to 'auto'.")
                    continue

                if extra_body and _is_thinking_param_error(err_str):
                    with _STATE_LOCK:
                        _THINKING_UNSUPPORTED_KEYS.add(_provider_key(endpoint, model))
                    logger.info(f"Fast Brain ({model}) ignored thinking override — retrying cleanly.")
                    continue

                if active_tools is not None and prefer_vision_pool and _is_tools_unsupported_error(err_str):
                    with _STATE_LOCK:
                        _VISION_TOOLS_UNSUPPORTED_KEYS.add(_provider_key(endpoint, model))
                    active_tools = None
                    logger.info(f"Vision provider ({model}) does not support tools — retrying direct visual answer.")
                    continue

                if _is_vision_error(err_str) and any(isinstance(m.get("content"), list) for m in working_messages):
                    _mark_fast_vision_unsupported(endpoint, model, force=prefer_vision_pool)
                    if prefer_vision_pool:
                        raise _FastVisionUnsupportedError(model)
                    working_messages = _strip_images_from_messages(working_messages)
                    logger.info(f"Fast Brain ({model}) is text-only — switched Fast GUI to text mode.")
                    continue

                if _is_tool_validation_error(err_str):
                    if spec_idx + 1 < total_specs:
                        next_model = ordered_specs[spec_idx + 1][2]
                        logger.warning(f"⚠️ Fast Brain ({model}) tool validation error — switching to {next_model}.")
                        break
                    if not tool_retry_done:
                        tool_retry_done = True
                        logger.warning(f"⚠️ Fast Brain ({model}) tool validation error — retrying with exact tool names.")
                        working_messages = list(working_messages) + [{
                            "role": "user",
                            "content": (
                                "[SYSTEM] Your previous tool call was rejected for invalid tool name or schema. "
                                "Use ONLY exact tool names: gui, screen_draw, system_controller, quick_web_search, escalate_to_agentic. Retry now."
                            ),
                        }]
                        continue
                    raise

                if _is_failover_error(err_str):
                    cd_sec = _BILLING_COOLDOWN_SECONDS if _is_billing_error(err_str) else _PROVIDER_COOLDOWN_SECONDS
                    _mark_provider_cooldown(endpoint, model, cd_sec)
                    if spec_idx + 1 < total_specs:
                        next_model = ordered_specs[spec_idx + 1][2]
                        logger.warning(
                            f"⚡ Fast Brain '{label}' ({model}) hit {err_str[:90]} (cooldown {int(cd_sec)}s) — instant failover to {next_model}."
                        )
                        break

                raise

    if last_err is not None:
        raise last_err
    raise RuntimeError("All Fast Brain providers failed.")


def _merge_unique_list(target: list, additions: list) -> None:
    existing = set(target)
    for item in additions:
        val = str(item or "").strip()
        if val and val not in existing:
            target.append(val)
            existing.add(val)


def _execute_system_controller_live(
    tool_args_str: str,
    result: dict,
    metadata_tracker: dict,
    memory_instance=None,
    ephemeral: Optional[dict] = None,
    is_remote_silent: bool = False,
) -> Tuple[Optional[str], str, bool]:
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
        return None, f"Error parsing system_controller arguments: {e}", True

    if not isinstance(args, dict):
        return None, "Error: system_controller arguments must be a JSON object.", True

    open_apps = args.get("apps_to_open") or []
    close_apps = args.get("apps_to_close") or []
    urls = args.get("urls_to_open") or []
    yt_play = str(args.get("youtube_play") or "").strip()
    vol = args.get("volume") or {}
    bright = args.get("brightness") or {}
    sys_act = str(args.get("system_action") or "").strip().lower()
    lv_act = str(args.get("live_vision") or "").strip().lower()
    is_final = bool(args.get("is_final", True))

    if isinstance(open_apps, list) and open_apps:
        _merge_unique_list(result["apps_to_open"], open_apps)
        _merge_unique_list(metadata_tracker["apps_opened"], open_apps)
    if isinstance(close_apps, list) and close_apps:
        _merge_unique_list(result["apps_to_close"], close_apps)
        _merge_unique_list(metadata_tracker["apps_closed"], close_apps)
    if isinstance(urls, list) and urls:
        _merge_unique_list(result["urls_to_open"], urls)
        metadata_tracker["system_events"].append(f"Opened URLs: {', '.join(str(u) for u in urls)}")
    if yt_play:
        result["youtube_play"] = yt_play
        metadata_tracker["system_events"].append(f"YouTube: {yt_play}")
    if isinstance(vol, dict) and vol:
        result["volume"] = vol
    if isinstance(bright, dict) and bright:
        result["brightness"] = bright
    if sys_act:
        result["system_action"] = sys_act
        metadata_tracker["system_events"].append(f"System Action: {sys_act}")

    exec_payload = dict(args)
    exec_payload.pop("agent_reply", None)
    exec_payload.pop("is_final", None)
    exec_payload.pop("live_vision", None)

    deferred_power_action = None
    if sys_act in ("lock", "sleep"):
        deferred_power_action = sys_act
        exec_payload.pop("system_action", None)
    elif sys_act == "screenshot":
        shot_name = f"jarvis_screenshot_{int(time.time())}.png"
        shot_full_path = os.path.join(tempfile.gettempdir(), shot_name)
        result["screenshot_filename"] = shot_name
        exec_payload["screenshot_filename"] = shot_name
        if shot_full_path not in metadata_tracker["files_touched"]:
            metadata_tracker["files_touched"].append(shot_full_path)
        if memory_instance and hasattr(memory_instance, "set_last_artifact"):
            memory_instance.set_last_artifact("last_screenshot", shot_full_path)
        elif isinstance(ephemeral, dict):
            ephemeral["last_screenshot"] = shot_full_path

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
    if lv_act in ("on", "off"):
        sys_parts.append(f"live vision {lv_act}")

    detail_preview = " · ".join(sys_parts) or "executing"
    if not is_remote_silent:
        update_fast_status("workspace", "System Control", detail_preview, aura=False)

    t_exec = time.perf_counter()
    obs_parts = []

    if lv_act in ("on", "off"):
        lv_ok, lv_status = set_live_vision_mode(lv_act == "on")
        if lv_ok:
            metadata_tracker["system_events"].append(f"Live Vision {'ON' if lv_act == 'on' else 'OFF'}")
            obs_parts.append(f"Live Vision turned {lv_act}.")
        else:
            obs_parts.append(f"Error: Live Vision unavailable ({lv_status}).")

    has_sync_payload = any(
        exec_payload.get(k)
        for k in ("apps_to_open", "apps_to_close", "urls_to_open", "youtube_play", "volume", "brightness", "system_action")
    )
    if has_sync_payload:
        from core.brain.executor import handle_system_controller
        obs_str = handle_system_controller(exec_payload)
        obs_parts.append(str(obs_str))

    if deferred_power_action:
        from tools.SystemTools.SystemTools import SystemController
        fn = SystemController.lock_pc if deferred_power_action == "lock" else SystemController.sleep_pc
        timer = threading.Timer(0.8, fn)
        timer.daemon = True
        timer.start()
        obs_parts.append(f"Scheduled PC {deferred_power_action} in 0.8s.")

    pending_save_apps = []
    if close_apps:
        try:
            from tools.OpenCloseApps.close_any import get_last_close_report
            pending_save_apps = list(get_last_close_report().get("pending_save") or [])
        except Exception:
            pending_save_apps = []

    elapsed = time.perf_counter() - t_exec
    detail_str = " · ".join(sys_parts) or "executed"
    agent_reply = str(args.get("agent_reply") or "").strip()
    if pending_save_apps:
        p_str = ", ".join(pending_save_apps)
        obs_parts.append(f"Close requested for {p_str}, but it is still open waiting on an unsaved changes dialog.")
        agent_reply = f"[calm] {p_str} में unsaved changes हैं — Save या Don't Save dialog खुल गया है, बताओ क्या click करूँ?"
    observation = " | ".join(obs_parts) if obs_parts else f"Executed: {detail_str}"
    obs_low = observation.strip().lower()
    is_err = (
        obs_low.startswith("error")
        or obs_low.startswith("observation: error")
        or obs_low.startswith("observation: [error]")
    )
    terminal_ui.show_tool_event(
        "system_controller",
        detail_str,
        status="error" if is_err else "ok",
        duration_s=elapsed,
        error_detail=observation[:140] if is_err else "",
    )
    logger.info(f"{'❌' if is_err else '✅'} system_controller live executed ({elapsed:.2f}s) | {detail_str}")
    return (agent_reply if agent_reply else None), observation, is_final


def _handle_quick_web_search(
    tool_args_str: str,
    raw_command: str,
    runtime_context: str = "",
    recent_messages: Optional[List[Dict[str, str]]] = None,
    reply_prefix: str = "",
    is_remote_silent: bool = False,
    mute_voice: bool = False,
    can_stream_tts: bool = False,
) -> Tuple[str, bool, bool]:
    try:
        args = json.loads(tool_args_str)
    except Exception as e:
        logger.error(f"❌ Failed to parse quick_web_search arguments: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry bhai, search request parse nahi ho payi.", False, False

    query = str(args.get("query") or "").strip()

    if not query:
        logger.warning("⚠️ quick_web_search invoked with empty query")
        return "[sad] Sorry bhai, search query empty tha.", False, False

    t_search = time.perf_counter()
    logger.info(f"🔍 Quick web search initiated | query='{query}'")
    terminal_ui.show_tool_event("quick_web_search", query, status="running")
    if not is_remote_silent:
        update_fast_status("search", "Quick Search", query[:64], aura=False)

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
        return "[sad] Sorry bhai, abhi live data fetch karne mein dikkat aa rahi hai.", False, False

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
            return "[sad] Bhai, TAVILY_API_KEY missing hai .env mein. https://tavily.com se free key add karke Jarvis restart karo.", False, False
        return "[sad] Sorry bhai, abhi live search response nahi aaya. Thodi der baad try karo.", False, False

    if search_text.startswith("Observation: Info"):
        terminal_ui.show_tool_event("quick_web_search", query, status="ok", duration_s=search_elapsed)
        return "[calm] Bhai, is query ke liye koi fresh live result nahi mila. Thoda specific pooch lo.", True, False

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
        "content": f"{context_part}[USER QUERY]\n{raw_command}\n\n[LIVE FACTS]\n{search_text}",
    })

    search_tts_stream = None
    if (
        can_stream_tts
        and DEEPGRAM_TTS_STREAMING_ENABLED
        and not is_remote_silent
        and not mute_voice
        and not reply_prefix
    ):
        try:
            from core.voice.tts import create_stream_session
            search_tts_stream = create_stream_session(context=raw_command)
        except Exception:
            search_tts_stream = None

    try:
        final_answer, _, _ = _invoke_fast_llm(
            messages=summary_messages,
            tools=None,
            temperature=0.25,
            max_tokens=768,
            use_stream=True,
            is_remote_silent=is_remote_silent,
            allow_live_popup=True,
            reply_prefix=reply_prefix,
            check_abort=False,
            tts_stream=search_tts_stream,
        )
    except Exception as e:
        if search_tts_stream is not None:
            search_tts_stream.cancel()
        logger.error(f"❌ Quick search final completion failed: {e}\n{traceback.format_exc()}")
        return "[sad] Sorry bhai, search result summarize nahi ho paya.", False, False

    clean_answer = _sanitize_fast_reply(final_answer)
    spoken_live = False
    if search_tts_stream is not None:
        if clean_answer and not _has_degenerate_output(final_answer):
            search_tts_stream.finish(wait=False)
            spoken_live = search_tts_stream.was_spoken()
        else:
            search_tts_stream.cancel()
    logger.info(f"✅ Quick web search completed | query='{query}' | answer_chars={len(clean_answer)}")
    return clean_answer, bool(clean_answer), spoken_live


def _handle_escalate_to_agentic(
    tool_args_str: str,
    raw_command: str,
    memory_instance=None,
    handoff_steps: Optional[List[str]] = None,
    from_gui: bool = False,
    fast_metadata: Optional[Dict[str, list]] = None,
) -> Dict[str, Any]:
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

    try:
        from core.voice.stt import close_follow_up_window
        close_follow_up_window(hide_popup=True)
    except Exception:
        pass
    try:
        from core.main.CommandHandler import set_active_brain, drain_fast_chain_to_feedback
        set_active_brain("agentic")
        drain_fast_chain_to_feedback(memory_instance)
    except Exception:
        pass

    if is_silent:
        hide_fast_hud(immediate=True)
    else:
        update_fast_status("escalate", "Escalating", "Handing off to Agentic", show_esc=False, aura=False)
    logger.info(f"🔀 Escalation triggered | silent={is_silent} | reason: {reason or 'unspecified'} | command: '{raw_command[:80]}'")
    terminal_ui.show_tool_event("escalate_to_agentic", reason or "handing off to Agentic Brain", status="escalate")

    transferred_count = 0
    if from_gui:
        try:
            from tools.SystemTools.GuiTools import transfer_fast_snapshot_to_agentic
            transferred_count = transfer_fast_snapshot_to_agentic()
        except Exception:
            transferred_count = 0

    prior_chain = []
    if memory_instance and hasattr(memory_instance, "ephemeral") and isinstance(memory_instance.ephemeral, dict):
        prior_chain = list(memory_instance.ephemeral.get("fast_chain_history") or [])

    combined_handoff = prior_chain + list(handoff_steps or [])
    handoff_context = ""
    if combined_handoff:
        cache_note = (
            f"\nLatest Fast GUI screen grounding ({transferred_count} elements) has been transferred to gui_controller cache."
            if transferred_count > 0
            else ""
        )
        handoff_context = (
            "[FAST_BRAIN_HANDOFF]\n"
            "Fast Brain already executed the following step(s) before handing off. "
            "Do NOT repeat already completed steps; continue seamlessly from the current screen state:\n"
            + "\n".join(f"- {s}" for s in combined_handoff)
            + cache_note
        )

    try:
        if memory_instance and hasattr(memory_instance, "ephemeral"):
            existing_domains = list(memory_instance.ephemeral.get("active_domains") or [])
            if from_gui and "gui_automation" not in existing_domains:
                existing_domains.append("gui_automation")
            merged_domains = normalize_domains(existing_domains, raw_command)
            memory_instance.ephemeral["active_domains"] = merged_domains
            memory_instance.ephemeral["current_domain"] = select_behavioral_domain(merged_domains)

        from core.brain.Processor.AgenticBrain import run_agentic_loop
        agentic_result = run_agentic_loop(
            raw_command=raw_command,
            context=handoff_context,
            memory_instance=memory_instance,
            silent=is_silent,
        )
        if isinstance(agentic_result, dict):
            if isinstance(fast_metadata, dict):
                merged_meta = dict(agentic_result.get("metadata") or {})
                for key in ("apps_opened", "apps_closed", "files_touched", "system_events"):
                    fast_items = fast_metadata.get(key) or []
                    agent_items = merged_meta.get(key) or []
                    if fast_items:
                        combined = list(fast_items)
                        existing = set(combined)
                        for it in agent_items:
                            if it not in existing:
                                combined.append(it)
                                existing.add(it)
                        merged_meta[key] = combined
                agentic_result["metadata"] = merged_meta
            logger.info(f"✅ Escalation complete | agentic_response_chars={len(str(agentic_result.get('response', '')))}")
            return agentic_result
        logger.warning("⚠️ Agentic returned non-dict result during escalation. Falling back to error message.")
        err_msg = "[sad] Bhai, Agentic Brain se response nahi mila. Command dubara try karo."
        if not is_silent:
            update_fast_status("error", "Escalation Error", "No response from Agentic Brain", show_esc=False, aura=False, auto_hide_ms=2200)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high", agent_executed=True)
    except Exception as e:
        logger.error(
            f"❌ Escalation to Agentic failed: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        terminal_ui.show_notice("FastBrain", f"Escalation failed: {str(e)[:120]}", level="error")
        err_msg = "[sad] Bhai, Agentic Brain se connect nahi ho paya. Internet check karo ya thodi der baad try karo."
        if not is_silent:
            update_fast_status("error", "Escalation Error", "Could not connect to Agentic Brain", show_esc=False, aura=False, auto_hide_ms=2400)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high", agent_executed=True)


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
        "2. Present the message cleanly, concisely, and naturally (Hindi in Devanagari + English tech terms, names, and OTPs in English), starting with ONE emotion tag (e.g. [calm]).\n"
        "3. Clearly mention who sent it, via which platform, and the core message/OTP/alert details.\n"
        "4. If attachments were saved, mention that the file/media is saved.\n"
        "5. If multiple messages are listed and the user asked about a specific sender/channel, focus on that one.\n"
        "6. Keep it crisp and direct — no unnecessary filler.\n\n"
        "[PROACTIVE_REVEAL_PAYLOAD]\n"
        + "\n\n".join(sections)
    )


def _describe_fast_gui_call(args: dict) -> str:
    act = str(args.get("action") or "").strip()
    if act in ("click_by_id", "double_click_by_id", "right_click_by_id"):
        lbl = str(args.get("expected_text") or "").strip()
        return f"{act} #{args.get('element_id', '?')}" + (f" '{lbl[:28]}'" if lbl else "")
    if act == "type":
        return f"type ({len(str(args.get('text') or ''))} chars)"
    if act == "hotkey":
        raw_k = args.get("keys")
        k_str = raw_k if isinstance(raw_k, str) else "+".join(str(k) for k in (raw_k or []))
        return f"hotkey {k_str}"
    if act == "press_key":
        return f"press {args.get('key', '')}"
    if act == "focus_window":
        return f"focus {str(args.get('window_title') or '')[:30]}"
    if act == "sequence":
        return f"sequence ({len(args.get('steps') or [])} steps)"
    return act or "gui"


def _describe_fast_draw_call(args: dict) -> str:
    act = str(args.get("action") or "draw").strip().lower()
    if act == "clear":
        return "clear screen canvas"
    items = args.get("items") if isinstance(args.get("items"), list) else []
    if not items and args.get("type"):
        return f"draw {args.get('type')}"
    kinds = [str(it.get("type") or "") for it in items if isinstance(it, dict) and it.get("type")]
    if kinds:
        return f"draw {len(kinds)} ({', '.join(kinds[:3])})"
    return f"screen_draw ({act})"


def fetch_from_groq(raw_command: str, memory_instance=None, ephemeral: dict = None) -> Optional[Dict[str, Any]]:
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
        decline_msg = "[calm] ठीक है भाई, जब सुनना हो बता देना।"
        if not is_remote_silent:
            update_fast_reply(decline_msg, streaming=False, auto_hide_ms=3600)
        terminal_ui.show_response(
            decline_msg,
            brain="FAST",
            elapsed_s=time.perf_counter() - start_ts,
            tags=response_tags,
        )
        send_telegram_update(final_response=decline_msg)
        clear_telegram_context()
        return make_result(decline_msg, priority="high", agent_executed=True)

    if not _PROVIDER_POOL:
        logger.error(
            "❌ Fast Brain client not initialized. Check FAST_BRAIN_API_KEY.",
            extra={"ui_shown": True},
        )
        err_msg = "[sad] Bhai, FAST_BRAIN_API_KEY missing hai .env mein. ACTION_REQUIRED: Add FAST_BRAIN_API_KEY to .env file and restart Jarvis."
        terminal_ui.show_notice("FastBrain", "FAST_BRAIN_API_KEY missing in .env", level="error")
        if not is_remote_silent:
            update_fast_status("error", "Config Error", "FAST_BRAIN_API_KEY missing in .env", show_esc=False, aura=False, auto_hide_ms=3200)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high", agent_executed=True)

    logger.info(f"⚡ Fast Brain invoked | command='{raw_command[:80]}'")

    chain_defer_hud = bool(isinstance(ephemeral, dict) and ephemeral.get("fast_chain_defer_hud", False))
    chain_history = list(ephemeral.get("fast_chain_history") or []) if isinstance(ephemeral, dict) else []

    try:
        from core.main.CommandHandler import set_active_brain, get_fast_chain_queue_size
        set_active_brain("fast")
        if cmd_source == "voice" and not is_remote_silent and not mute_voice:
            from core.voice.stt import open_follow_up_window
            open_follow_up_window(duration_s=6.5, queued=get_fast_chain_queue_size())
    except Exception:
        pass

    result = make_result("", agent_executed=True)
    metadata_tracker = {
        "apps_opened": [],
        "apps_closed": [],
        "files_touched": [],
        "system_events": [],
    }
    guard_started = False

    try:
        reveal_items = (
            ephemeral.pop("proactive_reveal_items", None)
            if isinstance(ephemeral, dict)
            else None
        )
        is_proactive_reveal = isinstance(reveal_items, list) and len(reveal_items) > 0

        runtime_context = build_fast_brain_context(
            memory_instance,
            ephemeral,
            current_command=raw_command,
            is_proactive_reveal=is_proactive_reveal,
        )

        recent_messages: List[Dict[str, str]] = []
        if memory_instance and hasattr(memory_instance, "get_fast_messages"):
            recent_messages = memory_instance.get_fast_messages(
                max_turns=10, max_chars=500, exclude_command=raw_command
            )

        english_query = (
            str(ephemeral.get("current_english_query") or "").strip()
            if isinstance(ephemeral, dict)
            else ""
        )
        combined_query = (
            f"{raw_command} {english_query}".strip()
            if (english_query and english_query.lower() != raw_command.strip().lower())
            else raw_command
        )

        intent_type = (
            str(ephemeral.get("current_intent_type") or "").strip().lower()
            if isinstance(ephemeral, dict)
            else ""
        )
        is_pure_statement = (
            intent_type == "statement"
            and (not is_proactive_reveal)
            and (not _GUI_ACTION_VERB_RE.search(raw_command))
            and (not _needs_action_tool(raw_command))
            and (not _DRAW_INTENT_RE.search(raw_command))
            and (not _CANVAS_STUDIO_RE.search(raw_command))
            and (not is_live_vision_query(raw_command))
        )

        is_live_copilot = is_live_vision_active()
        is_explicit_visual_qa = (not is_pure_statement) and (
            is_live_vision_query(raw_command)
            or (bool(english_query) and is_live_vision_query(english_query))
        )
        has_explicit_gui_action = (not is_pure_statement) and bool(_GUI_ACTION_VERB_RE.search(combined_query))
        has_action_intent = (not is_pure_statement) and _needs_action_tool(combined_query)
        is_canvas_studio = (not is_pure_statement) and bool(_CANVAS_STUDIO_RE.search(combined_query))
        is_draw_intent = (not is_pure_statement) and bool(_DRAW_INTENT_RE.search(combined_query)) and (not is_canvas_studio)

        routed_gui = (
            (not is_pure_statement)
            and FAST_GUI_ENABLED
            and isinstance(ephemeral, dict)
            and (
                "gui_automation" in (ephemeral.get("active_domains") or [])
                or ephemeral.get("current_domain") == "gui_automation"
            )
        )

        is_visual_qa = (
            (not is_pure_statement)
            and LIVE_VISION_ENABLED
            and (not is_proactive_reveal)
            and (not has_explicit_gui_action)
            and (not is_canvas_studio)
            and (
                is_explicit_visual_qa
                or (is_live_copilot and (not has_action_intent or is_draw_intent))
            )
        )

        is_gui_likely = (
            (not is_pure_statement)
            and (not is_proactive_reveal)
            and (not is_visual_qa)
            and (not is_canvas_studio)
            and (_needs_screen_context(combined_query) or has_explicit_gui_action or routed_gui or is_draw_intent)
        )
        needs_draw_grounding = (
            (not is_pure_statement)
            and FAST_GUI_ENABLED
            and is_draw_intent
            and (not is_proactive_reveal)
            and (not is_canvas_studio)
        )
        if is_pure_statement:
            stmt_hist = list(recent_messages[-2:])
            while stmt_hist and stmt_hist[0].get("role") != "user":
                stmt_hist.pop(0)
            while stmt_hist and stmt_hist[-1].get("role") != "assistant":
                stmt_hist.pop()
            recent_messages = stmt_hist
        is_draw_only_snapshot = (
            is_draw_intent
            and (not _needs_screen_context(combined_query))
            and (not has_explicit_gui_action)
        )
        skip_init_snapshot = (is_gui_likely or needs_draw_grounding) and _is_app_launch_first(raw_command)
        if is_gui_likely and not _GUI_FOLLOWUP_RE.search(combined_query):
            gui_hist = list(recent_messages[-4:])
            while gui_hist and gui_hist[0].get("role") != "user":
                gui_hist.pop(0)
            while gui_hist and gui_hist[-1].get("role") != "assistant":
                gui_hist.pop()
            recent_messages = gui_hist

        if is_visual_qa and is_live_copilot:
            refresh_live_vision_ttl()

        if is_visual_qa and not has_vision_provider():
            no_vis_msg = f"[calm] Bhai, tera configured Fast Brain model ({FAST_MODEL}) vision support nahi karta. Live Vision ke liye .env mein vision-capable FAST_BRAIN_MODEL set karo."
            if not is_remote_silent:
                update_fast_reply(no_vis_msg, streaming=False, auto_hide_ms=4200)
            terminal_ui.show_response(
                no_vis_msg,
                brain="FAST",
                elapsed_s=time.perf_counter() - start_ts,
                tags=response_tags,
            )
            send_telegram_update(final_response=no_vis_msg)
            clear_telegram_context()
            return make_result(no_vis_msg, priority="high", agent_executed=True)

        if not is_remote_silent:
            if is_gui_likely:
                update_fast_status(
                    "gui",
                    "Screen Control",
                    "Launching target app" if skip_init_snapshot else "Inspecting active screen",
                    step=1,
                    total_steps=FAST_GUI_MAX_STEPS,
                    show_esc=not skip_init_snapshot,
                    aura=None,
                )
            elif is_visual_qa:
                update_fast_status("search", "Live Vision", "Reading screen", aura=False)
            elif is_proactive_reveal:
                update_fast_status("thinking", "Fast Brain", "Reading message", aura=False)
            else:
                update_fast_status("thinking", "Fast Brain", raw_command[:64], aura=False)

        initial_screen_block = ""
        initial_screen_img_b64 = None
        initial_vision_images: List[str] = []

        if (is_gui_likely or needs_draw_grounding) and not skip_init_snapshot:
            try:
                from tools.SystemTools.GuiTools import get_fast_snapshot, sync_gui_aura_for_foreground
                want_init_img = _can_use_fast_vision() and (not is_visual_qa)
                snap = get_fast_snapshot(
                    max_age_s=6.0 if FAST_PREWARM_ENABLED else 0.0,
                    include_image=want_init_img,
                    force_refresh=not FAST_PREWARM_ENABLED,
                    vision_available=(want_init_img or is_visual_qa),
                )
                if snap:
                    no_target_app = bool(snap.get("no_target_app", False))
                    if not is_remote_silent and not no_target_app and not is_draw_only_snapshot and not is_visual_qa:
                        sync_gui_aura_for_foreground(
                            active=True,
                            mode="gui",
                            owner="fast",
                            scope="auto",
                            fg_info=snap.get("fg_info"),
                            screen_size=snap.get("screen_size"),
                        )
                    screen_lines = [
                        "[ACTIVE_SCREEN]",
                        snap["header"],
                        f"Detected Elements ({len(snap.get('elements') or [])}):",
                        snap["listing"],
                    ]
                    if snap.get("open_windows_hint"):
                        screen_lines.append(f"[OPEN_WINDOWS] {snap['open_windows_hint']}")
                    if not no_target_app and want_init_img and snap.get("img_b64"):
                        initial_screen_img_b64 = snap["img_b64"]
                    elif not no_target_app and not is_visual_qa:
                        screen_lines.append(_FAST_TEXT_ONLY_NOTICE)
                    initial_screen_block = "\n".join(screen_lines)
            except Exception as snap_err:
                logger.warning(f"Fast snapshot pre-inject skipped: {snap_err}")

        user_block_parts = []
        if runtime_context:
            user_block_parts.append(runtime_context)
        if chain_history:
            user_block_parts.append(
                "[ACTIVE_CHAIN_CONTEXT]\n"
                "Already completed in this live command sequence (do NOT repeat these; continue seamlessly):\n"
                + "\n".join(chain_history[-6:])
            )
        if is_proactive_reveal:
            user_block_parts.append(_build_proactive_reveal_block(reveal_items))
        if initial_screen_block:
            user_block_parts.append(initial_screen_block)
        if english_query and english_query.lower() != raw_command.strip().lower() and (not raw_command.isascii()):
            user_block_parts.append(f"[CLEAN_INTENT]\nInterpreted user intent: {english_query}")
        if is_pure_statement:
            user_block_parts.append(
                "[STATEMENT_MODE]\n"
                "The user is only sharing or updating a personal fact or preference. "
                "Acknowledge concisely in 1 short sentence. Do NOT generate code, HTML, or repeat earlier tasks."
            )
        user_block_parts.append(f"[USER MESSAGE]\n{raw_command}")

        if is_visual_qa and has_vision_provider():
            try:
                from tools.SystemTools.GuiTools import get_vision_frame
                want_prev = _wants_previous_vision_frame(combined_query)
                v_frame = get_vision_frame(max_age_s=4.5, include_previous=want_prev)
                if v_frame and v_frame.get("img_b64"):
                    v_title = str(v_frame.get("title") or "Unknown")
                    v_proc = str(v_frame.get("process") or "")
                    v_sz = v_frame.get("screen_size") or (0, 0)
                    proc_part = f" ({v_proc})" if v_proc else ""
                    prev_frame = v_frame.get("previous_frame")
                    if prev_frame and prev_frame.get("img_b64"):
                        initial_vision_images.append(prev_frame["img_b64"])
                        user_block_parts.insert(
                            -1,
                            f"[LIVE_VISION_PREV_FRAME]\nEarlier Window: \"{prev_frame.get('title', 'Unknown')}\"",
                        )
                    initial_vision_images.append(v_frame["img_b64"])
                    user_block_parts.insert(
                        -1,
                        f"[LIVE_VISION_SCREEN]\nActive Window: \"{v_title}\"{proc_part} | Screen: {v_sz[0]}x{v_sz[1]} | "
                        f"Clean unmarked screenshot attached for direct visual Q&A.",
                    )
            except Exception as v_err:
                logger.warning(f"Live vision frame attach skipped: {v_err}")

        use_vision_pool = bool(is_visual_qa and initial_vision_images)
        user_text_payload = "\n\n".join(user_block_parts)
        if initial_vision_images:
            first_user_content: Any = [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                for b64 in initial_vision_images
            ] + [{"type": "text", "text": user_text_payload}]
        elif initial_screen_img_b64:
            first_user_content = [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{initial_screen_img_b64}"}},
                {"type": "text", "text": user_text_payload},
            ]
        else:
            first_user_content = user_text_payload

        fast_domains = (
            list(ephemeral.get("active_domains") or [])
            if isinstance(ephemeral, dict)
            else []
        )
        fast_system_prompt = build_fast_system_prompt(
            base_system_prompt=SYSTEM_PROMPT,
            domains=fast_domains,
            raw_command=raw_command,
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": fast_system_prompt}]
        messages.extend(recent_messages)
        messages.append({"role": "user", "content": first_user_content})

        tools = None if (is_proactive_reveal or is_pure_statement) else _build_fast_brain_tools()
        is_action_likely = (
            (not is_proactive_reveal)
            and (not is_pure_statement)
            and (is_gui_likely or has_action_intent or is_draw_intent or is_canvas_studio or has_explicit_gui_action)
        )
        allow_live_popup = (not is_action_likely) and (not chain_defer_hud)

        ordered_now = _get_ordered_vision_providers() if use_vision_pool else _get_ordered_providers()
        active_model_name = ordered_now[0][2] if ordered_now else FAST_MODEL
        logger.info(
            f"📤 Sending to Fast Brain | model={active_model_name} | history_turns={len(recent_messages)} | "
            f"intent={intent_type or 'auto'} | gui_ctx={bool(initial_screen_block)} | "
            f"img={bool(initial_screen_img_b64 or initial_vision_images)} | "
            f"live_vision={use_vision_pool} | proactive_reveal={is_proactive_reveal}"
        )

        max_reflex_steps = 1 if (is_proactive_reveal or is_pure_statement) else FAST_GUI_MAX_STEPS
        handoff_steps: List[str] = []
        final_response_text = ""
        executed_any_tool = False
        succeeded_any_tool = False
        used_quick_search = False
        streamed_tts_spoken = False
        last_tool_failed = False
        recovery_retries = 0
        force_tool_next = False
        hud_terminal_emitted = False

        for step_idx in range(1, max_reflex_steps + 1):
            if guard_started:
                from tools.SystemTools.GuiTools import is_fast_gui_aborted
                if is_fast_gui_aborted():
                    if not is_remote_silent:
                        update_fast_status("aborted", "Stopped", "User override", show_esc=False, aura=False, auto_hide_ms=1200)
                        hud_terminal_emitted = True
                    final_response_text = "[calm] ठीक है भाई, रोक दिया।"
                    break

            use_stream = is_proactive_reveal or (not is_action_likely and step_idx == 1)
            step_max_tokens = FAST_BRAIN_MAX_TOKENS
            step_temp = 0.0 if (force_tool_next or last_tool_failed) else (0.2 if is_proactive_reveal else (0.15 if not use_stream else 0.35))
            step_tool_choice = "required" if (force_tool_next and tools is not None) else "auto"
            force_tool_next = False

            step_tts_stream = None
            if (
                use_stream
                and DEEPGRAM_TTS_STREAMING_ENABLED
                and not is_remote_silent
                and not mute_voice
                and not chain_defer_hud
                and not streamed_tts_spoken
            ):
                try:
                    from core.voice.tts import create_stream_session
                    step_tts_stream = create_stream_session(context=raw_command)
                except Exception:
                    step_tts_stream = None

            final_text, tool_calls_map, stream_aborted = _invoke_fast_llm(
                messages=messages,
                tools=tools,
                temperature=step_temp,
                max_tokens=step_max_tokens,
                use_stream=use_stream,
                is_remote_silent=is_remote_silent,
                allow_live_popup=allow_live_popup,
                check_abort=guard_started,
                tool_choice=step_tool_choice,
                prefer_vision_pool=use_vision_pool,
                tts_stream=step_tts_stream,
            )

            if stream_aborted:
                if step_tts_stream is not None:
                    step_tts_stream.cancel()
                if not is_remote_silent:
                    update_fast_status("aborted", "Stopped", "User override", show_esc=False, aura=False, auto_hide_ms=1200)
                    hud_terminal_emitted = True
                final_response_text = "[calm] Theek hai bhai, rok diya."
                break

            has_tool_calls = bool(tool_calls_map)
            logger.info(
                f"📥 Fast Brain step {step_idx}/{max_reflex_steps} | text_chars={len(final_text)} | tool_calls={len(tool_calls_map)}"
            )

            if not has_tool_calls:
                stripped_reply = final_text.strip()
                claimed_fake_escalation = bool(stripped_reply) and (_FAKE_ESCALATION_RE.search(stripped_reply) is not None)
                explicit_fake_exec = bool(stripped_reply) and (_EXPLICIT_FAKE_EXECUTION_RE.search(stripped_reply) is not None)
                is_degenerate = _has_degenerate_output(stripped_reply)
                looks_like_fake_or_stall = bool(stripped_reply) and (
                    _HALLUCINATED_ACTION_RE.search(stripped_reply) is not None
                    or _STALLING_ACTION_RE.search(stripped_reply) is not None
                    or is_degenerate
                )
                is_plain_query = (
                    intent_type == "query"
                    and (not is_draw_intent)
                    and (not is_canvas_studio)
                    and (not has_explicit_gui_action)
                )
                is_stalling_after_error = last_tool_failed and looks_like_fake_or_stall
                is_unexecuted_hallucination = (
                    (tools is not None)
                    and (not succeeded_any_tool)
                    and (
                        explicit_fake_exec
                        or is_degenerate
                        or (is_action_likely and (not is_plain_query) and looks_like_fake_or_stall)
                    )
                )

                if claimed_fake_escalation and not succeeded_any_tool:
                    if step_tts_stream is not None:
                        step_tts_stream.cancel()
                    logger.info("🔀 Fast Brain claimed escalation in plain text — auto-invoking Agentic Brain handoff.")
                    if guard_started:
                        from tools.SystemTools.GuiTools import stop_fast_gui_guard
                        stop_fast_gui_guard()
                        guard_started = False
                    return _handle_escalate_to_agentic(
                        json.dumps({
                            "agent_reply": _sanitize_fast_reply(stripped_reply) or "[focused] Agentic Brain ko handoff kar raha hoon...",
                            "reason": "Auto-escalated from plain-text escalation claim",
                        }),
                        raw_command,
                        memory_instance,
                        handoff_steps=handoff_steps,
                        from_gui=(is_gui_likely or any(s.startswith("gui(") for s in handoff_steps)),
                        fast_metadata=metadata_tracker,
                    )

                if (is_stalling_after_error or is_unexecuted_hallucination) and recovery_retries < 2 and step_idx < max_reflex_steps:
                    if step_tts_stream is not None:
                        step_tts_stream.cancel()
                    recovery_retries += 1
                    force_tool_next = True
                    ordered_cur = _get_ordered_providers()
                    should_cooldown = (
                        (not use_vision_pool)
                        and (len(ordered_cur) > 1)
                        and (recovery_retries >= 2)
                        and (explicit_fake_exec or is_degenerate or last_tool_failed)
                    )
                    if should_cooldown:
                        _mark_provider_cooldown(ordered_cur[0][1], ordered_cur[0][2], _PROVIDER_COOLDOWN_SECONDS)
                        logger.warning(
                            f"⚠️ Fast Brain ({ordered_cur[0][2]}) stalled/claimed action with 0 tool calls "
                            f"(retry {recovery_retries}/2) — cooling down and switching to {ordered_cur[1][2]}."
                        )
                    else:
                        logger.warning(
                            f"⚠️ Fast Brain stalled/claimed action with 0 tool calls "
                            f"(retry {recovery_retries}/2, last_tool_failed={last_tool_failed}) — forcing corrective tool call."
                        )
                    safe_prev = _sanitize_fast_reply(stripped_reply)[:240] or "Retrying requested action."
                    messages.append({"role": "assistant", "content": safe_prev})
                    if last_tool_failed:
                        correction_prompt = (
                            "[SYSTEM CORRECTION] Your previous tool call FAILED and NOTHING was executed. "
                            "Do NOT apologize or promise to do it in plain text. "
                            "You MUST invoke the corrected 'gui' call RIGHT NOW using a valid element_id + expected_text "
                            "from Detected Elements (or exact integer x and y), OR call 'escalate_to_agentic'."
                        )
                    elif is_gui_likely:
                        correction_prompt = (
                            "[SYSTEM CORRECTION] You replied as if the UI action was done WITHOUT calling gui, screen_draw, or system_controller. "
                            "NOTHING was executed! You MUST invoke gui (call focus_window first if the target app is in [OPEN_WINDOWS]), "
                            "screen_draw, or system_controller now, OR call escalate_to_agentic, OR honestly tell the user the target is not visible."
                        )
                    else:
                        correction_prompt = (
                            "[SYSTEM CORRECTION] You replied WITHOUT calling any tool! "
                            "NOTHING was executed on the system. Do NOT emit [ACTIVE_SCREEN] or fake status text. "
                            "Invoke 'screen_draw', 'system_controller', 'quick_web_search', 'gui', or 'escalate_to_agentic' RIGHT NOW."
                        )
                    messages.append({"role": "user", "content": correction_prompt})
                    continue

                if is_stalling_after_error and is_gui_likely:
                    if step_tts_stream is not None:
                        step_tts_stream.cancel()
                    logger.info("🔀 Fast Brain stalled after GUI tool failure — warm-escalating to Agentic Brain.")
                    if guard_started:
                        from tools.SystemTools.GuiTools import stop_fast_gui_guard
                        stop_fast_gui_guard()
                        guard_started = False
                    return _handle_escalate_to_agentic(
                        json.dumps({
                            "agent_reply": "[focused] Bhai, is UI step ko Agentic Brain se accurately complete kar raha hoon...",
                            "reason": "Fast Brain stalled after GUI tool error",
                        }),
                        raw_command,
                        memory_instance,
                        handoff_steps=handoff_steps,
                        from_gui=True,
                        fast_metadata=metadata_tracker,
                    )

                final_response_text = _sanitize_fast_reply(stripped_reply) or "[calm] हो गया भाई।"
                if step_tts_stream is not None:
                    if stripped_reply and not is_degenerate:
                        step_tts_stream.finish(wait=False)
                        if step_tts_stream.was_spoken():
                            streamed_tts_spoken = True
                    else:
                        step_tts_stream.cancel()
                break

            if step_tts_stream is not None:
                step_tts_stream.cancel()

            ordered_calls = [tool_calls_map[idx] for idx in sorted(tool_calls_map.keys())]

            for tc in ordered_calls:
                if tc.get("name", "").strip() == "escalate_to_agentic":
                    logger.info("🔀 Escalation tool detected — handing off to Agentic Brain.")
                    if guard_started:
                        from tools.SystemTools.GuiTools import stop_fast_gui_guard
                        stop_fast_gui_guard()
                        guard_started = False
                    escalate_args_str = (tc.get("arguments") or "").strip() or "{}"
                    return _handle_escalate_to_agentic(
                        escalate_args_str,
                        raw_command,
                        memory_instance,
                        handoff_steps=handoff_steps,
                        from_gui=(is_gui_likely or any(s.startswith("gui(") for s in handoff_steps)),
                        fast_metadata=metadata_tracker,
                    )

            sys_calls = [tc for tc in ordered_calls if tc.get("name", "").strip() == "system_controller"]
            gui_calls = [tc for tc in ordered_calls if tc.get("name", "").strip() == "gui"]
            draw_calls = [tc for tc in ordered_calls if tc.get("name", "").strip() == "screen_draw"]
            other_calls = [
                tc for tc in ordered_calls
                if tc.get("name", "").strip() not in ("system_controller", "gui", "screen_draw")
            ]
            execution_order = sys_calls + other_calls + gui_calls + draw_calls

            assistant_tool_calls = []
            for idx, tc in enumerate(execution_order, 1):
                call_id = tc.get("id") or f"fast_call_{step_idx}_{idx}"
                tc["id"] = call_id
                assistant_tool_calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": tc.get("name", "").strip(),
                        "arguments": (tc.get("arguments") or "").strip() or "{}",
                    },
                })
            messages.append({
                "role": "assistant",
                "content": final_text if final_text.strip() else "",
                "tool_calls": assistant_tool_calls,
            })

            response_parts: List[str] = []
            tool_result_messages: List[Dict[str, Any]] = []
            needs_next_turn = False
            latest_image_b64 = None
            aborted_reply = None
            safety_reply = None
            opened_app_this_turn = False
            ran_gui_this_turn = False
            step_had_tool_failure = False

            for idx, tool_call in enumerate(execution_order, 1):
                tool_name = tool_call.get("name", "").strip()
                tool_args_str = (tool_call.get("arguments") or "").strip() or "{}"
                call_id = tool_call["id"]

                if not tool_name:
                    continue

                logger.info(f"🛠️ Fast Brain executing [{idx}/{len(execution_order)}]: {tool_name}")

                if tool_name == "system_controller":
                    executed_any_tool = True
                    agent_reply, obs_text, sys_is_final = _execute_system_controller_live(
                        tool_args_str,
                        result,
                        metadata_tracker,
                        memory_instance=memory_instance,
                        ephemeral=ephemeral,
                        is_remote_silent=is_remote_silent,
                    )
                    obs_low = str(obs_text or "").strip().lower()
                    sys_failed = (
                        obs_low.startswith("error")
                        or obs_low.startswith("observation: error")
                        or obs_low.startswith("observation: [error]")
                    )
                    if sys_failed:
                        step_had_tool_failure = True
                        needs_next_turn = True
                    else:
                        succeeded_any_tool = True
                    handoff_steps.append(f"system_controller -> {obs_text[:180]}")
                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": obs_text,
                    })
                    if not sys_failed and (result.get("apps_to_open") or result.get("urls_to_open")):
                        opened_app_this_turn = True
                        try:
                            from tools.SystemTools.GuiTools import clear_prewarmed_hwnd
                            clear_prewarmed_hwnd()
                        except Exception:
                            pass
                    if not sys_failed:
                        if agent_reply:
                            response_parts.append(agent_reply)
                        if not sys_is_final:
                            needs_next_turn = True

                elif tool_name == "quick_web_search":
                    executed_any_tool = True
                    used_quick_search = True
                    prefix = "\n\n".join(response_parts)
                    search_response, search_ok, search_spoken = _handle_quick_web_search(
                        tool_args_str=tool_args_str,
                        raw_command=raw_command,
                        runtime_context=runtime_context,
                        recent_messages=recent_messages,
                        reply_prefix=prefix,
                        is_remote_silent=is_remote_silent,
                        mute_voice=mute_voice,
                        can_stream_tts=(not chain_defer_hud and not streamed_tts_spoken and len(execution_order) == 1),
                    )
                    if search_spoken:
                        streamed_tts_spoken = True
                    if search_ok:
                        succeeded_any_tool = True
                    else:
                        step_had_tool_failure = True
                    handoff_steps.append(f"quick_web_search -> {search_response[:160]}")
                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": search_response,
                    })
                    if search_response:
                        response_parts.append(search_response)

                elif tool_name == "gui" and FAST_GUI_ENABLED:
                    executed_any_tool = True
                    ran_gui_this_turn = True
                    if opened_app_this_turn:
                        time.sleep(0.65)
                        opened_app_this_turn = False

                    try:
                        gui_args = json.loads(tool_args_str)
                    except Exception as e:
                        step_had_tool_failure = True
                        err_obs = f"Invalid gui JSON arguments: {e}"
                        terminal_ui.show_tool_event("gui", "invalid args", status="error", error_detail=str(e)[:120])
                        tool_result_messages.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": tool_name,
                            "content": err_obs,
                        })
                        needs_next_turn = True
                        continue

                    if not isinstance(gui_args, dict):
                        step_had_tool_failure = True
                        tool_result_messages.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": tool_name,
                            "content": "Error: gui arguments must be an object.",
                        })
                        needs_next_turn = True
                        continue

                    from tools.SystemTools.GuiTools import (
                        start_fast_gui_guard,
                        execute_fast_gui_action,
                        sync_gui_aura_for_foreground,
                    )
                    if not guard_started:
                        start_fast_gui_guard()
                        guard_started = True

                    gui_detail = _describe_fast_gui_call(gui_args)
                    if not is_remote_silent:
                        update_fast_status(
                            "gui",
                            "Screen Control",
                            gui_detail,
                            step=step_idx,
                            total_steps=max_reflex_steps,
                            show_esc=True,
                            aura=None,
                        )
                        sync_gui_aura_for_foreground(
                            active=True,
                            mode="gui",
                            owner="fast",
                            scope=str(gui_args.get("scope") or "auto"),
                        )

                    t_gui = time.perf_counter()
                    gui_action_name = str(gui_args.get("action") or "").strip()
                    gui_is_final_req = bool(gui_args.get("is_final", False))
                    want_vision = _can_use_fast_vision() and (
                        not gui_is_final_req or gui_action_name in ("re_observe", "observe")
                    )

                    gui_res = execute_fast_gui_action(gui_args, allow_vision=want_vision)
                    gui_dur = time.perf_counter() - t_gui
                    gui_status = gui_res.get("status", "error")

                    if gui_status == "aborted":
                        terminal_ui.show_tool_event("gui", gui_detail, status="cancelled", duration_s=gui_dur)
                        if not is_remote_silent:
                            update_fast_status("aborted", "Stopped", "User override", show_esc=False, aura=False, auto_hide_ms=1200)
                            hud_terminal_emitted = True
                        aborted_reply = "[calm] Theek hai bhai, rok diya."
                        break

                    if gui_status == "safety_brake":
                        s_label = gui_res.get("safety_label") or "ye action"
                        terminal_ui.show_tool_event("gui", f"safety brake: {s_label}", status="cancelled", duration_s=gui_dur)
                        if not is_remote_silent:
                            update_fast_status("warning", "Safety Brake", f"Confirm '{s_label}'", show_esc=False, aura=None, auto_hide_ms=4500)
                            sync_gui_aura_for_foreground(active=True, mode="warning", owner="fast")
                            hud_terminal_emitted = True
                        safety_reply = f"[focused] भाई, '{s_label}' risky action लग रहा है — पक्का click कर दूँ?"
                        break

                    if (
                        not want_vision
                        and _can_use_fast_vision()
                        and not gui_args.get("is_final", False)
                        and gui_res.get("ok")
                        and gui_res.get("elements_count", 99) < 4
                    ):
                        from tools.SystemTools.GuiTools import get_fast_snapshot
                        vis_snap = get_fast_snapshot(max_age_s=3.0, include_image=True, force_refresh=False)
                        if vis_snap and not vis_snap.get("no_target_app") and vis_snap.get("img_b64"):
                            latest_image_b64 = vis_snap["img_b64"]
                    elif gui_res.get("image_b64") and _can_use_fast_vision():
                        latest_image_b64 = gui_res["image_b64"]

                    terminal_ui.show_tool_event(
                        "gui",
                        gui_detail,
                        status="ok" if gui_res.get("ok") else "error",
                        duration_s=gui_dur,
                        error_detail="" if gui_res.get("ok") else str(gui_res.get("summary") or "")[:120],
                    )
                    metadata_tracker["system_events"].append(f"Fast GUI: {gui_detail}")
                    handoff_steps.append(f"gui({gui_detail}) -> {str(gui_res.get('summary') or '')[:160]}")

                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": str(gui_res.get("observation") or gui_res.get("summary") or "Done"),
                    })

                    if gui_res.get("ok"):
                        succeeded_any_tool = True
                    else:
                        step_had_tool_failure = True

                    gui_reply = str(gui_args.get("agent_reply") or "").strip()
                    gui_is_final = bool(gui_args.get("is_final", False))

                    if gui_res.get("ok") and gui_is_final and gui_action_name not in ("re_observe", "observe", "list_windows"):
                        if gui_reply:
                            response_parts.append(gui_reply)
                    else:
                        needs_next_turn = True

                elif tool_name == "screen_draw":
                    executed_any_tool = True
                    try:
                        draw_args = json.loads(tool_args_str)
                    except Exception as e:
                        step_had_tool_failure = True
                        terminal_ui.show_tool_event("screen_draw", "invalid args", status="error", error_detail=str(e)[:120])
                        tool_result_messages.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": tool_name,
                            "content": f"Invalid screen_draw JSON arguments: {e}",
                        })
                        needs_next_turn = True
                        continue

                    if not isinstance(draw_args, dict):
                        step_had_tool_failure = True
                        tool_result_messages.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": tool_name,
                            "content": "Error: screen_draw arguments must be a JSON object.",
                        })
                        needs_next_turn = True
                        continue

                    if (
                        str(draw_args.get("action") or "draw").strip().lower() == "draw"
                        and "keep_existing" not in draw_args
                        and not bool(draw_args.get("clear_first", False))
                        and _ADDITIVE_DRAW_RE.search(combined_query)
                    ):
                        draw_args["keep_existing"] = True

                    draw_detail = _describe_fast_draw_call(draw_args)
                    if not is_remote_silent:
                        update_fast_status("gui", "Screen Draw", draw_detail, aura=False)

                    t_draw = time.perf_counter()
                    from tools.SystemTools.ScreenCanvasTool import handle_screen_draw
                    draw_res = handle_screen_draw(draw_args)
                    draw_dur = time.perf_counter() - t_draw
                    draw_ok = bool(draw_res.get("ok"))

                    terminal_ui.show_tool_event(
                        "screen_draw",
                        draw_detail,
                        status="ok" if draw_ok else "error",
                        duration_s=draw_dur,
                        error_detail="" if draw_ok else str(draw_res.get("summary") or "")[:120],
                    )
                    metadata_tracker["system_events"].append(f"Screen Draw: {draw_detail}")
                    handoff_steps.append(f"screen_draw({draw_detail}) -> {str(draw_res.get('summary') or '')[:160]}")
                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": str(draw_res.get("observation") or draw_res.get("summary") or "Done"),
                    })

                    if draw_ok:
                        succeeded_any_tool = True
                    else:
                        step_had_tool_failure = True

                    draw_reply = str(draw_args.get("agent_reply") or "").strip()
                    draw_is_final = bool(draw_args.get("is_final", True))
                    if draw_ok and draw_is_final:
                        if draw_reply:
                            response_parts.append(draw_reply)
                    else:
                        needs_next_turn = True

                else:
                    step_had_tool_failure = True
                    logger.warning(f"⚠️ Unknown tool call from Fast Brain: {tool_name}")
                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": f"Tool '{tool_name}' is not available. Use: gui, screen_draw, system_controller, quick_web_search, or escalate_to_agentic.",
                    })
                    needs_next_turn = True

            last_tool_failed = step_had_tool_failure

            if aborted_reply:
                result["chain_aborted"] = True
                final_response_text = aborted_reply
                break

            if safety_reply:
                result["chain_safety_brake"] = True
                final_response_text = safety_reply
                break

            if not needs_next_turn:
                if response_parts:
                    final_response_text = _sanitize_fast_reply("\n\n".join(response_parts)) or "[cheerful] हो गया भाई।"
                else:
                    final_response_text = _sanitize_fast_reply(final_text) or "[cheerful] हो गया भाई।"
                break

            if opened_app_this_turn and not ran_gui_this_turn and FAST_GUI_ENABLED and tool_result_messages:
                time.sleep(0.45)
                try:
                    from tools.SystemTools.GuiTools import get_fast_snapshot, sync_gui_aura_for_foreground
                    want_app_img = _can_use_fast_vision()
                    app_snap = None
                    for poll_idx in range(3):
                        cand_snap = get_fast_snapshot(
                            max_age_s=0.0,
                            include_image=False,
                            force_refresh=True,
                            ocr_mode="off",
                        )
                        app_snap = cand_snap
                        if cand_snap and not cand_snap.get("no_target_app") and len(cand_snap.get("elements") or []) >= 5:
                            break
                        if poll_idx < 2:
                            time.sleep(0.55)
                    if app_snap and not app_snap.get("no_target_app"):
                        app_proc = str((app_snap.get("fg_info") or {}).get("process") or "").lower()
                        needs_ocr_refresh = (
                            app_proc in ("brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "arc.exe")
                            or len(app_snap.get("elements") or []) < 10
                        )
                        if needs_ocr_refresh:
                            app_snap = get_fast_snapshot(
                                max_age_s=0.0,
                                include_image=want_app_img,
                                force_refresh=True,
                                ocr_mode="auto",
                            ) or app_snap
                        elif want_app_img:
                            app_snap = get_fast_snapshot(max_age_s=5.0, include_image=True, force_refresh=False) or app_snap
                        if not is_remote_silent:
                            sync_gui_aura_for_foreground(
                                active=True,
                                mode="gui",
                                owner="fast",
                                scope="auto",
                                fg_info=app_snap.get("fg_info"),
                                screen_size=app_snap.get("screen_size"),
                            )
                        app_block = (
                            f"\n[ACTIVE_SCREEN]\n{app_snap['header']}\n"
                            f"Detected Elements ({len(app_snap.get('elements') or [])}):\n{app_snap['listing']}"
                        )
                        if want_app_img and app_snap.get("img_b64"):
                            latest_image_b64 = app_snap["img_b64"]
                        else:
                            app_block += f"\n{_FAST_TEXT_ONLY_NOTICE}"
                        tool_result_messages[-1]["content"] = str(tool_result_messages[-1]["content"]) + app_block
                except Exception:
                    pass

            _compress_stale_fast_tool_messages(messages)
            messages.extend(tool_result_messages)

            if latest_image_b64 and _can_use_fast_vision():
                messages.append({
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{latest_image_b64}"}},
                        {"type": "text", "text": "[UPDATED_SCREEN] Continue using the latest screenshot and element list. Set is_final=true if the next action completes the task."},
                    ],
                })

            if step_idx == max_reflex_steps:
                logger.info(f"🔀 Fast Brain reached {max_reflex_steps}-step reflex cap — warm-escalating to Agentic Brain.")
                if guard_started:
                    from tools.SystemTools.GuiTools import stop_fast_gui_guard
                    stop_fast_gui_guard()
                    guard_started = False
                return _handle_escalate_to_agentic(
                    json.dumps({
                        "agent_reply": "[focused] Bhai, isme thode aur steps lagenge — Agentic Brain se complete kar raha hoon...",
                        "reason": f"Fast Brain reached {max_reflex_steps}-step cap",
                    }),
                    raw_command,
                    memory_instance,
                    handoff_steps=handoff_steps,
                    from_gui=(is_gui_likely or any(s.startswith("gui(") for s in handoff_steps)),
                    fast_metadata=metadata_tracker,
                )

        result["response"] = final_response_text
        result["metadata"] = metadata_tracker
        result["executed_any_tool"] = executed_any_tool
        result["used_quick_search"] = used_quick_search
        if streamed_tts_spoken:
            result["already_spoken"] = True
        if stream_aborted if "stream_aborted" in locals() else False:
            result["chain_aborted"] = True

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
            f"✅ Fast Brain final response ready ({time.perf_counter() - start_ts:.2f}s) | chars={len(result['response'])} | "
            f"open={len(result['apps_to_open'])} close={len(result['apps_to_close'])} "
            f"urls={len(result['urls_to_open'])} sys='{result['system_action']}'"
        )

        has_pending_chain = False
        if not result.get("chain_aborted") and not result.get("chain_safety_brake"):
            try:
                from core.main.CommandHandler import has_queued_fast_commands
                if has_queued_fast_commands():
                    has_pending_chain = True
                elif cmd_source == "voice":
                    from core.voice.stt import is_capturing_speech
                    if is_capturing_speech():
                        has_pending_chain = True
            except Exception:
                has_pending_chain = False

        if chain_defer_hud or has_pending_chain:
            result["chain_deferred"] = True
            if not is_remote_silent and not hud_terminal_emitted and has_pending_chain:
                update_fast_status(
                    "thinking",
                    "Fast Brain",
                    "Continuing next step",
                    show_esc=False,
                    aura=False,
                )
        elif not is_remote_silent and not hud_terminal_emitted:
            resp_text = result["response"] or ""
            if succeeded_any_tool and not used_quick_search:
                clean_done = re.sub(r"^\s*\[[^\]]+\]\s*", "", resp_text).strip()
                update_fast_status(
                    "done",
                    "Done",
                    clean_done[:64],
                    elapsed_s=time.perf_counter() - start_ts,
                    show_esc=False,
                    aura=False,
                    auto_hide_ms=1250,
                )
            elif not resp_text.strip():
                hide_fast_hud(immediate=False)
            else:
                update_fast_reply(
                    resp_text,
                    streaming=False,
                    elapsed_s=time.perf_counter() - start_ts,
                )
        send_telegram_update(final_response=result["response"])
        clear_telegram_context()
        return result

    except _FastVisionUnsupportedError as vis_err:
        no_vis_msg = f"[calm] Bhai, tera configured Fast Brain model ({vis_err}) vision/images support nahi karta. Live Vision ke liye .env mein vision-capable FAST_BRAIN_MODEL set karo."
        logger.warning(f"Live Vision rejected by Fast Brain model '{vis_err}'.")
        if not is_remote_silent:
            update_fast_reply(no_vis_msg, streaming=False, auto_hide_ms=4200)
        terminal_ui.show_response(
            no_vis_msg,
            brain="FAST",
            elapsed_s=time.perf_counter() - start_ts,
            tags=response_tags,
        )
        send_telegram_update(final_response=no_vis_msg)
        clear_telegram_context()
        return make_result(no_vis_msg, priority="high", agent_executed=True)

    except Exception as e:
        if guard_started:
            try:
                from tools.SystemTools.GuiTools import is_fast_gui_aborted
                if is_fast_gui_aborted():
                    abort_msg = "[calm] Theek hai bhai, rok diya."
                    if not is_remote_silent:
                        update_fast_status("aborted", "Stopped", "User override", show_esc=False, aura=False, auto_hide_ms=1200)
                    terminal_ui.show_response(
                        abort_msg,
                        brain="FAST",
                        elapsed_s=time.perf_counter() - start_ts,
                        tags=response_tags,
                    )
                    send_telegram_update(final_response=abort_msg)
                    clear_telegram_context()
                    return make_result(abort_msg, priority="high", agent_executed=True, metadata=metadata_tracker)
            except Exception:
                pass

        logger.error(
            f"❌ Fast Brain fatal error: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        err_msg = "[sad] Bhai, Fast Brain mein kuch gadbad ho gayi. Please dubara try karo."
        terminal_ui.show_notice("FastBrain", str(e)[:140], level="error")
        if not is_remote_silent:
            update_fast_status("error", "Fast Brain Error", str(e)[:60], show_esc=False, aura=False, auto_hide_ms=2000)
        send_telegram_update(final_response=err_msg)
        clear_telegram_context()
        return make_result(err_msg, priority="high", agent_executed=True)

    finally:
        if guard_started:
            try:
                from tools.SystemTools.GuiTools import stop_fast_gui_guard
                stop_fast_gui_guard()
            except Exception:
                pass
