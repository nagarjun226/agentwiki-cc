# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | ✅ Active  |

## Scope

AgentWiki-CC is a local tool — it runs entirely on your machine and does not
transmit wiki data to external servers. Relevant security concerns include:

- **Local file access**: The worker reads/writes files under `~/.nativeagents/plugins/agentwiki/`
- **Shell injection**: Worker prompts are passed to `claude --print`; improper
  template variable handling could allow injection if wiki names contain shell
  metacharacters
- **Dependency vulnerabilities**: `click`, `pyyaml`, `rich` are runtime dependencies

## Reporting a Vulnerability

**Do not open a public GitHub issue for security vulnerabilities.**

Please report security issues by:

1. Opening a **private** [GitHub Security Advisory](https://github.com/nativeagents/agentwiki-cc/security/advisories/new)
2. Including: description of the vulnerability, steps to reproduce, potential impact,
   and (if known) suggested fix

We will acknowledge receipt within 48 hours and aim to provide a fix or mitigation
within 14 days for confirmed vulnerabilities.

## Security Best Practices for Users

- Keep `~/.nativeagents/plugins/agentwiki/` permissions restricted (`chmod 700 ~/.nativeagents/plugins/agentwiki`)
- Do not add untrusted source directories to your wiki sources
- Review worker-prompt templates before using custom templates from third parties
- Use `agentwiki doctor` regularly to check your installation health
