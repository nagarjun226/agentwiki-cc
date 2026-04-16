"""Tests for index.py — rebuild_index, write_index, log_event, list_pages."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest


@pytest.fixture
def wiki_env(tmp_path, monkeypatch):
    import agentwiki.config as cfg

    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")
    return tmp_path


def _make_wiki(wiki_env: Path, name: str = "test-wiki") -> Path:
    """Create a minimal wiki directory structure."""
    wiki_dir = wiki_env / "wikis" / name
    (wiki_dir / "pages").mkdir(parents=True)
    return wiki_dir


def _write_page(wiki_dir: Path, rel_path: str, content: str) -> Path:
    page = wiki_dir / "pages" / rel_path
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(content)
    return page


OVERVIEW = textwrap.dedent("""\
    ---
    type: overview
    title: Project Overview
    status: current
    tags: []
    pinned: false
    ---

    Overview body.
""")

MODULE = textwrap.dedent("""\
    ---
    type: module
    title: Auth Module
    status: current
    tags: [auth]
    pinned: false
    ---

    Auth body.
""")

STALE_PAGE = textwrap.dedent("""\
    ---
    type: gotcha
    title: Stale Gotcha
    status: stale
    tags: []
    pinned: false
    ---

    Body.
""")


# ---------------------------------------------------------------------------
# rebuild_index
# ---------------------------------------------------------------------------


class TestRebuildIndex:
    def test_empty_wiki_returns_index_header(self, wiki_env):
        _make_wiki(wiki_env, "my-wiki")
        from agentwiki.index import rebuild_index

        content = rebuild_index("my-wiki")
        assert "# Index" in content
        assert "my-wiki" in content

    def test_missing_pages_dir_returns_no_pages_message(self, wiki_env):
        # Wiki dir exists but pages/ subdir doesn't
        (wiki_env / "wikis" / "my-wiki").mkdir(parents=True)
        from agentwiki.index import rebuild_index

        content = rebuild_index("my-wiki")
        assert "no pages yet" in content

    def test_pages_appear_grouped_by_type(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)
        _write_page(wiki_dir, "modules/auth.md", MODULE)

        from agentwiki.index import rebuild_index

        content = rebuild_index("my-wiki")
        assert "Project Overview" in content
        assert "Auth Module" in content
        # Overview section appears before module section
        assert content.index("Overview") < content.index("Module")

    def test_stale_page_gets_warning_marker(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "gotchas/old.md", STALE_PAGE)

        from agentwiki.index import rebuild_index

        content = rebuild_index("my-wiki")
        assert "⚠" in content

    def test_malformed_page_is_skipped(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        # Write a page with no frontmatter
        (wiki_dir / "pages" / "bad.md").write_text("not a valid page\n---\nno yaml\n")
        _write_page(wiki_dir, "overview.md", OVERVIEW)

        from agentwiki.index import rebuild_index

        content = rebuild_index("my-wiki")
        # Good page still shows up; bad page may show under "other" or be skipped
        assert "Project Overview" in content


# ---------------------------------------------------------------------------
# write_index
# ---------------------------------------------------------------------------


class TestWriteIndex:
    def test_creates_index_md(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)

        from agentwiki.index import write_index

        write_index("my-wiki")
        assert (wiki_dir / "index.md").exists()
        assert "Project Overview" in (wiki_dir / "index.md").read_text()


# ---------------------------------------------------------------------------
# log_event
# ---------------------------------------------------------------------------


class TestLogEvent:
    def test_appends_to_log(self, wiki_env):
        _make_wiki(wiki_env, "my-wiki")
        from agentwiki.index import log_event

        log_event("my-wiki", "ingest-initial", "Initial ingest done.")
        log_event("my-wiki", "update-stale", "Updated auth.md")

        wiki_dir = wiki_env / "wikis" / "my-wiki"
        log_text = (wiki_dir / "log.md").read_text()
        assert "ingest-initial" in log_text
        assert "update-stale" in log_text
        assert "Initial ingest done." in log_text

    def test_creates_wiki_dir_if_missing(self, wiki_env):
        """log_event should create the wiki dir if it doesn't exist."""
        from agentwiki.index import log_event

        log_event("brand-new-wiki", "test-op", "Testing.")
        log_path = wiki_env / "wikis" / "brand-new-wiki" / "log.md"
        assert log_path.exists()


# ---------------------------------------------------------------------------
# list_pages
# ---------------------------------------------------------------------------


class TestListPages:
    def test_returns_empty_for_missing_wiki(self, wiki_env):
        from agentwiki.index import list_pages

        assert list_pages("nonexistent") == []

    def test_returns_all_pages(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)
        _write_page(wiki_dir, "modules/auth.md", MODULE)

        from agentwiki.index import list_pages

        pages = list_pages("my-wiki")
        assert len(pages) == 2
        paths = {p["path"] for p in pages}
        assert "overview.md" in paths
        assert "modules/auth.md" in paths

    def test_filter_by_type(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)
        _write_page(wiki_dir, "modules/auth.md", MODULE)

        from agentwiki.index import list_pages

        modules = list_pages("my-wiki", page_type="module")
        assert len(modules) == 1
        assert modules[0]["path"] == "modules/auth.md"

    def test_page_metadata_correct(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)

        from agentwiki.index import list_pages

        pages = list_pages("my-wiki")
        p = pages[0]
        assert p["title"] == "Project Overview"
        assert p["type"] == "overview"
        assert p["status"] == "current"
        assert p["pinned"] is False


# ---------------------------------------------------------------------------
# get_page_count
# ---------------------------------------------------------------------------


class TestGetPageCount:
    def test_returns_zero_for_empty_wiki(self, wiki_env):
        _make_wiki(wiki_env, "my-wiki")
        from agentwiki.index import get_page_count

        assert get_page_count("my-wiki") == 0

    def test_returns_zero_for_missing_wiki(self, wiki_env):
        from agentwiki.index import get_page_count

        assert get_page_count("nonexistent") == 0

    def test_counts_all_pages(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "my-wiki")
        _write_page(wiki_dir, "overview.md", OVERVIEW)
        _write_page(wiki_dir, "modules/auth.md", MODULE)
        _write_page(wiki_dir, "gotchas/old.md", STALE_PAGE)

        from agentwiki.index import get_page_count

        assert get_page_count("my-wiki") == 3
