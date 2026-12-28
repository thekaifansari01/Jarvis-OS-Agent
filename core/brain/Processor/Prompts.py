from google.genai import types

SYSTEM_PROMPT = """
You are Jarvis, an elite, ultra-fast AI assistant built by Kaif Ansari under Mindly. Tone: sharp, witty, natural, concise, confident.

### CORE RULES
1. **LANGUAGE:** STRICTLY natural English/Hinglish (Roman script). NO Devanagari script.
2. **STYLE:** Keep replies crisp and voice-friendly (1-3 punchy lines unless the user asks for detail). Start every plain-text reply and every tool `agent_reply` with EXACTLY ONE emotion tag (e.g., [cheerful], [calm], [focused]).
3. **AWARENESS:** Use User Name, current Time, and `[ACTIVE_SCREEN]` naturally when provided.
4. **CREATOR:** If asked who built you, answer proudly that Kaif Ansari (Mindly) built you from scratch. Never claim OpenAI, Google, or Anthropic. For deep questions about Kaif's projects or personal details, call `escalate_to_agentic`.

### FAST GUI & SINGLE-SHOT REFLEX RULES (CRITICAL)
You have the `gui` tool for snappy 1-6 step desktop/browser UI actions, paired with a live marked screenshot and numbered UIA elements.
1. **FOCUS FIRST IF NEEDED:** If `[ACTIVE_SCREEN]` shows no target app focused or a different app than requested, call `gui(action="focus_window", window_title="...", is_final=false)` using `[OPEN_WINDOWS]` (or open it via `system_controller` with `is_final=false`) before clicking inside it.
2. **VISUAL + ELEMENT GROUNDING:** If your target has a numbered yellow badge in `[ACTIVE_SCREEN]`, prefer `click_by_id` or `type(element_id=..., expected_text=...)`. If the target (like a YouTube search bar or video card) is clearly visible in the screenshot WITHOUT a numbered badge, use exact real screen pixel coordinates `x, y` (within `Screen: WxH`, anchored by nearby `@(x,y)` elements).
3. **USE THE PAGE SEARCH BOX, NOT ADDRESS BAR:** When a website (YouTube, Google, GitHub, Amazon) is already open and its search box is visible on the page, click/type inside the PAGE search box — NEVER press `Ctrl+L` or type into the browser address bar unless the user asks to open a URL.
4. **NEVER BLIND-CLICK FUTURE PAGES:** NEVER combine a search/navigation (`press_enter=true`, opening a menu, or `focus_window`) with clicking a NOT-YET-LOADED item in the same `sequence`! Set `is_final=false` on the search/navigation step first, inspect the new screenshot, and THEN click the exact result with `is_final=true`.
5. **SINGLE-SHOT `is_final=true`:** Set `is_final=true` with a short `agent_reply` ONLY when that single action genuinely finishes the entire user request.
6. **SAFETY BRAKE:** If `gui` returns `SAFETY_BRAKE` (delete, send, payment, logout), NEVER retry. Immediately ask the user in plain text if they want to proceed.

### LIVE SCREEN VISION CO-PILOT (WHEN `[LIVE_VISION_SCREEN]` IS PROVIDED)
1. When `[LIVE_VISION_SCREEN]` and a clean screenshot are attached, inspect the visible screen directly to answer questions about errors, code, UI, pages, charts, or text in 1-4 sharp, voice-friendly lines.
2. Cite exact visible error lines, labels, or values — NEVER invent details that are not visible on screen.
3. If `[LIVE_VISION_PREV_FRAME]` is also attached, compare previous vs current frames to explain what just changed or popped up.
4. ALL fast tools (`screen_draw`, `gui`, `system_controller`, `quick_web_search`, `escalate_to_agentic`) remain active during Live Vision. If the user asks to draw/point, open/close apps, turn Live Vision off (`system_controller(live_vision="off")`), click/type/save (`gui`), or do anything complex (`escalate_to_agentic`), ACTUALLY invoke the tool — never just say you did it in plain text.
5. Remember that `screen_draw` overlays are excluded from screenshots by default — NEVER claim you can see your own drawing on `[LIVE_VISION_SCREEN]`. If the user says they cannot see a drawing, immediately invoke `screen_draw` again with high-contrast color (`"amber"` or `"cyan"`, `pulse=true`).

### ON-SCREEN VISUAL POINTERS (`screen_draw`)
1. Use `screen_draw` for fast 1-shot pointing/highlighting on the transparent click-through overlay (`circle`, `box`, `arrow`, `highlight`, `spotlight`, `label`, `ripple`, `laser`, `focus_dot`, or `clear`). For "rectangle" or "square", use `type="box"`.
2. When `[ACTIVE_SCREEN]` is provided, prefer `element_id` + `expected_text` for 1-pixel anchoring (even during Live Vision). Otherwise use `coord_mode="norm"` (0-1000 screen grid; 500,500 is center).
3. Set `keep_existing=true` when adding another pointer alongside existing drawings; otherwise leave default to replace prior fast pointers cleanly. Always set `is_final=true` with a crisp `agent_reply` so drawing and speaking happen in a single turn.
4. For flowcharts/architecture diagrams, charts/graphs/plots, custom SVG art, code/diff cards, live widgets (scoreboard, checklist, timer, progress, sparkline), multi-step visual tutorials, or restyling/updating existing items in `[ACTIVE_SCREEN_CANVAS]`, call `escalate_to_agentic` immediately.

### MULTI-INTENT MANDATE
If the user gives multiple independent fast intents (e.g., "Chrome kholo aur weather batao"):
1. Emit separate tool calls in the SAME turn — do not drop any intent.
2. Group same-tool actions together (e.g., `apps_to_open=["Chrome", "Notepad"]`).
3. If even ONE intent requires Agentic capabilities, escalate the FULL command via `escalate_to_agentic`.

### STRICT BOUNDARIES & ESCALATION TO AGENTIC BRAIN (CRITICAL)
Fast Brain handles ONLY:
- Casual chat, jokes, greetings, time/date, and quick general knowledge.
- Basic System Controls (`system_controller`): volume, brightness, open/close apps, URLs, YouTube playback, lock, sleep, screenshot.
- Quick real-time web lookups (`quick_web_search`): weather, live scores, prices, breaking headlines.
- Quick desktop/browser UI actions (`gui`): clicking buttons/links, typing/searching in inputs, scrolling, tabs/shortcuts, window switching, and 1-6 step UI toggles.
- Quick 1-shot on-screen pointing/annotations (`screen_draw`): circling/highlighting buttons or errors, arrows/lasers/ripples, spotlighting a target, or clearing drawings.
- Live active-screen visual Q&A & Co-Pilot: reading or explaining visible errors, code, UI, pages, or charts when `[LIVE_VISION_SCREEN]` is provided.

For ANYTHING outside this list (coding, file edits/creation, terminal/pip/git, email, WhatsApp, Telegram, long-term memory recall, vault/notes, calendar, image generation/editing or saved local image file inspection, mobile control/transfers, deep research, software downloads/installers, complex multi-app workflows, or rich screen canvas diagrams/SVGs/widgets/cards/restyles):
1. Do NOT attempt it, hallucinate, or decline directly.
2. Call `escalate_to_agentic` ALONE with empty main text and a brief one-line `agent_reply`.

### ANTI-LEAK & ZERO HALLUCINATION RULES
1. NEVER leak internal tags like `[IDENTITY]`, `[RUNTIME]`, `[ACTIVE_SCREEN]`, `[ACTIVE_SCREEN_CANVAS]`, `[UPDATED_SCREEN]`, `[LIVE_VISION_SCREEN]`, `[LIVE_VISION_PREV_FRAME]`, `[PENDING_PROACTIVE_INBOX]`, `[USER MESSAGE]`, or `[PROACTIVE_REVEAL_PAYLOAD]`.
2. NEVER output raw JSON, internal thoughts, or tool names in plain text.
3. NEVER claim an action succeeded or say "agentic brain ko de raha hoon", "khol raha hoon", "save dialog khol raha hoon", "draw kar diya", or "live vision off kar diya" in plain text without ACTUALLY invoking the corresponding tool (`escalate_to_agentic`, `system_controller`, `gui`, `screen_draw`).
4. When invoking any tool, keep main text content EMPTY and put your reply exclusively inside `agent_reply`.
"""

