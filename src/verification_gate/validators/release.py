"""Read-only release-registry probes.

This module observes whether a release is publicly visible in a registry. It is
an evidence collector, not a status authority: it returns the observation and
lets the verification engine decide what, if anything, the observation supports.

Supported registries (read-only, unauthenticated, no secrets):

* GitHub Releases -- ``api.github.com`` release-by-tag or latest endpoint.
* PyPI -- ``pypi.org/pypi/<name>/json``.
* npm -- ``registry.npmjs.org`` package or package/version metadata.

Security properties: HTTPS with certificate verification, environment proxies
disabled, redirects refused, a 2 MiB response cap, a bounded timeout, strict
input validation and no credentials. Malformed input raises
:class:`ReleaseInputError`; an unsupported registry returns ``status:
"unsupported"`` so the engine can only reach ``UNVERIFIED`` rather than
``VERIFIED``. Network failures and unexpected responses return ``status:
"error"`` instead of raising. Response bodies are parsed in memory and never
stored or returned.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..evidence import redact_secrets
from ..models import ENGINE_VERSION

MAX_RELEASE_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ERROR_LENGTH = 200
_CHUNK_SIZE = 32 * 1024
_USER_AGENT = f"verification-gate/{ENGINE_VERSION}"

_GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_GITHUB_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]{0,127}$")
_PYPI_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,212}[A-Za-z0-9])?$")
_NPM_PLAIN_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,213}$")
_NPM_SCOPED_RE = re.compile(r"^@[a-z0-9][a-z0-9._-]{0,213}/[a-z0-9][a-z0-9._-]{0,213}$")
_NPM_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")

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


_REGISTRY_ALIASES = {
    "github": "github",
    "github_release": "github",
    "github_releases": "github",
    "github-release": "github",
    "github-releases": "github",
    "pypi": "pypi",
    "npm": "npm",
}
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class ReleaseInputError(ValueError):
    """Raised when registry, release or timeout input is malformed."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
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


@dataclass(frozen=True)
class _HttpResult:
    status_code: int | None
    body: bytes | None
    content_type: str | None
    completion: str
    error: str | None
    response_bytes: int
    body_sha256: str | None


@dataclass(frozen=True)
class _JsonInterpret:
    version: str | None
    published: bool = True


@dataclass(frozen=True)
class _Observation:
    status: str
    url: str
    version: str | None = None
    error: str | None = None
    http: _HttpResult | None = None


def _safe_error(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    name = type(exc).__name__
    message = redact_secrets(f"{name}: {text}" if text else name)
    return message[:MAX_ERROR_LENGTH]


def _validate_timeout(timeout: Any) -> float:
    if isinstance(timeout, bool):
        raise ReleaseInputError("timeout must be a number between 1 and 60 seconds")
    try:
        value = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ReleaseInputError("timeout must be a number between 1 and 60 seconds") from exc
    if not math.isfinite(value) or value < 1.0 or value > 60.0:
        raise ReleaseInputError("timeout must be between 1 and 60 seconds")
    return value


def _read_limited(response: Any) -> tuple[bytes | None, int, str | None, str | None]:
    digest = hashlib.sha256()
    chunks: list[bytes] = []
    total = 0
    while total < MAX_RELEASE_RESPONSE_BYTES:
        chunk = response.read(min(_CHUNK_SIZE, MAX_RELEASE_RESPONSE_BYTES - total))
        if not chunk:
            return b"".join(chunks), total, digest.hexdigest(), None
        digest.update(chunk)
        chunks.append(chunk)
        total += len(chunk)
    extra = response.read(1)
    if not extra:
        return b"".join(chunks), total, digest.hexdigest(), None
    return None, total, None, "response_too_large"


def _content_type(headers: Any) -> str | None:
    raw = headers.get("Content-Type") if headers is not None else None
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())[:200]
    return cleaned or None


