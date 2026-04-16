# AgentWiki-CC — Full Product Specification

## v0.1 Draft — Iteration 5 (Implementation Loop 1)

A persistent, agent-maintained wiki system for Claude Code. The agent writes it, the agent reads it, humans can browse it. Knowledge compounds across sessions instead of being re-derived from scratch.

Part of the [NativeAgents](https://github.com/nativeagents) ecosystem.

---

## 1. What This Is

AgentWiki-CC is a CLI-native, agent-maintained knowledge base that integrates with Claude Code through hooks, skills, and background processes. It implements the [LLM Wiki pattern](https://github.com/karpathy/llm-wiki) — where the LLM incrementally builds and maintains a structured, interlinked wiki from raw sources — applied specifically to coding assistants and their need for persistent, compounding codebase knowledge.

### The Problem

Every Claude Code session starts from near-zero context:
- The agent re-reads files to re-understand architecture it understood yesterday
- Discoveries from last session (footguns, invariants, patterns) vanish into chat history
- CLAUDE.md is the only persistence mechanism — flat, human-maintained, grows unwieldy
- RAG systems re-derive knowledge on every query; nothing accumulates

### The Solution

A wiki that sits between the raw codebase and the agent's context window:
- **The agent maintains it** — no human authoring burden
- **It compounds** — every session adds knowledge, every ingest strengthens the graph
- **It's always current** — background workers detect source changes and update pages
- **It's structured** — typed pages, frontmatter, backlinks, not a flat file
- **It learns access patterns** — frequently-used paths through the wiki become "myelinated," surfacing faster

### Positioning

```
AgentAudit:  observability — what the agent DID
AgentWiki:   knowledge     — what the agent KNOWS
```

Both are standalone. Both are Claude Code plugins. Both live in `~/.<name>/`.

---

## 2. Architecture Overview

```
                          ┌─────────────────┐
                          │  Raw Sources     │
                          │  (code, docs,    │
                          │   transcripts)   │
                          └────────┬─────────┘
                                   │
                    ┌──────────────▼──────────────┐
                    │    Background Worker          │
                    │    (Claude Code headless)     │
                    │    Ingest · Update · Lint     │
                    └──────────────┬──────────────┘
                                   │ writes
                    ┌──────────────▼──────────────┐
                    │    ~/.agentwiki/              │
                    │    ┌─────────────────────┐   │
                    │    │ Wiki Pages (md)      │   │
                    │    │ Index + Log          │   │
                    │    │ Access Graph (SQLite)│   │
                    │    │ Internal Git         │   │
                    │    └─────────────────────┘   │
                    └──────────┬──────┬───────────┘
                               │      │
              reads (hook)─────┘      └────reads (skill/CLI)
                               │      │
                    ┌──────────▼──────▼───────────┐
                    │    Claude Code Session        │
                    │                              │
                    │  SessionStart → context block │
                    │  Mid-session → CLI queries    │
                    │  Stop → access log flushed    │
                    └──────────────────────────────┘
```

### Four System Layers

| Layer | Mechanism | Trigger | Role |
|-------|-----------|---------|------|
| **Hooks** | Claude Code hook scripts | SessionStart, Stop | Deterministic context injection + session logging |
| **Skills** | Claude Code slash commands | Agent decides | Mid-session wiki navigation + updates |
| **CLI** | `agentwiki` command | Human or agent | Setup, query, maintenance, exploration |
| **Worker** | Headless Claude process | Cron + hook events | Background ingest, update, lint |

### Critical Invariants

Like AgentAudit, AgentWiki has non-negotiable design rules:

1. **Hooks never block Claude Code.** The hook script always exits 0 within the timeout. All errors are logged and swallowed. A broken wiki must never break the coding session.

2. **The wiki is the only mutable layer.** Raw sources are read-only. The agent never modifies source files through AgentWiki. Writes only go to `~/.agentwiki/`.

3. **Access events are immutable.** The `access_events` table is append-only. Weights and projections are derived and rebuildable from this log — same event-sourcing pattern as AgentAudit.

4. **Offline-safe.** Without Claude Code or network, the wiki still functions in read-only mode: context injection works (reads pre-computed files), CLI queries work (reads markdown + FTS5), skills work (call CLI). Only background worker operations (ingest, update, lint) require Claude Code headless.

5. **Spool files survive crashes.** Work items are written atomically (rename) before the hook exits. If the worker dies, spool files persist and are processed on next run.

6. **Internal git never blocks operations.** Git commits are best-effort. A failed commit logs a warning but doesn't stop the worker or corrupt the wiki.

7. **Templates are the floor, not the ceiling.** Every template file (WIKI.md, page-types, worker-prompts, lint-rules) is user-editable markdown/YAML. The worker reads these at runtime — change the file, change the behavior. No compiled schemas.

---

## 3. Installation & Onboarding

### Install

```bash
pip install agentwiki-cc
```

Zero external infrastructure. SQLite for graph storage. Markdown files for wiki content. Git for internal versioning. Claude API for the background worker.

### Prerequisites

- Python 3.11+
- Claude Code installed and configured
- The background worker runs **Claude Code in headless/non-interactive mode** (`claude --print` or equivalent), not the raw Anthropic API. This means:
  - No separate API key needed — uses Claude Code's existing authentication
  - The worker has access to Claude Code's full tool set (Read, Write, Edit, Bash, etc.)
  - Cost is on the user's existing Claude Code plan, not separate API billing
  - If Claude Code is not installed or not authenticated: worker operations are skipped; hooks and CLI still work (read-only mode)

### `agentwiki init`

```
$ agentwiki init

Wiki type:
  1. codebase    — code architecture, patterns, decisions, gotchas
  2. product     — features, specs, roadmap, product decisions
  3. customer    — personas, pain points, feature requests
  4. team        — norms, ceremonies, working agreements
  5. directory   — people, teams, expertise maps
  6. custom      — blank schema, you define everything

> 1

Wiki name [agentaudit-codebase]: agentaudit-codebase

Source directory: ~/code/agentaudit-cc
  Git repo detected. Change tracking: git-based.

Add another source? [y/N]: n

Register Claude Code hooks? [Y/n]: y
  Added SessionStart hook → agentwiki context
  Added Stop hook → agentwiki session-end

Set up background worker? [Y/n]: y
  Hourly source scan: scheduled
  Nightly lint + decay: scheduled

Run initial ingest now? [Y/n]: y
  Background worker launched. Progress: agentwiki status
```

### What `init` Does

1. Creates `~/.agentwiki/` if it doesn't exist
2. Initializes internal git repo (`git init`) if first wiki
3. Copies the selected template into `~/.agentwiki/wikis/<name>/`
4. Registers source directories in `~/.agentwiki/config.yaml`
5. Adds hooks to Claude Code's `settings.json`
6. Creates launchd plist (macOS) or crontab entries (Linux) for scheduled jobs
7. Optionally triggers initial ingest

### Post-Init: Agent-Assisted Schema Refinement

After first ingest, user can run `/wiki-refine` in Claude Code:

```
Agent: I've reviewed your initial wiki. Your codebase has strong event-sourcing
patterns and explicit invariants. Want me to:
  1. Add an `async-pipeline` page type for your spool-and-drain patterns?
  2. Prioritize invariant pages in context injection?
  3. Add a `policy-rule` page type for your YAML rule engine?
```

The agent customizes the template to the specific codebase. The template is the starting point; the conversation is the refinement.

---

## 4. Directory Structure

### `~/.agentwiki/`

```
~/.agentwiki/
├── .git/                              # internal git — versions the wiki itself
├── config.yaml                        # global config: wikis, sources, cron, API settings
│
├── wikis/
│   ├── agentaudit-codebase/
│   │   ├── WIKI.md                    # schema: page types, conventions, maintenance rules
│   │   ├── page-types/                # per-type markdown templates (user-editable)
│   │   │   ├── overview.md
│   │   │   ├── module.md
│   │   │   ├── pattern.md
│   │   │   ├── invariant.md
│   │   │   ├── decision.md
│   │   │   ├── gotcha.md
│   │   │   └── runbook.md
│   │   ├── lint-rules.yaml            # lint config (user-editable)
│   │   ├── context-format.md          # context block format (user-editable)
│   │   ├── worker-prompts/            # prompts for headless Claude (user-editable)
│   │   │   ├── ingest-initial.md      # full codebase → wiki pages
│   │   │   ├── ingest-source.md       # single new source → wiki updates
│   │   │   ├── ingest-session.md      # session transcript → learnings
│   │   │   ├── update-stale.md        # source changed → update wiki page
│   │   │   ├── lint.md                # find problems in the wiki
│   │   │   └── refine-schema.md       # review wiki, suggest schema improvements
│   │   ├── index.md                   # catalog of all pages (worker-maintained)
│   │   ├── log.md                     # append-only activity log (worker-maintained)
│   │   └── pages/                     # the actual wiki content (worker-maintained)
│   │       ├── overview.md
│   │       ├── modules/
│   │       ├── patterns/
│   │       ├── invariants/
│   │       ├── decisions/
│   │       ├── gotchas/
│   │       └── runbooks/
│   │
│   └── <other-wiki>/
│       └── ...
│
├── templates/                         # shipped defaults (read-only reference)
│   ├── codebase-v1/
│   ├── product-v1/
│   ├── customer-v1/
│   ├── team-v1/
│   ├── directory-v1/
│   └── custom/
│
├── access.db                          # SQLite: behavioral graph (access events, weights, paths)
├── graph/
│   └── weights.json                   # pre-computed weight snapshot for fast hook reads
│
├── spool/                             # incoming work for background worker
├── worker/
│   ├── worker.py                      # the background process
│   └── worker.lock                    # prevents concurrent worker runs
│
└── bin/
    └── agentwiki-hook.sh              # hook script (always exits 0)
```

### Internal Git

`~/.agentwiki/` is a git repo. Every worker run commits changes:

```
[agentaudit-codebase] ingest: initial scan — 24 pages created
[agentaudit-codebase] update: drain.py changed → patterns/spool-and-drain.md updated
[agentaudit-codebase] session: session abc123 — added gotchas/cursor-double-counting.md
[agentaudit-codebase] lint: nightly scan — 3 stale pages flagged
[graph] decay: nightly weight decay applied, 2 paths archived
```

Benefits:
- `git log` shows knowledge evolution timeline
- `git diff HEAD~1` shows what the worker changed
- `git blame` shows when a piece of knowledge was first written
- Template upgrade = three-way merge (template baseline vs user customizations vs new template)

---

## 5. Wiki Types & Templates

### Shipped Templates

| Template | Page Types | Raw Sources | Primary Use |
|----------|-----------|-------------|-------------|
| `codebase-v1` | overview, module, pattern, invariant, decision, gotcha, runbook | Source code, tests, git history | Code architecture knowledge |
| `product-v1` | overview, feature, spec, decision, metric, roadmap-item | PRDs, specs, changelogs | Product knowledge |
| `customer-v1` | overview, persona, pain-point, feature-request, verbatim, account | Call transcripts, support tickets, NPS | Customer knowledge |
| `team-v1` | overview, norm, ceremony, decision, role, working-agreement | Retro notes, process docs, meeting notes | Team process knowledge |
| `directory-v1` | overview, person, team, expertise, channel | Org docs, Slack exports | People/org knowledge |
| `custom` | (user defines) | (user defines) | Anything |

### What a Template Contains

Every template is a directory with these files:

```
codebase-v1/
├── WIKI.md              # the schema — page type definitions, conventions, rules
├── page-types/          # blank template for each page type
├── lint-rules.yaml      # default lint checks
├── context-format.md    # how SessionStart context block is formatted
└── worker-prompts/      # prompts the worker uses for each operation
```

All files are markdown or YAML. All are user-editable after `init` copies them. The worker reads these files at runtime — there's no compiled schema. Change the markdown, change the behavior.

### Template Customization Levels

**Level 1 — Edit WIKI.md**: adjust page types, rename fields, change conventions.
```bash
agentwiki schema edit <wiki-name>
```

**Level 2 — Add/remove page types**: add a custom type, remove one you don't use.
```bash
agentwiki schema add-type <wiki-name> --name policy-rule
agentwiki schema remove-type <wiki-name> --name runbook
```

**Level 3 — Edit worker prompts**: change how the worker reasons about your codebase.
```bash
agentwiki schema edit-prompt <wiki-name> --prompt ingest-initial
```

**Level 4 — Agent-assisted refinement**: let the agent analyze your wiki and propose schema changes.
```
/wiki-refine
```

### Template Versioning

Templates are versioned (`codebase-v1`, `codebase-v2`). Upgrades:

```bash
agentwiki template upgrade <wiki-name>
```

Uses the internal git to three-way merge. The merge applies only to **template files** (WIKI.md, page-types/, lint-rules.yaml, context-format.md, worker-prompts/) — never to generated content (pages/, index.md, log.md). Strategy:

1. At `init` time, the exact template version is recorded in `config.yaml` (`template_baseline: codebase-v1`)
2. On `upgrade`: diff the original template (from shipped `templates/codebase-v1/`) against the user's current template files
3. Three-way merge: original template + user edits + new template version
4. Conflicts are written as standard git conflict markers — user resolves manually
5. Generated pages are never touched by the upgrade process

---

## 6. The Codebase Wiki Schema (Default Template)

### Page Types

| Type | Purpose | Singleton? |
|------|---------|------------|
| `overview` | System-level: what it is, architecture, entry points | Yes |
| `module` | One per major module/subsystem | No |
| `pattern` | Recurring design approaches used in the codebase | No |
| `invariant` | Things that MUST always be true | No |
| `decision` | WHY something is the way it is | No |
| `gotcha` | Footguns, traps, non-obvious behaviors | No |
| `runbook` | How to perform specific operational tasks | No |

### Standard Frontmatter

Every page:

```yaml
---
type: module
title: "Collector"
status: current              # current | stale | unverified | archived
source_files:                # files this page is derived from
  - src/agentaudit/collector.py
last_reviewed: 2026-04-14    # when worker last verified vs source
last_source_change: 2026-04-12  # newest source_file mtime at last review
related:                     # backlinks to other wiki pages
  - patterns/spool-and-drain.md
  - invariants/hook-always-exits-0.md
tags: [capture, reliability]
pinned: false                # if true, always appears in context block
---
```

The `source_files` + `last_source_change` pair is the continuous update mechanism. If any file in `source_files` has changed since `last_reviewed`, the page is flagged stale.

### Page Templates

**`overview.md`** (singleton)
```markdown
## What This System Does
[1-3 sentences. Problem, users, value.]

## Architecture
[Layers and connections. ASCII diagram or structured description. Links to module pages.]

## Entry Points
[Key files/commands a new agent should read first.]

## Key Concepts
[5-10 concepts with links to their pages.]
```

**`module.md`**
```markdown
## Responsibility
[One sentence. What this module's job is and isn't.]

## Public Interface
[Key functions/classes/commands. What other modules depend on.]

## Invariants
[What this module guarantees. Links to invariant pages.]

## Dependencies
[What it calls. What calls it.]

## Source Files
[Paths.]

## Patterns Used
[Links to pattern pages.]

## Known Gotchas
[Links to gotcha pages.]
```

**`pattern.md`**
```markdown
## Problem
[What problem this solves.]

## The Pattern
[How it works. File references or code examples.]

## When to Use / When NOT to Use
[Trigger conditions and anti-patterns.]

## Implementations
[Which modules use this. Links.]

## Tradeoffs
[What you give up.]
```

**`invariant.md`**
```markdown
## The Invariant
[Exact verifiable statement.]

## Why It Matters
[What breaks if violated.]

## How It's Enforced
[Code, tests, or convention.]

## Modules Affected
[Links.]
```

**`decision.md`**
```markdown
## Decision
[What was decided.]

## Context
[Why. What problem it solved.]

## Alternatives Considered
[What was rejected and why.]

## Consequences
[What became easier. What became harder.]

## Review Trigger
[When to revisit this decision.]
```

**`gotcha.md`**
```markdown
## The Trap
[What the footgun is.]

## How You Encounter It
[What triggers it.]

## How to Avoid / Fix
[Correct approach.]

## Discovered
[Session or commit where learned.]
```

**`runbook.md`**
```markdown
## Task
[What this covers.]

## Prerequisites
[What must be true first.]

## Steps
[Numbered, specific.]

## Failure Modes
[What can go wrong.]
```

### Lint Rules (default)

```yaml
# lint-rules.yaml for codebase-v1
rules:
  staleness:
    enabled: true
    description: "Flag pages where source files changed after last review"
    severity: warning
    
  orphans:
    enabled: true
    description: "Flag pages with no inbound links from other pages"
    severity: info
    
  coverage_gaps:
    enabled: true
    description: "Flag source files/directories with no corresponding wiki page"
    severity: warning
    min_file_size: 50  # lines — skip trivial files
    
  dead_links:
    enabled: true
    description: "Flag related: entries pointing to non-existent pages"
    severity: error
    
  missing_overview:
    enabled: true
    description: "Error if no overview.md exists"
    severity: error
    
  thin_pages:
    enabled: true
    description: "Flag pages with fewer than 100 words"
    severity: info
    min_words: 100
    
  high_weight_stale:
    enabled: true
    description: "Flag stale pages with high access weight (priority fix)"
    severity: error
    weight_threshold: 0.7
    
  behavioral_link_suggestion:
    enabled: true
    description: "Suggest structural links where strong behavioral edges exist"
    severity: info
    co_access_threshold: 0.6
```

---

## 7. The Four System Layers (Detail)

### Layer 1: Hooks (Deterministic, Always-On)

Registered in Claude Code's `settings.json` during `agentwiki init`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "command": "~/.agentwiki/bin/agentwiki-hook.sh context",
        "timeout": 5000
      }
    ],
    "Stop": [
      {
        "command": "~/.agentwiki/bin/agentwiki-hook.sh session-end $SESSION_ID",
        "timeout": 5000
      }
    ]
  }
}
```

**`agentwiki-hook.sh context`** (SessionStart)

The hook script is a thin shell wrapper that calls the CLI:
```bash
#!/bin/bash
# ~/.agentwiki/bin/agentwiki-hook.sh
# Always exits 0 — never blocks Claude Code
agentwiki "$@" 2>/dev/null || true
```

So `agentwiki-hook.sh context` just runs `agentwiki context`. The CLI does the actual work:

Fast path — no LLM, no SQLite queries at runtime:
1. Reads pre-computed `~/.agentwiki/graph/weights.json` (generated nightly by decay job)
2. Reads current git branch + last commit from cwd (task hint)
3. Reads `index.md` + last 5 entries of `log.md` for each active wiki
4. Detects mode: building / cold-start / normal (based on page count vs `cold_start_min_pages`
   and access event count vs `cold_start_min_events` — both configurable in `config.yaml`,
   default 10 each)
5. Formats context block using `context-format.md` template
6. Outputs to stdout (Claude Code injects into session)

Total latency target: < 200ms. All local file reads, no network, no LLM.

**First-run fallback:** If `weights.json` doesn't exist yet (between `init` and first nightly job), the hook falls through to cold-start mode (reads `index.md` only). The initial ingest worker also generates `weights.json` after completing, so the gap is only between `init` and ingest completion.

**Corruption fallback:** If `weights.json` is unreadable (corrupt JSON, permission error), the hook falls through to cold-start mode and logs a warning to stderr.

Output example:
```
━━━ AgentWiki: agentaudit-codebase ━━━━━━━━━━━━━━━━━━━━━
Task hint: fix/drain-deadlock → surfacing drain + concurrency pages

