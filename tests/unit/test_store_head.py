"""Signed head checkpoints detect suffix truncation."""

from __future__ import annotations

from pathlib import Path

from verification_gate.evidence import EvidenceStore


def _proc(command: str = "echo ok") -> dict[str, object]:
    return {
        "command": command,
        "command_kind": "generic",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
    }


def test_suffix_truncation_is_detected(tmp_path: Path) -> None:
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path / "p")
    (tmp_path / "p").mkdir()
    store.append(type="process", details=_proc("one"), origin="test")
    store.append(type="process", details=_proc("two"), origin="test")
    assert store.load().errors == []

    path = store.evidence_path
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text(lines[0], encoding="utf-8")

    result = store.load()
    assert len(result.records) == 1
    assert result.errors
    assert "truncation" in result.errors[0].lower() or "head checkpoint" in result.errors[0].lower()


def test_deleted_log_with_head_is_detected(tmp_path: Path) -> None:
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path / "p")
    (tmp_path / "p").mkdir()
    store.append(type="process", details=_proc(), origin="test")
    store.evidence_path.unlink()
    result = store.load()
    assert result.records == []
    assert result.errors and "missing" in result.errors[0].lower()


def test_head_tamper_is_detected(tmp_path: Path) -> None:
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path / "p")
    (tmp_path / "p").mkdir()
    store.append(type="process", details=_proc(), origin="test")
    head = store.evidence_path.with_name(store.evidence_path.name + ".head")
    head.write_text('{"body": {"version": 1, "seq": 99}, "signature": "00"}\n', encoding="utf-8")
    result = store.load()
    assert result.errors