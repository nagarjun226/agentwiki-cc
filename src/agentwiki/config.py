"""Configuration management for AgentWiki-CC.

Reads/writes ~/.nativeagents/plugins/agentwiki/config.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from nativeagents_sdk.paths import deprecated_env_path, plugin_dir

# Legacy AGENTWIKI_DIR honoured until SDK v0.3.0; then dropped.
AGENTWIKI_DIR = deprecated_env_path("AGENTWIKI_DIR", default=plugin_dir("agentwiki"))
CONFIG_PATH = AGENTWIKI_DIR / "config.yaml"


@dataclass
class WikiSource:
    path: str
    last_ingest: str | None = None  # ISO timestamp
    last_commit: str | None = None  # git commit SHA at last ingest


@dataclass
class WikiConfig:
    name: str
    wiki_type: str  # codebase | product | customer | team | directory | custom
    template_version: str  # e.g. codebase-v1
    sources: list[WikiSource] = field(default_factory=list)
    enabled: bool = True
    created_at: str | None = None


@dataclass
class Config:
    wikis: list[WikiConfig] = field(default_factory=list)
    # Behavioral graph settings
    half_life_days: int = 30
    # Context injection settings
    token_budget: int = 500  # max tokens for SessionStart context block
    max_pages_in_context: int = 8  # max pages to list
    cold_start_min_pages: int = 10  # minimum pages before weight-ranked mode activates
    cold_start_min_events: int = 10  # minimum access events before weight-ranked mode activates
    # Worker settings
    model: str = "claude-haiku-4-5-20251001"
    ingest_model: str = "claude-sonnet-4-6-20250514"
    # Hook settings
    hooks_registered: bool = False
    # Cron settings
    cron_registered: bool = False
    version: str = "0.1"


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Load config from YAML. Returns default Config if file doesn't exist."""
    if not path.exists():
        return Config()
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    return _parse_config(data)


def save_config(config: Config, path: Path = CONFIG_PATH) -> None:
    """Write config to YAML, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        yaml.dump(_serialize_config(config), f, default_flow_style=False, sort_keys=False)


def _parse_config(data: dict[str, Any]) -> Config:
    wikis = []
    for w in data.get("wikis", []):
        # Skip malformed wiki entries (e.g. config hand-edited with missing keys)
        if "name" not in w or "wiki_type" not in w or "template_version" not in w:
            continue
        sources = [
            WikiSource(
                path=s["path"],
                last_ingest=s.get("last_ingest"),
                last_commit=s.get("last_commit"),
            )
            for s in w.get("sources", [])
            if isinstance(s, dict) and "path" in s
        ]
        wikis.append(
            WikiConfig(
                name=w["name"],
                wiki_type=w["wiki_type"],
                template_version=w["template_version"],
                sources=sources,
                enabled=w.get("enabled", True),
                created_at=w.get("created_at"),
            )
        )
    return Config(
        wikis=wikis,
        half_life_days=data.get("half_life_days", 30),
        token_budget=data.get("token_budget", 500),
        max_pages_in_context=data.get("max_pages_in_context", 8),
        model=data.get("model", "claude-haiku-4-5-20251001"),
        ingest_model=data.get("ingest_model", "claude-sonnet-4-6-20250514"),
        cold_start_min_pages=data.get("cold_start_min_pages", 10),
        cold_start_min_events=data.get("cold_start_min_events", 10),
        hooks_registered=data.get("hooks_registered", False),
        cron_registered=data.get("cron_registered", False),
        version=data.get("version", "0.1"),
    )


def _serialize_config(config: Config) -> dict[str, Any]:
    return {
        "version": config.version,
        "wikis": [
            {
                "name": w.name,
                "wiki_type": w.wiki_type,
                "template_version": w.template_version,
                "enabled": w.enabled,
                "created_at": w.created_at,
                "sources": [
                    {
                        "path": s.path,
                        "last_ingest": s.last_ingest,
                        "last_commit": s.last_commit,
                    }
                    for s in w.sources
                ],
            }
            for w in config.wikis
        ],
        "half_life_days": config.half_life_days,
        "token_budget": config.token_budget,
        "max_pages_in_context": config.max_pages_in_context,
        "cold_start_min_pages": config.cold_start_min_pages,
        "cold_start_min_events": config.cold_start_min_events,
        "model": config.model,
        "ingest_model": config.ingest_model,
        "hooks_registered": config.hooks_registered,
        "cron_registered": config.cron_registered,
    }


def get_wiki(config: Config, name: str) -> WikiConfig | None:
    """Find a wiki by name."""
    for w in config.wikis:
        if w.name == name:
            return w
    return None


def get_wiki_dir(wiki_name: str) -> Path:
    return AGENTWIKI_DIR / "wikis" / wiki_name


def get_pages_dir(wiki_name: str) -> Path:
    return get_wiki_dir(wiki_name) / "pages"


def get_spool_dir() -> Path:
    return AGENTWIKI_DIR / "spool"


def get_graph_dir() -> Path:
    return AGENTWIKI_DIR / "graph"


def get_worker_dir() -> Path:
    return AGENTWIKI_DIR / "worker"


def get_bin_dir() -> Path:
    return AGENTWIKI_DIR / "bin"
