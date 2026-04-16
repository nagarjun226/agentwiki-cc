"""Tests for agentwiki.lint — pure-Python lint rules."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from agentwiki.config import Config, WikiConfig, WikiSource
from agentwiki.frontmatter import PageMeta, render_page
from agentwiki.lint import (
    _check_behavioral_links,
    _check_coverage_gaps,
    _check_dead_links,
    _check_missing_overview,
    _check_orphans,
    _check_staleness,
    _check_thin_pages,
    _is_stale_by_mtime_check,
    _load_rules,
    format_lint_report,
    run_lint,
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


def make_page(
    path: str, page_type: str = "module", status: str = "current", title: str = "Test"
) -> dict:
    return {"path": path, "type": page_type, "status": status, "title": title, "pinned": False}


def write_page(pages_dir: Path, path: str, meta: PageMeta, body: str = "x " * 200) -> Path:
    page_file = pages_dir / path
    page_file.parent.mkdir(parents=True, exist_ok=True)
    page_file.write_text(render_page(meta, body))
    return page_file


# ---------------------------------------------------------------------------
# _check_missing_overview
# ---------------------------------------------------------------------------


class TestCheckMissingOverview:
    def test_no_error_below_threshold(self):
        # Fewer than min_pages_threshold pages — cold-start exemption
        pages = [make_page("module/foo.md", page_type="module")]
        issues = _check_missing_overview(pages, {})
        assert issues == []

    def test_raises_error_when_no_overview_above_threshold(self):
        # 3+ pages with no overview → error
        pages = [
            make_page("module/foo.md", page_type="module"),
            make_page("module/bar.md", page_type="module"),
            make_page("pattern/baz.md", page_type="pattern"),
        ]
        issues = _check_missing_overview(pages, {})
        assert len(issues) == 1
        assert issues[0]["rule"] == "missing_overview"
        assert issues[0]["severity"] == "error"

    def test_no_error_when_overview_present(self):
        pages = [
            make_page("overview.md", page_type="overview"),
            make_page("module/foo.md", page_type="module"),
        ]
        issues = _check_missing_overview(pages, {})
        assert issues == []

    def test_custom_threshold_respected(self):
        # With min_pages_threshold=1, a single module page should trigger error
        pages = [make_page("module/foo.md", page_type="module")]
        issues = _check_missing_overview(pages, {"missing_overview": {"min_pages_threshold": 1}})
        assert len(issues) == 1


# ---------------------------------------------------------------------------
# _check_staleness
# ---------------------------------------------------------------------------


class TestCheckStaleness:
    def test_flags_pages_with_stale_status(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta(status="stale")
        write_page(pages_dir, "module/stale.md", meta)
        pages = [make_page("module/stale.md", status="stale")]
        issues = _check_staleness(pages, pages_dir, {"staleness": {"severity": "warning"}})
        assert any(i["page"] == "module/stale.md" for i in issues)

    def test_no_issue_for_current_pages_with_fresh_source(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src = tmp_path / "stable.py"
        src.write_text("x")
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(src, (past, past))
        meta = make_meta(
            status="current",
            source_files=[str(src)],
            last_source_change="2025-01-01T00:00:00+00:00",
        )
        write_page(pages_dir, "module/fresh.md", meta)
        pages = [make_page("module/fresh.md", status="current")]
        issues = _check_staleness(pages, pages_dir, {})
        assert issues == []

    def test_flags_current_page_with_stale_mtime(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src = tmp_path / "changed.py"
        src.write_text("new code")
        # File is newer than last_source_change
        meta = make_meta(
            status="current",
            source_files=[str(src)],
            last_source_change="2020-01-01T00:00:00+00:00",
        )
        write_page(pages_dir, "module/mtime_stale.md", meta)
        pages = [make_page("module/mtime_stale.md", status="current")]
        issues = _check_staleness(pages, pages_dir, {})
        assert any(i["page"] == "module/mtime_stale.md" for i in issues)


# ---------------------------------------------------------------------------
# _is_stale_by_mtime_check
# ---------------------------------------------------------------------------


class TestIsStaleBymtimeCheck:
    def test_returns_false_no_source_files(self):
        meta = make_meta(source_files=[], last_source_change="2020-01-01T00:00:00+00:00")
        assert not _is_stale_by_mtime_check(meta)

    def test_returns_false_no_last_source_change(self):
        meta = make_meta(source_files=["/some/file.py"], last_source_change=None)
        assert not _is_stale_by_mtime_check(meta)

    def test_returns_true_for_new_file(self, tmp_path):
        src = tmp_path / "new.py"
        src.write_text("content")
        meta = make_meta(
            source_files=[str(src)],
            last_source_change="2020-01-01T00:00:00+00:00",
        )
        assert _is_stale_by_mtime_check(meta)

    def test_handles_naive_last_source_change(self, tmp_path):
        """last_source_change without timezone should be treated as UTC."""
        src = tmp_path / "f.py"
        src.write_text("x")
        past = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(src, (past, past))
        meta = make_meta(
            source_files=[str(src)],
            # naive datetime (no tz) — should still work
            last_source_change="2025-01-01T00:00:00",
        )
        # file mtime is 2020, last_source_change is 2025 → not stale
        assert not _is_stale_by_mtime_check(meta)


# ---------------------------------------------------------------------------
# _check_dead_links
# ---------------------------------------------------------------------------


class TestCheckDeadLinks:
    def test_flags_dead_link(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta(related=["module/nonexistent.md"])
        write_page(pages_dir, "overview.md", meta)
        pages = [make_page("overview.md", page_type="overview")]
        issues = _check_dead_links(pages, pages_dir, {})
        assert any(i["rule"] == "dead_links" for i in issues)

    def test_no_issue_for_valid_links(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta(related=["module/real.md"])
        write_page(pages_dir, "overview.md", meta)
        write_page(pages_dir, "module/real.md", make_meta())
        pages = [
            make_page("overview.md", page_type="overview"),
            make_page("module/real.md"),
        ]
        issues = _check_dead_links(pages, pages_dir, {})
        assert issues == []

    def test_normalizes_pages_prefix(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        # Related has "pages/" prefix — should be normalized
        meta = make_meta(related=["pages/module/real.md"])
        write_page(pages_dir, "overview.md", meta)
        write_page(pages_dir, "module/real.md", make_meta())
        pages = [
            make_page("overview.md", page_type="overview"),
            make_page("module/real.md"),
        ]
        issues = _check_dead_links(pages, pages_dir, {})
        assert issues == []


# ---------------------------------------------------------------------------
# _check_thin_pages
# ---------------------------------------------------------------------------


class TestCheckThinPages:
    def test_flags_thin_page(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta()
        write_page(pages_dir, "thin.md", meta, body="short")  # < 100 words
        pages = [make_page("thin.md")]
        issues = _check_thin_pages(pages, pages_dir, {"thin_pages": {"min_words": 100}})
        assert any(i["rule"] == "thin_pages" for i in issues)

    def test_no_issue_for_full_page(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta()
        write_page(pages_dir, "full.md", meta, body=" ".join(["word"] * 150))
        pages = [make_page("full.md")]
        issues = _check_thin_pages(pages, pages_dir, {"thin_pages": {"min_words": 100}})
        assert issues == []


# ---------------------------------------------------------------------------
# _check_orphans
# ---------------------------------------------------------------------------


class TestCheckOrphans:
    def test_flags_orphan_page(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        overview_meta = make_meta(related=[])
        write_page(pages_dir, "overview.md", overview_meta)
        module_meta = make_meta(related=[])
        write_page(pages_dir, "module/orphan.md", module_meta)
        pages = [
            make_page("overview.md", page_type="overview"),
            make_page("module/orphan.md"),
        ]
        issues = _check_orphans(pages, pages_dir, {})
        assert any(i["page"] == "module/orphan.md" for i in issues)

    def test_overview_not_orphan(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        meta = make_meta(related=[])
        write_page(pages_dir, "overview.md", meta)
        pages = [make_page("overview.md", page_type="overview")]
        issues = _check_orphans(pages, pages_dir, {})
        assert issues == []

    def test_linked_page_not_orphan(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        overview_meta = make_meta(related=["module/linked.md"])
        write_page(pages_dir, "overview.md", overview_meta)
        linked_meta = make_meta(related=[])
        write_page(pages_dir, "module/linked.md", linked_meta)
        pages = [
            make_page("overview.md", page_type="overview"),
            make_page("module/linked.md"),
        ]
        issues = _check_orphans(pages, pages_dir, {})
        orphan_issues = [i for i in issues if i["rule"] == "orphans"]
        assert not any(i["page"] == "module/linked.md" for i in orphan_issues)


# ---------------------------------------------------------------------------
# _check_coverage_gaps
# ---------------------------------------------------------------------------


class TestCheckCoverageGaps:
    def _make_config(self, source_path: str) -> Config:
        source = WikiSource(path=source_path, last_ingest=None, last_commit=None)
        wiki = WikiConfig(
            name="testwiki",
            wiki_type="codebase",
            template_version="v1",
            sources=[source],
            enabled=True,
            created_at="2025-01-01",
        )
        return Config(
            wikis=[wiki],
            half_life_days=30,
            token_budget=500,
            max_pages_in_context=8,
            model="claude-sonnet-4-5",
            ingest_model="claude-sonnet-4-5",
            hooks_registered=False,
            cron_registered=False,
            version="0.1.0",
        )

    def test_flags_uncovered_large_file(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        big_file = src_dir / "bigmodule.py"
        big_file.write_text("\n".join(["x"] * 100))  # 100 lines > min_size=50

        config = self._make_config(str(src_dir))
        pages = []
        issues = _check_coverage_gaps(
            "testwiki",
            pages,
            pages_dir,
            config,
            {"coverage_gaps": {"min_file_size": 50, "severity": "warning"}},
        )
        assert any("bigmodule.py" in i["message"] for i in issues)

    def test_skips_small_files(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        small_file = src_dir / "tiny.py"
        small_file.write_text("x\n" * 10)  # 10 lines < min_size=50

        config = self._make_config(str(src_dir))
        pages = []
        issues = _check_coverage_gaps(
            "testwiki",
            pages,
            pages_dir,
            config,
            {"coverage_gaps": {"min_file_size": 50, "severity": "warning"}},
        )
        assert not any("tiny.py" in i["message"] for i in issues)

    def test_no_issue_for_covered_files(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        src_file = src_dir / "covered.py"
        src_file.write_text("\n".join(["x"] * 100))

        # Create a page that references this source file
        meta = make_meta(source_files=[str(src_file.resolve())])
        write_page(pages_dir, "module/covered.md", meta)

        config = self._make_config(str(src_dir))
        pages = [make_page("module/covered.md")]
        issues = _check_coverage_gaps(
            "testwiki",
            pages,
            pages_dir,
            config,
            {"coverage_gaps": {"min_file_size": 50, "severity": "warning"}},
        )
        assert not any("covered.py" in i["message"] for i in issues)

    def test_skips_non_source_extensions(self, tmp_path):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        # .txt is not in SOURCE_EXTENSIONS
        txt_file = src_dir / "notes.txt"
        txt_file.write_text("\n".join(["x"] * 100))

        config = self._make_config(str(src_dir))
        issues = _check_coverage_gaps(
            "testwiki",
            [],
            pages_dir,
            config,
            {"coverage_gaps": {"min_file_size": 10, "severity": "warning"}},
        )
        assert not any("notes.txt" in i["message"] for i in issues)


# ---------------------------------------------------------------------------
# format_lint_report
# ---------------------------------------------------------------------------


class TestFormatLintReport:
    def test_no_issues(self):
        assert format_lint_report([], "testwiki") == "No issues found."

    def test_formats_issues(self):
        issues = [
            {"severity": "error", "message": "something broke"},
            {"severity": "warning", "message": "something fishy"},
        ]
        report = format_lint_report(issues, "testwiki")
        assert "[ERROR]" in report
        assert "[WARNING]" in report
        assert "something broke" in report

    def test_unknown_severity(self):
        issues = [{"severity": "info", "message": "fyi"}]
        report = format_lint_report(issues, "testwiki")
        assert "[INFO]" in report


# ---------------------------------------------------------------------------
# run_lint (integration — severity sort order)
# ---------------------------------------------------------------------------


class TestRunLintSeveritySort:
    def test_issues_sorted_by_severity(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setattr("agentwiki.lint.get_wiki_dir", lambda name: tmp_path)
        monkeypatch.setattr("agentwiki.lint.get_pages_dir", lambda name: pages_dir)
        monkeypatch.setattr(
            "agentwiki.lint.list_pages",
            lambda name: [
                {
                    "path": "module/a.md",
                    "type": "module",
                    "status": "stale",
                    "title": "A",
                    "pinned": False,
                },
            ],
        )

        # Write the stale page
        meta = make_meta(status="stale")
        write_page(pages_dir, "module/a.md", meta)

        # No lint-rules.yaml → defaults apply (missing_overview=error, staleness=warning)
        issues = run_lint("testwiki")
        severities = [i["severity"] for i in issues]
        # error must come before warning
        if "error" in severities and "warning" in severities:
            assert severities.index("error") < severities.index("warning")


# ---------------------------------------------------------------------------
# _check_behavioral_links
# ---------------------------------------------------------------------------


class TestCheckBehavioralLinks:
    def test_suggests_link_for_high_co_access(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        db_path = tmp_path / "access.db"
        monkeypatch.setenv("AGENTWIKI_DIR", str(tmp_path))

        from agentwiki.storage import get_db

        db = get_db(db_path)
        # Insert a high-weight co-access edge between a.md and b.md
        db.execute(
            """INSERT INTO co_access_edges (wiki_a, page_a, wiki_b, page_b, raw_weight, weight, session_count)
               VALUES ('testwiki', 'module/a.md', 'testwiki', 'module/b.md', 0.8, 0.8, 5)"""
        )
        db.commit()
        db.close()

        # Patch get_db in lint to use this db
        monkeypatch.setattr("agentwiki.storage.get_db", lambda path=None: get_db(db_path))

        # Write pages with no related links
        meta_a = make_meta(related=[])
        meta_b = make_meta(related=[])
        write_page(pages_dir, "module/a.md", meta_a)
        write_page(pages_dir, "module/b.md", meta_b)

        pages = [make_page("module/a.md"), make_page("module/b.md")]
        issues = _check_behavioral_links(
            "testwiki",
            pages,
            pages_dir,
            {"behavioral_link_suggestion": {"weight_threshold": 0.6, "severity": "info"}},
        )
        assert any(i["rule"] == "behavioral_link_suggestion" for i in issues)
        assert any("module/a.md" in i["message"] or "module/b.md" in i["message"] for i in issues)

    def test_no_suggestion_when_link_exists(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        db_path = tmp_path / "access.db"
        monkeypatch.setenv("AGENTWIKI_DIR", str(tmp_path))

        from agentwiki.storage import get_db

        db = get_db(db_path)
        db.execute(
            """INSERT INTO co_access_edges (wiki_a, page_a, wiki_b, page_b, raw_weight, weight, session_count)
               VALUES ('testwiki', 'module/a.md', 'testwiki', 'module/b.md', 0.8, 0.8, 5)"""
        )
        db.commit()
        db.close()

        monkeypatch.setattr("agentwiki.storage.get_db", lambda path=None: get_db(db_path))

        # Page a already links to page b
        meta_a = make_meta(related=["module/b.md"])
        meta_b = make_meta(related=[])
        write_page(pages_dir, "module/a.md", meta_a)
        write_page(pages_dir, "module/b.md", meta_b)

        pages = [make_page("module/a.md"), make_page("module/b.md")]
        issues = _check_behavioral_links(
            "testwiki",
            pages,
            pages_dir,
            {"behavioral_link_suggestion": {"weight_threshold": 0.6, "severity": "info"}},
        )
        assert not any(i["rule"] == "behavioral_link_suggestion" for i in issues)

    def test_no_suggestion_below_threshold(self, tmp_path, monkeypatch):
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        db_path = tmp_path / "access.db"
        monkeypatch.setenv("AGENTWIKI_DIR", str(tmp_path))

        from agentwiki.storage import get_db

        db = get_db(db_path)
        # Low weight co-access edge — below threshold
        db.execute(
            """INSERT INTO co_access_edges (wiki_a, page_a, wiki_b, page_b, raw_weight, weight, session_count)
               VALUES ('testwiki', 'module/a.md', 'testwiki', 'module/b.md', 0.2, 0.2, 1)"""
        )
        db.commit()
        db.close()

        monkeypatch.setattr("agentwiki.storage.get_db", lambda path=None: get_db(db_path))
        write_page(pages_dir, "module/a.md", make_meta(related=[]))
        write_page(pages_dir, "module/b.md", make_meta(related=[]))

        pages = [make_page("module/a.md"), make_page("module/b.md")]
        issues = _check_behavioral_links(
            "testwiki",
            pages,
            pages_dir,
            {"behavioral_link_suggestion": {"weight_threshold": 0.6, "severity": "info"}},
        )
        assert not any(i["rule"] == "behavioral_link_suggestion" for i in issues)


# ---------------------------------------------------------------------------
# _load_rules — lint-rules.yaml parsing
# ---------------------------------------------------------------------------


class TestLoadRules:
    def test_returns_empty_dict_when_file_missing(self, tmp_path):
        path = tmp_path / "lint-rules.yaml"
        assert _load_rules(path) == {}

    def test_returns_empty_dict_for_corrupt_yaml(self, tmp_path):
        path = tmp_path / "lint-rules.yaml"
        path.write_text(": invalid: yaml: {{{")
        result = _load_rules(path)
        assert result == {}

    def test_returns_empty_dict_for_yaml_without_rules_key(self, tmp_path):
        path = tmp_path / "lint-rules.yaml"
        path.write_text("version: 1\n")
        assert _load_rules(path) == {}

    def test_returns_rules_dict_for_valid_file(self, tmp_path):
        path = tmp_path / "lint-rules.yaml"
        path.write_text("rules:\n  staleness:\n    severity: error\n")
        result = _load_rules(path)
        assert result == {"staleness": {"severity": "error"}}

    def test_custom_severity_overrides_default(self, tmp_path, monkeypatch):
        """run_lint should use severity from lint-rules.yaml, not the hardcoded default."""
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        monkeypatch.setattr("agentwiki.lint.get_wiki_dir", lambda name: tmp_path)
        monkeypatch.setattr("agentwiki.lint.get_pages_dir", lambda name: pages_dir)
        monkeypatch.setattr(
            "agentwiki.lint.list_pages",
            lambda name: [
                {
                    "path": "module/a.md",
                    "type": "module",
                    "status": "stale",
                    "title": "A",
                    "pinned": False,
                },
            ],
        )
        write_page(pages_dir, "module/a.md", make_meta(status="stale"))
        (tmp_path / "lint-rules.yaml").write_text("rules:\n  staleness:\n    severity: error\n")
        issues = run_lint("testwiki")
        stale_issues = [i for i in issues if i["rule"] == "staleness"]
        assert stale_issues, "Expected at least one staleness issue"
        assert all(i["severity"] == "error" for i in stale_issues)

    def test_empty_rules_section_returns_empty_dict(self, tmp_path):
        path = tmp_path / "lint-rules.yaml"
        path.write_text("rules:\n")
        result = _load_rules(path)
        assert result == {}
