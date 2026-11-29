<div align="center">

# Jarvis OS Agent

**Not a chatbot. An open-source autonomous AI operating system for Windows.**

Controls your Windows PC, Android phone, local files, codebase, and lifelong memory — with live mid-execution correction, dual-engine on-device voice, and MCP-native tool integration. Verified on a 2012 laptop with 4 GB RAM and no GPU.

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

Most autonomous agents are fire-and-forget: if you change your mind halfway through, you kill the run and lose progress. Jarvis OS Agent listens while executing, absorbs mid-flight corrections, mutates the active plan in-place, and keeps completed steps intact.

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

- **Voice-to-Code With Live Overrides:** Speak a task, let AgenticBrain scaffold code and run `pytest`, then interrupt mid-run (*"add a priority field and sort by it"*) without wiping progress.
- **Cross-Device Automation:** Read and send Gmail, WhatsApp, and Telegram messages, manage Google Calendar, automate Windows GUI elements via Set-of-Mark vision, and control your Android phone (calls, SMS, GPS, clipboard, torch) over a local Termux WebSocket bridge.
- **Lifelong On-Device Memory:** Recall decisions, projects, and local documents from weeks ago using a five-tier memory system and hybrid BM25 + vector RAG running locally on CPU at zero embedding API cost.
- **Proactive With Consent:** Background listeners monitor incoming messages and system events, escalate only what matters, and pause at Human-in-the-Loop (HITL) consent gates before taking sensitive actions.

---

## Measured on Real Hardware

Benchmarked on **Windows 11 · Intel i5-3210M (2012) · 4 GB RAM · CPU-only local embeddings**. Latency varies by LLM provider.

| Metric | Measured Result | Notes |
| :--- | :--- | :--- |
| **First audio response** | `0.81s` | Streaming TTS with word-level sync |
| **Semantic router decision** | `~810ms` | Tier-1 routing between FastBrain and AgenticBrain |
| **FastBrain response** | `<2s` | Stateless chat, quick recall, and OS toggles |
| **Router failover** | `<100ms` | 3-tier fallback chain to local rules |
| **Incremental RAG scan** | `~2s` | Content-hash diffing on indexed folders |
| **Peak RAM footprint** | `<4 GB` | Shared with Windows 11, no dedicated GPU required |

---

## Quick Start

### Prerequisites

| Requirement | Details |
| :--- | :--- |
| **OS** | Windows 10 or Windows 11 (x64) |
| **Runtime** | Python 3.10+ and Node.js 18+ (auto-installed by the 1-click installer) |
| **Storage** | ~2 GB free disk space (dependencies + local `BAAI/bge-small-en-v1.5` embedding model) |
| **LLM Key** | Any OpenAI-compatible API key (Groq, OpenRouter, Gemini, OpenAI) or a local model via Ollama / LM Studio / vLLM |

### 1-Click Installer (Recommended)

Open PowerShell (no admin rights required) and run:

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; & ([scriptblock]::Create((Invoke-RestMethod -Uri 'https://github.com/thekaifansari01/Jarvis-OS-Agent/releases/latest/download/install.ps1')))
```

The installer checks prerequisites via `winget`, clones the repository, sets up the Python virtual environment and WhatsApp bridge, prompts for your API keys, and registers the global `jarvis` CLI.

### Launch

Open a **new** terminal window and run:

```powershell
jarvis
```

Say **"Jarvis"** for on-device wake-word voice control, or press **`Ctrl+Shift+J`** anywhere in Windows to summon the keyboard command surface.

<details>
<summary><strong>Manual Installation, Unified Portal, Updates & Uninstall</strong></summary>

#### Manual Installation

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

#### Unified Portal

Jarvis OS Agent serves a unified FastAPI web dashboard at `http://127.0.0.1:8000` combining:

- **Knowledge Indexer** (`:8080` backend) — Manage local RAG folders, file filters, and pause/resume indexing.
- **Mobile Bridge** (`:8090` backend) — Pair Android over local Wi-Fi via QR code for remote device control and file transfer.

#### Update, Rollback & Uninstall

Every update automatically backs up your `.env`, memory graph, indexer settings, and MCP config to your Desktop before modifying files.

```powershell
jarvis update
jarvis update --check
jarvis update --channel edge
jarvis update --rollback
jarvis uninstall
```

