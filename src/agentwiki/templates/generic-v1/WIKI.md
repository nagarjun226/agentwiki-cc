# {{wiki_name}} Wiki — Schema

Template: generic-v1 | Created: {{created_at}}

## Purpose

This wiki captures knowledge about {{wiki_name}} using a general-purpose page structure.

## Page Types

| Type       | When to use                                          |
|------------|------------------------------------------------------|
| overview   | Top-level map of the domain (one per wiki)           |
| concept    | An important idea, term, or model                    |
| how-to     | A step-by-step guide for a repeatable task           |
| reference  | Facts, configurations, or data that agents look up   |
| decision   | An important choice and its rationale                |
| gotcha     | A non-obvious failure mode or misconception          |

## Frontmatter Requirements

Every page must have:

```yaml
---
type: overview | concept | how-to | reference | decision | gotcha
title: "Human-readable title"
status: current | stale | draft
source_files: []        # optional: paths to source documents
last_reviewed: YYYY-MM-DD
last_source_change: ""  # ISO timestamp
related: []             # relative paths to related pages
tags: []                # keywords for search and task-relevance
pinned: false           # true = always surface in context
---
```

## Writing Conventions

- Pages are terse but complete — a reader should understand without follow-up.
- Use `related:` to cross-reference pages liberally. These become behavioral graph edges.
- `tags:` should match the vocabulary users or agents actually use when asking questions.
- The overview is the root — all pages should be reachable from it within 2 hops.

## Agent Instructions

When maintaining this wiki:
1. Update `status: stale` pages when their content is outdated.
2. Create new pages for concepts, decisions, or gotchas that come up repeatedly.
3. Keep each page focused — prefer multiple short pages over one long page.
4. Use `related:` to link to pages that will be read together.
