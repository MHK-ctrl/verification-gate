# Standalone End-to-End Test Report

**No Claude Code, no model API, no network required** (except local loopback HTTP server and
`git` for scenario 9). All tests run in isolated temp directories through the real CLI,
engine, evidence store, task store, and validators.

Command (final run reported in `FINAL_TEST_REPORT.md`; focused run during development):

```bash
.venv/bin/pytest tests/standalone -o addopts="" -q
# 14 passed (12 scenario/CLI tests + 2 MCP protocol tests)
```

Test file: `tests/standalone/test_standalone_workflows.py`
MCP tests: `tests/standalone/test_mcp_standalone_workflow.py` (details in
`MCP_INDEPENDENT_VALIDATION.md`).

| # | Scenario | Test | Expected | Actual result |
|---|---|---|---|---|
| 1 | Verified file modification | `test_scenario_01_verified_file_modification` | `file_hash_matches` task complete/VERIFIED and completes; task file unchanged with wrong hash would not | **PASS**: `task evaluate` exit 0, requirement `VERIFIED`, `task complete` set `completed_at` |
| 2 | Missing evidence | `test_scenario_02_missing_evidence` | incomplete, requirement UNVERIFIED, missing list non-empty | **PASS**: exit 1, `UNVERIFIED`, `missing` populated |
| 3 | Partial evidence | `test_scenario_03_partial_evidence` | test_run with incomplete counts → PARTIAL, task incomplete | **PASS**: exit 1, `assessment_status=PARTIAL` |
| 4 | Contradictory evidence | `test_scenario_04_contradictory_evidence` | success + failure with same timestamp → CONTRADICTED | **PASS**: exit 1, `assessment_status=CONTRADICTED` |
| 5 | Stale evidence | `test_scenario_05_stale_evidence` | evidence 2h old with 60s requirement → STALE | **PASS**: exit 1, `assessment_status=STALE` |
| 6 | Tampered evidence | `test_scenario_06_tampered_evidence_detected` | `evidence --verify` fails nonzero; task evaluation does not verify | **PASS**: verify exit 1 `ok=false` with error; evaluation requirement != VERIFIED (integrity failure) |
| 7 | Cross-task isolation | `test_scenario_07_cross_task_isolation` | task A verifies; task B unverified; A's evidence attached to B cannot satisfy different command | **PASS**: A `VERIFIED`; B `UNVERIFIED` both before and after attaching A's evidence |
| 8 | Failed test + false success | `test_scenario_08_failed_test_not_overwritten_by_assertion` | failed test evidence → CONTRADICTED; agent assertion cannot flip it | **PASS**: `CONTRADICTED` before and after adding `agent_assertion`/`agent_reported` record |
| 9 | Real Git verification | `test_scenario_09_real_git_verification` | real temp repo commit verifies; bogus commit not verified | **PASS**: valid commit + clean worktree requirements `VERIFIED`; `deadbeef…` requirement not verified (`UNVERIFIED`/`CONTRADICTED`) |
| 10 | HTTP + SSRF | `test_scenario_10_http_verification_and_ssrf_policy` | default denies loopback; opt-in allows local server; 200 verifies, 500 contradicts; malformed/credential URL rejected | **PASS**: default probe not completed; with `VERIFICATION_GATE_ALLOW_PRIVATE=1` 200 → task complete, 500 → CONTRADICTED; `ftp://` and `user:pass@` exit 2 |
| 11 | CLI workflow (health/policy/report) | `test_cli_workflow_policy_health_and_reports` | policy init/check, health ok, task begin, text + JSON reports, no `claude` dependency in output | **PASS**: all assertions held; report JSON showed `evaluation.status=incomplete` for empty task |

## Notes and honest scope

- These are deterministic standalone tests; they prove the core works without any AI agent
  or Claude Code. They are **not** evidence about LLM claim behavior.
- Scenario 4 uses two records with an identical `observed_at` to exercise the documented
  same-timestamp contradiction rule.
- Scenario 8 uses a recorded `test_run` with `failed=1` and then an `agent_assertion` with
  `agent_reported` provenance; the engine ignores assertion provenance and keeps
  `CONTRADICTED`.
- Scenario 9 creates a real git repo in `tmp_path` with isolated git config; it never touches
  user repos or config.
- Scenario 10 binds a local `ThreadingHTTPServer` on 127.0.0.1 and exercises the real CLI
  probe and filesystem/HTTP policy; no external site is contacted.
- No scenario writes outside its temp project/state directory.

Status: **all ten required scenarios + CLI workflow executed and passed.**
