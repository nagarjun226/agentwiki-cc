You are maintaining a codebase wiki at {{wiki_dir}}.

A new source file has been added to the codebase. Your task is to integrate it into the wiki.

## Wiki Schema
Read and follow: {{wiki_dir}}/WIKI.md

## New Source File
{{source_file}}

## Instructions

1. Read the source file: `{{source_file}}`
2. Check the current wiki index: `{{wiki_dir}}/index.md`
3. Determine what this file is:
   - Part of an existing module? → Update the existing module page
   - A new module? → Create a new module page
   - Contains a new pattern? → Create a pattern page
   - Implements a known pattern? → Link it from the existing pattern page
   - Contains important invariants? → Create/update invariant pages

4. Update or create the relevant pages.
5. Ensure all updated pages have correct source_files frontmatter.
6. Update {{wiki_dir}}/index.md if new pages were created.
