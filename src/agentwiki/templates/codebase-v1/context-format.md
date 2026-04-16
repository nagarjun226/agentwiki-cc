# Context Format — codebase-v1

This file controls how the SessionStart context block is formatted.
The `agentwiki context` CLI reads this to format the output it injects into Claude Code.

## Format

```
━━━ AgentWiki: {wiki_name} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Task hint: {task_hint}

★ HIGH   {page_path:<50} (weight: {weight:.2f})
→ PATH   {path_label:<50} (weight: {weight:.2f}, pre-loaded)

⚠ STALE  {page_path:<50} ({stale_reason})

Recent: {page} {action} ({when})

agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

## Weight Thresholds for Display Labels

- weight >= 0.7: `★ HIGH`
- weight >= 0.4: `  MED `
- weight < 0.4:  `  LOW `

## Cold-Start Format (< 10 pages or < 10 access events)

```
━━━ AgentWiki: {wiki_name} (cold-start) ━━━━━━━━━━━━━━━━━━
  {page_count} pages indexed. Access pattern learning starts after a few sessions.
  [overview] overview.md
  [module] modules/collector.md · modules/drain.md · modules/storage.md
  [pattern] patterns/spool-and-drain.md · patterns/event-sourced.md
agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

## Building Format (0 pages — ingest in progress)

```
━━━ AgentWiki: {wiki_name} (building) ━━━━━━━━━━━━━━━━━━━━
  Initial ingest in progress. Wiki pages will appear after worker completes.
  Use: agentwiki status
agentwiki show <page> · agentwiki query "<q>" · agentwiki list
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

## Token Budget

Target: 500 tokens (≈ 2000 characters). The CLI enforces this.
Multiple wikis split the budget proportionally by page count.
