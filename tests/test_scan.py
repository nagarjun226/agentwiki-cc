"""Tests for agentwiki.scan — source change detection."""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from agentwiki.config import WikiConfig, WikiSource
from agentwiki.frontmatter import PageMeta, render_page
from agentwiki.scan import (
    ScanResult,
    StalePage,
    _get_changed_source_files_by_mtime,
    _get_latest_source_mtime,
    _is_stale_by_mtime,
    _walk_source_files,
    get_current_git_commit,
    is_git_repo,
    mark_page_current,
    mark_page_stale,
    scan_wiki_for_changes,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_meta(**kwargs) -> PageMeta:
    defaults = dict(
        page_type="module",
        title="Test",
        status="current",
        source_files=[],
        last_reviewed=None,
        last_source_change=None,
        related=[],
        tags=[],
        pinned=False,
        extra={},
    )
    defaults.update(kwargs)
    return PageMeta(**defaults)


# ---------------------------------------------------------------------------
# _is_stale_by_mtime
# ---------------------------------------------------------------------------


class TestIsStaleBymtime:
    def test_no_source_files_not_stale(self):
        meta = make_meta(source_files=[], last_source_change="2025-01-01T00:00:00+00:00")
        assert not _is_stale_by_mtime(meta)

    def test_no_last_source_change_not_stale(self):
        meta = make_meta(source_files=["/nonexistent/path.py"], last_source_change=None)
        assert not _is_stale_by_mtime(meta)

    def test_nonexistent_source_file_not_stale(self):
        meta = make_meta(
            source_files=["/nonexistent/path.py"],
            last_source_change="2025-01-01T00:00:00+00:00",
        )
        assert not _is_stale_by_mtime(meta)

    def test_old_source_file_not_stale(self, tmp_path):
        src = tmp_path / "old.py"
        src.write_text("# old")
        # Set mtime to past
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(src, (past, past))
        meta = make_meta(
            source_files=[str(src)],
            last_source_change="2025-01-01T00:00:00+00:00",
        )
        assert not _is_stale_by_mtime(meta)

    def test_new_source_file_is_stale(self, tmp_path):
        src = tmp_path / "new.py"
        src.write_text("# new")
        # last_source_change is far in the past
        meta = make_meta(
            source_files=[str(src)],
            last_source_change="2020-01-01T00:00:00+00:00",
        )
        assert _is_stale_by_mtime(meta)

    def test_invalid_timestamp_not_stale(self, tmp_path):
        src = tmp_path / "file.py"
        src.write_text("x")
        meta = make_meta(
            source_files=[str(src)],
            last_source_change="not-a-date",
        )
        assert not _is_stale_by_mtime(meta)


# ---------------------------------------------------------------------------
# _get_changed_source_files_by_mtime
# ---------------------------------------------------------------------------


class TestGetChangedSourceFilesByMtime:
    def test_returns_empty_when_no_source_files(self):
        meta = make_meta(source_files=[], last_source_change="2025-01-01T00:00:00+00:00")
        assert _get_changed_source_files_by_mtime(meta) == []

    def test_returns_changed_files(self, tmp_path):
        src1 = tmp_path / "changed.py"
        src1.write_text("new")
        src2 = tmp_path / "old.py"
        src2.write_text("old")
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(src2, (past, past))

        meta = make_meta(
            source_files=[str(src1), str(src2)],
            last_source_change="2020-01-01T00:00:00+00:00",
        )
        changed = _get_changed_source_files_by_mtime(meta)
        # src1 is newer than 2020, src2 mtime is exactly 2020-01-01 so equal, not newer
        assert str(src1) in changed
        assert str(src2) not in changed


# ---------------------------------------------------------------------------
# _walk_source_files
# ---------------------------------------------------------------------------


class TestWalkSourceFiles:
    def test_finds_source_files(self, tmp_path):
        (tmp_path / "main.py").write_text("x")
        (tmp_path / "utils.ts").write_text("x")
        (tmp_path / "README.txt").write_text("x")  # not in SOURCE_EXTENSIONS
        files = _walk_source_files(tmp_path)
        names = {f.name for f in files}
        assert "main.py" in names
        assert "utils.ts" in names
        assert "README.txt" not in names

    def test_skips_skip_dirs(self, tmp_path):
        for skip_dir in ["node_modules", "__pycache__", ".git"]:
            d = tmp_path / skip_dir
            d.mkdir()
            (d / "hidden.py").write_text("x")
        (tmp_path / "visible.py").write_text("x")
        files = _walk_source_files(tmp_path)
        names = {f.name for f in files}
        assert "visible.py" in names
        assert "hidden.py" not in names

    def test_skips_dot_dirs(self, tmp_path):
        dot_dir = tmp_path / ".hidden"
        dot_dir.mkdir()
        (dot_dir / "secret.py").write_text("x")
        (tmp_path / "public.py").write_text("x")
        files = _walk_source_files(tmp_path)
        names = {f.name for f in files}
        assert "public.py" in names
        assert "secret.py" not in names

    def test_walks_subdirs(self, tmp_path):
        sub = tmp_path / "subdir"
        sub.mkdir()
        (sub / "deep.py").write_text("x")
        files = _walk_source_files(tmp_path)
        assert any(f.name == "deep.py" for f in files)


# ---------------------------------------------------------------------------
# _get_latest_source_mtime
# ---------------------------------------------------------------------------


class TestGetLatestSourceMtime:
    def test_returns_none_for_empty(self):
        assert _get_latest_source_mtime([]) is None

    def test_returns_none_for_nonexistent(self):
        assert _get_latest_source_mtime(["/does/not/exist.py"]) is None

    def test_returns_latest(self, tmp_path):
        old = tmp_path / "old.py"
        new = tmp_path / "new.py"
        old.write_text("old")
        new.write_text("new")
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(old, (past, past))
        # new.py has current mtime (much newer)
        result = _get_latest_source_mtime([str(old), str(new)])
        assert result is not None
        # should be new.py's mtime, which is > 2020
        ts = datetime.fromisoformat(result)
        assert ts.year > 2020


# ---------------------------------------------------------------------------
# mark_page_stale / mark_page_current
# ---------------------------------------------------------------------------


class TestMarkPageStatus:
    def _write_page(self, pages_dir: Path, page_path: str, meta: PageMeta, body: str = "content"):
        page_file = pages_dir / page_path
        page_file.parent.mkdir(parents=True, exist_ok=True)
        page_file.write_text(render_page(meta, body))
        return page_file

    def test_mark_page_stale(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setenv("AGENTWIKI_DIR", str(tmp_path))

        # write current page
        monkeypatch.setattr(
            "agentwiki.scan.get_pages_dir",
            lambda name: pages_dir,
        )
        meta = make_meta(status="current")
        page_file = self._write_page(pages_dir, "module/foo.md", meta)

        mark_page_stale("testwiki", "module/foo.md", ["/src/foo.py"])
        from agentwiki.frontmatter import parse_page_file

        updated_meta, _ = parse_page_file(page_file)
        assert updated_meta.status == "stale"

    def test_mark_page_stale_idempotent(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)
        meta = make_meta(status="stale")
        page_file = self._write_page(pages_dir, "overview.md", meta)
        mtime_before = page_file.stat().st_mtime
        time.sleep(0.05)
        mark_page_stale("testwiki", "overview.md", [])
        # File should not be rewritten if already stale
        mtime_after = page_file.stat().st_mtime
        assert mtime_after == mtime_before  # unchanged

    def test_mark_page_current(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)
        src = tmp_path / "src.py"
        src.write_text("code")
        meta = make_meta(status="stale", source_files=[str(src)])
        page_file = self._write_page(pages_dir, "module/bar.md", meta)

        mark_page_current("testwiki", "module/bar.md")
        from agentwiki.frontmatter import parse_page_file

        updated_meta, _ = parse_page_file(page_file)
        assert updated_meta.status == "current"
        assert updated_meta.last_reviewed is not None
        assert updated_meta.last_source_change is not None

    def test_mark_page_current_nonexistent(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)
        # Should not raise
        mark_page_current("testwiki", "does/not/exist.md")


# ---------------------------------------------------------------------------
# is_git_repo / get_current_git_commit
# ---------------------------------------------------------------------------


class TestGitHelpers:
    def test_is_git_repo_false_for_plain_dir(self, tmp_path):
        assert not is_git_repo(tmp_path)

    def test_is_git_repo_true_for_git_dir(self, tmp_path):
        subprocess.run(["git", "init", str(tmp_path)], capture_output=True)
        assert is_git_repo(tmp_path)

    def test_get_current_git_commit_none_for_plain_dir(self, tmp_path):
        assert get_current_git_commit(tmp_path) is None

    def test_get_current_git_commit_returns_sha(self, tmp_path):
        subprocess.run(["git", "init", str(tmp_path)], capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, capture_output=True)
        (tmp_path / "f.txt").write_text("x")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)
        sha = get_current_git_commit(tmp_path)
        assert sha is not None
        assert len(sha) == 40


# ---------------------------------------------------------------------------
# StalePage / ScanResult
# ---------------------------------------------------------------------------


class TestScanDataClasses:
    def test_stale_page_to_dict(self):
        sp = StalePage("module/foo.md", ["/src/foo.py"])
        d = sp.to_dict()
        assert d["page_path"] == "module/foo.md"
        assert d["changed_files"] == ["/src/foo.py"]

    def test_scan_result_has_changes_empty(self):
        r = ScanResult(wiki_name="test")
        assert not r.has_changes

    def test_scan_result_has_changes_with_stale(self):
        r = ScanResult(wiki_name="test")
        r.stale_pages.append(StalePage("overview.md", []))
        assert r.has_changes

    def test_scan_result_has_changes_with_uncovered(self):
        r = ScanResult(wiki_name="test")
        r.uncovered_files.append(Path("/src/new.py"))
        assert r.has_changes

    def test_scan_result_summary_empty(self):
        r = ScanResult(wiki_name="test")
        assert r.summary() == "No changes detected."

    def test_scan_result_summary_stale(self):
        r = ScanResult(wiki_name="test")
        r.stale_pages.append(StalePage("overview.md", []))
        r.stale_pages.append(StalePage("module/foo.md", []))
        assert "2 stale page(s)" in r.summary()

    def test_scan_result_summary_uncovered(self):
        r = ScanResult(wiki_name="test")
        r.uncovered_files.append(Path("/src/a.py"))
        r.uncovered_files.append(Path("/src/b.py"))
        assert "2 uncovered file(s)" in r.summary()


# ---------------------------------------------------------------------------
# scan_wiki_for_changes (integration-style with real filesystem)
# ---------------------------------------------------------------------------


class TestScanWikiForChanges:
    def _setup_wiki(self, tmp_path, agentwiki_env, monkeypatch):
        """Create minimal wiki structure and patch AGENTWIKI_DIR."""
        monkeypatch.setenv("AGENTWIKI_DIR", str(agentwiki_env))
        pages_dir = agentwiki_env / "wikis" / "testwiki" / "pages"
        pages_dir.mkdir(parents=True)
        return pages_dir

    def test_no_source_dir_no_changes(self, tmp_path, monkeypatch):
        """If source path doesn't exist, no changes detected."""
        agentwiki = tmp_path / "aw"
        pages_dir = self._setup_wiki(tmp_path, agentwiki, monkeypatch)
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)
        monkeypatch.setattr("agentwiki.scan.list_pages", lambda name: [])

        source = WikiSource(path=str(tmp_path / "nonexistent"), last_ingest=None, last_commit=None)
        wiki_cfg = WikiConfig(
            name="testwiki",
            wiki_type="codebase",
            template_version="v1",
            sources=[source],
            enabled=True,
            created_at="2025-01-01",
        )
        result = scan_wiki_for_changes("testwiki", wiki_cfg)
        assert not result.has_changes

    def test_detects_stale_by_mtime(self, tmp_path, monkeypatch):
        """Pages with source files newer than last_source_change are marked stale."""
        agentwiki = tmp_path / "aw"
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        src_file = src_dir / "main.py"
        src_file.write_text("# code")

        pages_dir = self._setup_wiki(tmp_path, agentwiki, monkeypatch)
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)

        pages = [
            {
                "path": "module/main.md",
                "type": "module",
                "status": "current",
                "title": "Main",
                "pinned": False,
            }
        ]
        monkeypatch.setattr("agentwiki.scan.list_pages", lambda name: pages)

        # Write page file with old last_source_change
        page_file = pages_dir / "module" / "main.md"
        page_file.parent.mkdir(parents=True)
        meta = make_meta(
            status="current",
            source_files=[str(src_file)],
            last_source_change="2020-01-01T00:00:00+00:00",
        )
        page_file.write_text(render_page(meta, "content"))

        source = WikiSource(path=str(src_dir), last_ingest=None, last_commit=None)
        wiki_cfg = WikiConfig(
            name="testwiki",
            wiki_type="codebase",
            template_version="v1",
            sources=[source],
            enabled=True,
            created_at="2025-01-01",
        )
        result = scan_wiki_for_changes("testwiki", wiki_cfg)
        assert result.has_changes
        assert any(sp.page_path == "module/main.md" for sp in result.stale_pages)

    def test_no_change_when_source_unchanged(self, tmp_path, monkeypatch):
        """Pages with source files not newer than last_source_change are not stale."""
        agentwiki = tmp_path / "aw"
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        src_file = src_dir / "stable.py"
        src_file.write_text("# stable")
        # Set mtime to past
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(src_file, (past, past))

        pages_dir = self._setup_wiki(tmp_path, agentwiki, monkeypatch)
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)

        pages = [
            {
                "path": "module/stable.md",
                "type": "module",
                "status": "current",
                "title": "Stable",
                "pinned": False,
            }
        ]
        monkeypatch.setattr("agentwiki.scan.list_pages", lambda name: pages)

        page_file = pages_dir / "module" / "stable.md"
        page_file.parent.mkdir(parents=True)
        meta = make_meta(
            status="current",
            source_files=[str(src_file)],
            last_source_change="2025-01-01T00:00:00+00:00",  # newer than file mtime
        )
        page_file.write_text(render_page(meta, "content"))

        source = WikiSource(path=str(src_dir), last_ingest=None, last_commit=None)
        wiki_cfg = WikiConfig(
            name="testwiki",
            wiki_type="codebase",
            template_version="v1",
            sources=[source],
            enabled=True,
            created_at="2025-01-01",
        )
        result = scan_wiki_for_changes("testwiki", wiki_cfg)
        # stable.md should not be in stale_pages
        assert not any(sp.page_path == "module/stable.md" for sp in result.stale_pages)

    def test_uncovered_files_detected(self, tmp_path, monkeypatch):
        """Source files with no corresponding wiki page appear in uncovered_files."""
        agentwiki = tmp_path / "aw"
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "uncovered.py").write_text("x")

        pages_dir = self._setup_wiki(tmp_path, agentwiki, monkeypatch)
        monkeypatch.setattr("agentwiki.scan.get_pages_dir", lambda name: pages_dir)
        # No pages → no coverage
        monkeypatch.setattr("agentwiki.scan.list_pages", lambda name: [])

        source = WikiSource(path=str(src_dir), last_ingest=None, last_commit=None)
        wiki_cfg = WikiConfig(
            name="testwiki",
            wiki_type="codebase",
            template_version="v1",
            sources=[source],
            enabled=True,
            created_at="2025-01-01",
        )
        result = scan_wiki_for_changes("testwiki", wiki_cfg)
        assert any(f.name == "uncovered.py" for f in result.uncovered_files)
