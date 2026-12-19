"""TaskCompleted hook enforcement against registered task requirements."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from verification_gate.evidence import EvidenceStore
from verification_gate.integrations.claude_code.adapter import run_hook
from verification_gate.policy import default_policy, policy_fingerprint
from verification_gate.tasks import TaskStore

HEX = policy_fingerprint(default_policy())


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(state))
    monkeypatch.delenv("VERIFICATION_GATE_ALLOW_PRIVATE", raising=False)
    return root, state


def _invoke(root: Path, mode: str, **payload: object) -> dict[str, object] | None:
    body = {
        "session_id": "sess-task",
        "cwd": str(root),
        "hook_event_name": "TaskCompleted",
        **payload,
    }
    out, err = io.StringIO(), io.StringIO()
    code = run_hook(mode, stdin=io.StringIO(json.dumps(body)), stdout=out, stderr=err, project_root=root)
    assert code == 0
    assert err.getvalue() == ""
    text = out.getvalue()
    return json.loads(text) if text else None


def test_registered_task_blocks_completion_until_requirement_verified(project) -> None:
    root, state = project
    tasks = TaskStore(state_dir=state, project_root=root)
    tasks.begin_task(
        "build",
        [{"claim_type": "tests_passed", "params": {"command": "pytest -q"}}],
        HEX,
    )

    blocked = _invoke(root, "strict", task_id="build")
    assert blocked is not None
    assert blocked["decision"] == "block"
    assert "cannot complete" in blocked["reason"]

    store = EvidenceStore(state_dir=state, project_root=root)
    record = store.append(
        type="test_run",
        details={
            "command": "pytest -q",
            "command_kind": "test",
            "completion": "completed",
            "exit_code": 0,
            "background": False,
            "report_complete": True,
            "collected": 3,
            "passed": 3,
            "failed": 0,
            "skipped": 0,
            "incomplete": 0,
        },
        origin="test",
        session_id="sess-task",
    )
    task = tasks.get_task("build")
    assert task is not None
    requirement_id = task["requirements"][0]["requirement_id"]
    tasks.add_evidence_ref("build", record["evidence_id"], requirement_id)

    allowed = _invoke(root, "strict", task_id="build")
    assert allowed is not None
    assert "requirements are verified" in allowed["systemMessage"]


def test_unregistered_task_without_evidence_is_silent(project) -> None:
    root, _state = project
    assert _invoke(root, "strict", task_id="unknown") is None


def test_advisory_registered_task_warns_but_does_not_block(project) -> None:
    root, state = project
    TaskStore(state_dir=state, project_root=root).begin_task(
        "advisory-task",
        [{"claim_type": "tests_passed", "params": {"command": "pytest -q"}}],
        HEX,
    )
    result = _invoke(root, "advisory", task_id="advisory-task")
    assert result is not None
    assert "decision" not in result
    assert "not verified" in result["systemMessage"]