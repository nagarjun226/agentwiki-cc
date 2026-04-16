"""Tests for worker.py — _invoke_claude, _ensure_git_repo, _git_commit,
_rebuild_fts, _update_fts_for_page, _acquire_lock/_release_lock, _drain_spool."""

from __future__ import annotations

import os
import subprocess
import textwrap
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def wiki_env(tmp_path, monkeypatch):
    """Wire AGENTWIKI_DIR → tmp_path and give worker.py a fresh module reference."""
    import agentwiki.config as cfg

    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")
    # worker.py reads AGENTWIKI_DIR at module level for LOCK_FILE / WORKER_LOG,
    # so patch the constants there too.
    import agentwiki.worker as wk

    monkeypatch.setattr(wk, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(wk, "LOCK_FILE", tmp_path / "worker.lock")
    monkeypatch.setattr(wk, "WORKER_LOG", tmp_path / "worker.log")
    return tmp_path


@pytest.fixture
def tmp_db(wiki_env, monkeypatch):
    """Return a real SQLite db wired to tmp_path."""
    import agentwiki.storage as storage

    db_path = wiki_env / "db" / "access.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    db = storage.get_db()
    yield db
    db.close()


# ---------------------------------------------------------------------------
# _invoke_claude
# ---------------------------------------------------------------------------


class TestInvokeClaude:
    def test_returns_stdout_on_success(self, monkeypatch):
        mock_result = SimpleNamespace(returncode=0, stdout="wiki output\n", stderr="")
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            from agentwiki.worker import _invoke_claude

            out = _invoke_claude("Write a page about auth.", "claude-haiku-4-5-20251001")
        assert out == "wiki output\n"
        args = mock_run.call_args[0][0]
        assert "--print" in args
        assert "--model" in args
        assert "claude-haiku-4-5-20251001" in args

    def test_raises_on_nonzero_returncode(self, monkeypatch):
        mock_result = SimpleNamespace(returncode=1, stdout="", stderr="something went wrong")
        with patch("subprocess.run", return_value=mock_result):
            from agentwiki.worker import _invoke_claude

            with pytest.raises(RuntimeError, match="Claude Code headless failed"):
                _invoke_claude("prompt", "claude-haiku-4-5-20251001")

    def test_raises_on_timeout(self, monkeypatch):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("claude", 300)):
            from agentwiki.worker import _invoke_claude

            with pytest.raises(RuntimeError, match="timed out"):
                _invoke_claude("slow prompt", "claude-haiku-4-5-20251001")

    def test_raises_when_claude_not_in_path(self, monkeypatch):
        with patch("shutil.which", return_value=None):
            from agentwiki.worker import _invoke_claude

            with pytest.raises(RuntimeError, match="not found in PATH"):
                _invoke_claude("prompt", "claude-haiku-4-5-20251001")

    def test_stderr_included_in_error_message(self, monkeypatch):
        mock_result = SimpleNamespace(
            returncode=1, stdout="", stderr="Error: authentication failed"
        )
        with patch("subprocess.run", return_value=mock_result):
            from agentwiki.worker import _invoke_claude

            with pytest.raises(RuntimeError, match="authentication failed"):
                _invoke_claude("prompt", "model")

    def test_stderr_empty_string_does_not_crash(self, monkeypatch):
        """result.stderr is always a str with capture_output=True — ensure no TypeError."""
        mock_result = SimpleNamespace(returncode=1, stdout="", stderr="")
        with patch("subprocess.run", return_value=mock_result):
            from agentwiki.worker import _invoke_claude

            with pytest.raises(RuntimeError):
                _invoke_claude("prompt", "model")  # Should not raise TypeError


# ---------------------------------------------------------------------------
# _ensure_git_repo
# ---------------------------------------------------------------------------


class TestEnsureGitRepo:
    def test_does_not_call_git_if_already_initialized(self, wiki_env):
        git_dir = wiki_env / ".git"
        git_dir.mkdir()
        with patch("subprocess.run") as mock_run:
            from agentwiki.worker import _ensure_git_repo

            _ensure_git_repo()
        mock_run.assert_not_called()

    def test_calls_git_init_when_missing(self, wiki_env):
        assert not (wiki_env / ".git").exists()
        mock_result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            from agentwiki.worker import _ensure_git_repo

            _ensure_git_repo()
        # First call should be git init
        first_call_args = mock_run.call_args_list[0][0][0]
        assert "git" in first_call_args
        assert "init" in first_call_args

    def test_does_not_raise_on_git_failure(self, wiki_env):
        """Git init failure is non-fatal — should log warning, not raise."""
        with patch("subprocess.run", side_effect=FileNotFoundError("git not found")):
            from agentwiki.worker import _ensure_git_repo

            _ensure_git_repo()  # Must not raise


