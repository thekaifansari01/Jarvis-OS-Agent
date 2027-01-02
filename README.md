<div align="center">

<img src="https://jarvis-os-agent.vercel.app/jarvis.svg" alt="Jarvis OS Agent Logo" width="84" height="84" />

# Jarvis OS Agent

**Not a chatbot. A local-first autonomous AI operating system for Windows.**

Controls your Windows desktop, draws **60fps interactive Screen Canvas overlays**, sees live with **Vision**, remembers durable facts in a **Mem0-style local store**, adapts mid-run across **200 steps**, and connects to **Android + MCP** — running cleanly on CPU-only hardware (`<4 GB RAM`, zero GPU required).

[![Release v3.0.0](https://img.shields.io/badge/Release-v3.0.0-00D4FF?style=flat-square)](https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest)
[![Windows 10/11](https://img.shields.io/badge/Windows-10%2F11%20x64-0078D6?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![OpenAI Compatible](https://img.shields.io/badge/LLM-OpenAI%20Compat%20%2F%20Local-412991?style=flat-square&logo=openai&logoColor=white)](https://jarvis-os-agent.vercel.app/documentation/environment)
[![MCP Native](https://img.shields.io/badge/MCP-Hot--Reload-8A2BE2?style=flat-square)](https://jarvis-os-agent.vercel.app/documentation/mcp)
[![License GPLv3](https://img.shields.io/badge/License-GPLv3-2EA44F?style=flat-square)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/thekaifansari01/Jarvis-OS-Agent?style=flat-square&logo=github&color=181717)](https://github.com/thekaifansari01/Jarvis-OS-Agent/stargazers)

**[Website](https://jarvis-os-agent.vercel.app/)** · **[Documentation](https://jarvis-os-agent.vercel.app/documentation)** · **[Screen Canvas](https://jarvis-os-agent.vercel.app/documentation/screen-canvas)** · **[Quick Start](#quick-start)** · **[Architecture](#architecture)** · **[Report Bug](https://github.com/thekaifansari01/Jarvis-OS-Agent/issues)**

</div>

---

## Live 60fps Flagship Showcase

Real PyQt5 Liquid Obsidian overlays running end-to-end: **STT Pill** → **FastHudPill** + **ScreenActionOverlay** → **60fps Screen Canvas** → **Mid-Run Override & `ask_user`** → **ZMQ HITL Gate** → **Resident Typing Popup**.

https://github.com/user-attachments/assets/15ca44ee-67f8-4b95-9adc-508ee046e6ba

---

## Why Jarvis OS Agent

Most AI tools stop at text generation or trap you inside a single editor. **Jarvis OS Agent v3.0.0** is an open-source Windows operating layer engineered to execute real multi-step work across your desktop, terminal, files, communications, and Android phone — with zero cloud VM, zero GPU requirement, and zero vendor lock-in.

### Interrupt It Mid-Run. It Adapts Instead of Restarting.

Standard autonomous agents are fire-and-forget: change requirements halfway through and you kill the run and lose completed work. Jarvis listens while executing, absorbs live mid-flight corrections (via voice, `Ctrl+Shift+J`, or Telegram), mutates the active plan in-place across up to **200 steps**, and pauses cleanly on `ask_user` when critical input is missing.

```text
Standard Agent                           Jarvis OS Agent (v3.0.0)
─────────────────────────────────────    ──────────────────────────────────────────
> start: build + send + schedule         > start: build + send + schedule
  [ok] step 1: scaffold project            [ok] step 1: scaffold project
  [ok] step 2: write files                 [ok] step 2: write files
  [!] user: "email, not WhatsApp"          [!] user: "email, not WhatsApp"
  [x] kill run                             [*] re-plan: swap delivery channel only
  [x] restart from step 1                  [?] ask_user: "Which email address?"
  [x] all prior work discarded             [ok] ZMQ HITL approved → email + calendar
```

<details>
<summary><strong>Watch 60fps Demo — Mid-Run Override &amp; Cyan <code>ask_user</code> Clarification</strong></summary>

https://github.com/user-attachments/assets/abc42c38-2ad5-47a7-b6a0-117d6435e5e1

</details>

### What's New in v3.0.0

- **60fps Screen Canvas Studio:** Draw auto-layout diagrams, live ticking timers, checklists, rolling scoreboards, code/diff cards, transparent PNG charts, SVG 1.2 Tiny graphics, and window-bound UI highlights (`bind_hwnd`) right over desktop apps — click-through and capture-excluded.
- **0ms Local Reflexes, Live Vision & Unified GUI Engine:** Instant local OS controls with zero LLM round-trip, 90s **Live Vision Co-Pilot** (locked to your configured `FAST_BRAIN_MODEL`), and unified **UIA-first adaptive RapidOCR** automation with Bezier cursor glides, `sequence` combos, `[SAFETY_BRAKE]`, and instant `Esc`/mouse abort.
- **Deepgram Nova-3 STT + 48kHz Flux TTS:** One `DEEPGRAM_API_KEY` powers streaming multilingual STT (Silero ONNX VAD + `HinglishNormalizer`) and 48kHz Flux TTS (`flux-vikram-hi`) with barge-in and automatic zero-key **Edge-TTS** fallback, plus offline Azure/Vosk wake word, `Ctrl+Shift+Space` instant voice, and FIFO **Fast Chain**.
- **Unified Mem0-Style Memory + Hybrid RAG:** Atomic `memories.jsonl` store (`fact` / `preference`, `core` / `contextual`) with 2-stage Extract + Reconcile, rolling episodic summaries, and local CPU BM25 + ChromaDB RAG (`BAAI/bge-small-en-v1.5`) at zero embedding API cost.
- **Native Windows Polish:** Compiled icon-embedded `jarvis.exe`, single-instance instant wake, close-to-tray hook, `WM_POWERBROADCAST` sleep/wake recovery, `jarvis doctor` diagnostics, and privacy-first Proactive Alerts across Gmail, WhatsApp, Telegram, Calendar, and Android.

---

## Native Liquid Obsidian Surfaces

Six isolated, capture-excluded PyQt5 desktop surfaces engineered for 60fps spring physics and zero focus stealing. Expand any surface below to inspect its dedicated 60fps recording.

| Surface | Transport & Behavior | Docs |
|---|---|---|
| **Agent Panel** | ZMQ (`:5555–:5557`) thought stream, 6-layer morphing `StatusOrb`, token telemetry & HITL gates | [Agent Panel Docs](https://jarvis-os-agent.vercel.app/documentation/agent-panel) |
| **Screen Canvas** | Dual-brain click-through 60fps overlay for diagrams, timers, diff cards, SVGs & HWND tutorials | [Screen Canvas Docs](https://jarvis-os-agent.vercel.app/documentation/screen-canvas) |
| **Typing Popup** | Resident AgenticBrain response island with Pygments code cards, media previews & live TTS word sync | [Typing Popup Docs](https://jarvis-os-agent.vercel.app/documentation/typing-popup) |
| **STT Pill** | UDP (`:5556`) click-through 5-needle optical wave, live transcript, follow-up dock & Fast Chain badge | [STT Pill Docs](https://jarvis-os-agent.vercel.app/documentation/stt-popup) |
| **Input Popup** | Warm `<30ms` daemon (`Ctrl+Shift+J`) command launcher & cyan `ask_user` clarification channel | [Input Popup Docs](https://jarvis-os-agent.vercel.app/documentation/input-popup) |
| **FastHudPill** | Compact FastBrain reflex status pill that morphs smoothly into an Obsidian Reply Card | [UI Comparison Docs](https://jarvis-os-agent.vercel.app/documentation/ui-comparison) |

<details>
<summary><strong>Demo 01 — Agent Panel (StatusOrb Morphs, Streaming Markdown &amp; Terminal Observations)</strong></summary>

https://github.com/user-attachments/assets/4843cfa4-7eb5-4aa8-9fe4-2fda4aa06070

</details>

<details>
<summary><strong>Demo 02 — Screen Canvas Studio (Auto-Layout Diagrams, Live Timer, Diff Card &amp; Spotlight)</strong></summary>

https://github.com/user-attachments/assets/b48686e0-8a19-405e-b9f8-6fde82b2bcf4

</details>

<details>
<summary><strong>Demo 03 — Typing Popup (Spring Sizing, Pygments Code Cards &amp; Live TTS Word-Sync)</strong></summary>

https://github.com/user-attachments/assets/9d745756-ec5e-434c-97e9-1419435e6aac

</details>

<details>
<summary><strong>Demo 04 — STT Pill (60fps Optical Wave, Fast Chain Queue Badge &amp; Follow-Up Dock)</strong></summary>

https://github.com/user-attachments/assets/f74f5d10-d297-4469-8ba8-6e1a74a0a898

</details>

<details>
<summary><strong>Demo 05 — Input Popup (Warm &lt;30ms Launcher &amp; Cyan <code>ask_user</code> Clarification Mode)</strong></summary>

https://github.com/user-attachments/assets/266d596c-e581-418e-9c74-afbc19f63d40

</details>

<details>
<summary><strong>Demo 06 — FastHudPill (Compact Reflex Pill → Obsidian Reply Card Morph)</strong></summary>

https://github.com/user-attachments/assets/2c7f0e62-a8e6-47de-8175-ab51738a0a5a

</details>

---

## Quick Start

### 1-Click Installer (Recommended)

Open PowerShell on **Windows 10 or 11 (x64)** (no admin rights required) and run:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force;
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12;
& ([scriptblock]::Create((Invoke-RestMethod -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/install.ps1')))
```

Automatically checks or installs Git, VC++ x64, 64-bit Python 3.11, and portable admin-free Node.js, sets up `.venv` with CPU-optimized PyTorch and `mcp`, installs the WhatsApp bridge, configures `.env` interactively, compiles `Data\bin\jarvis.exe`, and creates a Start Menu shortcut.

<details>
<summary><strong>Inspect &amp; Verify SHA-256 Checksum Before Running (<code>checksums.txt</code>)</strong></summary>

```powershell
Invoke-WebRequest -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/install.ps1' -OutFile 'install.ps1'
Invoke-WebRequest -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/checksums.txt' -OutFile 'checksums.txt'
Get-FileHash .\install.ps1 -Algorithm SHA256
Get-Content .\checksums.txt
notepad .\install.ps1
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

</details>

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

1. *"Draw a 25-minute Pomodoro timer and sprint checklist on screen"* — **Screen Canvas** live widgets
2. *"What error is showing in my terminal right now?"* (with Live Vision ON) — **Live Vision Co-Pilot**
3. *"Fix the timeout bug in this repo and run pytest"* (then interrupt mid-run) — **200-step AgenticBrain**
4. *"Fetch today's unread emails and draft a status update to the client"* — **Gmail + ZMQ HITL gate**
5. *"Generate a dark minimal wallpaper and apply it to my phone lockscreen"* — **Image Studio + Android Bridge**

<sub>Natively understands **English, Hindi, and Hinglish** voice &amp; text commands via Deepgram Nova-3 and <code>HinglishNormalizer</code>.</sub>

<details>
<summary><strong>Manual Installation, Unified Portal, Update &amp; Uninstall</strong></summary>

### Manual Installation

```powershell
git clone https://github.com/thekaifansari01/Jarvis-OS-Agent.git
cd Jarvis-OS-Agent

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
pip install mcp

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
flowchart TB
    subgraph Input["Input Surfaces"]
        Voice["Nova-3 STT + Silero VAD<br/>(Wake / Ctrl+Shift+Space)"]
        Hotkey["Warm InputPopup<br/>(Ctrl+Shift+J · &lt;30ms)"]
        Telegram["Telegram Remote Bot<br/>(/silent · /status)"]
        Proactive["Proactive Engine<br/>5 Real-Time Listeners"]
    end

    Router["0ms Local Reflexes + 3-Tier Intent-Separated Router"]

    subgraph Brains["Dual-Brain Core"]
        Fast["FastBrain<br/>FastHudPill · Live Vision · Fast GUI · screen_draw"]
        Agentic["AgenticBrain<br/>200 Steps · Compaction · Live Override · ask_user"]
    end

    subgraph Runtime["Execution, Memory & Overlays"]
        Providers["Unified OpenAI-Compat<br/>Primary / Fallback / Local"]
        Memory["Unified Mem0 Memory + RAG<br/>memories.jsonl · BGE-Small CPU"]
        Tools["19 Native Tools + MCP<br/>UIA+OCR · Screen Canvas · Android"]
        UI["Liquid Obsidian Overlays + Portal<br/>ZMQ · UDP · 48kHz Flux / Edge TTS"]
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

### Verified End-to-End Runs

<details>
<summary><strong>Run 01 — Live Vision + HWND-Bound Screen Canvas Diff + Mid-Run WhatsApp HITL</strong></summary>

https://github.com/user-attachments/assets/5367eda8-6800-42df-8d39-38c7fa93f8c7

</details>

<details>
<summary><strong>Run 02 — Autonomous SQLite CLI + Spoken Mid-Run Override + <code>ask_user</code> (12/12 Tests Green)</strong></summary>

https://github.com/user-attachments/assets/abc42c38-2ad5-47a7-b6a0-117d6435e5e1

</details>

<details>
<summary><strong>Run 03 — Deep Planner + Local CPU RAG Audit + Automated <code>py_compile</code> Verification</strong></summary>

https://github.com/user-attachments/assets/fcb379b7-9b22-4c09-9bbe-2be06189c463

</details>

---

## Where Jarvis Fits

If you only need a managed IDE coding copilot, use Claude Code or Cursor. If you want an open, hackable Windows OS agent that runs on CPU-only hardware and keeps your memory on your own disk, **Jarvis OS Agent v3.0.0** is built for that.

| Capability | Jarvis OS Agent v3.0.0 | Cloud IDE Agents | General Agent Frameworks |
|---|---|---|---|
| Cost & Licensing | Free, self-hosted (GPLv3) | Paid subscription | Free / paid tiers |
| Hardware Footprint | CPU-only (`<4 GB RAM`, no GPU) | Cloud-bound | Varies |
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

### ZMQ Human-in-the-Loop (HITL) Consent Gates

<details>
<summary><strong>HITL Gate 01 — WhatsApp Locked-Recipient Confirmation Card</strong></summary>

https://github.com/user-attachments/assets/299d3268-930b-4b17-86e1-26a34a959b56

</details>

<details>
<summary><strong>HITL Gate 02 — Telegram Channel Confirmation Card</strong></summary>

https://github.com/user-attachments/assets/8c02c0cb-5459-4837-9a47-549eac3b61c0

</details>

<details>
<summary><strong>HITL Gate 03 — Gmail Direct SMTP Card (Subject, Body &amp; Attachment Preview)</strong></summary>

https://github.com/user-attachments/assets/5a5ce4c0-3b9b-4fb6-a0e4-c16bc708c6b2

</details>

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

[Website](https://kaifansari.me/) · [GitHub](https://github.com/thekaifansari01) · [X / Twitter](https://x.com/thekaifansari01) · [LinkedIn](https://www.linkedin.com/in/thekaifansari01/) · [Instagram](https://www.instagram.com/thekaifansari01/) · [Reddit](https://www.reddit.com/user/thekaifansari01) · [GitHub Issues](https://github.com/thekaifansari01/Jarvis-OS-Agent/issues)

If Jarvis OS Agent helped you automate real work, **star the repository** so more developers can discover it.
