"""Adversarial tests for the tamper-evident evidence and assessment store."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import Env, clock, proc_details

from verification_gate import EvidenceStore, VerificationEngine
from verification_gate.evidence import GENESIS_HASH, EvidenceStoreError, project_id_for


def write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_tampered_middle_record_detected_and_valid_prefix_not_trusted(env: Env) -> None:
    first = env.record("process", proc_details(command="pytest -q", exit_code=0), age=30)
    second = env.record("process", proc_details(command="pytest -q", exit_code=1), age=20)
    env.record("process", proc_details(command="pytest -q", exit_code=0), age=10)

    lines = read_lines(env.store.evidence_path)
    tampered = lines[1].replace('"exit_code":1', '"exit_code":0')
    assert tampered != lines[1]
    lines[1] = tampered
    write_lines(env.store.evidence_path, lines)

    result = env.store.load()
    assert result.errors and "line 2" in result.errors[0]
    assert [r["evidence_id"] for r in result.records] == [first["evidence_id"]]
    assert any("line 2" in error for error in env.store.integrity_errors())

    # Even the still-byte-identical first record must not be trusted for a claim
    # while the store is known to have failed its integrity check.
    assessment = env.claim("command_succeeded", evidence=[env.ref(first)])
    assert assessment["status"] != "VERIFIED"
    assert "integrity check failed" in assessment["reason"]

    # Tampered record can never verify either.
    second_claim = env.claim("command_succeeded", evidence=[env.ref(second)])
    assert second_claim["status"] == "UNVERIFIED"
    assert second["evidence_id"] in second_claim["unresolved_evidence"]


def test_tampered_first_record_leaves_no_trusted_records(env: Env) -> None:
    env.record("process", proc_details(exit_code=0))
    lines = read_lines(env.store.evidence_path)
    lines[0] = lines[0].replace('"exit_code":0', '"exit_code":1')
    write_lines(env.store.evidence_path, lines)
    result = env.store.load()
    assert result.records == []
    assert result.errors and "line 1" in result.errors[0]


def test_swapped_log_lines_detected(env: Env) -> None:
    env.record("process", proc_details(command="first", exit_code=0))
    env.record("process", proc_details(command="second", exit_code=0))
    lines = read_lines(env.store.evidence_path)
    write_lines(env.store.evidence_path, [lines[1], lines[0]])
    result = env.store.load()
    assert result.records == []
    assert result.errors


def test_appended_unsigned_line_detected_even_with_valid_chain_pointers(env: Env) -> None:
    first = env.record("process", proc_details(exit_code=0))
    lines = read_lines(env.store.evidence_path)
    forged_body = {
        **first,
        "evidence_id": "ev_" + "b" * 24,
        "seq": 2,
        "prev_hash": hashlib.sha256(lines[0].encode("utf-8")).hexdigest(),
        "details": proc_details(exit_code=1),
    }
    forged_line = json.dumps({"body": forged_body, "signature": "0" * 64}, separators=(",", ":"))
    with env.store.evidence_path.open("a", encoding="utf-8") as handle:
        handle.write(forged_line + "\n")

    result = env.store.load()
    assert [r["evidence_id"] for r in result.records] == [first["evidence_id"]]
    assert result.errors and "HMAC signature mismatch" in result.errors[0]


def test_append_refuses_to_extend_a_tampered_log(env: Env) -> None:
    env.record("process", proc_details(exit_code=0))
    lines = read_lines(env.store.evidence_path)
    lines[0] = lines[0].replace('"exit_code":0', '"exit_code":1')
    write_lines(env.store.evidence_path, lines)
    before = env.store.evidence_path.read_bytes()
    with pytest.raises(EvidenceStoreError):
        env.store.append(type="process", details=proc_details(), origin="test")
    assert env.store.evidence_path.read_bytes() == before


def test_deleted_signing_key_prevents_trust_and_append(env: Env) -> None:
    rec = env.record("process", proc_details(exit_code=0))
    env.store.key_path.unlink()
    result = env.store.load()
    assert result.records == []
    assert result.errors and "key" in result.errors[0].lower()
    assert env.store.integrity_errors()

    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "UNVERIFIED"

    with pytest.raises(EvidenceStoreError):
        env.store.append(type="process", details=proc_details(), origin="test")


def test_tampered_assessment_log_detected(env: Env) -> None:
    rec = env.record("process", proc_details(exit_code=0))
    assessment = env.claim("command_succeeded", evidence=[env.ref(rec)])
    assert assessment["status"] == "VERIFIED"
    assert env.store.get_assessment(assessment["claim_id"]) == assessment

    lines = read_lines(env.store.assessments_path)
    lines[0] = lines[0].replace('"status":"VERIFIED"', '"status":"PARTIAL"')
    write_lines(env.store.assessments_path, lines)

    assert env.store.get_assessment(assessment["claim_id"]) is None
    assert env.engine.get_claim(assessment["claim_id"]) is None
    assert env.store.integrity_errors()
    with pytest.raises(EvidenceStoreError):
        env.store.save_assessment(assessment)


def test_key_and_project_directory_permissions(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX file mode bits are not enforced on Windows")
    root = tmp_path / "project"
    root.mkdir()
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=root)
    store.append(type="process", details=proc_details(), origin="test")
    assert stat.S_IMODE(os.stat(store.key_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(store.project_dir).st_mode) == 0o700
    assert os.path.getsize(store.key_path) >= 32


def test_sequential_appends_build_a_consistent_chain(env: Env) -> None:
    records = [
        env.record("process", proc_details(command=f"cmd-{i}", exit_code=0), age=60 - i)
        for i in range(5)
    ]
    loaded = env.store.load()
    assert loaded.errors == []
    assert [r["evidence_id"] for r in loaded.records] == [r["evidence_id"] for r in records]
    assert [r["seq"] for r in loaded.records] == [1, 2, 3, 4, 5]
    assert loaded.records[0]["prev_hash"] == GENESIS_HASH
    lines = read_lines(env.store.evidence_path)
    for index in range(1, len(records)):
        expected = hashlib.sha256(lines[index - 1].encode("utf-8")).hexdigest()
        assert loaded.records[index]["prev_hash"] == expected


def test_concurrent_appends_preserve_chain_integrity(env: Env) -> None:
    def append_one(i: int) -> dict[str, object]:
        return env.store.append(
            type="process",
            details=proc_details(command=f"concurrent-{i}", exit_code=0),
            origin="concurrent-test",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(append_one, range(16)))

    loaded = env.store.load()
    assert loaded.errors == []
    assert len(loaded.records) == len(results) == 16
    assert sorted(r["seq"] for r in loaded.records) == list(range(1, 17))


def test_cross_project_evidence_reference_is_not_resolved(tmp_path: Path) -> None:
    state = tmp_path / "state"
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    store_a = EvidenceStore(state_dir=state, project_root=root_a)
    store_b = EvidenceStore(state_dir=state, project_root=root_b)
    assert store_a.project_id != store_b.project_id
    assert store_a.project_id == project_id_for(root_a)

    rec = store_a.append(
        type="process",
        details=proc_details(command="pytest -q"),
        origin="test",
        observed_at=datetime.now(UTC),
    )
    assert rec["project_id"] == store_a.project_id
    assert store_b.get(rec["evidence_id"]) is None
    assert store_b.load().records == []

    engine_b = VerificationEngine(store_b, root=root_b, clock=clock)
    assessment = engine_b.submit_claim(
        {
            "schema_version": "1.0",
            "claim_type": "command_succeeded",
            "subject": "replayed claim",
            "requested_assertion": "pytest -q succeeded",
            "parameters": {"command": "pytest -q"},
            "evidence": [{"evidence_ref": rec["evidence_id"]}],
        }
    )
    assert assessment["status"] == "UNVERIFIED"
    assert rec["evidence_id"] in assessment["unresolved_evidence"]


def _make_store(tmp_path: Path, name: str) -> EvidenceStore:
    root = tmp_path / f"project-{name}"
    root.mkdir()
    return EvidenceStore(state_dir=tmp_path / "state", project_root=root)


def test_finding_unicode_line_separator_in_untrusted_text_corrupts_signed_log(tmp_path: Path) -> None:
    """REGRESSION/FINDING: str.splitlines() treats U+2028/U+2029/U+0085 as line breaks.

    Those characters are emitted literally by canonical_json (ensure_ascii=False), so
    a signed record containing one is written on one physical line but read back as
    multiple lines. The store then rejects its own valid record and refuses all future
    appends. Untrusted text such as notes/command should not be able to poison the log.
    """
    failures: list[str] = []
    for index, separator in enumerate(("\u2028", "\u2029", "\x85")):
        store = _make_store(tmp_path, f"sep-{index}")
        try:
            store.append(
                type="process",
                details=proc_details(command="echo ok"),
                origin="test",
                notes=f"before{separator}after",
            )
            result = store.load()
            if result.errors or len(result.records) != 1:
                failures.append(f"U+{ord(separator):04X}: load errors={result.errors!r}")
                continue
            store.append(type="process", details=proc_details(command="echo ok"), origin="test")
            if len(store.load().records) != 2:
                failures.append(f"U+{ord(separator):04X}: second append not persisted")
        except Exception as exc:  # pragma: no cover - reported as failure detail
            failures.append(f"U+{ord(separator):04X}: {type(exc).__name__}: {exc}")
    assert not failures, "signed log corrupted by literal Unicode line separators: " + "; ".join(
        failures
    )
