"""Tests for config.py — config.yaml reading and writing."""

import pytest

from agentwiki.config import (
    Config,
    WikiConfig,
    WikiSource,
    _parse_config,
    get_wiki,
    load_config,
    save_config,
)


@pytest.fixture
def tmp_config(tmp_path):
    return tmp_path / "config.yaml"


class TestLoadConfig:
    def test_returns_default_when_missing(self, tmp_config):
        config = load_config(tmp_config)
        assert isinstance(config, Config)
        assert config.wikis == []
        assert config.half_life_days == 30
        assert config.token_budget == 500

    def test_loads_written_config(self, tmp_config):
        config = Config(
            wikis=[
                WikiConfig(
                    name="test-wiki",
                    wiki_type="codebase",
                    template_version="codebase-v1",
                    sources=[WikiSource(path="/tmp/src")],
                )
            ],
            half_life_days=14,
        )
        save_config(config, tmp_config)
        loaded = load_config(tmp_config)
        assert len(loaded.wikis) == 1
        assert loaded.wikis[0].name == "test-wiki"
        assert loaded.wikis[0].wiki_type == "codebase"
        assert loaded.wikis[0].sources[0].path == "/tmp/src"
        assert loaded.half_life_days == 14

    def test_roundtrip_preserves_all_fields(self, tmp_config):
        config = Config(
            wikis=[
                WikiConfig(
                    name="my-wiki",
                    wiki_type="product",
                    template_version="product-v1",
                    sources=[
                        WikiSource(path="/src/a", last_ingest="2026-01-01T00:00:00"),
                        WikiSource(path="/src/b"),
                    ],
                    enabled=True,
                    created_at="2026-04-14T10:00:00",
                )
            ],
            half_life_days=60,
            token_budget=800,
            model="claude-haiku-4-5-20251001",
            hooks_registered=True,
        )
        save_config(config, tmp_config)
        loaded = load_config(tmp_config)

        w = loaded.wikis[0]
        assert w.name == "my-wiki"
        assert w.wiki_type == "product"
        assert len(w.sources) == 2
        assert w.sources[0].last_ingest == "2026-01-01T00:00:00"
        assert w.sources[1].last_ingest is None
        assert loaded.half_life_days == 60
        assert loaded.token_budget == 800
        assert loaded.hooks_registered is True

    def test_empty_yaml_returns_default(self, tmp_config):
        tmp_config.write_text("")
        config = load_config(tmp_config)
        assert config.wikis == []


class TestGetWiki:
    def test_finds_existing_wiki(self):
        config = Config(
            wikis=[
                WikiConfig(name="wiki-a", wiki_type="codebase", template_version="codebase-v1"),
                WikiConfig(name="wiki-b", wiki_type="product", template_version="product-v1"),
            ]
        )
        w = get_wiki(config, "wiki-b")
        assert w is not None
        assert w.name == "wiki-b"

    def test_returns_none_for_missing(self):
        config = Config(wikis=[])
        assert get_wiki(config, "nonexistent") is None


class TestParseConfig:
    def test_handles_empty_dict(self):
        config = _parse_config({})
        assert config.wikis == []
        assert config.half_life_days == 30

    def test_parses_wiki_with_no_sources(self):
        config = _parse_config(
            {"wikis": [{"name": "w", "wiki_type": "codebase", "template_version": "codebase-v1"}]}
        )
        assert len(config.wikis) == 1
        assert config.wikis[0].sources == []

    def test_skips_wiki_missing_required_keys(self):
        """Malformed wiki entries (hand-edited config) are skipped, not crash."""
        config = _parse_config(
            {
                "wikis": [
                    {"name": "valid", "wiki_type": "codebase", "template_version": "codebase-v1"},
                    {"wiki_type": "codebase"},  # missing name
                    {"name": "no-type", "template_version": "codebase-v1"},  # missing wiki_type
                ]
            }
        )
        assert len(config.wikis) == 1
        assert config.wikis[0].name == "valid"

    def test_skips_source_entry_missing_path(self):
        """Source entries without 'path' key are skipped."""
        config = _parse_config(
            {
                "wikis": [
                    {
                        "name": "w",
                        "wiki_type": "codebase",
                        "template_version": "codebase-v1",
                        "sources": [{"path": "/good"}, {"last_ingest": "2026-01-01"}],
                    }
                ]
            }
        )
        assert len(config.wikis[0].sources) == 1
        assert config.wikis[0].sources[0].path == "/good"
