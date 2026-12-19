"""Single-request HTTP probe that records observed evidence for verification-gate.

The probe performs one HTTP GET at a single point in time and stores only
metadata (status code, completion flags, content type, byte count and SHA-256) in
the local evidence store. The response body is never stored. Redirects are not
followed by default: a 3xx response is recorded as a completed response with its
3xx status code, which prevents redirect-based pivots. A caller may opt in to at
most three redirects that stay on the same host and scheme. A successful probe is
one observation at one point in time and does not prove that every feature of a
service works.

SSRF policy
-----------
Only ``http`` and ``https`` are accepted, and URLs containing credentials are
rejected. Before connecting, the probe resolves the host and refuses loopback,
private, link-local, multicast, reserved and unspecified addresses. It then
connects to the exact validated IP (not a second DNS answer), which prevents DNS
rebinding between validation and connection. Redirect targets are validated the
same way. Local development against ``127.0.0.1`` therefore requires an explicit
opt-in::

    VERIFICATION_GATE_ALLOW_PRIVATE=1

Without that variable private destinations are refused and the probe records a
``failed`` observation instead of raising.

Optional checks (expected status, content type and required response headers)
are recorded as booleans alongside the observation; they never change the raw
status, completion or body hash. Response bodies are only hashed and counted,
never persisted. Network failures are recorded as evidence rather than raised.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import ipaddress
import math
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .evidence import EvidenceStore
from .models import ENGINE_VERSION, Provenance

MAX_URL_LENGTH = 2048
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MIN_RESPONSE_BYTES = 1
MAX_CONFIGURED_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ERROR_LENGTH = 200
MAX_REDIRECTS = 3
MAX_RETRIES = 3
MAX_REQUIRED_HEADERS = 20
MAX_CONTENT_TYPE_LENGTH = 100
_CHUNK_SIZE = 64 * 1024
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_USER_AGENT = f"verification-gate/{ENGINE_VERSION}"
_COMPLETION_VALUES = ("completed", "timed_out", "failed")
_HEADER_TOKEN_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}$")

# Well-known system CA bundle locations, tried only when the default SSL
# context loads zero certificates (e.g. python.org macOS builds whose OpenSSL
# default path is an empty directory). Verification stays fully enabled; these
# are read-only fallbacks, never a way to disable certificate checking.
_SYSTEM_CA_BUNDLES = (
    "/etc/ssl/cert.pem",  # macOS / LibreSSL
    "/private/etc/ssl/cert.pem",  # macOS resolved path
    "/etc/ssl/certs/ca-certificates.crt",  # Debian/Ubuntu
    "/etc/pki/tls/cert.pem",  # RHEL/Fedora
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # RHEL/CentOS ca-trust
    "/etc/ssl/ca-bundle.pem",  # openSUSE
)


def _default_ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if context.get_ca_certs():
        return context
    for candidate in _SYSTEM_CA_BUNDLES:
        if not os.path.isfile(candidate):
            continue
        try:
            fallback = ssl.create_default_context(cafile=candidate)
        except (OSError, ssl.SSLError):
            continue
        if fallback.get_ca_certs():
            return fallback
    return context


class ProbeInputError(ValueError):
    """Raised when probe input (URL, timeout, session id) is invalid."""


class _DestinationBlocked(Exception):
    """Raised internally when a target resolves to a disallowed address."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects for the release/HTTP helpers that use urllib."""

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
    if "\\" in parts.netloc:
        raise ProbeInputError("URL host is not valid")
    if not parts.hostname:
        raise ProbeInputError("URL must include a host")
    if "%" in parts.hostname:
        raise ProbeInputError("URL host must not contain a zone identifier")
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


