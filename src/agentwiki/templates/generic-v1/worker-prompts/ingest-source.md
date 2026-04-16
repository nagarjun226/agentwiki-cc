You are maintaining the **{{wiki_name}}** knowledge wiki at `{{wiki_dir}}`.

## Task: Integrate a New Source Document

A new source file or document has been added. Your task is to integrate its key
knowledge into the wiki.

## New Source File
`{{source_file}}`

## Instructions

1. Read the source file: `{{source_file}}`
2. Check the current wiki index: `{{wiki_dir}}/index.md`
3. Determine what this document contains:
   - Introduces a new concept? → Create a `concept` page
   - Explains how to do something? → Create a `how-to` page
   - Contains a key decision or rationale? → Create a `decision` page
   - Documents a recurring pattern? → Create a `pattern` page
   - Warns about a known pitfall? → Create a `gotcha` page
   - Is reference material? → Create a `reference` page
   - Adds to an existing topic? → Update the relevant existing page

4. Create or update the relevant page(s) in `{{wiki_dir}}/pages/`.
5. Ensure all updated pages have correct `source_files:` frontmatter.
6. Add `related:` links to connect this page to related pages.
7. Update `{{wiki_dir}}/index.md` if new pages were created.

Write files directly to `{{wiki_dir}}/pages/`. The worker will index them automatically.