# ---------------------------------------------------------------------------
# _git_commit
# ---------------------------------------------------------------------------


class TestGitCommit:
    def test_calls_git_add_then_commit(self, wiki_env):
        mock_result = SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            from agentwiki.worker import _git_commit

            _git_commit("test: add module page")
        calls = mock_run.call_args_list
        assert len(calls) == 2
        add_args = calls[0][0][0]
        commit_args = calls[1][0][0]
        assert "add" in add_args
        assert "commit" in commit_args
        assert "test: add module page" in commit_args

    def test_does_not_raise_on_failure(self, wiki_env):
        with patch("subprocess.run", side_effect=OSError("disk full")):
            from agentwiki.worker import _git_commit

            _git_commit("should not raise")  # best-effort, non-fatal


# ---------------------------------------------------------------------------
# _rebuild_fts
# ---------------------------------------------------------------------------

VALID_PAGE = textwrap.dedent("""\
    ---
    type: module
    title: Auth Module
    status: current
    tags: [auth]
    pinned: false
    ---

    This is the auth module body.
""")

MALFORMED_PAGE = "not valid frontmatter at all\n"


class TestRebuildFts:
    def test_indexes_valid_page(self, wiki_env, tmp_db, monkeypatch):
        import agentwiki.storage as storage

        monkeypatch.setattr(storage, "DB_PATH", wiki_env / "db" / "access.db")
        wiki_dir = wiki_env / "wikis" / "my-wiki" / "pages"
        wiki_dir.mkdir(parents=True)
        (wiki_dir / "auth.md").write_text(VALID_PAGE)

        import agentwiki.config as cfg

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        from agentwiki.worker import _rebuild_fts

        _rebuild_fts("my-wiki")

        # Verify page was indexed
        row = tmp_db.execute(
            "SELECT title FROM pages_fts WHERE wiki_name = 'my-wiki' AND page_path = 'auth.md'"
        ).fetchone()
        assert row is not None
        assert row["title"] == "Auth Module"

    def test_skips_malformed_page_without_crashing(self, wiki_env, tmp_db, monkeypatch):
        import agentwiki.storage as storage

        monkeypatch.setattr(storage, "DB_PATH", wiki_env / "db" / "access.db")
        wiki_dir = wiki_env / "wikis" / "my-wiki" / "pages"
        wiki_dir.mkdir(parents=True)
        (wiki_dir / "bad.md").write_text(MALFORMED_PAGE)
        (wiki_dir / "good.md").write_text(VALID_PAGE)

        import agentwiki.config as cfg

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        from agentwiki.worker import _rebuild_fts

        _rebuild_fts("my-wiki")  # Must not raise

        # Good page should still be indexed
        row = tmp_db.execute(
            "SELECT title FROM pages_fts WHERE wiki_name = 'my-wiki' AND page_path = 'good.md'"
        ).fetchone()
        assert row is not None

    def test_handles_missing_pages_dir_gracefully(self, wiki_env, tmp_db, monkeypatch):
        import agentwiki.config as cfg

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)
        from agentwiki.worker import _rebuild_fts

        _rebuild_fts("nonexistent-wiki")  # Must not raise


# ---------------------------------------------------------------------------
# _acquire_lock / _release_lock
# ---------------------------------------------------------------------------


