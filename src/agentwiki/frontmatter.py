"""Frontmatter parsing for wiki pages.

Wiki pages use YAML frontmatter delimited by ---.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?(.*)", re.DOTALL)


@dataclass
class PageMeta:
    """Parsed frontmatter from a wiki page."""

    page_type: str = "unknown"
    title: str = ""
    status: str = "current"  # current | stale | unverified | archived
    source_files: list[str] = field(default_factory=list)
    last_reviewed: str | None = None
    last_source_change: str | None = None
    related: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    # Any extra fields from the YAML
    extra: dict[str, Any] = field(default_factory=dict)


def parse_page(text: str) -> tuple[PageMeta, str]:
    """Parse frontmatter + body from a wiki page. Returns (meta, body)."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return PageMeta(), text

    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return PageMeta(), text

    known_keys = {
        "type",
        "title",
        "status",
        "source_files",
        "last_reviewed",
        "last_source_change",
        "related",
        "tags",
        "pinned",
    }
    extra = {k: v for k, v in data.items() if k not in known_keys}

    meta = PageMeta(
        page_type=data.get("type") or data.get("page_type", "unknown"),
        title=data.get("title", ""),
        status=data.get("status", "current"),
        source_files=data.get("source_files") or [],
        last_reviewed=data.get("last_reviewed"),
        last_source_change=data.get("last_source_change"),
        related=data.get("related") or [],
        tags=data.get("tags") or [],
        pinned=data.get("pinned", False),
        extra=extra,
    )
    body = m.group(2).strip()
    return meta, body


def parse_page_file(path: Path) -> tuple[PageMeta, str]:
    """Read a page file and parse its frontmatter."""
    return parse_page(path.read_text())


def render_frontmatter(meta: PageMeta) -> str:
    """Render a PageMeta back to YAML frontmatter block."""
    data: dict[str, Any] = {
        "type": meta.page_type,
        "title": meta.title,
        "status": meta.status,
    }
    if meta.source_files:
        data["source_files"] = meta.source_files
    if meta.last_reviewed:
        data["last_reviewed"] = meta.last_reviewed
    if meta.last_source_change:
        data["last_source_change"] = meta.last_source_change
    if meta.related:
        data["related"] = meta.related
    if meta.tags:
        data["tags"] = meta.tags
    if meta.pinned:
        data["pinned"] = True
    data.update(meta.extra)
    return "---\n" + yaml.dump(data, default_flow_style=False).rstrip() + "\n---\n"


def render_page(meta: PageMeta, body: str) -> str:
    """Render a full wiki page (frontmatter + body)."""
    return render_frontmatter(meta) + "\n" + body.strip() + "\n"


def count_words(body: str) -> int:
    return len(body.split())


def extract_title_from_body(body: str) -> str:
    """Extract first H1 or H2 from body as fallback title."""
    for line in body.splitlines():
        if line.startswith("## ") or line.startswith("# "):
            return line.lstrip("#").strip()
    return ""
