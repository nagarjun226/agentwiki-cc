"""Tests for context.py — format_context, _load_weights, _task_relevance, cold-start."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest


@pytest.fixture
def wiki_env(tmp_path, monkeypatch):
    """Redirect AGENTWIKI_DIR to tmp_path for config, context, index, and graph modules."""
    import agentwiki.config as cfg

    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")

    # context.py uses get_graph_dir() and get_pages_dir() which call cfg.AGENTWIKI_DIR
    # at call time (not import time), so patching cfg is sufficient — but index.py and
    # graph.py also read cfg.AGENTWIKI_DIR at call time, so one patch covers all.
    # Suppress the git branch subprocess call to avoid flakiness.
    import agentwiki.context as ctx

    monkeypatch.setattr(ctx, "_get_task_hint", lambda: None)
    return tmp_path


def _make_config(wiki_env: Path, wiki_name: str = "test-wiki") -> object:
    """Write a minimal config.yaml and return a loaded Config."""
    cfg_text = textwrap.dedent(f"""\
        version: '0.1'
        wikis:
          - name: {wiki_name}
            wiki_type: codebase
            template_version: codebase-v1
            enabled: true
            sources: []
        half_life_days: 30
        token_budget: 2000
        max_pages_in_context: 8
    """)
    (wiki_env / "config.yaml").write_text(cfg_text)
    from agentwiki.config import load_config

    return load_config(wiki_env / "config.yaml")


def _make_wiki(wiki_env: Path, name: str) -> Path:
    wiki_dir = wiki_env / "wikis" / name
    (wiki_dir / "pages").mkdir(parents=True)
    return wiki_dir


def _write_page(wiki_dir: Path, rel_path: str, content: str) -> None:
    page = wiki_dir / "pages" / rel_path
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(content)


PAGE = textwrap.dedent("""\
    ---
    type: module
    title: Auth Module
    status: current
    tags: [auth, security]
    pinned: false
    ---

    Auth body content.
