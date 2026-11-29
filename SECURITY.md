# Security Policy

**Jarvis OS Agent** is an autonomous AI operating system agent with direct access to Windows terminals, local files, desktop interfaces, messaging platforms, and paired Android devices. We take security and user safety seriously and appreciate responsible disclosure from the community.

---

## Supported Versions

Security fixes are released on the latest `main` branch and the current stable release channel.

| Version / Channel | Supported |
| :--- | :--- |
| Latest `stable` release | Yes |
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
- Affected subsystem or file path (for example: terminal tool, MCP bridge, Android WebSocket server, HITL consent gate, or token storage).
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

- **HITL Consent Gate Bypasses:** Any method that allows proactive agents or tool calls to execute restricted or destructive OS/communication actions without explicit user approval.
- **Prompt Injection to Unauthorized Execution:** Indirect prompt injection (via emails, WhatsApp/Telegram messages, scraped web pages, or indexed RAG files) resulting in arbitrary command execution or credential exfiltration.
- **Credential and Token Handling:** Leaks of `.env` secrets, encrypted OAuth/session tokens, or unredacted sensitive data written to `Data/jarvis.log`.
- **Local Services and Network Bridges:** Unauthorized access, CSRF, or command injection targeting the Unified Portal (`:8000`), Knowledge Indexer (`:8080`), or Termux Mobile Bridge (`:8090`).
- **File System and Path Traversal:** Tool calls escaping intended workspaces or corrupting system files on Windows.
- **MCP Integration:** Unsafe handling of `Data/mcp_servers.json`, environment variable leakage across MCP servers, or command injection in `jarvis mcp` CLI commands.

### Out of Scope

- Vulnerabilities inside third-party LLM providers, external APIs, or user-installed community MCP servers.
- Attacks requiring prior full local administrator compromise of the host Windows machine.
- Misconfigurations where a user intentionally exposes local portal ports to the public internet without authentication.

---

## Security Best Practices for Users

- **Protect `.env` and `Data/`:** Never commit `.env`, session files, or raw `Data/jarvis.log` files to public repositories or issues.
- **Audit External MCP Servers:** Only connect trusted MCP servers via `jarvis mcp add` and grant minimal token scopes (for example, read-only or repo-scoped tokens).
- **Keep Services Local:** Run the Unified Portal (`:8000`), Indexer (`:8080`), and Mobile Bridge (`:8090`) only on localhost or a trusted private local network.
- **Review HITL Prompts:** Always verify file paths, shell commands, and message recipients before approving Human-in-the-Loop prompts.
- **Stay Updated:** Run `jarvis update` regularly to receive the latest security patches and guardrails.