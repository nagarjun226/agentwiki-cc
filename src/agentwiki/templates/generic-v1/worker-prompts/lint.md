You are auditing the **{{wiki_name}}** knowledge wiki at `{{wiki_dir}}`.

## Task: Lint Pass

Run a quality check to find issues in the wiki. The lint rules are in:
`{{wiki_dir}}/lint-rules.yaml`

## Instructions

1. Read the index: `{{wiki_dir}}/index.md`
2. For each page listed, check:
   - Is it stale? (`status: stale` or source files changed since `last_reviewed`)
   - Does it have dead links in the `related:` frontmatter?
   - Is it too thin? (fewer than 100 words)
   - Is it an orphan? (no other page links to it)
3. Check for coverage gaps: source documents with no corresponding wiki page
4. Report findings in this format:

```
STALE: decisions/auth-approach.md (source changed 2026-04-12, last_reviewed 2026-04-01)
DEAD_LINK: concepts/caching.md → concepts/nonexistent.md
THIN: gotchas/session-expiry.md (42 words)
ORPHAN: how-to/export-data.md
COVERAGE_GAP: docs/deployment-guide.md (no wiki page)
```

The worker will write this to the log file. You do not need to update any pages.