class TestLocking:
    def test_acquire_returns_fd_on_success(self, wiki_env):
        from agentwiki.worker import _acquire_lock, _release_lock

        fd = _acquire_lock()
        assert fd is not None
        assert isinstance(fd, int)
        _release_lock(fd)

    def test_second_acquire_returns_none_while_held(self, wiki_env):
        from agentwiki.worker import _acquire_lock, _release_lock

        fd1 = _acquire_lock()
        assert fd1 is not None
        try:
            fd2 = _acquire_lock()
            assert fd2 is None  # Already held
        finally:
            _release_lock(fd1)

    def test_acquire_succeeds_after_release(self, wiki_env):
        from agentwiki.worker import _acquire_lock, _release_lock

        fd1 = _acquire_lock()
        _release_lock(fd1)
        fd2 = _acquire_lock()
        assert fd2 is not None
        _release_lock(fd2)

    def test_lock_file_contains_pid(self, wiki_env):
        from agentwiki.worker import LOCK_FILE, _acquire_lock, _release_lock

        fd = _acquire_lock()
        pid_written = LOCK_FILE.read_text()
        assert pid_written == str(os.getpid())
        _release_lock(fd)


# ---------------------------------------------------------------------------
# _drain_spool
# ---------------------------------------------------------------------------


class TestDrainSpool:
    def test_does_nothing_when_spool_empty(self, wiki_env, monkeypatch):
        import agentwiki.spool as sp

        monkeypatch.setattr(sp, "read_spool_files", lambda: [])

        from agentwiki.config import Config
        from agentwiki.worker import _drain_spool

        _drain_spool(Config())  # Must not raise

    def test_dispatches_and_deletes_item(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        fake_path = wiki_env / "spool" / "pending" / "fake.json"
        fake_path.parent.mkdir(parents=True, exist_ok=True)

        items = [(fake_path, {"operation": "source-scan", "wiki_name": "w", "payload": {}})]
        # Patch on the worker module (where the names are bound after import)
        monkeypatch.setattr(wk, "read_spool_files", lambda: items)
        deleted = []
        monkeypatch.setattr(wk, "delete_spool_file", lambda p: deleted.append(p))
        monkeypatch.setattr(wk, "_process_item", lambda *a, **kw: None)

        from agentwiki.config import Config

        wk._drain_spool(Config())
        assert fake_path in deleted

    def test_dead_letters_failed_item(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        fake_path = wiki_env / "spool" / "pending" / "bad.json"
        fake_path.parent.mkdir(parents=True, exist_ok=True)

        items = [(fake_path, {"operation": "ingest-initial", "wiki_name": "w", "payload": {}})]
        monkeypatch.setattr(wk, "read_spool_files", lambda: items)

        dead_lettered = []
        monkeypatch.setattr(wk, "dead_letter_spool", lambda p, msg: dead_lettered.append((p, msg)))
        monkeypatch.setattr(wk, "delete_spool_file", lambda p: None)
        monkeypatch.setattr(
            wk, "_process_item", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
        )

        from agentwiki.config import Config

        wk._drain_spool(Config())
        assert len(dead_lettered) == 1
        assert "boom" in dead_lettered[0][1]


# ---------------------------------------------------------------------------
# _op_lint
# ---------------------------------------------------------------------------


class TestOpLint:
    def test_runs_lint_and_commits(self, wiki_env, monkeypatch):
        """_op_lint should call run_lint, log_event, and _git_commit."""
        import agentwiki.worker as wk

        lint_issues = []
        monkeypatch.setattr(wk, "_git_commit", lambda msg: None)

        # Patch lint internals via worker namespace (imported at call time via local import)
        with (
            patch("agentwiki.lint.run_lint", return_value=lint_issues) as mock_lint,
            patch("agentwiki.lint.format_lint_report", return_value="No issues found.") as mock_fmt,
            patch("agentwiki.worker.log_event") as mock_log,
        ):
            from agentwiki.config import Config

            wk._op_lint(Config(), "my-wiki", {})

        mock_lint.assert_called_once()
        assert mock_lint.call_args[0][0] == "my-wiki"  # first positional arg is wiki_name
        mock_fmt.assert_called_once_with(lint_issues, "my-wiki")
        mock_log.assert_called_once_with("my-wiki", "lint", "No issues found.")

    def test_git_commit_called_with_wiki_name(self, wiki_env, monkeypatch):
        """Commit message should include wiki name."""
        import agentwiki.worker as wk

        committed = []
        monkeypatch.setattr(wk, "_git_commit", lambda msg: committed.append(msg))

        with (
            patch("agentwiki.lint.run_lint", return_value=[]),
            patch("agentwiki.lint.format_lint_report", return_value="ok"),
            patch("agentwiki.worker.log_event"),
        ):
            from agentwiki.config import Config

            wk._op_lint(Config(), "proj-wiki", {})

        assert len(committed) == 1
        assert "proj-wiki" in committed[0]

    def test_lint_exception_propagates(self, wiki_env, monkeypatch):
        """_op_lint should not swallow lint errors — caller (_drain_spool) handles them."""
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "_git_commit", lambda msg: None)

        with patch("agentwiki.lint.run_lint", side_effect=RuntimeError("lint exploded")):
            from agentwiki.config import Config

            with pytest.raises(RuntimeError, match="lint exploded"):
                wk._op_lint(Config(), "my-wiki", {})


# ---------------------------------------------------------------------------
# _op_decay
# ---------------------------------------------------------------------------


class TestOpDecay:
    def test_calls_apply_decay_with_half_life(self, wiki_env, monkeypatch):
        """_op_decay should forward wiki_name and half_life_days to apply_decay."""
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "_git_commit", lambda msg: None)

        with (
            patch("agentwiki.graph.apply_decay") as mock_decay,
            patch("agentwiki.worker.log_event") as mock_log,
        ):
            from agentwiki.config import Config

            cfg = Config()
            cfg.half_life_days = 14
            wk._op_decay(cfg, "my-wiki", {})

        mock_decay.assert_called_once_with("my-wiki", 14)
        mock_log.assert_called_once()
        # Event type should be "decay"
        assert mock_log.call_args[0][1] == "decay"

    def test_git_commit_after_decay(self, wiki_env, monkeypatch):
        """_op_decay should commit after applying decay."""
        import agentwiki.worker as wk

        committed = []
        monkeypatch.setattr(wk, "_git_commit", lambda msg: committed.append(msg))

        with patch("agentwiki.graph.apply_decay"), patch("agentwiki.worker.log_event"):
            from agentwiki.config import Config

            wk._op_decay(Config(), "my-wiki", {})

        assert len(committed) == 1
        assert "decay" in committed[0]

    def test_decay_exception_propagates(self, wiki_env, monkeypatch):
        """Decay errors should not be silently swallowed."""
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "_git_commit", lambda msg: None)

        with patch("agentwiki.graph.apply_decay", side_effect=RuntimeError("db locked")):
            from agentwiki.config import Config

            with pytest.raises(RuntimeError, match="db locked"):
                wk._op_decay(Config(), "my-wiki", {})


