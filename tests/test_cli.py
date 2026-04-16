"""CLI tests using Click's CliRunner.

These tests exercise the key command paths without relying on a real ~/.agentwiki
directory. All tests use AGENTWIKI_DIR set to a tmp_path fixture.
"""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentwiki.cli import main

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def wiki_env(tmp_path, monkeypatch):
    """Redirect AGENTWIKI_DIR to a temp directory by patching module attributes.

    The env var alone won't work because AGENTWIKI_DIR and CONFIG_PATH are
    module-level constants evaluated at import time. We patch them directly.
    """
    import agentwiki.config as cfg

    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")

    # load_config and save_config have CONFIG_PATH as a default arg (bound at
    # definition time), so we wrap them to always pass the temp path.
    original_load_config = cfg.load_config
    original_save_config = cfg.save_config

    def patched_load_config(path=None):
        return original_load_config(path or tmp_path / "config.yaml")

    def patched_save_config(config, path=None):
        return original_save_config(config, path or tmp_path / "config.yaml")

    import agentwiki.cli as cli_mod

    monkeypatch.setattr(cli_mod, "load_config", patched_load_config)
    monkeypatch.setattr(cli_mod, "save_config", patched_save_config)
    monkeypatch.setattr(cfg, "load_config", patched_load_config)
    monkeypatch.setattr(cfg, "save_config", patched_save_config)

    # Also patch the storage get_db to use a per-test DB
    import agentwiki.storage as storage_mod

    original_get_db = storage_mod.get_db
    db_path = tmp_path / "access.db"

    def patched_get_db(path=None):
        return original_get_db(path or db_path)

    monkeypatch.setattr(storage_mod, "get_db", patched_get_db)
    monkeypatch.setattr(cli_mod, "get_db", patched_get_db)

    return tmp_path


@pytest.fixture
def configured_wiki(wiki_env, runner):
    """Create a wiki named 'test-wiki' in wiki_env and return its dir."""
    wiki_dir = wiki_env / "wikis" / "test-wiki"
    wiki_dir.mkdir(parents=True)
    (wiki_dir / "pages").mkdir()

    # Write a minimal config.yaml
    config_yaml = textwrap.dedent("""\
        version: '0.1'
        wikis:
          - name: test-wiki
            wiki_type: codebase
            template_version: codebase-v1
            enabled: true
            sources: []
        half_life_days: 30
        token_budget: 500
    """)
    (wiki_env / "config.yaml").write_text(config_yaml)
    return wiki_dir


def _write_page(wiki_dir: Path, rel_path: str, content: str) -> Path:
    """Helper: write a page file under wiki_dir/pages/."""
    page_file = wiki_dir / "pages" / rel_path
    page_file.parent.mkdir(parents=True, exist_ok=True)
    page_file.write_text(content)
    return page_file


SAMPLE_PAGE = textwrap.dedent("""\
    ---
    type: module
    title: Sample Module
    status: current
    tags: [sample]
    pinned: false
    ---

    Body content here.
""")


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------


class TestVersion:
    def test_version_flag(self, runner, wiki_env):
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "0." in result.output  # version number present


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