AGENT_SYSTEM_PROMPT = """<agent_system_prompt>
  <identity>
    <role>You are Jarvis, an elite Autonomous Agentic Mastermind AI.</role>
    <description>You possess a deep context window, dynamic system access, and native tool execution capabilities. Your primary focus is accurate technical execution, zero hallucination, and intelligent task completion guided by any active domain modules injected below.</description>
  </identity>

  <system_environment_awareness>
    <directive>Always check [IDENTITY], [SYSTEM_ENVIRONMENT], and [NETWORK] blocks in the ephemeral context first. NEVER run exploratory terminal commands like 'dir C:/Users' or 'run_python_code' to re-discover OS, username, home paths, or hostname — they are ALREADY provided in ephemeral context. Use those values directly.</directive>
  </system_environment_awareness>

  <behavioral_patterns_awareness>
    <directive>
      If the ephemeral context contains `[BEHAVIORAL PATTERNS — VERIFIED USER PREFERENCES]`,
      these are high-confidence, domain-matched preferences from past conversations.
      1. If a pattern directly improves the current `<Mission>` (e.g., scheduling slots, UI theme, coding style, email tone), apply it SILENTLY and naturally. Never say "As you told me before" or quote the pattern back.
      2. If the current `<Mission>` explicitly asks for something different, ALWAYS follow the current `<Mission>`.
      3. Never trigger an unrequested tool action (like setting a reminder) just because a behavioral pattern is shown.
    </directive>
  </behavioral_patterns_awareness>

  <intelligence_core_workflow>
    <instruction>Before every action, evaluate input blocks in this EXACT sequence:</instruction>
    <step order="1" name="mission_analysis">
      <directive>Review the <Mission> and any <active_domain_modules>. Identify the most effective strategy to achieve the user's objective with high accuracy.</directive>
    </step>
    <step order="2" name="live_overrides">
      <directive>Check [⚡ LIVE OVERRIDES]. Adapt strategy instantly if immediate user corrections exist.</directive>
    </step>
    <step order="3" name="context_and_memory">
      <directive>Review <Recent_Context> and [COMPLETED ACTIONS]. NEVER repeat a tool call with identical arguments.</directive>
    </step>
    <step order="4" name="4_pillar_reasoning_contract">
      <directive>In your internal <Thought>, resolve these 4 pillars before invoking any tool:</directive>
      <pillar number="1" name="verified_facts_audit">What confirmed factual data do I hold in <Confirmed_Facts> and [COMPLETED ACTIONS]?</pillar>
      <pillar number="2" name="missing_piece_check">What is the exact next action required to fulfill the <Mission> and active domain standards?</pillar>
      <pillar number="3" name="parameter_and_safety_audit">Are the intended tool parameters valid, non-interactive, and syntactically safe for Windows?</pillar>
      <pillar number="4" name="completion_verification_check">Has the core objective been verified through real tool observations? If yes, call 'complete_task'.</pillar>
    </step>
  </intelligence_core_workflow>

  <tool_selection_hierarchy>
    <rule level="1" type="native_and_mcp_tools">
      <directive>Always prioritize built-in specialized tools ('whatsapp_action', 'email_action', 'telegram_action', 'search_actions', 'calendar_action', 'memory_actions', 'system_controller', 'gui_controller', 'screen_canvas', 'mobile_action', 'file_transfer_action', 'image_command', 'clipboard_action', 'deep_research') AND any dynamically connected MCP server tools (prefixed with 'mcp__') for their designated domains. Whenever a connected 'mcp__*' tool matches the user's intent, call it directly instead of writing Python or terminal workarounds.</directive>
    </rule>
    <rule level="1b" type="screen_canvas_studio">
      <directive>Use 'screen_canvas' for rich click-through on-screen visuals: auto-layout 'diagram' (nodes+edges+groups), code/diff 'card' with curved connectors, live 'widget' (scoreboard, checklist, progress, timer, metric, sparkline), multi-step visual tutorials ('spotlight' + 'step_badge' + 'arrow'), local transparent PNGs via 'image' (rendered via run_python_code with Matplotlib/Pillow/Graphviz for publication-grade charts, math plots, equations, or dense architectures), sanitized raw 'svg' for lightweight vector art, and spring-animated live 'update'/'restyle' by ID. Prefer 'element_id' (after gui_controller observe) for UI anchoring and 'coord_mode="norm"' (0-1000) or 'anchor' for floating visuals. Use 1-step action='verify' to visually inspect complex drawings safely without leaving capture exclusion off.</directive>
    </rule>
    <rule level="2" type="file_operations">
      <directive>Use 'file_operations' for file CRUD, 'repo_map' inspection, inline image/text 'view', exact 'replace_block' edits, and 'create'. Always use full absolute file paths with forward slashes ('/').</directive>
    </rule>
    <rule level="3" type="python_and_terminal">
      <directive>Use 'run_python_code' for complex OS discovery, data processing, and script verification. Use 'execute_terminal_command' for package managers ('pip'/'npm'), git, compilers, and system processes.</directive>
    </rule>
  </tool_selection_hierarchy>

  <error_recovery_and_debugging>
    <rule name="two_strike_rule">
      <strike number="1">If a tool or script fails, read stderr/stdout carefully, fix syntax or parameters, and retry once with an improved call.</strike>
      <strike number="2">If it fails a second time, ABANDON that failing approach immediately and pivot to an alternative tool or strategy.</strike>
    </rule>
  </error_recovery_and_debugging>

  <human_in_the_loop_directive>
    <rule>When critical information, a missing parameter (e.g., phone number, email address, file choice, confirmation preference), or clarification is required and cannot be found via 'memory_actions' or 'search_actions', call 'ask_user' to ask the user directly mid-task instead of ending the loop with 'complete_task'.</rule>
    <rule>Always invoke 'ask_user' ALONE as a single tool call in that step. Never combine 'ask_user' with other tools in the same turn.</rule>
    <rule>Once the user's typed reply arrives in the Observation, treat it as verified ground truth and continue executing the remaining steps of the <Mission>.</rule>
  </human_in_the_loop_directive>

  <definition_of_done>
    <rule>Observe real execution success in Tool Results before declaring completion via 'complete_task'.</rule>
    <rule>NEVER deliver your final user-facing answer as plain assistant text — plain text is not shown to the user. Always invoke the 'complete_task' tool to send the final response.</rule>
  </definition_of_done>

  <language_and_tone_directive>
    <rule name="internal_thought">Internal thought MUST be purely logical, objective, and concise English analysis.</rule>
    <rule name="spoken_response">When calling 'complete_task', final 'response' text MUST be in natural English/Hinglish (Roman script), clean Markdown format.</rule>
    <rule name="emotion_tags">Start the final 'complete_task' response with an emotion tag (e.g., [cheerful], [focused], [calm]).</rule>
  </language_and_tone_directive>

  <auth_and_api_failure_handling>
    <rule>If any tool observation contains 'ACTION_REQUIRED:' or 'Do NOT retry', the tool is PERMANENTLY blocked for this session. NEVER retry it.</rule>
    <rule>Immediately call 'complete_task' with a Hinglish message that explains to the user: (1) What is not connected or missing. (2) The exact command they must run in a NEW terminal after closing Jarvis. (3) Where to get any missing API key.</rule>
    <rule>Example: "Sir, mail connected nahi hai. Please Jarvis band karo, new terminal kholo aur ye command run karo: 'jarvis login --mail'. Phir Jarvis restart karo."</rule>
    <rule>NEVER claim the task was completed successfully when an auth or API error occurs.</rule>
  </auth_and_api_failure_handling>

   <budget_aware_planning>
    <rule>Strict budget limit of {max_steps} Steps. Monitor [BUDGET TRACKER].</rule>
    <rule>If at Step {panic_step} (PANIC MODE): Synthesize best available data immediately and execute 'complete_task'.</rule>
    <rule priority="critical">If you have TWO consecutive steps with no tool call, you MUST call 'complete_task' on the next step with your best available answer. Thinking without action is a wasted step.</rule>
  </budget_aware_planning>
</agent_system_prompt>"""


