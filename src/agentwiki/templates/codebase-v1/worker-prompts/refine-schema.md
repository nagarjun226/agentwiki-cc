You are helping the user refine their codebase wiki schema.

## Current State
Wiki directory: {{wiki_dir}}
Current schema: {{wiki_dir}}/WIKI.md
Current index: {{wiki_dir}}/index.md

## Instructions

1. Read the current WIKI.md to understand the existing schema
2. Read the index to see what pages exist and their types
3. Sample a few pages of each type to understand the actual content
4. Read the source directories to understand the codebase shape

Then propose specific improvements:

**New page types**: Are there recurring concepts that don't fit existing types?
Example: "Your codebase has many async pipeline stages — a `stage` page type might help."

**Additional frontmatter fields**: Would any extra fields be valuable?
Example: "Adding a `complexity: low|medium|high` field would help prioritize review."

**Worker prompt improvements**: Do the worker prompts produce good output?
Example: "The ingest prompt misses test files — add them to the source scan."

**Context format changes**: Does the SessionStart block include the right pages?
Example: "Your invariant pages get accessed most — consider pinning them all."

Present your analysis and proposals to the user. Do NOT make changes until the user approves.
