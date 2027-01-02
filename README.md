<div align="center">

<img src="https://jarvis-os-agent.vercel.app/jarvis.svg" alt="Jarvis OS Agent Logo" width="84" height="84" />

# Jarvis OS Agent

**Not a chatbot. A local-first autonomous AI operating system for Windows.**

Controls your Windows desktop, draws **60fps interactive overlays** right on screen, watches live with **vision**, remembers durable facts in a **Mem0-style local store**, adapts mid-run across **200 steps**, and connects to **Android + MCP** — verified on a 4 GB RAM laptop with no GPU.

[![Release v3.0.0](https://img.shields.io/badge/Release-v3.0.0-00D4FF?style=for-the-badge)](https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest)
[![Python 3.11](https://img.shields.io/badge/Python-3.11%20(64--bit)-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Windows 10/11](https://img.shields.io/badge/Windows-10%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![OpenAI Compatible](https://img.shields.io/badge/LLM-OpenAI%20Compatible-412991?style=for-the-badge&logo=openai&logoColor=white)](https://jarvis-os-agent.vercel.app/documentation/environment)
[![MCP Native](https://img.shields.io/badge/MCP-Hot--Reload-8A2BE2?style=for-the-badge)](https://jarvis-os-agent.vercel.app/documentation/mcp)
[![License GPLv3](https://img.shields.io/badge/License-GPLv3-2EA44F?style=for-the-badge)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/thekaifansari01/Jarvis-OS-Agent?style=for-the-badge&logo=github&color=181717)](https://github.com/thekaifansari01/Jarvis-OS-Agent/stargazers)

**[Documentation](https://jarvis-os-agent.vercel.app/documentation)** · **[Website](https://jarvis-os-agent.vercel.app/)** · **[Screen Canvas](https://jarvis-os-agent.vercel.app/documentation/screen-canvas)** · **[Quick Start](#quick-start)** · **[Architecture](#architecture)** · **[Report Bug](https://github.com/thekaifansari01/Jarvis-OS-Agent/issues)**

</div>

---

## Live Desktop Interface

Native Liquid Obsidian PyQt5 overlays running on Windows — isolated, capture-excluded, and built for real daily workflows.

<table>
<tr>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/agent-panel-hero.png" alt="Jarvis OS Agent Panel streaming live autonomous reasoning steps and Human-in-the-Loop consent prompts over ZeroMQ on Windows" width="100%"/>

<sub><b>Agent Panel</b> — ZMQ thought stream, resident Typing Popup, FastHudPill & HITL gates · <a href="https://jarvis-os-agent.vercel.app/documentation/agent-panel">Docs</a></sub>
</td>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/typing-popup-hero.png" alt="Jarvis OS Agent Typing Popup rendering markdown responses, code previews, and media cards" width="100%"/>

<sub><b>Typing Popup</b> — Dual-mode Markdown stream, async previews & 60fps spring sizing · <a href="https://jarvis-os-agent.vercel.app/documentation/typing-popup">Docs</a></sub>
</td>
</tr>
<tr>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/stt-popup-hero.png" alt="Jarvis OS Agent STT Popup displaying click-through optical waveform and live speech transcription" width="100%"/>

<sub><b>STT Popup</b> — Click-through 60fps optical wave, follow-up dock & Fast Chain badge · <a href="https://jarvis-os-agent.vercel.app/documentation/stt-popup">Docs</a></sub>
</td>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/input-popup-hero.png" alt="Jarvis OS Agent warm Input Popup triggered by Ctrl+Shift+J for commands and mid-task clarification" width="100%"/>

<sub><b>Input Popup</b> — Warm &lt;30ms daemon (<code>Ctrl+Shift+J</code>) & <code>ask_user</code> clarification · <a href="https://jarvis-os-agent.vercel.app/documentation/input-popup">Docs</a></sub>
</td>
</tr>
</table>

---

## Why Jarvis OS Agent

Most AI tools stop at text generation or trap you inside a single editor. **Jarvis OS Agent v3.0** is an open-source Windows operating layer built to execute real multi-step work across your desktop, terminal, files, communications, and Android phone — with zero cloud VM, zero GPU requirement, and zero vendor lock-in.

### Interrupt It Mid-Run. It Adapts Instead of Restarting.

Most autonomous agents are fire-and-forget: change your mind halfway through and you kill the run and lose progress. Jarvis listens while executing, absorbs mid-flight corrections (via voice, `Ctrl+Shift+J`, or Telegram), mutates the active plan in-place across up to **200 steps**, and keeps completed work intact.

```text
Standard Agent                           Jarvis OS Agent (v3.0)
─────────────────────────────────────    ──────────────────────────────────────────
> start: build + send + schedule         > start: build + send + schedule
  [ok] step 1: scaffold project            [ok] step 1: scaffold project
  [ok] step 2: write files                 [ok] step 2: write files
  [!] user: "email, not WhatsApp"          [!] user: "email, not WhatsApp"
  [x] kill run                             [*] re-plan: swap delivery channel only
  [x] restart from step 1                  [?] ask_user: "Which email address?"
  [x] all prior work discarded             [ok] ZMQ HITL approved → email + calendar
```

### What's New & Different in v3.0

- **60fps Screen Canvas Studio:** Draw auto-layout architecture diagrams, live ticking Pomodoro timers, checklists, rolling scoreboards, code/diff cards, transparent PNG charts, SVG 1.2 Tiny graphics, and window-bound UI tutorial highlights (`bind_hwnd`) directly over your desktop apps — click-through and capture-excluded.
- **0ms Local Reflexes, Live Vision & Unified GUI Engine:** Deterministic OS controls (volume, brightness, app open/close, lock/sleep, canvas clear) execute locally with zero LLM latency. Toggle **Live Vision Co-Pilot** (90s TTL, locked to your configured `FAST_BRAIN_MODEL`) for instant screen Q&A, or automate any Windows app with unified **UIA-first adaptive RapidOCR**, Bezier cursor glides, `sequence` combos, `[SAFETY_BRAKE]`, and instant `Esc`/mouse abort.
- **Deepgram Nova-3 STT + 48kHz Flux TTS:** One `DEEPGRAM_API_KEY` powers both streaming multilingual Hinglish STT (with **Silero ONNX VAD** + `HinglishNormalizer`) and **48kHz Flux TTS** (`flux-vikram-hi`) with barge-in and automatic zero-key **Edge-TTS** fallback. Pair with offline Azure/Vosk wake word, `Ctrl+Shift+Space` instant voice, and a FIFO **Fast Chain** queue.
- **Unified Mem0-Style Memory + Hybrid RAG:** Atomic `memories.jsonl` store (`fact`/`preference`, `core`/`contextual`) with 2-stage Extract + Reconcile, rolling episodic summaries, and local CPU BM25 + ChromaDB RAG (`BAAI/bge-small-en-v1.5`) at zero embedding API cost.
- **Native Windows Polish:** Compiled icon-embedded `jarvis.exe` launcher, single-instance instant wake, close-to-tray hook, `WM_POWERBROADCAST` sleep/wake recovery, `jarvis doctor` diagnostics, and privacy-first Proactive Alerts across Gmail, WhatsApp, Telegram, Google Calendar, and Android.

---

## Quick Start

### 1-Click Installer (Recommended)

Open PowerShell on **Windows 10 or 11 (x64)** (no admin rights required) and run:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force;
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12;
& ([scriptblock]::Create((Invoke-RestMethod -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/install.ps1')))
```

The installer checks or installs Git, VC++ x64, 64-bit Python 3.11, and portable admin-free Node.js, sets up `.venv` with CPU-optimized PyTorch, installs the WhatsApp bridge, configures `.env` interactively, compiles `Data\bin\jarvis.exe`, and creates a Start Menu shortcut.

### Verify & Launch

Open a **new** terminal window and run:

```powershell
jarvis doctor
jarvis
```

- Say **"Jarvis"** for offline wake-word control
- Press **`Ctrl+Shift+Space`** for instant voice listen without the wake word
- Press **`Ctrl+Shift+J`** anywhere in Windows for the warm `<30ms` command popup
- Press **`Esc`** or move your mouse to immediately abort active GUI automation

### Try These 5 Commands Right Away

1. *"Screen par 25 minute ka Pomodoro timer aur study checklist lagao"* — **Screen Canvas** live widgets
2. *"Ye screen par kya error aa raha hai?"* (with Live Vision ON) — **Live Vision Co-Pilot**
3. *"Is repo ka login bug fix karo aur pytest chalao"* (then interrupt mid-run) — **200-step AgenticBrain**
4. *"Aaj ki unread emails fetch karo aur client ko update mail bhejo"* — **Gmail + ZMQ HITL gate**
5. *"Cyberpunk wallpaper banao aur phone ke lockscreen par laga do"* — **Image Gen + Android Bridge**

<details>
<summary><strong>Manual Installation, Unified Portal, Update & Uninstall</strong></summary>

### Manual Installation

```powershell
git clone https://github.com/thekaifansari01/Jarvis-OS-Agent.git
cd Jarvis-OS-Agent

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt

cd tools/Messanger/whatsapp/BaileysServer
npm install
cd ../../../..

Copy-Item .env.example .env
python SetupRegistry.py
```

Fill in your API keys in `.env`, open a new terminal, and run `jarvis doctor` then `jarvis`.

### Unified Portal (`http://127.0.0.1:8000`)

- **Knowledge Indexer (`:8080` backend):** Manage local RAG folders, filters, and live indexing.
- **Mobile Bridge (`:8090` backend):** Pair Android over local Wi-Fi via token-authenticated QR code, monitor live phone notifications/OTPs, and run resumable multi-GB file transfers.
- **Live Logs (lazy SSE stream):** Filter and search isolated logs under `Data/logs/` (`jarvis.log`, `mobile_bridge.log`, `portal.log`, `baileys.log`, `agent_panel.log`, `stt_popup.log`, `faulthandler.log`).

### Update, Rollback, Startup & Uninstall

```powershell
jarvis update                           # Auto-backs up to %LOCALAPPDATA%\Jarvis\Backups\ (latest 5 kept)
jarvis update --check                   # Check version & channel without modifying files
jarvis update --channel stable|edge     # Switch release channel
jarvis update --rollback                # Restore previous working commit and backup
jarvis startup --on | --off | --status  # Manage silent --tray login auto-start
jarvis uninstall                        # Complete removal with Desktop backup prompt
```

Full walkthroughs: [Installation](https://jarvis-os-agent.vercel.app/documentation/installation) · [Update & Rollback](https://jarvis-os-agent.vercel.app/documentation/update) · [Uninstall](https://jarvis-os-agent.vercel.app/documentation/uninstall)

</details>

---

## Architecture

```mermaid
flowchart LR
    subgraph Input["Input Surfaces"]
        Voice["Nova-3 STT + Silero VAD<br/>(Wake / Ctrl+Shift+Space)"]
        Hotkey["Warm InputPopup<br/>(Ctrl+Shift+J · <30ms)"]
        Telegram["Telegram Remote Bot<br/>(/silent · /status)"]
        Proactive["Proactive Engine<br/>5 Real-Time Listeners"]
    end

    Router["0ms Local Reflexes +<br/>3-Tier Intent-Separated Router"]

    subgraph Brains["Dual-Brain Core"]
        Fast["FastBrain<br/>FastHudPill · Live Vision<br/>Fast GUI · screen_draw"]
        Agentic["AgenticBrain<br/>200 Steps · Compaction<br/>Live Correction · ask_user"]
    end

    subgraph Runtime["Execution, Memory & Overlays"]
        Providers["Unified OpenAI-Compat<br/>Primary / Fallback / Local"]
        Memory["Unified Mem0 Memory + RAG<br/>memories.jsonl · BGE-Small CPU"]
        Tools["19 Native Tools + MCP<br/>UIA+OCR · Screen Canvas · Android"]
        UI["Liquid Obsidian UIs + Portal<br/>ZMQ · UDP · 48kHz Flux / Edge TTS"]
    end

    Input --> Router
    Router -->|Simple / Vision| Fast
    Router -->|Multi-Step| Agentic
    Fast --> Providers
    Agentic --> Providers
    Fast <--> Memory
    Agentic <--> Memory
    Proactive --> Memory
    Fast --> Tools
    Agentic --> Tools
    Fast --> UI
    Agentic <--> UI
```

Full clickable source diagram and runtime breakdown: [Architecture Docs](https://jarvis-os-agent.vercel.app/documentation/architecture).

---

## Where Jarvis Fits

If you only need a managed IDE coding copilot, use Claude Code or Cursor. If you want an open, hackable Windows OS agent that runs on modest CPU-only hardware and keeps your memory on your own disk, **Jarvis OS Agent** is built for that.

| Capability | Jarvis OS Agent v3.0 | Cloud IDE Agents | General Agent Frameworks |
|---|---|---|---|
| Cost & Licensing | Free, self-hosted (GPLv3) | Paid subscription | Free / paid tiers |
| 4 GB RAM / CPU-only | Verified on 2012 i5 laptop | Cloud-bound | Varies |
| Model Freedom | Any OpenAI-compat, Ollama, LM Studio, vLLM | Vendor-locked | Partial |
| Mid-Run Correction | 200-step interruptible + `ask_user` | Restart-based | Rarely supported |
| Desktop Overlays & Vision | 60fps Screen Canvas, Live Vision, UIA+OCR GUI | No | External plugins |
| Lifelong Local Memory | Unified Mem0 store (`memories.jsonl`) + CPU RAG | Session-scoped | External DB |
| Voice + Android + Comms | Nova-3 + 48kHz Flux/Edge, Termux, Gmail, WA, TG | No | Custom plugins |
| MCP Hot-Reload | Native (`stdio` / HTTP / SSE, 2s live reload) | Partial | Partial |

---

## Privacy & Security

- **Local-First Ownership:** `memories.jsonl`, chat history, and local `BAAI/bge-small-en-v1.5` RAG indexes stay on your disk with zero embedding API calls and zero telemetry.
- **Unbypassable Safety Gates:** Outgoing Email, WhatsApp, Telegram, Phone SMS, and Phone Calls pause behind recipient-locked **ZMQ HITL** cards (300s expiry); high-stakes GUI clicks pause behind **`[SAFETY_BRAKE]`** + `ask_user`.
- **Privacy-First Proactive Alerts:** Incoming private messages, OTPs, and bank alerts emit 1-line sender-only teasers (`TEASE_AND_ASK`) and stay in a 20-minute RAM-only buffer until you confirm.
- **Encrypted Credentials & Token-Auth LAN:** Integration tokens in `Data/SessionCookies/*.enc` are Fernet AES-encrypted locally; Mobile Bridge (`:8090`) enforces `X-Jarvis-Token`.
- **Full Local LLM Option:** Point all 6 core LLM groups (`PRIMARY_*`, `FALLBACK_*`, `FAST_BRAIN_*`, `ROUTER_*`, `LTM_EXTRACTION_*`, `PROACTIVE_*`) to Ollama, LM Studio, or vLLM and leave `DEEPGRAM_API_KEY` blank for local-only operation.

---

## Documentation

Browse all 30 guides at **[jarvis-os-agent.vercel.app/documentation](https://jarvis-os-agent.vercel.app/documentation)**:

| Guide | Topic |
|---|---|
| [Quick Start](https://jarvis-os-agent.vercel.app/documentation/quick-start) · [Installation](https://jarvis-os-agent.vercel.app/documentation/installation) | 1-click installer, native `jarvis.exe`, manual setup & `jarvis doctor` |
| [Environment](https://jarvis-os-agent.vercel.app/documentation/environment) · [Voice Setup](https://jarvis-os-agent.vercel.app/documentation/voice) | Interactive `.env` builder, local LLMs, Nova-3 STT & 48kHz Flux / Edge TTS |
| [Screen Canvas](https://jarvis-os-agent.vercel.app/documentation/screen-canvas) · [UI Comparison](https://jarvis-os-agent.vercel.app/documentation/ui-comparison) | 60fps overlay studio, SVG 1.2 Tiny rules & all Liquid Obsidian surfaces |
| [Memory & RAG](https://jarvis-os-agent.vercel.app/documentation/memory) · [Data Model](https://jarvis-os-agent.vercel.app/documentation/data-model) | Unified `memories.jsonl`, 2-stage Mem0 reconciliation, RAG & backups |
| [Tools Reference](https://jarvis-os-agent.vercel.app/documentation/tools) · [MCP Servers](https://jarvis-os-agent.vercel.app/documentation/mcp) | All 19 native tools, UIA+OCR GUI, live hot-reload MCP & timeout flags |
| [Android Bridge](https://jarvis-os-agent.vercel.app/documentation/android) · [Telegram Bot](https://jarvis-os-agent.vercel.app/documentation/telegram) | 15 Termux:API actions, multi-GB transfers & Chat-ID-locked remote control |
| [Proactive Engine](https://jarvis-os-agent.vercel.app/documentation/proactive) · [Lifecycle](https://jarvis-os-agent.vercel.app/documentation/lifecycle-shutdown) | 5 listeners, Pending Inbox Buffer, single-instance wake & sleep recovery |
| [CLI Commands](https://jarvis-os-agent.vercel.app/documentation/cli) · [Troubleshooting](https://jarvis-os-agent.vercel.app/documentation/troubleshooting) | `jarvis doctor`, `--tray`, `startup`, live logs & diagnostic decision tree |
| [Changelog](https://jarvis-os-agent.vercel.app/documentation/changelog) · [Limitations](https://jarvis-os-agent.vercel.app/documentation/limitations) | Full v3.0.0 release notes & honest platform/security boundaries |

---

## Contributing & License

Contributions are welcome — bug fixes, new tools, tests, and docs improvements. Read [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md), and [`SECURITY.md`](SECURITY.md), or pick up a [`good first issue`](https://github.com/thekaifansari01/Jarvis-OS-Agent/labels/good%20first%20issue).

Distributed under the **GNU General Public License v3.0 (GPLv3)** — see [`LICENSE`](LICENSE).

---

## Author & Support

Built and maintained by **Kaif Ansari** ([@thekaifansari01](https://github.com/thekaifansari01)).

[Website](https://kaifansari.me/) · [GitHub](https://github.com/thekaifansari01) · [X / Twitter](https://x.com/thekaifansari01) · [LinkedIn](https://www.linkedin.com/in/thekaifansari01/) · [Instagram](https://www.instagram.com/thekaifansari01/) · [Reddit](https://www.reddit.com/user/thekaifansari01) · [Email](mailto:kaif.ansari.global@gmail.com)

If Jarvis OS Agent helped you automate real work, **star the repository** so more developers can discover it.