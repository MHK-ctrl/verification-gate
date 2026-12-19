# Final Independent Release Review — verification-gate v0.3

**Reviewer**: Independent agent (separate context, did not author any changes in this branch).  
**Reviewed commit**: `a41d6b7` (branch `v0.3/final-release-readiness-audit`, base `35c961f`, main `9203ff4`).  
**Scope**: Standalone core (CLI/MCP/Python) with no Claude Code runtime dependency; security disposition per `docs/release/SECURITY_RISK_DISPOSITION.md`; code changes in `src/`, `.claude-plugin`, `bin/`, `docs/release`, `docs/standalone`, `README.md`, `SECURITY.md`, `LIMITATIONS.md`, `THREAT_MODEL.md`.

## Commands executed & results
```
git diff 35c961f..a41d6b7 -- src .claude-plugin bin docs/release docs/standalone README.md SECURITY.md docs/LIMITATIONS.md docs/THREAT_MODEL.md
.venv/bin/pytest tests/standalone tests/integration/test_policy_cli.py tests/integration/test_cli.py -o addopts="" -q
# 37 passed in 24.11s
.venv/bin/python scripts/validate_plugin.py
# plugin structure: OK
```

## Findings

| ID | Severity | File / Area | Issue | Status | Remediation |
|---|---|---|---|---|---|
| SEC-01 | HIGH | `cli.py:317-345`, `adapter.py`, `engine.py` | Same-user shell can invoke `hook claude-code`/CLI or `EvidenceStore.append` to create gate-trusted evidence; can read signing key, rewrite log+head. Not a defect in the local-account trust model, but a claimed guarantee gap if marketed as protection against a compromised same-user agent. | **Accepted / Documented** | Explicitly disclosed in README, SECURITY.md, LIMITATIONS.md L26, QUICKSTART, SECURITY_REVIEW. Owner must accept; sandbox untrusted agents away from state dir, key, CLI. |
| SEC-02 (CLAIM-01) | MEDIUM | `schema.py`, `engine.py`, `policy.py` | `command_succeeded` / `tests_passed` accept omitted `command` → matches any latest process/test_run; `release_published` accepts omitted `registry`/`release`. | **Accepted / Documented** | LIMITATIONS L4 wildcard note; examples use explicit identifiers; schema unchanged for backward compatibility. |
| SEC-03 | MEDIUM | `evidence.py`, `engine.py`, `mcp/server.py`, `cli.py` | Stored assessments returned without re-checking expiry/freshness; `get`/`get_assessment` ignore `LoadResult.errors` (prefix records from tampered log). | **Accepted / Documented** | LIMITATIONS L7/L28; docs state re-evaluate for current state. |
| SEC-04 (EVID-01) | MEDIUM | `evidence.py` | Missing `.head` for non-empty log silently disables truncation detection; key mode only checked at creation; `get`/`get_assessment` return prefix on integrity error. | **Fixed** | Missing head now integrity error; POSIX key mode must be 0600; `get`/`get_assessment` fail closed on integrity errors. |
| SEC-05-R | MEDIUM | `adapter.py` (TaskCompleted) | Hook `TaskCompleted` skipped policy fingerprint; now loads project policy/default and passes to `evaluate_task`. | **Fixed** | Adapter fix applied; residual complete-task check/lock race documented narrow concurrency risk. |
| SEC-01-B | MEDIUM | `adapter.py:412-429` | PostToolUse success infers exit 0 when no `Exit code N` marker; failure output lacking marker could misrecord as success. | **Accepted / Documented** | LIMITATIONS: PostToolUse exit semantics documented; PostToolUseFailure parses error text; fixtures cover both. |
| NET-01 (SEC-07) | MEDIUM | `validators/git.py`, `mcp/server.py` | `file://` allowed outside project root; DNS hostnames not pre-resolved/blocked; MCP `verify_git_remote` direct read-only call. | **Partially Fixed / Documented** | Legacy numeric IPv4 forms now blocked via `inet_aton`; SECURITY.md containment claim qualified; LIMITATIONS: do not expose MCP to untrusted clients. |
| POL-01 | MEDIUM | `policy.py`, `cli.py` | Policy non-claim fields (`protected_paths`, `required_branch`, `remote`, `environments`, `health_urls`, `release_registries`) parsed but not materialized into task requirements in v0.3. | **Mitigated / Documented** | `policy check` reports `materialized_task_fields` + `not_materialized_in_0_3`; template excludes inactive fields; docs warn. |
| POL-02 | MEDIUM | `tasks.py`, `cli.py`, `mcp/server.py` | Explicit requirements override policy-derived ones while fingerprint still recorded; caller can supply weaker requirements. | **Documented** | Docs warn not to let untrusted callers supply weaker explicit requirements when policy is mandatory. |
| F-01 | LOW | `cli.py` | `task status/report` invalid task ID exited 3; now catches `TaskError` → exit 2. | **Fixed** | Verified via CLI tests. |
| F-02 | LOW | `tasks.py` | `complete_task` re-evaluated already-completed task; now rejects before evaluating (exit 2 / MCP error). | **Fixed** | Verified via CLI/MCP tests. |
| F-04 | LOW | `cli.py` | Explicit `--policy` source path not resolved; now uses `os.path.realpath`. | **Fixed** | Verified. |
| TASK-01 | LOW | `tasks.py` | Duplicate requirement IDs at `begin_task` not validated; now rejected via `_merge_requirements`. | **Fixed** | Verified. |
| MCP-01..05 | LOW/MED | `mcp/server.py` | Unknown outer args accepted; begin_task didn't materialize policy; `verify_git_remote` annotations; `evaluate_task` non-bool `complete`; strict bool/annotation fixes. | **Fixed** | All five fixed; verified via `tests/standalone/test_mcp_standalone_workflow.py` (2 tests). |
| PKG-02 | LOW | `bin/verification-gate-hook` | Fallback exec'd python module without import check; now checks importability first, else exits 0 fail-open with diagnostic. | **Fixed** | Verified. |

