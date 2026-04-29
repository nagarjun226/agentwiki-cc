"""Behavioral graph operations — weight computation, decay, path detection.

Implements the myelination model:
  - Pages = neurons (nodes with composite weights)
  - Links = synapses (co-access + sequential edges)
  - Paths = neural pathways (sequences that repeat across sessions)
  - Time decay = forgetting (unused connections fade)

All weights normalized to [0, 1].
Time decay: decay(t) = (1/2)^(days / half_life)
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_graph_dir, get_wiki_dir
from .storage import get_db, get_node_weights, upsert_node_weight

# ---------------------------------------------------------------------------
# Core decay function
# ---------------------------------------------------------------------------


def decay(timestamp_iso: str, half_life_days: int = 30) -> float:
    """Time decay factor: [0, 1]. 1.0 = just happened; fades over half_life_days.

    Future timestamps (days < 0) are clamped to 1.0 rather than returning > 1.
    """
    try:
        then = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        days = (now - then).total_seconds() / 86400
        if days <= 0:
            return 1.0  # future or same-instant timestamp → full weight
        result = math.pow(0.5, days / max(half_life_days, 1))
        return max(0.0, min(1.0, result))  # guarantee [0, 1] contract
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Session-time graph updates (called immediately after access events)
# ---------------------------------------------------------------------------


def record_session_graph(
    wiki_name: str,
    session_id: str,
    half_life_days: int = 30,
) -> None:
    """Update co-access and sequential edges from a completed session.

    Called by the worker after ingest-session completes. Reads the session's
    ordered access events and:
    - Upserts co-access edges for all page pairs in the session
    - Upserts sequential edges for consecutive page pairs
    - Upserts path entries for sub-paths of length 2–6
    """
    db = get_db()
    now_iso = datetime.now(timezone.utc).isoformat()

    # Read session events in order
    rows = db.execute(
        """SELECT page, timestamp, task_hint FROM access_events
           WHERE wiki_name = ? AND session_id = ?
           ORDER BY sequence ASC""",
        (wiki_name, session_id),
    ).fetchall()

    if not rows:
        db.close()
        return

    pages = [r["page"] for r in rows]
    session_ts = rows[0]["timestamp"]  # Use first event's timestamp for edge weighting
    task_hint = rows[0]["task_hint"]
    d = decay(session_ts, half_life_days)

    # Co-access edges: all unique pairs in the session
    seen_pairs: set[tuple[str, str]] = set()
    for i, page_a in enumerate(pages):
        for page_b in pages[i + 1 :]:
            pair = (min(page_a, page_b), max(page_a, page_b))
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                _upsert_co_access(db, wiki_name, page_a, wiki_name, page_b, d, now_iso)

    # Sequential edges: consecutive page pairs
    for i in range(len(pages) - 1):
        _upsert_sequential(db, wiki_name, pages[i], wiki_name, pages[i + 1], d, now_iso)

    # Path entries: sub-paths of length 2–6
    _upsert_paths(db, wiki_name, pages, d, now_iso, task_hint)

    db.commit()
    db.close()


def _upsert_co_access(
    db: sqlite3.Connection,
    wiki_a: str,
    page_a: str,
    wiki_b: str,
    page_b: str,
    raw_increment: float,
    now_iso: str,
) -> None:
    # Keep canonical order: (min_wiki, min_page) as primary
    if (wiki_a, page_a) > (wiki_b, page_b):
        wiki_a, page_a, wiki_b, page_b = wiki_b, page_b, wiki_a, page_a
    db.execute(
        """INSERT INTO co_access_edges (wiki_a, page_a, wiki_b, page_b, raw_weight, session_count, last_seen)
           VALUES (?, ?, ?, ?, ?, 1, ?)
           ON CONFLICT(wiki_a, page_a, wiki_b, page_b) DO UPDATE SET
               raw_weight = raw_weight + excluded.raw_weight,
               session_count = session_count + 1,
               last_seen = excluded.last_seen""",
        (wiki_a, page_a, wiki_b, page_b, raw_increment, now_iso),
    )


def _upsert_sequential(
    db: sqlite3.Connection,
    from_wiki: str,
    from_page: str,
    to_wiki: str,
    to_page: str,
    raw_increment: float,
    now_iso: str,
) -> None:
    db.execute(
        """INSERT INTO sequential_edges (from_wiki, from_page, to_wiki, to_page, raw_weight, traversal_count, last_seen)
           VALUES (?, ?, ?, ?, ?, 1, ?)
           ON CONFLICT(from_wiki, from_page, to_wiki, to_page) DO UPDATE SET
               raw_weight = raw_weight + excluded.raw_weight,
               traversal_count = traversal_count + 1,
               last_seen = excluded.last_seen""",
        (from_wiki, from_page, to_wiki, to_page, raw_increment, now_iso),
    )


def _upsert_paths(
    db: sqlite3.Connection,
    wiki_name: str,
    pages: list[str],
    raw_increment: float,
    now_iso: str,
    task_hint: str | None,
) -> None:
    """Insert/update path entries for all sub-paths of length 2–6."""
    n = len(pages)
    for length in range(2, min(7, n + 1)):
        for start in range(n - length + 1):
            sub = pages[start : start + length]
            path_hash = _path_hash(wiki_name, sub)
            path_json = json.dumps(sub)
            task_hints_json = json.dumps([task_hint]) if task_hint else json.dumps([])

            existing = db.execute(
                "SELECT traversal_count, task_hints FROM paths WHERE path_hash = ?",
                (path_hash,),
            ).fetchone()

            if existing is None:
                db.execute(
                    """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight,
                           traversal_count, last_seen, task_hints)
                       VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
                    (
                        path_hash,
                        wiki_name,
                        path_json,
                        length,
                        raw_increment,
                        now_iso,
                        task_hints_json,
                    ),
                )
            else:
                # Merge task_hints
                old_hints = json.loads(existing["task_hints"] or "[]")
                if task_hint and task_hint not in old_hints:
                    old_hints.append(task_hint)
                db.execute(
                    """UPDATE paths SET
                           raw_weight = raw_weight + ?,
                           traversal_count = traversal_count + 1,
                           last_seen = ?,
                           task_hints = ?
                       WHERE path_hash = ?""",
                    (raw_increment, now_iso, json.dumps(old_hints), path_hash),
                )


