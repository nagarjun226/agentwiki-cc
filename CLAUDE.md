# CLAUDE.md — AgentWiki-CC

Project context for Claude Code when working on AgentWiki-CC.

## What this repo is

AgentWiki-CC is a Claude Code plugin. The agent maintains a wiki — typed pages written in markdown with YAML frontmatter, stored under `~/.nativeagents/plugins/agentwiki/` — that gets injected into each session at `SessionStart`. Knowledge accumulates across sessions instead of being re-derived from scratch.

Part of the NativeAgents cognitive stack:
- **AgentWiki-CC** (this repo) — compounding knowledge graph, retrieved on demand
- **AgentMemory-CC** — always-injected RAM, hard token budgets
- **AgentAudit-CC** — immutable event log, never injected

## Architecture in one paragraph

`storage.py` parses frontmatter + body from wiki pages. `graph.py` builds the backlink graph and myelination scores. `context.py` selects pages for injection at `SessionStart` based on scores. `index.py` manages the page index. `hook.py` handles `SessionStart` and `Stop` hook events. `worker.py` runs background ingestion. `cli.py` is the entry point.

## Development setup

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -e ../nativeagents-sdk-py  # not yet on PyPI
uv pip install -e ".[dev]"

# Run tests (always use venv Python to avoid stale system install)
.venv/bin/python -m pytest tests/ -v
```

## Key files

| File | Purpose |
|---|---|
| `src/agentwiki/config.py` | Paths and `deprecated_env_path` for `AGENTWIKI_DIR` |
| `src/agentwiki/storage.py` | Page I/O, frontmatter parsing, locking |
| `src/agentwiki/graph.py` | Backlink graph, myelination scoring |
| `src/agentwiki/context.py` | Page selection for session injection |
| `src/agentwiki/index.py` | Page index management |
| `src/agentwiki/hook.py` | `SessionStart` / `Stop` hook handler |
| `src/agentwiki/worker.py` | Background ingestion worker |
| `src/agentwiki/cli.py` | Typer CLI entry point |
| `hooks/agentwiki-hook.sh` | Shell shim registered with Claude Code |

## Conventions

- Python 3.11+, type-annotated public APIs
- `ruff check src/ tests/ && ruff format --check src/ tests/` must pass clean
- All tests use `tmp_path` — never touch real `~/.nativeagents/plugins/agentwiki`
- Always use `.venv/bin/python -m pytest` (system Python may load stale install)
- Hooks always exit 0 — never block Claude Code

## Storage layout

```
~/.nativeagents/plugins/agentwiki/
├── wiki/          # wiki pages (.md with frontmatter)
├── index.json     # page index
├── bin/           # hook shims
└── installation.json
```
