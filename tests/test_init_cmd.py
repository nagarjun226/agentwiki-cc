"""Tests for init_cmd.py — directory creation, hook registration, template copying."""

from __future__ import annotations

import json
import os

import pytest

# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def agentwiki_env(tmp_path, monkeypatch):
    """Redirect AGENTWIKI_DIR to tmp_path and return it."""
    import agentwiki.config as cfg

    monkeypatch.setattr(cfg, "AGENTWIKI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_PATH", tmp_path / "config.yaml")

    original_load = cfg.load_config
    original_save = cfg.save_config

    def patched_load(path=None):
        return original_load(path or tmp_path / "config.yaml")

    def patched_save(config, path=None):
        return original_save(config, path or tmp_path / "config.yaml")

    monkeypatch.setattr(cfg, "load_config", patched_load)
    monkeypatch.setattr(cfg, "save_config", patched_save)

    import agentwiki.init_cmd as ic

    monkeypatch.setattr(ic, "AGENTWIKI_DIR", tmp_path)

    return tmp_path


# ---------------------------------------------------------------------------
# _create_agentwiki_dir
# ---------------------------------------------------------------------------


class TestCreateAgentwikiDir:
    def test_creates_required_directories(self, agentwiki_env):
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()
        assert (agentwiki_env / "wikis").is_dir()
        assert (agentwiki_env / "spool").is_dir()
        assert (agentwiki_env / "graph").is_dir()
        assert (agentwiki_env / "worker").is_dir()
        assert (agentwiki_env / "bin").is_dir()

    def test_creates_hook_script(self, agentwiki_env):
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()
        hook = agentwiki_env / "bin" / "agentwiki-hook.sh"
        assert hook.exists()
        assert os.access(hook, os.X_OK)

    def test_hook_script_has_full_path(self, agentwiki_env):
        """Hook script must use full path to agentwiki, not bare 'agentwiki'."""
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()
        hook = agentwiki_env / "bin" / "agentwiki-hook.sh"
        content = hook.read_text()
        # Should contain a quoted/absolute path, not bare 'agentwiki'
        assert '"agentwiki"' not in content or "/" in content.split('"agentwiki"')[0]

    def test_idempotent(self, agentwiki_env):
        """Running twice should not fail or duplicate files."""
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()
        _create_agentwiki_dir()  # should not raise
        assert (agentwiki_env / "bin" / "agentwiki-hook.sh").exists()


# ---------------------------------------------------------------------------
# _create_wiki_dir
# ---------------------------------------------------------------------------


class TestCreateWikiDir:
    def test_creates_pages_directory(self, agentwiki_env):
        from agentwiki.init_cmd import _create_wiki_dir

        wiki_dir = _create_wiki_dir("my-wiki", "codebase", "codebase-v1")
        assert (wiki_dir / "pages").is_dir()

    def test_creates_index_and_log(self, agentwiki_env):
        from agentwiki.init_cmd import _create_wiki_dir

        wiki_dir = _create_wiki_dir("my-wiki", "codebase", "codebase-v1")
        assert (wiki_dir / "index.md").exists()
        assert (wiki_dir / "log.md").exists()

    def test_codebase_template_creates_subdirs(self, agentwiki_env):
        from agentwiki.init_cmd import _create_wiki_dir

        wiki_dir = _create_wiki_dir("my-wiki", "codebase", "codebase-v1")
        pages = wiki_dir / "pages"
        assert (pages / "modules").is_dir()
        assert (pages / "decisions").is_dir()

    def test_generic_template_creates_subdirs(self, agentwiki_env):
        from agentwiki.init_cmd import _create_wiki_dir

        wiki_dir = _create_wiki_dir("my-wiki", "generic", "generic-v1")
        pages = wiki_dir / "pages"
        assert (pages / "how-to").is_dir() or (pages / "concepts").is_dir()

    def test_worker_prompts_exist(self, agentwiki_env):
        from agentwiki.init_cmd import _create_wiki_dir

        wiki_dir = _create_wiki_dir("my-wiki", "codebase", "codebase-v1")
        prompts_dir = wiki_dir / "worker-prompts"
        assert prompts_dir.is_dir()
        assert (prompts_dir / "ingest-initial.md").exists()


# ---------------------------------------------------------------------------
# _create_minimal_wiki_structure
# ---------------------------------------------------------------------------