def _path_hash(wiki_name: str, pages: list[str]) -> str:
    """SHA256 of wiki_name + JSON-encoded ordered page list."""
    payload = wiki_name + json.dumps(pages)
    return hashlib.sha256(payload.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Nightly decay job
# ---------------------------------------------------------------------------


def recompute_weights(wiki_name: str, half_life_days: int = 30) -> None:
    """Recompute node_weights from access_events. Called by nightly decay job."""
    db = get_db()

    # Get all access events for this wiki
    rows = db.execute(
        "SELECT page, timestamp FROM access_events WHERE wiki_name = ? ORDER BY page",
        (wiki_name,),
    ).fetchall()

    # Compute raw access weights (sum of decayed events per page)
    raw_access: dict[str, float] = {}
    last_access: dict[str, str] = {}
    access_count: dict[str, int] = {}
    for row in rows:
        page, ts = row["page"], row["timestamp"]
        d = decay(ts, half_life_days)
        raw_access[page] = raw_access.get(page, 0.0) + d
        access_count[page] = access_count.get(page, 0) + 1
        if page not in last_access or ts > last_access[page]:
            last_access[page] = ts

    max_raw = max(raw_access.values(), default=0.0)

    # Count inbound structural links for each page
    from .frontmatter import parse_page_file
    from .index import list_pages

    pages = list_pages(wiki_name)
    inbound: dict[str, int] = {p["path"]: 0 for p in pages}
    pages_dir = get_wiki_dir(wiki_name) / "pages"

    for p in pages:
        page_file = pages_dir / p["path"]
        if not page_file.exists():
            continue
        try:
            meta, _ = parse_page_file(page_file)
        except Exception:
            continue
        for related in meta.related:
            # Use removeprefix to avoid lstrip char-set bug
            target = related.removeprefix("pages/")
            if target in inbound:
                inbound[target] += 1

    max_inbound = max(inbound.values(), default=0)

    # Update node_weights for every known page
    all_pages = set(list(raw_access.keys()) + list(inbound.keys()))
    for page in all_pages:
        raw = raw_access.get(page, 0.0)
        access_w = raw / max_raw if max_raw > 0 else 0.0
        struct_w = inbound.get(page, 0) / max(max_inbound, 1)
        last_ts = last_access.get(page)
        recency_w = decay(last_ts, half_life_days) if last_ts else 0.0
        count = access_count.get(page, 0)
        upsert_node_weight(
            db,
            wiki_name=wiki_name,
            page=page,
            structural_weight=struct_w,
            access_weight=access_w,
            recency_weight=recency_w,
            access_count=count,
            last_accessed=last_ts,
        )
    db.commit()
    db.close()


def normalize_edges(wiki_name: str) -> None:
    """Normalize raw_weight → weight [0,1] for edges and paths."""
    db = get_db()

    # Co-access edges
    max_co = (
        db.execute(
            "SELECT MAX(raw_weight) FROM co_access_edges WHERE wiki_a = ? OR wiki_b = ?",
            (wiki_name, wiki_name),
        ).fetchone()[0]
        or 0.0
    )
    if max_co > 0:
        db.execute(
            """UPDATE co_access_edges SET weight = raw_weight / ?
               WHERE wiki_a = ? OR wiki_b = ?""",
            (max_co, wiki_name, wiki_name),
        )

    # Sequential edges
    max_seq = (
        db.execute(
            "SELECT MAX(raw_weight) FROM sequential_edges WHERE from_wiki = ? OR to_wiki = ?",
            (wiki_name, wiki_name),
        ).fetchone()[0]
        or 0.0
    )
    if max_seq > 0:
        db.execute(
            """UPDATE sequential_edges SET weight = raw_weight / ?
               WHERE from_wiki = ? OR to_wiki = ?""",
            (max_seq, wiki_name, wiki_name),
        )

    # Paths
    max_path = (
        db.execute(
            "SELECT MAX(raw_weight) FROM paths WHERE wiki_name = ?",
            (wiki_name,),
        ).fetchone()[0]
        or 0.0
    )
    if max_path > 0:
        db.execute(
            "UPDATE paths SET weight = raw_weight / ? WHERE wiki_name = ?",
            (max_path, wiki_name),
        )

    db.commit()
    db.close()


def prune_old_paths(
    wiki_name: str,
    weight_threshold: float = 0.05,
    days_threshold: int = 90,
) -> None:
    """Move low-weight old paths to paths_archive. Delete dead edges."""
    db = get_db()
    now = datetime.now(timezone.utc)
    cutoff_iso = now.isoformat()

    # Archive paths: weight < threshold AND (last_seen > days_threshold ago OR NULL)
    # NULL last_seen means the path predates the last_seen column — treat as very old.
    to_archive = db.execute(
        """SELECT path_hash, wiki_name, path, weight FROM paths
           WHERE wiki_name = ? AND weight < ?
             AND (last_seen IS NULL
                  OR (julianday(?) - julianday(last_seen)) > ?)""",
        (wiki_name, weight_threshold, cutoff_iso, days_threshold),
    ).fetchall()

    for row in to_archive:
        db.execute(
            """INSERT OR REPLACE INTO paths_archive
               (path_hash, wiki_name, path, peak_weight, archived_at, reason)
               VALUES (?, ?, ?, ?, ?, 'decay')""",
            (row["path_hash"], row["wiki_name"], row["path"], row["weight"], cutoff_iso),
        )
    if to_archive:
        hashes = [r["path_hash"] for r in to_archive]
        placeholders = ",".join("?" * len(hashes))
        db.execute(f"DELETE FROM paths WHERE path_hash IN ({placeholders})", hashes)

    # Delete dead edges (raw_weight effectively zero — keep < 0.01)
    db.execute(
        "DELETE FROM co_access_edges WHERE raw_weight < 0.01 AND (wiki_a = ? OR wiki_b = ?)",
        (wiki_name, wiki_name),
    )
    db.execute(
        "DELETE FROM sequential_edges WHERE raw_weight < 0.01 AND (from_wiki = ? OR to_wiki = ?)",
        (wiki_name, wiki_name),
    )

    db.commit()
    db.close()


def generate_path_labels(wiki_name: str, weight_threshold: float = 0.3) -> None:
    """Derive human-readable labels for high-weight unlabeled paths.

    Uses a simple heuristic: join the stems of the page file names.
    E.g. ["modules/collector.md", "modules/drain.md"] → "collector → drain"
    """
    db = get_db()
    unlabeled = db.execute(
        """SELECT path_hash, path FROM paths
           WHERE wiki_name = ? AND weight >= ? AND (label IS NULL OR label = '')""",
        (wiki_name, weight_threshold),
    ).fetchall()

    for row in unlabeled:
        pages = json.loads(row["path"])
        stems = []
        for p in pages:
            stem = Path(p).stem.replace("-", " ").replace("_", " ")
            stems.append(stem)
        label = " → ".join(stems)[:80]  # cap at 80 chars
        db.execute(
            "UPDATE paths SET label = ? WHERE path_hash = ?",
            (label, row["path_hash"]),
        )

    db.commit()
    db.close()


def apply_decay(wiki_name: str, half_life_days: int = 30) -> None:
    """Nightly decay job: recompute weights, normalize, prune, label, write snapshot."""
    recompute_weights(wiki_name, half_life_days)
    normalize_edges(wiki_name)
    prune_old_paths(wiki_name)
    generate_path_labels(wiki_name)
    _generate_weights_json()


# ---------------------------------------------------------------------------
# weights.json snapshot
# ---------------------------------------------------------------------------


def _generate_weights_json() -> None:
    """Write graph/weights.json snapshot from current node_weights + paths + index."""
    from .config import load_config
    from .frontmatter import parse_page_file
    from .index import list_pages

    db = get_db()
    # Only include wikis that are currently configured — deleted wikis must not
    # appear in weights.json so the context hook doesn't inject stale data.
    configured_wiki_names = {w.name for w in load_config().wikis}
    config_wikis: list[str] = [
        row[0]
        for row in db.execute("SELECT DISTINCT wiki_name FROM node_weights").fetchall()
        if row[0] in configured_wiki_names
    ]

    wikis_data: dict[str, Any] = {}
    for wiki_name in config_wikis:
        nodes_raw = get_node_weights(db, wiki_name)
        pages_dir = get_wiki_dir(wiki_name) / "pages"

        # Read pinned and status from frontmatter for each page
        page_meta: dict[str, dict[str, Any]] = {}
        try:
            for p in list_pages(wiki_name):
                page_file = pages_dir / p["path"]
                if page_file.exists():
                    try:
                        meta, _ = parse_page_file(page_file)
                        page_meta[p["path"]] = {
                            "pinned": meta.pinned,
                            "status": meta.status,
                            "tags": meta.tags,
                            "title": meta.title or p["path"],
                        }
                    except Exception:
                        pass
        except Exception:
            pass

        nodes: dict[str, Any] = {}
        stale_pages = []
        for n in nodes_raw:
            p = n["page"]
            pm = page_meta.get(p, {})
            pinned = pm.get("pinned", False)
            nodes[p] = {
                "composite": round(n["composite_weight"], 4),
                "structural": round(n["structural_weight"], 4),
                "access": round(n["access_weight"], 4),
                "recency": round(n["recency_weight"], 4),
                "pinned": pinned,
                "tags": pm.get("tags", []),
                "title": pm.get("title", p),
            }
            if pm.get("status") == "stale":
                stale_pages.append(
                    {
                        "page": p,
                        "reason": "source files changed",
                    }
                )

        # Top paths (weight-ranked)
        paths_rows = db.execute(
            """SELECT path, weight, label FROM paths
               WHERE wiki_name = ? ORDER BY weight DESC LIMIT 10""",
            (wiki_name,),
        ).fetchall()
        paths = []
        for r in paths_rows:
            pages_list = json.loads(r["path"])
            paths.append(
                {
                    "pages": pages_list,
                    "weight": round(r["weight"], 4),
                    "label": r["label"] or "",
                }
            )

        # Access event count
        event_count = db.execute(
            "SELECT COUNT(*) FROM access_events WHERE wiki_name = ?", (wiki_name,)
        ).fetchone()[0]

        # Co-access edges for context proximity computation
        co_edges_rows = db.execute(
            """SELECT page_a, page_b, weight FROM co_access_edges
               WHERE (wiki_a = ? AND wiki_b = ?) AND weight > 0.1
               ORDER BY weight DESC LIMIT 50""",
            (wiki_name, wiki_name),
        ).fetchall()
        co_edges = [
            {"a": r["page_a"], "b": r["page_b"], "w": round(r["weight"], 4)} for r in co_edges_rows
        ]

        wikis_data[wiki_name] = {
            "page_count": len(nodes_raw),
            "access_event_count": event_count,
            "nodes": nodes,
            "paths": paths,
            "co_edges": co_edges,
            "stale_pages": stale_pages,
            "recent_changes": [],  # populated by git log in next iteration
        }

    db.close()

    weights = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "wikis": wikis_data,
    }
    graph_dir = get_graph_dir()
    graph_dir.mkdir(parents=True, exist_ok=True)
    # Write atomically: temp file → rename so the context hook never reads a
    # partial/corrupt weights.json if the process is interrupted mid-write.
    import tempfile

    target = graph_dir / "weights.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=graph_dir, suffix=".tmp", delete=False) as tmp:
        json.dump(weights, tmp, indent=2)
        tmp_path = Path(tmp.name)
    tmp_path.replace(target)


