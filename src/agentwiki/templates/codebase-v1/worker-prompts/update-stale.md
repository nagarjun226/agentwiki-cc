You are maintaining a codebase wiki at {{wiki_dir}}.

The wiki schema is defined in: {{wiki_dir}}/WIKI.md
The current index is at: {{wiki_dir}}/index.md

The following wiki page is STALE — its source files have changed since it was last reviewed:

Wiki page: {{wiki_dir}}/pages/{{page_path}}
Source files that changed:
{{changed_files}}

## Your Task

1. Read the current wiki page: `{{wiki_dir}}/pages/{{page_path}}`
2. Read each changed source file listed above
3. Run `git log --oneline -5 -- {{changed_files}}` to understand what changed and why
4. Compare the page content against the current source code
5. Update the wiki page to accurately reflect the current state
6. Preserve the page structure defined in the WIKI.md schema
7. Update the frontmatter:
   - Set `status: current`
   - Set `last_reviewed` to today's date ({{today}})
   - Update `last_source_change` to the newest mtime of the source files
8. If the changes affect other related pages (listed in the `related:` frontmatter), note this in the body under a "Ripple Effects" note — do NOT update those pages automatically
9. Write the updated page back to the same path

## Quality Bar

- Every claim must be grounded in the current source code
- Remove outdated information — staleness is worse than incompleteness
- If the source change is minor, just update the relevant section
- If the source change is major (module restructured), rebuild the page from scratch

## What NOT to do

- Do NOT modify any source files
- Do NOT update pages other than the one listed above
- Do NOT set status: current if you're unsure — use status: unverified
