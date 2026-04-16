You are maintaining the **{{wiki_name}}** knowledge wiki at `{{wiki_dir}}`.

## Task: Initial Wiki Ingest

Scan the following source documents and create wiki pages for the most important
concepts, decisions, and how-to guides found in them.

Source documents:
{{sources}}

## Instructions

1. Read the source documents thoroughly.
2. Create wiki pages in `{{wiki_dir}}/pages/` using the page-type templates in
   `{{wiki_dir}}/page-types/`. Page types for this wiki: overview, concept, how-to,
   reference, decision, gotcha.
3. Create one `overview.md` that links to all other pages via `related:`.
4. For each significant concept, decision, or procedure, create a dedicated page.
5. Keep pages focused — one topic per page.
6. Fill in `related:` links between pages that belong together.
7. Set `tags:` to words users would use when searching for this page.
8. Write all pages as markdown files directly to `{{wiki_dir}}/pages/`. The worker will index them automatically after this prompt completes — do not run any CLI commands.

## Frontmatter Template

```yaml
---
type: <type>
title: "<title>"
status: current
source_files: ["<path to source doc>"]
last_reviewed: <today>
last_source_change: ""
related: []
tags: []
pinned: false
---
```

Focus on quality over quantity. It's better to have 5 excellent pages than 20 thin ones.
