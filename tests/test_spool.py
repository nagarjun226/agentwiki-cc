"""Tests for spool.py — job queue write, read, dead-letter."""

import json

import pytest

from agentwiki.spool import dead_letter_spool, delete_spool_file, read_spool_files, write_spool


@pytest.fixture(autouse=True)
def isolate_spool(tmp_path, monkeypatch):
    """Override AGENTWIKI_DIR so spool operations use tmp_path."""
    monkeypatch.setenv("AGENTWIKI_DIR", str(tmp_path))
    # Re-import config so get_spool_dir picks up the new env var
    import agentwiki.config as cfg_mod

    monkeypatch.setattr(cfg_mod, "AGENTWIKI_DIR", tmp_path)
    import agentwiki.spool as spool_mod

    monkeypatch.setattr(spool_mod, "get_spool_dir", lambda: tmp_path / "spool")
    yield


class TestWriteSpool:
    def test_write_creates_json_file(self, tmp_path):
        path = write_spool("ingest-initial", "my-wiki", {"sources": ["/src"]})
        assert path.exists()
        assert path.suffix == ".json"

    def test_write_content_structure(self, tmp_path):
        path = write_spool("ingest-initial", "my-wiki", {"sources": ["/src"]})
        data = json.loads(path.read_text())
        assert data["operation"] == "ingest-initial"
        assert data["wiki_name"] == "my-wiki"
        assert data["payload"] == {"sources": ["/src"]}
        assert "timestamp" in data

    def test_write_atomic_no_tmp_left_behind(self, tmp_path):
        write_spool("lint", "w", {})
        spool_dir = tmp_path / "spool"
        tmp_files = list(spool_dir.glob("*.tmp"))
        assert tmp_files == [], "No .tmp files should remain after write"

    def test_write_unique_filenames_concurrent(self, tmp_path):
        paths = [write_spool("lint", "w", {}) for _ in range(5)]
        assert len(set(p.name for p in paths)) == 5


class TestReadSpoolFiles:
    def test_reads_in_sorted_order(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        # Write files with predictable names (older timestamps first)
        for i, ts in enumerate([1000, 2000, 3000]):
            f = spool_dir / f"{ts}-99-{i:016x}.json"
            f.write_text(
                json.dumps(
                    {"operation": f"op{i}", "wiki_name": "w", "timestamp": "t", "payload": {}}
                )
            )
        items = read_spool_files()
        ops = [data["operation"] for _, data in items]
        assert ops == ["op0", "op1", "op2"]

    def test_skips_tmp_files(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        (spool_dir / "job.json.tmp").write_text(
            '{"operation":"x","wiki_name":"w","timestamp":"t","payload":{}}'
        )
        items = read_spool_files()
        assert items == []

    def test_corrupt_json_goes_to_dead_letter(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        bad = spool_dir / "1000-1-bad.json"
        bad.write_text("{not valid json {{{{")
        items = read_spool_files()
        # Corrupt file should NOT appear in returned items
        assert items == []
        # Corrupt file should be moved to dead-letter
        dlq = spool_dir / "dead-letter" / "1000-1-bad.json"
        assert dlq.exists(), "Corrupt spool file should be dead-lettered"

    def test_empty_spool_dir_returns_empty(self, tmp_path):
        assert read_spool_files() == []

    def test_nonexistent_spool_dir_returns_empty(self, tmp_path):
        # spool dir never created
        assert read_spool_files() == []


class TestDeadLetter:
    def test_dead_letter_moves_file(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        job = spool_dir / "job.json"
        job.write_text('{"operation":"test","wiki_name":"w","timestamp":"t","payload":{}}')

        dead_letter_spool(job, "test error")

        dlq = spool_dir / "dead-letter" / "job.json"
        assert dlq.exists()
        assert not job.exists()

    def test_dead_letter_writes_error_file(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        job = spool_dir / "job.json"
        job.write_text("{}")

        dead_letter_spool(job, "something went wrong")

        error_file = spool_dir / "dead-letter" / "job.json.error"
        assert error_file.exists()
        assert "something went wrong" in error_file.read_text()


class TestDeleteSpoolFile:
    def test_delete_removes_file(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        job = spool_dir / "job.json"
        job.write_text("{}")
        delete_spool_file(job)
        assert not job.exists()

    def test_delete_missing_file_is_noop(self, tmp_path):
        spool_dir = tmp_path / "spool"
        spool_dir.mkdir()
        missing = spool_dir / "nonexistent.json"
        delete_spool_file(missing)  # Should not raise
