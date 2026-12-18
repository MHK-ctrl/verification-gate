"""Single-request HTTP probe that records observed evidence for verification-gate.

The probe performs exactly one HTTP GET at a single point in time and stores only
metadata (status code, completion flags, content type, byte count and SHA-256) in
the local evidence store. The response body is never stored. Redirects are not
followed: a 3xx response is recorded as a completed response with its 3xx status
code, which prevents redirect-based pivots. A successful probe is one observation
at one point in time and does not prove that every feature of a service works.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import math
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .evidence import EvidenceStore
from .models import ENGINE_VERSION, Provenance

MAX_URL_LENGTH = 2048
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ERROR_LENGTH = 200
_CHUNK_SIZE = 64 * 1024
_USER_AGENT = f"verification-gate/{ENGINE_VERSION}"
_COMPLETION_VALUES = ("completed", "timed_out", "failed")


class ProbeInputError(ValueError):
    """Raised when probe input (URL, timeout, session id) is invalid."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a probe never follows a pivot to another URL."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


def _validate_url(url: Any) -> str:
    if not isinstance(url, str) or not url:
        raise ProbeInputError("URL must be a non-empty string")
    if len(url) > MAX_URL_LENGTH:
        raise ProbeInputError(f"URL exceeds {MAX_URL_LENGTH} characters")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ProbeInputError("URL must not contain whitespace or control characters")
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise ProbeInputError("URL is not valid") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ProbeInputError("URL scheme must be http or https")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise ProbeInputError("credentials in URLs are not allowed")
    if not parts.hostname:
        raise ProbeInputError("URL must include a host")
    try:
        _ = parts.port
    except ValueError as exc:
        raise ProbeInputError("URL port is invalid") from exc
    return url


def _validate_timeout(timeout: Any) -> float:
    if isinstance(timeout, bool):
        raise ProbeInputError("timeout must be a number between 1 and 60 seconds")
    try:
        value = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ProbeInputError("timeout must be a number between 1 and 60 seconds") from exc
    if not math.isfinite(value) or value < 1.0 or value > 60.0:
        raise ProbeInputError("timeout must be between 1 and 60 seconds")
    return value


def _validate_session_id(session_id: Any) -> str | None:
    if session_id is None:
        return None
    if not isinstance(session_id, str) or not session_id or len(session_id) > 200:
        raise ProbeInputError("session_id must be a string of 1-200 characters")
    return session_id


def _safe_error(exc: BaseException) -> str:
    """Return a short, single-line description of a network failure."""
    text = " ".join(str(exc).split())
    name = type(exc).__name__
    message = f"{name}: {text}" if text else name
    return message[:MAX_ERROR_LENGTH]


def _read_body(response: Any) -> tuple[int, str | None, bool, str | None]:
    """Read a response body up to MAX_RESPONSE_BYTES.

    Returns ``(bytes_read, sha256_hex, complete, error)``. ``sha256_hex`` is only
    returned when the complete body was captured within the cap.
    """
    digest = hashlib.sha256()
    total = 0
    while total < MAX_RESPONSE_BYTES:
        chunk = response.read(min(_CHUNK_SIZE, MAX_RESPONSE_BYTES - total))
        if not chunk:
            return total, digest.hexdigest(), True, None
        digest.update(chunk)
        total += len(chunk)
    extra = response.read(1)
    if not extra:
        return total, digest.hexdigest(), True, None
    return total, None, False, "response_too_large_for_complete_capture"


def _content_type(headers: Any) -> str | None:
    if headers is None:
        return None
    raw = headers.get("Content-Type")
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())[:200]
    return cleaned or None


def probe_http(
    url: str,
    *,
    timeout: float = 10.0,
    root: Path,
    state_dir: Path | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Perform one HTTP GET and append the observation to the evidence store.

    The response body is read with a 4 MiB cap only to compute its size and
    SHA-256; it is not persisted. Network failures are recorded as evidence with
    ``completion`` set to ``"timed_out"`` or ``"failed"`` instead of raising.
    """
    url = _validate_url(url)
    timeout_value = _validate_timeout(timeout)
    session_id = _validate_session_id(session_id)
    root_path = Path(os.path.realpath(os.fspath(Path(root))))

    try:
        request = urllib.request.Request(url, method="GET", headers={"User-Agent": _USER_AGENT})
    except ValueError as exc:
        raise ProbeInputError("URL is not valid") from exc

    status_code: int | None = None
    request_completed = False
    response_complete = False
    completion = "failed"
    content_type: str | None = None
    response_bytes = 0
    body_sha256: str | None = None
    error: str | None = None

    opener = urllib.request.build_opener(_NoRedirectHandler())
    response: Any = None
    try:
        try:
            response = opener.open(request, timeout=timeout_value)
            status_code = int(response.status)
            request_completed = True
            completion = "completed"
        except urllib.error.HTTPError as exc:
            # Non-2xx responses, including unfollowed redirects, are completed
            # HTTP observations; status_code carries the outcome.
            response = exc
            status_code = int(exc.code)
            request_completed = True
            completion = "completed"
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            reason: Any = getattr(exc, "reason", exc)
            text = str(reason).lower()
            if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in text:
                completion = "timed_out"
            else:
                completion = "failed"
            error = _safe_error(reason if isinstance(reason, BaseException) else exc)

        if response is not None:
            content_type = _content_type(getattr(response, "headers", None))
            try:
                response_bytes, body_sha256, response_complete, read_error = _read_body(response)
                if read_error is not None:
                    error = read_error
            except TimeoutError as exc:
                completion = "timed_out"
                error = _safe_error(exc)
                response_complete = False
                body_sha256 = None
            except (OSError, http.client.HTTPException, ValueError) as exc:
                completion = "failed"
                error = _safe_error(exc)
                response_complete = False
                body_sha256 = None
    finally:
        if response is not None:
            with contextlib.suppress(Exception):
                response.close()

    assert completion in _COMPLETION_VALUES
    details: dict[str, Any] = {
        "url": url,
        "method": "GET",
        "status_code": status_code,
        "request_completed": request_completed,
        "response_complete": response_complete,
        "completion": completion,
        "content_type": content_type,
        "response_bytes": response_bytes,
        "body_sha256": body_sha256,
        "error": error,
    }
    store = EvidenceStore(state_dir=state_dir, project_root=root_path)
    return store.append(
        type="http",
        details=details,
        provenance=Provenance.INDEPENDENT_VALIDATOR.value,
        origin="probe:http",
        session_id=session_id,
    )