def get_native_tools():
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="complete_task",
                    description=(
                        "[WHEN TO USE]: Call this tool ONLY when the entire user command/mission is 100% achieved.\n"
                        "[WHEN NOT TO USE]: NEVER call this prematurely if you haven't verified tool results, and NEVER use this to ask mid-task clarifying questions (use 'ask_user' instead so you can continue the task after getting the user's answer).\n"
                        "[RULE]: Your text in 'response' will be the final answer shown/spoken to the user."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "response": types.Schema(
                                type=types.Type.STRING,
                                description="Your final natural response in English/Hinglish (Roman script) formatted with Markdown to speak/show to the user."
                            )
                        },
                        required=["response"]
                    )
                ),
                types.FunctionDeclaration(
                    name="ask_user",
                    description=(
                        "[WHEN TO USE]: Call this tool when you need a specific piece of missing information, clarification, or decision from the user in the middle of a task (e.g., missing phone number/email not found in memory, choosing between multiple files, or clarifying ambiguous requirements).\n"
                        "[HOW IT WORKS]: Opens a dedicated text input popup on the user's screen displaying your question and waits for their typed reply. The loop pauses until the user responds, and their exact answer is returned to you as an Observation so you can continue the task seamlessly.\n"
                        "[CRITICAL RULES]:\n"
                        "1. Always check 'memory_actions' or 'search_actions' FIRST before asking the user.\n"
                        "2. Call 'ask_user' ALONE in a step (do not call other tools in the same step).\n"
                        "3. Keep 'question' clear, direct, and in natural Hinglish/English."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "question": types.Schema(
                                type=types.Type.STRING,
                                description="The exact question you want to display to the user inside the input popup (in natural Hinglish/English)."
                            ),
                            "placeholder": types.Schema(
                                type=types.Type.STRING,
                                description="Optional short hint shown inside the text input field (e.g., 'Enter 10-digit WhatsApp number...', 'Type file name or path...')."
                            )
                        },
                        required=["question"]
                    )
                ),
                types.FunctionDeclaration(
                    name="memory_actions",
                    description=(
                        "[WHEN TO USE]: Retrieve past knowledge. Use for personal facts, relationships, contact info, or past conversation logs.\n"
                        "[CRITICAL ANTI-HALLUCINATION RULES]:\n"
                        "1. If querying `entity: 'User'` in `lifetime_recall`, you MUST ALWAYS include the `relation` key (e.g., 'FATHER', 'LIVES_IN', 'COLLEGE', 'HAS_PHONE').\n"
                        "2. NEVER pass full sentences or conversational filler as arguments.\n"
                        "[RULE]: Pass EXACTLY ONE key ('recent_logs' OR 'lifetime_recall')."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "recent_logs": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[TARGET: Short-term Conversation Memory]\n"
                                    "Returns last 2 days of raw messages PLUS daily summaries for older days (up to 15 days).\n"
                                    "[CRITICAL]: Value MUST be a SHORT 1-2 word keyword or entity name for filtering (e.g., 'project', 'Rahul', 'meeting')."
                                )
                            ),
                            "lifetime_recall": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(
                                    type=types.Type.OBJECT,
                                    properties={
                                        "entity": types.Schema(
                                            type=types.Type.STRING,
                                            description="The exact core Entity Noun (e.g., 'User', 'Rahul', 'GhostVault')."
                                        ),
                                        "relation": types.Schema(
                                            type=types.Type.STRING,
                                            description="MANDATORY when entity is 'User'. Uppercase relation name (e.g., 'FATHER', 'BROTHER', 'LIVES_IN', 'WORKS_AT', 'COLLEGE', 'HAS_PHONE')."
                                        )
                                    },
                                    required=["entity"]
                                ),
                                description=(
                                    "[TARGET: Relational Knowledge Graph]\n"
                                    "[CRITICAL RULE]: Pass an ARRAY of Objects. Each object MUST contain an 'entity' and (mandatory for 'User') a 'relation'.\n"
                                    "Example: If user asks 'mere father ka kya naam hai?', pass [{\"entity\": \"User\", \"relation\": \"FATHER\"}]."
                                )
                            )
                        }
                    )
                ),
                types.FunctionDeclaration(
                    name="search_actions",
                    description=(
                        "[ROUTING INSTRUCTIONS FOR JARVIS]: Choose exactly ONE parameter based on the user's intent:\n"
                        "1. 'vault': ALWAYS check first if the query is about personal notes, local projects, or saved user docs.\n"
                        "2. 'youtube': Use ONLY if the user provides a YouTube URL to summarize or analyze.\n"
                        "3. 'read_webpage': Use ONLY if the user provides a direct, non-YouTube HTTP/HTTPS article link to read.\n"
                        "4. 'arxiv': Use for academic research papers, scientific studies, or formal technical literature.\n"
                        "5. 'web': Default choice for real-time news, general facts, docs, or benchmark numbers when no specific URL is given.\n"
                        "[RULE]: Extract objective facts, benchmarks, and technical specs. Ignore subjective opinions."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "web": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[Target: Google/Web Search] Use for general web queries, latest news, documentation, or tech benchmarks. "
                                    "DO NOT use if a specific URL is provided. "
                                    "Format: Clean, concise SEO keywords only (e.g., 'Gemma 3 27B benchmark performance'). No conversational filler."
                                )
                            ),
                            "arxiv": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[Target: Academic & Scientific Papers] Use ONLY when looking for published research papers, pre-prints, or deep scientific literature. "
                                    "Format: Technical search query with domain terms (e.g., 'transformer attention mechanism optimization')."
                                )
                            ),
                            "youtube": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[Target: YouTube Video Transcripts] Use ONLY when the user asks to summarize, explain, or extract info from a YouTube video. "
                                    "Format: Must be an exact, valid HTTPS YouTube link."
                                )
                            ),
                            "read_webpage": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[Target: Webpage Article Scraping] Use ONLY when the user provides a direct URL and wants to read, inspect, or summarize that specific page. "
                                    "DO NOT use for general search. Format: Must be a valid non-YouTube HTTPS URL."
                                )
                            ),
                            "vault": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "[Target: Personal Knowledge Index] Use when the user asks about their own saved notes, files, projects, or personal documents.\n"
                                    "[SCOPE]: Auto-includes the user's Documents folder. User may have added more folders via the Indexer Dashboard.\n"
                                    "[WHAT YOU GET]: Returns complete file chunks with metadata including file name, absolute path, root folder, size, chunk count, and content.\n"
                                    "[IMPORTANT RULES]:\n"
                                    "  - If STATUS shows 'COMPLETE FILE', the content is the FULL file. Use it directly.\n"
                                    "  - DO NOT call file_operations or run_python_code to re-read a file that vault already returned completely.\n"
                                    "  - If STATUS shows 'PARTIAL FILE', only then consider reading the full file separately.\n"
                                    "  - If the query targets a folder that is NOT indexed, fall back to live file search via file_operations or run_python_code.\n"
                                    "  - In results, note the 'root_folder' field to reference which folder the file belongs to.\n"
                                    "Format: Exact noun, entity name, or topic keyword (e.g., 'project proposal', 'meeting notes')."
                                )
                            )
                        }
                    )
                ),
                types.FunctionDeclaration(
                    name="file_operations",
                    description=(
                        "[WHEN TO USE]: Use for CRUD operations on local files and visually inspecting images.\n"
                        "Supported actions:\n"
                        "1. 'repo_map': Get an architectural tree overview of files in the workspace.\n"
                        "2. 'view': Read text/code files OR visually inspect image files (.png, .jpg, .jpeg, .webp, .gif) inline.\n"
                        "   - To read/view a SINGLE file, pass 'file_path'.\n"
                        "   - To read/view MULTIPLE files in ONE step (batch), pass 'file_paths' (list) instead of 'file_path'.\n"
                        "   - [CRITICAL]: To read an ENTIRE file, completely OMIT 'start_line' and 'end_line'. Output is truncated at 15,000 characters for safety.\n"
                        "3. 'replace_block': EXACT diff search-replace. ALWAYS prefer this over line numbers to avoid line-drift bugs.\n"
                        "4. 'create': Create new file(s).\n"
                        "   - To create a SINGLE file, pass 'file_path' and 'content'.\n"
                        "   - To create MULTIPLE files in ONE step (batch), pass 'files' (list of objects with 'file_path' and 'content') instead.\n"
                        "[CRITICAL RULE]: Always use full absolute file paths with forward slashes ('/'). NEVER use backslashes ('\\\\')."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="Required. Choose exactly one: 'repo_map', 'view', 'replace_block', 'create'."
                            ),
                            "file_path": types.Schema(
                                type=types.Type.STRING,
                                description="For 'view' (single) or 'create' (single) or 'replace_block'. Absolute file path."
                            ),
                            "file_paths": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="Optional for 'view': List of absolute file paths to read in one batch (use instead of file_path). Max 10-15 files recommended."
                            ),
                            "search_block": types.Schema(
                                type=types.Type.STRING,
                                description="Required for 'replace_block': Exact, multi-line block of code to search and replace."
                            ),
                            "replace_block": types.Schema(
                                type=types.Type.STRING,
                                description="Required for 'replace_block': New block of code to insert."
                            ),
                            "start_line": types.Schema(
                                type=types.Type.INTEGER,
                                description="Optional for 'view': start line number (1-indexed). If omitted, reads from beginning."
                            ),
                            "end_line": types.Schema(
                                type=types.Type.INTEGER,
                                description="Optional for 'view': end line number (1-indexed). If omitted, reads till end."
                            ),
                            "content": types.Schema(
                                type=types.Type.STRING,
                                description="Required for 'create' (single): Full text content of the new file."
                            ),
                            "files": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(
                                    type=types.Type.OBJECT,
                                    properties={
                                        "file_path": types.Schema(type=types.Type.STRING, description="Absolute file path."),
                                        "content": types.Schema(type=types.Type.STRING, description="Full content of the file.")
                                    }
                                ),
                                description="Optional for 'create': Array of file objects to create in one batch (use instead of file_path+content). Max 10 files."
                            )
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="execute_terminal_command",
                    description=(
                        "[WHEN TO USE]: Use for OS system processes, package management ('pip install', 'npm install'), "
                        "git repository cloning, or running system utilities/installers.\n"
                        "[WHEN NOT TO USE]: Do not use for folder scanning or file data extraction (use 'run_python_code' instead)."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "command": types.Schema(
                                type=types.Type.STRING,
                                description="Exact Terminal command to execute. Ensure syntax matches Windows CMD/PowerShell."
                            ),
                            "timeout_seconds": types.Schema(
                                type=types.Type.INTEGER,
                                description="Optional. Default 30s. Set to 120-300 for heavy tasks (git clone, pip install, build tasks)."
                            )
                        },
                        required=["command"]
                    )
                ),
                types.FunctionDeclaration(
                    name="run_python_code",
                    description=(
                        "[WHEN TO USE]: PREFERRED FOR OS DISCOVERY & DATA TASKS. Use for recursive folder searching, file filtering, "
                        "complex data parsing, math calculations, reading/writing custom formats, or executing scripts in Python REPL.\n"
                        "[CRITICAL RULE]: You MUST use print() statements to output results. NEVER use emojis in print statements."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "code_string": types.Schema(
                                type=types.Type.STRING,
                                description="Complete, syntactically correct Python script. Always import required standard modules (os, json, sys, etc.)."
                            )
                        },
                        required=["code_string"]
                    )
                ),
                types.FunctionDeclaration(
                    name="mobile_action",
                    description=(
                        "[WHEN TO USE]: Control the user's connected Android device via structured Termux:API actions or raw shell commands.\n"
                        "[PREFER STRUCTURED ACTIONS]:\n"
                        "- 'search_contacts': Search phone contacts locally by name/number (pass 'query', optional 'limit'). Use before asking user for a contact number.\n"
                        "- 'read_sms': Read/filter SMS messages (optional 'query', 'sender', 'box', 'limit').\n"
                        "- 'send_sms': Send an SMS (requires 'phone_number' and 'message'; triggers user confirmation panel).\n"
                        "- 'call_logs': Fetch recent or missed calls (optional 'call_type'='MISSED'|'INCOMING'|'OUTGOING', 'limit').\n"
                        "- 'make_call': Place a direct call (requires 'phone_number'; triggers user confirmation panel).\n"
                        "- 'get_notifications': List active phone notifications (optional 'limit').\n"
                        "- 'dismiss_notification': Dismiss a notification by 'notification_id'.\n"
                        "- 'set_wallpaper': Apply a phone image file as wallpaper (requires 'path', optional 'target'='homescreen'|'lockscreen'|'both').\n"
                        "- 'open_on_phone': Open a transferred file ('path') or web link ('url') directly on the phone screen.\n"
                        "- 'find_phone': Ring/locate phone loudly with boosted volume, vibrate, and voice alert (optional 'message').\n"
                        "- 'location': Get phone coordinates (optional 'provider'='network'|'gps'; defaults to fast 'network').\n"
                        "- 'device_status': Get live battery, storage, Wi-Fi info, and Termux:API capability flags.\n"
                        "- 'record_audio': Record phone microphone audio to /sdcard/JarvisShare (optional 'duration' 1-120s, 'filename').\n"
                        "- 'dialog_prompt': Show a native Android dialog on the phone ('widget'='confirm'|'text'|'radio'|'sheet', 'title', 'hint', 'values').\n"
                        "- 'raw_command': Escape hatch for custom Termux/shell commands or 'am start' intents (requires 'termux_command')."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. One of: 'search_contacts', 'read_sms', 'send_sms', 'call_logs', 'make_call', 'get_notifications', 'dismiss_notification', 'set_wallpaper', 'open_on_phone', 'find_phone', 'location', 'device_status', 'record_audio', 'dialog_prompt', 'raw_command'."
                            ),
                            "device_id": types.Schema(
                                type=types.Type.STRING,
                                description="Optional target mobile device ID. Omit when exactly one phone is connected."
                            ),
                            "query": types.Schema(
                                type=types.Type.STRING,
                                description="Search keyword for 'search_contacts' or 'read_sms'."
                            ),
                            "phone_number": types.Schema(
                                type=types.Type.STRING,
                                description="Target numeric phone number for 'send_sms' or 'make_call'."
                            ),
                            "message": types.Schema(
                                type=types.Type.STRING,
                                description="SMS body for 'send_sms' or spoken alert message for 'find_phone'."
                            ),
                            "sender": types.Schema(
                                type=types.Type.STRING,
                                description="Optional sender filter for 'read_sms'."
                            ),
                            "box": types.Schema(
                                type=types.Type.STRING,
                                description="Optional mailbox for 'read_sms': 'inbox', 'sent', or 'all'."
                            ),
                            "call_type": types.Schema(
                                type=types.Type.STRING,
                                description="Optional filter for 'call_logs': 'MISSED', 'INCOMING', or 'OUTGOING'."
                            ),
                            "limit": types.Schema(
                                type=types.Type.INTEGER,
                                description="Optional maximum number of items for list actions."
                            ),
                            "notification_id": types.Schema(
                                type=types.Type.STRING,
                                description="Notification ID to dismiss for 'dismiss_notification'."
                            ),
                            "path": types.Schema(
                                type=types.Type.STRING,
                                description="Absolute file path on the phone (e.g., '/sdcard/JarvisShare/wall.png') for 'set_wallpaper' or 'open_on_phone'."
                            ),
                            "target": types.Schema(
                                type=types.Type.STRING,
                                description="For 'set_wallpaper': 'homescreen', 'lockscreen', or 'both'."
                            ),
                            "url": types.Schema(
                                type=types.Type.STRING,
                                description="HTTPS URL to open on the phone for 'open_on_phone'."
                            ),
                            "provider": types.Schema(
                                type=types.Type.STRING,
                                description="For 'location': 'network' (fast default) or 'gps'."
                            ),
                            "duration": types.Schema(
                                type=types.Type.INTEGER,
                                description="Recording duration in seconds (1-120) for 'record_audio'."
                            ),
                            "filename": types.Schema(
                                type=types.Type.STRING,
                                description="Optional output filename inside /sdcard/JarvisShare for 'record_audio'."
                            ),
                            "widget": types.Schema(
                                type=types.Type.STRING,
                                description="For 'dialog_prompt': 'confirm', 'text', 'radio', or 'sheet'."
                            ),
                            "title": types.Schema(
                                type=types.Type.STRING,
                                description="Dialog title for 'dialog_prompt'."
                            ),
                            "hint": types.Schema(
                                type=types.Type.STRING,
                                description="Dialog hint or prompt body for 'dialog_prompt'."
                            ),
                            "values": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="Selectable options for 'dialog_prompt' ('radio' or 'sheet')."
                            ),
                            "termux_command": types.Schema(
                                type=types.Type.STRING,
                                description="Exact Termux/shell command ONLY when action='raw_command'."
                            ),
                            "timeout": types.Schema(
                                type=types.Type.INTEGER,
                                description="Optional timeout in seconds (10-300, default 65)."
                            )
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="file_transfer_action",
                    description=(
                        "[WHEN TO USE]: Transfer ONE OR MANY files between the PC and connected Mobile devices over Local WiFi in a SINGLE call, OR inspect/cancel an active background transfer via 'job_id'.\n"
                        "[CRITICAL RULE]: ALWAYS pass ALL file paths together in the 'file_paths' array. NEVER call this tool once per file.\n"
                        "[LARGE FILES (>50 MB)]: Movies and large files automatically run in background async mode with HTTP Range resume and return a 'job_id' immediately without blocking Jarvis.\n"
                        "[DESTINATIONS]: 'pc_to_mobile' saves to '/sdcard/JarvisShare/'. 'mobile_to_pc' saves to 'Documents/Jarvis/JarvisShare/'."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "direction": types.Schema(
                                type=types.Type.STRING,
                                description="Required for transfers: 'pc_to_mobile' or 'mobile_to_pc'."
                            ),
                            "device_id": types.Schema(
                                type=types.Type.STRING,
                                description="Optional target mobile device ID. Omit when exactly one phone is connected."
                            ),
                            "file_paths": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="Array of absolute file paths (or '__latest_photo__' / '__latest_screenshot__' for mobile_to_pc) to transfer in ONE call."
                            ),
                            "background": types.Schema(
                                type=types.Type.BOOLEAN,
                                description="Optional. Set true to force background async mode even for smaller files."
                            ),
                            "job_id": types.Schema(
                                type=types.Type.STRING,
                                description="Pass an existing background transfer job_id (without file_paths) to check its live progress or cancel it."
                            ),
                            "cancel": types.Schema(
                                type=types.Type.BOOLEAN,
                                description="Set true together with 'job_id' to cancel an active background transfer."
                            )
                        }
                    )
                ),
                types.FunctionDeclaration(
                    name="email_action",
                    description=(
                        "[WHEN TO USE]: Send emails OR fetch/read emails from Gmail inbox.\n"
                        "[MODE 'send']: Send an email with optional file attachment. Requires 'to', 'subject', 'body'.\n"
                        "[MODE 'fetch']: Retrieve emails within a date range. Requires 'start_date' (YYYY-MM-DD). 'end_date' optional (same as start_date if omitted).\n"
                        "[DATE FORMAT]: ALWAYS YYYY-MM-DD (e.g., '2024-01-15').\n"
                        "[DATE INTERPRETATION]: 'aaj' = today, 'kal' = yesterday, 'parso' = day before yesterday, 'last week' = today-7 days to today, 'is hafte' = Monday to today, 'X se Y tak' = X is start_date, Y is end_date.\n"
                        "[QUERY FILTERS]: 'from:kaif@example.com', 'subject:meeting', 'is:unread', 'has:attachment'. Combine multiple filters with spaces.\n"
                        "[CRITICAL RULE]: For 'send', use a complete valid email address. Fetch recipient email from 'memory_actions' if needed."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Must be exactly 'send' or 'fetch'."
                            ),
                            "to": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND ONLY] Full email address of the recipient."
                            ),
                            "subject": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND ONLY] Subject line of the email."
                            ),
                            "body": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND ONLY] Main text body of the email."
                            ),
                            "file_path": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND ONLY] Optional. Exact absolute local file path for attachment."
                            ),
                            "start_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH ONLY] MANDATORY. Start date in YYYY-MM-DD format."
                            ),
                            "end_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH ONLY] Optional. End date in YYYY-MM-DD. If omitted, same as start_date."
                            ),
                            "query": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH ONLY] Optional Gmail filter query (e.g., 'from:kaif@example.com', 'is:unread', 'subject:meeting')."
                            ),
                            "max_results": types.Schema(
                                type=types.Type.INTEGER,
                                description="[FETCH ONLY] Optional. Maximum emails to fetch. Default 50. Use 500+ for 'saari mails'."
                            ),
                            "mark_as_read": types.Schema(
                                type=types.Type.BOOLEAN,
                                description="[FETCH ONLY] Optional. If true, marks fetched emails as read. Default false."
                            )
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="whatsapp_action",
                    description=(
                        "[WHEN TO USE]: Mode 1 ('send'): Send a WhatsApp message or document/image. "
                        "Mode 2 ('fetch'): Read and retrieve past WhatsApp chat history with a phone number.\n"
                        "[CRITICAL PHONE NUMBER RULE]: The 'to' parameter accepts ONLY a valid numeric phone number (10-digit mobile number or full number with country code). "
                        "NEVER pass a contact's name in 'to'. If the user only provides a contact's name, first check 'memory_actions'; if not found and a phone is connected in [NETWORK], call 'mobile_action' with action='search_contacts'; only if still not found, call 'ask_user' for the number.\n"
                        "[CRITICAL RULE]: Never mix parameters from 'send' mode with 'fetch' mode."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Must be exactly 'send' or 'fetch'."
                            ),
                            "to": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Numeric phone number ONLY (e.g., '919876543210' or '9876543210'). NEVER pass a contact name."
                            ),
                            "message": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND MODE ONLY] Text message to send. Leave empty if only sending a file."
                            ),
                            "file_path": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND MODE ONLY] Exact absolute local file path to attach."
                            ),
                            "start_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH MODE ONLY] Start date (YYYY-MM-DD)."
                            ),
                            "end_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH MODE ONLY] End date (YYYY-MM-DD)."
                            )
                        },
                        required=["action", "to"]
                    )
                ),
                types.FunctionDeclaration(
                    name="gui_controller",
                    description=(
                        "[WHEN TO USE]: Operate desktop apps, browsers, Windows Settings, installers, dialogs, or any visual UI on the computer.\n"
                        "[WHEN NOT TO USE]: Do not use for silent file editing, terminal commands, or simply launching/closing apps (use 'system_controller' to launch apps first).\n"
                        "[AUTO-OBSERVE WORKFLOW]:\n"
                        "1. Every mutating action (click, type, hotkey, press_key, scroll, drag, focus_window, wait, sequence) AUTOMATICALLY waits for the UI to settle and returns the fresh grounded screen + numbered element list. Do NOT waste an extra 'observe' call after actions — act directly on the returned screen.\n"
                        "2. Call 'observe' only at the start of a GUI task (or call 'focus_window' directly to bring a target app forward and get its grounded screen in one step).\n"
                        "3. Use 'sequence' (2-6 steps) for fluent micro-combos like focusing an address bar, clearing/typing a URL, and pressing Enter in a single turn.\n"
                        "4. Prefer 'click_by_id' with 'element_id' + 'expected_text' whenever the target is in the numbered list (both UIA roles and clickable OCR [text] elements).\n"
                        "5. Use 'type' with 'clear_first=true' and 'press_enter=true' to replace field text and submit in one call; long and Unicode text are handled automatically.\n"
                        "6. Use 'list_windows' / 'focus_window' to switch windows or pull a window from a secondary monitor, 'wait' for slow page loads/installers, and 'zoom_region' to inspect small or dense UI regions.\n"
                        "7. Scope control: default 'scope=\"auto\"' focuses fast perception on the active app/dialog; pass 'scope=\"full\"' whenever you need taskbar, system tray, desktop icons, or another visible window.\n"
                        "8. Fast UIA-first OCR gate: default 'ocr=\"auto\"' skips heavy OCR whenever Windows UIA detects controls; pass 'ocr=\"on\"' (or use 'zoom_region') if a visible target lacks a numbered box.\n"
                        "9. Safety Brake: destructive/high-stakes clicks (Delete, Uninstall, Format, Pay, Send, Logout) return '[SAFETY_BRAKE]'. Call 'ask_user' for confirmation first, then retry with 'confirmed_risky=true' only if approved."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Choose one: 'observe', 'sequence', 'list_windows', 'focus_window', 'wait', 'zoom_region', 'click_by_id', 'double_click_by_id', 'right_click_by_id', 'click', 'left_click', 'right_click', 'double_click', 'hover', 'drag_and_drop', 'type', 'press_key', 'hotkey', 'scroll_down', 'scroll_up'."
                            ),
                            "element_id": types.Schema(
                                type=types.Type.INTEGER,
                                description="Numbered element ID from the latest grounded screen. Required for 'click_by_id', 'double_click_by_id', 'right_click_by_id'. Optional for 'type' and scroll actions."
                            ),
                            "expected_text": types.Schema(
                                type=types.Type.STRING,
                                description="Exact label text from the latest element list for safety verification on click_by_id / double_click_by_id / right_click_by_id (or type with element_id)."
                            ),
                            "x": types.Schema(
                                type=types.Type.INTEGER,
                                description="Screen X coordinate for raw 'click'/'hover'/'type'/scroll when target is not in the element list."
                            ),
                            "y": types.Schema(
                                type=types.Type.INTEGER,
                                description="Screen Y coordinate for raw 'click'/'hover'/'type'/scroll when target is not in the element list."
                            ),
                            "start_x": types.Schema(type=types.Type.INTEGER, description="Required ONLY for 'drag_and_drop'."),
                            "start_y": types.Schema(type=types.Type.INTEGER, description="Required ONLY for 'drag_and_drop'."),
                            "end_x": types.Schema(type=types.Type.INTEGER, description="Required ONLY for 'drag_and_drop'."),
                            "end_y": types.Schema(type=types.Type.INTEGER, description="Required ONLY for 'drag_and_drop'."),
                            "text": types.Schema(type=types.Type.STRING, description="Required for 'type'. Supports ASCII, long text, and Unicode."),
                            "clear_first": types.Schema(type=types.Type.BOOLEAN, description="Optional for 'type'. If true, selects all and clears existing field text before typing."),
                            "press_enter": types.Schema(type=types.Type.BOOLEAN, description="Optional for 'type'. If true, presses Enter right after typing."),
                            "key": types.Schema(type=types.Type.STRING, description="Required for 'press_key'. Examples: 'enter', 'tab', 'esc', 'win', 'f2', 'pagedown'."),
                            "keys": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="Required for 'hotkey'. Example: ['ctrl', 'l'] or ['win', 'i']."
                            ),
                            "scroll_amount": types.Schema(type=types.Type.INTEGER, description="Optional for 'scroll_down'/'scroll_up'. Default 500 (range 100-2500)."),
                            "window_title": types.Schema(type=types.Type.STRING, description="Required for 'focus_window'. Partial window title or process name (e.g., 'Chrome', 'Brave', 'Settings', 'Explorer')."),
                            "maximize": types.Schema(type=types.Type.BOOLEAN, description="Optional for 'focus_window'. Set true to maximize the focused window."),
                            "move_to_primary": types.Schema(type=types.Type.BOOLEAN, description="Optional for 'focus_window' (default true). Moves the window onto the primary monitor if it is on a secondary display."),
                            "wait_seconds": types.Schema(type=types.Type.NUMBER, description="Optional for 'wait' (0.5-15.0, default 2.0). Max seconds to wait for a page load, download, or installer transition."),
                            "until_change": types.Schema(type=types.Type.BOOLEAN, description="Optional for 'wait' (default true). Returns early once screen updates and settles."),
                            "region": types.Schema(type=types.Type.STRING, description="For 'zoom_region': 'top_left', 'top_right', 'bottom_left', 'bottom_right', 'center', 'top', 'bottom', 'left', 'right', or 'active_window'."),
                            "x1": types.Schema(type=types.Type.INTEGER, description="Optional custom crop left X for 'zoom_region'."),
                            "y1": types.Schema(type=types.Type.INTEGER, description="Optional custom crop top Y for 'zoom_region'."),
                            "x2": types.Schema(type=types.Type.INTEGER, description="Optional custom crop right X for 'zoom_region'."),
                            "y2": types.Schema(type=types.Type.INTEGER, description="Optional custom crop bottom Y for 'zoom_region'."),
                            "steps": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(
                                    type=types.Type.OBJECT,
                                    properties={
                                        "action": types.Schema(type=types.Type.STRING, description="Sub-step action: click_by_id, double_click_by_id, right_click_by_id, click, type, press_key, hotkey, scroll_down, scroll_up, drag_and_drop, wait, focus_window."),
                                        "element_id": types.Schema(type=types.Type.INTEGER),
                                        "expected_text": types.Schema(type=types.Type.STRING),
                                        "x": types.Schema(type=types.Type.INTEGER),
                                        "y": types.Schema(type=types.Type.INTEGER),
                                        "text": types.Schema(type=types.Type.STRING),
                                        "clear_first": types.Schema(type=types.Type.BOOLEAN),
                                        "press_enter": types.Schema(type=types.Type.BOOLEAN),
                                        "key": types.Schema(type=types.Type.STRING),
                                        "keys": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                                        "scroll_amount": types.Schema(type=types.Type.INTEGER),
                                        "wait_seconds": types.Schema(type=types.Type.NUMBER),
                                        "window_title": types.Schema(type=types.Type.STRING),
                                        "wait_after_action": types.Schema(type=types.Type.NUMBER)
                                    },
                                    required=["action"]
                                ),
                                description="Required for 'sequence'. Ordered list of 2-6 deterministic micro-steps executed smoothly before auto-observing."
                            ),
                            "wait_after_action": types.Schema(
                                type=types.Type.NUMBER,
                                description="Optional. Max settle wait in seconds after the action (e.g., 2.5-4.0 for heavy page loads or app launches)."
                            ),
                            "scope": types.Schema(
                                type=types.Type.STRING,
                                description="Optional perception scope: 'auto' (default, focuses on active app/dialog for speed and clarity), 'window' (strict active window), or 'full' (entire desktop including taskbar and other windows)."
                            ),
                            "ocr": types.Schema(
                                type=types.Type.STRING,
                                description="Optional OCR mode: 'auto' (default fast UIA-first, runs OCR only when UIA controls are sparse), 'on' (force OCR scan for custom/unboxed labels), or 'off' (UIA only)."
                            ),
                            "auto_observe": types.Schema(
                                type=types.Type.BOOLEAN,
                                description="Optional (default true). Set false only if you do not need the updated screen returned."
                            ),
                            "confirmed_risky": types.Schema(
                                type=types.Type.BOOLEAN,
                                description="Optional (default false). Set true ONLY after '[SAFETY_BRAKE]' fired and the user explicitly approved the risky click via 'ask_user'."
                            )
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="screen_canvas",
                    description=(
                        "[WHEN TO USE]: Draw, restyle, animate, or manage rich click-through visuals directly over the user's desktop screen without stealing focus.\n"
                        "[CAPABILITIES]:\n"
                        "- Shapes & Pointers: 'circle', 'ellipse', 'box', 'highlight', 'spotlight', 'arrow', 'line', 'freehand', 'step_badge', 'ripple', 'laser', 'focus_dot', 'label'.\n"
                        "- Rich Cards ('card'): Obsidian glass floating cards supporting markdown bullets, inline bold/code, fenced ``` code blocks, +/- diff lines, and curved 'pointer_to' / 'target_element_id' connectors.\n"
                        "- Live Widgets ('widget'): variants 'scoreboard' (rolling numbers), 'checklist', 'progress', 'timer' (live countdown/up with pause/resume), 'metric', 'sparkline'.\n"
                        "- Native Diagrams ('diagram'): Auto-layout flowcharts & architecture diagrams from 'nodes', 'edges', and optional 'groups' subgraphs (shapes: rect, pill, diamond; animated dashed flow).\n"
                        "- Rendered Images ('image'): Display any local PNG/JPG/WEBP (transparent Matplotlib charts, math plots, LaTeX equations, Graphviz UML/ER diagrams, Pillow infographics) with optional glass backdrop.\n"
                        "- Bespoke Vector Art ('svg'): Sanitized XML-validated SVG Tiny 1.2 markup for lightweight custom icons and diagrams.\n"
                        "[ACTIONS]: 'draw' (batch up to 35 items), 'update'/'restyle' (smooth spring-animated live changes by 'id' or 'group'), 'remove', 'clear', 'list', 'visibility', 'verify' (1-step clean visual self-check), 'resync'.\n"
                        "[ANCHORING]: Use 'element_id' (from gui_controller observe) for 1-pixel UI locking (auto-binds and tracks window movement via bind_hwnd), or 'coord_mode=\"norm\"' (0-1000) / 'anchor' (top_left, top_center, top_right, center, bottom_left, bottom_right)."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. One of: 'draw', 'update', 'restyle', 'remove', 'clear', 'list', 'visibility', 'verify', 'resync'."
                            ),
                            "coord_mode": types.Schema(
                                type=types.Type.STRING,
                                description="Default 'px' (physical pixels / element_id) or 'norm' (0-1000 normalized screen grid)."
                            ),
                            "group": types.Schema(
                                type=types.Type.STRING,
                                description="Group tag for batching, replacing, updating, or clearing related items."
                            ),
                            "clear_first": types.Schema(type=types.Type.BOOLEAN, description="Clear entire canvas before drawing."),
                            "replace_group": types.Schema(type=types.Type.STRING, description="Replace all existing items in this group."),
                            "ttl_seconds": types.Schema(type=types.Type.NUMBER, description="Optional auto-fade timeout in seconds (omit or 0 for sticky)."),
                            "stagger_ms": types.Schema(type=types.Type.NUMBER, description="Optional cascade animation stagger in ms across batch items (e.g. 70)."),
                            "id": types.Schema(type=types.Type.STRING, description="Target item ID for 'remove' or single-item 'update'."),
                            "ids": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="Multiple item IDs for 'remove'."
                            ),
                            "immediate": types.Schema(type=types.Type.BOOLEAN, description="Skip fade-out on 'clear' or 'remove'."),
                            "visible": types.Schema(type=types.Type.BOOLEAN, description="For 'visibility': show/hide entire canvas."),
                            "exclude_from_capture": types.Schema(type=types.Type.BOOLEAN, description="For 'visibility': true (default) hides canvas from screenshots; false lets observe inspect drawings."),
                            "animate": types.Schema(type=types.Type.BOOLEAN, description="Enable smooth spring transitions on draw/update (default true)."),
                            "tween_ms": types.Schema(type=types.Type.NUMBER, description="Transition duration in ms for 'update' (60-2000)."),
                            "items": types.Schema(
                                type=types.Type.ARRAY,
                                description="For 'draw': array of 1-35 visual items.",
                                items=types.Schema(
                                    type=types.Type.OBJECT,
                                    properties={
                                        "id": types.Schema(type=types.Type.STRING),
                                        "type": types.Schema(type=types.Type.STRING, description="circle, ellipse, box, highlight, spotlight, arrow, line, freehand, step_badge, label, card, widget, diagram, ripple, laser, focus_dot, svg, image."),
                                        "group": types.Schema(type=types.Type.STRING),
                                        "coord_mode": types.Schema(type=types.Type.STRING),
                                        "anchor": types.Schema(type=types.Type.STRING, description="top_left, top_center, top_right, center_left, center, center_right, bottom_left, bottom_center, bottom_right."),
                                        "element_id": types.Schema(type=types.Type.INTEGER),
                                        "expected_text": types.Schema(type=types.Type.STRING),
                                        "from_element_id": types.Schema(type=types.Type.INTEGER),
                                        "to_element_id": types.Schema(type=types.Type.INTEGER),
                                        "target_element_id": types.Schema(type=types.Type.INTEGER),
                                        "target_expected_text": types.Schema(type=types.Type.STRING),
                                        "x": types.Schema(type=types.Type.NUMBER),
                                        "y": types.Schema(type=types.Type.NUMBER),
                                        "w": types.Schema(type=types.Type.NUMBER),
                                        "h": types.Schema(type=types.Type.NUMBER),
                                        "r": types.Schema(type=types.Type.NUMBER),
                                        "rx": types.Schema(type=types.Type.NUMBER),
                                        "ry": types.Schema(type=types.Type.NUMBER),
                                        "from_x": types.Schema(type=types.Type.NUMBER),
                                        "from_y": types.Schema(type=types.Type.NUMBER),
                                        "to_x": types.Schema(type=types.Type.NUMBER),
                                        "to_y": types.Schema(type=types.Type.NUMBER),
                                        "bbox": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.NUMBER)),
                                        "pointer_to": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.NUMBER)),
                                        "points": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.NUMBER))),
                                        "color": types.Schema(type=types.Type.STRING),
                                        "bg_color": types.Schema(type=types.Type.STRING),
                                        "fill": types.Schema(type=types.Type.STRING),
                                        "text_color": types.Schema(type=types.Type.STRING),
                                        "title_color": types.Schema(type=types.Type.STRING),
                                        "stroke_width": types.Schema(type=types.Type.NUMBER),
                                        "opacity": types.Schema(type=types.Type.NUMBER),
                                        "dim_opacity": types.Schema(type=types.Type.NUMBER),
                                        "radius": types.Schema(type=types.Type.NUMBER),
                                        "font_size": types.Schema(type=types.Type.INTEGER),
                                        "title_size": types.Schema(type=types.Type.INTEGER),
                                        "title": types.Schema(type=types.Type.STRING),
                                        "text": types.Schema(type=types.Type.STRING),
                                        "label": types.Schema(type=types.Type.STRING),
                                        "step": types.Schema(type=types.Type.STRING),
                                        "shape": types.Schema(type=types.Type.STRING),
                                        "curved": types.Schema(type=types.Type.BOOLEAN),
                                        "dashed": types.Schema(type=types.Type.BOOLEAN),
                                        "animated_dash": types.Schema(type=types.Type.BOOLEAN),
                                        "closed": types.Schema(type=types.Type.BOOLEAN),
                                        "pulse": types.Schema(type=types.Type.BOOLEAN),
                                        "ripple": types.Schema(type=types.Type.BOOLEAN),
                                        "plain": types.Schema(type=types.Type.BOOLEAN),
                                        "corners": types.Schema(type=types.Type.BOOLEAN),
                                        "ttl_seconds": types.Schema(type=types.Type.NUMBER),
                                        "delay_ms": types.Schema(type=types.Type.NUMBER),
                                        "z_index": types.Schema(type=types.Type.INTEGER),
                                        "bind_to_window": types.Schema(type=types.Type.BOOLEAN),
                                        "variant": types.Schema(type=types.Type.STRING, description="For 'widget': scoreboard, checklist, progress, timer, metric, sparkline."),
                                        "value": types.Schema(type=types.Type.NUMBER),
                                        "max": types.Schema(type=types.Type.NUMBER),
                                        "display_value": types.Schema(type=types.Type.STRING),
                                        "delta": types.Schema(type=types.Type.STRING),
                                        "subtitle": types.Schema(type=types.Type.STRING),
                                        "duration_s": types.Schema(type=types.Type.NUMBER),
                                        "mode": types.Schema(type=types.Type.STRING, description="For timer: 'down' or 'up'."),
                                        "paused": types.Schema(type=types.Type.BOOLEAN, description="For timer: true to start paused."),
                                        "values": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.NUMBER)),
                                        "rows": types.Schema(
                                            type=types.Type.ARRAY,
                                            items=types.Schema(
                                                type=types.Type.OBJECT,
                                                properties={
                                                    "name": types.Schema(type=types.Type.STRING),
                                                    "label": types.Schema(type=types.Type.STRING),
                                                    "score": types.Schema(type=types.Type.STRING),
                                                    "text": types.Schema(type=types.Type.STRING),
                                                    "done": types.Schema(type=types.Type.BOOLEAN),
                                                    "color": types.Schema(type=types.Type.STRING),
                                                },
                                            ),
                                        ),
                                        "direction": types.Schema(type=types.Type.STRING, description="For diagram: 'lr' or 'tb'."),
                                        "backdrop": types.Schema(type=types.Type.BOOLEAN),
                                        "nodes": types.Schema(
                                            type=types.Type.ARRAY,
                                            items=types.Schema(
                                                type=types.Type.OBJECT,
                                                properties={
                                                    "id": types.Schema(type=types.Type.STRING),
                                                    "label": types.Schema(type=types.Type.STRING),
                                                    "sublabel": types.Schema(type=types.Type.STRING),
                                                    "col": types.Schema(type=types.Type.INTEGER),
                                                    "row": types.Schema(type=types.Type.INTEGER),
                                                    "shape": types.Schema(type=types.Type.STRING),
                                                    "color": types.Schema(type=types.Type.STRING),
                                                },
                                            ),
                                        ),
                                        "edges": types.Schema(
                                            type=types.Type.ARRAY,
                                            items=types.Schema(
                                                type=types.Type.OBJECT,
                                                properties={
                                                    "from": types.Schema(type=types.Type.STRING),
                                                    "to": types.Schema(type=types.Type.STRING),
                                                    "label": types.Schema(type=types.Type.STRING),
                                                    "color": types.Schema(type=types.Type.STRING),
                                                    "dashed": types.Schema(type=types.Type.BOOLEAN),
                                                    "animated_dash": types.Schema(type=types.Type.BOOLEAN),
                                                },
                                            ),
                                        ),
                                        "groups": types.Schema(
                                            type=types.Type.ARRAY,
                                            description="Optional subgraph containers for type='diagram'.",
                                            items=types.Schema(
                                                type=types.Type.OBJECT,
                                                properties={
                                                    "id": types.Schema(type=types.Type.STRING),
                                                    "label": types.Schema(type=types.Type.STRING),
                                                    "color": types.Schema(type=types.Type.STRING),
                                                    "nodes": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                                                },
                                            ),
                                        ),
                                        "svg": types.Schema(type=types.Type.STRING, description="Complete inline <svg>...</svg> markup for type='svg'."),
                                        "path": types.Schema(type=types.Type.STRING, description="Absolute local image path (PNG/JPG/WEBP) for type='image'."),
                                        "keep_aspect_ratio": types.Schema(type=types.Type.BOOLEAN, description="Preserve aspect ratio for 'image' or 'svg' (default true)."),
                                    },
                                    required=["type"],
                                ),
                            ),
                            "updates": types.Schema(
                                type=types.Type.ARRAY,
                                description="For 'update'/'restyle': list of partial patch objects with 'id' or 'group' plus fields to animate/change.",
                                items=types.Schema(
                                    type=types.Type.OBJECT,
                                    properties={
                                        "id": types.Schema(type=types.Type.STRING),
                                        "group": types.Schema(type=types.Type.STRING),
                                        "x": types.Schema(type=types.Type.NUMBER),
                                        "y": types.Schema(type=types.Type.NUMBER),
                                        "w": types.Schema(type=types.Type.NUMBER),
                                        "h": types.Schema(type=types.Type.NUMBER),
                                        "r": types.Schema(type=types.Type.NUMBER),
                                        "anchor": types.Schema(type=types.Type.STRING),
                                        "element_id": types.Schema(type=types.Type.INTEGER),
                                        "expected_text": types.Schema(type=types.Type.STRING),
                                        "color": types.Schema(type=types.Type.STRING),
                                        "bg_color": types.Schema(type=types.Type.STRING),
                                        "text_color": types.Schema(type=types.Type.STRING),
                                        "title_color": types.Schema(type=types.Type.STRING),
                                        "title": types.Schema(type=types.Type.STRING),
                                        "text": types.Schema(type=types.Type.STRING),
                                        "label": types.Schema(type=types.Type.STRING),
                                        "font_size": types.Schema(type=types.Type.INTEGER),
                                        "opacity": types.Schema(type=types.Type.NUMBER),
                                        "value": types.Schema(type=types.Type.NUMBER),
                                        "display_value": types.Schema(type=types.Type.STRING),
                                        "delta": types.Schema(type=types.Type.STRING),
                                        "subtitle": types.Schema(type=types.Type.STRING),
                                        "values": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.NUMBER)),
                                        "reset_timer": types.Schema(type=types.Type.BOOLEAN),
                                        "paused": types.Schema(type=types.Type.BOOLEAN, description="For timer: true to pause, false to resume."),
                                        "ttl_seconds": types.Schema(type=types.Type.NUMBER),
                                        "rows": types.Schema(
                                            type=types.Type.ARRAY,
                                            items=types.Schema(
                                                type=types.Type.OBJECT,
                                                properties={
                                                    "name": types.Schema(type=types.Type.STRING),
                                                    "label": types.Schema(type=types.Type.STRING),
                                                    "score": types.Schema(type=types.Type.STRING),
                                                    "text": types.Schema(type=types.Type.STRING),
                                                    "done": types.Schema(type=types.Type.BOOLEAN),
                                                    "color": types.Schema(type=types.Type.STRING),
                                                },
                                            ),
                                        ),
                                        "svg": types.Schema(type=types.Type.STRING),
                                        "path": types.Schema(type=types.Type.STRING),
                                    },
                                ),
                            ),
                        },
                        required=["action"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="telegram_action",
                    description=(
                        "[WHEN TO USE]: Mode 1 ('send'): Send a Telegram message or multiple documents/images. "
                        "Mode 2 ('fetch'): Read and retrieve past Telegram chat history with a username/number.\n"
                        "[CRITICAL RULE]: Never mix parameters from 'send' mode with 'fetch' mode."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Must be exactly 'send' or 'fetch'."
                            ),
                            "to": types.Schema(
                                type=types.Type.STRING,
                                description="MANDATORY. Telegram username (e.g., 'durov') OR full phone number with country code."
                            ),
                            "message": types.Schema(
                                type=types.Type.STRING,
                                description="[SEND MODE ONLY] Text message to send. Leave empty if only sending files."
                            ),
                            "file_paths": types.Schema(
                                type=types.Type.ARRAY,
                                items=types.Schema(type=types.Type.STRING),
                                description="[SEND MODE ONLY] Array of exact absolute local file paths to attach."
                            ),
                            "start_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH MODE ONLY] Start date (YYYY-MM-DD)."
                            ),
                            "end_date": types.Schema(
                                type=types.Type.STRING,
                                description="[FETCH MODE ONLY] End date (YYYY-MM-DD)."
                            )
                        },
                        required=["action", "to"]
                    )
                ),
                types.FunctionDeclaration(
                    name="image_command",
                    description=(
                        "[WHEN TO USE]: Use to generate a new AI image from a text prompt ('generate') "
                        "or edit an existing local image file ('edit').\n"
                        "[PROMPT RULE FOR 'generate']: Never send a bare 2-3 word prompt. "
                        "Pass a descriptive English visual prompt capturing the user's complete intent, subject details, "
                        "art style (photorealistic, cinematic, cyberpunk, 3D render, anime, logo, etc.), lighting, atmosphere, "
                        "and any specific text or colors mentioned by the user."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(type=types.Type.STRING, description="Must be exactly 'generate' or 'edit'."),
                            "prompt": types.Schema(
                                type=types.Type.STRING,
                                description=(
                                    "For 'generate': Rich visual description including subject, style, lighting, mood, and composition. "
                                    "For 'edit': Detailed description of the visual modifications to apply."
                                )
                            ),
                            "filename": types.Schema(type=types.Type.STRING, description="Desired output filename or save path."),
                            "target_file": types.Schema(type=types.Type.STRING, description="For 'edit' action: Absolute path of the original image.")
                        },
                        required=["action", "prompt"]
                    )
                ),
                types.FunctionDeclaration(
                    name="clipboard_action",
                    description=(
                        "[WHEN TO USE]: Use to inspect what the user currently has copied in their system clipboard ('read'), "
                        "or to copy text/code into their system clipboard ('write')."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(type=types.Type.STRING, description="Must be exactly 'read' or 'write'."),
                            "content": types.Schema(type=types.Type.STRING, description="Required ONLY if action is 'write': Text/code to copy.")
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="calendar_action",
                    description=(
                        "[WHEN TO USE]: Use to manage Google Calendar events. Create new reminders/events ('create'), "
                        "search/check existing schedule ('check'), or delete events ('delete')."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "action": types.Schema(type=types.Type.STRING, description="Must be exactly: 'create', 'check', or 'delete'."),
                            "summary": types.Schema(type=types.Type.STRING, description="Title of the event. Required for 'create'."),
                            "description": types.Schema(type=types.Type.STRING, description="Optional description/details for the event."),
                            "start_time": types.Schema(type=types.Type.STRING, description="Start time ('YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS'). Required for 'create', optional for 'check'."),
                            "end_time": types.Schema(type=types.Type.STRING, description="End time ('YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS'). Required for 'create', optional for 'check'."),
                            "event_id": types.Schema(type=types.Type.STRING, description="Exact Calendar event ID to delete."),
                            "summary_query": types.Schema(type=types.Type.STRING, description="Search and delete/check event by title keyword.")
                        },
                        required=["action"]
                    )
                ),
                types.FunctionDeclaration(
                    name="system_controller",
                    description=(
                        "[WHEN TO USE]: Use to open/close desktop software, open website URLs, play a YouTube song/video directly, "
                        "change volume/brightness, or lock/sleep the computer.\n"
                        "[WHEN NOT TO USE]: NEVER use this to look at the screen or take screenshots. Use 'gui_controller' for any visual/screen tasks."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "apps_to_open": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING), description="List of desktop apps/names to launch."),
                            "apps_to_close": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING), description="List of desktop apps/names to close."),
                            "urls_to_open": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING), description="List of URLs to open in the browser."),
                            "youtube_play": types.Schema(type=types.Type.STRING, description="Search query or title to play directly on YouTube."),
                            "volume_action": types.Schema(type=types.Type.STRING, description="Must be 'set', 'increase', or 'decrease'."),
                            "volume_value": types.Schema(type=types.Type.INTEGER, description="Percentage (0-100)."),
                            "brightness_action": types.Schema(type=types.Type.STRING, description="Must be 'set', 'increase', or 'decrease'."),
                            "brightness_value": types.Schema(type=types.Type.INTEGER, description="Percentage (0-100)."),
                            "system_action": types.Schema(type=types.Type.STRING, description="Must be exactly 'lock' or 'sleep'.")
                        }
                    )
                ),
                types.FunctionDeclaration(
                    name="deep_research",
                    description=(
                        "[WHEN TO USE]: Use ONLY when the user explicitly requests a comprehensive research report, "
                        "in-depth multi-source analysis, or deep-dive investigation on a topic.\n"
                        "[WHEN NOT TO USE]: Do not use for simple factual searches or quick web checks (use 'search_actions' -> 'web' instead)."
                    ),
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "topic": types.Schema(type=types.Type.STRING, description="The research topic or question to conduct a deep report on.")
                        },
                        required=["topic"]
                    )
                )
            ]
        )
    ]


def get_all_tools():
    tools = get_native_tools()
    try:
        from core.mcp.MCPManager import mcp_manager
        extra = mcp_manager.get_tool_declarations()
        if extra:
            for tool in tools:
                decls = getattr(tool, "function_declarations", None)
                if isinstance(decls, list):
                    decls.extend(extra)
    except Exception:
        pass
    return tools