class TestCreateMinimalWikiStructure:
    def test_creates_wiki_md(self, tmp_path):
        from agentwiki.init_cmd import _create_minimal_wiki_structure

        wiki_dir = tmp_path / "test-wiki"
        _create_minimal_wiki_structure(wiki_dir, "test-wiki", "generic")
        assert (wiki_dir / "WIKI.md").exists()
        assert "test-wiki" in (wiki_dir / "WIKI.md").read_text()

    def test_creates_worker_prompts(self, tmp_path):
        from agentwiki.init_cmd import _create_minimal_wiki_structure

        wiki_dir = tmp_path / "test-wiki"
        _create_minimal_wiki_structure(wiki_dir, "test-wiki", "generic")
        assert (wiki_dir / "worker-prompts" / "ingest-initial.md").exists()
        assert (wiki_dir / "worker-prompts" / "update-stale.md").exists()

    def test_lint_rules_created(self, tmp_path):
        from agentwiki.init_cmd import _create_minimal_wiki_structure

        wiki_dir = tmp_path / "test-wiki"
        _create_minimal_wiki_structure(wiki_dir, "test-wiki", "generic")
        assert (wiki_dir / "lint-rules.yaml").exists()


# ---------------------------------------------------------------------------
# _register_hooks
# ---------------------------------------------------------------------------


class TestRegisterHooks:
    def test_creates_settings_when_none_exist(self, agentwiki_env, tmp_path, monkeypatch):
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()

        settings_path = tmp_path / "claude_settings.json"
        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [settings_path])

        from agentwiki.init_cmd import _register_hooks

        _register_hooks()

        assert settings_path.exists()
        data = json.loads(settings_path.read_text())
        assert "hooks" in data
        assert len(data["hooks"]["SessionStart"]) == 1
        assert len(data["hooks"]["Stop"]) == 1

    def test_hook_commands_use_absolute_paths(self, agentwiki_env, tmp_path, monkeypatch):
        """Hook commands must NOT use ~ — Claude Code does not expand tildes."""
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()

        settings_path = tmp_path / "claude_settings.json"
        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [settings_path])

        from agentwiki.init_cmd import _register_hooks

        _register_hooks()

        data = json.loads(settings_path.read_text())
        for hook_entry in data["hooks"].get("SessionStart", []):
            cmd = hook_entry.get("command", "")
            assert not cmd.startswith("~"), f"Tilde not expanded in hook command: {cmd}"
        for hook_entry in data["hooks"].get("Stop", []):
            cmd = hook_entry.get("command", "")
            assert not cmd.startswith("~"), f"Tilde not expanded in hook command: {cmd}"

    def test_idempotent_registration(self, agentwiki_env, tmp_path, monkeypatch):
        """Running _register_hooks twice should not duplicate entries."""
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()

        settings_path = tmp_path / "claude_settings.json"
        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [settings_path])

        from agentwiki.init_cmd import _register_hooks

        _register_hooks()
        _register_hooks()

        data = json.loads(settings_path.read_text())
        assert len(data["hooks"]["SessionStart"]) == 1
        assert len(data["hooks"]["Stop"]) == 1

    def test_merges_into_existing_settings(self, agentwiki_env, tmp_path, monkeypatch):
        """Hook registration should not erase other settings.json content."""
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()

        settings_path = tmp_path / "claude_settings.json"
        settings_path.write_text(
            json.dumps(
                {
                    "theme": "dark",
                    "hooks": {"PreToolUse": [{"command": "other-hook.sh"}]},
                }
            )
        )

        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [settings_path])

        from agentwiki.init_cmd import _register_hooks

        _register_hooks()

        data = json.loads(settings_path.read_text())
        assert data["theme"] == "dark"
        assert len(data["hooks"]["PreToolUse"]) == 1  # preserved
        assert len(data["hooks"]["SessionStart"]) == 1  # added


# ---------------------------------------------------------------------------
# hooks uninstall (via CLI)
# ---------------------------------------------------------------------------


class TestHooksUninstall:
    def test_uninstall_removes_hooks(self, agentwiki_env, tmp_path, monkeypatch):
        """hooks uninstall removes SDK-managed hook entries."""
        from click.testing import CliRunner

        from agentwiki.cli import main
        from agentwiki.init_cmd import _create_agentwiki_dir

        _create_agentwiki_dir()

        # Patch SDK _settings_path so read/write goes to tmp_path
        monkeypatch.setattr(
            "nativeagents_sdk.install.register._settings_path",
            lambda: tmp_path / "settings.json",
        )

        settings_path = tmp_path / "settings.json"
        hook_script = str(agentwiki_env / "bin" / "agentwiki-hook.sh")
        # Write SDK-style entries with nativeagents_plugin marker
        settings_path.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "matcher": "*",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": hook_script,
                                        "nativeagents_plugin": "agentwiki",
                                    }
                                ],
                            }
                        ],
                        "Stop": [
                            {
                                "matcher": "*",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": hook_script,
                                        "nativeagents_plugin": "agentwiki",
                                    }
                                ],
                            }
                        ],
                    }
                }
            )
        )

        # Patch load_config/save_config for CLI
        import agentwiki.cli as cli_mod
        import agentwiki.config as cfg

        monkeypatch.setattr(cli_mod, "load_config", cfg.load_config)
        monkeypatch.setattr(cli_mod, "save_config", cfg.save_config)

        runner = CliRunner()
        result = runner.invoke(main, ["hooks", "uninstall"])
        assert result.exit_code == 0

        data = json.loads(settings_path.read_text())
        # SDK unregister_plugin removes the groups — empty arrays pruned
        assert data["hooks"].get("SessionStart", []) == []
        assert data["hooks"].get("Stop", []) == []


