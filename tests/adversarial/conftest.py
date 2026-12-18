"""Shared fixtures and helpers for the adversarial test suite.

Every test uses temporary state directories and temporary git repositories with
isolated git configuration. Nothing here reads or writes the user's real
verification-gate state directory, home git config or repositories.
"""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from verification_gate import EvidenceStore, VerificationEngine

# Fixed reference instant for record timestamps; the engine clock stays a few
# seconds ahead so validator observations taken at call time are never "future".
NOW = datetime.now(UTC).replace(microsecond=0)


def clock() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=5)


def make_payload(claim_type: str = "command_succeeded", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "claim_type": claim_type,
        "subject": "adversarial subject",
        "requested_assertion": "the operation completed",
        "parameters": {},
        "evidence": [],
    }
    if claim_type in ("command_succeeded", "tests_passed"):
        payload["parameters"] = {"command": "pytest -q"}
    payload.update(overrides)
    return payload


class Env:
    """Isolated project root, state dir and engine for adversarial tests."""

    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.root = tmp_path / "project"
        self.root.mkdir(parents=True, exist_ok=True)
        self.state = tmp_path / "state"
        self.store = EvidenceStore(state_dir=self.state, project_root=self.root)
        self.engine = VerificationEngine(self.store, root=self.root, clock=clock)

    def record(
        self,
        etype: str,
        details: dict[str, Any],
        *,
        age: int = 10,
        provenance: str = "observed_tool_result",
        origin: str = "adversarial-test",
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.store.append(
            type=etype,
            details=details,
            provenance=provenance,
            origin=origin,
            observed_at=NOW - timedelta(seconds=age),
            **kwargs,
        )

    @staticmethod
    def ref(record: dict[str, Any]) -> dict[str, str]:
        return {"evidence_ref": record["evidence_id"]}

    def claim(
        self,
        claim_type: str = "command_succeeded",
        *,
        parameters: dict[str, Any] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        scope: dict[str, Any] | None = None,
        **overrides: Any,
    ) -> dict[str, Any]:
        payload = make_payload(claim_type)
        if claim_type in ("command_succeeded", "tests_passed"):
            payload["parameters"] = {"command": "pytest -q"}
        if parameters is not None:
            payload["parameters"] = parameters
        if evidence is not None:
            payload["evidence"] = evidence
        if scope is not None:
            payload["scope"] = scope
        payload.update(overrides)
        return self.engine.submit_claim(payload)


def proc_details(**overrides: Any) -> dict[str, Any]:
    details: dict[str, Any] = {
        "command": "pytest -q",
        "command_kind": "test",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "output_complete": True,
    }
    details.update(overrides)
    return details


def run_details(**overrides: Any) -> dict[str, Any]:
    details: dict[str, Any] = {
        "command": "pytest -q",
        "framework": "pytest",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "report_complete": True,
        "collected": 5,
        "passed": 5,
        "failed": 0,
        "skipped": 0,
        "incomplete": 0,
    }
    details.update(overrides)
    return details


def http_details(**overrides: Any) -> dict[str, Any]:
    details: dict[str, Any] = {
        "url": "https://app.example.test/health",
        "method": "GET",
        "status_code": 200,
        "request_completed": True,
        "response_complete": True,
        "completion": "completed",
        "error": None,
    }
    details.update(overrides)
    return details


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git with isolated config and test identity.

    GIT_CONFIG_GLOBAL=/dev/null and GIT_CONFIG_NOSYSTEM=1 ensure the user's git
    configuration is never read or modified. The temporary repository is the
    only repository touched.
    """
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "true",
    }
    proc = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Adversarial Test",
            "-c",
            "user.email=adversarial@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr}")
    return proc


def init_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    (path / "file.txt").write_text("baseline\n", encoding="utf-8")
    git(path, "add", "file.txt")
    git(path, "commit", "-q", "-m", "initial commit")
    return git(path, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)