""")


# ---------------------------------------------------------------------------
# _load_weights
# ---------------------------------------------------------------------------


class TestLoadWeights:
    def test_returns_none_when_missing(self, wiki_env):
        from agentwiki.context import _load_weights

        assert _load_weights() is None

    def test_returns_none_for_corrupt_json(self, wiki_env):
        graph_dir = wiki_env / "graph"
        graph_dir.mkdir()
        (graph_dir / "weights.json").write_text("not valid json {{")
        from agentwiki.context import _load_weights

        assert _load_weights() is None

    def test_returns_none_for_wrong_schema(self, wiki_env):
        graph_dir = wiki_env / "graph"
        graph_dir.mkdir()
        (graph_dir / "weights.json").write_text('["a", "b", "c"]')
        from agentwiki.context import _load_weights

        assert _load_weights() is None

    def test_returns_data_for_valid_weights(self, wiki_env):
        graph_dir = wiki_env / "graph"
        graph_dir.mkdir()
        data = {"wikis": {"my-wiki": {"nodes": {}, "access_event_count": 5}}}
        (graph_dir / "weights.json").write_text(json.dumps(data))
        from agentwiki.context import _load_weights

        result = _load_weights()
        assert result is not None
        assert "wikis" in result


# ---------------------------------------------------------------------------
# _task_relevance
# ---------------------------------------------------------------------------


class TestTaskRelevance:
    def test_empty_branch_returns_zero(self):
        from agentwiki.context import _task_relevance

        assert _task_relevance({"tags": ["auth"]}, "") == 0.0

    def test_no_overlap_returns_zero(self):
        from agentwiki.context import _task_relevance

        score = _task_relevance({"tags": ["database"]}, "fix/auth-bug")
        assert score == 0.0

    def test_exact_tag_match_returns_nonzero(self):
        from agentwiki.context import _task_relevance

        score = _task_relevance({"tags": ["auth"], "title": ""}, "fix/auth-bug")
        assert score > 0.0

    def test_higher_overlap_scores_higher(self):
        from agentwiki.context import _task_relevance

        low = _task_relevance({"tags": ["auth"], "title": ""}, "fix/auth-security-drain")
        high = _task_relevance(
            {"tags": ["auth", "security", "drain"], "title": ""}, "fix/auth-security-drain"
        )
        assert high > low


# ---------------------------------------------------------------------------
# format_context — no wikis
# ---------------------------------------------------------------------------


class TestFormatContextNoWikis:
    def test_empty_string_when_no_wikis(self, wiki_env):
        """format_context returns '' when no active wikis are configured."""
        from agentwiki.config import Config
        from agentwiki.context import format_context

        config = Config()
        assert format_context(config) == ""

    def test_empty_string_when_all_disabled(self, wiki_env):
        from agentwiki.config import Config, WikiConfig
        from agentwiki.context import format_context

        config = Config(
            wikis=[
                WikiConfig(
                    name="x", wiki_type="codebase", template_version="codebase-v1", enabled=False
                )
            ]
        )
        assert format_context(config) == ""


# ---------------------------------------------------------------------------
# format_context — cold start (0 pages)
# ---------------------------------------------------------------------------


class TestFormatContextColdStart:
    def test_building_message_when_no_pages(self, wiki_env):
        _make_wiki(wiki_env, "test-wiki")
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "test-wiki" in output
        assert "ingest" in output.lower() or "building" in output.lower()

    def test_cold_start_lists_pages_when_few_exist(self, wiki_env):
        wiki_dir = _make_wiki(wiki_env, "test-wiki")
        # Add 3 pages (below cold-start threshold of 10)
        for i in range(3):
            _write_page(wiki_dir, f"page{i}.md", PAGE)
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "test-wiki" in output
        # Should show page listing in cold-start mode
        assert ".md" in output

    def test_cold_start_uses_weights_when_enough_pages_and_events(self, wiki_env):
        """With >= 10 pages AND >= 10 access events, normal (weight-ranked) format is used."""
        wiki_dir = _make_wiki(wiki_env, "test-wiki")
        for i in range(12):
            _write_page(wiki_dir, f"page{i}.md", PAGE)
        # Write a weights.json with enough access events
        graph_dir = wiki_env / "graph"
        graph_dir.mkdir()
        weights = {
            "wikis": {
                "test-wiki": {
                    "nodes": {
                        "page0.md": {
                            "composite_weight": 0.8,
                            "tags": ["auth"],
                            "title": "Auth Module",
                            "pinned": False,
                            "status": "current",
                        }
                    },
                    "paths": [],
                    "co_edges": [],
                    "stale_pages": [],
                    "access_event_count": 15,
                }
            }
        }
        (graph_dir / "weights.json").write_text(json.dumps(weights))
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        # Normal mode output has a different header format
        assert "test-wiki" in output
        assert len(output) > 50  # non-trivial output

    def test_output_includes_help_commands(self, wiki_env):
        """Context output should always end with actionable commands."""
        _make_wiki(wiki_env, "test-wiki")
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "agentwiki" in output


# ---------------------------------------------------------------------------
# format_context — normal (weight-ranked) mode
# ---------------------------------------------------------------------------

PINNED_PAGE = """\
---
type: overview
title: Overview
status: current
tags: [overview]
pinned: true
---

Overview body.
"""

CURRENT_PAGE = """\
---
type: module
title: {title}
status: current
tags: [{tag}]
pinned: false
---

Body content here for testing.
"""

STALE_PAGE = """\
---
type: module
title: Stale Module
status: stale
tags: [stale]
pinned: false
---

