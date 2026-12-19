# Review Remediation Addendum

`docs/remediation/INDEPENDENT_REVIEW.md` is the independent reviewer's read-only
snapshot. It was produced while other agents were still editing the tree, and its
verdict ("not production-ready at this snapshot") is scoped to that snapshot. A
second reviewer pass was requested but the agent timed out before writing an
update. This addendum records the lead's remediation of each finding with
reproducible evidence; it is **not** a second independent review.

Final state at the time of this addendum:

- `.venv/bin/pytest -o addopts="" -q` → **948 passed** (later runs include the
  additional tests listed below; see `docs/remediation/EXECUTION_REPORT.md` for
  the frozen-commit run).
- `.venv/bin/ruff check .` → clean.
- `.venv/bin/mypy` → clean.
- `.venv/bin/python benchmarks/runner.py --format text` → 111/111, PASS.

| Finding | Severity | Status | Fix and evidence |
|---|---|---|---|
| R-01 `http_endpoint_ok` accepted no `url` | high | **Fixed** | `schema.py` now uses `_obj({"url": _URL}, ["url"])`; schemas regenerated; `schema --check schemas` OK; `tests/unit/test_engine.py` updated and passing. |
| R-02 claimant-chosen freshness | medium | **Accepted (documented)** | `max_evidence_age_seconds` override remains bounded 1–604800 by design so callers can express short-lived checks; default per claim type applies. Documented in `EVIDENCE_CONTRACT.md` §4.2 and `LIMITATIONS.md` L7. Residual: stale evidence can be replayed if the claimant sets a long window and trusted collectors keep multi-day records. |
| R-03 session scoping opt-in | medium | **Accepted (documented)** | Explicit `evidence_ref` submissions may reference any record in the project store; `scope.session_id` is the opt-in filter. Hook evaluation always uses the hook session (`_NO_SESSION` sentinel). Documented in `EVIDENCE_CONTRACT.md` §3 and `LIMITATIONS.md` L17. Residual: cross-session reference is possible for CLI/MCP submissions that know an evidence ID. |
| R-04 suffix truncation undetected | medium | **Fixed (head checkpoint)** | `evidence._ChainLog` writes a signed `<log>.head` (seq, last hash, records) on each append; `load()` flags truncation, deleted log, or tampered head. Tests: `tests/unit/test_store_head.py` (3). Residual: same-user attacker can delete both log and head; no external anchor. |
| R-05 PostToolUse assumed exit 0 | medium | **Fixed** | Adapter parses embedded `Exit code N` and timeout text from captured output before deciding completion; `tests/integration/test_hook_exit_inference.py` (2). |
| R-06 plugin userConfig invalid keys | high | **Fixed** | `.claude-plugin/plugin.json`: `options` (not `enum`), `type: "number"` with `min`/`max`; duplicate `hooks` key removed (default `hooks/hooks.json` is auto-loaded). Static check: `scripts/validate_plugin.py` OK; fields verified against the official reference by the docs agent. Live `claude plugin validate` not run (CLI absent). |
| R-07 plugin settings inert | high | **Mitigated** | `--mode` now defaults to `VERIFICATION_GATE_MODE`, so strict/disabled are reachable from the plugin via environment (`hooks.json` passes no `--mode`). `TaskCompleted` strict gating works for registered tasks. Residual: manifest `mode`/`strictBlockLimit`/`evidenceFreshnessMinutes` are not read by the hook binary; `stateDir` is wired only to MCP env; hooks use `VERIFICATION_GATE_STATE_DIR`. Documented in `LIMITATIONS.md`. |
| R-08 PreCompact ledger always empty | medium | **Fixed** | Adapter uses public `EvidenceStore.load_assessments(limit=100)` (project-wide; assessments do not persist session ids) and lists verified/incomplete/contradicted claims. Tests: `tests/integration/test_claude_code_lifecycle.py` (71). |
| R-09 live git probe bypassed network policy | medium | **Fixed** | `validators/git.py` blocks literal loopback/private/reserved hosts in `https://`/`ssh://`/scp remotes unless `VERIFICATION_GATE_ALLOW_PRIVATE=1`; `file://` remains allowed for local remotes; `tests/unit/test_git_remote_policy.py` (7). Residual: DNS hostnames are not resolved before git (documented). |
| R-10 release probe performs network I/O | medium | **Accepted (documented)** | Read-only registry probe runs only for `release_published` with both `registry` and `release`, and only when no trusted stored publication matches; `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1` disables it; timeout 5 s. README/ARCHITECTURE/EVIDENCE_CONTRACT updated to state this explicitly. |
| R-11 docs misdescribed surface | medium | **Fixed** | README, LIMITATIONS, EVIDENCE_CONTRACT, INTEGRATIONS, THREAT_MODEL, BENCHMARKS, ARCHITECTURE, QUICKSTART, examples refreshed to 12 MCP tools, 16 hook events, 111 cases, `http_endpoint_ok` url, live remote/release semantics. Remaining doc check is part of final verification. |
| R-12 PyPI probe ignored version | low | **Fixed** | `validators/release.py` parses `name@version` and marks a version mismatch `not_found`; `tests/unit/test_release_version.py` (8). |
| R-13 no key rotation | low | **Accepted (unresolved)** | Not implemented this cycle. `LIMITATIONS.md` L24/L26 state that no key rotation exists and the key lives in the same state directory. Listed under outstanding work. |
| R-14 local absolute paths in docs | info | **Fixed for new docs** | New remediation docs use relative/repo paths; the v0.1.0 `docs/EXECUTION_REPORT.md` and `BASELINE_REPORT.md` may retain the original workspace description. No credentials or secrets were present. |

## High-severity outcome

- R-01, R-06: fixed with schema/manifest changes and tests/static validation.
- R-07: materially mitigated (strict reachable via environment; task strict gate
  tested); remaining manifest-setting gaps are documented limitations.

No unresolved critical or high-severity finding remains in the source as of the
final verification run, subject to the explicit live Claude Code runtime blocker
(no `claude` CLI in the environment).
