# AgentWiki-CC Skills

Skill files for Claude Code are generated dynamically when you run `agentwiki init` or `agentwiki hooks install`.

They are written to `~/.claude/commands/` (Claude Code's skill directory), not stored here.

## Skills Installed

| Skill | Usage |
|-------|-------|
| `/wiki-query` | Search the wiki and get a synthesized answer |
| `/wiki-show` | Display a specific wiki page |
| `/wiki-list` | List pages, optionally filtered by type |
| `/wiki-search` | Full-text search across pages |
| `/wiki-update` | Write or update a wiki page |
| `/wiki-refine` | Review and improve the wiki schema |
| `/wiki-design` | Design a custom wiki type from scratch |

## Why Here?

Skill content is defined in `src/agentwiki/init_cmd.py` (the `_skill_*` functions) so it ships with the Python package and doesn't require a separate file copy step during `pip install`.

To reinstall skills manually:

```bash
agentwiki hooks install
```
