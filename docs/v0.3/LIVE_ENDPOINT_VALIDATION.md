# Live Endpoint Validation (v0.3)

Date: 2026-12-19 (UTC), macOS, `.venv` Python 3.13.0. Read-only, unauthenticated HTTPS
GET requests only. No credentials, no POST/PUT, no publication, no package registry writes.
Response bodies were parsed in memory and never stored; probe evidence stores metadata only.

## 1. TLS prerequisite discovered and fixed

This Python build (`/Library/Frameworks/Python.framework/Versions/3.13`) has an empty
OpenSSL default trust store:

```text
ssl.create_default_context().get_ca_certs() -> 0
/etc/ssl/cert.pem exists -> fallback loads 123 CA certificates
```

Uncommitted work from the interrupted subagent added `_default_ssl_context()` in
`probe.py` and `validators/release.py`: if the default context has zero CAs, try known
system CA bundle paths (read-only); verification stays `CERT_REQUIRED` and
`check_hostname=True`. Retained and covered by `tests/unit/test_ssl_fallback.py`.
Without it every live HTTPS request failed certificate verification.

## 2. Live results

| Target | Call | Result | Evidence |
|---|---|---|---|
| `https://www.iana.org/domains/example` | `probe_http(...)` (default no redirects) | `completion=completed`, `status_code=301`, `response_bytes=248`, `error=null`; redirect NOT followed (correct default) | live run; 0.1 s |
| PyPI `requests` | `probe_release("pypi", "requests")` | `status=published`, `version=2.34.2`, via `GET https://pypi.org/pypi/requests/json` | live; 0.29 s |
| npm `lodash` | `probe_release("npm", "lodash")` | `status=published`, `version=4.18.1` | live; 0.35 s |
| npm `lodash@4.17.21` | version-pinned | `status=published`, `version=4.17.21` | live; 0.32 s |
| GitHub `cli/cli` | no tag (latest endpoint) | `status=published`, `version=v2.108.0`, URL `.../releases/latest` | live |
| GitHub `cli/cli@v2.83.2` | tag endpoint | `status=published`, `version=v2.83.2`, URL `.../releases/tags/v2.83.2` | live |
| GitHub `cli/cli@latest` | literal tag "latest" | `status=not_found` | live; expected — use `owner/repo` without `@` for latest |
| Nonexistent PyPI name | opt-in test | `status=not_found` (HTTP 404 mapped to not_found, `error=null`) | `VERIFICATION_GATE_LIVE_HTTP=1 pytest tests/integration/test_live_endpoints.py` → 3 passed in 0.76 s |

Exact command:

```bash
VERIFICATION_GATE_LIVE_HTTP=1 .venv/bin/pytest tests/integration/test_live_endpoints.py -o addopts="" -q
# 3 passed in 0.76s
```

## 3. Mocked and fixture coverage (not live)

- `tests/unit/test_release.py` (32 tests): GitHub/PyPI/npm response parsing, malformed input, unsupported registries, HTTP errors, size caps with mocked transport.
- `tests/unit/test_release_version.py` (8 tests): PyPI `name@version` parsing/version mismatch.
- `tests/adversarial/test_http_policy.py` (31 tests): private/loopback/link-local/multicast/reserved denial, localhost denial, DNS pinning design, credential rejection, redirect policy, size caps, timeout, no body storage, auth headers absent.
- `tests/unit/test_engine_release_probe.py` (4): engine wiring (published → VERIFIED, not_found → CONTRADICTED, probe error → UNVERIFIED, disable env).
- `tests/integration/test_cli.py` probe tests: local loopback server with `VERIFICATION_GATE_ALLOW_PRIVATE=1`.

## 4. Not tested / limitations

- **No live negative TLS test** (expired/self-signed cert host) was run.
- **No IPv6 live endpoint** test; IPv6 blocking logic is covered by unit tests only.
- DNS rebinding: probe resolves once and connects to the validated address (no second lookup); a changing DNS answer between validation and connection is not exploitable via re-resolution, but a hostname that resolves to a private IP at resolution time is blocked. Not tested against a live rebinding server.
- GitHub API has unauthenticated rate limits; repeated live runs may return 403 → probe reports `error` (not published/not_found). No token used.
- `probe_http` reports 3xx as-is and does not follow redirects by default; this is intentional.
- Live calls were made from this development machine only; CI runs offline.

## 5. Verdict

Read-only HTTPS, CA trust, PyPI/npm/GitHub release parsing, and 404 → not_found behavior
are **live-verified** in this environment. SSRF/DNS/redirect/cap policies are
**mock/socket-tested**, not exhaustively live-tested.
