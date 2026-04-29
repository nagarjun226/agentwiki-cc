"""SQLite storage for AgentWiki-CC — access.db with behavioral graph and FTS5.

WAL mode for concurrent read (hooks/CLI) + write (worker) safety.
access_events is the immutable log; all other tables are derived projections.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AGENTWIKI_DIR

DB_PATH = AGENTWIKI_DIR / "access.db"

# Composite weight formula: structural captures link topology, access captures
# usage frequency, recency captures how recently a page was visited.
# Weights sum to 1.0. Adjust here to change ranking behaviour across the whole system.
COMPOSITE_W_STRUCTURAL = 0.3
COMPOSITE_W_ACCESS = 0.5
COMPOSITE_W_RECENCY = 0.2

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- Raw access events (immutable log — append-only)
CREATE TABLE IF NOT EXISTS access_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    wiki_name   TEXT NOT NULL,
    page        TEXT NOT NULL,
    event_type  TEXT NOT NULL,
    source      TEXT,
    query       TEXT,
    from_page   TEXT,
    from_wiki   TEXT,
    task_hint   TEXT,
    sequence    INTEGER
);

-- Node weights (projection — rebuilt nightly from access_events)
CREATE TABLE IF NOT EXISTS node_weights (
    wiki_name           TEXT NOT NULL,
    page                TEXT NOT NULL,
    structural_weight   REAL DEFAULT 0,
    access_weight       REAL DEFAULT 0,
    recency_weight      REAL DEFAULT 0,
    composite_weight    REAL DEFAULT 0,
    access_count        INTEGER DEFAULT 0,
    last_accessed       TEXT,
    PRIMARY KEY (wiki_name, page)
);

-- Co-access edges (undirected — pages accessed in the same session)
CREATE TABLE IF NOT EXISTS co_access_edges (
    wiki_a          TEXT NOT NULL,
    page_a          TEXT NOT NULL,
    wiki_b          TEXT NOT NULL,
    page_b          TEXT NOT NULL,
    raw_weight      REAL DEFAULT 0,
    weight          REAL DEFAULT 0,
    session_count   INTEGER DEFAULT 0,
    last_seen       TEXT,
    PRIMARY KEY (wiki_a, page_a, wiki_b, page_b)
);

-- Sequential edges (directed — page A then page B)
CREATE TABLE IF NOT EXISTS sequential_edges (
    from_wiki       TEXT NOT NULL,
    from_page       TEXT NOT NULL,
    to_wiki         TEXT NOT NULL,
    to_page         TEXT NOT NULL,
    raw_weight      REAL DEFAULT 0,
    weight          REAL DEFAULT 0,
    traversal_count INTEGER DEFAULT 0,
    last_seen       TEXT,
    PRIMARY KEY (from_wiki, from_page, to_wiki, to_page)
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_access_events_session ON access_events(session_id, sequence);
CREATE INDEX IF NOT EXISTS idx_access_events_page ON access_events(wiki_name, page);
CREATE INDEX IF NOT EXISTS idx_access_events_time ON access_events(timestamp);

-- Myelinated paths (repeated multi-page navigation sequences)
CREATE TABLE IF NOT EXISTS paths (
    path_hash       TEXT PRIMARY KEY,
    wiki_name       TEXT NOT NULL,
    path            TEXT NOT NULL,      -- JSON array of page paths
    length          INTEGER,
    raw_weight      REAL DEFAULT 0,
    weight          REAL DEFAULT 0,
    traversal_count INTEGER DEFAULT 0,
    last_seen       TEXT,
    label           TEXT,               -- human-readable label
    task_hints      TEXT                -- JSON: task contexts
);

-- Archived paths (pruned, kept for history)
CREATE TABLE IF NOT EXISTS paths_archive (
    path_hash   TEXT PRIMARY KEY,
    wiki_name   TEXT NOT NULL,
    path        TEXT NOT NULL,
    peak_weight REAL,
    archived_at TEXT,
    reason      TEXT
);

-- FTS5 index for full-text search across wiki pages.
-- Regular (non-contentless) so all columns are stored and retrievable.
-- wiki_name and page_path are UNINDEXED (stored but not FTS-indexed) for
-- efficient filtering and deletion without a separate lookup table.
CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
    wiki_name UNINDEXED,
    page_path UNINDEXED,
    title,
    body,
    tags
);
"""


