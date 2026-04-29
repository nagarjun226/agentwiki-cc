"""SessionStart context injection for AgentWiki-CC.

Fast path: reads pre-computed weights.json + index.md + log.md tail.
No SQLite access, no LLM. Target latency: <200ms.

Cold-start mode: when page count < 10 or access events < 10, uses
directory listing format instead of weight-ranked format.

Injection scoring formula (all components [0,1] unless noted):
  injection_score = composite_weight           # [0, 1]   general importance
                  + 0.4 * path_proximity        # [0, 0.4] closeness to recent work
                  + 0.3 * task_relevance        # [0, 0.3] branch name token match
                  + 2.0 * pinned               # 0 or 2.0 pinned always surfaces
                  + 0.5 * stale               # 0 or 0.5 stale = needs attention
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from .config import (
    Config,
    get_graph_dir,
    get_pages_dir,
    load_config,
)
from .graph import path_proximity as _path_proximity
from .index import get_page_count, list_pages

COLD_START_THRESHOLD_PAGES = 10
COLD_START_THRESHOLD_EVENTS = 10

# Rough token budget: 1 token ≈ 4 characters
CHARS_PER_TOKEN = 4

# How many recent sessions to consider for path proximity
RECENT_SESSIONS = 3


def _get_task_hint() -> str | None:
    """Read current git branch from cwd as a task hint."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=2
        )
        if result.returncode == 0:
            branch = result.stdout.strip()
            return branch if branch and branch != "HEAD" else None
    except Exception:
        pass
    return None


def _load_weights() -> dict[str, Any] | None:
    """Load pre-computed weights.json. Returns None if missing, corrupt, or wrong schema."""
    weights_path = get_graph_dir() / "weights.json"
    if not weights_path.exists():
        return None
    try:
        data = json.loads(weights_path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    # Minimal schema check: must be a dict with a "wikis" key that is also a dict
    if not isinstance(data, dict) or not isinstance(data.get("wikis"), dict):
        return None
    return data


def _task_relevance(page_data: dict[str, Any], branch: str) -> float:
    """Jaccard similarity between page tags/title tokens and branch tokens.

    Branch "fix/drain-deadlock" → tokens {"fix", "drain", "deadlock"}
    Page tags ["capture", "drain"] → overlap {"drain"} → jaccard = 1/4 = 0.25
    """
    if not branch:
        return 0.0
    # Normalize branch: split on /, -, _
    import re

    branch_tokens = set(t.lower() for t in re.split(r"[/_\-]", branch) if len(t) > 1)
    page_tokens = set(t.lower() for t in (page_data.get("tags") or []))
    title_tokens = set(t.lower() for t in (page_data.get("title") or "").split() if len(t) > 2)
    page_tokens |= title_tokens
    if not page_tokens or not branch_tokens:
        return 0.0
    intersection = len(page_tokens & branch_tokens)
    union = len(page_tokens | branch_tokens)
    return intersection / union if union > 0 else 0.0


def _get_recent_pages(wiki_weights: dict[str, Any]) -> list[str]:
    """Return pages from the top co-accessed group as a proxy for recent_pages.

    The full recent_pages list would require a SQLite read (last 3 sessions).
    In the fast hook path we approximate: use the pages with highest access
    scores as the "recently active" neighborhood. This is a valid approximation
    because high-access pages overlap heavily with recently-accessed pages.

    A proper implementation could store recent_pages in weights.json; for now
    this fast approximation avoids any database reads in the hook path.
    """
    nodes = wiki_weights.get("nodes", {})
    # Sort by access weight (most recently active)
    sorted_pages = sorted(
        nodes.items(),
        key=lambda kv: kv[1].get("access", 0.0),
        reverse=True,
    )
    return [p for p, _ in sorted_pages[:5]]


def _format_cold_start(wiki_name: str, page_count: int, token_budget: int) -> str:
    """Format context block in cold-start (no weights) mode."""
    pages = list_pages(wiki_name)
    by_type: dict[str, list[dict[str, Any]]] = {}
    for p in pages:
        by_type.setdefault(p["type"], []).append(p)

    mode = "building" if page_count == 0 else "cold-start"
    lines = [
        f"━━━ AgentWiki: {wiki_name} ({mode}) ━━━━━━━━━━━━━━━━━━━━━━━",
    ]
    if page_count == 0:
        lines.append("  Initial ingest in progress. Wiki pages will appear after worker completes.")
        lines.append("  Use: agentwiki status")
    else:
        lines.append(
            f"  {page_count} pages indexed. Access pattern learning starts after a few sessions."
        )
        char_budget = token_budget * CHARS_PER_TOKEN
        used = sum(len(ln) for ln in lines)
        for ptype, type_pages in by_type.items():
            type_line = f"  [{ptype}] " + " · ".join(p["path"] for p in type_pages[:5])
            if used + len(type_line) > char_budget:
                break
            lines.append(type_line)
            used += len(type_line)
    lines.append('agentwiki show <page> · agentwiki query "<q>" · agentwiki list')
    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)


