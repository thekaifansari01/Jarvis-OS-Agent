import re
from typing import Iterable, List, Optional

from core.logger.logger import logger
from core.brain.prompts.creator_prompt import CREATOR_IDENTITY_PROMPT
from core.brain.prompts.coding_prompt import CODING_ARCHITECT_PROMPT
from core.brain.prompts.gui_prompt import GUI_AUTOMATION_PROMPT
from core.brain.prompts.communication_schedule_prompt import COMMUNICATION_SCHEDULE_PROMPT
from core.brain.prompts.research_memory_prompt import RESEARCH_MEMORY_PROMPT
from core.brain.prompts.system_mobile_prompt import SYSTEM_MOBILE_PROMPT
from core.brain.prompts.canvas_prompt import SCREEN_CANVAS_PROMPT
from core.brain.prompts.proactive_prompt import PROACTIVE_HITL_PROMPT

BEHAVIORAL_DOMAINS = {
    "coding",
    "ui_design",
    "scheduling",
    "communication",
    "lifestyle",
}

VALID_PROMPT_DOMAINS = {
    "coding",
    "ui_design",
    "gui_automation",
    "screen_canvas",
    "communication",
    "scheduling",
    "lifestyle",
    "research_memory",
    "system_mobile",
    "creator_identity",
    "general_none",
}

DOMAIN_PROMPT_REGISTRY = {
    "creator_identity": CREATOR_IDENTITY_PROMPT,
    "coding": CODING_ARCHITECT_PROMPT,
    "ui_design": CODING_ARCHITECT_PROMPT,
    "gui_automation": GUI_AUTOMATION_PROMPT,
    "screen_canvas": SCREEN_CANVAS_PROMPT,
    "communication": COMMUNICATION_SCHEDULE_PROMPT,
    "scheduling": COMMUNICATION_SCHEDULE_PROMPT,
    "lifestyle": COMMUNICATION_SCHEDULE_PROMPT,
    "research_memory": RESEARCH_MEMORY_PROMPT,
    "system_mobile": SYSTEM_MOBILE_PROMPT,
}

_CREATOR_REGEX = re.compile(
    r"\b(who\s+(?:made|created|built|developed|designed)\s+you|"
    r"who\s+are\s+you|about\s+yourself|introduce\s+yourself|"
    r"apne\s+ba?are\s+mein|tum\s+kaun\s+ho|tu\s+kaun\s+hai|"
    r"your\s+(?:creator|developer|maker|founder|architect|owner)|"
    r"kisne\s+(?:banaya|bnaya|develop\s+kiya|code\s+kiya)|"
    r"kon\s+banaya|kaun\s+banaya|tumhara\s+creator|tera\s+creator|"
    r"kaif\s+ansari|mindly|tumhe\s+kisne|tujhe\s+kisne)\b",
    re.IGNORECASE,
)


