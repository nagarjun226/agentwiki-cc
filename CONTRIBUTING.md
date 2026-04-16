# Contributing to AgentWiki-CC

Thank you for your interest in contributing! This document covers how to set up a development environment, run tests, and submit changes.

## Development Setup

**Requirements**: Python 3.11+ (pyenv recommended), Git

```bash
# Clone the repo
git clone https://github.com/nativeagents/agentwiki-cc
cd agentwiki-cc

# Install in editable mode with dev dependencies
pip install -e ".[dev]"

# Verify
pytest
```

If you use pyenv:

```bash
pyenv install 3.11.0
pyenv local 3.11.0
pip install -e ".[dev]"
```

## Running Tests

```bash
# All tests
pytest

# With coverage report
pytest --cov=agentwiki --cov-report=term-missing

# Single test file
pytest tests/test_graph_full.py -v

# Single test
pytest tests/test_lint.py::test_behavioral_link_suggestion -v
```

Tests use `AGENTWIKI_DIR` env var for isolation — no tests write to `~/.agentwiki/`. Each test that touches storage uses a `tmp_path` fixture and monkeypatches `AGENTWIKI_DIR`.

## Project Structure

```
src/agentwiki/
├── cli.py           # Click CLI entry point + all commands
├── config.py        # Config loading/saving (YAML)
├── context.py       # Session-start context injection scoring
├── frontmatter.py   # YAML frontmatter parse/render
├── graph.py         # Behavioral graph (co-access, sequential, paths)
├── index.py         # FTS5 search index management
├── init_cmd.py      # `agentwiki init` wizard
├── lint.py          # Page quality rules (7 rules + behavioral links)
├── scan.py          # Git + mtime source change detection
├── spool.py         # Job queue (atomic rename pattern)
├── storage.py       # SQLite schema + migrations
├── worker.py        # Background worker (drains spool jobs)
└── templates/
    ├── codebase-v1/ # Software project template
    └── generic-v1/  # General purpose template
```

## Code Conventions

- Python 3.11+ features are fine (e.g., `str.removeprefix`)
- No type annotations required, but add them if you're touching a file anyway
- SQLite connections use `get_db(path)` from `storage.py` — never open SQLite directly
- Use `AGENTWIKI_DIR` env var in tests; never hardcode `~/.agentwiki/`
- The spool uses atomic file renames — never write job files in-place in `pending/`
- Worker prompts live in `templates/<name>/worker-prompts/` — prefer editing those over hardcoding strings in `worker.py`

## Adding a New CLI Command

All commands live in `src/agentwiki/cli.py`. The entry point is the `main` Click group.

**Simple command** (no background work):

```python
@main.command()
@click.argument("page_path")
@click.option("--wiki", default=None, help="Wiki name (default: first configured)")
def my_command(page_path: str, wiki: str | None) -> None:
    """One-line description shown in --help."""
    config = load_config()
    wiki_name = wiki or _default_wiki(config)
    if not wiki_name:
        click.echo("No wiki configured. Run: agentwiki init", err=True)
        sys.exit(1)
    # ... implementation
```

**Command that queues a background job**:

```python
# In cli.py — _kick_worker_bg() is defined in cli.py and available in scope
from .spool import write_spool
write_spool("my-operation", wiki_name, {"key": "value"})
_kick_worker_bg()
```

Then add the dispatch branch in `worker.py:_process_item()`:

```python
elif operation == "my-operation":
    _op_my_operation(config, wiki_name, payload)
```

Add the handler function (all handlers share this exact signature):

```python
def _op_my_operation(config: Config, wiki_name: str, payload: dict) -> None:
    """Brief description — shown in logs."""
    # payload contains whatever dict you passed to write_spool
    key = payload.get("key", "")
    # ... do work ...
    log_event(wiki_name, "my-operation", "Summary of what happened.")
    _git_commit(f"[{wiki_name}] my-operation: {key}")
```

And register the operation name in the `OPERATIONS` set at the top of `worker.py`:

```python
OPERATIONS = {"ingest-initial", ..., "my-operation"}
```

**Test isolation pattern** — every test touching the CLI must use the `wiki_env` fixture from `tests/test_cli.py`:

```python
def wiki_env(tmp_path, monkeypatch):
    import agentwiki.config as cfg
    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")
    # ... wrap load_config/save_config to use tmp_path
```

Do NOT rely on `AGENTWIKI_DIR` env var — it's a module-level constant evaluated at import time.

## Adding a New Lint Rule

1. Add a function `_check_<rule_name>(wiki_name, pages, pages_dir, rules)` in `lint.py`
2. Call it from `lint_wiki()` with appropriate rule config
3. Add a test in `tests/test_lint.py` following the existing pattern

## Adding a New Template

1. Create `src/agentwiki/templates/<name>/`
2. Add `WIKI.md`, `lint-rules.yaml`, `context-format.md`
3. Add `page-types/<type>.md` for each page type
4. Add `worker-prompts/ingest-initial.md`, `update-stale.md`, `ingest-session.md`
5. Update `init_cmd.py` to include the template in the init wizard

## Submitting Changes

1. Fork the repository
2. Create a branch: `git checkout -b feature/my-feature`
3. Make your changes and add tests
4. Run `pytest` — all tests must pass
5. Push and open a pull request

### PR Checklist

- [ ] Tests pass (`pytest`)
- [ ] New functionality has test coverage
- [ ] No new SQLite direct opens (use `get_db`)
- [ ] No hardcoded `~/.agentwiki/` paths in tests
- [ ] SPEC.md updated if adding/changing a feature

## Reporting Bugs

Open an issue with:
- Python version (`python --version`)
- AgentWiki version (`pip show agentwiki-cc`)
- Steps to reproduce
- Expected vs. actual behavior
- Contents of `~/.agentwiki/` if relevant (minus any wiki pages with sensitive content)

## License

By contributing, you agree your contributions will be licensed under the MIT License.
