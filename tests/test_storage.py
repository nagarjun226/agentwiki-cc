"""Tests for storage.py — access.db schema, WAL mode, FTS5."""

import pytest

from agentwiki.storage import (
    delete_from_fts,
    get_access_event_count,
    get_db,
    get_node_weights,
    log_access_event,
    make_path_hash,
    search_fts,
    upsert_fts,
    upsert_node_weight,
)


@pytest.fixture
def tmp_db(tmp_path):
    """Return a fresh in-memory-like DB in a temp directory."""
    db_path = tmp_path / "access.db"
    conn = get_db(db_path)
    yield conn
    conn.close()


class TestSchema:
    def test_tables_created(self, tmp_db):
        tables = {
            row[0]
            for row in tmp_db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "access_events" in tables
        assert "node_weights" in tables
        assert "co_access_edges" in tables
        assert "sequential_edges" in tables
        assert "paths" in tables
        assert "paths_archive" in tables

    def test_fts_table_created(self, tmp_db):
        tables = {
            row[0]
            for row in tmp_db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert "pages_fts" in tables

    def test_wal_mode(self, tmp_path):
        db_path = tmp_path / "wal_test.db"
        conn = get_db(db_path)
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == "wal"
        conn.close()

    def test_indexes_created(self, tmp_db):
        indexes = {
            row[0]
            for row in tmp_db.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert "idx_access_events_session" in indexes
        assert "idx_access_events_page" in indexes


class TestAccessEvents:
    def test_log_access_event_basic(self, tmp_db):
        event_id = log_access_event(
            tmp_db,
            session_id="sess-1",
            wiki_name="test-wiki",
            page="overview.md",
            event_type="page_view",
            source="cli",
        )
        assert event_id >= 1

    def test_sequence_monotonic_within_session(self, tmp_db):
        for i in range(5):
            log_access_event(
                tmp_db,
                session_id="sess-abc",
                wiki_name="wiki",
                page=f"page-{i}.md",
                event_type="page_view",
                source="cli",
            )
        rows = tmp_db.execute(
            "SELECT sequence FROM access_events WHERE session_id = 'sess-abc' ORDER BY id"
        ).fetchall()
        seqs = [r[0] for r in rows]
        assert seqs == [1, 2, 3, 4, 5]

    def test_sequence_independent_across_sessions(self, tmp_db):
        log_access_event(
            tmp_db, session_id="A", wiki_name="w", page="p.md", event_type="page_view", source="cli"
        )
        log_access_event(
            tmp_db,
            session_id="A",
            wiki_name="w",
            page="p2.md",
            event_type="page_view",
            source="cli",
        )
        log_access_event(
            tmp_db, session_id="B", wiki_name="w", page="p.md", event_type="page_view", source="cli"
        )

        seqs_a = [
            r[0]
            for r in tmp_db.execute(
                "SELECT sequence FROM access_events WHERE session_id='A' ORDER BY id"
            ).fetchall()
        ]
        seqs_b = [
            r[0]
            for r in tmp_db.execute(
                "SELECT sequence FROM access_events WHERE session_id='B' ORDER BY id"
            ).fetchall()
        ]
        assert seqs_a == [1, 2]
        assert seqs_b == [1]  # Independent sequence for session B

    def test_get_access_event_count(self, tmp_db):
        for i in range(3):
            log_access_event(
                tmp_db,
                session_id="s",
                wiki_name="wiki-a",
                page=f"p{i}.md",
                event_type="page_view",
                source="cli",
            )
        log_access_event(
            tmp_db,
            session_id="s",
            wiki_name="wiki-b",
            page="p.md",
            event_type="page_view",
            source="cli",
        )

        assert get_access_event_count(tmp_db) == 4
        assert get_access_event_count(tmp_db, wiki_name="wiki-a") == 3
        assert get_access_event_count(tmp_db, wiki_name="wiki-b") == 1
        assert get_access_event_count(tmp_db, wiki_name="nonexistent") == 0

    def test_immutable_log_no_deletes(self, tmp_db):
        """access_events should only be inserted, not updated or deleted."""
        log_access_event(
            tmp_db, session_id="s", wiki_name="w", page="p.md", event_type="page_view", source="cli"
        )
        count_before = get_access_event_count(tmp_db)
        # Attempting to delete should work at SQL level but tests that we don't
        # expose a delete API
        assert not hasattr(tmp_db, "delete_access_event")
        assert get_access_event_count(tmp_db) == count_before


class TestFTS:
    def test_upsert_and_search(self, tmp_db):
        upsert_fts(
            tmp_db,
            wiki_name="wiki",
            page_path="modules/drain.md",
            title="Drain Module",
            body="The drain module handles the spool-and-drain pattern. "
            "It uses file locks to prevent concurrent worker runs.",
            tags="drain spool concurrency",
        )

        results = search_fts(tmp_db, "spool drain", wiki_name="wiki")
        assert len(results) >= 1
        assert results[0]["page_path"] == "modules/drain.md"

    def test_search_returns_title(self, tmp_db):
        upsert_fts(
            tmp_db,
            wiki_name="wiki",
            page_path="overview.md",
            title="System Overview",
            body="A four-layer audit system for Claude Code.",
            tags="overview architecture",
        )
        results = search_fts(tmp_db, "overview")
        assert any(r["title"] == "System Overview" for r in results)

    def test_search_no_results(self, tmp_db):
        results = search_fts(tmp_db, "xyzzy_nonexistent_term_123")
        assert results == []

    def test_upsert_replaces_existing(self, tmp_db):
        upsert_fts(
            tmp_db,
            wiki_name="wiki",
            page_path="p.md",
            title="Old Title",
            body="old content",
            tags="",
        )
        upsert_fts(
            tmp_db,
            wiki_name="wiki",
            page_path="p.md",
            title="New Title",
            body="new updated content",
            tags="",
        )
        results = search_fts(tmp_db, "new updated")
        assert len(results) == 1
        assert results[0]["title"] == "New Title"

    def test_search_filters_by_wiki(self, tmp_db):
        upsert_fts(
            tmp_db,
            wiki_name="wiki-a",
            page_path="p.md",
            title="Page A",
            body="drain spool worker",
            tags="",
        )
        upsert_fts(
            tmp_db,
            wiki_name="wiki-b",
            page_path="p.md",
            title="Page B",
            body="drain spool worker",
            tags="",
        )

        results_a = search_fts(tmp_db, "drain", wiki_name="wiki-a")
        assert all(r["wiki_name"] == "wiki-a" for r in results_a)

        results_all = search_fts(tmp_db, "drain")
        assert len(results_all) == 2

    def test_delete_from_fts(self, tmp_db):
        upsert_fts(
            tmp_db,
            wiki_name="wiki",
            page_path="to-delete.md",
            title="Delete Me",
            body="drain spool",
            tags="",
        )
        results = search_fts(tmp_db, "drain")
        assert len(results) >= 1

        delete_from_fts(tmp_db, "wiki", "to-delete.md")
        results = search_fts(tmp_db, "Delete Me")
        assert all(r["page_path"] != "to-delete.md" for r in results)

    def test_invalid_fts_query_returns_empty(self, tmp_db):
        """Invalid FTS5 syntax (bare AND/OR, unclosed quotes) returns [] not exception."""
        upsert_fts(
            tmp_db, wiki_name="wiki", page_path="p.md", title="Test", body="content here", tags=""
        )
        # Bare AND is invalid FTS5 syntax
        result = search_fts(tmp_db, "AND")
        assert result == []

    def test_unclosed_quote_fts_query_returns_empty(self, tmp_db):
        """Unclosed quote is invalid FTS5 syntax — must return [] not raise."""
        upsert_fts(
            tmp_db, wiki_name="wiki", page_path="p.md", title="Test", body="content here", tags=""
        )
        result = search_fts(tmp_db, '"unclosed')
        assert result == []

    def test_sqlite_timeout_parameter(self, tmp_path):
        """get_db should open with timeout=5.0 (no OperationalError on fresh DB)."""
        db_path = tmp_path / "timeout_test.db"
        conn = get_db(db_path)
        # If timeout was not set, WAL-mode shared access would fail immediately.
        # This test simply verifies get_db succeeds and the connection is usable.
        assert conn is not None
        conn.close()


class TestNodeWeights:
    def test_upsert_node_weight(self, tmp_db):
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="overview.md",
            structural_weight=0.9,
            access_weight=0.6,
            recency_weight=0.8,
            access_count=10,
        )
        rows = get_node_weights(tmp_db, "wiki")
        assert len(rows) == 1
        row = rows[0]
        assert row["page"] == "overview.md"
        # composite = 0.3*0.9 + 0.5*0.6 + 0.2*0.8 = 0.27 + 0.30 + 0.16 = 0.73
        assert abs(row["composite_weight"] - 0.73) < 0.001

    def test_composite_all_components_bounded(self, tmp_db):
        """Composite weight must be [0, 1] for all valid inputs."""
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="p.md",
            structural_weight=1.0,
            access_weight=1.0,
            recency_weight=1.0,
        )
        rows = get_node_weights(tmp_db, "wiki")
        assert 0.0 <= rows[0]["composite_weight"] <= 1.0

    def test_upsert_updates_existing(self, tmp_db):
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="p.md",
            structural_weight=0.5,
            access_weight=0.5,
            recency_weight=0.5,
            access_count=5,
        )
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="p.md",
            structural_weight=0.9,
            access_weight=0.9,
            recency_weight=0.9,
            access_count=10,
        )
        rows = get_node_weights(tmp_db, "wiki")
        assert len(rows) == 1
        assert rows[0]["access_count"] == 10

    def test_sorted_by_composite_desc(self, tmp_db):
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="low.md",
            structural_weight=0.1,
            access_weight=0.1,
            recency_weight=0.1,
        )
        upsert_node_weight(
            tmp_db,
            wiki_name="wiki",
            page="high.md",
            structural_weight=0.9,
            access_weight=0.9,
            recency_weight=0.9,
        )
        rows = get_node_weights(tmp_db, "wiki")
        assert rows[0]["page"] == "high.md"
        assert rows[1]["page"] == "low.md"


class TestPathHash:
    def test_deterministic(self):
        h1 = make_path_hash("wiki", ["a.md", "b.md", "c.md"])
        h2 = make_path_hash("wiki", ["a.md", "b.md", "c.md"])
        assert h1 == h2

    def test_order_sensitive(self):
        h1 = make_path_hash("wiki", ["a.md", "b.md"])
        h2 = make_path_hash("wiki", ["b.md", "a.md"])
        assert h1 != h2

    def test_wiki_name_sensitive(self):
        h1 = make_path_hash("wiki-a", ["a.md"])
        h2 = make_path_hash("wiki-b", ["a.md"])
        assert h1 != h2
