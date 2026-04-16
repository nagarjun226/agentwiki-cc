You are maintaining the **{{wiki_name}}** knowledge wiki at `{{wiki_dir}}`.

## Task: Extract Learnings from Session Transcript

Session ID: {{session_id}}
Transcript: {{transcript_path}}

## Instructions

Review the session transcript and extract any knowledge that should be added or updated
in the wiki. Focus on:

1. **New concepts or definitions** encountered or clarified
2. **Decisions made** and their rationale
3. **Gotchas discovered** — non-obvious failures or misconceptions
4. **How-to procedures** that were followed and could be repeated
5. **References** — specific values, configs, or data looked up

For each piece of knowledge:
- Check if an existing page covers it. If yes, update that page (set `status: stale → current`
  after updating, set `last_reviewed: today`).
- If no page exists for it, create a new page using the appropriate page-type template.

Write all pages as markdown files directly to `{{wiki_dir}}/pages/`. The worker will index them automatically — do not run any CLI commands.

Only capture knowledge that's genuinely useful to an agent working in this domain in a future
session. Skip conversational filler and debugging dead-ends.
