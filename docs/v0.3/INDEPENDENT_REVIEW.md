# Independent Review (v0.3)

**Reviewer independence:** This review was performed by a separate reviewer subagent,
distinct from the implementer/lead agent. No files were modified except this document.
**Live authenticated Claude Code testing was not performed** by the implementer or the
reviewer; no credentials were used and no live model turn was run.

## Scope

Read-only review of branch `v0.3/claude-code-runtime-validation` against `main`
(`9203ff4`): working tree at finalization commit `903d415` plus docs-only commits
`309c23b`/`27b5eda` (HEAD at review time). Focus: TLS CA fallback,
freshness/block-cap env handling, plugin manifest cleanup, v0.3 report honesty, and
added/changed tests. No network calls and no long test suites were run.

## Checks performed (commands actually run)

- `git diff main --stat`, `git diff main -- src .claude-plugin .mcp.json pyproject.toml`,
  `git diff main -- tests`, and doc diffs/reads.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -p no:cacheprovider -o addopts="" -q tests/integration/test_v03_policy_env.py tests/unit/test_ssl_fallback.py tests/integration/test_live_endpoints.py tests/unit/test_plugin_structure.py`
  → **11 passed, 3 skipped** (3 skipped = opt-in live endpoint tests).
- `.venv/bin/python scripts/validate_plugin.py` → `plugin structure: OK`, exit 0.
- Local TLS probe: `ssl.create_default_context().get_ca_certs()` → 0 on this Python;
  `probe._default_ssl_context()` → 123 CAs, `CERT_REQUIRED`, `check_hostname=True`;
  bundle lists identical in `probe.py` and `validators/release.py`.
- `.venv/bin/ruff check` on changed source and new test files → `All checks passed!`.
- `pytest --collect-only` counts: hooks 48, lifecycle 71, MCP 7+9=16, CLI 20.

Not re-run by reviewer (scope/network/time): full 955-test suite, mypy, benchmark,
wheel/sdist build, `claude plugin validate`, live HTTP endpoints, or any Claude Code
session. Those claims are checked against the reports, not independently reproduced.

## Core items confirmed

- **CA fallback:** fixed system paths only; invoked only when `get_ca_certs()` is empty;
  fallback context keeps `CERT_REQUIRED`/`check_hostname=True`; failure keeps secure
  default (fails closed). No verification relaxation found.
- **Env handling:** `_default_max_age` accepts int `1..604800`, ignores invalid values,
  explicit claim window wins. `_strict_block_limit` accepts `1..10`, invalid/out-of-range
  falls back to 3; used by Stop/SubagentStop and TaskCompleted. Mode precedence
  (`--mode` > `VERIFICATION_GATE_MODE` > advisory) unchanged and diagnostic fail-open.
- **Plugin manifest:** no `userConfig` or `user_config` references remain in
  `.claude-plugin/plugin.json` or `.mcp.json`; static tests/validator pass; the docs'
  `claude plugin validate . --strict` pass claim was not re-run by the reviewer.
- **Existing tests:** diff shows only version-string updates (`0.2.0`→`0.3.0`) in four
  test files; no existing assertions removed or weakened.
- **Honesty/limitations:** no report claims a live authenticated Claude Code run;
  `STORAGE_SECURITY_REPORT.md` and `LIMITATIONS.md` explicitly state key rotation and
  log segmentation/retention are NOT IMPLEMENTED; benchmark caveat is explicit;
  performance is attributed as local workstation measurements with method.
- **Live endpoints:** table, pytest command/output (`3 passed in 0.76s`), and opt-in
  tests are internally consistent; values not independently reproduced (no network).

## Findings

| ID | Severity | File | Issue | Remediation |
|---|---|---|---|---|
| F-01 | MEDIUM | `docs/claude-code/QUICKSTART.md` (lines 197–199, 220, 583–584) | Modified v0.3 guide still contains stale v0.2 statements: hooks "always use the default state directory", `stateDir` split, strict cap is "constant `DEFAULT_STOP_BLOCK_CAP = 3`, not a configured value", and CLI unavailable to confirm validation. Contradicts v0.3 env settings and CLI 2.1.353 checks. | Update those passages to env-based `VERIFICATION_GATE_STATE_DIR`, `VERIFICATION_GATE_STRICT_BLOCK_LIMIT`, and recorded validation result. |
| F-02 | LOW | `docs/v0.3/CLAUDE_CODE_COMPATIBILITY_MATRIX.md` (27, 30, 72, 92, 95); `PLUGIN_RUNTIME_VALIDATION.md` (17, 46) | Pre-finalization snapshot claims remain: MCP env `VERIFICATION_GATE_STATE_DIR` listed as present (removed), missing-icon advisory, and `userConfig` still described as validated/not consumed. Conflicts with final manifest and `EXECUTION_REPORT.md`. | Label these files as pre-cleanup snapshots or update the affected rows to final state (env removed, icon added, userConfig removed). |
| F-03 | LOW | `docs/v0.3/FINALIZATION_WORKLOG.md:41`, `SECURITY_REVIEW.md:12`, `EXECUTION_REPORT.md:142` | Says block-cap env is "clamped" to 1..10; implementation rejects out-of-range (e.g. 999) and falls back to default 3, as `POLICY_ENFORCEMENT_REPORT.md` correctly says. | Change wording to "accepted 1..10; invalid/out-of-range falls back to 3". |
| F-04 | LOW | `docs/v0.3/VALIDATION_ACCURACY_REPORT.md:3`; `docs/INTEGRATIONS.md:3,170,203` | Accuracy heading says "engine 0.2.0" while `README.md` says benchmark was re-run unchanged on 0.3.0; byte-identical claim is ambiguous across engine versions. `INTEGRATIONS.md` still shows `0.2.0` in examples/header after version bump. | Clarify which engine version produced the measured output/byte-identical claim; update version examples to 0.3.0. |
| F-05 | LOW | `docs/THREAT_MODEL.md:84–92` | T-01 still says manifest declares `userConfig` fields/stateDir MCP-only; now stale after removal. | Update T-01 to environment-only config and residual risk. |
| F-06 | LOW | `src/verification_gate/engine.py` (`_default_max_age`) | Invalid `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` is silently ignored (documented fallback), so a typo like `60s` uses per-type default (e.g. 3600s for commands), lengthening freshness with no diagnostic. Not a strict-mode downgrade. | Optional: emit one-line stderr diagnostic when set-but-invalid (or document silent fallback explicitly). |
| F-07 | LOW | `tests/unit/test_ssl_fallback.py` | Tests assert final context flags/bundle-list equality, but do not mock non-empty default context or unreadable fallback candidate; "only when default empty" and skip-broken-bundle branches are verified by inspection only. | Add monkeypatched test cases for default-present early return and failing candidate skip. |
| F-08 | INFO | `docs/v0.3/LIVE_ENDPOINT_VALIDATION.md`; `tests/integration/test_live_endpoints.py` | Live results are self-reported and not reproducible offline; GitHub live rows lack verbatim output/assertions; opt-in test assertions are loose (`body_sha256` None-or-str; PyPI version only truthy). | For release, capture verbatim probe JSON for every live row and tighten stable assertions. |
| F-09 | INFO | `docs/v0.3/README.md`, `docs/v0.3/EXECUTION_REPORT.md` §J | As of review snapshot these still say independent review was not completed (placeholder); this file supersedes it. | Docs-only update to link this review after it lands. |

## Verdict

**BLOCKER/HIGH findings: none.** No blocker or high-severity correctness or honesty
issue was found; core code and manifest changes match the documented behavior.

**Ready for review: YES** — the branch is suitable for review/merge consideration on
the development branch after the documentation cleanups above.

**Ready for release: NO** — live authenticated Claude Code validation (scenarios A–H)
has not been performed and remains an explicit external blocker; no release, tag, or
publication is warranted.