# ---------------------------------------------------------------------------
# _op_context_inject_log
# ---------------------------------------------------------------------------


@pytest.fixture
def ctx_db(wiki_env):
    """A real SQLite DB at the test path, with get_db returning a fresh connection each time."""
    import agentwiki.storage as storage

    db_path = wiki_env / "db" / "access.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Pre-create schema so queries work immediately
    conn = storage.get_db(db_path)
    conn.close()
    return db_path


def _query_ctx_db(db_path, sql, params=()):
    """Open a fresh read connection to the test DB and run a query."""
    import sqlite3

    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    result = conn.execute(sql, params).fetchall()
    conn.close()
    return result


class TestOpContextInjectLog:
    def test_logs_each_injected_page(self, wiki_env, ctx_db, monkeypatch):
        """Each page in pages_injected should get a context_inject access_event row."""
        import agentwiki.storage as storage
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "get_db", lambda: storage.get_db(ctx_db))

        from agentwiki.config import Config

        payload = {
            "pages_injected": ["overview.md", "modules/auth.md"],
            "session_id": "sess-abc",
            "task_hint": "fix auth bug",
        }
        wk._op_context_inject_log(Config(), "my-wiki", payload)

        rows = _query_ctx_db(
            ctx_db,
            "SELECT page, event_type, source, task_hint FROM access_events WHERE wiki_name = 'my-wiki'",
        )
        pages_logged = {r["page"] for r in rows}
        assert pages_logged == {"overview.md", "modules/auth.md"}
        assert all(r["event_type"] == "context_inject" for r in rows)
        assert all(r["source"] == "hook" for r in rows)
        assert all(r["task_hint"] == "fix auth bug" for r in rows)

    def test_empty_pages_list_is_noop(self, wiki_env, ctx_db, monkeypatch):
        """With no pages, no rows should be written."""
        import agentwiki.storage as storage
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "get_db", lambda: storage.get_db(ctx_db))

        from agentwiki.config import Config

        wk._op_context_inject_log(Config(), "my-wiki", {"pages_injected": []})

        rows = _query_ctx_db(
            ctx_db, "SELECT COUNT(*) as n FROM access_events WHERE wiki_name = 'my-wiki'"
        )
        assert rows[0]["n"] == 0

    def test_missing_pages_key_defaults_to_empty(self, wiki_env, ctx_db, monkeypatch):
        """Payload without 'pages_injected' should not raise."""
        import agentwiki.storage as storage
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "get_db", lambda: storage.get_db(ctx_db))

        from agentwiki.config import Config

        wk._op_context_inject_log(Config(), "my-wiki", {})  # no pages_injected key

        rows = _query_ctx_db(
            ctx_db, "SELECT COUNT(*) as n FROM access_events WHERE wiki_name = 'my-wiki'"
        )
        assert rows[0]["n"] == 0

    def test_session_id_defaults_to_unknown(self, wiki_env, ctx_db, monkeypatch):
        """Missing session_id in payload should fall back to 'unknown'."""
        import agentwiki.storage as storage
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "get_db", lambda: storage.get_db(ctx_db))

        from agentwiki.config import Config

        wk._op_context_inject_log(Config(), "my-wiki", {"pages_injected": ["overview.md"]})

        rows = _query_ctx_db(
            ctx_db, "SELECT session_id FROM access_events WHERE wiki_name = 'my-wiki'"
        )
        assert rows[0]["session_id"] == "unknown"

    def test_task_hint_none_when_not_provided(self, wiki_env, ctx_db, monkeypatch):
        """task_hint should be NULL when absent from payload."""
        import agentwiki.storage as storage
        import agentwiki.worker as wk

        monkeypatch.setattr(wk, "get_db", lambda: storage.get_db(ctx_db))

        from agentwiki.config import Config

        payload = {"pages_injected": ["overview.md"], "session_id": "s1"}
        wk._op_context_inject_log(Config(), "my-wiki", payload)

        rows = _query_ctx_db(
            ctx_db, "SELECT task_hint FROM access_events WHERE wiki_name = 'my-wiki'"
        )
        assert rows[0]["task_hint"] is None