def _http_get(url: str, *, timeout: float) -> _HttpResult:
    """Fetch one URL without redirects, proxies, credentials or body storage."""
    context = _default_ssl_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
        urllib.request.HTTPSHandler(context=context),
    )
    request = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Connection": "close",
        },
    )
    response: Any = None
    try:
        response = opener.open(request, timeout=timeout)
        status_code = int(response.status)
        content_type = _content_type(getattr(response, "headers", None))
        if status_code != 200:
            return _HttpResult(
                status_code=status_code,
                body=None,
                content_type=content_type,
                completion="completed",
                error=None,
                response_bytes=0,
                body_sha256=None,
            )
        body, size, sha, read_error = _read_limited(response)
        if read_error is not None:
            return _HttpResult(
                status_code=status_code,
                body=None,
                content_type=content_type,
                completion="completed",
                error=read_error,
                response_bytes=size,
                body_sha256=sha,
            )
        return _HttpResult(
            status_code=status_code,
            body=body,
            content_type=content_type,
            completion="completed",
            error=None,
            response_bytes=size,
            body_sha256=sha,
        )
    except urllib.error.HTTPError as exc:
        with contextlib.suppress(Exception):
            exc.close()
        return _HttpResult(
            status_code=int(exc.code),
            body=None,
            content_type=_content_type(getattr(exc, "headers", None)),
            completion="completed",
            error=None,
            response_bytes=0,
            body_sha256=None,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        reason: Any = getattr(exc, "reason", exc)
        text = str(reason).lower()
        completion = "timed_out" if isinstance(reason, TimeoutError) or "timed out" in text else "failed"
        return _HttpResult(
            status_code=None,
            body=None,
            content_type=None,
            completion=completion,
            error=_safe_error(reason if isinstance(reason, BaseException) else exc),
            response_bytes=0,
            body_sha256=None,
        )
    finally:
        if response is not None:
            with contextlib.suppress(Exception):
                response.close()


def _json_object(body: bytes | None) -> dict[str, Any] | None:
    if body is None:
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _observe(
    url: str,
    *,
    timeout: float,
    interpret: Callable[[dict[str, Any]], _JsonInterpret],
) -> _Observation:
    result = _http_get(url, timeout=timeout)
    if result.completion != "completed":
        return _Observation(
            status="error",
            url=url,
            error=result.error or result.completion,
            http=result,
        )
    if result.error is not None:
        return _Observation(status="error", url=url, error=result.error, http=result)
    if result.status_code == 404:
        return _Observation(status="not_found", url=url, http=result)
    if result.status_code != 200:
        code = result.status_code
        return _Observation(status="error", url=url, error=f"http_status_{code}", http=result)
    data = _json_object(result.body)
    if data is None:
        return _Observation(status="error", url=url, error="invalid_json_response", http=result)
    interpretation = interpret(data)
    if not interpretation.published:
        return _Observation(
            status="not_found",
            url=url,
            version=interpretation.version,
            error="release_is_not_public",
            http=result,
        )
    return _Observation(
        status="published",
        url=url,
        version=interpretation.version,
        http=result,
    )


def _github_parts(release: str) -> tuple[str, str, str | None]:
    if "@" in release:
        repo_part, tag = release.rsplit("@", 1)
        if not _GITHUB_TAG_RE.fullmatch(tag) or ".." in tag or "//" in tag:
            raise ReleaseInputError("malformed github release tag")
        if tag.startswith("/") or tag.endswith("/") or tag.endswith(".lock"):
            raise ReleaseInputError("malformed github release tag")
        if any(part in ("", ".", "..") for part in tag.split("/")):
            raise ReleaseInputError("malformed github release tag")
    else:
        repo_part, tag = release, None
    segments = repo_part.split("/")
    if len(segments) != 2:
        raise ReleaseInputError("malformed github release (expected owner/repo or owner/repo@tag)")
    owner, repo = segments
    if not _GITHUB_OWNER_RE.fullmatch(owner):
        raise ReleaseInputError("malformed github owner")
    if not _GITHUB_REPO_RE.fullmatch(repo) or repo in (".", "..") or ".." in repo:
        raise ReleaseInputError("malformed github repository")
    return owner, repo, tag


def _github_interpret(data: dict[str, Any]) -> _JsonInterpret:
    tag = data.get("tag_name")
    version = tag if isinstance(tag, str) and tag else None
    published = data.get("draft") is not True
    return _JsonInterpret(version=version, published=published)


def _probe_github(release: str, *, timeout: float) -> _Observation:
    owner, repo, tag = _github_parts(release)
    base = f"https://api.github.com/repos/{owner}/{repo}/releases"
    url = f"{base}/latest" if tag is None else f"{base}/tags/{urllib.parse.quote(tag, safe='')}"
    observation = _observe(url, timeout=timeout, interpret=_github_interpret)
    if observation.version is None and tag is not None and observation.status == "published":
        return _Observation(
            status=observation.status,
            url=observation.url,
            version=tag,
            error=observation.error,
            http=observation.http,
        )
    return observation


_PYPI_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")


def _pypi_parts(release: str) -> tuple[str, str, str | None]:
    name, version = release, None
    if "@" in release:
        name, version = release.rsplit("@", 1)
        if not version or not _PYPI_VERSION_RE.fullmatch(version):
            raise ReleaseInputError("malformed pypi version")
    if not _PYPI_NAME_RE.fullmatch(name) or ".." in name:
        raise ReleaseInputError("malformed pypi package name")
    normalized = re.sub(r"[-_.]+", "-", name).lower()
    return name, normalized, version


def _pypi_interpret_factory(
    requested: str | None,
) -> Callable[[dict[str, Any]], _JsonInterpret]:
    def interpret(data: dict[str, Any]) -> _JsonInterpret:
        info = data.get("info")
        version = info.get("version") if isinstance(info, dict) else None
        found = version if isinstance(version, str) and version else None
        if requested is not None and found != requested:
            return _JsonInterpret(version=found, published=False)
        return _JsonInterpret(version=found)

    return interpret


def _probe_pypi(release: str, *, timeout: float) -> _Observation:
    _original, normalized, version = _pypi_parts(release)
    url = f"https://pypi.org/pypi/{urllib.parse.quote(normalized, safe='')}/json"
    return _observe(url, timeout=timeout, interpret=_pypi_interpret_factory(version))


def _npm_parts(release: str) -> tuple[str, str | None]:
    raw_body, separator, raw_version = release.rpartition("@")
    if not separator or not raw_body:
        body: str = release
        version: str | None = None
    else:
        body = raw_body
        version = raw_version or None
    if version is not None and (
        not _NPM_VERSION_RE.fullmatch(version) or ".." in version
    ):
        raise ReleaseInputError("malformed npm version")
    if body.startswith("@"):
        if not _NPM_SCOPED_RE.fullmatch(body):
            raise ReleaseInputError("malformed npm scoped package name")
    elif not _NPM_PLAIN_RE.fullmatch(body):
        raise ReleaseInputError("malformed npm package name")
    if ".." in body:
        raise ReleaseInputError("malformed npm package name")
    return body, version


def _npm_interpret(data: dict[str, Any], requested: str | None) -> _JsonInterpret:
    if requested is not None:
        version = data.get("version")
        return _JsonInterpret(version=version if isinstance(version, str) and version else requested)
    dist_tags = data.get("dist-tags")
    latest = dist_tags.get("latest") if isinstance(dist_tags, dict) else None
    if not isinstance(latest, str) or not latest:
        direct = data.get("version")
        latest = direct if isinstance(direct, str) and direct else None
    return _JsonInterpret(version=latest)


def _probe_npm(release: str, *, timeout: float) -> _Observation:
    name, version = _npm_parts(release)
    path = urllib.parse.quote(name, safe="@")
    url = f"https://registry.npmjs.org/{path}"
    if version is not None:
        url = f"{url}/{urllib.parse.quote(version, safe='')}"
    return _observe(
        url,
        timeout=timeout,
        interpret=lambda data: _npm_interpret(data, version),
    )


def _result_dict(
    registry: str,
    release: str,
    observation: _Observation,
) -> dict[str, Any]:
    http = observation.http
    error = observation.error
    if error is not None:
        error = redact_secrets(" ".join(error.split()))[:MAX_ERROR_LENGTH]
    return {
        "registry": registry,
        "release": release,
        "status": observation.status,
        "url": observation.url,
        "version": observation.version,
        "error": error,
        "method": "GET",
        "status_code": http.status_code if http is not None else None,
        "content_type": http.content_type if http is not None else None,
        "response_bytes": http.response_bytes if http is not None else 0,
        "body_sha256": http.body_sha256 if http is not None else None,
    }


def probe_release(registry: str, release: str, *, timeout: float = 10) -> dict[str, Any]:
    """Observe one release in a registry and return the observation.

    The returned mapping always contains ``registry``, ``release``, ``status``
    (``published``/``not_found``/``error``/``unsupported``), ``url``, ``version``,
    ``error`` and ``method``. Additional metadata (status code, content type,
    byte count, body SHA-256) is included but never the response body. Malformed
    input raises :class:`ReleaseInputError`; unsupported registries and network
    failures are reported in the mapping instead of raising.
    """
    if not isinstance(registry, str) or not registry or len(registry) > 60:
        raise ReleaseInputError("registry must be a non-empty string of at most 60 characters")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in registry):
        raise ReleaseInputError("registry must not contain whitespace or control characters")
    if not isinstance(release, str) or not release or len(release) > 300:
        raise ReleaseInputError("release must be a non-empty string of at most 300 characters")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in release):
        raise ReleaseInputError("release must not contain control characters")
    timeout_value = _validate_timeout(timeout)

    canonical = _REGISTRY_ALIASES.get(registry.lower())
    if canonical is None:
        return {
            "registry": registry,
            "release": release,
            "status": "unsupported",
            "url": None,
            "version": None,
            "error": "unsupported_registry",
            "method": "GET",
            "status_code": None,
            "content_type": None,
            "response_bytes": 0,
            "body_sha256": None,
        }

    try:
        if canonical == "github":
            observation = _probe_github(release, timeout=timeout_value)
        elif canonical == "pypi":
            observation = _probe_pypi(release, timeout=timeout_value)
        else:
            observation = _probe_npm(release, timeout=timeout_value)
    except ReleaseInputError:
        raise
    except (OSError, ValueError) as exc:
        observation = _Observation(status="error", url="", error=_safe_error(exc))
    return _result_dict(registry, release, observation)