Stale body content.
"""


def _make_weights(
    wiki_env: Path,
    wiki_name: str,
    nodes: dict,
    access_event_count: int = 15,
    paths: list | None = None,
    co_edges: list | None = None,
    stale_pages: list | None = None,
) -> None:
    """Write a weights.json to the test wiki_env."""
    graph_dir = wiki_env / "graph"
    graph_dir.mkdir(exist_ok=True)
    data = {
        "wikis": {
            wiki_name: {
                "nodes": nodes,
                "paths": paths or [],
                "co_edges": co_edges or [],
                "stale_pages": stale_pages or [],
                "access_event_count": access_event_count,
            }
        }
    }
    (graph_dir / "weights.json").write_text(json.dumps(data))


class TestFormatContextNormalMode:
    """Weight-ranked mode triggers when >= 10 pages AND >= 10 access events exist."""

    WIKI = "test-wiki"  # matches _make_config default

    def _setup_wiki(self, wiki_env, n_pages=12):
        """Create n pages under test-wiki and return the wiki_dir."""
        wiki_dir = _make_wiki(wiki_env, self.WIKI)
        for i in range(n_pages):
            _write_page(
                wiki_dir, f"page{i}.md", CURRENT_PAGE.format(title=f"Page {i}", tag=f"tag{i}")
            )
        return wiki_dir

    def test_normal_mode_triggered_with_enough_pages_and_events(self, wiki_env):
        """With >= 10 pages and >= 10 events, output contains weight label markers."""
        self._setup_wiki(wiki_env)
        _make_weights(
            wiki_env,
            self.WIKI,
            nodes={
                "page0.md": {
                    "composite": 0.9,
                    "tags": ["tag0"],
                    "title": "Page 0",
                    "pinned": False,
                    "status": "current",
                },
            },
            access_event_count=15,
        )
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        # Normal mode uses weight labels: HIGH, MED, LOW, PIN, STALE
        assert any(marker in output for marker in ["HIGH", "MED", "LOW", "★", "⚠"])

    def test_pinned_pages_surface_at_top(self, wiki_env):
        """Pinned pages should score highest (composite + 2.0 bonus) and appear first."""
        wiki_dir = self._setup_wiki(wiki_env)
        _write_page(wiki_dir, "pinned.md", PINNED_PAGE)
        # pinned page has low composite but 2.0 bonus; regular page has high composite
        _make_weights(
            wiki_env,
            self.WIKI,
            nodes={
                f"page{i}.md": {
                    "composite": 0.8,
                    "tags": [f"tag{i}"],
                    "title": f"Page {i}",
                    "pinned": False,
                    "status": "current",
                }
                for i in range(12)
            }
            | {
                "pinned.md": {
                    "composite": 0.1,
                    "tags": ["overview"],
                    "title": "Overview",
                    "pinned": True,
                    "status": "current",
                },
            },
            access_event_count=20,
        )
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "PIN" in output
        pin_pos = output.find("PIN")
        # PIN marker must appear before any HIGH marker
        high_pos = output.find("HIGH")
        if high_pos != -1:
            assert pin_pos < high_pos

    def test_stale_pages_get_attention_marker(self, wiki_env):
        """Stale pages should show the ⚠ STALE marker in output."""
        wiki_dir = self._setup_wiki(wiki_env)
        _write_page(wiki_dir, "stale.md", STALE_PAGE)
        _make_weights(
            wiki_env,
            self.WIKI,
            nodes={
                f"page{i}.md": {
                    "composite": 0.5,
                    "tags": [f"tag{i}"],
                    "title": f"Page {i}",
                    "pinned": False,
                    "status": "current",
                }
                for i in range(12)
            }
            | {
                "stale.md": {
                    "composite": 0.3,
                    "tags": ["stale"],
                    "title": "Stale Module",
                    "pinned": False,
                    "status": "stale",
                },
            },
            stale_pages=[{"page": "stale.md"}],
            access_event_count=20,
        )
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "STALE" in output

    def test_high_weight_pages_ranked_above_low_weight(self, wiki_env):
        """High composite weight page should appear before low weight page in output."""
        # Use n_pages=5 so total nodes (5 + high + low = 7) fit within max_pages_in_context=8
        wiki_dir = self._setup_wiki(wiki_env, n_pages=5)
        _write_page(wiki_dir, "high.md", CURRENT_PAGE.format(title="High Page", tag="high"))
        _write_page(wiki_dir, "low.md", CURRENT_PAGE.format(title="Low Page", tag="low"))
        nodes = {
            f"page{i}.md": {
                "composite": 0.3,
                "tags": [f"tag{i}"],
                "title": f"Page {i}",
                "pinned": False,
                "status": "current",
            }
            for i in range(5)
        }
        nodes["high.md"] = {
            "composite": 0.95,
            "tags": ["high"],
            "title": "High Page",
            "pinned": False,
            "status": "current",
        }
        nodes["low.md"] = {
            "composite": 0.1,
            "tags": ["low"],
            "title": "Low Page",
            "pinned": False,
            "status": "current",
        }
        # Also write 5 more pages on disk (not in nodes) to meet cold-start page count threshold
        for i in range(5, 12):
            _write_page(
                wiki_dir, f"extra{i}.md", CURRENT_PAGE.format(title=f"Extra {i}", tag=f"ex{i}")
            )
        _make_weights(wiki_env, self.WIKI, nodes=nodes, access_event_count=20)
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        # high.md must appear before low.md
        assert output.index("high.md") < output.index("low.md")

    def test_task_hint_shown_in_output(self, wiki_env, monkeypatch):
        """Branch name from git should appear in normal-mode output as task hint."""
        self._setup_wiki(wiki_env)
        _make_weights(
            wiki_env,
            self.WIKI,
            nodes={
                f"page{i}.md": {
                    "composite": 0.5,
                    "tags": [f"tag{i}"],
                    "title": f"Page {i}",
                    "pinned": False,
                    "status": "current",
                }
                for i in range(12)
            },
            access_event_count=15,
        )
        import agentwiki.context as ctx_mod

        monkeypatch.setattr(ctx_mod, "_get_task_hint", lambda: "fix/auth-overhaul")
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "auth-overhaul" in output or "Task hint" in output

    def test_pages_missing_on_disk_are_skipped(self, wiki_env):
        """Pages in weights.json that no longer exist on disk are silently skipped."""
        self._setup_wiki(wiki_env)
        nodes = {
            f"page{i}.md": {
                "composite": 0.5,
                "tags": [f"tag{i}"],
                "title": f"Page {i}",
                "pinned": False,
                "status": "current",
            }
            for i in range(12)
        }
        # Add a ghost page (not on disk)
        nodes["ghost-deleted.md"] = {
            "composite": 0.99,
            "tags": [],
            "title": "Ghost",
            "pinned": False,
            "status": "current",
        }
        _make_weights(wiki_env, self.WIKI, nodes=nodes, access_event_count=20)
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "ghost-deleted.md" not in output

    def test_path_shown_when_space_available(self, wiki_env):
        """A top myelinated path should appear in output when token budget allows."""
        self._setup_wiki(wiki_env)
        _make_weights(
            wiki_env,
            self.WIKI,
            nodes={
                f"page{i}.md": {
                    "composite": 0.5,
                    "tags": [f"tag{i}"],
                    "title": f"Page {i}",
                    "pinned": False,
                    "status": "current",
                }
                for i in range(12)
            },
            paths=[
                {
                    "pages": ["page0.md", "page1.md"],
                    "weight": 0.8,
                    "label": "auth → drain workflow",
                }
            ],
            access_event_count=20,
        )
        config = _make_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "PATH" in output or "auth" in output


# ---------------------------------------------------------------------------
# format_context — multi-wiki
# ---------------------------------------------------------------------------


class TestFormatContextMultiWiki:
    """Two active wikis should each get their own context block."""

    def _make_two_wiki_config(self, wiki_env: Path):
        cfg_text = textwrap.dedent("""\
            version: '0.1'
            wikis:
              - name: wiki-a
                wiki_type: codebase
                template_version: codebase-v1
                enabled: true
                sources: []
              - name: wiki-b
                wiki_type: generic
                template_version: generic-v1
                enabled: true
                sources: []
            half_life_days: 30
            token_budget: 2000
            max_pages_in_context: 8
        """)
        (wiki_env / "config.yaml").write_text(cfg_text)
        from agentwiki.config import load_config

        return load_config(wiki_env / "config.yaml")

    def test_both_wiki_names_appear_in_output(self, wiki_env):
        """Both wikis should produce named blocks in the combined output."""
        _make_wiki(wiki_env, "wiki-a")
        _make_wiki(wiki_env, "wiki-b")
        config = self._make_two_wiki_config(wiki_env)
        from agentwiki.context import format_context

        output = format_context(config)
        assert "wiki-a" in output
        assert "wiki-b" in output

    def test_disabled_wiki_excluded(self, wiki_env):
        """A disabled wiki should not appear in context output."""
        _make_wiki(wiki_env, "wiki-a")
        _make_wiki(wiki_env, "wiki-b")
        cfg_text = textwrap.dedent("""\
            version: '0.1'
            wikis:
              - name: wiki-a
                wiki_type: codebase
                template_version: codebase-v1
                enabled: true
                sources: []
              - name: wiki-b
                wiki_type: generic
                template_version: generic-v1
                enabled: false
                sources: []
            half_life_days: 30
            token_budget: 2000
            max_pages_in_context: 8
        """)
        (wiki_env / "config.yaml").write_text(cfg_text)
        from agentwiki.config import load_config
        from agentwiki.context import format_context

        config = load_config(wiki_env / "config.yaml")
        output = format_context(config)
        assert "wiki-a" in output
        assert "wiki-b" not in output

    def test_token_budget_split_across_wikis(self, wiki_env):
        """With 2 wikis, each gets token_budget/2 characters (approximately)."""
        for name in ("wiki-a", "wiki-b"):
            _make_wiki(wiki_env, name)
        config = self._make_two_wiki_config(wiki_env)
        from agentwiki.context import CHARS_PER_TOKEN, format_context

        output = format_context(config)
        # Total output should not wildly exceed token_budget * CHARS_PER_TOKEN
        assert len(output) < config.token_budget * CHARS_PER_TOKEN * 3  # generous bound


# ---------------------------------------------------------------------------
# config.py — ingest_model default consistency
# ---------------------------------------------------------------------------


class TestConfigIngestModelDefault:
    def test_dataclass_default_is_dated_model(self):
        """Config() default must use the full dated model ID, not a bare alias."""
        from agentwiki.config import Config

        cfg = Config()
        assert cfg.ingest_model == "claude-sonnet-4-6-20250514"

    def test_load_config_fallback_is_dated_model(self, wiki_env):
        """When ingest_model key absent from YAML, load_config must return dated model ID."""
        # Write config without ingest_model key
        (wiki_env / "config.yaml").write_text("version: '0.1'\nwikis: []\nhalf_life_days: 30\n")
        from agentwiki.config import load_config

        cfg = load_config(wiki_env / "config.yaml")
        assert cfg.ingest_model == "claude-sonnet-4-6-20250514", (
            f"Expected dated model ID, got: {cfg.ingest_model!r}"
        )


# ---------------------------------------------------------------------------
# config.py — cold_start_min_pages / cold_start_min_events thresholds
# ---------------------------------------------------------------------------


class TestColdStartThresholdConfig:
    def test_dataclass_defaults_are_ten(self):
        """Config() defaults for cold-start thresholds must be 10."""
        from agentwiki.config import Config

        cfg = Config()
        assert cfg.cold_start_min_pages == 10
        assert cfg.cold_start_min_events == 10

    def test_custom_thresholds_loaded_from_yaml(self, wiki_env):
        """load_config reads cold_start_min_pages and cold_start_min_events from YAML."""
        (wiki_env / "config.yaml").write_text(
            "version: '0.1'\nwikis: []\ncold_start_min_pages: 5\ncold_start_min_events: 3\n"
        )
        from agentwiki.config import load_config

        cfg = load_config(wiki_env / "config.yaml")
        assert cfg.cold_start_min_pages == 5
        assert cfg.cold_start_min_events == 3

    def test_low_threshold_triggers_weight_mode_earlier(self, wiki_env):
        """With cold_start_min_pages=3, wiki with 4 pages and enough events uses weight mode."""
        wiki_dir = _make_wiki(wiki_env, "test-wiki")
        for i in range(4):
            _write_page(
                wiki_dir, f"page{i}.md", CURRENT_PAGE.format(title=f"Page {i}", tag=f"t{i}")
            )
        _make_weights(
            wiki_env,
            "test-wiki",
            nodes={
                f"page{i}.md": {
                    "composite": 0.5,
                    "tags": [f"t{i}"],
                    "title": f"Page {i}",
                    "pinned": False,
                    "status": "current",
                }
                for i in range(4)
            },
            access_event_count=5,
        )
        # Write config with low thresholds so 4 pages + 5 events qualifies for normal mode
        cfg_text = """\
version: '0.1'
wikis:
  - name: test-wiki
    wiki_type: codebase
    template_version: codebase-v1
    enabled: true
    sources: []
token_budget: 2000
max_pages_in_context: 8
cold_start_min_pages: 3
cold_start_min_events: 3
"""
        (wiki_env / "config.yaml").write_text(cfg_text)
        from agentwiki.config import load_config
        from agentwiki.context import format_context

        config = load_config(wiki_env / "config.yaml")
        output = format_context(config)
        # Normal mode shows weight markers; cold-start would say "building" or "ingest"
        assert any(marker in output for marker in ["HIGH", "MED", "LOW", "★", "⚠"])
