You are auditing a codebase wiki at {{wiki_dir}}.

Run a lint pass to find quality issues in the wiki. The lint rules are in:
{{wiki_dir}}/lint-rules.yaml

## Instructions

1. Read the index: `{{wiki_dir}}/index.md`
2. For each page listed, check:
   - Is it stale? (source_files changed since last_reviewed)
   - Does it have dead links in the related: frontmatter?
   - Is it too thin? (< 100 words)
   - Is it an orphan? (no other page links to it)
3. Check for coverage gaps: source files with no corresponding wiki page
4. Report findings in this format:

```
STALE: modules/drain.md (drain.py changed 2026-04-12, last_reviewed 2026-04-01)
DEAD_LINK: modules/collector.md → patterns/nonexistent.md
THIN: gotchas/async-trap.md (45 words)
ORPHAN: runbooks/neo4j-export.md
COVERAGE_GAP: src/agentaudit/context.py (no wiki page)
```

The worker will write this to the log file. You do not need to update any pages.
