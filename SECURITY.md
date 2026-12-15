# Security Policy / 安全政策

## Supported Versions / 受支持版本

| Version | Supported |
| :--- | :--- |
| `1.0.x` | ✅ Yes |

## Security Architecture Highlights / 安全设计要点

- **Loopback-First Binding**：Local console (`127.0.0.1:8890`) binds exclusively to loopback with `Host` allowlisting and `Origin`/`Referer` CSRF protection on `POST` endpoints.
- **Strict Public Tunnel Gate**：`cloudflared` and external gateways refuse to start unless `url-token`, `bearer`, `basic`, or `oauth` (OAuth 2.1 + PKCE) is active with a non-empty secret.
- **Filesystem & Credential Isolation**：`~/.gemini-mate/` uses `0700`/`0600` permissions; file paths resolve via `realpath` against mounted workspaces; `.env`, `*.key`, `*.pem`, `*.pass`, and `~/.ssh/*` are hidden from directory listings and searches.
- **Sandboxed Execution & Read-Only SSH**：Local `bash` uses macOS `sandbox-exec` (`no-network`, workspace-scoped writes); Read-Only SSH hosts validate commands via quote-aware lexical parsing and strict argument allowlists.

## Reporting a Vulnerability / 漏洞上报方式

**Please do not report security vulnerabilities through public GitHub issues.**  
**请勿在公开 Issue 中直接披露安全漏洞细节。**

Please report vulnerabilities privately via GitHub's **Private Vulnerability Reporting** (**Security → Advisories → Report a vulnerability** on `zyYuc/gemini-mate`), including:

- Affected version and component (`app/`, `core/`, or `ui/`)
- Steps to reproduce or minimal proof of concept
- Potential security impact and suggested mitigation (if any)

We aim to acknowledge reports within 72 hours and release fixes promptly.
