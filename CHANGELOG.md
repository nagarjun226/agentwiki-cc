# Changelog

All notable changes to AgentWiki-CC are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

### Added
- **`setup.sh`** — zero-friction installer. Handles venv creation, SDK install, hook registration, PATH setup, and CLI wrapper. `bash setup.sh --non-interactive` skips the wiki interview.
- **`README.md` install section** — `bash setup.sh` is now the primary installation path.
- **`Typing :: Typed` classifier** in `pyproject.toml`.
- **`mypy>=1.8` and `ruff>=0.4`** added to `[project.optional-dependencies.dev]`.
- **`mypy --strict` in CI** — lint job upgraded from `--ignore-missing-imports` to `--strict`; all 43 type errors resolved across `storage.py`, `index.py`, `init_cmd.py`, `scan.py`, `graph.py`, `lint.py`, `context.py`, `worker.py`, `cli.py`.

### Fixed
- **`publish.yml` version check** now reads version from `pyproject.toml` via `tomllib` instead of `import agentwiki` — fixes `ModuleNotFoundError` that occurred because the check ran before the package was installed.
- **`_parse_or_fail()` return type** corrected to `tuple[PageMeta, str]` (was `tuple[dict, str]`). The wrong annotation caused mypy to flag 5 legitimate `.title`, `.page_type`, `.tags` accesses on the result as attribute errors. `TYPE_CHECKING` guard added for the `PageMeta` import.
- **`storage.get_access_event_count()`** — added explicit `int()` cast on `row[0]` to avoid returning `Any` from an `int`-annotated function.
- **Bare `dict`/`list`/`frozenset` generics** replaced with fully-parameterised forms (`dict[str, Any]`, `list[dict[str, Any]]`, `frozenset[str]`) across 9 source files.
- **`graph.py` private helpers** (`_upsert_co_access`, `_upsert_sequential`, `_upsert_paths`) now have explicit `db: sqlite3.Connection` parameter instead of bare `db`.
- **PyPI badge** removed from README (package not yet published).

---

## [0.1.2] - 2026-04-16

### Fixed
- Hook registration in `agentwiki init` / `agentwiki hooks install` now emits the
  correct Claude Code hook schema (`{"hooks": [{"type": "command", ...}]}`)
  instead of the legacy flat `{"command": ..., "timeout": ...}` shape. The old
  shape caused Claude Code to fail loading `settings.json` entirely with
  "hooks: Expected array, but received undefined"
- `agentwiki hooks uninstall` and `agentwiki doctor` now recognise both the
  legacy flat schema and the new nested schema when scanning `settings.json`,
  so uninstall cleans up old installs correctly and doctor reports accurately

---

## [0.1.1] - 2026-04-16

### Fixed
- `ingest_model` fallback in `load_config` now returns the dated model ID
  `claude-sonnet-4-6-20250514` instead of bare alias `claude-sonnet-4-6` (matches
  the `Config` dataclass default and avoids model-resolution ambiguity)
- FTS5 upsert (`upsert_fts`) is now atomic — wrapped in a `with conn:` transaction
  to prevent a window where the page is absent from the index if the process
  crashes between the DELETE and the INSERT
- `_op_update_stale` now logs an error when its prompt file is missing instead of
  returning silently (consistent with all other operation handlers)
- `_load_rules` in `lint.py` now returns `{}` when the `rules:` key is present but
  empty in `lint-rules.yaml` (previously returned `None`)

### Added
- Named constants `COMPOSITE_W_STRUCTURAL = 0.3`, `COMPOSITE_W_ACCESS = 0.5`,
  `COMPOSITE_W_RECENCY = 0.2` in `storage.py` — single source of truth for the
  composite weight formula; previously the magic numbers appeared only in
  `upsert_node_weight()`
- Three missing worker prompts for the `generic-v1` template:
  `ingest-source.md`, `lint.md`, `refine-schema.md`
- Config fields `cold_start_min_pages` (default 10) and `cold_start_min_events`
  (default 10) — previously these were hardcoded constants in `context.py`; now
  they can be tuned per-deployment in `config.yaml`
- New test classes: `TestFormatContextNormalMode` (7 tests), `TestFormatContextMultiWiki`
  (3 tests), `TestConfigIngestModelDefault` (2 tests), `TestColdStartThresholdConfig`
  (3 tests), `TestLoadRules` (6 tests), `TestLink` (4 tests), `TestSchemaAddType`
  (2 tests), `TestSchemaEditPrompt` (2 tests), `TestGitCmd` (2 tests),
  `TestWorkerDeadLetters` (4 tests) — total test count 317 → 354