def _validate_response_cap(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProbeInputError("max_response_bytes must be an integer")
    if value < MIN_RESPONSE_BYTES or value > MAX_CONFIGURED_RESPONSE_BYTES:
        raise ProbeInputError(
            f"max_response_bytes must be between {MIN_RESPONSE_BYTES} and "
            f"{MAX_CONFIGURED_RESPONSE_BYTES}"
        )
    return value


def _validate_retries(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProbeInputError("retries must be an integer between 0 and 3")
    if value < 0 or value > MAX_RETRIES:
        raise ProbeInputError("retries must be an integer between 0 and 3")
    return value


def _validate_redirects(follow_redirects: Any, max_redirects: Any) -> int:
    if not isinstance(follow_redirects, bool):
        raise ProbeInputError("follow_redirects must be a boolean")
    if isinstance(max_redirects, bool) or not isinstance(max_redirects, int):
        raise ProbeInputError("max_redirects must be an integer between 0 and 3")
    if max_redirects < 0 or max_redirects > MAX_REDIRECTS:
        raise ProbeInputError("max_redirects must be an integer between 0 and 3")
    if follow_redirects and max_redirects == 0:
        return MAX_REDIRECTS
    return max_redirects


def _validate_expected_status(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProbeInputError("expected_status must be an HTTP status integer")
    if value < 100 or value > 599:
        raise ProbeInputError("expected_status must be between 100 and 599")
    return value


def _validate_expected_content_type(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_CONTENT_TYPE_LENGTH:
        raise ProbeInputError("expected_content_type must be a short media type")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ProbeInputError("expected_content_type must not contain whitespace")
    if "/" not in value:
        raise ProbeInputError("expected_content_type must look like type/subtype")
    return value.lower()


def _validate_required_headers(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ProbeInputError("required_headers must be a sequence of header names")
    if len(value) > MAX_REQUIRED_HEADERS:
        raise ProbeInputError(f"required_headers accepts at most {MAX_REQUIRED_HEADERS} names")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _HEADER_TOKEN_RE.fullmatch(item):
            raise ProbeInputError("required_headers contains an invalid header name")
        out.append(item.lower())
    return tuple(out)


def _private_allowed() -> bool:
    return os.environ.get("VERIFICATION_GATE_ALLOW_PRIVATE") == "1"


def _blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return bool(
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
        or getattr(address, "is_site_local", False)
    )


@dataclass(frozen=True)
class _Target:
    url: str
    scheme: str
    host: str
    port: int
    path: str
    candidates: tuple[tuple[int, tuple[Any, ...]], ...]


def _resolve_target(url: str, *, allow_private: bool) -> _Target:
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".")
    port = parts.port or (443 if scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    if not host:
        raise ProbeInputError("URL must include a host")
    try:
        infos = socket.getaddrinfo(host, port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise OSError("DNS resolution failed") from exc
    candidates: list[tuple[int, tuple[Any, ...]]] = []
    for family, _socktype, _proto, _canon, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        try:
            address = ipaddress.ip_address(str(sockaddr[0]))
        except ValueError:
            continue
        if not allow_private and _blocked_address(address):
            raise _DestinationBlocked
        candidates.append((family, sockaddr))
    if not candidates:
        raise OSError("DNS resolution returned no usable address")
    return _Target(
        url=url,
        scheme=scheme,
        host=host,
        port=port,
        path=path,
        candidates=tuple(candidates),
    )


def _safe_error(exc: BaseException) -> str:
    """Return a short, single-line description of a network failure."""
    text = " ".join(str(exc).split())
    name = type(exc).__name__
    message = f"{name}: {text}" if text else name
    return message[:MAX_ERROR_LENGTH]


def _read_body(
    response: Any, cap: int = MAX_RESPONSE_BYTES
) -> tuple[int, str | None, bool, str | None]:
    """Read a response body up to ``cap`` while hashing it.

    Returns ``(bytes_read, sha256_hex, complete, error)``. ``sha256_hex`` is only
    returned when the complete body was captured within the cap.
    """
    digest = hashlib.sha256()
    total = 0
    while total < cap:
        chunk = response.read(min(_CHUNK_SIZE, cap - total))
        if not chunk:
            return total, digest.hexdigest(), True, None
        digest.update(chunk)
        total += len(chunk)
    extra = response.read(1)
    if not extra:
        return total, digest.hexdigest(), True, None
    return total, None, False, "response_too_large_for_complete_capture"


def _drain_body(response: Any, cap: int = _CHUNK_SIZE) -> None:
    with contextlib.suppress(Exception):
        response.read(cap)


def _content_type(headers: Any) -> str | None:
    if headers is None:
        return None
    raw = headers.get("Content-Type")
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())[:200]
    return cleaned or None


def _media_type(value: str | None) -> str | None:
    if not value:
        return None
    return value.split(";", 1)[0].strip().lower() or None


@dataclass
class _Attempt:
    status_code: int | None = None
    request_completed: bool = False
    response_complete: bool = False
    completion: str = "failed"
    content_type: str | None = None
    response_bytes: int = 0
    body_sha256: str | None = None
    error: str | None = None
    redirect_location: str | None = None
    header_values: dict[str, str] | None = None


def _connect(target: _Target, timeout: float) -> socket.socket:
    last_error: BaseException | None = None
    for family, sockaddr in target.candidates:
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
            if target.scheme == "https":
                context = _default_ssl_context()
                sock = context.wrap_socket(sock, server_hostname=target.host)
            return sock
        except Exception as exc:
            last_error = exc
            sock.close()
    if last_error is not None:
        raise last_error
    raise OSError("no usable address")


def _single_request(
    target: _Target,
    *,
    timeout: float,
    cap: int,
    required_headers: tuple[str, ...],
    read_body: bool,
) -> _Attempt:
    attempt = _Attempt()
    connection: http.client.HTTPConnection | None = None
    response: Any = None
    try:
        sock = _connect(target, timeout)
        connection = http.client.HTTPConnection(target.host, target.port, timeout=timeout)
        connection.sock = sock
        connection.request(
            "GET",
            target.path,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "*/*",
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        attempt.status_code = int(response.status)
        attempt.request_completed = True
        attempt.completion = "completed"
        attempt.content_type = _content_type(response.headers)
        attempt.redirect_location = response.getheader("Location")
        if required_headers:
            attempt.header_values = {
                name: response.getheader(name) or "" for name in required_headers
            }
        if read_body:
            (
                attempt.response_bytes,
                attempt.body_sha256,
                attempt.response_complete,
                read_error,
            ) = _read_body(response, cap)
            if read_error is not None:
                attempt.error = read_error
        else:
            _drain_body(response)
    except TimeoutError as exc:
        attempt.completion = "timed_out"
        attempt.error = _safe_error(exc)
    except (OSError, ssl.SSLError, http.client.HTTPException, ValueError) as exc:
        text = str(exc).lower()
        if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in text:
            attempt.completion = "timed_out"
        else:
            attempt.completion = "failed"
        attempt.error = _safe_error(exc)
    finally:
        if response is not None:
            with contextlib.suppress(Exception):
                response.close()
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()
    return attempt


def _same_host(first: urllib.parse.SplitResult, second: urllib.parse.SplitResult) -> bool:
    return (
        (first.hostname or "").lower().rstrip(".")
        == (second.hostname or "").lower().rstrip(".")
        and first.scheme.lower() == second.scheme.lower()
    )


def probe_http(
    url: str,
    *,
    timeout: float = 10.0,
    root: Path,
    state_dir: Path | None = None,
    session_id: str | None = None,
    follow_redirects: bool = False,
    max_redirects: int = 0,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
    expected_status: int | None = None,
    expected_content_type: str | None = None,
    required_headers: Sequence[str] | None = None,
    retries: int = 0,
) -> dict[str, Any]:
    """Perform one HTTP GET and append the observation to the evidence store.

    The response body is read with a size cap only to compute its size and
    SHA-256; it is not persisted. Network failures are recorded as evidence with
    ``completion`` set to ``"timed_out"`` or ``"failed"`` instead of raising.
    Malformed input raises :class:`ProbeInputError`.

    Redirects are not followed unless ``follow_redirects`` or ``max_redirects``
    asks for it; at most three same-host, same-scheme hops are allowed. Private
    destinations are refused unless ``VERIFICATION_GATE_ALLOW_PRIVATE=1``.
    """
    url = _validate_url(url)
    timeout_value = _validate_timeout(timeout)
    session_id = _validate_session_id(session_id)
    cap = _validate_response_cap(max_response_bytes)
    retry_count = _validate_retries(retries)
    redirect_limit = _validate_redirects(follow_redirects, max_redirects)
    wanted_status = _validate_expected_status(expected_status)
    wanted_content_type = _validate_expected_content_type(expected_content_type)
    wanted_headers = _validate_required_headers(required_headers)
    allow_private = _private_allowed()
    root_path = Path(os.path.realpath(os.fspath(Path(root))))

    overall: _Attempt = _Attempt()
    redirects: list[str] = []
    final_url = url
    attempts = retry_count + 1
    attempt_number = 0
    for attempt_number in range(1, attempts + 1):
        try:
            target = _resolve_target(final_url, allow_private=allow_private)
        except _DestinationBlocked:
            overall = _Attempt(completion="failed", error="destination_blocked")
            break
        except (OSError, ProbeInputError) as exc:
            text = str(exc).lower()
            completion = "timed_out" if "timed out" in text else "failed"
            overall = _Attempt(completion=completion, error=_safe_error(exc))
            break

        hop_url = final_url
        hop_redirects: list[str] = []
        while True:
            result = _single_request(
                target,
                timeout=timeout_value,
                cap=cap,
                required_headers=wanted_headers,
                read_body=True,
            )
            if not result.request_completed:
                overall = result
                break
            if result.status_code not in _REDIRECT_CODES:
                overall = result
                final_url = hop_url
                break
            location = result.redirect_location
            if redirect_limit == 0 or len(hop_redirects) >= redirect_limit:
                if redirect_limit and len(hop_redirects) >= redirect_limit:
                    result.error = "redirect_limit_exceeded"
                overall = result
                final_url = hop_url
                break
            if not isinstance(location, str) or not location:
                result.error = "redirect_missing_location"
                overall = result
                final_url = hop_url
                break
            try:
                next_url = urllib.parse.urljoin(hop_url, location)
                next_url = _validate_url(next_url)
            except (ProbeInputError, ValueError):
                result.error = "redirect_rejected"
                overall = result
                final_url = hop_url
                break
            first_parts = urllib.parse.urlsplit(url)
            next_parts = urllib.parse.urlsplit(next_url)
            if not _same_host(first_parts, next_parts):
                result.error = "redirect_rejected_cross_origin"
                overall = result
                final_url = hop_url
                break
            try:
                target = _resolve_target(next_url, allow_private=allow_private)
            except _DestinationBlocked:
                result.error = "redirect_destination_blocked"
                overall = result
                final_url = hop_url
                break
            except (OSError, ProbeInputError) as exc:
                result.error = _safe_error(exc)
                overall = result
                final_url = hop_url
                break
            hop_redirects.append(next_url)
            redirects = list(hop_redirects)
            hop_url = next_url
        if overall.request_completed or overall.error == "destination_blocked":
            break
        if attempt_number >= attempts:
            break

    assert overall.completion in _COMPLETION_VALUES
    details: dict[str, Any] = {
        "url": url,
        "method": "GET",
        "status_code": overall.status_code,
        "request_completed": overall.request_completed,
        "response_complete": overall.response_complete,
        "completion": overall.completion,
        "content_type": overall.content_type,
        "response_bytes": overall.response_bytes,
        "body_sha256": overall.body_sha256,
        "error": overall.error,
    }
    if retry_count > 0:
        details["attempts"] = attempt_number
    if redirect_limit > 0:
        details["redirects"] = redirects
        details["final_url"] = final_url
    if wanted_status is not None:
        details["expected_status"] = wanted_status
        details["status_matches"] = overall.status_code == wanted_status
    if wanted_content_type is not None:
        details["expected_content_type"] = wanted_content_type
        details["content_type_matches"] = (
            _media_type(overall.content_type) == wanted_content_type
        )
    if wanted_headers:
        values = overall.header_values or {}
        details["required_headers"] = list(wanted_headers)
        details["missing_headers"] = [
            name for name in wanted_headers if not values.get(name)
        ]
    store = EvidenceStore(state_dir=state_dir, project_root=root_path)
    return store.append(
        type="http",
        details=details,
        provenance=Provenance.INDEPENDENT_VALIDATOR.value,
        origin="probe:http",
        session_id=session_id,
    )