# ---------------------------------------------------------------------------
# Wiki name validation (run_init non-interactive)
# ---------------------------------------------------------------------------


class TestWikiNameValidation:
    def test_valid_name_accepted(self, agentwiki_env, monkeypatch):
        """Valid names (lowercase alphanumeric + hyphens) should proceed."""
        import agentwiki.init_cmd as ic
        from agentwiki.init_cmd import run_init

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [])
        # non_interactive uses default name; just ensure no crash + returns
        # (we patch wiki creation to avoid full init)
        created = []
        monkeypatch.setattr(
            ic,
            "_create_wiki_dir",
            lambda name, wt, tv: created.append(name) or (agentwiki_env / "wikis" / name),
        )
        monkeypatch.setattr(ic, "_create_agentwiki_dir", lambda: None)
        monkeypatch.setattr(ic, "_register_hooks", lambda: None)
        monkeypatch.setattr(ic, "_install_skills", lambda: None)
        monkeypatch.setattr(ic, "_setup_cron", lambda name: None)

        run_init(
            wiki_type_name="codebase",
            wiki_name="my-project",
            source_path=str(agentwiki_env),
            non_interactive=True,
        )
        assert "my-project" in created

    def test_invalid_name_rejected(self, agentwiki_env, monkeypatch):
        """Names with special chars like dots should abort before creating dirs."""
        import agentwiki.init_cmd as ic
        from agentwiki.init_cmd import run_init

        monkeypatch.setattr(ic, "CLAUDE_SETTINGS_PATHS", [])
        created = []
        monkeypatch.setattr(ic, "_create_wiki_dir", lambda name, wt, tv: created.append(name))
        monkeypatch.setattr(ic, "_create_agentwiki_dir", lambda: None)
        monkeypatch.setattr(ic, "_register_hooks", lambda: None)
        monkeypatch.setattr(ic, "_install_skills", lambda: None)

        # Name with a dot — invalid
        run_init(
            wiki_type_name="codebase",
            wiki_name="bad.name",
            source_path=str(agentwiki_env),
            non_interactive=True,
        )
        # Should have returned early without creating wiki dir
        assert "bad.name" not in created


# ---------------------------------------------------------------------------
# _setup_cron — returns bool, cron_registered only set on success
# ---------------------------------------------------------------------------


class TestSetupCron:
    def test_setup_cron_returns_true_on_launchd_success(self, tmp_path, monkeypatch):
        """If launchd succeeds, _setup_cron returns True."""
        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "_setup_launchd", lambda name, bin: True)
        result = ic._setup_cron("my-wiki")
        assert result is True

    def test_setup_cron_returns_false_when_both_fail(self, tmp_path, monkeypatch):
        """If launchd and crontab both fail, _setup_cron returns False."""
        import agentwiki.init_cmd as ic

        monkeypatch.setattr(ic, "_setup_launchd", lambda name, bin: False)
        monkeypatch.setattr(ic, "_setup_crontab", lambda name, bin: False)
        result = ic._setup_cron("my-wiki")
        assert result is False

    def test_setup_crontab_returns_true_on_success(self, tmp_path, monkeypatch):
        """_setup_crontab returns True when crontab -l and crontab - both succeed."""
        import subprocess

        import agentwiki.init_cmd as ic

        def fake_run(cmd, **kwargs):
            if cmd[0] == "crontab" and cmd[1] == "-l":
                return subprocess.CompletedProcess(cmd, 0, stdout="")
            if cmd[0] == "crontab" and cmd[1] == "-":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(subprocess, "run", fake_run)
        result = ic._setup_crontab("my-wiki", "/usr/local/bin/agentwiki")
        assert result is True

    def test_setup_crontab_returns_false_on_crontab_error(self, monkeypatch):
        """_setup_crontab returns False when crontab write fails."""
        import subprocess

        import agentwiki.init_cmd as ic

        def fake_run(cmd, **kwargs):
            if cmd[0] == "crontab" and cmd[1] == "-l":
                return subprocess.CompletedProcess(cmd, 0, stdout="")
            if cmd[0] == "crontab" and cmd[1] == "-":
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="error")
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(subprocess, "run", fake_run)
        result = ic._setup_crontab("my-wiki", "/usr/local/bin/agentwiki")
        assert result is False

    def test_setup_crontab_returns_false_on_exception(self, monkeypatch):
        """_setup_crontab returns False when crontab is not found."""
        import subprocess

        import agentwiki.init_cmd as ic

        monkeypatch.setattr(
            subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError())
        )
        result = ic._setup_crontab("my-wiki", "agentwiki")
        assert result is False
