"""Tests for agentwiki.graph — full behavioral graph implementation."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from agentwiki.graph import (
    _path_hash,
    _upsert_co_access,
    decay,
    generate_path_labels,
    get_graph_stats,
    normalize_edges,
    path_proximity,
    prune_old_paths,
    record_session_graph,
)
from agentwiki.storage import get_db

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def db_path(tmp_path):
    """Return a temp DB path and patch AGENTWIKI_DIR."""
    return tmp_path / "access.db"


@pytest.fixture
def db(db_path, monkeypatch):
    """Fresh DB with schema."""
    monkeypatch.setenv("AGENTWIKI_DIR", str(db_path.parent))
    conn = get_db(db_path)
    yield conn
    conn.close()


def seed_access_events(db, wiki: str, session_id: str, pages: list[str], ts: str = None) -> None:
    """Insert ordered access events for a session."""
    if ts is None:
        ts = datetime.now(timezone.utc).isoformat()
    for i, page in enumerate(pages):
        db.execute(
            """INSERT INTO access_events
               (timestamp, session_id, wiki_name, page, event_type, source, sequence)
               VALUES (?, ?, ?, ?, 'page_view', 'cli', ?)""",
            (ts, session_id, wiki, page, i + 1),
        )
    db.commit()


# ---------------------------------------------------------------------------
# decay()
# ---------------------------------------------------------------------------


class TestDecay:
    def test_just_now_is_one(self):
        now = datetime.now(timezone.utc).isoformat()
        assert abs(decay(now, 30) - 1.0) < 0.01

    def test_half_life_is_half(self):
        thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        assert abs(decay(thirty_days_ago, 30) - 0.5) < 0.01

    def test_double_half_life_is_quarter(self):
        sixty_days_ago = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
        assert abs(decay(sixty_days_ago, 30) - 0.25) < 0.01

    def test_invalid_timestamp_returns_zero(self):
        assert decay("not-a-date") == 0.0

    def test_zero_half_life_protected(self):
        # Should not raise ZeroDivisionError
        now = datetime.now(timezone.utc).isoformat()
        result = decay(now, 0)
        assert 0.0 <= result <= 1.0


# ---------------------------------------------------------------------------
# _path_hash
# ---------------------------------------------------------------------------


class TestPathHash:
    def test_same_pages_same_hash(self):
        h1 = _path_hash("wiki", ["a.md", "b.md"])
        h2 = _path_hash("wiki", ["a.md", "b.md"])
        assert h1 == h2

    def test_different_order_different_hash(self):
        h1 = _path_hash("wiki", ["a.md", "b.md"])
        h2 = _path_hash("wiki", ["b.md", "a.md"])
        assert h1 != h2

    def test_different_wiki_different_hash(self):
        h1 = _path_hash("wiki1", ["a.md"])
        h2 = _path_hash("wiki2", ["a.md"])
        assert h1 != h2

    def test_returns_hex_string(self):
        h = _path_hash("wiki", ["a.md"])
        assert len(h) == 64  # SHA256 hex = 64 chars
        int(h, 16)  # should not raise


# ---------------------------------------------------------------------------
# record_session_graph
# ---------------------------------------------------------------------------


class TestRecordSessionGraph:
    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_creates_sequential_edges(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        seed_access_events(db, "wiki", "sess1", ["overview.md", "modules/a.md", "modules/b.md"])
        record_session_graph("wiki", "sess1", half_life_days=30)

        db2 = get_db(db_path)
        edges = db2.execute("SELECT * FROM sequential_edges WHERE from_wiki = 'wiki'").fetchall()
        db2.close()
        from_pages = [(e["from_page"], e["to_page"]) for e in edges]
        assert ("overview.md", "modules/a.md") in from_pages
        assert ("modules/a.md", "modules/b.md") in from_pages

    def test_creates_co_access_edges(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        seed_access_events(db, "wiki", "sess1", ["overview.md", "modules/a.md"])
        record_session_graph("wiki", "sess1", half_life_days=30)

        db2 = get_db(db_path)
        edges = db2.execute("SELECT * FROM co_access_edges WHERE wiki_a = 'wiki'").fetchall()
        db2.close()
        assert len(edges) >= 1
        page_pairs = [(e["page_a"], e["page_b"]) for e in edges]
        pair = (min("overview.md", "modules/a.md"), max("overview.md", "modules/a.md"))
        assert pair in page_pairs

    def test_creates_paths(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        seed_access_events(db, "wiki", "sess1", ["a.md", "b.md", "c.md"])
        record_session_graph("wiki", "sess1", half_life_days=30)

        db2 = get_db(db_path)
        paths = db2.execute("SELECT path FROM paths WHERE wiki_name = 'wiki'").fetchall()
        db2.close()
        path_lists = [json.loads(p["path"]) for p in paths]
        assert ["a.md", "b.md"] in path_lists
        assert ["b.md", "c.md"] in path_lists
        assert ["a.md", "b.md", "c.md"] in path_lists

    def test_accumulates_across_sessions(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        seed_access_events(db, "wiki", "sess1", ["a.md", "b.md"])
        record_session_graph("wiki", "sess1", half_life_days=30)
        seed_access_events(db, "wiki", "sess2", ["a.md", "b.md"])
        record_session_graph("wiki", "sess2", half_life_days=30)

        db2 = get_db(db_path)
        path = db2.execute(
            "SELECT traversal_count FROM paths WHERE wiki_name = 'wiki' AND length = 2"
        ).fetchone()
        db2.close()
        assert path is not None
        assert path["traversal_count"] == 2

    def test_no_events_no_crash(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        record_session_graph("wiki", "nonexistent_session", half_life_days=30)

    def test_single_page_session(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        seed_access_events(db, "wiki", "sess1", ["overview.md"])
        record_session_graph("wiki", "sess1", half_life_days=30)

        db2 = get_db(db_path)
        edges = db2.execute("SELECT COUNT(*) FROM sequential_edges").fetchone()[0]
        db2.close()
        assert edges == 0


# ---------------------------------------------------------------------------
# normalize_edges
# ---------------------------------------------------------------------------


class TestNormalizeEdges:
    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_normalizes_to_0_1(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        now_iso = datetime.now(timezone.utc).isoformat()
        _upsert_co_access(db, "wiki", "a.md", "wiki", "b.md", 5.0, now_iso)
        _upsert_co_access(db, "wiki", "a.md", "wiki", "c.md", 10.0, now_iso)
        db.commit()

        normalize_edges("wiki")

        db2 = get_db(db_path)
        rows = db2.execute(
            "SELECT page_a, page_b, weight FROM co_access_edges ORDER BY weight DESC"
        ).fetchall()
        db2.close()
        weights = [r["weight"] for r in rows]
        assert max(weights) == pytest.approx(1.0, abs=0.001)
        assert min(weights) > 0.0

    def test_no_edges_no_crash(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        normalize_edges("wiki")  # should not raise


# ---------------------------------------------------------------------------
# prune_old_paths
# ---------------------------------------------------------------------------


class TestPruneOldPaths:
    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_prunes_low_weight_old_paths(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        old_ts = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
        path_hash = _path_hash("wiki", ["old.md", "path.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, last_seen)
               VALUES (?, 'wiki', '["old.md", "path.md"]', 2, 0.001, 0.001, 1, ?)""",
            (path_hash, old_ts),
        )
        db.commit()

        prune_old_paths("wiki", weight_threshold=0.05, days_threshold=90)

        db2 = get_db(db_path)
        remaining = db2.execute("SELECT COUNT(*) FROM paths WHERE wiki_name = 'wiki'").fetchone()[0]
        archived = db2.execute(
            "SELECT COUNT(*) FROM paths_archive WHERE wiki_name = 'wiki'"
        ).fetchone()[0]
        db2.close()
        assert remaining == 0
        assert archived == 1

    def test_keeps_recent_low_weight_paths(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        recent_ts = datetime.now(timezone.utc).isoformat()  # today = recent
        path_hash = _path_hash("wiki", ["new.md", "path.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, last_seen)
               VALUES (?, 'wiki', '["new.md", "path.md"]', 2, 0.001, 0.001, 1, ?)""",
            (path_hash, recent_ts),
        )
        db.commit()

        prune_old_paths("wiki", weight_threshold=0.05, days_threshold=90)

        db2 = get_db(db_path)
        remaining = db2.execute("SELECT COUNT(*) FROM paths WHERE wiki_name = 'wiki'").fetchone()[0]
        db2.close()
        # Recent path should NOT be pruned even if low weight
        assert remaining == 1

    def test_keeps_high_weight_old_paths(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        old_ts = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
        path_hash = _path_hash("wiki", ["important.md", "path.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, last_seen)
               VALUES (?, 'wiki', '["important.md", "path.md"]', 2, 0.9, 0.9, 10, ?)""",
            (path_hash, old_ts),
        )
        db.commit()

        prune_old_paths("wiki", weight_threshold=0.05, days_threshold=90)

        db2 = get_db(db_path)
        remaining = db2.execute("SELECT COUNT(*) FROM paths WHERE wiki_name = 'wiki'").fetchone()[0]
        db2.close()
        assert remaining == 1  # not pruned (high weight)


# ---------------------------------------------------------------------------
# generate_path_labels
# ---------------------------------------------------------------------------


class TestGeneratePathLabels:
    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_generates_label_from_stems(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        path_hash = _path_hash("wiki", ["modules/collector.md", "modules/drain.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count)
               VALUES (?, 'wiki', ?, 2, 0.8, 0.8, 5)""",
            (path_hash, '["modules/collector.md", "modules/drain.md"]'),
        )
        db.commit()

        generate_path_labels("wiki", weight_threshold=0.3)

        db2 = get_db(db_path)
        label = db2.execute("SELECT label FROM paths WHERE path_hash = ?", (path_hash,)).fetchone()[
            "label"
        ]
        db2.close()
        assert "collector" in label
        assert "drain" in label

    def test_skips_already_labeled(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        path_hash = _path_hash("wiki", ["a.md", "b.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, label)
               VALUES (?, 'wiki', '["a.md","b.md"]', 2, 0.8, 0.8, 5, 'custom label')""",
            (path_hash,),
        )
        db.commit()

        generate_path_labels("wiki", weight_threshold=0.3)

        db2 = get_db(db_path)
        label = db2.execute("SELECT label FROM paths WHERE path_hash = ?", (path_hash,)).fetchone()[
            "label"
        ]
        db2.close()
        assert label == "custom label"  # not overwritten

    def test_skips_below_weight_threshold(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        path_hash = _path_hash("wiki", ["x.md", "y.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count)
               VALUES (?, 'wiki', '["x.md","y.md"]', 2, 0.1, 0.1, 1)""",
            (path_hash,),
        )
        db.commit()

        generate_path_labels("wiki", weight_threshold=0.3)

        db2 = get_db(db_path)
        label = db2.execute("SELECT label FROM paths WHERE path_hash = ?", (path_hash,)).fetchone()[
            "label"
        ]
        db2.close()
        assert not label  # not labeled (below threshold)


# ---------------------------------------------------------------------------
# path_proximity
# ---------------------------------------------------------------------------


class TestPathProximity:
    def test_returns_zero_no_edges(self):
        assert path_proximity("a.md", ["b.md"], []) == 0.0

    def test_returns_zero_no_recent_pages(self):
        edges = [{"a": "a.md", "b": "b.md", "w": 0.8}]
        assert path_proximity("a.md", [], edges) == 0.0

    def test_returns_correct_weight(self):
        edges = [
            {"a": "a.md", "b": "b.md", "w": 0.8},
            {"a": "a.md", "b": "c.md", "w": 0.3},
        ]
        result = path_proximity("a.md", ["b.md"], edges)
        assert result == pytest.approx(0.8, abs=0.001)

    def test_returns_max_across_recent(self):
        edges = [
            {"a": "x.md", "b": "a.md", "w": 0.4},
            {"a": "a.md", "b": "y.md", "w": 0.9},
        ]
        # candidate is "a.md", recent pages are ["x.md", "y.md"]
        result = path_proximity("a.md", ["x.md", "y.md"], edges)
        assert result == pytest.approx(0.9, abs=0.001)

    def test_no_edge_between_pages(self):
        edges = [{"a": "a.md", "b": "b.md", "w": 0.8}]
        result = path_proximity("c.md", ["d.md"], edges)
        assert result == 0.0


# ---------------------------------------------------------------------------
# Cross-wiki edge normalization
# ---------------------------------------------------------------------------


class TestCrossWikiNormalizeEdges:
    """Normalize edges involving two different wikis — each wiki should be
    independently normalizable without one dominating the other."""

    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_cross_wiki_edges_not_over_normalized(self, db, monkeypatch, db_path):
        """When wiki_a != wiki_b, normalizing wiki_a should not touch wiki_b-only edges."""
        self._patch(monkeypatch, db_path)
        now_iso = datetime.now(timezone.utc).isoformat()

        # wiki_a edges (high traffic)
        _upsert_co_access(db, "wiki-a", "p1.md", "wiki-a", "p2.md", 100.0, now_iso)
        _upsert_co_access(db, "wiki-a", "p1.md", "wiki-a", "p3.md", 50.0, now_iso)
        # wiki-b-only edge (low traffic, separate wiki)
        _upsert_co_access(db, "wiki-b", "q1.md", "wiki-b", "q2.md", 10.0, now_iso)
        db.commit()

        normalize_edges("wiki-a")

        db2 = get_db(db_path)
        # wiki-a max edge should be 1.0
        wiki_a_max = db2.execute(
            "SELECT MAX(weight) FROM co_access_edges WHERE wiki_a='wiki-a' AND wiki_b='wiki-a'"
        ).fetchone()[0]
        # wiki-b edge weight should be unchanged (we didn't normalize wiki-b)
        wiki_b_weight = db2.execute(
            "SELECT weight FROM co_access_edges WHERE wiki_a='wiki-b' AND wiki_b='wiki-b'"
        ).fetchone()[0]
        db2.close()
        assert wiki_a_max == pytest.approx(1.0, abs=0.001)
        # wiki-b was not normalized — its raw weight (10.0) has not been touched
        # weight column starts as 0 and gets set only when normalized
        assert wiki_b_weight is None or wiki_b_weight == pytest.approx(0.0, abs=0.01)

    def test_normalize_wiki_with_no_edges_is_idempotent(self, db, monkeypatch, db_path):
        """normalize_edges on a wiki with zero edges must not crash."""
        self._patch(monkeypatch, db_path)
        normalize_edges("nonexistent-wiki")  # should not raise


# ---------------------------------------------------------------------------
# prune_old_paths — NULL last_seen
# ---------------------------------------------------------------------------


class TestPruneNullLastSeen:
    """Paths with NULL last_seen (legacy rows) must be pruned if low-weight."""

    def _patch(self, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))

    def test_prunes_null_last_seen_low_weight_path(self, db, monkeypatch, db_path):
        self._patch(monkeypatch, db_path)
        path_hash = _path_hash("wiki", ["legacy.md", "old.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, last_seen)
               VALUES (?, 'wiki', '["legacy.md", "old.md"]', 2, 0.001, 0.001, 1, NULL)""",
            (path_hash,),
        )
        db.commit()

        prune_old_paths("wiki", weight_threshold=0.05, days_threshold=90)

        db2 = get_db(db_path)
        remaining = db2.execute("SELECT COUNT(*) FROM paths WHERE wiki_name='wiki'").fetchone()[0]
        archived = db2.execute(
            "SELECT COUNT(*) FROM paths_archive WHERE wiki_name='wiki'"
        ).fetchone()[0]
        db2.close()
        # NULL last_seen low-weight path should be pruned (archived)
        assert remaining == 0
        assert archived == 1

    def test_keeps_null_last_seen_high_weight_path(self, db, monkeypatch, db_path):
        """A NULL last_seen path with high weight is kept — weight guards apply first."""
        self._patch(monkeypatch, db_path)
        path_hash = _path_hash("wiki", ["important.md", "legacy.md"])
        db.execute(
            """INSERT INTO paths (path_hash, wiki_name, path, length, raw_weight, weight,
                   traversal_count, last_seen)
               VALUES (?, 'wiki', '["important.md", "legacy.md"]', 2, 0.9, 0.9, 10, NULL)""",
            (path_hash,),
        )
        db.commit()

        prune_old_paths("wiki", weight_threshold=0.05, days_threshold=90)

        db2 = get_db(db_path)
        remaining = db2.execute("SELECT COUNT(*) FROM paths WHERE wiki_name='wiki'").fetchone()[0]
        db2.close()
        assert remaining == 1  # high weight → kept even with NULL last_seen


# ---------------------------------------------------------------------------
# get_graph_stats
# ---------------------------------------------------------------------------


class TestGetGraphStats:
    def test_returns_stats_struct(self, db, monkeypatch, db_path):
        monkeypatch.setattr("agentwiki.graph.get_db", lambda: get_db(db_path))
        # suppress recompute_weights' index/frontmatter reads
        monkeypatch.setattr("agentwiki.graph.get_wiki_dir", lambda name: db_path.parent)
        stats = get_graph_stats("wiki")
        assert stats["wiki_name"] == "wiki"
        assert stats["nodes"] == 0
        assert stats["co_access_edges"] == 0
        assert stats["sequential_edges"] == 0
        assert stats["paths"] == 0
        assert "paths_archived" in stats