For full setup troubleshooting and PowerShell updater/uninstaller one-liners, see [docs · Installation](https://jarvis-os-agent.vercel.app/documentation?section=installation).

</details>

---

## Core Capabilities

| Capability | How It Works |
| :--- | :--- |
| **Live Mid-Execution Correction** | Inject feedback while a multi-step plan is running. AgenticBrain revises the plan in-place and preserves completed work. |
| **Mid-Task Clarification (`ask_user`)** | When critical parameters are missing, the loop pauses and opens a glassmorphic prompt instead of guessing or hallucinating. |
| **Five-Tier Lifelong Memory + Hybrid RAG** | Combines rolling episodic history, a weighted semantic knowledge graph with temporal decay, BM25 + vector RAG with RRF fusion, TTL ephemeral state, and behavioral patterns — all on-device. |
| **Dual-Engine Voice Pipeline** | On-device Azure Custom Keyword wake word with DSP conditioning and 5-gate acoustic verification, automatic Vosk fallback, Deepgram Nova-2 STT, and Sarvam TTS with word-level sync. Responds in any language. |
| **MCP-Native Extensibility** | Connect to 18,000+ Model Context Protocol servers via `jarvis mcp add` or `Data/mcp_servers.json` with 2-second live hot-reload and native Windows `npx` resolution. |
| **Real System & Cross-Device Control** | File CRUD with line-drift-free block edits, AST repo mapping, terminal execution, Set-of-Mark OpenCV GUI automation, Gmail, WhatsApp, Telegram remote bot, Google Calendar, and Termux Android bridge. |
| **Four Native Desktop UIs** | PyQt5 overlays engineered for zero clutter: Agent Panel (ZMQ thought stream + HITL gates), Typing Popup (markdown + TTS sync), STT Popup (click-through waveform), and Input Popup (command + clarification). |
| **Resilient Production Lifecycle** | 14-step graceful shutdown (~2.6s), `ServiceWatchdog` auto-recovery, 3-tier semantic router fallback, dual-provider LLM failover, and two-strike error recovery. |

---

## Live Interface

Real screenshots captured directly from the running Windows desktop interfaces.

<table>
  <tr>
    <td align="center" width="50%">
      <img src="https://jarvis-os-agent.vercel.app/screenshots/ui/agent-panel-hero.png" alt="Jarvis OS Agent Panel streaming live autonomous reasoning steps and Human-in-the-Loop consent prompts over ZeroMQ on Windows" width="100%"/>
      <br/>
      <sub><b>Agent Panel</b> — Live ZMQ thought stream + HITL consent · <a href="https://jarvis-os-agent.vercel.app/documentation?section=agent-panel">Deep dive</a></sub>
    </td>
    <td align="center" width="50%">
      <img src="https://jarvis-os-agent.vercel.app/screenshots/ui/typing-popup-hero.png" alt="Jarvis OS Agent Typing Popup rendering markdown responses, code previews, and synchronized speech output" width="100%"/>
      <br/>
      <sub><b>Typing Popup</b> — Markdown stream + async previews · <a href="https://jarvis-os-agent.vercel.app/documentation?section=typing-popup">Deep dive</a></sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="https://jarvis-os-agent.vercel.app/screenshots/ui/stt-popup-hero.png" alt="Jarvis OS Agent STT Popup displaying real-time click-through voice waveform and speech transcription" width="100%"/>
      <br/>
      <sub><b>STT Popup</b> — Click-through voice waveform · <a href="https://jarvis-os-agent.vercel.app/documentation?section=stt-popup">Deep dive</a></sub>
    </td>
    <td align="center" width="50%">
      <img src="https://jarvis-os-agent.vercel.app/screenshots/ui/input-popup-hero.png" alt="Jarvis OS Agent glassmorphic Input Popup triggered by Ctrl+Shift+J for commands and mid-task clarification" width="100%"/>
      <br/>
      <sub><b>Input Popup</b> — Dual-mode command + clarification · <a href="https://jarvis-os-agent.vercel.app/documentation?section=input-popup">Deep dive</a></sub>
    </td>
  </tr>
</table>

---

## Architecture

Jarvis OS Agent separates fast stateless interactions from deep stateful execution through a dual-brain design with fallbacks at every layer.

```mermaid
flowchart LR
    subgraph Input["Input Surfaces"]
        Voice["Voice Wake + STT"]
        Hotkey["Ctrl+Shift+J Popup"]
        Telegram["Telegram Remote Bot"]
        Proactive["Proactive Listeners"]
    end

    Router["Hybrid Semantic Router<br/>3-Tier + Local Rule Fallback"]

    subgraph Brains["Dual-Brain Core"]
        Fast["FastBrain<br/>Stateless · <2s"]
        Agentic["AgenticBrain<br/>Stateful · Live Correction"]
    end

    subgraph Runtime["Execution & Memory"]
        Providers["LLM Abstraction<br/>Primary / Fallback / Local"]
        Memory["5-Tier Memory + Hybrid RAG<br/>Graph · BM25 · Vector · TTL"]
        Tools["Native Tools<br/>OS · Code · Comms · Vision · Android"]
        MCP["MCP Manager<br/>stdio · HTTP · SSE (Hot-Reload)"]
    end

    UI["Desktop UI & Unified Portal<br/>ZMQ Agent Panel · Popups · HITL Gates"]

    Input --> Router
    Router -->|Simple| Fast
    Router -->|Multi-Step| Agentic
    Fast --> Providers
    Agentic --> Providers
    Fast <--> Memory
    Agentic <--> Memory
    Agentic --> Tools
    Agentic --> MCP
    Agentic <--> UI
    Fast --> UI
```

Full subsystem diagram and data-flow breakdown: [docs · Architecture](https://jarvis-os-agent.vercel.app/documentation?section=architecture)

---

## Where Jarvis Fits

If you want a polished, managed IDE coding copilot, use Claude Code or Cursor. If you want an open, hackable, cross-device Windows OS agent that runs on modest hardware and keeps your memory on your own disk, Jarvis OS Agent is built for that.

| Capability | Jarvis OS Agent | Cloud IDE Agents | General Agent Frameworks |
| :--- | :--- | :--- | :--- |
| **Cost & Licensing** | Free, self-hosted (GPLv3) | Paid subscription | Free / paid tiers |
| **4 GB RAM / CPU-only** | Verified on 2012 i5 laptop | Heavy / cloud-bound | Varies |
| **Model-Agnostic & Local LLMs** | Any OpenAI-compat, Ollama, LM Studio | Vendor-locked | Partial |
| **Live Mid-Execution Correction** | Interruptible in-place re-plan | Restart-based | Rarely supported |
| **Lifelong On-Device Memory** | 5-tier weighted graph + hybrid RAG | Session-scoped | Limited / external DB |
| **Voice + Android + Comms** | Native wake word, Termux, Gmail, WhatsApp, Telegram | No | Custom plugins required |
| **MCP Tool Hot-Reload** | Native (stdio / HTTP / SSE) | Partial | Partial |
| **Enterprise SLA** | Solo open-source project | Commercial vendor | Varies |

---

## Privacy and Security

Giving an autonomous agent access to your operating system requires strict guardrails by default:

- **Local-First Data Ownership:** Your semantic memory graph, behavioral patterns, conversation logs, and RAG index stay exclusively on your local disk.
- **Zero-Cost Local Embeddings:** Memory and RAG run locally on CPU via `BAAI/bge-small-en-v1.5` — zero cloud embedding calls, quotas, or document leaks.
- **Full Local LLM Option:** Point `PRIMARY_*` and `FALLBACK_*` to Ollama, LM Studio, or vLLM to run with zero external API calls.
- **Encrypted Credentials:** Sensitive integration tokens are encrypted locally rather than stored as raw session artifacts.
- **Human-in-the-Loop (HITL) Consent Gates:** Proactive and high-impact system or communication actions pause for explicit user approval.
- **Zero Telemetry:** No analytics, no usage tracking, no hidden phone-home services.

---

## MCP Integration

Connect any external Model Context Protocol server without restarting Jarvis OS Agent. Discovered tools are exposed automatically to AgenticBrain as `mcp__<server>__<tool>`.

```powershell
jarvis mcp add github npx @modelcontextprotocol/server-github -e GITHUB_PERSONAL_ACCESS_TOKEN=ghp_xxx
jarvis mcp add sqlite npx @modelcontextprotocol/server-sqlite C:/data/mydb.sqlite
jarvis mcp add remote_docs https://example.com/mcp/sse -H Authorization="Bearer xxx"
```

You can also edit `Data/mcp_servers.json` directly — changes hot-reload within 2 seconds. MCP is completely opt-in and adds zero startup overhead when unconfigured.

Supported transports: `stdio`, streamable `HTTP`, and `SSE`. Full guide: [docs · MCP Servers](https://jarvis-os-agent.vercel.app/documentation?section=mcp).

---

## CLI Reference

Run memory, authentication, update, and reset commands while Jarvis OS Agent is stopped.

| Command | Action |
| :--- | :--- |
| `jarvis` | Launch Jarvis OS Agent |
| `jarvis update` | Back up data and upgrade to the latest release |
| `jarvis update --check` | Check for updates without modifying files |
| `jarvis update --channel <stable\|edge\|pinned>` | Switch release channel |
| `jarvis update --rollback` | Restore the previous working version and backup |
| `jarvis uninstall` | Run the full system uninstaller with backup prompt |
| `jarvis login --all` / `jarvis logout --all` | Authenticate or revoke all configured integrations |
| `jarvis mcp list` / `add` / `test <name>` | Manage and test MCP tool servers live |
| `jarvis bot --activate` / `--status` | Configure or inspect the Telegram remote bot |
| `jarvis memory --clear` | Clear contextual memory while keeping active sessions |
| `jarvis reset --hard` | Factory reset — wipes memory, vectors, and sessions |
| `jarvis --help` | Display complete CLI help |

Full CLI reference: [docs · CLI Commands](https://jarvis-os-agent.vercel.app/documentation?section=cli)

---

## Documentation

Complete developer documentation with configuration walkthroughs, internals, and diagnostics:

| Guide | Topic |
| :--- | :--- |
| [Quick Start](https://jarvis-os-agent.vercel.app/documentation?section=quick-start) | Get up and running in under 5 minutes |
| [Environment](https://jarvis-os-agent.vercel.app/documentation?section=environment) | All `.env` variables, cloud providers, and local LLMs |
| [Voice Setup](https://jarvis-os-agent.vercel.app/documentation?section=voice) | Azure Custom Keyword, Vosk fallback, Deepgram STT, Sarvam TTS |
| [Memory & RAG](https://jarvis-os-agent.vercel.app/documentation?section=memory) | Five-tier memory internals and hybrid search tuning |
| [MCP Servers](https://jarvis-os-agent.vercel.app/documentation?section=mcp) | Connecting external tools with 2-second hot-reload |
| [Android Bridge](https://jarvis-os-agent.vercel.app/documentation?section=android) | Termux WebSocket setup over local Wi-Fi |
| [Lifecycle & Shutdown](https://jarvis-os-agent.vercel.app/documentation?section=lifecycle-shutdown) | 14-step graceful shutdown and ServiceWatchdog recovery |
| [Tools Reference](https://jarvis-os-agent.vercel.app/documentation?section=tools) | Complete catalog of built-in native tools |
| [Troubleshooting](https://jarvis-os-agent.vercel.app/documentation?section=troubleshooting) | Diagnostic tree and common Windows fixes |

---

## Contributing

Contributions are welcome — bug fixes, new tool integrations, provider adapters, tests, and documentation improvements.

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Follow the setup and coding guidelines in [CONTRIBUTING.md](CONTRIBUTING.md).
3. Review our [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and open a Pull Request.

Looking for a place to start? Check out open [`good first issue`](https://github.com/thekaifansari01/Jarvis-OS-Agent/labels/good%20first%20issue) tickets.

---

## License

Distributed under the **GNU General Public License v3.0 (GPLv3)**. See [LICENSE](LICENSE) for the full text.

---

## Author

Built and maintained by **Kaif Ansari** ([@thekaifansari01](https://github.com/thekaifansari01)). I started building Jarvis OS Agent on a 4 GB RAM laptop to prove that an autonomous, local-first AI operating system does not need cloud lock-in or expensive hardware.

**Connect:** [GitHub](https://github.com/thekaifansari01) · [X / Twitter](https://twitter.com/thekaifansari01) · [LinkedIn](https://linkedin.com/in/thekaifansari01) · [Instagram](https://instagram.com/thekaifansari01) · [Reddit](https://reddit.com/user/thekaifansari01) · [Discord](https://discord.com/users/thekaifansari01) · [Email](mailto:kaif.ansari.global@gmail.com)

---

## Support

If Jarvis OS Agent helped you automate real work, consider starring the repository so more developers can discover it.

[![Star History Chart](https://api.star-history.com/svg?repos=thekaifansari01/Jarvis-OS-Agent&type=Date)](https://star-history.com/#thekaifansari01/Jarvis-OS-Agent&Date)

<p align="center">
  <i>"Any sufficiently advanced technology is indistinguishable from magic." — Arthur C. Clarke</i>
</p>