- `examples/` directory with annotated sample outputs: context injection block,
  cold-start block, a sample `gotcha` page, and a lint report
- `worker dead-letters` CLI command — list, inspect, and clear failed spool jobs
- `py.typed` marker (PEP 561) — package declares itself as typed
- Prompt variable validation in worker — logs a warning if a required `{{var}}` is
  absent from a custom prompt template before rendering
- `CODE_OF_CONDUCT.md` (Contributor Covenant v2.1) and `SECURITY.md`
- GitHub issue templates (bug report, feature request) and pull request template

### Changed
- CI matrix extended to Python 3.11, 3.12, 3.13; `lint` job added (ruff + mypy)
- PyPI publish workflow uses Trusted Publishing (OIDC — no stored API token)
- Windows import of `fcntl` is now guarded at module level with a clear
  `ImportError` message (AgentWiki-CC requires POSIX)

---

## [0.1.0] - 2026-04-14

Initial release.

### Installation

```bash
pip install agentwiki-cc
agentwiki init
```

### Added

**Core Architecture**
- Four-layer design: hooks → spool → worker → storage
- Spool-and-drain pattern using atomic file renames for reliable job queuing
- Background worker via Claude Code headless mode (`claude --print`)
- Internal git versioning of the `pages/` directory

**Storage**
- SQLite database with FTS5 full-text search index
- Schema: wikis, pages, sessions, session_events, co_access_edges, sequential_edges, paths, paths_archive tables
- `get_db()` connection factory with WAL mode and foreign key enforcement

**CLI** (`agentwiki` command)
- `init` — interactive wizard to create a new wiki
- `hooks install/uninstall` — Claude Code session hook management
- `ingest` — source file ingestion (full and incremental modes)
- `show` — display wiki pages with rich formatting
- `query` — FTS5 search with behavioral graph weight boosting
- `lint` — page quality checks with configurable rules
- `worker start/stop/status` — background worker lifecycle
- `doctor` — configuration and health diagnostics
- `list` — enumerate all configured wikis
- `decay` — manual weight decay trigger

**Context Injection**
- Composite scoring: structural weight + behavioral graph proximity + task relevance + pinned bonus + stale nudge
- Scores: `composite + 0.4*path_proximity + 0.3*task_relevance + 2.0*pinned + 0.5*stale`
- `weights.json` written by worker; hook reads it (no SQLite in hot path)
- Configurable `max_context_pages` (default 8)

**Behavioral Graph**
- Co-access edges (undirected, canonical order)
- Sequential edges (directed, consecutive page pairs)
- Path tracking for sequences of length 2–6
- Time decay with configurable half-life (default 30 days)
- `weights.json` generation from normalized graph weights

**Lint Rules**
- `thin_pages` — pages below word count threshold
- `missing_summary` — pages without a summary field
- `broken_links` — `related:` references to non-existent pages
- `stale_pages` — pages not updated within staleness threshold
- `orphan_pages` — pages with no incoming structural links
- `coverage_gaps` — modules/topics not yet documented
- `behavioral_link_suggestion` — co-access pairs missing structural links

**Templates**
- `codebase-v1` — 7 page types: overview, module, pattern, invariant, decision, gotcha, runbook
- `generic-v1` — 6 page types: overview, concept, how-to, reference, decision, gotcha

**Skills** (Claude Code slash commands installed to `~/.claude/commands/`)
- `/wiki-query` — FTS + graph-ranked search with synthesized answer
- `/wiki-show` — display a page with related-page hints
- `/wiki-list` — browse pages grouped by type
- `/wiki-search` — full-text search
- `/wiki-update` — write or update a page from within a session
- `/wiki-refine` — review schema and propose improvements
- `/wiki-design` — interactively design a new wiki type

**Incremental Scan**
- Git-based change detection (`git log <last_commit>..HEAD`)
- mtime fallback for non-git source directories
- Marks changed pages stale; worker updates only what changed

### Technical Notes

- Build backend: `setuptools.build_meta` (hatchling is incompatible with pyenv 3.11.0)
- FTS5 uses regular (not contentless) table — all columns stored for retrieval
- `AGENTWIKI_DIR` env var overrides `~/.agentwiki/` for test isolation
- Co-access edge canonical ordering: `(min(a, b), max(a, b))` for consistent keys
- `str.removeprefix()` used throughout (requires Python 3.9+)

[Unreleased]: https://github.com/nativeagents/agentwiki-cc/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/nativeagents/agentwiki-cc/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/nativeagents/agentwiki-cc/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/nativeagents/agentwiki-cc/releases/tag/v0.1.0
