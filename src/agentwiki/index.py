"""Wiki index management — reads/writes index.md and log.md.

index.md: catalog of all pages, grouped by type.
log.md: append-only activity log.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .config import get_wiki_dir
from .frontmatter import PageMeta, parse_page_file


def rebuild_index(wiki_name: str) -> str:
    """Scan pages/ directory and rebuild index.md. Returns the new content."""
    pages_dir = get_wiki_dir(wiki_name) / "pages"
    if not pages_dir.exists():
        return f"# Index — {wiki_name}\n\n*(no pages yet)*\n"

    # Group pages by type
    by_type: dict[str, list[tuple[str, str, str]]] = {}  # type -> [(rel_path, title, status)]

    for md_file in sorted(pages_dir.rglob("*.md")):
        rel_path = md_file.relative_to(get_wiki_dir(wiki_name) / "pages")
        rel_str = str(rel_path)
        try:
            meta, body = parse_page_file(md_file)
        except Exception:
            continue
        title = meta.title or rel_str
        ptype = meta.page_type or "other"
        status = meta.status or "current"
        by_type.setdefault(ptype, []).append((rel_str, title, status))

    # Type display order matching the spec
    type_order = ["overview", "module", "pattern", "invariant", "decision", "gotcha", "runbook"]
    all_types = type_order + sorted(t for t in by_type if t not in type_order)

    lines = [f"# Index — {wiki_name}", ""]
    for ptype in all_types:
        if ptype not in by_type:
            continue
        lines.append(
            f"## {ptype.capitalize()}s" if not ptype.endswith("s") else f"## {ptype.capitalize()}"
        )
        for rel_str, title, status in by_type[ptype]:
            stale_marker = " ⚠" if status == "stale" else ""
            lines.append(f"- [{rel_str}](pages/{rel_str}) — {title}{stale_marker}")
        lines.append("")

    return "\n".join(lines)


def write_index(wiki_name: str) -> None:
    """Rebuild and write index.md for a wiki."""
    wiki_dir = get_wiki_dir(wiki_name)
    content = rebuild_index(wiki_name)
    (wiki_dir / "index.md").write_text(content)


def read_index(wiki_name: str) -> str:
    """Read the current index.md, or return empty string."""
    idx = get_wiki_dir(wiki_name) / "index.md"
    return idx.read_text() if idx.exists() else ""


def log_event(wiki_name: str, operation: str, detail: str) -> None:
    """Append an entry to log.md.

    Format: ## [YYYY-MM-DD HH:MM] <operation> | <wiki_name>
    <detail>
    """
    wiki_dir = get_wiki_dir(wiki_name)
    wiki_dir.mkdir(parents=True, exist_ok=True)
    log_path = wiki_dir / "log.md"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    entry = f"\n## [{now}] {operation} | {wiki_name}\n{detail}\n"
    with open(log_path, "a") as f:
        f.write(entry)


def read_log_tail(wiki_name: str, n: int = 5) -> str:
    """Read the last n entries from log.md."""
    log_path = get_wiki_dir(wiki_name) / "log.md"
    if not log_path.exists():
        return ""
    content = log_path.read_text()
    # Split on entry headers
    entries = [e for e in content.split("\n## [") if e.strip()]
    tail = entries[-n:] if len(entries) > n else entries
    return "\n## [".join(tail)


def list_pages(wiki_name: str, page_type: str | None = None) -> list[dict[str, Any]]:
    """List all pages in a wiki, optionally filtered by type.

    Returns list of {path, title, type, status, pinned}.
    """
    pages_dir = get_wiki_dir(wiki_name) / "pages"
    if not pages_dir.exists():
        return []

    results = []
    for md_file in sorted(pages_dir.rglob("*.md")):
        rel_path = str(md_file.relative_to(pages_dir))
        try:
            meta, _ = parse_page_file(md_file)
        except Exception:
            meta = PageMeta()
        if page_type and meta.page_type != page_type:
            continue
        results.append(
            {
                "path": rel_path,
                "title": meta.title or rel_path,
                "type": meta.page_type,
                "status": meta.status,
                "pinned": meta.pinned,
                "tags": meta.tags,
            }
        )
    return results


def get_page_count(wiki_name: str) -> int:
    """Count pages in a wiki."""
    pages_dir = get_wiki_dir(wiki_name) / "pages"
    if not pages_dir.exists():
        return 0
    return sum(1 for _ in pages_dir.rglob("*.md"))


def find_stale_pages(wiki_name: str) -> list[dict[str, Any]]:
    """Return pages with status=stale."""
    return [p for p in list_pages(wiki_name) if p["status"] == "stale"]
