# Contributing to Jarvis OS Agent

Thank you for considering contributing to **Jarvis OS Agent**. Whether you are
reporting a bug, improving documentation, adding tests, or shipping a new tool
or provider integration, your contributions help push open-source autonomous
OS agents forward.

---

## Table of Contents

- [Licensing](#licensing)
- [Code of Conduct](#code-of-conduct)
- [Ways to Contribute](#ways-to-contribute)
- [Development Setup](#development-setup)
- [Debugging & Live Observability](#debugging--live-observability-during-development)
- [Coding Standards](#coding-standards)
- [Commit Message Guidelines](#commit-message-guidelines)
- [Pull Request Workflow](#pull-request-workflow)
- [Pull Request Checklist](#pull-request-checklist)
- [Reporting Bugs](#reporting-bugs)
- [Community and Contact](#community-and-contact)

---

## Licensing

Jarvis OS Agent is licensed under the **GNU General Public License v3.0 (GPLv3)**.
By submitting a Pull Request or patch to this repository, you agree that your
contribution will be licensed under the same [GPLv3 License](LICENSE).

---

## Code of Conduct

Participation in this project is governed by our
[Code of Conduct](CODE_OF_CONDUCT.md). By opening an issue, discussion, or
Pull Request, you agree to uphold a respectful, safe, and collaborative
community.

---

## Ways to Contribute

| Area | Examples |
| :--- | :--- |
| **Bug Fixes** | Crash fixes, Windows path edge cases, service recovery bugs, or memory regressions |
| **Features & Tools** | New OpenAI-compatible provider adapters, native OS tools, Termux:API actions, or MCP workflow improvements |
| **Tests** | Unit tests, integration tests, and regression tests under `tests/` |
| **UI / UX** | PyQt5 obsidian-glass overlay polish, terminal UI telemetry, or Unified Portal enhancements |
| **Documentation** | Fixing typos, clarifying setup steps, or adding real-world configuration examples |

> Before starting large architectural changes, open a GitHub Issue or Discussion
> to align on the design so your effort does not go to waste.

---

## Development Setup

Follow these steps to run Jarvis OS Agent locally for development on
**Windows 10/11**.

### 1. Fork and Clone

Fork the repository on GitHub, then clone your fork and add the upstream remote:

```powershell
git clone https://github.com/<your-username>/Jarvis-OS-Agent.git
cd Jarvis-OS-Agent
git remote add upstream https://github.com/thekaifansari01/Jarvis-OS-Agent.git
```

### 2. Create a Python Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install mcp
```

### 3. Install Node.js Dependencies (Optional — WhatsApp Bridge)

Skip this step if your changes do not touch WhatsApp integration.
`BaileysServer` uses Node's built-in `node:sqlite`, so **Node.js 22.5+** is
recommended:

```powershell
cd tools/Messanger/whatsapp/BaileysServer
npm install
cd ../../../..
```

### 4. Configure Environment Variables

```powershell
Copy-Item .env.example .env
```

Open `.env` and populate at least one LLM provider key (or configure a local
Ollama / LM Studio endpoint). **Never commit `.env` or personal API keys.**

### 5. Register Global CLI (Optional)

Run this once from the repository root with `.venv` active if you are testing
CLI commands globally:

```powershell
python SetupRegistry.py
```

---

## Debugging & Live Observability During Development

Jarvis provides built-in developer modes and out-of-band log streaming:

```powershell
jarvis --verbose                # Curated thoughts, per-tool timings, retries, and warnings
jarvis --debug                  # Full raw RichHandler logger stream in console
jarvis logs --follow            # Live tail Data/logs/jarvis.log in a side terminal
jarvis logs --source mobile -f  # Tail isolated service logs (jarvis|mobile|portal|baileys|panel|stt|fault)
```

You can also inspect real-time filtered logs in your browser via
**Unified Portal → Live Logs** at <http://127.0.0.1:8000>.

---

## Coding Standards

Keep code clean, readable, and safe on Windows environments:

- **Python Style:** Follow PEP 8. Use `snake_case` for functions and variables,
  and `PascalCase` for classes.
- **Line Length:** Target a maximum of **88 characters** per line.
- **Import Order:** Group imports in three blocks — Standard Library,
  Third-Party Packages, and Local Modules.
- **String Formatting:** Prefer f-strings over `%` formatting or `.format()`.
- **Multi-Process Logging:** Core logs write to rotating `Data/logs/jarvis.log`.
  Background subprocesses must stay isolated via dedicated log files under
  `Data/logs/` (`JARVIS_DISABLE_FILE_LOG=1`) to avoid Windows file-lock
  rollover errors.
- **Windows Console Compatibility:** Avoid Unicode emojis inside console
  `print()` or logger output. Use plain ASCII tags such as `[OK]`, `[WARN]`,
  and `[ERROR]` to prevent Windows terminal encoding issues.
- **Path Handling:** Use `pathlib.Path` or `os.path.abspath()` with forward
  slashes (`/`) instead of hardcoded raw Windows backslashes.
- **Safety First:** Any tool that executes system commands, modifies user
  files, or sends external messages (email, WhatsApp, Telegram, SMS, phone
  calls) must respect validation checks and **Human-in-the-Loop (HITL)**
  boundaries.

---

## Commit Message Guidelines

Follow **Conventional Commits**:

```
type(scope): concise description
```

| Type | Purpose |
|---|---|
| `feat` | New feature or tool capability |
| `fix` | Bug fix |
| `docs` | Documentation or README updates |
| `refactor` | Code restructuring without behavior changes |
| `perf` | Performance or memory optimization |
| `test` | Adding or updating tests |
| `chore` | Maintenance, dependencies, or tooling updates |

**Examples:**

- `feat(mcp): add timeout handling for remote SSE servers`
- `fix(memory): prevent duplicate node insertion during graph decay`
- `docs(readme): clarify manual installation prerequisites`

---

## Pull Request Workflow

1. **Sync your local `main` branch with upstream:**

   ```powershell
   git checkout main
   git pull upstream main
   ```

2. **Create a descriptive branch:**

   ```powershell
   git checkout -b feat/your-feature-name
   ```

3. **Implement your changes and run the test suite:**

   ```powershell
   pytest
   ```

4. **Commit your work using the commit guidelines above and push to your fork:**

   ```powershell
   git push origin feat/your-feature-name
   ```

5. **Open a Pull Request** against
   `thekaifansari01/Jarvis-OS-Agent`:
   - Clearly explain **what changed and why**.
   - Link related issues using `Closes #<issue-number>`.
   - Attach screenshots or **redacted** logs for UI or runtime behavior changes.
   - Keep **Allow edits by maintainers** checked.

---

## Pull Request Checklist

- [ ] My code follows the project coding standards and Windows compatibility rules.
- [ ] I ran `pytest` and verified existing and new tests pass.
- [ ] I tested my changes on Windows 10/11.
- [ ] I updated relevant documentation (`README.md` or `docs/` references) if behavior or CLI options changed.
- [ ] No secrets, `.env` files, or personal data are included in the diff.

---

## Reporting Bugs

Use the repository's **Bug Report** issue template and include:

- **Windows version** (e.g., Windows 11 24H2) and **Python version**.
- Exact **steps or commands** to reproduce the issue.
- **Expected vs. actual** behavior.
- Relevant **redacted logs** from `Data/logs/` —
  `jarvis.log`, `mobile_bridge.log`, `portal.log`, `baileys.log`,
  `agent_panel.log`, `stt_popup.log`, or `faulthandler.log` — or output from
  `jarvis logs --errors`. Remove all API keys, tokens, and personal
  identifiers before posting.

---

## Community and Contact

- **GitHub Discussions** — feature ideas, architecture questions, general help.
- **GitHub Issues** — reproducible bugs and tracked enhancements.
- **Private maintainer inquiries** — email
  <kaif.ansari.global@gmail.com>.