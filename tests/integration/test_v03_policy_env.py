"""v0.3 environment-driven runtime settings and plugin manifest hygiene."""

from __future__ import annotations

import io
import json
from datetime import timedelta
from pathlib import Path

import pytest

from verification_gate.engine import VerificationEngine
from verification_gate.evidence import EvidenceStore
from verification_gate.integrations.claude_code.adapter import run_hook
from verification_gate.models import utcnow


def _claim_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(tmp_path / "state"))
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path)
    engine = VerificationEngine(store, root=tmp_path)
    return store, engine


def _proc_record(store: EvidenceStore, age_seconds: int = 120) -> str:
    rec = store.append(
        type="process",
        details={
            "command": "echo ok",
            "command_kind": "generic",
            "completion": "completed",
            "exit_code": 0,
            "background": False,
        },
        origin="test",
        observed_at=utcnow() - timedelta(seconds=age_seconds),
    )
    return str(rec["evidence_id"])


def _payload(ref: str, **extra: object) -> dict[str, object]:
    body: dict[str, object] = {
        "schema_version": "1.0",
        "claim_type": "command_succeeded",
        "subject": "echo",
        "requested_assertion": "command succeeded",
        "parameters": {"command": "echo ok"},
        "evidence": [{"evidence_ref": ref}],
    }
    body.update(extra)
    return body


def test_freshness_env_sets_default_but_claim_override_wins(tmp_path, monkeypatch) -> None:
    store, engine = _claim_env(tmp_path, monkeypatch)
    ref = _proc_record(store, age_seconds=120)
    monkeypatch.setenv("VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS", "60")
    assert engine.claim_evidence(_payload(ref))["status"] == "STALE"
    # Explicit claim window overrides the environment default.
    assert engine.claim_evidence(_payload(ref, max_evidence_age_seconds=3600))["status"] == "VERIFIED"
    # Invalid env values fall back to the built-in default (1 hour for commands).
    monkeypatch.setenv("VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS", "not-a-number")
    assert engine.claim_evidence(_payload(ref))["status"] == "VERIFIED"


def _stop(root: Path, payload: dict[str, object], mode: str = "strict"):
    out, err = io.StringIO(), io.StringIO()
    code = run_hook(mode, stdin=io.StringIO(json.dumps(payload)), stdout=out, stderr=err, project_root=root)
    assert code == 0
    text = out.getvalue()
    return (json.loads(text) if text else None), err.getvalue()


def test_strict_block_limit_env_controls_cap(tmp_path, monkeypatch) -> None:
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("VERIFICATION_GATE_STRICT_BLOCK_LIMIT", "1")
    payload = {
        "session_id": "s1",
        "cwd": str(root),
        "hook_event_name": "Stop",
        "last_assistant_message": "All tests passed.",
    }
    first, err1 = _stop(root, payload)
    assert err1 == ""
    assert first is not None and first.get("decision") == "block"
    second, err2 = _stop(root, payload)
    assert err2 == ""
    assert second is not None and "cap" in second["systemMessage"]


def test_invalid_block_limit_falls_back_to_default(tmp_path, monkeypatch) -> None:
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setenv("VERIFICATION_GATE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("VERIFICATION_GATE_STRICT_BLOCK_LIMIT", "999")
    payload = {
        "session_id": "s1",
        "cwd": str(root),
        "hook_event_name": "Stop",
        "last_assistant_message": "All tests passed.",
    }
    decision, _ = _stop(root, payload)
    assert decision is not None and "block 1 of 3" in decision["reason"]


def test_plugin_manifest_has_no_unwired_user_config() -> None:
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    mcp = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
    assert "userConfig" not in manifest
    assert "env" not in manifest["mcpServers"]["verification-gate"]
    assert "env" not in mcp["mcpServers"]["verification-gate"]
    assert "${user_config." not in json.dumps(manifest)
    assert "${user_config." not in json.dumps(mcp)