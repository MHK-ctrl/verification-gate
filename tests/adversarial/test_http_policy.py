"""Adversarial tests for the HTTP probe's SSRF, redirect, cap and secrecy policy.

All requests go to a temporary local server on 127.0.0.1. Tests that exercise
probe behaviour set VERIFICATION_GATE_ALLOW_PRIVATE=1 explicitly; the default
deny path is tested without it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from verification_gate import probe as probe_mod
from verification_gate.probe import ProbeInputError, probe_http

OK_BODY = b"hello world"


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    hits: dict[str, int]

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.hits = {}

    def log_message(self, format: str, *args: object) -> None:
        return


class _Handler(BaseHTTPRequestHandler):
    server: _QuietServer

    def do_GET(self) -> None:
        self.server.hits[self.path] = self.server.hits.get(self.path, 0) + 1
        if self.path == "/ok":
            self._send(200, OK_BODY, "text/plain; charset=utf-8", extra={"X-Test": "yes"})
        elif self.path == "/redirect":
            self._send(302, b"", "text/plain", extra={"Location": "/ok"})
        elif self.path == "/cross":
            port = self.server.server_address[1]
            self._send(
                302,
                b"",
                "text/plain",
                extra={"Location": f"http://localhost:{port}/ok"},
            )
        elif self.path == "/cred":
            port = self.server.server_address[1]
            self._send(
                302,
                b"",
                "text/plain",
                extra={"Location": f"http://user:supersecret@127.0.0.1:{port}/ok"},
            )
        elif self.path == "/loop":
            self._send(302, b"", "text/plain", extra={"Location": "/loop"})
        elif self.path == "/huge":
            self._send(200, b"x" * 5000, "application/octet-stream")
        elif self.path == "/slow":
            time.sleep(2.0)
            with contextlib.suppress(OSError):
                self._send(200, b"late", "text/plain")
        elif self.path == "/flaky":
            if self.server.hits["/flaky"] == 1:
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)
                return
            self._send(200, b"eventually", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def _send(
        self,
        code: int,
        body: bytes,
        content_type: str,
        *,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[SimpleNamespace]:
    httpd = _QuietServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(
            base_url=f"http://127.0.0.1:{httpd.server_address[1]}",
            host="127.0.0.1",
            port=httpd.server_address[1],
            server=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "project"
    root.mkdir()
    return root, tmp_path / "state"


def _probe(url: str, roots: tuple[Path, Path], **kwargs: object) -> dict[str, object]:
    record = probe_http(url, root=roots[0], state_dir=roots[1], **kwargs)  # type: ignore[arg-type]
    details = record["details"]
    assert isinstance(details, dict)
    return details


def _allow_private(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERIFICATION_GATE_ALLOW_PRIVATE", "1")


def test_private_destination_denied_by_default(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    monkeypatch.delenv("VERIFICATION_GATE_ALLOW_PRIVATE", raising=False)
    details = _probe(server.base_url + "/ok", roots)
    assert details["status_code"] is None
    assert details["request_completed"] is False
    assert details["completion"] == "failed"
    assert details["error"] == "destination_blocked"
    assert details["body_sha256"] is None
    assert server.server.hits == {}


def test_loopback_ipv6_and_rfc1918_denied_by_default(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    monkeypatch.delenv("VERIFICATION_GATE_ALLOW_PRIVATE", raising=False)
    for url in (
        f"http://localhost:{server.port}/ok",
        f"http://127.0.0.1:{server.port}/ok",
        f"http://[::1]:{server.port}/ok",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
    ):
        details = _probe(url, roots)
        assert details["completion"] == "failed", url
        assert details["error"] == "destination_blocked", url


def test_private_allowed_with_opt_in(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/ok", roots)
    assert details == {
        "url": server.base_url + "/ok",
        "method": "GET",
        "status_code": 200,
        "request_completed": True,
        "response_complete": True,
        "completion": "completed",
        "content_type": "text/plain; charset=utf-8",
        "response_bytes": len(OK_BODY),
        "body_sha256": hashlib.sha256(OK_BODY).hexdigest(),
        "error": None,
    }


def test_dns_rebinding_to_private_address_is_blocked(
    monkeypatch: pytest.MonkeyPatch, roots: tuple[Path, Path]
) -> None:
    monkeypatch.delenv("VERIFICATION_GATE_ALLOW_PRIVATE", raising=False)
    real = socket.getaddrinfo

    def fake(host: str, port: int, *args: object, **kwargs: object) -> list[tuple[object, ...]]:
        if host == "rebind.example":
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            ]
        return real(host, port, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(probe_mod.socket, "getaddrinfo", fake)
    details = _probe("http://rebind.example/ok", roots)
    assert details["completion"] == "failed"
    assert details["error"] == "destination_blocked"


def test_credentials_are_rejected_without_echo(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    with pytest.raises(ProbeInputError) as excinfo:
        probe_http(
            f"http://user:supersecret@127.0.0.1:{server.port}/ok",
            root=roots[0],
            state_dir=roots[1],
        )
    assert "supersecret" not in str(excinfo.value)


def test_redirect_not_followed_by_default(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/redirect", roots)
    assert details["status_code"] == 302
    assert details["request_completed"] is True
    assert details["completion"] == "completed"
    assert details["error"] is None
    assert "redirects" not in details
    assert server.server.hits.get("/ok", 0) == 0


def test_same_host_redirect_followed_within_limit(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/redirect", roots, max_redirects=2)
    assert details["status_code"] == 200
    assert details["url"] == server.base_url + "/redirect"
    assert details["final_url"] == server.base_url + "/ok"
    assert details["redirects"] == [server.base_url + "/ok"]
    assert details["completion"] == "completed"
    assert server.server.hits.get("/ok", 0) == 1


def test_redirect_loop_is_bounded(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/loop", roots, max_redirects=3)
    assert details["status_code"] == 302
    assert details["error"] == "redirect_limit_exceeded"
    assert len(details["redirects"]) == 3  # type: ignore[arg-type]
    assert server.server.hits["/loop"] == 4


def test_cross_origin_redirect_is_rejected(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/cross", roots, follow_redirects=True)
    assert details["status_code"] == 302
    assert details["error"] == "redirect_rejected_cross_origin"
    assert server.server.hits.get("/ok", 0) == 0


def test_redirect_to_credentials_is_rejected_and_not_echoed(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/cred", roots, follow_redirects=True)
    assert details["status_code"] == 302
    assert details["error"] == "redirect_rejected"
    assert "supersecret" not in json.dumps(details)
    assert server.server.hits.get("/ok", 0) == 0


def test_response_cap_is_enforced(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/huge", roots, max_response_bytes=1024)
    assert details["status_code"] == 200
    assert details["response_complete"] is False
    assert details["response_bytes"] == 1024
    assert details["body_sha256"] is None
    assert details["error"] == "response_too_large_for_complete_capture"


def test_timeout_is_recorded_not_raised(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/slow", roots, timeout=1)
    assert details["status_code"] is None
    assert details["request_completed"] is False
    assert details["completion"] == "timed_out"
    assert "timed out" in str(details["error"]).lower()


def test_bounded_retry_recovers(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/flaky", roots, retries=1)
    assert details["status_code"] == 200
    assert details["attempts"] == 2
    assert details["completion"] == "completed"


def test_expected_status_content_type_and_headers(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(
        server.base_url + "/ok",
        roots,
        expected_status=200,
        expected_content_type="text/plain",
        required_headers=["X-Test", "X-Missing"],
    )
    assert details["status_matches"] is True
    assert details["content_type_matches"] is True
    assert details["missing_headers"] == ["x-missing"]
    assert "yes" not in json.dumps(details)


def test_expected_status_mismatch_is_observation_only(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/ok", roots, expected_status=201)
    assert details["status_matches"] is False
    assert details["status_code"] == 200
    assert details["completion"] == "completed"


def test_no_body_is_stored(
    monkeypatch: pytest.MonkeyPatch, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    _allow_private(monkeypatch)
    details = _probe(server.base_url + "/ok", roots)
    assert "body" not in details
    assert "hello world" not in json.dumps(details)
    assert details["body_sha256"] == hashlib.sha256(OK_BODY).hexdigest()


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.test/file",
        "file:///etc/passwd",
        "not-a-url",
        "http://",
        "http://user:supersecret@127.0.0.1:1/",
        "http://127.0.0.1:99999/",
        "http://127.0.0.1/with space",
    ],
)
def test_invalid_urls_raise(
    url: str, server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    with pytest.raises(ProbeInputError):
        probe_http(url, root=roots[0], state_dir=roots[1])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"timeout": 61},
        {"timeout": float("nan")},
        {"retries": 4},
        {"max_response_bytes": 0},
        {"expected_status": 99},
        {"max_redirects": 4},
        {"required_headers": "X-Test"},
    ],
)
def test_invalid_options_raise(
    kwargs: dict[str, object], server: SimpleNamespace, roots: tuple[Path, Path]
) -> None:
    with pytest.raises(ProbeInputError):
        probe_http(server.base_url + "/ok", root=roots[0], state_dir=roots[1], **kwargs)  # type: ignore[arg-type]
