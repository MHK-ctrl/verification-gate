"""Git remote URL network policy (literal loopback/private hosts)."""

from __future__ import annotations

import pytest

from verification_gate.validators.git import ValidatorError, _validate_remote


@pytest.mark.parametrize(
    "remote",
    [
        "https://127.0.0.1/repo.git",
        "https://[::1]/repo.git",
        "https://10.0.0.5/repo.git",
        "ssh://localhost/repo.git",
        "git@127.0.0.1:repo.git",
    ],
)
def test_private_literal_hosts_are_rejected(remote: str) -> None:
    with pytest.raises(ValidatorError):
        _validate_remote(remote)


def test_private_hosts_allowed_with_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERIFICATION_GATE_ALLOW_PRIVATE", "1")
    assert _validate_remote("https://127.0.0.1/repo.git") == "url"
    assert _validate_remote("git@localhost:repo.git") == "url"


def test_public_https_and_file_urls_are_allowed() -> None:
    assert _validate_remote("https://github.com/owner/repo.git") == "url"
    assert _validate_remote("file:///tmp/bare-repo") == "url"