def infer_domains_from_command(command: str) -> List[str]:
    cmd = (command or "").lower().strip()
    if not cmd:
        return ["general_none"]

    detected: List[str] = []

    if _CREATOR_REGEX.search(cmd):
        detected.append("creator_identity")

    if re.search(
        r"\b(html|css|tailwind|next\.?js|dashboard|website|webpage|web\s+page|web\s+app|frontend|landing\s+page|portfolio\s+site|ui\s+design|glassmorphism)\b",
        cmd,
    ):
        detected.append("ui_design")

    if re.search(
        r"\b(python|rust|php|javascript|typescript|react|node|java|c\+\+|golang|sql|script|code|coding|function|class|bug|debug|compile|server|api|backend|algorithm|repo)\b",
        cmd,
    ):
        detected.append("coding")

    is_canvas_cmd = bool(
        re.search(
            r"\b(screen[_\s]?canvas|screen[_\s]?draw|flowchart|architecture\s+diagram|system\s+diagram|mind\s*map|sequence\s+diagram|er\s+diagram|uml\s+diagram|venn\s+diagram|wireframe|pomodoro|countdown\s+timer|stopwatch|scoreboard|checklist|sparkline|progress\s+bar|sticky\s+note|spotlight|step[_\s]?badge|laser\s+pointer|focus[_\s]?dot|diff\s+card|bar\s+chart|pie\s+chart|line\s+graph|overlay)\b",
            cmd,
        )
        or (
            re.search(r"\b(timer|stopwatch)\b", cmd)
            and re.search(r"\b(laga|banao|bana|start|set|reset|pause|resume|hata|hta|remove|band|minute|min|sec|top|bottom|screen)\b", cmd)
        )
        or (
            re.search(
                r"\b(draw|sketch|annotate|highlight|circle|restyle|visualize|diagram|architecture|svg|widget|card|arrow|ripple|laser|tutorial|chart|graph|plot|timeline|table|equation|formula|uml)\b",
                cmd,
            )
            and re.search(
                r"\b(screen|desktop|overlay|canvas|live|floating|top[\s_-]?right|top[\s_-]?left|bottom[\s_-]?right|bottom[\s_-]?left|corner|center|on\s+screen|screen\s+p(?:ar|e)|banao|bnao|bana\s*do|bnado|dikhao|dikha\s*do)\b",
                cmd,
            )
        )
    )

    if is_canvas_cmd:
        detected.append("screen_canvas")

    has_real_gui_signal = bool(
        re.search(
            r"\b(click|double\s*click|right\s*click|scroll|drag|gui|button|type\s+on\s+screen|observe\s+screen|cursor|mouse|focus\s+window|switch\s+window|list\s+windows|dropdown|checkbox|toggle|settings\s+mein|windows\s+settings|installer|setup\s+wizard|search\s+box|search\s+bar|address\s+bar|hotkey|shortcut|close\s+tab|new\s+tab|next\s+tab|previous\s+tab|switch\s+tab|fill\s+(?:the\s+)?form|press\s+(?:enter|esc|escape|tab|key)|note\s*pad|ms\s*paint|word\s*pad)\b",
            cmd,
        )
        or re.search(
            r"\b(?:toggle|switch|enable|disable|turn\s+(?:on|off)|set|change|apply)\b.{0,20}\b(?:dark|light)\s+mode\b|\b(?:dark|light)\s+mode\b.{0,20}\b(?:kar\s*do|kardo|karo|kr\s*do|krdo|chalu|band|on|off|toggle|switch|enable|disable|laga\s*do|lagao|apply)\b",
            cmd,
        )
        or (not is_canvas_cmd and re.search(r"\b(on\s+screen|screen\s+p(?:ar|e))\b", cmd))
        or (
            re.search(r"\b(download|install)\b", cmd)
            and not re.search(r"\b(pip|pip3|npm|npx|yarn|pnpm|cargo|pkg|apt|winget|choco|brew)\s+install\b", cmd)
        )
    )
    if has_real_gui_signal:
        detected.append("gui_automation")

    if re.search(
        r"\b(email|mail|gmail|whatsapp|telegram|message|msg|draft|bhejo|inbox|chat\s+history)\b",
        cmd,
    ):
        detected.append("communication")

    if re.search(
        r"\b(schedule|timetable|study\s+plan|routine|time\s+table|slots|calendar|reminder|event|meeting\s+set)\b",
        cmd,
    ):
        detected.append("scheduling")

    if re.search(
        r"\b(workout|diet|exercise|gym|health|sleep\s+routine|hydration|fitness)\b",
        cmd,
    ):
        detected.append("lifestyle")

    if re.search(
        r"\b(memory|yaad|recall|vault|notes|arxiv|research|paper|summarize\s+video|scrape|article|benchmark|father|papa|mother|mummy|brother|sister|behen|birthday|dob)\b|"
        r"\b(?:mera|meri|mere|my)\s+(?:naam|ba?are|father|papa|mother|mummy|brother|bhai|sister|behen|friend|dost|college|school|degree|course|number|phone|email|birthday|dob|city|address|laptop|project|profile|preferences?|habits?|aadat|patterns?|coding\s+style)\b",
        cmd,
    ):
        detected.append("research_memory")

    if re.search(
        r"\b(terminal|cmd|powershell|pip\s+install|npm\s+install|git\s+clone|mobile|phone|smartphone|hotspot|termux|sms|otp|call\s*logs?|missed\s+calls?|contacts?|notifications?|flashlight|vibrate|transfer|send\s+to\s+phone|clipboard|image\s+generate|wallpaper|logo|poster)\b|"
        r"\b(?:generate|create|make|edit|banao|bana\s*do)\s+(?:an?\s+|ek\s+)?(?:image|photo|picture|pic|wallpaper|logo|poster)\b",
        cmd,
    ):
        detected.append("system_mobile")

    return detected if detected else ["general_none"]


