# v0.3 Finalization Worklog

Date: 2026-12-19 (UTC). Branch: `v0.3/claude-code-runtime-validation`.
`main` remains untouched at `9203ff44ac434934a5ea5ad5a67d2bef9e71d765`.

## 1. Initial working tree

```text
 M src/verification_gate/probe.py
 M src/verification_gate/validators/release.py
?? AGENTS.md
```

- `AGENTS.md` is project-local Graphify guidance created earlier; committed as project documentation (no secrets, no machine-specific paths).
- `graphify-out/` is already excluded via `.git/info/exclude` and was not committed.
- Both modified source files came from the interrupted live-endpoint subagent and are both the same change: add `_default_ssl_context()` fallback to the system CA bundle when `ssl.create_default_context()` loads zero CA certificates. Verified root cause in this environment: `.venv` Python reports `default ca certs: 0`; `/etc/ssl/cert.pem` exists and loads 123 certs. Without the fix, all live HTTPS probes failed TLS verification. **Retained** (safe, verification stays `CERT_REQUIRED` + `check_hostname=True`, no cert verification disabled).

## 2. Subagent recovery table

Eight agents were launched before the interruption; none had written a report file or committed source except the partial CA change above.

| # | Assignment | Recovered artifacts | Status | Integration |
|---|---|---|---|---|
| 1 | Runtime evidence package | none | No output found | Lead wrote `REAL_RUNTIME_TEST_REPORT.md` from direct CLI runs |
| 2 | Policy enforcement | none | No output found | Lead implemented env freshness + block-limit + manifest cleanup; `POLICY_ENFORCEMENT_REPORT.md` |
| 3 | MCP runtime | none | No output found | Existing 12-tool MCP tests re-run; documented in execution report |
| 4 | Storage key rotation | none | No output found | Not implemented; documented open limitation in `STORAGE_SECURITY_REPORT.md` |
| 5 | Live endpoint validation | partial CA bundle fix in `probe.py`/`release.py` (uncommitted) | Partial | Retained + regression tests; lead ran live read-only checks; `LIVE_ENDPOINT_VALIDATION.md` |
| 6 | Accuracy report | none | No output found | Lead wrote `VALIDATION_ACCURACY_REPORT.md` from measured runner output |
| 7 | Performance | none | No output found | Lead measured hooks/CLI/append and wrote `PERFORMANCE_REPORT.md` |
| 8 | Security review | none | No output found | Lead wrote `SECURITY_REVIEW.md`; separate final reviewer requested for `INDEPENDENT_REVIEW.md` |

No agent's completion was assumed. One final reviewer subagent (separate agent, not part of the original eight) completed `docs/v0.3/INDEPENDENT_REVIEW.md` with no BLOCKER/HIGH findings; its doc findings were applied and F-07 SSL boundary tests added.

## 3. Lead changes in this finalization

1. **Engine freshness env default** (`engine.py`): `_default_max_age(claim_type)` honors
   `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` (valid integer 1..604800); explicit claim
   `max_evidence_age_seconds` still overrides; invalid env falls back to per-type default.
2. **Strict block cap env** (`adapter.py`): `_strict_block_limit()` honors
   `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` accepted when in 1..10; invalid/out-of-range falls back to 3 (default 3); used by
   `Stop`/`SubagentStop` and `TaskCompleted`.
3. **Plugin manifest cleanup** (`.claude-plugin/plugin.json`, `.mcp.json`):
   removed `userConfig` and `${user_config.stateDir}` references that the hook binary and
   fresh-install loader could not honor. `claude plugin validate .` failed with an error
   when `${user_config.stateDir}` remained in `.mcp.json` after removing `userConfig`; both
   were removed together and validation now passes cleanly.
4. **Tests added:** `tests/integration/test_v03_policy_env.py` (4),
   `tests/unit/test_ssl_fallback.py` (3 parametrized/grouped cases),
   `tests/integration/test_live_endpoints.py` (3, opt-in via `VERIFICATION_GATE_LIVE_HTTP=1`).
5. **Reports:** all files listed in `docs/v0.3/README.md` finalized (except
   `INDEPENDENT_REVIEW.md`, produced or explicitly marked unavailable by the final review).

## 4. Deliberately not done

- Key rotation, log segmentation, retention/pruning: not implemented; documented open in
  `STORAGE_SECURITY_REPORT.md` and `LIMITATIONS.md`. No migration risk taken under time pressure.
- Authenticated Claude Code session: not attempted (no credentials; would require user login).
- No push/merge/tag/release. Branch remains local for review.
- Did not re-run optional full suites between every doc edit; one final integrated run is
  performed after all source/test changes and reported in `EXECUTION_REPORT.md`.