def get_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Open access.db in WAL mode. Idempotent — creates schema if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def log_access_event(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    wiki_name: str,
    page: str,
    event_type: str,
    source: str | None = None,
    query: str | None = None,
    from_page: str | None = None,
    from_wiki: str | None = None,
    task_hint: str | None = None,
) -> int:
    """Append an access event. Returns the new event id."""
    now = datetime.now(timezone.utc).isoformat()
    # Assign sequence number (monotonically increasing within session)
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM access_events WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    seq = row[0]
    cursor = conn.execute(
        """INSERT INTO access_events
           (timestamp, session_id, wiki_name, page, event_type, source,
            query, from_page, from_wiki, task_hint, sequence)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            now,
            session_id,
            wiki_name,
            page,
            event_type,
            source,
            query,
            from_page,
            from_wiki,
            task_hint,
            seq,
        ),
    )
    conn.commit()
    assert cursor.lastrowid is not None  # INSERT into ROWID table always sets lastrowid
    return cursor.lastrowid


def get_access_event_count(conn: sqlite3.Connection, wiki_name: str | None = None) -> int:
    """Count access events, optionally filtered by wiki."""
    if wiki_name:
        row = conn.execute(
            "SELECT COUNT(*) FROM access_events WHERE wiki_name = ?", (wiki_name,)
        ).fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) FROM access_events").fetchone()
    return int(row[0])


def upsert_fts(
    conn: sqlite3.Connection,
    *,
    wiki_name: str,
    page_path: str,
    title: str,
    body: str,
    tags: str = "",
) -> None:
    """Insert or replace a page in the FTS5 index (atomic delete + insert)."""
    with conn:
        conn.execute(
            "DELETE FROM pages_fts WHERE wiki_name = ? AND page_path = ?",
            (wiki_name, page_path),
        )
        conn.execute(
            "INSERT INTO pages_fts (wiki_name, page_path, title, body, tags) VALUES (?, ?, ?, ?, ?)",
            (wiki_name, page_path, title, body, tags),
        )


def search_fts(
    conn: sqlite3.Connection,
    query: str,
    wiki_name: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Full-text search. Returns list of {wiki_name, page_path, title, rank}.

    Returns empty list (not an exception) for invalid FTS5 query syntax so
    callers can degrade gracefully rather than crash on user-supplied queries.
    """
    try:
        if wiki_name:
            rows = conn.execute(
                """SELECT wiki_name, page_path, title, rank
                   FROM pages_fts
                   WHERE pages_fts MATCH ? AND wiki_name = ?
                   ORDER BY rank
                   LIMIT ?""",
                (query, wiki_name, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT wiki_name, page_path, title, rank
                   FROM pages_fts
                   WHERE pages_fts MATCH ?
                   ORDER BY rank
                   LIMIT ?""",
                (query, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        # FTS5 raises OperationalError for invalid query syntax (e.g. bare AND/OR,
        # unclosed quotes). Return empty rather than propagating to the caller.
        return []


def delete_from_fts(conn: sqlite3.Connection, wiki_name: str, page_path: str) -> None:
    """Remove a page from the FTS5 index."""
    conn.execute(
        "DELETE FROM pages_fts WHERE wiki_name = ? AND page_path = ?",
        (wiki_name, page_path),
    )
    conn.commit()


def delete_wiki_from_fts(conn: sqlite3.Connection, wiki_name: str) -> None:
    """Remove all pages for a wiki from FTS5 index."""
    conn.execute("DELETE FROM pages_fts WHERE wiki_name = ?", (wiki_name,))
    conn.commit()


def upsert_node_weight(
    conn: sqlite3.Connection,
    *,
    wiki_name: str,
    page: str,
    structural_weight: float = 0.0,
    access_weight: float = 0.0,
    recency_weight: float = 0.0,
    access_count: int = 0,
    last_accessed: str | None = None,
) -> None:
    """Insert or update a node's weight record."""
    composite = (
        COMPOSITE_W_STRUCTURAL * structural_weight
        + COMPOSITE_W_ACCESS * access_weight
        + COMPOSITE_W_RECENCY * recency_weight
    )
    conn.execute(
        """INSERT INTO node_weights
               (wiki_name, page, structural_weight, access_weight, recency_weight,
                composite_weight, access_count, last_accessed)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(wiki_name, page) DO UPDATE SET
               structural_weight = excluded.structural_weight,
               access_weight = excluded.access_weight,
               recency_weight = excluded.recency_weight,
               composite_weight = excluded.composite_weight,
               access_count = excluded.access_count,
               last_accessed = excluded.last_accessed""",
        (
            wiki_name,
            page,
            structural_weight,
            access_weight,
            recency_weight,
            composite,
            access_count,
            last_accessed,
        ),
    )
    conn.commit()


def get_node_weights(conn: sqlite3.Connection, wiki_name: str) -> list[dict[str, Any]]:
    """Return all node weights for a wiki, sorted by composite weight desc."""
    rows = conn.execute(
        """SELECT page, structural_weight, access_weight, recency_weight,
                  composite_weight, access_count, last_accessed
           FROM node_weights WHERE wiki_name = ?
           ORDER BY composite_weight DESC""",
        (wiki_name,),
    ).fetchall()
    return [dict(r) for r in rows]


def make_path_hash(wiki_name: str, pages: list[str]) -> str:
    """Deterministic hash for a path."""
    raw = wiki_name + ":" + json.dumps(pages)
    return hashlib.sha256(raw.encode()).hexdigest()
