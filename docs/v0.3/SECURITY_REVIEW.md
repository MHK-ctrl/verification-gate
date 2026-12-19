# Security Review (v0.3, lead review)

> This is the lead's focused security review, not the independent review. The
> independent review status is recorded in `INDEPENDENT_REVIEW.md`.

## 1. New/changed attack surface in v0.3

| Change | Security assessment |
|---|---|
| `probe.py` / `validators/release.py`: CA bundle fallback when default context has zero CAs | **Safe.** Only reads fixed system paths, only when default trust store empty, never disables verification (`CERT_REQUIRED`, `check_hostname=True`); never loads user-supplied CA. Covered by `tests/unit/test_ssl_fallback.py`. |
| `engine.py`: `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` default | **Safe.** Strict integer parse, range 1..604800, invalid ignored; explicit claim window still overrides; cannot make evidence never expire. |
| `adapter.py`: `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` | **Safe.** Clamped 1..10, invalid → 3; only affects consecutive block cap, not whether claims are verified. |
| Plugin manifest: removed `userConfig` and `${user_config.stateDir}`; added icon | **Reduces attack/misconfiguration surface.** Validation previously failed because `.mcp.json` referenced an undeclared user_config; now `claude plugin validate . --strict` passes. No secret/path interpolation in hooks/MCP config. |
| Live endpoint behavior (read-only probes) | Uses HTTPS, no credentials/proxies/redirect following, 2 MiB cap, strict URL/host validation. Private/loopback denial unchanged. |

## 2. Reviewed areas and results

- **Shell/argv handling:** plugin wrapper uses `exec verification-gate hook claude-code --event "$HOOK_EVENT"` with fixed event slug from hooks.json; no user input interpolated. Git validators use fixed argv lists without a shell; release/probe use stdlib HTTP with fixed URL construction and strict input regexes.
- **Option/argument injection:** git remote/branch/commit/tag patterns reject leading `-`, whitespace, control chars, `::`, and traversal; release owner/repo/tag/name/version validated by regex; MCP top-level unknown fields rejected.
- **Path traversal / symlinks:** filesystem validator resolves contained paths, refuses `..`, absolute-outside, final symlink (lstat + O_NOFOLLOW where supported, lstat pre-check now portable), 512 MiB cap. Tested.
- **SSRF / DNS:** probe resolves and validates every address (loopback/private/link-local/multicast/reserved/unspecified blocked unless `VERIFICATION_GATE_ALLOW_PRIVATE=1`), connects to validated address (single resolution), rejects URL credentials, revalidates redirect targets if enabled (max 3, same host/scheme). Residual: explicit private opt-in; public GETs can have side effects; DNS name in git remote is not resolved by policy check before git.
- **MCP:** stdio local transport, 12 tools, no shell/arbitrary write; `probe_http` enforces SSRF policy; argument schemas strict; unknown fields rejected; stdout protocol-only. Inherits local user trust (documented).
- **Evidence integrity:** HMAC-SHA256 chain + signed head detects edits, reordering, suffix truncation, head tamper, deleted log; append refuses broken log. Same-user attacker can rewrite log+head+key — out of scope, not claimed tamper-proof.
- **Policy/task isolation:** policy SHA-256 fingerprint; task requirements in separate per-task locked JSON; requirements never treated as evidence; cross-task evidence tests. `[verification] mode` in TOML not enforced by hooks (documented).
- **Sensitive data:** raw stdout/stderr not stored; command text redacted/truncated; probe bodies not stored; error text redacted. Tests contain fake token patterns only.
- **Test integrity:** `git diff main -- tests` shows no removed/weakened existing assertions; new tests added only. (At the time of this review before final commit, newly added v0.3 tests are additive.)

## 3. Threat model distinctions

| Actor | In scope? | What holds |
|---|---|---|
| Mistaken agent | Yes (primary) | Evidence requirements/statuses; strict blocking of detected unsupported claims where hooks run |
| Malicious/compromised agent | Partially | Cannot set status, inline evidence ignored; can still choose narrower claims (policy/task requirements mitigate), avoid hooks via other tools, or use `--bare`/disabled hooks |
| Malicious repository content | Partially | Validators read-only, fixed argv, contained paths, no shell; hooks run with user privileges, reviewed plugin code only |
| Untrusted local process (other user/sandbox) | Mostly out of scope | OS file permissions (0600/0700 on POSIX) and advisory locking; symlink/traversal checks on inspected paths |
| Same-user attacker | **Out of scope** | Can read/replace HMAC key, log, head, task JSON, engine/plugin code; local integrity is tamper-evident, not tamper-proof |
| Privileged attacker / compromised host | **Out of scope** | No protection |
| Already displayed assistant text | **Cannot be retracted** | Stop hooks run after generation; strict mode can only prevent stopping (continue turn) and flag/warn |
| Natural-language detection | Supplemental only | Deterministic detectors can miss paraphrases/languages; structured `claim_evidence` is the reliable path |

## 4. Findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| S-01 | MEDIUM | Plugin manifest declared `userConfig` values (`mode`, `strictBlockLimit`, `evidenceFreshnessMinutes`, `stateDir`) that hooks did not consume; `.mcp.json` referenced `${user_config.stateDir}` which failed validation once userConfig removed | **Fixed**: removed unused userConfig and env reference; env-based settings implemented/tested; validation passes |
| S-02 | LOW | Duplicate `_default_ssl_context` logic in probe.py and release.py | Accepted (small duplicated helper, test asserts same bundle list and both secure) |
| S-03 | LOW | Git remote hostname policy does not resolve DNS before invoking git; a hostname resolving to a private IP could be used for a read-only `ls-remote` | Accepted/documented; literal private/loopback blocked; opt-in `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`; `GIT_ALLOW_PROTOCOL` limited to file/https/ssh |
| S-04 | LOW | No key rotation; key loss unrecoverable; head file shares trust boundary with log | Accepted/documented in `STORAGE_SECURITY_REPORT.md` |
| S-05 | INFO | `[verification] mode` in TOML not consumed by hooks | Documented unsupported-to-enforce in `POLICY_ENFORCEMENT_REPORT.md` |
| S-06 | INFO | MCP `probe_http` allows arbitrary public GETs by design | Accepted; private blocked by default, body not stored, documented |

No BLOCKER or HIGH severity issue was found in the final source by this review.

## 5. Not covered

- No external penetration test or live Claude Code adversarial session.
- No fuzzing of JSON/TOML parsers beyond existing malformed-input tests.
- No Windows runtime hook test (Python suite runs on Windows CI).
- Live registry/TLS negative tests limited (see `LIVE_ENDPOINT_VALIDATION.md`).
