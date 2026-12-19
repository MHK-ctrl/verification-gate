"""Release-registry probe tests. HTTP is fully mocked; no real network is used."""

from __future__ import annotations

import json

import pytest

from verification_gate.validators import release as release_mod
from verification_gate.validators.release import (
    ReleaseInputError,
    _HttpResult,
    probe_release,
)


def _http(
    *,
    status: int | None = 200,
    body: bytes | None = b"{}",
    completion: str = "completed",
    error: str | None = None,
    content_type: str | None = "application/json",
    size: int | None = None,
    sha: str | None = None,
) -> _HttpResult:
    return _HttpResult(
        status_code=status,
        body=body,
        content_type=content_type,
        completion=completion,
        error=error,
        response_bytes=len(body) if size is None and body is not None else (size or 0),
        body_sha256=sha,
    )


def _mock(monkeypatch: pytest.MonkeyPatch, result: _HttpResult) -> list[str]:
    seen: list[str] = []

    def fake(url: str, *, timeout: float) -> _HttpResult:
        seen.append(url)
        assert timeout == 10
        return result

    monkeypatch.setattr(release_mod, "_http_get", fake)
    return seen


def _json(payload: dict[str, object]) -> bytes:
    return json.dumps(payload).encode("utf-8")


def test_github_tag_published(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock(monkeypatch, _http(body=_json({"tag_name": "v1.2.3", "draft": False})))
    result = probe_release("github", "acme/widget@v1.2.3")
    assert seen == ["https://api.github.com/repos/acme/widget/releases/tags/v1.2.3"]
    assert result["registry"] == "github"
    assert result["release"] == "acme/widget@v1.2.3"
    assert result["status"] == "published"
    assert result["version"] == "v1.2.3"
    assert result["method"] == "GET"
    assert result["error"] is None
    assert result["status_code"] == 200


def test_github_latest_and_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock(monkeypatch, _http(body=_json({"tag_name": "v2.0.0"})))
    result = probe_release("GitHub_Releases", "acme/widget")
    assert seen == ["https://api.github.com/repos/acme/widget/releases/latest"]
    assert result["status"] == "published"
    assert result["version"] == "v2.0.0"


def test_github_tag_with_slash_is_encoded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock(monkeypatch, _http(body=_json({"tag_name": "release/1.0"})))
    result = probe_release("github", "acme/widget@release/1.0")
    assert seen == ["https://api.github.com/repos/acme/widget/releases/tags/release%2F1.0"]
    assert result["status"] == "published"


def test_github_draft_is_not_public(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(body=_json({"tag_name": "v9.9.9", "draft": True})))
    result = probe_release("github", "acme/widget@v9.9.9")
    assert result["status"] == "not_found"
    assert result["version"] == "v9.9.9"
    assert result["error"] == "release_is_not_public"


def test_github_404_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(status=404, body=None))
    result = probe_release("github", "acme/widget@v0.0.1")
    assert result["status"] == "not_found"
    assert result["status_code"] == 404
    assert result["error"] is None


def test_pypi_published_normalizes_name(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _json({"info": {"version": "1.4.0"}})
    seen = _mock(monkeypatch, _http(body=body))
    result = probe_release("pypi", "My_Package")
    assert seen == ["https://pypi.org/pypi/my-package/json"]
    assert result["release"] == "My_Package"
    assert result["status"] == "published"
    assert result["version"] == "1.4.0"


def test_npm_scoped_version(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock(monkeypatch, _http(body=_json({"version": "1.2.3"})))
    result = probe_release("npm", "@acme/widget@1.2.3")
    assert seen == ["https://registry.npmjs.org/@acme%2Fwidget/1.2.3"]
    assert result["status"] == "published"
    assert result["version"] == "1.2.3"


def test_npm_packument_uses_latest(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _mock(monkeypatch, _http(body=_json({"dist-tags": {"latest": "5.6.7"}})))
    result = probe_release("npm", "left-pad")
    assert seen == ["https://registry.npmjs.org/left-pad"]
    assert result["status"] == "published"
    assert result["version"] == "5.6.7"


def test_npm_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(status=404, body=None))
    result = probe_release("npm", "no-such-package-xyz")
    assert result["status"] == "not_found"


def test_unsupported_registry_never_calls_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(url: str, *, timeout: float) -> _HttpResult:
        raise AssertionError("network must not be used")

    monkeypatch.setattr(release_mod, "_http_get", boom)
    result = probe_release("crates.io", "serde")
    assert result["status"] == "unsupported"
    assert result["error"] == "unsupported_registry"
    assert result["url"] is None
    assert result["version"] is None


@pytest.mark.parametrize(
    "registry,release",
    [
        ("github", "owner"),
        ("github", "owner/repo@"),
        ("github", "owner/repo@../tag"),
        ("github", "owner/repo@bad tag"),
        ("github", "-bad/repo@v1"),
        ("pypi", "bad name"),
        ("pypi", "pkg..name"),
        ("npm", "@scope-only"),
        ("npm", "Bad_Name"),
        ("npm", "pkg@../1"),
    ],
)
def test_malformed_input_is_rejected(registry: str, release: str) -> None:
    with pytest.raises(ReleaseInputError):
        probe_release(registry, release)


@pytest.mark.parametrize("timeout", [0, 0.5, 61, float("nan"), float("inf"), True])
def test_invalid_timeout_is_rejected(timeout: object) -> None:
    with pytest.raises(ReleaseInputError):
        probe_release("pypi", "requests", timeout=timeout)  # type: ignore[arg-type]


def test_network_failure_is_error_and_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _http(
        status=None,
        body=None,
        completion="failed",
        error="HTTPError: Authorization: Bearer supersecretvalue",
    )
    _mock(monkeypatch, result)
    out = probe_release("pypi", "requests")
    assert out["status"] == "error"
    assert out["error"] is not None
    assert "supersecretvalue" not in json.dumps(out)
    assert len(out["error"]) <= 200
    assert "\n" not in out["error"]


def test_timeout_completion_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(status=None, body=None, completion="timed_out", error="TimeoutError: timed out"))
    out = probe_release("github", "acme/widget@v1")
    assert out["status"] == "error"
    assert out["status_code"] is None


def test_non_200_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(status=403, body=None))
    out = probe_release("github", "acme/widget@v1")
    assert out["status"] == "error"
    assert out["error"] == "http_status_403"


def test_invalid_json_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(body=b"<html>not json</html>"))
    out = probe_release("pypi", "requests")
    assert out["status"] == "error"
    assert out["error"] == "invalid_json_response"


def test_oversize_response_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(monkeypatch, _http(status=200, body=None, error="response_too_large", size=2 * 1024 * 1024))
    out = probe_release("npm", "left-pad")
    assert out["status"] == "error"
    assert out["error"] == "response_too_large"
    assert out["response_bytes"] == 2 * 1024 * 1024


def test_output_has_no_body_or_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock(
        monkeypatch,
        _http(
            body=_json(
                {
                    "info": {"version": "1.0.0"},
                    "token": "ghp_abcdefghijklmnopqrstuvwxyz",
                }
            )
        ),
    )
    out = probe_release("pypi", "requests")
    text = json.dumps(out)
    assert "ghp_abcdefghijklmnopqrstuvwxyz" not in text
    assert "body" not in out
    assert out["version"] == "1.0.0"
