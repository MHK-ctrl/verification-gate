"""Evidence store integrity, persistence and redaction tests."""

from __future__ import annotations

import json
import os
import stat
import sys
from datetime import UTC, datetime, timedelta

import pytest

from verification_gate import EvidenceStore, redact_secrets
from verification_gate.evidence import EvidenceStoreError, project_id_for
from verification_gate.schema import SchemaValidationError


def make_store(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return EvidenceStore(state_dir=tmp_path / "state", project_root=root), root


def process_details(**overrides):
    details = {
        "command": "pytest -q",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "output_complete": True,
    }
    details.update(overrides)
    return details


def test_append_load_roundtrip_and_signature(tmp_path):
    store, _ = make_store(tmp_path)
    rec1 = store.append(type="process", details=process_details(), origin="test")
    rec2 = store.append(type="test_run", details=process_details(), origin="test")
    assert rec1["evidence_id"].startswith("ev_")
    assert rec1["seq"] == 1 and rec2["seq"] == 2
    assert rec2["prev_hash"] != rec1["prev_hash"]
    loaded = store.load()
    assert loaded.errors == []
    assert [r["evidence_id"] for r in loaded.records] == [rec1["evidence_id"], rec2["evidence_id"]]
    assert loaded.records[0]["project_id"] == store.project_id
    assert store.get(rec1["evidence_id"]) == rec1
    assert store.get("ev_" + "0" * 24) is None
    assert store.get("../etc/passwd") is None


def test_key_and_project_permissions(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX file mode bits are not enforced on Windows")
    store, _ = make_store(tmp_path)
    store.append(type="process", details=process_details(), origin="test")
    key_mode = stat.S_IMODE(os.stat(store.key_path).st_mode)
    assert key_mode == 0o600
    dir_mode = stat.S_IMODE(os.stat(store.project_dir).st_mode)
    assert dir_mode == 0o700


def test_project_namespaces_are_isolated(tmp_path):
    state = tmp_path / "state"
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    store_a = EvidenceStore(state_dir=state, project_root=root_a)
    store_b = EvidenceStore(state_dir=state, project_root=root_b)
    assert project_id_for(root_a) != project_id_for(root_b)
    a = store_a.append(type="process", details=process_details(), origin="test")
    assert store_b.get(a["evidence_id"]) is None
    assert store_b.load().records == []


def test_tampered_record_detected_and_truncates_trust(tmp_path):
    store, _ = make_store(tmp_path)
    store.append(type="process", details=process_details(exit_code=1), origin="test")
    store.append(type="process", details=process_details(exit_code=0), origin="test")
    raw = store.evidence_path.read_text()
    tampered = raw.replace('"exit_code":1', '"exit_code":0')
    assert tampered != raw
    store.evidence_path.write_text(tampered)
    result = store.load()
    assert result.records == []
    assert result.errors and "HMAC" in result.errors[0] or "chain" in result.errors[0]
    with pytest.raises(EvidenceStoreError):
        store.append(type="process", details=process_details(), origin="test")


def test_tampering_later_record_keeps_valid_prefix_only(tmp_path):
    store, _ = make_store(tmp_path)
    first = store.append(type="process", details=process_details(), origin="test")
    store.append(type="process", details=process_details(exit_code=2), origin="test")
    lines = store.evidence_path.read_text().splitlines()
    store.evidence_path.write_text("\n".join([lines[0], lines[1].replace('"seq":2', '"seq":3')]) + "\n")
    result = store.load()
    assert [r["evidence_id"] for r in result.records] == [first["evidence_id"]]
    assert result.errors and "line 2" in result.errors[0]


def test_unsigned_appended_line_detected(tmp_path):
    store, _ = make_store(tmp_path)
    store.append(type="process", details=process_details(), origin="test")
    with open(store.evidence_path, "a") as handle:
        handle.write(json.dumps({"body": {"exit_code": 0}, "signature": "0" * 64}) + "\n")
    assert store.load().errors


def test_missing_key_prevents_trust(tmp_path):
    store, _ = make_store(tmp_path)
    store.append(type="process", details=process_details(), origin="test")
    store.key_path.unlink()
    result = store.load()
    assert result.records == []
    assert result.errors


def test_append_validates_type_provenance_and_notes(tmp_path):
    store, _ = make_store(tmp_path)
    with pytest.raises(ValueError):
        store.append(type="vibes", details={}, origin="test")
    with pytest.raises(ValueError):
        store.append(type="process", details={}, provenance="totally_trusted", origin="test")
    with pytest.raises(ValueError):
        store.append(type="process", details={}, origin="test", notes="x" * 1001)
    with pytest.raises(ValueError):
        store.append(
            type="process",
            details={f"k{i}": 1 for i in range(41)},
            origin="test",
        )
    for bad in ({"value": object()}, {"value": float("nan")}, {"value": float("inf")}):
        with pytest.raises(ValueError):
            store.append(type="process", details=bad, origin="test")


def test_expiry_and_session_are_persisted(tmp_path):
    store, _ = make_store(tmp_path)
    observed = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    record = store.append(
        type="process",
        details=process_details(),
        origin="test",
        observed_at=observed,
        expires_at=observed + timedelta(minutes=5),
        session_id="sess-1",
        tool_use_id="toolu_1",
    )
    assert record["observed_at"].startswith("2026-01-01T12:00:00")
    assert record["expires_at"].startswith("2026-01-01T12:05:00")
    assert record["session_id"] == "sess-1" and record["tool_use_id"] == "toolu_1"


def test_assessment_persistence_roundtrip(tmp_path):
    store, _ = make_store(tmp_path)
    body = {"claim_id": "claim_" + "a" * 24, "status": "VERIFIED"}
    with pytest.raises(SchemaValidationError):
        store.save_assessment(body)  # incomplete assessment rejected
    assert store.get_assessment("claim_" + "a" * 24) is None
    assert store.get_assessment("bogus") is None


@pytest.mark.parametrize(
    "raw, secret",
    [
        ("curl -H 'Authorization: Bearer abcdefghijklmnop' https://example.test", "abcdefghijklmnop"),
        ("API_KEY=super-secret-value pytest", "super-secret-value"),
        ("tool --password hunter2 --token tok_12345678", "hunter2"),
        ("psql postgres://user:supersecret@db.local/app", "supersecret"),
        ("git push https://x-access-token:ghp_abcdefghijklmnopqrstuvwxyz0123456789@github.com/a/b", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
    ],
)
def test_secret_redaction_patterns(raw, secret):
    redacted = redact_secrets(raw)
    assert secret not in redacted
    assert "[REDACTED]" in redacted


def test_redaction_leaves_plain_commands_readable():
    assert redact_secrets("pytest -q tests/unit") == "pytest -q tests/unit"
