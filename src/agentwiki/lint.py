"""Lint rules for AgentWiki-CC — pure Python, no LLM required.

Runs checks defined in lint-rules.yaml against the wiki's pages.
All lint checks are offline-safe (no LLM, no network).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .config import Config, get_pages_dir, get_wiki_dir
from .frontmatter import PageMeta, count_words, parse_page_file
from .index import list_pages
from .scan import SKIP_DIRS, SOURCE_EXTENSIONS


def run_lint(wiki_name: str, config: Config | None = None) -> list[dict[str, Any]]:
    """Run all enabled lint rules. Returns list of issues sorted by severity."""
    wiki_dir = get_wiki_dir(wiki_name)
    rules_path = wiki_dir / "lint-rules.yaml"
    rules = _load_rules(rules_path)
    pages = list_pages(wiki_name)
    pages_dir = get_pages_dir(wiki_name)

    issues = []

    if rules.get("missing_overview", {}).get("enabled", True):
        issues.extend(_check_missing_overview(pages, rules))

    if rules.get("staleness", {}).get("enabled", True):
        issues.extend(_check_staleness(pages, pages_dir, rules))

    if rules.get("dead_links", {}).get("enabled", True):
        issues.extend(_check_dead_links(pages, pages_dir, rules))

    if rules.get("thin_pages", {}).get("enabled", True):
        issues.extend(_check_thin_pages(pages, pages_dir, rules))

    if rules.get("orphans", {}).get("enabled", True):
        issues.extend(_check_orphans(pages, pages_dir, rules))

    if rules.get("coverage_gaps", {}).get("enabled", True) and config is not None:
        issues.extend(_check_coverage_gaps(wiki_name, pages, pages_dir, config, rules))

    if rules.get("high_weight_stale", {}).get("enabled", True):
        issues.extend(_check_high_weight_stale(wiki_name, pages, pages_dir, rules))

    if rules.get("behavioral_link_suggestion", {}).get("enabled", True):
        issues.extend(_check_behavioral_links(wiki_name, pages, pages_dir, rules))

    # Sort by severity: error > warning > info
    _sev_order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: _sev_order.get(i.get("severity", "info"), 3))

    return issues


def _load_rules(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text())
        return (data or {}).get("rules") or {}
    except Exception:
        return {}


def _check_missing_overview(
    pages: list[dict[str, Any]], rules: dict[str, Any]
) -> list[dict[str, Any]]:
    # Skip on empty or near-empty wikis — the worker hasn't had a chance to
    # create an overview yet.
    min_pages = rules.get("missing_overview", {}).get("min_pages_threshold", 3)
    if len(pages) < min_pages:
        return []
    has_overview = any(p["type"] == "overview" for p in pages)
    if not has_overview:
        return [
            {
                "rule": "missing_overview",
                "severity": "error",
                "message": "No overview page found. Create a page with type: overview.",
            }
        ]
    return []


def _check_staleness(
    pages: list[dict[str, Any]], pages_dir: Path, rules: dict[str, Any]
) -> list[dict[str, Any]]:
    """Flag pages with status: stale OR where source files are newer than last_source_change."""
    issues = []
    sev = rules.get("staleness", {}).get("severity", "warning")

    for p in pages:
        if p["status"] == "stale":
            issues.append(
                {
                    "rule": "staleness",
                    "severity": sev,
                    "page": p["path"],
                    "message": f"Stale: {p['path']} (status: stale)",
                }
            )
            continue

        # Check mtime even if status isn't stale yet (catches un-marked stale pages)
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue

        if _is_stale_by_mtime_check(meta):
            issues.append(
                {
                    "rule": "staleness",
                    "severity": sev,
                    "page": p["path"],
                    "message": f"Stale: {p['path']} (source files changed since last review)",
                }
            )

    return issues


def _is_stale_by_mtime_check(meta: PageMeta) -> bool:
    """Return True if any source file is newer than last_source_change."""
    if not meta.source_files or not meta.last_source_change:
        return False
    try:
        last_ts = datetime.fromisoformat(str(meta.last_source_change).replace("Z", "+00:00"))
        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return False
    for sf in meta.source_files:
        sf_path = Path(sf).expanduser()
        if not sf_path.exists():
            continue
        mtime = datetime.fromtimestamp(sf_path.stat().st_mtime, tz=timezone.utc)
        if mtime > last_ts:
            return True
    return False


def _check_dead_links(
    pages: list[dict[str, Any]], pages_dir: Path, rules: dict[str, Any]
) -> list[dict[str, Any]]:
    issues = []
    page_set = {p["path"] for p in pages}
    sev = rules.get("dead_links", {}).get("severity", "error")

    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for related in meta.related:
            # Normalize: strip leading "pages/" prefix if present
            target = related.removeprefix("pages/")
            if target not in page_set:
                issues.append(
                    {
                        "rule": "dead_links",
                        "severity": sev,
                        "page": p["path"],
                        "message": f"Dead link in {p['path']}: {related}",
                    }
                )
    return issues


def _check_thin_pages(
    pages: list[dict[str, Any]], pages_dir: Path, rules: dict[str, Any]
) -> list[dict[str, Any]]:
    min_words = rules.get("thin_pages", {}).get("min_words", 100)
    sev = rules.get("thin_pages", {}).get("severity", "info")
    issues = []
    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            _, body = parse_page_file(page_file)
        except Exception:
            continue
        words = count_words(body)
        if words < min_words:
            issues.append(
                {
                    "rule": "thin_pages",
                    "severity": sev,
                    "page": p["path"],
                    "message": f"Thin page ({words} words < {min_words}): {p['path']}",
                }
            )
    return issues


def _check_orphans(
    pages: list[dict[str, Any]], pages_dir: Path, rules: dict[str, Any]
) -> list[dict[str, Any]]:
    """Flag pages with no inbound links from other pages."""
    sev = rules.get("orphans", {}).get("severity", "info")

    # Build inbound link map
    inbound: dict[str, int] = {p["path"]: 0 for p in pages}
    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for related in meta.related:
            target = related
            if target.startswith("pages/"):
                target = target[6:]
            if target in inbound:
                inbound[target] += 1

    issues = []
    for path, count in inbound.items():
        page = next((p for p in pages if p["path"] == path), None)
        if page and page["type"] == "overview":
            continue  # Overview is the root — never an orphan
        if count == 0:
            issues.append(
                {
                    "rule": "orphans",
                    "severity": sev,
                    "page": path,
                    "message": f"Orphan (no inbound links): {path}",
                }
            )
    return issues


def _check_coverage_gaps(
    wiki_name: str,
    pages: list[dict[str, Any]],
    pages_dir: Path,
    config: Config,
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    """Flag source files with no corresponding wiki page.

    Uses source directories from config, skips files < min_file_size lines.
    """
    import os

    sev = rules.get("coverage_gaps", {}).get("severity", "warning")
    min_size = rules.get("coverage_gaps", {}).get("min_file_size", 50)  # lines

    # Collect all source files referenced by wiki pages
    covered: set[str] = set()
    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for sf in meta.source_files:
            covered.add(str(Path(sf).expanduser().resolve()))

    # Find wiki config
    wiki_cfg = next((w for w in config.wikis if w.name == wiki_name), None)
    if not wiki_cfg:
        return []

    issues = []
    for source in wiki_cfg.sources:
        src_path = Path(source.path).expanduser()
        if not src_path.exists():
            continue
        for root, dirs, filenames in os.walk(src_path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for filename in filenames:
                fp = Path(root) / filename
                if fp.suffix not in SOURCE_EXTENSIONS:
                    continue
                abs_path = str(fp.resolve())
                if abs_path in covered:
                    continue
                # Skip files below min_size threshold
                try:
                    with open(fp) as f:
                        line_count = sum(1 for _ in f)
                    if line_count < min_size:
                        continue
                except Exception:
                    continue
                rel_path = fp.relative_to(src_path) if fp.is_relative_to(src_path) else fp
                issues.append(
                    {
                        "rule": "coverage_gaps",
                        "severity": sev,
                        "message": f"No wiki page for: {rel_path}",
                        "file": abs_path,
                    }
                )

    return issues


def _check_high_weight_stale(
    wiki_name: str,
    pages: list[dict[str, Any]],
    pages_dir: Path,
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    """Flag stale pages with high composite_weight — priority fix."""
    from .storage import get_db

    sev = rules.get("high_weight_stale", {}).get("severity", "error")
    threshold = rules.get("high_weight_stale", {}).get("weight_threshold", 0.7)

    try:
        db = get_db()
        weight_rows = db.execute(
            "SELECT page, composite_weight FROM node_weights WHERE wiki_name = ?",
            (wiki_name,),
        ).fetchall()
        db.close()
        weights = {r["page"]: r["composite_weight"] for r in weight_rows}
    except Exception:
        return []

    issues = []
    for p in pages:
        if p["status"] != "stale":
            continue
        w = weights.get(p["path"], 0.0)
        if w >= threshold:
            issues.append(
                {
                    "rule": "high_weight_stale",
                    "severity": sev,
                    "page": p["path"],
                    "message": f"High-weight stale page (weight={w:.2f}): {p['path']}",
                }
            )
    return issues


def _check_behavioral_links(
    wiki_name: str,
    pages: list[dict[str, Any]],
    pages_dir: Path,
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    """Suggest backlinks for page pairs with high co-access weight but no structural link.

    If co_access_weight(A, B) > threshold AND neither A→B nor B→A exists in related,
    suggest adding the link. This surfaces "implicit" relationships in the wiki graph.
    """
    from .storage import get_db

    sev = rules.get("behavioral_link_suggestion", {}).get("severity", "info")
    threshold = rules.get("behavioral_link_suggestion", {}).get("weight_threshold", 0.6)

    try:
        db = get_db()
        co_rows = db.execute(
            """SELECT page_a, page_b, weight FROM co_access_edges
               WHERE wiki_a = ? AND wiki_b = ? AND weight >= ?""",
            (wiki_name, wiki_name, threshold),
        ).fetchall()
        db.close()
    except Exception:
        return []

    if not co_rows:
        return []

    # Build existing link map from frontmatter
    link_map: dict[str, set[str]] = {p["path"]: set() for p in pages}
    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for related in meta.related:
            target = related.removeprefix("pages/")
            link_map[p["path"]].add(target)

    issues = []
    for row in co_rows:
        a, b = row["page_a"], row["page_b"]
        w = row["weight"]
        # Check if any structural link exists between a and b in either direction
        a_links = link_map.get(a, set())
        b_links = link_map.get(b, set())
        if b not in a_links and a not in b_links:
            issues.append(
                {
                    "rule": "behavioral_link_suggestion",
                    "severity": sev,
                    "page": a,
                    "message": (
                        f"Behavioral link suggestion: {a} ↔ {b} "
                        f"(co-access weight={w:.2f}, no structural link)"
                    ),
                }
            )
    return issues


def format_lint_report(issues: list[dict[str, Any]], wiki_name: str) -> str:
    """Format lint issues as a human-readable string (for log.md)."""
    if not issues:
        return "No issues found."
    lines = []
    for i in issues:
        sev = i.get("severity", "info").upper()
        lines.append(f"  [{sev}] {i['message']}")
    return "\n".join(lines)
