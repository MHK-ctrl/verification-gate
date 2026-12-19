"""Read-only live endpoint checks (opt-in: VERIFICATION_GATE_LIVE_HTTP=1).

These make public, unauthenticated GET requests to fixed well-known endpoints
only. They are skipped by default so the normal suite stays offline.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from verification_gate.probe import probe_http
from verification_gate.validators.release import probe_release

pytestmark = pytest.mark.skipif(
    os.environ.get("VERIFICATION_GATE_LIVE_HTTP") != "1",
    reason="live network checks are opt-in (set VERIFICATION_GATE_LIVE_HTTP=1)",
)


def test_generic_http_probe_live(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    result = probe_http(
        "https://www.iana.org/domains/example",
        timeout=15,
        root=root,
        state_dir=tmp_path / "state",
    )
    details = result["details"]
    assert details["request_completed"] is True
    assert details["status_code"] in (200, 301, 302)
    assert details["body_sha256"] is None or isinstance(details["body_sha256"], str)


def test_pypi_and_npm_live() -> None:
    pypi = probe_release("pypi", "requests", timeout=15)
    assert pypi["status"] == "published"
    assert pypi["version"]

    npm = probe_release("npm", "lodash@4.17.21", timeout=15)
    assert npm["status"] == "published"
    assert npm["version"] == "4.17.21"


def test_nonexistent_release_is_not_found_not_error() -> None:
    result = probe_release("pypi", "verification-gate-does-not-exist-xyz-987654", timeout=15)
    assert result["status"] == "not_found"
    assert result["error"] is None