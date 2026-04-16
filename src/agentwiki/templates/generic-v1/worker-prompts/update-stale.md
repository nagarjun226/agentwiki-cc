You are maintaining the **{{wiki_name}}** knowledge wiki at `{{wiki_dir}}`.

## Task: Update Stale Wiki Page

The following wiki page is marked `status: stale` because its source material changed:

Page: `{{page_path}}`
Changed source files:
{{changed_files}}

Today: {{today}}

## Instructions

1. Read the current content of `{{wiki_dir}}/pages/{{page_path}}`.
2. Read the changed source files to understand what changed.
3. Update the wiki page to reflect the current state of the source material.
4. Update the frontmatter:
   - `status: current`
   - `last_reviewed: {{today}}`
   - `last_source_change: <ISO timestamp of latest source file change>`
5. Preserve the existing structure and `related:` links unless they're now wrong.
6. Write the updated content back to `{{wiki_dir}}/pages/{{page_path}}`. The worker will re-index it automatically — do not run any CLI commands.

Be accurate. Only add information you found in the source material.