★ HIGH   invariants/hook-always-exits-0.md       (weight: 0.94)
★ HIGH   modules/collector.md                    (weight: 0.89)
★ HIGH   modules/drain.md                        (weight: 0.84, task-boosted)
→ PATH   collector → drain → spool-and-drain     (weight: 0.88, pre-loaded)

⚠ STALE  patterns/spool-and-drain.md             (drain.py changed 1d ago)

Recent: gotchas/async-trap.md created (2d ago)

agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

**`agentwiki-hook.sh session-end`** (Stop)

1. Spools session metadata to `~/.agentwiki/spool/` (atomic rename — same pattern as AgentAudit)
   - Spool file contains: session_id, transcript_path, cwd, timestamp
   - Note: mid-session access events are already in `access.db` (each CLI call writes directly)
   - The spool is only for the worker: "process this session's transcript for learnings"
2. Kicks the background worker: `python -m agentwiki.worker &`
   - Worker picks up spool files, runs session learning extraction, processes any other queued work
   - If worker is already running (lock held), the spool file waits for next run
3. Always exits 0 — never blocks Claude Code

### Layer 2: Skills (Agent-Driven, Mid-Session)

Claude Code skills registered during `agentwiki init`. The agent invokes these autonomously based on the WIKI.md conventions.

