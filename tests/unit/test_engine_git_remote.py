"""Engine wiring for optional live git remote verification."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from verification_gate import engine as engine_module
from verification_gate.engine import VerificationEngine
from verification_gate.evidence import EvidenceStore
from verification_gate.models import utcnow
from verification_gate.validators import git as git_validator


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VERIFICATION_GATE_VERIFY_GIT_REMOTE", "1")
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path)
    engine = VerificationEngine(store, root=tmp_path)
    return store, engine


def _push_item() -> dict[str, object]:
    return {
        "evidence_id": "val_push",
        "type": "git",
        "provenance": "independent_validator",
        "observed_at": (utcnow() + timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
        "origin": "validator:git:push_state",
        "details": {
            "operation": "push_state",
            "remote": "origin",
            "branch": "main",
            "tracking_exists": True,
            "in_sync": True,
            "error": None,
        },
    }


def _remote_item(in_sync: bool, remote_exists: bool = True) -> dict[str, object]:
    return {
        "evidence_id": "val_remote",
        "type": "git",
        "provenance": "independent_validator",
        "observed_at": (utcnow() + timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
        "origin": "validator:git:remote_state",
        "details": {
            "operation": "remote_state",
            "remote": "origin",
            "branch": "main",
            "local_sha": "a" * 40,
            "remote_sha": "a" * 40 if in_sync else "b" * 40,
            "remote_exists": remote_exists,
            "in_sync": in_sync,
            "error": None,
            "method": "ls-remote",
        },
    }


def _claim(evidence_id: str) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "claim_type": "git_changes_pushed",
        "subject": "main",
        "requested_assertion": "changes are pushed",
        "parameters": {"remote": "origin", "branch": "main"},
        "evidence": [{"evidence_ref": evidence_id}],
    }


def _record_push(store: EvidenceStore) -> str:
    record = store.append(
        type="process",
        details={
            "command": "git push origin main",
            "command_kind": "git_push",
            "git_remote": "origin",
            "git_branch": "main",
            "completion": "completed",
            "exit_code": 0,
            "background": False,
        },
        origin="test",
        session_id="s1",
    )
    return str(record["evidence_id"])


def test_live_remote_match_verifies_pushed(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, engine = env
    ref = _record_push(store)
    monkeypatch.setattr(engine_module, "validate_push_state", lambda *a, **k: _push_item())
    monkeypatch.setattr(git_validator, "validate_remote_state", lambda *a, **k: _remote_item(True))
    result = engine.claim_evidence(_claim(ref))
    assert result["status"] == "VERIFIED"
    assert result["requirements"]["remote_tracking_matches_local"] == "satisfied"


def test_live_remote_mismatch_contradicts(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, engine = env
    ref = _record_push(store)
    monkeypatch.setattr(engine_module, "validate_push_state", lambda *a, **k: _push_item())
    monkeypatch.setattr(git_validator, "validate_remote_state", lambda *a, **k: _remote_item(False))
    result = engine.claim_evidence(_claim(ref))
    assert result["status"] == "CONTRADICTED"
    assert result["requirements"]["remote_tracking_matches_local"] == "contradicted"


def test_live_remote_missing_branch_is_partial(
    env, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, engine = env
    ref = _record_push(store)
    monkeypatch.setattr(engine_module, "validate_push_state", lambda *a, **k: _push_item())
    monkeypatch.setattr(
        git_validator, "validate_remote_state", lambda *a, **k: _remote_item(False, remote_exists=False)
    )
    result = engine.claim_evidence(_claim(ref))
    assert result["status"] == "PARTIAL"
    assert result["requirements"]["remote_tracking_matches_local"] == "missing"