# ---------------------------------------------------------------------------
# Context helpers (used by context.py for path_proximity)
# ---------------------------------------------------------------------------


def path_proximity(
    candidate: str,
    recent_pages: list[str],
    co_edges: list[dict[str, Any]],
) -> float:
    """co_access weight between candidate and any of the recent pages.

    co_edges: list of {"a": page_a, "b": page_b, "w": weight} dicts
    Returns max co_access_weight across recent_pages, or 0.0.
    """
    if not recent_pages or not co_edges:
        return 0.0
    # Build lookup: (a, b) → weight (edges are stored in canonical order)
    edge_map: dict[frozenset[str], float] = {}
    for e in co_edges:
        edge_map[frozenset({e["a"], e["b"]})] = e["w"]

    best = 0.0
    for recent in recent_pages:
        key = frozenset({candidate, recent})
        w = edge_map.get(key, 0.0)
        if w > best:
            best = w
    return best


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


def get_graph_stats(wiki_name: str) -> dict[str, Any]:
    """Return summary stats for the behavioral graph."""
    db = get_db()
    nodes = db.execute(
        "SELECT COUNT(*) FROM node_weights WHERE wiki_name = ?", (wiki_name,)
    ).fetchone()[0]
    co_edges = db.execute(
        "SELECT COUNT(*) FROM co_access_edges WHERE wiki_a = ?", (wiki_name,)
    ).fetchone()[0]
    seq_edges = db.execute(
        "SELECT COUNT(*) FROM sequential_edges WHERE from_wiki = ?", (wiki_name,)
    ).fetchone()[0]
    paths = db.execute("SELECT COUNT(*) FROM paths WHERE wiki_name = ?", (wiki_name,)).fetchone()[0]
    archived = db.execute(
        "SELECT COUNT(*) FROM paths_archive WHERE wiki_name = ?", (wiki_name,)
    ).fetchone()[0]
    db.close()
    return {
        "wiki_name": wiki_name,
        "nodes": nodes,
        "co_access_edges": co_edges,
        "sequential_edges": seq_edges,
        "paths": paths,
        "paths_archived": archived,
    }