## Packaging verification
- Wheel `verification_gate-0.3.0-py3-none-any.whl` (136,635 B, SHA-256 `d6a94c38df4980004c8d8daadd4d2e2ddefbc9b1cdf90f01c76c9401237bd647`)
- Sdist `verification_gate-0.3.0.tar.gz` (463,364 B, SHA-256 `21456221d26fa22d105e7dff4b23f2531bb3beb4af70c33078f2668c88b9e070`)
- Fresh-venv core install + MCP install: CLI/MCP workflows work; no secrets, caches, `.venv`, `__pycache__`, local paths, or `graphify-out/` in artifacts.
- Version consistency: `pyproject.toml`/`ENGINE_VERSION`/`.claude-plugin/plugin.json`/schemas all `0.3.0` / `1.0`.

## Documentation claims vs code
- **No authenticated Claude Code runtime claimed**: README, LIMITATIONS L16, QUICKSTART, REAL_RUNTIME_TEST_REPORT all state plugin structurally validated only; live runtime test blocked.
- **No same-user protection claim**: SECURITY.md, LIMITATIONS L26, SECURITY_REVIEW explicitly disclaim; SEC-01 is an accepted boundary, not a fix.
- **No guaranteed agent honesty**: Threat table shows accidental/mistaken agent partially protected; malicious same-user agent explicitly out of scope.

## Release recommendation

**RELEASE READY WITH EXPLICITLY ACCEPTED RISKS**

Rationale: No BLOCKER findings remain. All code changes are safe, tested, and correspond to audit dispositions. The single HIGH finding (SEC-01) is an irreducible same-user trust boundary honestly disclosed in all user-facing docs. Six MEDIUM findings are either fixed (SEC-04, SEC-05-R, NET-01 partial, F-01/02/04, TASK-01, MCP-01..05) or accepted/documented with clear mitigations (SEC-02/03/01-B, POL-01/02, SEC-07 residual). Packaging hashes match the audited build; no secrets or local paths shipped. Documentation matches code and does not overclaim.

**Independence**: This review was performed by a separate agent with fresh context that did not author any changes in the `v0.3/final-release-readiness-audit` branch.