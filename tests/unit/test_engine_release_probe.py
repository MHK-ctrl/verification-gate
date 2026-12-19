"""Engine wiring for read-only release registry probes."""

from __future__ import annotations

from pathlib import Path

import pytest

from verification_gate.engine import VerificationEngine
from verification_gate.evidence import EvidenceStore
from verification_gate.validators import release as release_validator


@pytest.fixture()
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> VerificationEngine:
    monkeypatch.delenv("VERIFICATION_GATE_DISABLE_RELEASE_PROBE", raising=False)
    store = EvidenceStore(state_dir=tmp_path / "state", project_root=tmp_path)
    return VerificationEngine(store, root=tmp_path)


def _claim(**params: object) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "claim_type": "release_published",
        "subject": "release",
        "requested_assertion": "the release is published",
        "parameters": params,
        "evidence": [],
    }


def test_published_probe_observation_verifies(
    engine: VerificationEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        release_validator,
        "probe_release",
        lambda registry, release, *, timeout=10: {
            "registry": registry,
            "release": release,
            "status": "published",
            "url": "https://pypi.org/project/demo/1.0.0/",
            "version": "1.0.0",
            "error": None,
            "method": "pypi",
        },
    )
    result = engine.claim_evidence(_claim(registry="pypi", release="demo@1.0.0"))
    assert result["status"] == "VERIFIED"
    assert result["supported"] is True
    assert any(
        item["type"] == "publication" and item["source"] == "validator"
        for item in result["evidence_considered"]
    )


def test_not_found_probe_contradicts(
    engine: VerificationEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        release_validator,
        "probe_release",
        lambda registry, release, *, timeout=10: {
            "registry": registry,
            "release": release,
            "status": "not_found",
            "url": None,
            "error": None,
            "method": "npm",
        },
    )
    result = engine.claim_evidence(_claim(registry="npm", release="demo@9.9.9"))
    assert result["status"] == "CONTRADICTED"
    assert result["supported"] is False


def test_probe_error_is_unverified_not_verified(
    engine: VerificationEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        release_validator,
        "probe_release",
        lambda registry, release, *, timeout=10: {
            "registry": registry,
            "release": release,
            "status": "error",
            "url": None,
            "error": "timeout",
            "method": "github",
        },
    )
    result = engine.claim_evidence(_claim(registry="github", release="o/r@v1"))
    assert result["status"] == "UNVERIFIED"
    assert result["supported"] is False


def test_disable_env_skips_probe(
    engine: VerificationEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VERIFICATION_GATE_DISABLE_RELEASE_PROBE", "1")

    def boom(*_a: object, **_k: object) -> dict[str, object]:
        raise AssertionError("probe must not run when disabled")

    monkeypatch.setattr(release_validator, "probe_release", boom)
    result = engine.claim_evidence(_claim(registry="pypi", release="demo@1.0.0"))
    assert result["status"] == "UNVERIFIED"
    assert result["supported"] is False