def _format_normal(
    wiki_name: str,
    wiki_weights: dict[str, Any],
    task_hint: str | None,
    token_budget: int,
    max_pages: int,
) -> str:
    """Format context block in normal (weight-ranked) mode.

    Applies full injection scoring:
      score = composite + 0.4*path_proximity + 0.3*task_relevance
              + 2.0*pinned + 0.5*stale
    """
    nodes = wiki_weights.get("nodes", {})
    paths = wiki_weights.get("paths", [])
    stale_pages_list = wiki_weights.get("stale_pages", [])
    co_edges = wiki_weights.get("co_edges", [])

    char_budget = token_budget * CHARS_PER_TOKEN
    recent_pages = _get_recent_pages(wiki_weights)
    stale_set = {s["page"] for s in stale_pages_list}

    pages_dir = get_pages_dir(wiki_name)

    # Score every page
    scored = []
    for page_path, node in nodes.items():
        # Skip pages whose files no longer exist on disk (deleted between worker runs)
        if not (pages_dir / page_path).exists():
            continue

        composite = node.get("composite", 0.0)
        pinned = node.get("pinned", False)
        is_stale = page_path in stale_set

        prox = _path_proximity(page_path, recent_pages, co_edges)
        task_rel = _task_relevance(node, task_hint or "") if task_hint else 0.0

        score = (
            composite
            + 0.4 * prox
            + 0.3 * task_rel
            + (2.0 if pinned else 0.0)
            + (0.5 if is_stale else 0.0)
        )
        scored.append(
            {
                "path": page_path,
                "composite": composite,
                "pinned": pinned,
                "stale": is_stale,
                "score": score,
            }
        )

    scored.sort(key=lambda x: -x["score"])

    lines = [f"━━━ AgentWiki: {wiki_name} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"]
    if task_hint:
        lines.append(f"Task hint: {task_hint}")
    lines.append("")

    used_chars = sum(len(ln) for ln in lines)

    # High-weight pages (up to max_pages)
    for item in scored[:max_pages]:
        w = item["composite"]
        if item["pinned"]:
            label = "★ PIN   "
        elif item["stale"]:
            label = "⚠ STALE "
        elif w >= 0.7:
            label = "★ HIGH  "
        elif w >= 0.4:
            label = "  MED   "
        else:
            label = "  LOW   "
        line = f"{label} {item['path']:<50} (weight: {w:.2f})"
        if used_chars + len(line) > char_budget:
            break
        lines.append(line)
        used_chars += len(line)

    # Top myelinated path
    if paths and used_chars < char_budget * 0.8:
        top_path = paths[0]
        path_str = " → ".join(top_path["pages"])
        label = top_path.get("label") or path_str
        line = f"→ PATH  {label:<50} (weight: {top_path['weight']:.2f})"
        if used_chars + len(line) <= char_budget:
            lines.append("")
            lines.append(line)
            used_chars += len(line)

    lines.append("")
    lines.append('agentwiki show <page> · agentwiki query "<q>" · agentwiki list')
    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)


def format_context(config: Config | None = None) -> str:
    """Format the full SessionStart context block for all active wikis.

    Returns a string to be printed to stdout (Claude Code injects it).
    Fast path: reads weights.json + index.md only. No SQLite. No LLM.
    """
    if config is None:
        config = load_config()

    active_wikis = [w for w in config.wikis if w.enabled]
    if not active_wikis:
        return ""

    task_hint = _get_task_hint()
    weights_data = _load_weights()
    token_per_wiki = config.token_budget // max(len(active_wikis), 1)

    blocks = []
    for wiki in active_wikis:
        page_count = get_page_count(wiki.name)

        use_weights = (
            weights_data is not None
            and wiki.name in (weights_data.get("wikis") or {})
            and page_count >= config.cold_start_min_pages
            and (
                weights_data["wikis"][wiki.name].get("access_event_count", 0)
                >= config.cold_start_min_events
            )
        )

        if use_weights and weights_data is not None:
            wiki_weights = weights_data["wikis"][wiki.name]
            block = _format_normal(
                wiki.name,
                wiki_weights,
                task_hint,
                token_per_wiki,
                config.max_pages_in_context,
            )
        else:
            block = _format_cold_start(wiki.name, page_count, token_per_wiki)

        blocks.append(block)

    return "\n\n".join(blocks)
