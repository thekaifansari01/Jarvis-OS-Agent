<div align="center">

# Jarvis OS Agent

**Not a chatbot. An open-source autonomous AI operating system for Windows.**

Controls your Windows PC, Android phone, local files, codebase, and lifelong memory — with live mid-execution correction, privacy-first proactive alerts, 3-mode observability, dual-engine on-device voice, and MCP-native tool integration. Verified on a 4 GB RAM laptop with no GPU.

[![Release v2.0.0](https://img.shields.io/badge/Release-v2.0.0-00D4FF?style=for-the-badge)](https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Windows 10/11](https://img.shields.io/badge/Windows-10%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![OpenAI Compatible](https://img.shields.io/badge/LLM-OpenAI%20Compatible-412991?style=for-the-badge&logo=openai&logoColor=white)](https://jarvis-os-agent.vercel.app/documentation?section=environment)
[![MCP Native](https://img.shields.io/badge/MCP-18%2C000%2B%20Servers-8A2BE2?style=for-the-badge)](https://jarvis-os-agent.vercel.app/documentation?section=mcp)
[![License GPLv3](https://img.shields.io/badge/License-GPLv3-2EA44F?style=for-the-badge)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/thekaifansari01/Jarvis-OS-Agent?style=for-the-badge&logo=github&color=181717)](https://github.com/thekaifansari01/Jarvis-OS-Agent/stargazers)

**[Documentation](https://jarvis-os-agent.vercel.app/documentation)** · **[Website](https://jarvis-os-agent.vercel.app/)** · **[Quick Start](#quick-start)** · **[Architecture](#architecture)** · **[Report Bug](https://github.com/thekaifansari01/Jarvis-OS-Agent/issues)**

</div>

---

## Why Jarvis OS Agent

Most AI tools stop at text generation or trap you inside a single editor. **Jarvis OS Agent** is a local-first Windows desktop agent built to execute real multi-step work across your operating system, communications, and mobile device — without requiring a cloud VM, a GPU, or a locked-in LLM vendor.

### Interrupt It Mid-Run. It Adapts Instead of Restarting.

Most autonomous agents are fire-and-forget: if you change your mind halfway through, you kill the run and lose progress. Jarvis OS Agent listens while executing, absorbs mid-flight corrections (via voice, `Ctrl+Shift+J`, or Telegram), mutates the active plan in-place, and keeps completed steps intact.

```text
Standard Agent                           Jarvis OS Agent
─────────────────────────────────────    ──────────────────────────────────────────
> start: build + send + schedule         > start: build + send + schedule
  [ok] step 1: scaffold project            [ok] step 1: scaffold project
  [ok] step 2: write files                 [ok] step 2: write files
  [!] user: "email, not WhatsApp"          [!] user: "email, not WhatsApp"
  [x] kill run                             [*] re-plan: swap delivery channel only
  [x] restart from step 1                  [?] ask_user: "Which email address?"
  [x] all prior work discarded             [ok] email sent + calendar scheduled
```

### What You Can Actually Do With It

- **Voice-to-Code With Live Overrides:** Speak a task, let AgenticBrain scaffold code and run `pytest`, then interrupt mid-run ("add a priority field and sort by it") without wiping progress.
- **Cross-Device Automation:** Read and send Gmail (via direct IMAP/SMTP App Password), WhatsApp, and Telegram messages, control your PC remotely via Telegram (including `/silent` voice-muted commands), manage Google Calendar, automate Windows GUI elements via Set-of-Mark vision, and control your Android phone with 15 structured Termux:API actions, live OTP auto-clipboard, and resumable multi-GB file transfers.
- **Lifelong On-Device Memory:** Recall decisions, contacts, projects, and local documents from weeks ago using a five-tier memory system, deterministic 3-lane extraction, and hybrid BM25 + vector RAG running locally on CPU at zero embedding API cost.
- **Privacy-First Proactive Alerts:** Background listeners monitor Gmail, WhatsApp, Telegram, Google Calendar, and paired Android phones — announcing reminders and device alerts directly while gating all private messages, OTPs, and bank alerts behind 1-line sender-only teasers (`TEASE_AND_ASK`) with sub-second FastBrain reveal on confirmation.
- **Full Runtime Observability:** Stay uncluttered in default terminal mode, switch to `--verbose` or `--debug` for deep inspection, tail isolated rotating service logs live via `jarvis logs --follow`, or stream them in your browser inside the Unified Portal's Live Logs tab.

---

## Measured on Real Hardware

Benchmarked on **Windows 11 · Intel i5-3210M (2012) · 4 GB RAM · CPU-only local embeddings**. Latency varies by LLM provider.

| Metric | Measured Result | Notes |
|---|---|---|
| First audio response | 0.81s | Streaming TTS with word-level sync |
| Semantic router decision | ~810ms | Tier-1 routing between FastBrain and AgenticBrain |
| FastBrain response | <2s | Stateless chat, quick web search, proactive reveal, and OS toggles |
| Router failover | <100ms | 3-tier fallback chain to local rules |
| Incremental RAG scan | ~2s | Content-hash diffing on indexed folders |
| Peak RAM footprint | <4 GB | Shared with Windows 11, no dedicated GPU required |

---

## Quick Start

### Prerequisites

| Requirement | Details |
|---|---|
| OS | Windows 10 or Windows 11 (x64) |
| Runtime | Python 3.10+ (3.11 recommended) and Node.js 18+ (22.5+ recommended for built-in `node:sqlite` in the WhatsApp bridge; auto-installed by the 1-click installer) |
| Storage | ~2 GB free disk space (dependencies + local `BAAI/bge-small-en-v1.5` embedding model) |
| LLM Key | Any OpenAI-compatible API key (Groq, OpenRouter, Gemini, OpenAI) or a local model via Ollama / LM Studio / vLLM |

### 1-Click Installer (Recommended)

Open PowerShell (no admin rights required) and run:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force;
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12;
& ([scriptblock]::Create((Invoke-RestMethod -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/install.ps1')))
```

The installer checks prerequisites (Git, VC++ Redistributable, Python 3.11, Node.js), clones the repository, sets up the Python virtual environment and WhatsApp bridge, prompts for your API keys, and registers the global `jarvis` CLI.

### Launch

Open a new terminal window and run:

```powershell
jarvis
```

Say **"Jarvis"** for on-device wake-word voice control, or press `Ctrl+Shift+J` anywhere in Windows to summon the keyboard command surface. For curated developer telemetry or raw logs, launch with `jarvis --verbose` or `jarvis --debug`.

---

<details>
<summary><strong>Manual Installation, Unified Portal, Updates & Uninstall</strong></summary>

### Manual Installation

```powershell
git clone https://github.com/thekaifansari01/Jarvis-OS-Agent.git
cd Jarvis-OS-Agent

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install mcp

cd tools/Messanger/whatsapp/BaileysServer
npm install
cd ../../../..

Copy-Item .env.example .env
python SetupRegistry.py
```

Fill in your API keys in `.env`, open a new terminal, and run `jarvis`.

### Unified Portal

Jarvis OS Agent serves a unified FastAPI web dashboard at `http://127.0.0.1:8000` combining:

- **Knowledge Indexer** (`:8080` backend) — Manage local RAG folders, file filters, and pause/resume indexing.
- **Mobile Bridge** (`:8090` backend) — Pair Android over local Wi-Fi via token-authenticated QR code, monitor live phone notifications/OTPs, control active transfers, and view real-time command activity.
- **Live Logs** (lazy SSE stream) — Inspect and search isolated service logs (`jarvis.log`, `mobile_bridge.log`, `portal.log`, `baileys.log`, `agent_panel.log`, `stt_popup.log`, `faulthandler.log`) with level filters and zero idle overhead when closed.

### Update, Rollback & Uninstall

Every update automatically backs up your `.env`, memory graph, indexer settings, and MCP config before modifying files.

```powershell
jarvis update
jarvis update --check
jarvis update --channel edge
jarvis update --rollback
jarvis update --force
jarvis uninstall
```

For full setup troubleshooting and PowerShell updater/uninstaller one-liners, see **docs · Installation**.

</details>

---

## Core Capabilities

| Capability | How It Works |
|---|---|
| Live Mid-Execution Correction | Inject feedback while a multi-step plan is running (voice, popup, or Telegram). AgenticBrain revises the plan in-place and preserves completed work. |
| Mid-Task Clarification (`ask_user`) | When critical parameters are missing, the loop pauses and opens a glassmorphic prompt instead of guessing or hallucinating. |
| 3-Mode Terminal UI & Live Observability | Default clean control feed, `--verbose` curated thoughts/timings/warnings, `--debug` raw logs, rate-limited error bridge, isolated rotating logs under `Data/logs/`, `jarvis logs --follow`, and Portal SSE Live Logs. |
| Five-Tier Lifelong Memory + Hybrid RAG | Deterministic 3-lane extraction (skip/force/LLM) with sync verification and retry queue, rolling episodic history, weighted semantic graph with temporal decay, BM25 + vector RAG with RRF fusion, TTL ephemeral state, and behavioral patterns — all on-device. |
| Privacy-First Proactive Engine | Real-time Gmail IMAP, WhatsApp Baileys, Telegram Telethon, Google Calendar, and Mobile Bridge listeners. Reminders and device alerts announce directly; private messages/OTPs use 1-line sender-only teasers buffered in RAM for sub-second FastBrain reveal. |
| Token-Authenticated Android Bridge | 15 structured Termux:API actions (contacts, SMS, calls, notifications, wallpaper, loud ring, audio record, location, dialogs), HITL-guarded SMS/calls, resumable multi-GB background transfers, UDP `:8091` auto-discovery, and OTP auto-clipboard. |
| Dual-Engine Voice Pipeline | On-device Azure Custom Keyword wake word with DSP conditioning and acoustic verification, automatic Vosk fallback, Deepgram Nova-2 STT with LTM vocabulary sync, and Sarvam/Edge TTS with word-level sync. |
| MCP-Native Extensibility | Connect to 18,000+ Model Context Protocol servers via `jarvis mcp add` or `Data/mcp_servers.json` with 2-second live hot-reload and native Windows `npx` resolution. |
| Obsidian-Glass Desktop UIs | Four independent PyQt5 overlays: Agent Panel (6-layer morphing StatusOrb, ZMQ thought stream, HITL gates), Typing Popup (obsidian-glass markdown + TTS word-sync pills), STT Popup (7-bar real-time acoustic waveform), and Input Popup (`Ctrl+Shift+J` + `ask_user`). |
| Resilient Production Lifecycle | Graceful shutdown with proactive and parallel service teardown (~2.6s), Windows close-to-tray hook, ServiceWatchdog auto-recovery, 3-tier semantic router fallback, dual-provider LLM failover, and thread-safe process tree cleanup. |

---

## Live Interface

Real screenshots captured directly from the running Windows desktop interfaces.

<table>
<tr>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/agent-panel-hero.png" alt="Jarvis OS Agent Panel streaming live autonomous reasoning steps and Human-in-the-Loop consent prompts over ZeroMQ on Windows" width="100%"/>

<sub><b>Agent Panel</b> — Obsidian-glass ZMQ thought stream, 6-layer StatusOrb & HITL gates · <a href="https://jarvis-os-agent.vercel.app/documentation?section=agent-panel">Deep dive</a></sub>
</td>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/typing-popup-hero.png" alt="Jarvis OS Agent Typing Popup rendering markdown responses, code previews, and synchronized speech output" width="100%"/>

<sub><b>Typing Popup</b> — Markdown stream, async previews & TTS word-sync · <a href="https://jarvis-os-agent.vercel.app/documentation?section=typing-popup">Deep dive</a></sub>
</td>
</tr>
<tr>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/stt-popup-hero.png" alt="Jarvis OS Agent STT Popup displaying real-time click-through voice waveform and speech transcription" width="100%"/>

<sub><b>STT Popup</b> — Click-through 7-bar acoustic waveform & caption capsule · <a href="https://jarvis-os-agent.vercel.app/documentation?section=stt-popup">Deep dive</a></sub>
</td>
<td align="center" width="50%">
<img src="https://jarvis-os-agent.vercel.app/screenshots/ui/input-popup-hero.png" alt="Jarvis OS Agent glassmorphic Input Popup triggered by Ctrl+Shift+J for commands and mid-task clarification" width="100%"/>

<sub><b>Input Popup</b> — Dual-mode command & mid-task clarification · <a href="https://jarvis-os-agent.vercel.app/documentation?section=input-popup">Deep dive</a></sub>
</td>
</tr>
</table>

---

## Architecture

Jarvis OS Agent separates fast stateless interactions from deep stateful execution through a dual-brain design with fallbacks and observability at every layer.

```mermaid
flowchart LR
    subgraph Input["Input Surfaces"]
        Voice["Voice Wake + STT"]
        Hotkey["Ctrl+Shift+J Popup"]
        Telegram["Telegram Remote Bot<br/>(/silent · /status)"]
        Proactive["Proactive Engine<br/>5 Real-Time Listeners"]
    end

    Router["Hybrid Semantic Router<br/>3-Tier + Local Rule Fallback"]

    subgraph Brains["Dual-Brain Core"]
        Fast["FastBrain<br/>Stateless · <2s · Reveal"]
        Agentic["AgenticBrain<br/>Stateful · Live Correction"]
    end

    subgraph Runtime["Execution & Memory"]
        Providers["LLM Abstraction<br/>Primary / Fallback / Local"]
        Memory["5-Tier Memory + Hybrid RAG<br/>Graph · BM25 · Vector · Inbox TTL"]
        Tools["Native Tools<br/>OS · Code · Comms · Vision · Android"]
        MCP["MCP Manager<br/>stdio · HTTP · SSE (Hot-Reload)"]
    end

    UI["Observability & Interfaces<br/>3-Mode Terminal · ZMQ Agent Panel · Popups · Unified Portal"]

    Input --> Router
    Router -->|Simple| Fast
    Router -->|Multi-Step| Agentic
    Fast --> Providers
    Agentic --> Providers
    Fast <--> Memory
    Agentic <--> Memory
    Proactive --> Memory
    Agentic --> Tools
    Agentic --> MCP
    Agentic <--> UI
    Fast --> UI
```

Full subsystem diagram and data-flow breakdown: **docs · Architecture**.

---

## Where Jarvis Fits

If you want a polished, managed IDE coding copilot, use Claude Code or Cursor. If you want an open, hackable, cross-device Windows OS agent that runs on modest hardware and keeps your memory on your own disk, **Jarvis OS Agent** is built for that.

| Capability | Jarvis OS Agent | Cloud IDE Agents | General Agent Frameworks |
|---|---|---|---|
| Cost & Licensing | Free, self-hosted (GPLv3) | Paid subscription | Free / paid tiers |
| 4 GB RAM / CPU-only | Verified on 2012 i5 laptop | Heavy / cloud-bound | Varies |
| Model-Agnostic & Local LLMs | Any OpenAI-compat, Ollama, LM Studio | Vendor-locked | Partial |
| Live Mid-Execution Correction | Interruptible in-place re-plan | Restart-based | Rarely supported |
| Lifelong On-Device Memory | 5-tier weighted graph + hybrid RAG | Session-scoped | Limited / external DB |
| Voice + Android + Comms | Native wake word, Termux:API, Gmail, WhatsApp, Telegram | No | Custom plugins required |
| MCP Tool Hot-Reload | Native (stdio / HTTP / SSE) | Partial | Partial |
| Enterprise SLA | Solo open-source project | Commercial vendor | Varies |

---

## Privacy and Security

Giving an autonomous agent access to your operating system requires strong guardrails by default:

- **Local-First Data Ownership:** Your semantic memory graph, behavioral patterns, conversation logs, and RAG index stay exclusively on your local disk.
- **Privacy-First Proactive Alerts:** Incoming private messages, emails, OTPs, and bank alerts emit sender-only teasers and never read private content aloud over speakers until you confirm.
- **Token-Authenticated Android Bridge:** LAN requests and WebSocket connections on port `8090` require a locally generated `X-Jarvis-Token` secret (`Data/SessionCookies/mobile_bridge_token.json`).
- **Zero-Cost Local Embeddings:** Memory and RAG run locally on CPU via `BAAI/bge-small-en-v1.5` — zero cloud embedding calls, quotas, or document leaks.
- **Full Local LLM Option:** Point `PRIMARY_*` and `FALLBACK_*` to Ollama, LM Studio, or vLLM to run without external LLM API calls.
- **Encrypted Credentials:** Sensitive integration credentials (including Gmail IMAP/SMTP App Passwords, Google Calendar tokens, and Telegram bot tokens) are encrypted locally.
- **Human-in-the-Loop (HITL) Consent Gates:** Outgoing emails, WhatsApp/Telegram messages, phone SMS, direct phone calls, and high-impact actions pause for explicit user approval in the Agent Panel.
- **Zero Telemetry:** No analytics, no usage tracking, no hidden phone-home services.

---

## MCP Integration

Connect any external Model Context Protocol server without restarting Jarvis OS Agent. Discovered tools are exposed automatically to AgenticBrain as `mcp__<server>__<tool>`.

```powershell
jarvis mcp add github npx @modelcontextprotocol/server-github -e GITHUB_PERSONAL_ACCESS_TOKEN=ghp_xxx
jarvis mcp add sqlite npx @modelcontextprotocol/server-sqlite C:/data/mydb.sqlite
jarvis mcp add remote_docs https://example.com/mcp/sse -H Authorization="Bearer xxx"
```

You can also edit `Data/mcp_servers.json` directly — changes hot-reload within 2 seconds. MCP is completely opt-in and adds minimal overhead when unconfigured.

**Supported transports:** `stdio`, `streamable HTTP`, and `SSE`. Full guide: **docs · MCP Servers**.

---

## CLI Reference

Run memory, authentication, update, and reset commands while Jarvis OS Agent is stopped. `jarvis logs` and `jarvis mcp` work live while Jarvis is running.

| Command | Action |
|---|---|
| `jarvis` | Launch Jarvis OS Agent (clean control-plane UI) |
| `jarvis --verbose` / `-v` | Launch with curated telemetry (thoughts, timings, retries, warnings) |
| `jarvis --debug` | Launch with full raw RichHandler console logs |
| `jarvis no_wake` | Launch in text-only / hotkey mode without wake word |
| `jarvis logs [--follow] [--errors] [--source <src>] [--grep <word>]` | Stream or filter isolated logs from `Data/logs/` live |
| `jarvis update` | Back up data and upgrade to the latest release |
| `jarvis update --check` | Check for updates without modifying files |
| `jarvis update --channel <stable\|edge\|pinned>` | Switch release channel |
| `jarvis update --rollback` | Restore the previous working version and backup |
| `jarvis update --force` | Force re-sync codebase and Python/Node dependencies |
| `jarvis uninstall` | Run the full system uninstaller with backup prompt |
| `jarvis login --all` / `jarvis logout --all` | Authenticate or revoke all configured integrations |
| `jarvis mcp list` / `add` / `test <name>` | Manage and test MCP tool servers live |
| `jarvis bot --activate` / `--status` | Configure or inspect the Telegram remote bot |
| `jarvis memory --clear` | Clear contextual memory while keeping active sessions |
| `jarvis reset --hard` | Factory reset — wipes memory, vectors, and sessions |
| `jarvis --help` | Display complete CLI help |

Full CLI reference: **docs · CLI Commands**.

---

## Documentation

Complete developer documentation with configuration walkthroughs, internals, and diagnostics:

| Guide | Topic |
|---|---|
| Quick Start | Get up and running in under 5 minutes |
| Environment | All `.env` variables, cloud providers, and local LLMs |
| Voice Setup | Azure Custom Keyword, Vosk fallback, Deepgram STT, Sarvam TTS |
| Memory & RAG | Five-tier memory internals and hybrid search tuning |
| MCP Servers | Connecting external tools with 2-second hot-reload |
| Android Bridge | Token-auth Termux:API actions, transfers, and live notifications |
| Proactive Engine | Privacy-first teasers, 5 listeners, and Pending Inbox Buffer |
| Update & Rollback | Channels, automated backups, and one-command rollback |
| Lifecycle & Shutdown | Graceful shutdown, close-to-tray, and ServiceWatchdog recovery |
| Tools Reference | Complete catalog of built-in native tools |
| Troubleshooting | Diagnostic tree, live log commands, and common Windows fixes |

---

## Contributing

Contributions are welcome — bug fixes, new tool integrations, provider adapters, tests, and documentation improvements.

- Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
- Follow the setup and coding guidelines in [`CONTRIBUTING.md`](CONTRIBUTING.md).
- Review our [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) and open a Pull Request.

Looking for a place to start? Check out open [`good first issue`](https://github.com/thekaifansari01/Jarvis-OS-Agent/labels/good%20first%20issue) tickets.

---

## License

Distributed under the **GNU General Public License v3.0 (GPLv3)**. See [`LICENSE`](LICENSE) for the full text.

---

## Author

Built and maintained by **Kaif Ansari** ([@thekaifansari01](https://github.com/thekaifansari01)).

Connect: [GitHub](https://github.com/thekaifansari01) · [X / Twitter](https://x.com/thekaifansari01) · [LinkedIn](https://www.linkedin.com/in/thekaifansari01/) · [Instagram](https://www.instagram.com/thekaifansari01/) · [Reddit](https://www.reddit.com/user/thekaifansari01) · [Discord](https://discord.gg/) · [Email](mailto:kaif.ansari.global@gmail.com)

---

## Support

If Jarvis OS Agent helped you automate real work, consider starring the repository so more developers can discover it.

<p align="center">
<i>"Any sufficiently advanced technology is indistinguishable from magic." — Arthur C. Clarke</i>
</p>