# ---------------------------------------------------------------------------
# _process_item dispatch
# ---------------------------------------------------------------------------


class TestProcessItem:
    """_process_item should route each operation string to the right handler."""

    def _make_op_mock(self, monkeypatch, wk, op_name):
        called = []
        monkeypatch.setattr(wk, op_name, lambda *a, **kw: called.append(True))
        return called

    def test_routes_ingest_initial(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_ingest_initial")
        from agentwiki.config import Config

        wk._process_item(Config(), "ingest-initial", "w", {})
        assert called

    def test_routes_ingest_source(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_ingest_source")
        from agentwiki.config import Config

        wk._process_item(Config(), "ingest-source", "w", {})
        assert called

    def test_routes_ingest_session(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_ingest_session")
        from agentwiki.config import Config

        wk._process_item(Config(), "ingest-session", "w", {})
        assert called

    def test_routes_update_stale(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_update_stale")
        from agentwiki.config import Config

        wk._process_item(Config(), "update-stale", "w", {})
        assert called

    def test_routes_lint(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_lint")
        from agentwiki.config import Config

        wk._process_item(Config(), "lint", "w", {})
        assert called

    def test_routes_decay(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_decay")
        from agentwiki.config import Config

        wk._process_item(Config(), "decay", "w", {})
        assert called

    def test_routes_context_inject_log(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_context_inject_log")
        from agentwiki.config import Config

        wk._process_item(Config(), "context-inject-log", "w", {})
        assert called

    def test_routes_source_scan(self, wiki_env, monkeypatch):
        import agentwiki.worker as wk

        called = self._make_op_mock(monkeypatch, wk, "_op_source_scan")
        from agentwiki.config import Config

        wk._process_item(Config(), "source-scan", "w", {})
        assert called

    def test_unknown_operation_does_not_raise(self, wiki_env):
        """Unknown operations should log a warning, not raise."""
        import agentwiki.worker as wk
        from agentwiki.config import Config

        wk._process_item(Config(), "totally-unknown-op", "w", {})  # must not raise


# ---------------------------------------------------------------------------
# LLM handler early-return paths (pure Python — no Claude invocation)
# ---------------------------------------------------------------------------


class TestLlmHandlerEarlyReturns:
    """Verify that handlers log errors and return cleanly when required files are missing."""

    def test_ingest_initial_missing_prompt_logs_error(self, wiki_env, monkeypatch, caplog):
        """_op_ingest_initial should log error and return if prompt file is absent."""
        import agentwiki.config as cfg
        import agentwiki.worker as wk

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        from agentwiki.config import Config, WikiConfig

        config = Config(
            wikis=[
                WikiConfig(
                    name="my-wiki",
                    wiki_type="codebase",
                    template_version="codebase-v1",
                    enabled=True,
                )
            ]
        )
        # wiki-prompts dir not created → prompt_path missing
        import logging

        with caplog.at_level(logging.ERROR, logger="agentwiki.worker"):
            wk._op_ingest_initial(config, "my-wiki", {})
        assert any(
            "Missing prompt" in r.message or "missing" in r.message.lower() for r in caplog.records
        )

    def test_ingest_initial_wiki_not_in_config_logs_error(self, wiki_env, monkeypatch, caplog):
        """_op_ingest_initial should log error when wiki_name absent from config.wikis."""
        import agentwiki.config as cfg
        import agentwiki.worker as wk

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        # Create the prompt file so we get past that check
        prompt_dir = wiki_env / "wikis" / "my-wiki" / "worker-prompts"
        prompt_dir.mkdir(parents=True, exist_ok=True)
        (prompt_dir / "ingest-initial.md").write_text("hello {{wiki_name}}")

        import logging

        from agentwiki.config import Config

        with caplog.at_level(logging.ERROR, logger="agentwiki.worker"):
            wk._op_ingest_initial(Config(), "my-wiki", {})  # empty config.wikis
        assert any("not found" in r.message for r in caplog.records)

    def test_ingest_source_missing_prompt_logs_error(self, wiki_env, monkeypatch, caplog):
        """_op_ingest_source should log error if ingest-source.md is absent."""
        import agentwiki.config as cfg
        import agentwiki.worker as wk

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        import logging

        from agentwiki.config import Config

        with caplog.at_level(logging.ERROR, logger="agentwiki.worker"):
            wk._op_ingest_source(Config(), "my-wiki", {"file": "src/auth.py"})
        assert any("Missing" in r.message for r in caplog.records)

    def test_update_stale_missing_prompt_logs_error(self, wiki_env, monkeypatch, caplog):
        """_op_update_stale should log error if update-stale.md is absent."""
        import agentwiki.config as cfg
        import agentwiki.worker as wk

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        import logging

        from agentwiki.config import Config

        with caplog.at_level(logging.ERROR, logger="agentwiki.worker"):
            wk._op_update_stale(Config(), "my-wiki", {"page": "overview.md"})
        assert any("Missing" in r.message for r in caplog.records)

    def test_ingest_session_no_transcript_skips_claude(self, wiki_env, monkeypatch):
        """_op_ingest_session without transcript_path should skip _invoke_claude entirely."""
        import agentwiki.config as cfg
        import agentwiki.worker as wk

        monkeypatch.setattr(cfg, "AGENTWIKI_DIR", wiki_env)

        # Stub graph + log_event so we don't need real DB
        monkeypatch.setattr(wk, "log_event", lambda *a, **kw: None)

        invoke_called = []
        monkeypatch.setattr(wk, "_invoke_claude", lambda *a, **kw: invoke_called.append(True))

        with patch("agentwiki.graph.record_session_graph"):
            from agentwiki.config import Config

            wk._op_ingest_session(Config(), "my-wiki", {"session_id": "s1"})

        assert not invoke_called  # No transcript → no LLM call

    def test_source_scan_wiki_not_in_config_logs_error(self, wiki_env, monkeypatch, caplog):
        """_op_source_scan should log error when wiki_name absent from config."""
        import logging

        import agentwiki.worker as wk
        from agentwiki.config import Config

        with caplog.at_level(logging.ERROR, logger="agentwiki.worker"):
            wk._op_source_scan(Config(), "nonexistent-wiki", {})  # empty config.wikis
        assert any("not found" in r.message for r in caplog.records)