| Skill | Purpose |
|-------|---------|
| `/wiki-query <question>` | Search wiki, return synthesized answer with page references |
| `/wiki-show <page>` | Display a specific wiki page |
| `/wiki-list [--type <type>] [--wiki <name>]` | List pages with optional filtering |
| `/wiki-search <term>` | Full-text search across wiki pages |
| `/wiki-update <page>` | Agent creates or updates a wiki page (filed as a learning) |
| `/wiki-refine` | Agent reviews wiki and proposes schema customizations |
| `/wiki-design <name>` | Agent helps user build a custom wiki type from scratch |

Skills call the CLI under the hood. Every skill invocation is logged to `access.db`.

**How skills are installed:**

`agentwiki init` creates skill definition files in `~/.claude/commands/` (Claude Code's custom slash command directory):

```
~/.claude/commands/
├── wiki-query.md
├── wiki-show.md
├── wiki-list.md
├── wiki-search.md
├── wiki-update.md
├── wiki-refine.md
└── wiki-design.md
```

Each skill file is a markdown prompt that instructs Claude Code how to invoke the CLI. Example `wiki-show.md`:

```markdown
Show a wiki page. Usage: /wiki-show <page-path>

Run: `agentwiki show $ARGUMENTS`

Display the output to the user. If the page has related pages listed in its frontmatter,
mention them as "Related pages" at the end.
```

This approach means skills are just files — no plugin system, no compilation. `agentwiki init` copies them; `agentwiki uninstall` removes them.

### Layer 3: CLI (Human + Agent Interface)

```bash
# Setup & config
agentwiki init                             # interactive setup
agentwiki status                           # all wikis: health, page count, staleness
agentwiki source add --wiki <name> <path>  # register new source dir → queues initial ingest for new files
agentwiki source list                      # show all registered sources + last ingest timestamps
agentwiki uninstall                        # remove hooks, skills, cron jobs (wiki data preserved in ~/.agentwiki/)

# Query & navigate
agentwiki query <question> [--wiki <name>] # search + rank by behavioral graph
agentwiki show <page-path>                 # display a wiki page
agentwiki list [--type <type>] [--wiki <name>]  # list pages
agentwiki search <term> [--all-wikis]      # full-text search

# Agent writes (mid-session — agent discovered something worth filing)
agentwiki update <page-path> --content-file <path>  # write page from a temp file
agentwiki update <page-path> --stdin                 # pipe content from stdin
agentwiki link <from> <to>                           # add explicit backlink
# Typical agent workflow: write page content to /tmp/wiki-page.md, then:
#   agentwiki update gotchas/new-trap.md --content-file /tmp/wiki-page.md
# The CLI validates frontmatter, updates index.md, logs the event, commits to internal git

# Maintenance (these write spool files → kick the worker in background)
agentwiki ingest [--wiki <name>]           # queue ingest for new/changed sources since last run
agentwiki ingest --file <path>             # queue single-source ingest
agentwiki lint [--wiki <name>]             # full health check
agentwiki lint --check <rule>              # run specific lint rule

# Schema
agentwiki schema edit <wiki-name>          # open WIKI.md in $EDITOR
agentwiki schema add-type <wiki-name> --name <type>
agentwiki schema edit-prompt <wiki-name> --prompt <name>
agentwiki template list                    # show available templates
agentwiki template upgrade <wiki-name>     # upgrade to newer template version

# Graph & access patterns
agentwiki graph stats                      # node/edge/path counts, strongest paths
agentwiki graph show <page>                # show weights + connections for a page
agentwiki graph paths [--min-weight 0.5]   # show myelinated paths above threshold
agentwiki graph decay --dry-run            # preview decay effects

# Worker management
agentwiki worker status                    # is worker running? last run? queue depth?
agentwiki worker run                       # manually trigger worker
agentwiki worker log                       # show recent worker activity

# Wiki management
agentwiki wiki list                        # show all configured wikis
agentwiki wiki delete <name>               # remove a wiki (pages deleted, access events preserved)
agentwiki source remove --wiki <name> <path>  # unregister a source directory

# Page management
agentwiki delete <page-path>               # remove a wiki page, update index.md + backlinks
agentwiki rename <old-path> <new-path>     # rename/move a page, update all backlinks

# Diagnostics
agentwiki doctor                           # verify installation health: SQLite, git, hooks, cron, permissions
agentwiki log [--wiki <name>] [--tail N]   # show wiki activity log
agentwiki git log                          # show internal git history
agentwiki context                          # output what SessionStart hook would inject

# Global flags (available on all commands)
# --json                                   # output structured JSON instead of human-readable text
#                                          # (useful for skill integration — skills parse JSON, not prose)
```

### Layer 4: Background Worker (Headless Claude Code)

The worker is the intelligence engine. It runs **Claude Code in headless/non-interactive mode** to perform operations that require synthesis.

**Process model:**
- Single-process with file lock (`worker.lock`) — no concurrent workers
- Triggered by: cron schedule, hook spool event, manual `agentwiki worker run`
- Reads work items from `~/.agentwiki/spool/`
- Each work item: a JSON file with `{operation, wiki_name, payload}`
- Invokes Claude Code via: `claude --print --model <model> -p "<prompt>"` (non-interactive, stdout capture)
- Claude Code has full tool access (Read, Write, Edit, Bash) — it can read source files, write wiki pages, run git commands

**Operations:**

| Operation | Trigger | What it does | Model |
|-----------|---------|-------------|-------|
| `ingest-initial` | `agentwiki init` | Full codebase scan → create all wiki pages | sonnet |
| `ingest-source` | New file in source dir | Read source, create/update relevant pages | sonnet |
| `ingest-session` | Stop hook | Read transcript, extract learnings → update pages | sonnet |
| `update-stale` | Source file changed | Re-read source + current page → update page | haiku |
| `lint` | Nightly cron | Find problems, flag stale pages, suggest backlinks | haiku |
| `decay` | Nightly cron | Apply time decay to graph weights | none (pure Python, no LLM) |

**Worker prompt construction:**

For each LLM operation, the worker script:
1. Reads the operation-specific prompt template from `worker-prompts/<operation>.md`
2. Reads the wiki's `WIKI.md` schema (so Claude knows the conventions)
3. Reads `index.md` (so Claude knows what pages exist)
4. Interpolates the relevant input (source file paths, transcript path, stale page path)
5. Invokes Claude Code headless: `claude --print --model <model> -p "<assembled_prompt>"`
6. Claude Code reads the actual files, generates wiki page content, and writes them directly
7. Worker validates the output (pages exist, frontmatter valid), logs to `log.md`
8. Worker commits changes to internal git

**Example worker prompt (update-stale.md):**

```markdown
You are maintaining a codebase wiki at ~/.agentwiki/wikis/{{wiki_name}}/.

The wiki schema is defined in: ~/.agentwiki/wikis/{{wiki_name}}/WIKI.md
The current index is at: ~/.agentwiki/wikis/{{wiki_name}}/index.md

The following wiki page is STALE — its source files have changed since it was last reviewed:

Wiki page: ~/.agentwiki/wikis/{{wiki_name}}/pages/{{page_path}}
Source files that changed: {{changed_files}}

Your task:
1. Read the current wiki page
2. Read each changed source file
3. Run `git log --oneline -5 -- {{changed_files}}` to understand what changed and why
4. Update the wiki page to reflect the current state of the source files
5. Preserve the page structure defined in the WIKI.md schema
6. Update the frontmatter: set status to "current", update last_reviewed to today, update last_source_change
7. If the changes invalidate any related pages (listed in frontmatter), note this in the log
8. Write the updated page back to the same path

Do NOT modify any source files. Only write to files under ~/.agentwiki/.
```

**Initial ingest chunking:**

For large codebases (>50 files), the initial ingest chunks work:
1. Walk the source tree, group files by directory/module
2. Process each module independently — one Claude Code invocation per module
3. Each invocation receives: WIKI.md schema context + the module's file paths
4. Claude Code reads the files, writes module/pattern/invariant pages directly
5. After all modules: one final synthesis call to write `overview.md` and cross-link all pages
6. Progress tracked in spool (each chunk = one spool file): `agentwiki status` shows completion

**Concurrency:**
- File lock (`worker.lock`) using `fcntl.flock` — prevents concurrent worker runs
- Spool files persist until processed — same durability model as AgentAudit
- If worker is killed: spool files survive, next run picks them up
- `access.db` uses WAL mode for concurrent read (hooks) + write (worker) safety

---

## 8. The Behavioral Graph (Access Patterns & Myelination)

### The Neural Analogy

In neuroscience, repeatedly-used neural pathways develop thicker myelin sheaths — insulation that makes signal transmission faster and more reliable. Unused pathways weaken and are eventually pruned.

AgentWiki implements this for wiki navigation:
- **Pages** = neurons (nodes with activation weights)
- **Links** = synapses (edges with traversal weights)
- **Access paths** = neural pathways (sequences with compound weights)
- **Time decay** = forgetting (unused connections fade)
- **Repeated traversal** = myelination (frequently-used paths strengthen)

### Storage: `access.db`

SQLite in WAL mode (same as AgentAudit) for concurrent read (hooks reading weights) + write (CLI logging access events) safety.

**How access events are logged:**
- **CLI commands** (`agentwiki show`, `agentwiki query`): the CLI writes directly to `access_events` before returning output. Synchronous, fast (single INSERT). The `sequence` column is assigned as `MAX(sequence) + 1 WHERE session_id = current` — monotonically increasing within a session. The `session_id` is read from the `CLAUDE_SESSION_ID` environment variable (set by Claude Code for hooks and available in the session environment).
- **Skills** (`/wiki-show`, `/wiki-query`): call the CLI, so logging happens through the same path.
- **Context injection** (SessionStart hook): the `agentwiki context` CLI command, after formatting and outputting the context block, writes a `context-inject-log` spool file listing which pages were injected. The worker backfills `access_events` with `event_type = context_inject` entries. This keeps the hook fast (spool write is an atomic file rename, no SQLite in the hot path).
- **Session end** (Stop hook): spools session metadata (session_id, transcript_path) for the worker. Mid-session access events are already in `access.db` (written by each CLI call). The spool is only for worker tasks: session learning extraction and path detection.

```sql
-- Raw access events (immutable log — like AgentAudit's events table)
CREATE TABLE access_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    wiki_name   TEXT NOT NULL,
    page        TEXT NOT NULL,
    event_type  TEXT NOT NULL,   -- page_view | query_result | context_inject | related_follow | page_update
    source      TEXT,            -- cli | hook | skill
    query       TEXT,            -- if triggered by a query
    from_page   TEXT,            -- if navigated from another page
    from_wiki   TEXT,            -- if navigated from a different wiki (cross-wiki)
    task_hint   TEXT,            -- git branch / recent commit (cwd context)
    sequence    INTEGER          -- order within session (1, 2, 3...)
);

-- Node weights (projection — rebuilt from access_events)
CREATE TABLE node_weights (
    wiki_name   TEXT NOT NULL,
    page        TEXT NOT NULL,
    structural_weight   REAL DEFAULT 0,  -- from inbound link count + centrality
    access_weight       REAL DEFAULT 0,  -- from time-decayed access frequency
    recency_weight      REAL DEFAULT 0,  -- from most recent access
    composite_weight    REAL DEFAULT 0,  -- weighted combination
    access_count        INTEGER DEFAULT 0,
    last_accessed       TEXT,
    PRIMARY KEY (wiki_name, page)
);

-- Co-access edges (undirected — pages accessed in the same session)
-- For cross-wiki edges: wiki_a != wiki_b. For same-wiki: wiki_a == wiki_b.
CREATE TABLE co_access_edges (
    wiki_a      TEXT NOT NULL,
    page_a      TEXT NOT NULL,
    wiki_b      TEXT NOT NULL,
    page_b      TEXT NOT NULL,
    raw_weight  REAL DEFAULT 0,       -- unnormalized (sum of decayed co-accesses)
    weight      REAL DEFAULT 0,       -- normalized [0, 1] by nightly job
    session_count INTEGER DEFAULT 0,
    last_seen   TEXT,
    PRIMARY KEY (wiki_a, page_a, wiki_b, page_b)
);

-- Sequential edges (directed — page A accessed then page B)
-- Supports cross-wiki navigation (from_wiki != to_wiki).
CREATE TABLE sequential_edges (
    from_wiki   TEXT NOT NULL,
    from_page   TEXT NOT NULL,
    to_wiki     TEXT NOT NULL,
    to_page     TEXT NOT NULL,
    raw_weight  REAL DEFAULT 0,
    weight      REAL DEFAULT 0,       -- normalized [0, 1]
    traversal_count INTEGER DEFAULT 0,
    last_seen   TEXT,
    PRIMARY KEY (from_wiki, from_page, to_wiki, to_page)
);

-- Indexes for common query patterns
CREATE INDEX idx_access_events_session ON access_events(session_id, sequence);
CREATE INDEX idx_access_events_page ON access_events(wiki_name, page);

-- Paths (ordered sequences that repeat across sessions — the myelin layer)
CREATE TABLE paths (
    path_hash   TEXT PRIMARY KEY,       -- SHA256 of wiki_name + ordered page list
    wiki_name   TEXT NOT NULL,
    path        TEXT NOT NULL,           -- JSON array of page paths (e.g. ["modules/collector.md","modules/drain.md"])
    length      INTEGER,
    raw_weight  REAL DEFAULT 0,
    weight      REAL DEFAULT 0,         -- normalized [0, 1]
    traversal_count INTEGER DEFAULT 0,
    last_seen   TEXT,
    label       TEXT,                   -- human-readable path label (generated by nightly job, e.g. "capture pipeline")
    task_hints  TEXT                    -- JSON: task contexts where this path appears
);

-- Archived paths (pruned due to low weight — kept for history)
CREATE TABLE paths_archive (
    path_hash   TEXT PRIMARY KEY,
    wiki_name   TEXT NOT NULL,
    path        TEXT NOT NULL,
    peak_weight REAL,
    archived_at TEXT,
    reason      TEXT                     -- "decay" | "source_deleted" | "manual"
);
```

### Weight Computation

**Time decay function:**
```
decay(t) = (1/2)^(days_since_event / half_life)

half_life = 30 days (configurable in config.yaml)

Page accessed today:     decay = 1.0
Page accessed 15d ago:   decay = 0.71
Page accessed 30d ago:   decay = 0.5
Page accessed 90d ago:   decay = 0.125
```

**Node weight — all components normalized to [0, 1]:**
```
raw_access(page) = Σ decay(event.timestamp) for all access_events of this page
access_weight(page) = raw_access(page) / max(raw_access(p) for p in all_pages)
  — normalized by highest-access page. If max = 0 (no events), all access_weight = 0.

structural_weight(page) = inbound_link_count / max(max_inbound_links, 1)
  — denominator uses max(..., 1) to prevent division-by-zero on fresh wikis.
  — betweenness centrality is deferred to v0.2 (expensive to compute, marginal value for <200 pages).

recency_weight(page) = decay(most_recent_access)
  — already [0, 1] since decay() is [0, 1]. No multiplier needed.
  — if page has never been accessed, recency_weight = 0.

composite_weight(page) = 0.3 * structural + 0.5 * access + 0.2 * recency
  — all components are [0, 1], so composite is [0, 1].
  — thresholds (0.7 for lint, 0.05 for prune) are meaningful against this range.
```

**Edge weight — normalized per wiki:**
```
raw_co_access(A, B) = Σ decay(session.timestamp) for sessions where both accessed
co_access_weight(A, B) = raw_co_access(A, B) / max(raw_co_access for all edges)
  — [0, 1]. If max = 0, all co_access_weight = 0.

raw_sequential(A→B) = Σ decay(event.timestamp) for events where B followed A
sequential_weight(A→B) = raw_sequential(A→B) / max(raw_sequential for all edges)
  — [0, 1].
```

**Path weight — normalized per wiki:**
```
raw_path_weight([A, B, C]) = Σ decay(traversal.timestamp) for sessions with this path
path_weight([A, B, C]) = raw_path_weight / max(raw_path_weight for all paths)
  — [0, 1].

Only paths of length 2-6 are tracked.
Only paths traversed 2+ times across different sessions are stored.
```

**Helper: `path_proximity(candidate, recent_pages)`:**
```
path_proximity(candidate, recent_pages) = max(
    co_access_weight(candidate, page) for page in recent_pages
) if recent_pages is non-empty else 0.0
  — "recent_pages" = all pages accessed in the last 3 sessions.
```

**Helper: `task_relevance(page, branch_name)`:**
```
task_relevance(page, branch_name) = jaccard_similarity(
    set(page.tags + page.title_tokens),
    set(branch_name.split(/[-_\/]/))
)
  — Token-level Jaccard similarity between page tags and branch name tokens.
  — e.g. branch "fix/drain-deadlock" → tokens {"fix","drain","deadlock"}
         page tags ["capture","drain"] → overlap {"drain"} → jaccard = 1/4 = 0.25
```

### Path Detection Algorithm

After each session ends, the worker:

1. Reads the session's access sequence from `access_events` (ordered by `sequence`)
2. Extracts all contiguous sub-paths of length 2-6
3. For each sub-path:
   - Compute `path_hash = SHA256(wiki_name + json(ordered_pages))`
   - If exists in `paths` table: increment weight, update `last_seen`
   - If new AND length >= 3: check if the sub-path has occurred in a previous session
     - If yes: create path entry (now has 2+ traversals)
     - If no: skip (one-time sequences are noise)
   - If new AND length == 2: always store (2-node paths are just sequential edges aliased)
4. Update `co_access_edges` for all page pairs in this session
5. Update `sequential_edges` for all consecutive pairs

### How Weights Improve Retrieval

**`agentwiki query "question"`:**
```
candidates = fts5_search(query_text)   # SQLite FTS5 full-text search, returns BM25 rank

for each candidate:
    bm25 = fts5_bm25_rank(candidate)                            # [0, ~25] typical range
    final_score = bm25
                * (1 + 0.5 * composite_weight(candidate))       # favor important pages
                * (1 + 0.3 * path_proximity(candidate, recent_pages))  # favor pages near recent work

    # path_proximity and composite_weight are both [0, 1] so the multipliers are bounded:
    # worst case: bm25 * 1.5 * 1.3 = bm25 * 1.95 (less than 2x boost)

return top-N by final_score
```

**SessionStart context injection:**
```
all_pages = list all pages across active wikis

for each page:
    injection_score = (
        composite_weight(page)                                   # [0, 1] how generally important
      + 0.4 * path_proximity(page, recent_pages)                 # [0, 0.4] how close to recent work
      + 0.3 * task_relevance(page, current_git_branch)           # [0, 0.3] branch name match
      + 2.0 * float(page.pinned)                                 # 0 or 2.0 — pinned always surfaces
      + 0.5 * float(page.status == 'stale')                      # 0 or 0.5 — stale = needs attention
    )
    # Range: [0, 4.2] — pinned+stale pages score ~3.5+, unpinned pages max ~1.7

inject top-N by injection_score, within token budget (configurable, default ~500 tokens)
```

**Token budget enforcement:**
The hook counts tokens using character estimation (1 token ≈ 4 chars). Precise counting adds latency; for a 500-token budget (~2000 chars), character estimation is accurate enough. The hook iterates pages by descending injection_score, accumulating output length, and stops when budget is reached.

**Path pre-loading:**
When a high-weight path starts being traversed (agent accesses page A, and path [A, B, C] has weight > 0.7), pages B and C are suggested or pre-included:
```
After showing page A:
  → "Myelinated path: A → B → C (weight: 0.88)"
  → "Pages B and C are typically read next. Pre-loading summaries."
```

### The Nightly Decay + Prune Job

Runs alongside lint. Pure Python + SQLite — no LLM required.

```
1. Recompute all raw weights from access_events (sum of decayed events per node/edge/path)
2. Normalize: divide each raw_weight by the max in its category → weight column is [0, 1]
3. Write normalized weights to node_weights, co_access_edges, sequential_edges, paths tables

4. Generate path labels: for paths with weight > 0.3 and no label,
   derive label from the page titles in the path (e.g. "collector → drain → spool-and-drain"
   → "capture pipeline"). Uses simple heuristic, not LLM.

5. Prune:
   - Paths with weight < 0.05 AND last_seen > 90 days → move to paths_archive
   - Edges with raw_weight < 0.01 → DELETE (no soft-delete flag needed — they'll be
     recreated if usage resumes; keeping dead edges adds query overhead for no value)

6. Regenerate graph/weights.json snapshot for fast hook reads

7. Behavioral link suggestions (appended to lint report):
   - co_access_weight(A, B) > 0.6 AND no structural link → suggest backlink
   - sequential_weight(A→B) > 0.5 AND no structural link → suggest backlink

8. Compute word_count and inbound_link_count for each page (used by lint rules):
   - word_count: count words in markdown body (exclude frontmatter)
   - inbound_link_count: count `related:` entries across all pages that point to this page
   These are computed fresh each run, not stored — cheap for <500 pages.
   
9. Commit to internal git
```

### Lint Integration

The behavioral graph reveals health problems:

| Signal | Detection | Action |
|--------|-----------|--------|
| High weight + stale | `composite_weight > 0.7 AND status = stale` | Priority lint error |
| High weight + thin | `composite_weight > 0.7 AND word_count < 100` | Enrichment needed |
| Strong behavioral edge, no structural edge | `co_access > 0.6 AND no related: link` | Suggest adding backlink |
| Low weight + orphan | `composite_weight < 0.1 AND inbound_links = 0` | Safe to archive |
| High weight + low structural centrality | `composite_weight > 0.7 AND inbound_links < 2` | Add more entry points |
| Fading path | `path_weight was > 0.5, now < 0.1` | Codebase may have changed, re-examine pages |

---

## 9. Cold Start & Maturation

The behavioral graph starts empty. The system must be useful from Day 0 and get better over time, not be useless until enough data accumulates.

### Day 0: Pre-Ingest (first session, ingest hasn't completed)

The SessionStart hook detects: wiki exists but `index.md` is empty or `pages/` has no files.

Context block output:
```
━━━ AgentWiki: agentaudit-codebase ━━━━━━━━━━━━━━━━━━━━━
Status: BUILDING — initial ingest in progress (check: agentwiki status)
Source: ~/code/agentaudit-cc (47 files queued)

Wiki commands available but no pages yet.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

Minimal — doesn't waste context tokens on an empty wiki.

### Day 0: Post-Ingest (first session after initial ingest)

`weights.json` exists but all behavioral weights are 0 (no access events yet). The scoring formula degrades gracefully:

```
composite_weight = 0.3 * structural + 0.5 * access + 0.2 * recency
                 = 0.3 * structural + 0.5 * 0       + 0.2 * 0
                 = structural_weight only
```

This means: at cold start, only structural importance matters. Pages with many inbound links (like `overview.md`) naturally rank highest. This is exactly right — the overview is the most useful starting point.

Context block shows the full wiki directory, not weight-ranked pages:
```
━━━ AgentWiki: agentaudit-codebase ━━━━━━━━━━━━━━━━━━━━━
24 pages: 1 overview · 7 modules · 3 patterns · 4 invariants · 4 decisions · 3 gotchas · 2 runbooks

Start: agentwiki show overview.md
Browse: agentwiki list --type module
Search: agentwiki query "<question>"
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

**The hook detects cold start** by checking if `access_events` has fewer than 10 rows. If so, it uses the "directory listing" format. Once 10+ access events exist, it switches to the weight-ranked format.

### Days 1-7: Early Usage (behavioral signals emerging)

- Node weights begin diverging: frequently-accessed pages pull ahead
- Co-access edges form: pages read in the same session get linked
- Sequential edges form: "after reading A, agent reads B" patterns appear
- **Paths not yet**: need 2+ traversals of same sequence across different sessions
- Context injection starts showing weighted pages, but still includes overview as anchor

### Days 7-30: Myelination Phase

- Paths emerge: the same reasoning routes recur across sessions
- Strong paths get pre-loaded in context (path weight > 0.5)
- Weak pages fade from context injection
- Behavioral link suggestions appear in lint: "you always read A and B together but they're not cross-linked"
- The system has converged: context injection is personalized to the user's actual patterns

### Day 30+: Steady State

- Decay is actively pruning old patterns
- New learnings from sessions are integrated
- Source changes trigger targeted page updates
- The wiki reflects both the codebase's current state AND the user's navigation patterns
- If the user shifts focus (new feature area), the weights adapt over ~2 weeks

---

## 10. The Context Format Template

The `context-format.md` file in each wiki controls how the SessionStart hook formats output. It's a simple template with conditionals:

```markdown
# context-format.md — controls SessionStart hook output

## Cold Start (< 10 access events)
━━━ AgentWiki: {{wiki_name}} ━━━━━━━━━━━━━━━━━━━━━━━━━━━
{{page_count}} pages: {{type_summary}}

Start: agentwiki show overview.md
Browse: agentwiki list --type module
Search: agentwiki query "<question>"
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

## Normal (>= 10 access events)
━━━ AgentWiki: {{wiki_name}} ━━━━━━━━━━━━━━━━━━━━━━━━━━━
{{#task_hint}}Task hint: {{task_hint}}{{/task_hint}}

{{#top_pages}}
★ {{weight_label}}  {{page_path}}  (weight: {{weight}})
{{/top_pages}}

{{#strong_paths}}
→ PATH  {{path_display}}  (weight: {{weight}})
{{/strong_paths}}

{{#stale_pages}}
⚠ STALE  {{page_path}}  ({{stale_reason}})
{{/stale_pages}}

{{#recent_changes}}
Recent: {{change_summary}}
{{/recent_changes}}

agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

## Building (initial ingest in progress)
━━━ AgentWiki: {{wiki_name}} ━━━━━━━━━━━━━━━━━━━━━━━━━━━
Status: BUILDING — initial ingest in progress (check: agentwiki status)
Source: {{source_path}} ({{queued_files}} files queued)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

Users can edit this to change what gets injected. The template variables are documented in `context-format.md` itself.

Token budget: the `max_context_tokens` config setting caps the output. The hook truncates `top_pages` and `strong_paths` lists to stay within budget. Default: ~500 tokens across all active wikis.

---

## 11. Continuous Maintenance

### Source Change Detection (the continuous update loop)

**Git-based sources (codebases):**
- `config.yaml` stores `last_ingest_commit` per source
- Hourly cron: `git -C <source_path> log <last_commit>..HEAD --name-status`
- Changed files mapped to wiki pages via `source_files` frontmatter
- Changed pages queued as `update-stale` operations in spool
- **Edge case: force-push / rebase in source repo**: if `last_ingest_commit` is not in the current history (`git merge-base --is-ancestor` fails), fall back to file-mtime comparison against `last_reviewed` dates in frontmatter. Log a warning. This ensures the wiki doesn't break when the source repo's history is rewritten.

**Non-git sources (document directories):**
- `config.yaml` stores `last_scan_timestamp` per source
- Hourly cron: `find <source_path> -newer <timestamp_file>`
- New files queued as `ingest-source` operations
- Changed files queued as `update-stale` operations

### Session Learning Extraction

After each Claude Code session:
1. Stop hook spools session info (session_id, transcript_path, cwd)
2. Worker reads session transcript
3. Worker prompt (`ingest-session.md`) asks Claude to:
   - Identify new knowledge discovered during the session
   - Map discoveries to existing wiki pages or propose new ones
   - Focus on: gotchas found, decisions made, patterns identified, invariants verified or violated
4. Worker writes updates, commits to internal git

### The Full Maintenance Loop

```
Hourly:
  source_scan → detect changed files → queue update-stale operations

Per-session:
  Stop hook → spool transcript → worker extracts learnings

Nightly:
  lint (content) → staleness, orphans, coverage, dead links
  lint (behavioral) → weight-based health checks
  decay → apply time decay, prune weak paths
  weights.json → regenerate snapshot for hooks
  git commit → version all changes

On-demand:
  agentwiki ingest → manual source processing
  agentwiki lint → manual health check
  /wiki-refine → agent-assisted schema improvement
```

---

## 12. Configuration Reference

### `~/.agentwiki/config.yaml`

```yaml
# Global settings
version: 1

# Wikis
wikis:
  - name: agentaudit-codebase
    type: codebase
    template: codebase-v1
    sources:
      - path: ~/code/agentaudit-cc
        type: git
        last_ingest_commit: abc123f
      - path: ~/code/agentaudit-cc/docs
        type: directory
        last_scan_timestamp: 2026-04-14T00:00:00

# Worker settings (uses Claude Code headless mode — no separate API key needed)
worker:
  default_model: haiku                 # for routine operations (update-stale, lint)
  synthesis_model: sonnet              # for initial ingest, session learning
  max_pages_per_ingest: 50             # chunking limit for large codebases
  max_concurrent_invocations: 1        # serial by default; increase for faster initial ingest

# Behavioral graph / context injection settings
half_life_days: 30                   # time decay half-life
token_budget: 500                    # max tokens for SessionStart context block
max_pages_in_context: 8              # max pages listed in context block
cold_start_min_pages: 10             # pages needed before weight-ranked mode activates
cold_start_min_events: 10            # access events needed before weight-ranked mode activates

# Worker model settings
model: claude-haiku-4-5-20251001     # background worker model (routine operations)
ingest_model: claude-sonnet-4-6-20250514  # ingest/summarisation model (smarter)

# Cron schedules (launchd/crontab)
cron:
  source_scan: "0 * * * *"            # hourly
  lint_and_decay: "0 3 * * *"         # 3am nightly
  
# Search
search:
  backend: fts5                        # SQLite FTS5 (default, no dependencies)
  # backend: qmd                       # optional: qmd for hybrid BM25/vector search
```

---

## 13. Search Backend

Default: **SQLite FTS5** — ships with Python, zero dependencies. Lives in `access.db` alongside the behavioral graph tables (single database, single WAL).

```sql
-- FTS5 virtual table for full-text search over wiki pages
CREATE VIRTUAL TABLE wiki_search USING fts5(
    wiki_name,
    page_path,
    title,
    content,
    tags,
    type,
    content=''          -- contentless: we store the index, not the text
);
-- Triggers rebuild on page create/update via the worker
```

Index is rebuilt incrementally by the worker after every page create/update. The CLI also triggers a re-index on `agentwiki update` (synchronous — keeps the index current for mid-session queries).

**Query flow:**
1. FTS5 `MATCH` query → candidate pages ranked by BM25 textual relevance
2. JOIN with `node_weights` to get composite_weight for each candidate
3. Compute path_proximity: max edge weight between candidate and pages accessed in last 3 sessions
4. Compute task_relevance: fuzzy match between page tags and current git branch name
5. Final score: `bm25_rank * (1 + 0.5 * composite_weight) * (1 + 0.3 * path_proximity) * (1 + 0.2 * task_relevance)`
6. Return top-N with scores

For larger wikis (hundreds of pages), users can optionally install [qmd](https://github.com/tobi/qmd) for hybrid BM25/vector search with LLM re-ranking. Configured in `config.yaml`.

---

## 14. Cross-Wiki Links

Pages can link across wikis:

```yaml
related:
  - patterns/spool-and-drain.md                          # same wiki
  - wiki://product/features/audit-dashboard.md           # cross-wiki link
```

The `wiki://` prefix targets a different wiki. Cross-wiki links are tracked in the behavioral graph the same way — co-access across wikis strengthens inter-wiki edges.

Context injection can surface pages from any active wiki, ranked by the same behavioral scoring.

---

## 15. Degraded Mode (No Claude Code / Offline)

If Claude Code is not installed, not authenticated, or the machine is offline:

| Feature | Status | Why |
|---------|--------|-----|
| SessionStart context injection | **Works** | Reads pre-computed `weights.json` + markdown files. No LLM. |
| `agentwiki show`, `list`, `search` | **Works** | Reads markdown files + FTS5 index. No LLM. |
| `agentwiki query` | **Works** | FTS5 search + weight-boosted ranking. No LLM involved (query is purely algorithmic). |
| `agentwiki update` (agent writes back) | **Works** | Writes markdown directly. No LLM needed. |
| Access event logging | **Works** | SQLite writes. No LLM. |
| Graph weight computation | **Works** | Pure Python + SQLite. No LLM. |
| Background worker (ingest, lint, update-stale) | **Disabled** | Requires Claude Code headless. Spool files queue up and are processed when available. |
| Cron source scan | **Partially works** | Change detection works (git log / file mtime). Queuing works. Processing waits for worker. |

The wiki is designed to be useful without the worker — it just doesn't get smarter. Once the worker is available again, it processes the backlog.

---

## 16. What We're Not Building (v0.1 Scope)

- **No GUI** — Obsidian works if you want visual browsing. We're CLI-native.
- **No collaboration/sharing** — single-user wiki. Team wikis are future scope.
- **No real-time sync** — wiki updates are eventual (cron + session hooks).
- **No AgentAudit coupling** — standalone product. Integration is future scope.
- **No embedding/vector DB** — FTS5 is sufficient. Optional qmd for power users.
- **No MCP server** — hooks + skills + CLI are the integration surface.

---

## 17. Implementation Phases

**Phase 1 — Foundation (MVP)** ✅ IMPLEMENTED (Loop 1, 2026-04-13)
Core loop: init → ingest → read. Must produce a useful wiki from day 1.
- `~/.agentwiki/` directory structure + internal git ✅
- `config.yaml` parser ✅
- `agentwiki init` for codebase wiki type only ✅
- **Background worker with initial ingest** (Claude Code headless) ✅
  - Worker prompts: `ingest-initial`, `ingest-source`, `ingest-session`, `update-stale`, `lint`, `refine-schema` ✅
  - Spool + file lock (`fcntl.flock`) + dead-letter queue ✅
- CLI: `show`, `list`, `search` (FTS5), `update`, `context`, `status`, `query`, `link`, `log`, `git`, plus all management subcommands ✅
- SessionStart hook (reads files, formats context — cold-start + normal modes) ✅
- Stop hook (spools session info) ✅
- `access.db` schema + access event logging from CLI calls ✅
- FTS5 index population (worker writes pages AND rebuilds FTS5 index) ✅
- All 7 skill files installed to `~/.claude/commands/` ✅
- 52 unit tests, all passing ✅

**Implementation notes (Loop 1):**
- FTS5 table must NOT use `content=''` — contentless tables return NULL for column SELECTs.
  Use regular FTS5 with `UNINDEXED` for wiki_name and page_path.
- Build backend: use `setuptools>=68` with `setuptools.build_meta`; hatchling 1.x in Python 3.11
  environments lacks `prepare_metadata_for_build_editable`.
- `pyenv local 3.11.0` required for editable install (Python 3.13 system is externally-managed).
- Skills are installed inline from `init_cmd.py` (not from a `skills/` directory) to avoid
  packaging distribution complexity.
- The `doctor` command verified the hook script, SQLite, claude binary, and config state.
- `AGENTWIKI_DIR` env var overrides `~/.agentwiki/` — useful for test isolation.

**Phase 2 — Continuous Maintenance** ✅ IMPLEMENTED (Loop 2)
Keep the wiki current as the codebase changes.
- Worker prompts: `update-stale`, `ingest-session`, `ingest-source`
- Cron job setup (launchd/crontab) for hourly source scan
- Source change detection (git-based + file mtime)
- Nightly lint (staleness, orphans, coverage, dead links)
- Internal git commits after worker runs

Implementation notes (Loop 2, 2026-04-14):
- `src/agentwiki/scan.py` — full source change detection module:
  - Two-tier detection: git-based (`git log <last_commit>..HEAD --name-status`) preferred;
    mtime comparison against `last_source_change` frontmatter field as fallback.
  - `ScanResult` collects `stale_pages`, `uncovered_files`, `unchanged_pages`.
  - `mark_page_stale` / `mark_page_current` update frontmatter in-place.
  - `update_last_commit` stores HEAD SHA per-source in config.yaml for incremental scans.
- `src/agentwiki/lint.py` — extended with:
  - `_check_coverage_gaps`: walks source directories, flags files >50 lines with no wiki page.
  - `_check_high_weight_stale`: queries `node_weights` table, flags stale pages with weight ≥ 0.7.
  - `_is_stale_by_mtime_check`: timezone-aware mtime comparison for un-marked stale pages.
  - `format_lint_report`: renders issues as human-readable string for log.md.
  - Dead link check normalizes `pages/` prefix in related field.
  - All issues sorted: error > warning > info.
  - Bug fixed: variable-shadowed `timezone` import in `_is_stale_by_mtime_check`.
- `src/agentwiki/worker.py` — added:
  - `source-scan` operation dispatching to `_op_source_scan`.
  - `_op_source_scan`: calls `scan_wiki_for_changes`, marks stale pages, queues `update-stale`
    spool items (only for pages with known `changed_files`), updates `last_commit` in config.
  - `_op_update_stale`: calls `mark_page_current` after LLM updates page, now passes `{{today}}`.
  - `_op_lint`: uses `format_lint_report` for consistent log output, passes config.
- `src/agentwiki/cli.py` — `ingest` command updated:
  - First run (no pages yet) or `--full` flag: queues `ingest-initial`.
  - Subsequent runs: calls `scan_wiki_for_changes`, queues `update-stale` per stale page,
    updates `last_commit` in config. Prints summary of changes detected.
  - `--file <path>`: queues `ingest-source` for a single file (unchanged behavior).
- Tests: `tests/test_scan.py` (34 tests), `tests/test_lint.py` (25 tests). All 111 tests pass.

**Phase 3 — Behavioral Graph** ✅ IMPLEMENTED (Loop 3)
Make the wiki learn from usage patterns.
- Node weight computation (structural + access + recency, all [0,1])
- Co-access and sequential edge tracking
- Path detection algorithm
- Nightly decay + prune job
- `weights.json` snapshot generation
- Weight-boosted search ranking
- Weight-boosted context injection (replaces cold-start directory listing)

Implementation notes (Loop 3, 2026-04-14):
- `src/agentwiki/graph.py` — fully rewritten:
  - `record_session_graph(wiki_name, session_id, half_life_days)`: updates co-access edges,
    sequential edges, and path entries from a completed session's ordered access events.
    Co-access edges stored in canonical order (min page first). Sub-paths of length 2–6 tracked.
    Task hints accumulated per path for future task-relevance features.
  - `recompute_weights(wiki_name)`: fixed `lstrip("pages/")` bug → `removeprefix("pages/")`.
    Computes raw access weight (sum of decayed events), structural weight (inbound link count /
    max), recency weight (decay of most recent access). All normalized [0, 1].
  - `normalize_edges(wiki_name)`: normalizes raw_weight → weight [0, 1] for co_access_edges,
    sequential_edges, and paths tables independently.
  - `prune_old_paths(wiki_name, weight_threshold=0.05, days_threshold=90)`: moves low-weight
    old paths to paths_archive. Deletes dead edges (raw_weight < 0.01).
  - `generate_path_labels(wiki_name, weight_threshold=0.3)`: derives labels from page file stems
    (e.g. "modules/collector.md → modules/drain.md" → "collector → drain"). Skips already-labeled
    and below-threshold paths.
  - `apply_decay(wiki_name)`: orchestrates full nightly job in order:
    recompute_weights → normalize_edges → prune_old_paths → generate_path_labels → _generate_weights_json.
  - `_generate_weights_json()`: complete implementation — reads pinned/status/tags/title from
    frontmatter, includes co_edges in output for context.py path_proximity computation.
  - `path_proximity(candidate, recent_pages, co_edges)`: max co_access_weight between candidate
    and any recent page, using frozenset edge lookup.
- `src/agentwiki/context.py` — full injection scoring:
  - `_format_normal()` applies complete formula:
    `score = composite + 0.4*path_proximity + 0.3*task_relevance + 2.0*pinned + 0.5*stale`
  - `_task_relevance()`: regex-split branch tokens, Jaccard similarity with page tags + title.
  - `_get_recent_pages()`: approximates recent pages via access_weight ranking from weights.json
    (avoids SQLite read in hot hook path).
  - Page display labels: ★ PIN for pinned, ⚠ STALE for stale, ★ HIGH/MED/LOW by weight.
- `src/agentwiki/worker.py` — `_op_ingest_session` now calls `record_session_graph` after
  LLM session ingest completes (wrapped in try/except — graph update is non-fatal).
- `src/agentwiki/cli.py` — `query` command updated to spec formula:
  `bm25 * (1 + 0.5*composite) * (1 + 0.3*path_proximity)`, fetches top-20 FTS results then
  re-ranks to top-10. Loads co_access_edges for path_proximity computation.
- Tests: `tests/test_graph_full.py` (29 tests). All 140 tests pass.

**Phase 4 — Polish** ✅ IMPLEMENTED (Loop 4)
Multiple wiki types + schema customization.
- Template system (product, customer, team, directory types)
- Schema customization CLI (`schema edit`, `schema add-type`)
- `/wiki-refine` skill (agent-assisted schema improvement)
- Behavioral lint rules (high-weight+stale, missing structural links)
- Template versioning + upgrade
- Cross-wiki links
- `agentwiki doctor` command (installation health check)

Implementation notes (Loop 4, 2026-04-14):
- `src/agentwiki/templates/generic-v1/` — new general-purpose wiki template:
  - Page types: overview, concept, how-to, reference, decision, gotcha (6 types vs codebase's 7)
  - `lint-rules.yaml`: coverage_gaps disabled (only meaningful for code wikis), thin_pages at 50 words
  - Worker prompts: ingest-initial, update-stale, ingest-session (identical workflow, different vocabulary)
  - `TEMPLATE_VERSION` in init_cmd.py maps product/customer/team/directory → generic-v1
  - Page subdirectory creation adapts to template: codebase=modules/patterns/invariants/decisions/
    gotchas/runbooks; generic=concepts/how-to/reference/decisions/gotchas
- `src/agentwiki/lint.py` — added `_check_behavioral_links`:
  - Queries `co_access_edges` for pairs with weight ≥ threshold (default 0.6)
  - Checks if either page has the other in `related:` (normalizes pages/ prefix)
  - Returns info-severity suggestions for missing structural links
  - Enabled in `run_lint()` alongside existing rules
- `src/agentwiki/cli.py` — `doctor` command extended with:
  - `cron_registered`: verifies cron job was set up during init
  - `weights_json`: checks if weights.json is < 25 hours old (flags stale or missing)
  - `spool_dead_letters`: counts files in spool/dead-letter/ (flags non-zero)
- Tests: 3 behavioral link tests added to `test_lint.py`. All 143 tests pass.

---

**Release v0.1.1 — 2026-04-16**

Changes from v0.1.0:
- `cold_start_min_pages` and `cold_start_min_events` promoted from hardcoded constants to
  config fields (both default 10). Edit in `~/.agentwiki/config.yaml` to tune per deployment.
- Worker prompt validation: each operation handler warns at startup if a required `{{var}}`
  placeholder is absent from the prompt file (catches accidental custom-template breakage).
- `worker dead-letters` sub-command: list / inspect / clear failed spool jobs.
- `py.typed` marker added (PEP 561 typed package).
- Windows is explicitly unsupported at import time (`ImportError` with clear message).
- CI extended to Python 3.13; ruff + mypy lint job added; PyPI publish via OIDC.
- Test count: 317 → 354 (37 new tests across context, lint, config, CLI modules).

**Migration from v0.1.0**

No database migration required. The two new config fields are optional — if absent from
`~/.agentwiki/config.yaml`, the defaults (10/10) are applied transparently by `load_config`.
To customise, add to the top level of your config file:

```yaml
cold_start_min_pages: 5    # smaller wiki, activate weight mode sooner
cold_start_min_events: 5
```

---

## Appendix A: Example — AgentAudit-CC Wiki After Initial Ingest

```
~/.agentwiki/wikis/agentaudit-codebase/pages/
├── overview.md                              ← 4-layer architecture
├── modules/
│   ├── collector.md                         ← dumb capture, never raises
│   ├── storage.md                           ← WAL mode, atomic sequences
│   ├── drain.md                             ← spool-and-drain, DLQ, locking
│   ├── projections.md                       ← event-sourced, dependency order
│   ├── transcript.md                        ← byte-offset cursors
│   ├── integrity.md                         ← hash chain, canonical form
│   └── policy.md                            ← YAML rules, match modes
├── patterns/
│   ├── spool-and-drain.md                   ← atomic rename → spool → background drain
│   ├── event-sourced.md                     ← immutable log → rebuildable projections
│   └── forward-compatible-events.md         ← any event_type, no code changes needed
├── invariants/
│   ├── hook-always-exits-0.md               ← audit must never break Claude Code
│   ├── no-truncation.md                     ← payload stored byte-for-byte
│   ├── projections-are-derived.md           ← rebuild --reset = identical state
│   └── atomic-sequence-assignment.md        ← IMMEDIATE transactions
├── decisions/
│   ├── two-timestamps.md                    ← occurrence vs capture time
│   ├── pre-post-pairing-via-tool-use-id.md  ← v0.1 FIFO → v0.2 deterministic
│   ├── hash-chain-excludes-mutable.md       ← timestamps excluded
│   └── sqlite-not-neo4j.md                  ← zero-infra default
├── gotchas/
│   ├── rebuild-double-counting.md           ← force=True corrupts counters
│   ├── jsonl-not-tamper-proof.md            ← secondary mirror only
│   └── pre-compaction-orphans.md            ← PreCompact without PostCompact
└── runbooks/
    ├── rebuild-projections.md               ← when/how to rebuild
    └── neo4j-export.md                      ← optional graph setup
```

---

## Appendix B: File Formats

### Spool File Format

Same naming convention as AgentAudit: `<unix_seconds>-<pid>-<rand16hex>.json`

```json
{
  "operation": "ingest-session",
  "wiki_name": "agentaudit-codebase",
  "timestamp": "2026-04-14T09:23:41Z",
  "payload": {
    "session_id": "abc123",
    "transcript_path": "/Users/me/.claude/sessions/abc123/transcript.jsonl",
    "cwd": "/Users/me/code/agentaudit-cc"
  }
}
```

Other operation types:
```json
{"operation": "update-stale", "wiki_name": "...", "payload": {"page": "modules/drain.md", "changed_files": ["src/agentaudit/drain.py"]}}
{"operation": "ingest-source", "wiki_name": "...", "payload": {"file": "/path/to/new-doc.md"}}
{"operation": "context-inject-log", "wiki_name": "...", "payload": {"pages_injected": ["overview.md", "modules/collector.md"], "task_hint": "fix/drain-deadlock"}}
```

### `weights.json` Schema

Pre-computed by the nightly decay job. Read by the SessionStart hook for fast context injection.

```json
{
  "generated_at": "2026-04-14T03:00:00Z",
  "wikis": {
    "agentaudit-codebase": {
      "page_count": 24,
      "access_event_count": 147,
      "nodes": {
        "overview.md": {"composite": 0.72, "structural": 0.90, "access": 0.61, "recency": 0.55, "pinned": false},
        "modules/collector.md": {"composite": 0.89, "structural": 0.70, "access": 0.95, "recency": 0.92, "pinned": false},
        "invariants/hook-always-exits-0.md": {"composite": 0.94, "structural": 0.60, "access": 1.0, "recency": 0.98, "pinned": true}
      },
      "paths": [
        {"pages": ["modules/collector.md", "modules/drain.md", "patterns/spool-and-drain.md"], "weight": 0.88, "label": "capture pipeline"},
        {"pages": ["overview.md", "modules/projections.md", "gotchas/rebuild-double-counting.md"], "weight": 0.71, "label": "projection debugging"}
      ],
      "stale_pages": [
        {"page": "patterns/spool-and-drain.md", "reason": "drain.py changed 1d ago"}
      ],
      "recent_changes": [
        {"page": "gotchas/async-trap.md", "action": "created", "when": "2d ago"}
      ]
    }
  }
}
```

The hook reads this single file, applies task_hint boosting, and formats the context block. No other file reads needed for the weight-ranked portion.

### `log.md` Format

Append-only, one entry per operation. Parseable with grep:

```markdown
## [2026-04-14 09:23] ingest-initial | agentaudit-codebase
Created 24 pages: 1 overview, 7 modules, 3 patterns, 4 invariants, 4 decisions, 3 gotchas, 2 runbooks.
Source: ~/code/agentaudit-cc (47 files processed)

## [2026-04-14 14:15] ingest-session | agentaudit-codebase | session abc123
Updated: modules/projections.md (added cursor-clamp safety note)
Created: gotchas/cursor-double-counting.md
Task hint: fix/rebuild-issue

## [2026-04-15 03:00] lint | agentaudit-codebase
Stale: patterns/spool-and-drain.md (drain.py changed)
Orphan: runbooks/neo4j-export.md (no inbound links)
Coverage gap: src/agentaudit/context.py (no wiki page)
Behavioral: modules/collector.md ↔ modules/drain.md (co-access 0.91, no structural link)

## [2026-04-15 03:01] decay | graph
Nodes recomputed: 24. Paths pruned: 0. Edges softened: 3.
```

Each entry starts with `## [<date> <time>] <operation> | <wiki>` — consistent prefix for `grep` and `tail` parsing.

### `index.md` Format

One line per page, grouped by type:

```markdown
# Index — agentaudit-codebase

## Overview
- [overview.md](pages/overview.md) — 4-layer event-sourced audit system for Claude Code

## Modules
- [collector.md](pages/modules/collector.md) — Dumb capture: reads stdin, writes verbatim to SQLite + JSONL
- [storage.md](pages/modules/storage.md) — SQLite storage: WAL mode, atomic sequences, schema migration
- [drain.md](pages/modules/drain.md) — Spool-and-drain: atomic rename, background processing, DLQ
...

## Patterns
- [spool-and-drain.md](pages/patterns/spool-and-drain.md) — Atomic rename to spool, background drain, dead-letter queue
- [event-sourced.md](pages/patterns/event-sourced.md) — Immutable events log, rebuildable projections
...
```

Worker updates `index.md` after every page create/update/delete. The hook reads this for the cold-start context format.

---

## Appendix C: Multi-Wiki Context Injection

When multiple wikis are active, the token budget (default: ~500 tokens) is split proportionally by composite weight density:

```
Wiki A: 15 pages, average composite_weight 0.6 → density 9.0
Wiki B: 30 pages, average composite_weight 0.3 → density 9.0
→ even split: ~250 tokens each
```

If one wiki has much higher-weight pages (the user actively uses it), it gets more tokens:

```
Wiki A: 15 pages, average composite_weight 0.8 → density 12.0
Wiki B: 30 pages, average composite_weight 0.1 → density 3.0
→ Wiki A gets ~400 tokens, Wiki B gets ~100 tokens (just header + 1-2 top pages)
```

Each wiki gets its own section in the context block:
```
━━━ AgentWiki: agentaudit-codebase ━━━━━━━━━━━━━━━━━━━━━
★ HIGH invariants/hook-always-exits-0.md (0.94)
...
━━━ AgentWiki: myapp-product ━━━━━━━━━━━━━━━━━━━━━━━━━━━
★ HIGH features/checkout-v2.md (0.81)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

Wikis with zero access history (freshly created) get a minimum of 50 tokens for their header.
