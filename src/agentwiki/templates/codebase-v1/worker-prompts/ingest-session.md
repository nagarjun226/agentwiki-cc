You are maintaining a codebase wiki at {{wiki_dir}}.

A coding session has just ended. Your task is to extract learnings from the session
and update or create wiki pages to capture them.

## Wiki Schema
Read and follow: {{wiki_dir}}/WIKI.md

## Session Info
- Session ID: {{session_id}}
- Working directory: {{cwd}}

## Instructions

1. Check if there's a session transcript available at the standard Claude Code session path.
   If not available, skip transcript analysis and move to step 2.

2. If transcript is available, look for:
   - New information about how the codebase works
   - Bugs or gotchas discovered during the session
   - Architectural patterns observed or clarified
   - Decisions made and their rationale
   - Invariants violated or confirmed
   - Files that were heavily read/modified (suggests a module page is needed)

3. For each learning worth capturing:
   - Check the index at `{{wiki_dir}}/index.md` — does a relevant page already exist?
   - If yes: update the existing page with the new information
   - If no: create a new page in the appropriate type directory

4. After updating/creating pages, update `{{wiki_dir}}/index.md` if new pages were added.

5. Log a summary of what was learned (this will be appended to `{{wiki_dir}}/log.md`
   by the worker after you complete — you don't need to write it yourself).

## What Warrants a New Page

Create a new page when:
- A gotcha was discovered that isn't documented
- A pattern was used that isn't documented
- A module's behavior was clarified in a way not in the current page
- A significant decision was made during the session

Do NOT create a page for:
- Routine edits (added a field, fixed a typo)
- Things already well-documented
- Session-specific context that won't apply to future sessions

## Quality Bar

Same as initial ingest: concrete, specific, linked. Write for the next agent.
