# Security Policy

**Jarvis OS Agent** is an autonomous AI operating system agent with direct access to Windows terminals, local files, desktop UI automation, messaging platforms, and paired Android devices. We take security and user safety seriously and appreciate responsible disclosure from the community.

---

## Supported Versions

Security fixes are released on the latest `main` branch and the current stable release channel.

| Version / Channel | Supported |
| :--- | :--- |
| Latest `stable` release (`v3.0.0`) | Yes |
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
- Affected subsystem or file path (for example: terminal tool, `GuiTools.py`, `ScreenCanvasTool.py`, `JarvisProtocol.py`, MCP bridge, Android WebSocket server, Unified Portal log endpoints, ZMQ HITL gate, or token storage).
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

- **ZMQ HITL Consent Gate Bypasses:** Any method that allows proactive triggers or tool calls to execute outgoing communication actions (Email, WhatsApp, Telegram, Phone SMS, or Phone Calls) without explicit user approval in the Agent Panel, or bypasses recipient locking.
- **GUI & Execution Guardrail Bypasses:** Bypassing `[SAFETY_BRAKE]` on high-stakes GUI actions (Delete, Uninstall, Format, Send, Payment, Logout, System Reset), disabling `Esc`/mouse-move GUI abort, or evading destructive-command / unsafe-Python auto-blockers in `execute_terminal_command` and `run_python_code`.
- **Proactive Privacy Leaks:** Any bypass causing incoming private message bodies, OTPs, or sensitive notification content to be spoken aloud instead of gated behind sender-only `TEASE_AND_ASK` teasers.
- **Prompt Injection to Unauthorized Execution:** Indirect prompt injection (via emails, WhatsApp/Telegram messages, phone notifications, scraped web pages, or indexed RAG files) resulting in arbitrary command execution or credential exfiltration.
- **Custom URL Protocol (`jarvis://`):** Argument injection, command execution, or unsafe URI handling in `JarvisProtocol.py` triggered from external browsers or applications.
- **Screen Canvas SVG Sanitization:** Bypasses in `sanitize_svg_markup` (`tools/SystemTools/ScreenCanvasTool.py`) allowing `<script>`, event handlers, `<foreignObject>`, or external `http`/`file`/`data` URLs to execute or load inside Qt.
- **Telegram Remote Bot Access Control:** Any bypass of the mandatory numeric `allowed_chat_id` lock allowing unauthorized Telegram users to execute PC commands.
- **Credential, Token, and Log Handling:** Leaks of `.env` secrets, Fernet AES-encrypted tokens (`Data/SessionCookies/*.enc` and `secret.key`), `X-Jarvis-Token` (`Data/SessionCookies/mobile_bridge_token.json`), or unredacted sensitive data written to `Data/logs/` or streamed to the Agent Panel.
- **Local Services and Network Bridges:** Unauthorized access, auth bypass, path traversal, CSRF, or command injection targeting the Unified Portal (`:8000`, including `/api/logs` and `/api/logs/stream`), Knowledge Indexer (`:8080`), token-authenticated Termux Mobile Bridge (TCP `:8090` and UDP `:8091` discovery), or local ZMQ sockets (`:5555`–`:5557`).
- **File System and Path Traversal:** Tool calls or log viewers escaping intended workspaces or `Data/logs/` allowlists, or corrupting system files on Windows.
- **MCP Integration:** Unsafe handling of `Data/mcp_servers.json`, environment variable leakage across MCP servers, or command injection in `jarvis mcp` CLI commands.

### Out of Scope

- Vulnerabilities inside third-party LLM providers, external APIs, or user-installed community MCP servers.
- Attacks requiring prior full local administrator compromise of the host Windows machine.
- Misconfigurations where a user intentionally exposes local portal or bridge ports to the public internet without additional network controls.

---

## Security Best Practices for Users

- **Protect `.env`, `Data/`, and Backups:** Never commit or publicly share `.env`, `Data/SessionCookies/`, `Data/jarvis_memory/`, raw logs from `Data/logs/`, automatic updater backups in `%LOCALAPPDATA%\Jarvis\Backups\`, or Desktop backup folders created during `jarvis uninstall`.
- **Audit External MCP Servers:** Only connect trusted MCP servers via `jarvis mcp add` and grant minimal token scopes (for example, read-only or repo-scoped tokens).
- **Keep Services on Trusted Networks:** Run the Unified Portal (`:8000`), Indexer (`:8080`), and Mobile Bridge (`:8090` / UDP `:8091`) only on localhost or a trusted private Wi-Fi network, and rotate `Data/SessionCookies/mobile_bridge_token.json` if a pairing QR or command is ever exposed.
- **Use App Passwords for Gmail:** Authenticate Gmail exclusively via a dedicated 16-character Google App Password (`jarvis login --mail`) rather than your main Google account password.
- **Review HITL & Safety Prompts:** Always verify recipients, message bodies, phone numbers, and risky GUI actions before approving Agent Panel HITL cards or `ask_user` confirmations.
- **Stay Updated & Run Diagnostics:** Run `jarvis update` regularly for security patches and `jarvis doctor` to verify local configuration and crash logs.