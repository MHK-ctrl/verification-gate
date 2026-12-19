"""CLI policy/task commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(*args: str, cwd: Path, state: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "VERIFICATION_GATE_STATE_DIR": str(state),
    }
    return subprocess.run(
        [sys.executable, "-m", "verification_gate", *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(cwd),
        timeout=60,
    )


def test_policy_init_and_check(tmp_path: Path) -> None:
    policy = tmp_path / "verification-gate.toml"
    init = _run("policy", "init", "--path", str(policy), cwd=tmp_path, state=tmp_path / "s")
    assert init.returncode == 0, init.stderr
    assert policy.is_file()
    check = _run("policy", "check", "--path", str(policy), cwd=tmp_path, state=tmp_path / "s")
    assert check.returncode == 0, check.stderr
    data = json.loads(check.stdout)
    assert data["ok"] is True
    assert len(data["fingerprint"]) == 64
    assert data["requirements"]["required_claims"]


def test_policy_init_refuses_overwrite_and_invalid_policy(tmp_path: Path) -> None:
    policy = tmp_path / "verification-gate.toml"
    assert _run("policy", "init", "--path", str(policy), cwd=tmp_path, state=tmp_path / "s").returncode == 0
    again = _run("policy", "init", "--path", str(policy), cwd=tmp_path, state=tmp_path / "s")
    assert again.returncode == 2
    policy.write_text('schema_version = "1.0"\n[project]\nname = "x"\n[unknown]\na = 1\n')
    bad = _run("policy", "check", "--path", str(policy), cwd=tmp_path, state=tmp_path / "s")
    assert bad.returncode == 2
    assert "invalid policy" in bad.stderr


def test_task_list_empty_and_status_missing(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    listing = _run(
        "task", "list", "--root", str(project), "--state-dir", str(tmp_path / "s"), cwd=tmp_path, state=tmp_path / "s"
    )
    assert listing.returncode == 0, listing.stderr
    assert json.loads(listing.stdout)["tasks"] == []
    missing = _run(
        "task", "status", "nope", "--root", str(project), "--state-dir", str(tmp_path / "s"), cwd=tmp_path, state=tmp_path / "s"
    )
    assert missing.returncode == 1