# Security Policy

**Jarvis OS Agent** is an autonomous AI operating system agent with direct access to Windows terminals, local files, desktop interfaces, messaging platforms, and paired Android devices. We take security and user safety seriously and appreciate responsible disclosure from the community.

---

## Supported Versions

Security fixes are released on the latest `main` branch and the current stable release channel.

| Version / Channel | Supported |
| :--- | :--- |
| Latest `stable` release (`v2.0.0`) | Yes |
| `main` (`edge` channel) | Yes |
| Older / unmaintained releases | No — please upgrade via `jarvis update` |

---

## Reporting a Vulnerability

**Do not report security vulnerabilities through public GitHub Issues, Discussions, or Pull Requests.**

If you discover a security flaw, privilege escalation, credential leak, or safety bypass in Jarvis OS Agent, please report it privately using one of the following methods:

1. **GitHub Security Advisories (Preferred):** Open a private vulnerability report via the **Security** tab of the [Jarvis-OS-Agent repository](https://github.com/thekaifansari01/Jarvis-OS-Agent/security/advisories/new).
2. **Direct Email:** Send a detailed report to [kaif.ansari.global@gmail.com](mailto:kaif.ansari.global@gmail.com) with the subject line `[SECURITY] Jarvis OS Agent - <Short Summary>`.

### What to Include in Your Report

- A clear description of the vulnerability and its potential impact.
- Affected subsystem or file path (for example: terminal tool, MCP bridge, Android WebSocket server, Unified Portal log endpoints, HITL consent gate, or token storage).
- Step-by-step reproduction instructions or a minimal proof of concept.
- Your Windows version, Python version, and Jarvis OS Agent release/commit hash.
- Any suggested mitigation or patch, if available.

---

## Response Timeline

- **Acknowledgment:** Within **48 hours** of receiving your report.
- **Initial Assessment:** Within **5 business days**, including severity confirmation and remediation plan.
- **Resolution & Disclosure:** Once a fix is verified and released, we will coordinate public disclosure and credit the reporter (unless anonymity is requested).

---

## Security Scope

We are particularly interested in reports affecting:

- **HITL Consent Gate Bypasses:** Any method that allows proactive agents or tool calls to execute restricted or destructive OS/communication actions (email, WhatsApp, Telegram, phone SMS, phone calls, or destructive file ops) without explicit user approval.
- **Proactive Privacy Leaks:** Any bypass causing incoming message bodies, OTPs, or sensitive notification content to be spoken aloud instead of gated behind sender-only `TEASE_AND_ASK` teasers.
- **Prompt Injection to Unauthorized Execution:** Indirect prompt injection (via emails, WhatsApp/Telegram messages, phone notifications, scraped web pages, or indexed RAG files) resulting in arbitrary command execution or credential exfiltration.
- **Credential, Token, and Log Handling:** Leaks of `.env` secrets, encrypted Gmail IMAP/SMTP App Passwords, Telegram/Calendar/WhatsApp sessions, `X-Jarvis-Token` (`Data/SessionCookies/mobile_bridge_token.json`), or unredacted sensitive data written to `Data/logs/`.
- **Local Services and Network Bridges:** Unauthorized access, auth bypass, path traversal, CSRF, or command injection targeting the Unified Portal (`:8000`, including `/api/logs` and `/api/logs/stream`), Knowledge Indexer (`:8080`), or token-authenticated Termux Mobile Bridge (TCP `:8090` and UDP `:8091` discovery).
- **File System and Path Traversal:** Tool calls or log viewers escaping intended workspaces or `Data/logs/` allowlists, or corrupting system files on Windows.
- **MCP Integration:** Unsafe handling of `Data/mcp_servers.json`, environment variable leakage across MCP servers, or command injection in `jarvis mcp` CLI commands.

### Out of Scope

- Vulnerabilities inside third-party LLM providers, external APIs, or user-installed community MCP servers.
- Attacks requiring prior full local administrator compromise of the host Windows machine.
- Misconfigurations where a user intentionally exposes local portal or bridge ports to the public internet without additional network controls.

---

## Security Best Practices for Users

- **Protect `.env` and `Data/`:** Never commit `.env`, `Data/SessionCookies/`, or raw log files from `Data/logs/` (`jarvis.log`, `mobile_bridge.log`, `portal.log`, `baileys.log`, `agent_panel.log`, `stt_popup.log`, `faulthandler.log`) to public repositories or issues.
- **Audit External MCP Servers:** Only connect trusted MCP servers via `jarvis mcp add` and grant minimal token scopes (for example, read-only or repo-scoped tokens).
- **Keep Services on Trusted Networks:** Run the Unified Portal (`:8000`), Indexer (`:8080`), and Mobile Bridge (`:8090` / UDP `:8091`) only on localhost or a trusted private Wi-Fi network, and rotate `Data/SessionCookies/mobile_bridge_token.json` if a pairing QR or command is ever exposed.
- **Use App Passwords for Gmail:** Authenticate Gmail exclusively via a dedicated 16-character Google App Password (`jarvis login --mail`) rather than your main Google account password.
- **Review HITL Prompts:** Always verify recipients, message bodies, phone numbers, and file paths before approving Human-in-the-Loop prompts in the Agent Panel.
- **Stay Updated:** Run `jarvis update` regularly to receive the latest security patches and guardrails.