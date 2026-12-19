"""Static plugin-structure validation tests (no live Claude Code needed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts import validate_plugin


def test_repository_plugin_structure_is_valid(capsys: pytest.CaptureFixture[str]) -> None:
    assert validate_plugin.main() == 0
    captured = capsys.readouterr()
    assert "plugin structure: OK" in captured.out


def _write_minimal_plugin(root: Path) -> None:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / "hooks").mkdir()
    (root / "bin").mkdir()
    (root / "skills" / "demo").mkdir(parents=True)
    (root / "agents").mkdir()
    (root / "commands").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps(
            {
                "name": "demo-plugin",
                "version": "1.0.0",
                "description": "demo",
                "skills": ["./skills/"],
                "agents": ["./agents/reviewer.md"],
                "hooks": "./hooks/hooks.json",
                "mcpServers": {"verification-gate": {"command": "verification-gate", "args": ["mcp"]}},
            }
        )
    )
    (root / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PostToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "demo"}]}
                    ],
                    "Stop": [{"hooks": [{"type": "command", "command": "demo"}]}],
                }
            }
        )
    )
    (root / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: demo\n---\n")
    (root / "agents" / "reviewer.md").write_text("---\nname: reviewer\ndescription: demo\n---\n")
    (root / "commands" / "go.md").write_text("---\nname: go\ndescription: demo\n---\n")
    (root / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"verification-gate": {"command": "verification-gate"}}})
    )
    script = root / "bin" / "verification-gate-hook"
    script.write_text("#!/usr/bin/env bash\n")
    script.chmod(0o755)


def test_minimal_plugin_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_minimal_plugin(tmp_path)
    monkeypatch.setattr(validate_plugin, "ROOT", tmp_path)
    monkeypatch.setattr(validate_plugin, "ERRORS", [])
    assert validate_plugin.main() == 0
    assert "plugin structure: OK" in capsys.readouterr().out


def test_invalid_manifest_and_hooks_report_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_minimal_plugin(tmp_path)
    (tmp_path / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "Bad Name", "version": "1", "description": ""})
    )
    (tmp_path / "hooks" / "hooks.json").write_text(
        json.dumps({"hooks": {"NotAnEvent": [{"hooks": [{"type": "shell", "command": ""}]}]}})
    )
    monkeypatch.setattr(validate_plugin, "ROOT", tmp_path)
    monkeypatch.setattr(validate_plugin, "ERRORS", [])
    assert validate_plugin.main() == 1
    err = capsys.readouterr().err
    assert "name must be lowercase" in err
    assert "unknown event" in err
    assert "type is invalid" in err


def test_missing_components_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_minimal_plugin(tmp_path)
    (tmp_path / ".mcp.json").unlink()
    (tmp_path / "bin" / "verification-gate-hook").unlink()
    monkeypatch.setattr(validate_plugin, "ROOT", tmp_path)
    monkeypatch.setattr(validate_plugin, "ERRORS", [])
    assert validate_plugin.main() == 1
    err = capsys.readouterr().err
    assert "missing .mcp.json" in err
    assert "missing bin/verification-gate-hook" in err