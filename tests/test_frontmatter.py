"""Tests for frontmatter.py — YAML frontmatter parsing and rendering."""

from agentwiki.frontmatter import (
    PageMeta,
    count_words,
    extract_title_from_body,
    parse_page,
    render_frontmatter,
    render_page,
)

SAMPLE_PAGE = """\
---
type: module
title: "Drain Module"
status: current
source_files:
  - src/agentaudit/drain.py
last_reviewed: "2026-04-14"
related:
  - patterns/spool-and-drain.md
  - invariants/hook-always-exits-0.md
tags: [drain, spool, concurrency]
pinned: false
---

## Responsibility
Handles the spool-and-drain pattern.

## Public Interface
`DrainWorker.run()` — main entry point.
"""


class TestParsePage:
    def test_parse_full_frontmatter(self):
        meta, body = parse_page(SAMPLE_PAGE)
        assert meta.page_type == "module"
        assert meta.title == "Drain Module"
        assert meta.status == "current"
        assert meta.source_files == ["src/agentaudit/drain.py"]
        assert meta.last_reviewed == "2026-04-14"
        assert "patterns/spool-and-drain.md" in meta.related
        assert "drain" in meta.tags
        assert meta.pinned is False

    def test_parse_body(self):
        meta, body = parse_page(SAMPLE_PAGE)
        assert "## Responsibility" in body
        assert "DrainWorker.run()" in body

    def test_parse_no_frontmatter(self):
        meta, body = parse_page("Just a plain text page.\n\nNo YAML here.")
        assert meta.page_type == "unknown"
        assert "Just a plain text page." in body

    def test_parse_empty_frontmatter(self):
        text = "---\n---\n\nBody here."
        meta, body = parse_page(text)
        assert meta.title == ""
        assert "Body here." in body

    def test_parse_defaults(self):
        text = "---\ntype: gotcha\ntitle: My Gotcha\n---\n\nBody."
        meta, body = parse_page(text)
        assert meta.status == "current"
        assert meta.related == []
        assert meta.tags == []
        assert meta.pinned is False

    def test_parse_stale_status(self):
        text = "---\ntype: module\ntitle: Old Module\nstatus: stale\n---\nBody."
        meta, body = parse_page(text)
        assert meta.status == "stale"

    def test_parse_corrupt_yaml_returns_defaults(self):
        text = "---\n: : : invalid yaml\n---\nBody."
        meta, body = parse_page(text)
        assert meta.page_type == "unknown"

    def test_parse_page_type_alias(self):
        """page_type: key (legacy/generic-v1 templates) works as alias for type:."""
        text = "---\npage_type: concept\ntitle: My Concept\n---\nBody."
        meta, body = parse_page(text)
        assert meta.page_type == "concept"

    def test_parse_type_takes_precedence_over_page_type(self):
        """type: key takes precedence over page_type: if both present."""
        text = "---\ntype: decision\npage_type: concept\ntitle: T\n---\nBody."
        meta, body = parse_page(text)
        assert meta.page_type == "decision"


class TestRenderPage:
    def test_roundtrip(self):
        meta, body = parse_page(SAMPLE_PAGE)
        rendered = render_page(meta, body)
        meta2, body2 = parse_page(rendered)
        assert meta2.page_type == meta.page_type
        assert meta2.title == meta.title
        assert meta2.status == meta.status
        assert meta2.related == meta.related
        assert meta2.tags == meta.tags
        assert body2.strip() == body.strip()

    def test_render_includes_all_fields(self):
        meta = PageMeta(
            page_type="module",
            title="Test Module",
            status="current",
            source_files=["src/test.py"],
            related=["other/page.md"],
            tags=["test"],
            pinned=True,
        )
        rendered = render_frontmatter(meta)
        assert "type: module" in rendered
        assert "title: Test Module" in rendered
        assert "src/test.py" in rendered
        assert "other/page.md" in rendered
        assert "pinned: true" in rendered

    def test_render_omits_empty_fields(self):
        meta = PageMeta(page_type="gotcha", title="Trap", status="current")
        rendered = render_frontmatter(meta)
        assert "related:" not in rendered
        assert "tags:" not in rendered
        assert "source_files:" not in rendered


class TestHelpers:
    def test_count_words(self):
        assert count_words("one two three") == 3
        assert count_words("") == 0
        assert count_words("   ") == 0
        body = "word " * 50
        assert count_words(body) == 50

    def test_extract_title_from_h2(self):
        body = "## The Trap\nSome content."
        assert extract_title_from_body(body) == "The Trap"

    def test_extract_title_from_h1(self):
        body = "# System Overview\nSome content."
        assert extract_title_from_body(body) == "System Overview"

    def test_extract_title_no_header(self):
        body = "No header here."
        assert extract_title_from_body(body) == ""
