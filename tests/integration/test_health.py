"""Enforcement-health reporting tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(root: Path, state: Path, **env_extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "VERIFICATION_GATE_STATE_DIR": str(state),
        "PYTHONPATH": str(ROOT / "src"),
        **env_extra,
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "verification_gate",
            "health",
            "--root",
            str(root),
            "--state-dir",
            str(state),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def test_health_reports_active_and_plugin(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    proc = _run(project, tmp_path / "state")
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["engine_version"] == "0.3.0"
    assert report["enforcement"] == "ACTIVE"
    assert report["plugin"]["manifest"] is True
    assert report["lock_backend"] in {"fcntl", "msvcrt", "none"}
    assert report["store"]["integrity_errors"] == []


def test_health_reports_disabled_and_misconfigured(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    disabled = _run(project, tmp_path / "state", VERIFICATION_GATE_MODE="disabled")
    assert disabled.returncode == 0
    assert json.loads(disabled.stdout)["enforcement"] == "DISABLED"

    bad = _run(project, tmp_path / "state2", VERIFICATION_GATE_MODE="nonsense")
    assert bad.returncode == 1
    assert json.loads(bad.stdout)["enforcement"] == "MISCONFIGURED"

def test_plugin_path_and_manifest_are_available(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    path_proc = subprocess.run(
        [sys.executable, "-m", "verification_gate", "plugin", "path"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert path_proc.returncode == 0, path_proc.stderr
    plugin_root = Path(path_proc.stdout.strip())
    assert (plugin_root / ".claude-plugin" / "plugin.json").is_file()
    show = subprocess.run(
        [sys.executable, "-m", "verification_gate", "plugin", "show"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert show.returncode == 0, show.stderr
    manifest = json.loads(show.stdout)
    assert manifest["name"] == "verification-gate"
    assert manifest["version"] == "0.3.0"


def test_schema_check_reports_ok(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "verification_gate",
            "schema",
            "--check",
            str(ROOT / "schemas"),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["ok"] is True
