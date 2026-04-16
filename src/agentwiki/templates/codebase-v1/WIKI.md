# Codebase Wiki Schema — codebase-v1

This file defines the conventions, page types, and maintenance rules for this wiki.
The background worker reads this file at runtime. Edit it to change behavior.

## Purpose

Capture persistent architectural knowledge about this codebase:
- What the system does and how it's structured
- Where to find things and how modules connect
- Why decisions were made (not just what they are)
- Traps and footguns the agent has encountered
- How to perform operational tasks

## Page Types

| Type | Purpose | Singleton? | Required Sections |
|------|---------|------------|-------------------|
| `overview` | System-level architecture and entry points | Yes | What This Does, Architecture, Entry Points, Key Concepts |
| `module` | One per major module or subsystem | No | Responsibility, Public Interface, Invariants, Dependencies |
| `pattern` | Recurring design approaches | No | Problem, The Pattern, When to Use, Implementations |
| `invariant` | Things that MUST always be true | No | The Invariant, Why It Matters, How It's Enforced |
| `decision` | Why something is the way it is | No | Decision, Context, Alternatives, Consequences |
| `gotcha` | Footguns and non-obvious behaviors | No | The Trap, How You Encounter It, How to Avoid |
| `runbook` | How to perform operational tasks | No | Task, Prerequisites, Steps, Failure Modes |

## Frontmatter Requirements

Every page must have:
- `type`: one of the types above
- `title`: short descriptive name
- `status`: `current` | `stale` | `unverified` | `archived`

Every page should have (when applicable):
- `source_files`: list of source files this page is derived from
- `last_reviewed`: ISO date the worker last verified this page vs source
- `related`: list of related page paths (drives behavioral graph edges)
- `tags`: searchable keywords

## Writing Conventions

1. **Agent voice, not human voice**: Write as if you're briefing the next session's agent.
   "This module never raises — it logs and swallows all errors" not "Users of this module..."

2. **Specificity over generality**: Name the actual files, functions, and line numbers.
   "The spool drain is in `drain.py:DrainWorker.run()` at line ~85" not "The drain process runs..."

3. **Link liberally**: Every page should link to at least 2 related pages.
   Related pages drive the behavioral graph — more links = better context injection.

4. **Status discipline**: Set `status: stale` when you know a page is outdated.
   Don't leave stale pages as `current` — the lint job will catch this, but you can be proactive.

5. **Keep gotchas grounded**: Every gotcha needs a concrete "How You Encounter It" section.
   Vague warnings don't help. "Call reset() before rebuild() or you double-count" helps.

## Maintenance Rules

- Worker runs `update-stale` when source_files change since last_reviewed
- Worker runs `ingest-session` after each Claude Code session stop
- Nightly lint checks: staleness, dead links, orphans, thin pages, coverage gaps
- Pages with composite_weight > 0.7 that are stale get error severity (not warning)
- Structural links (related:) suggested when co-access weight > 0.6

## Context Injection Policy

Pages injected at SessionStart are selected by:
1. Pinned pages (always included)
2. Highest composite_weight pages (behavioral graph ranking)
3. Task-hint boosted pages (tags/title match git branch name)
4. Stale pages with high weight (flagged for agent awareness)

Token budget: 500 tokens split proportionally across active wikis.
