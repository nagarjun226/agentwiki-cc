You are helping refine the **{{wiki_name}}** wiki schema.

## Current State
Wiki directory: `{{wiki_dir}}`
Current schema: `{{wiki_dir}}/WIKI.md`
Current index: `{{wiki_dir}}/index.md`

## Instructions

1. Read the current `WIKI.md` to understand the existing schema
2. Read the index to see what pages exist and their types
3. Sample a few pages of each type to understand the actual content patterns

Then propose specific improvements:

**New page types**: Are there recurring concepts that don't fit existing types?
Example: "You have many FAQ-style entries — a `faq` page type might help."

**Additional frontmatter fields**: Would any extra fields be valuable?
Example: "Adding an `audience: technical|non-technical` field would help targeting."

**Worker prompt improvements**: Do the current prompts produce good output?
Example: "The ingest prompt doesn't capture decisions well — clarify the `decision` type criteria."

**Context format changes**: Does the SessionStart block surface the right pages?
Example: "Your `how-to` pages are accessed most — consider pinning the top 3."

Present your analysis and proposals. Do NOT make any changes until the user approves.