class TestList:
    def test_list_no_wiki(self, runner, wiki_env):
        result = runner.invoke(main, ["list"])
        assert result.exit_code != 0
        assert "No wiki configured" in result.output

    def test_list_empty_wiki(self, runner, configured_wiki):
        result = runner.invoke(main, ["list"])
        assert result.exit_code == 0

    def test_list_with_page(self, runner, configured_wiki):
        _write_page(configured_wiki, "overview/index.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["list"])
        assert result.exit_code == 0
        assert "overview/index.md" in result.output

    def test_list_json(self, runner, configured_wiki):
        _write_page(configured_wiki, "overview/index.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["list", "--json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "pages" in data
        assert data["pages"][0]["path"] == "overview/index.md"

    def test_list_filter_by_type(self, runner, configured_wiki):
        _write_page(configured_wiki, "overview/index.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["list", "--type", "module"])
        assert result.exit_code == 0
        assert "overview/index.md" in result.output

    def test_list_filter_excludes_other_types(self, runner, configured_wiki):
        _write_page(configured_wiki, "overview/index.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["list", "--type", "runbook"])
        assert result.exit_code == 0
        assert "overview/index.md" not in result.output


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


class TestSearch:
    def test_search_no_results_tip(self, runner, configured_wiki):
        # search always exits 0 and shows a tip when no results
        result = runner.invoke(main, ["search", "querythatdoesnotexist"])
        assert result.exit_code == 0
        assert "No results" in result.output

    def test_search_tip_message(self, runner, configured_wiki):
        result = runner.invoke(main, ["search", "querythatdoesnotexist"])
        assert "Tip" in result.output or "tip" in result.output.lower()

    def test_search_invalid_fts_syntax(self, runner, configured_wiki):
        result = runner.invoke(main, ["search", '"unclosed'])
        assert result.exit_code == 0
        # Should not crash — bad FTS syntax returns empty gracefully


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


class TestShow:
    def test_show_missing_page(self, runner, configured_wiki):
        result = runner.invoke(main, ["show", "nonexistent.md"])
        assert result.exit_code != 0

    def test_show_existing_page(self, runner, configured_wiki):
        _write_page(configured_wiki, "overview/index.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["show", "overview/index.md"])
        assert result.exit_code == 0
        assert "Sample Module" in result.output


# ---------------------------------------------------------------------------
# delete (page)
# ---------------------------------------------------------------------------


class TestDeletePage:
    def test_delete_missing_page(self, runner, configured_wiki):
        result = runner.invoke(main, ["delete", "ghost.md", "--yes"])
        assert result.exit_code != 0
        assert "not found" in result.output.lower()

    def test_delete_existing_page(self, runner, configured_wiki):
        _write_page(configured_wiki, "to_delete.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["delete", "to_delete.md", "--yes"])
        assert result.exit_code == 0
        assert "Deleted" in result.output
        assert not (configured_wiki / "pages" / "to_delete.md").exists()

    def test_delete_prompts_without_yes(self, runner, configured_wiki):
        _write_page(configured_wiki, "to_delete.md", SAMPLE_PAGE)
        # Abort by sending 'n'
        result = runner.invoke(main, ["delete", "to_delete.md"], input="n\n")
        assert result.exit_code != 0
        # File should still exist
        assert (configured_wiki / "pages" / "to_delete.md").exists()


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------


class TestRename:
    def test_rename_missing_page(self, runner, configured_wiki):
        result = runner.invoke(main, ["rename", "ghost.md", "new.md"])
        assert result.exit_code != 0

    def test_rename_existing_page(self, runner, configured_wiki):
        _write_page(configured_wiki, "old.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["rename", "old.md", "new.md"])
        assert result.exit_code == 0
        assert "Renamed" in result.output
        assert not (configured_wiki / "pages" / "old.md").exists()
        assert (configured_wiki / "pages" / "new.md").exists()

    def test_rename_updates_backlinks_in_other_pages(self, configured_wiki, runner):
        """rename rewrites related: references in all other pages."""
        _write_page(configured_wiki, "target.md", SAMPLE_PAGE)
        ref_content = LINKED_PAGE.replace("related: []", "related: [target.md]")
        _write_page(configured_wiki, "referrer.md", ref_content)
        result = runner.invoke(main, ["rename", "target.md", "moved.md"])
        assert result.exit_code == 0
        referrer_text = (configured_wiki / "pages" / "referrer.md").read_text()
        assert "moved.md" in referrer_text
        assert "target.md" not in referrer_text

    def test_rename_no_wiki_exits_nonzero(self, wiki_env, runner):
        result = runner.invoke(main, ["rename", "a.md", "b.md"])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# pin / unpin
# ---------------------------------------------------------------------------


class TestPinUnpin:
    def test_pin_missing_page(self, runner, configured_wiki):
        result = runner.invoke(main, ["pin", "ghost.md"])
        assert result.exit_code != 0

    def test_pin_page(self, runner, configured_wiki):
        _write_page(configured_wiki, "important.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["pin", "important.md"])
        assert result.exit_code == 0
        assert "Pinned" in result.output
        content = (configured_wiki / "pages" / "important.md").read_text()
        assert "pinned: true" in content

    def test_pin_already_pinned(self, runner, configured_wiki):
        pinned_page = SAMPLE_PAGE.replace("pinned: false", "pinned: true")
        _write_page(configured_wiki, "already.md", pinned_page)
        result = runner.invoke(main, ["pin", "already.md"])
        assert result.exit_code == 0
        assert "Already pinned" in result.output

    def test_unpin_page(self, runner, configured_wiki):
        pinned_page = SAMPLE_PAGE.replace("pinned: false", "pinned: true")
        _write_page(configured_wiki, "pinned.md", pinned_page)
        result = runner.invoke(main, ["unpin", "pinned.md"])
        assert result.exit_code == 0
        assert "Unpinned" in result.output
        content = (configured_wiki / "pages" / "pinned.md").read_text()
        # render_page omits 'pinned' key when False (default)
        assert "pinned: true" not in content

    def test_unpin_not_pinned(self, runner, configured_wiki):
        _write_page(configured_wiki, "normal.md", SAMPLE_PAGE)
        result = runner.invoke(main, ["unpin", "normal.md"])
        assert result.exit_code == 0
        assert "Not pinned" in result.output


# ---------------------------------------------------------------------------
# wiki list / wiki delete
# ---------------------------------------------------------------------------


class TestWikiCommands:
    def test_wiki_list_no_config(self, runner, wiki_env):
        result = runner.invoke(main, ["wiki", "list"])
        assert result.exit_code == 0
        assert "No wikis configured" in result.output

    def test_wiki_list_shows_wiki(self, runner, configured_wiki):
        result = runner.invoke(main, ["wiki", "list"])
        assert result.exit_code == 0
        assert "test-wiki" in result.output

    def test_wiki_delete_unknown(self, runner, wiki_env):
        result = runner.invoke(main, ["wiki", "delete", "ghost", "--yes"])
        assert result.exit_code != 0
        assert "not found" in result.output.lower()

    def test_wiki_delete_existing(self, runner, configured_wiki):
        result = runner.invoke(main, ["wiki", "delete", "test-wiki", "--yes"])
        assert result.exit_code == 0
        assert "Deleted" in result.output
        # Config should no longer list the wiki
        result2 = runner.invoke(main, ["wiki", "list"])
        assert "test-wiki" not in result2.output

    def test_wiki_delete_prompts_without_yes(self, runner, configured_wiki):
        result = runner.invoke(main, ["wiki", "delete", "test-wiki"], input="n\n")
        assert result.exit_code != 0
        # Wiki dir should still exist
        assert (configured_wiki).exists()


# ---------------------------------------------------------------------------
# graph decay
# ---------------------------------------------------------------------------


class TestGraphDecay:
    def test_decay_no_wiki(self, runner, wiki_env):
        result = runner.invoke(main, ["graph", "decay"])
        assert result.exit_code != 0
        assert "No wikis configured" in result.output

    def test_decay_applies(self, runner, configured_wiki):
        result = runner.invoke(main, ["graph", "decay"])
        assert result.exit_code == 0
        assert "Decay applied" in result.output
        assert "test-wiki" in result.output

    def test_decay_specific_wiki(self, runner, configured_wiki):
        result = runner.invoke(main, ["graph", "decay", "--wiki", "test-wiki"])
        assert result.exit_code == 0
        assert "test-wiki" in result.output


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


class TestDoctor:
    def test_doctor_runs(self, runner, wiki_env):
        # doctor always produces output; exit code depends on checks
        result = runner.invoke(main, ["doctor"])
        # Should not crash (exception or missing command)
        assert result.exception is None or result.exit_code in (0, 1)
        assert "check" in result.output.lower() or "✓" in result.output or "✗" in result.output

    def test_doctor_json(self, runner, wiki_env):
        result = runner.invoke(main, ["doctor", "--json"])
        assert result.exception is None
        data = json.loads(result.output)
        assert "checks" in data
        assert isinstance(data["checks"], list)
        # status field enables scripting without parsing all checks
        assert data["status"] in ("healthy", "degraded")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


class TestStatus:
    def test_status_no_wiki(self, runner, wiki_env):
        result = runner.invoke(main, ["status"])
        assert result.exit_code == 0
        assert "No wikis" in result.output or "configured" in result.output.lower()

    def test_status_with_wiki(self, runner, configured_wiki):
        result = runner.invoke(main, ["status"])
        assert result.exit_code == 0
        assert "test-wiki" in result.output

    def test_status_json(self, runner, configured_wiki):
        result = runner.invoke(main, ["status", "--json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "wikis" in data
        assert data["wikis"][0]["name"] == "test-wiki"


# ---------------------------------------------------------------------------
# ingest --full (page wipe)
# ---------------------------------------------------------------------------


class TestIngestFull:
    def test_full_wipes_existing_pages(self, runner, configured_wiki, monkeypatch):
        """ingest --full must delete existing pages before queueing ingest-initial."""
        # Create a page that should be wiped
        _write_page(configured_wiki, "old-page.md", SAMPLE_PAGE)
        assert (configured_wiki / "pages" / "old-page.md").exists()

        # Stub at the spool module level (write_spool is imported locally in ingest)
        import agentwiki.cli as cli_mod
        import agentwiki.spool as spool_mod

        monkeypatch.setattr(spool_mod, "write_spool", lambda *a, **kw: None)
        monkeypatch.setattr(cli_mod, "_kick_worker_bg", lambda: None)

        result = runner.invoke(main, ["ingest", "--full", "--yes"])
        assert result.exit_code == 0
        # Pages dir should exist but be empty (old page wiped)
        assert (configured_wiki / "pages").exists()
        assert not (configured_wiki / "pages" / "old-page.md").exists()

    def test_full_queues_ingest_initial(self, runner, configured_wiki, monkeypatch):
        """ingest --full must spool an ingest-initial job."""
        spooled = []

        import agentwiki.cli as cli_mod
        import agentwiki.spool as spool_mod

        monkeypatch.setattr(spool_mod, "write_spool", lambda op, wiki, payload: spooled.append(op))
        monkeypatch.setattr(cli_mod, "_kick_worker_bg", lambda: None)

        runner.invoke(main, ["ingest", "--full", "--yes"])
        assert "ingest-initial" in spooled


# ---------------------------------------------------------------------------
# path traversal guard
# ---------------------------------------------------------------------------


class TestPathTraversal:
    def test_update_rejects_traversal(self, runner, configured_wiki, monkeypatch):
        """update command must reject page paths that escape the pages dir."""
        import agentwiki.cli as cli_mod

        monkeypatch.setattr(cli_mod, "write_index", lambda *a, **kw: None)

        bad_content = SAMPLE_PAGE
        result = runner.invoke(main, ["update", "../../../etc/evil", "--stdin"], input=bad_content)
        assert result.exit_code != 0
        assert "Invalid page path" in result.output

    def test_update_content_file_not_found(self, runner, configured_wiki):
        """update --content-file with missing file should show helpful error."""
        result = runner.invoke(
            main, ["update", "test.md", "--content-file", "/tmp/does-not-exist-12345.md"]
        )
        assert result.exit_code != 0
        assert "not found" in result.output.lower() or "File not found" in result.output


# ---------------------------------------------------------------------------
# session-end transcript path detection
# ---------------------------------------------------------------------------


class TestSessionEnd:
    def test_session_end_exits_zero_always(self, runner, configured_wiki, monkeypatch):
        """session-end must always exit 0, even with bad config."""
        import agentwiki.cli as cli_mod
        import agentwiki.spool as spool_mod

        monkeypatch.setattr(spool_mod, "write_spool", lambda *a, **kw: None)
        monkeypatch.setattr(cli_mod, "_kick_worker_bg", lambda: None)

        with runner.isolated_filesystem():
            result = runner.invoke(main, ["session-end", "test-session-123"])
        # sys.exit(0) raises SystemExit(0) — CliRunner captures it as exit_code 0
        assert result.exit_code == 0

    def test_session_end_includes_transcript_when_found(
        self, runner, configured_wiki, monkeypatch, tmp_path
    ):
        """If transcript file exists at expected path, payload includes transcript_path."""
        import agentwiki.cli as cli_mod
        import agentwiki.spool as spool_mod

        spooled_payloads = []
        monkeypatch.setattr(
            spool_mod, "write_spool", lambda op, wiki, payload: spooled_payloads.append(payload)
        )
        monkeypatch.setattr(cli_mod, "_kick_worker_bg", lambda: None)

        # Fake a transcript file at the expected location
        session_id = "abc123"
        cwd = os.getcwd()
        cwd_mangled = cwd.lstrip("/").replace("/", "-")
        transcript_dir = tmp_path / ".claude" / "projects" / f"-{cwd_mangled}"
        transcript_dir.mkdir(parents=True)
        transcript_file = transcript_dir / f"{session_id}.jsonl"
        transcript_file.write_text('{"role":"user","content":"hello"}\n')

        # Patch Path.home() to return tmp_path
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

        result = runner.invoke(main, ["session-end", session_id])
        assert result.exit_code == 0
        assert any(p.get("transcript_path") == str(transcript_file) for p in spooled_payloads)


# ---------------------------------------------------------------------------
# Context command (SessionStart hook — the hottest path)
# ---------------------------------------------------------------------------


class TestContextCommand:
    def test_exits_zero_with_no_wikis(self, wiki_env, runner, monkeypatch):
        """context command always exits 0 — must never block Claude Code."""
        result = runner.invoke(main, ["context"])
        assert result.exit_code == 0

    def test_exits_zero_with_configured_wiki_no_pages(self, configured_wiki, runner, monkeypatch):
        """Cold-start: wiki exists but has 0 pages — still exits 0."""
        result = runner.invoke(main, ["context"])
        assert result.exit_code == 0

    def test_outputs_cold_start_block_when_no_weights(self, configured_wiki, runner, monkeypatch):
        """With 0 pages and no weights.json, output should mention the wiki name."""
        result = runner.invoke(main, ["context"])
        assert result.exit_code == 0
        # Cold-start output should include the wiki name
        assert "test-wiki" in result.output

    def test_corrupt_weights_json_does_not_crash(self, configured_wiki, runner, monkeypatch):
        """If weights.json is corrupt, context must still exit 0 silently."""
        # Write corrupt weights.json in the wiki_env graph dir
        graph_dir = configured_wiki.parent.parent / "graph"
        graph_dir.mkdir(parents=True, exist_ok=True)
        (graph_dir / "weights.json").write_text("{ invalid json ]]")
        result = runner.invoke(main, ["context"])
        assert result.exit_code == 0

    def test_no_wiki_hint_shown_when_session_id_set(self, wiki_env, runner, monkeypatch):
        """When run from a hook (CLAUDE_SESSION_ID set), no interactive hint."""
        monkeypatch.setenv("CLAUDE_SESSION_ID", "hook-session-123")
        result = runner.invoke(main, ["context"])
        assert result.exit_code == 0
        # Should not print the "No wiki configured" hint to stderr
        assert "Run: agentwiki init" not in (result.output + (result.stderr or ""))


# ---------------------------------------------------------------------------
# link
# ---------------------------------------------------------------------------

LINKED_PAGE = """\
---
type: module
title: Auth Module
status: current
tags: [auth]
pinned: false
related: []
---

Auth body.
"""


class TestLink:
    def test_adds_backlink_between_pages(self, configured_wiki, runner):
        """link command writes to_page into from_page's related: frontmatter."""
        _write_page(configured_wiki, "a.md", LINKED_PAGE)
        _write_page(configured_wiki, "b.md", LINKED_PAGE)
        result = runner.invoke(main, ["link", "a.md", "b.md"])
        assert result.exit_code == 0
        assert "Linked" in result.output
        content = (configured_wiki / "pages" / "a.md").read_text()
        assert "b.md" in content

    def test_link_is_idempotent(self, configured_wiki, runner):
        """Running link twice does not duplicate the entry."""
        _write_page(configured_wiki, "a.md", LINKED_PAGE)
        _write_page(configured_wiki, "b.md", LINKED_PAGE)
        runner.invoke(main, ["link", "a.md", "b.md"])
        result = runner.invoke(main, ["link", "a.md", "b.md"])
        assert result.exit_code == 0
        assert "already exists" in result.output

    def test_link_missing_from_page_exits_nonzero(self, configured_wiki, runner):
        """link should exit 1 if from_page does not exist."""
        result = runner.invoke(main, ["link", "ghost.md", "b.md"])
        assert result.exit_code != 0

    def test_link_no_wiki_configured_exits_nonzero(self, wiki_env, runner):
        result = runner.invoke(main, ["link", "a.md", "b.md"])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------


class TestSchemaAddType:
    def test_creates_page_type_template(self, configured_wiki, runner):
        """schema add-type creates a .md file in wiki's page-types/ directory."""
        result = runner.invoke(main, ["schema", "add-type", "test-wiki", "--name", "faq"])
        assert result.exit_code == 0
        assert "Created page type" in result.output
        template = configured_wiki / "page-types" / "faq.md"
        assert template.exists()
        assert "type: faq" in template.read_text()

    def test_add_type_idempotent(self, configured_wiki, runner):
        """Running add-type twice reports already-exists, does not crash."""
        runner.invoke(main, ["schema", "add-type", "test-wiki", "--name", "faq"])
        result = runner.invoke(main, ["schema", "add-type", "test-wiki", "--name", "faq"])
        assert result.exit_code == 0
        assert "already exists" in result.output


class TestSchemaEditPrompt:
    def test_missing_prompt_exits_nonzero(self, configured_wiki, runner, monkeypatch):
        """Asking to edit a non-existent prompt should exit 1."""
        # Patch os.execvp so we don't actually open an editor
        monkeypatch.setattr("os.execvp", lambda *a: None)
        result = runner.invoke(
            main, ["schema", "edit-prompt", "test-wiki", "--prompt", "nonexistent-prompt"]
        )
        assert result.exit_code != 0

    def test_existing_prompt_calls_execvp(self, configured_wiki, runner, monkeypatch):
        """With an existing prompt file, schema edit-prompt calls os.execvp."""
        # Create a prompt file
        prompts_dir = configured_wiki / "worker-prompts"
        prompts_dir.mkdir()
        (prompts_dir / "ingest-initial.md").write_text("# Prompt\n{{wiki_name}}\n")

        called = []
        monkeypatch.setattr("os.execvp", lambda prog, args: called.append((prog, args)))
        monkeypatch.setenv("EDITOR", "nano")
        runner.invoke(main, ["schema", "edit-prompt", "test-wiki", "--prompt", "ingest-initial"])
        assert called, "os.execvp was not called"
        assert "nano" in called[0][0]


# ---------------------------------------------------------------------------
# git passthrough
# ---------------------------------------------------------------------------


class TestGitCmd:
    def test_git_version_output_contains_git(self, wiki_env, runner):
        """agentwiki git --version forwards to git and returns its output."""
        result = runner.invoke(main, ["git", "--version"])
        # The command runs git subprocess; output or exit tells us it was invoked.
        # git --version prints "git version X.Y.Z" regardless of working dir.
        assert "git" in result.output.lower() or result.exit_code in (0, 128)

    def test_git_passes_args_through(self, wiki_env, runner, monkeypatch):
        """agentwiki git <args> calls subprocess with git -C AGENTWIKI_DIR <args>."""
        called = []

        import subprocess as sp

        def fake_run(cmd, **kwargs):
            called.append(cmd)
            return sp.CompletedProcess(cmd, 0)

        monkeypatch.setattr("agentwiki.cli.subprocess.run", fake_run)
        runner.invoke(main, ["git", "status"])
        assert called, "subprocess.run was not called"
        assert "git" in called[0]
        assert "status" in called[0]


# ---------------------------------------------------------------------------
# worker dead-letters
# ---------------------------------------------------------------------------


class TestWorkerDeadLetters:
    def test_empty_queue_reports_empty(self, wiki_env, runner):
        result = runner.invoke(main, ["worker", "dead-letters"])
        assert result.exit_code == 0
        assert "empty" in result.output.lower()

    def test_lists_dead_letter_files(self, wiki_env, runner):
        """With a dead-letter file present, command lists it."""
        dl_dir = wiki_env / "spool" / "dead-letter"
        dl_dir.mkdir(parents=True)
        payload = {
            "operation": "ingest-initial",
            "wiki_name": "test-wiki",
            "timestamp": "2026-04-16T10:00:00Z",
        }
        (dl_dir / "failed-abc123.json").write_text(__import__("json").dumps(payload))
        result = runner.invoke(main, ["worker", "dead-letters"])
        assert result.exit_code == 0
        assert "ingest-initial" in result.output

    def test_show_prints_full_payload(self, wiki_env, runner):
        """--show <file> prints the raw JSON content."""
        dl_dir = wiki_env / "spool" / "dead-letter"
        dl_dir.mkdir(parents=True)
        payload = {"operation": "lint", "wiki_name": "w", "timestamp": "2026-04-16T10:00:00Z"}
        (dl_dir / "job.json").write_text(__import__("json").dumps(payload))
        result = runner.invoke(main, ["worker", "dead-letters", "--show", "job.json"])
        assert result.exit_code == 0
        assert "lint" in result.output

    def test_clear_removes_all_files(self, wiki_env, runner):
        """--clear deletes all dead-letter files."""
        dl_dir = wiki_env / "spool" / "dead-letter"
        dl_dir.mkdir(parents=True)
        for i in range(3):
            (dl_dir / f"job{i}.json").write_text("{}")
        result = runner.invoke(main, ["worker", "dead-letters", "--clear"])
        assert result.exit_code == 0
        assert "Cleared 3" in result.output
        assert list(dl_dir.glob("*.json")) == []