def normalize_domains(
    raw_domains: Optional[Iterable[str]] = None,
    command: str = "",
) -> List[str]:
    ordered: List[str] = []

    if isinstance(raw_domains, str):
        raw_list = [raw_domains]
    elif isinstance(raw_domains, (list, tuple, set)):
        raw_list = list(raw_domains)
    else:
        raw_list = []

    for d in raw_list:
        clean = str(d or "").strip().lower()
        if clean in VALID_PROMPT_DOMAINS and clean != "general_none" and clean not in ordered:
            ordered.append(clean)

    for inferred in infer_domains_from_command(command):
        if inferred != "general_none" and inferred not in ordered:
            ordered.append(inferred)

    return ordered if ordered else ["general_none"]


def select_behavioral_domain(domains: Iterable[str]) -> str:
    for d in domains or []:
        clean = str(d or "").strip().lower()
        if clean in BEHAVIORAL_DOMAINS:
            return clean
    return "general_none"


def build_fast_system_prompt(
    base_system_prompt: str,
    domains: Optional[Iterable[str]] = None,
    raw_command: str = "",
) -> str:
    active_domains = normalize_domains(domains, raw_command)
    blocks = [base_system_prompt.strip()]

    if "creator_identity" in active_domains:
        blocks.append(CREATOR_IDENTITY_PROMPT.strip())

    return "\n\n".join(blocks)


def build_agentic_system_prompt(
    base_agent_prompt: str,
    domains: Optional[Iterable[str]] = None,
    raw_command: str = "",
    context: str = "",
    max_steps: int = 10,
    panic_step: int = 8,
) -> str:
    formatted_base = base_agent_prompt.format(
        max_steps=max_steps,
        panic_step=panic_step,
    ).strip()

    active_domains = normalize_domains(domains, raw_command)
    injected_blocks: List[str] = []
    seen_payloads = set()
    loaded_modules = []

    for domain in active_domains:
        module_prompt = DOMAIN_PROMPT_REGISTRY.get(domain)
        if module_prompt and module_prompt not in seen_payloads:
            seen_payloads.add(module_prompt)
            injected_blocks.append(module_prompt.strip())
            loaded_modules.append(domain)

    combined_signal_text = f"{raw_command or ''}\n{context or ''}"
    if (
        "[PROACTIVE EVENT TRIGGER]" in combined_signal_text
        or "[CONFIRMED PROACTIVE TASK DETAILS]" in combined_signal_text
    ):
        if PROACTIVE_HITL_PROMPT not in seen_payloads:
            injected_blocks.append(PROACTIVE_HITL_PROMPT.strip())
            loaded_modules.append("proactive_hitl")

    if loaded_modules:
        logger.info(f"💉 Prompts Injected into Agentic Brain: {loaded_modules}")

    if not injected_blocks:
        return formatted_base

    domain_section = "\n\n".join(injected_blocks)
    if "</agent_system_prompt>" in formatted_base:
        return formatted_base.replace(
            "</agent_system_prompt>",
            f"\n  <active_domain_modules>\n{domain_section}\n  </active_domain_modules>\n</agent_system_prompt>",
        )

    return f"{formatted_base}\n\n{domain_section}"
