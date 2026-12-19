"""PostToolUse must not assume exit 0 when the output reports a nonzero code."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from verification_gate.evidence import EvidenceStore
from verification_gate.integrations.claude_code.adapter import run_hook


def _post(root: Path, state: Path, stdout: str, stderr: str = "") -> dict:
    payload = {
        "session_id": "s1",
        "cwd": str(root),
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest -q"},
        "tool_response": {"stdout": stdout, "stderr": stderr},
    }
    out, err = io.StringIO(), io.StringIO()
    code = run_hook(
        "advisory", stdin=io.StringIO(json.dumps(payload)), stdout=out, stderr=err, project_root=root
    )
    assert code == 0
    assert err.getvalue() == ""
    return next(
        r
        for r in EvidenceStore(state_dir=state, project_root=root).load().records
        if r["type"] == "test_run"
    )


def test_embedded_exit_code_is_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    root.mkdir()
    state = tmp_path / "s"
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(state))
    record = _post(root, state, "Exit code 1\n3 failed, 7 passed")
    assert record["details"]["completion"] == "completed"
    assert record["details"]["exit_code"] == 1


def test_embedded_timeout_is_not_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    root.mkdir()
    state = tmp_path / "s"
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(state))
    record = _post(root, state, "", "Command timed out after 2m 0s")
    assert record["details"]["completion"] == "timed_out"
    assert record["details"]["exit_code"] is None