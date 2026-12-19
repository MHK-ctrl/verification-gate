# Standalone Final Test Report

Date: 2026-12-19 (UTC). Branch: `v0.3/standalone-release-readiness`.
No Claude Code, Anthropic account, model API, Docker, database, or cloud service used.

## Final integrated validation (one pass on final tree)

```text
.venv/bin/pytest -o addopts="" -q
973 passed, 3 skipped in 58.30s
```

- 3 skipped = opt-in live endpoint tests (`VERIFICATION_GATE_LIVE_HTTP=1`); not required for
  standalone functionality.
- Includes 14 new standalone tests (`tests/standalone/`: 12 CLI/scenario + 2 real-stdio MCP)
  and all 959 previously verified tests (no existing tests weakened/deleted).

```text
.venv/bin/ruff check .                      All checks passed!
.venv/bin/mypy                              Success: no issues found in 23 source files
.venv/bin/python benchmarks/runner.py --format text
cases: 111 (passed=111, failed=0)           Result: PASS (all case expectations matched)
.venv/bin/python scripts/validate_plugin.py plugin structure: OK
claude plugin validate . --strict           exit 0, ✔ Validation passed  (isolated CLI 2.1.353)
```

## Standalone scenarios 1–10

Executed end-to-end through real CLI/engine/store/tasks/validators in isolated temp dirs;
details and per-scenario assertions are in `END_TO_END_TEST_REPORT.md`.
Result: **10/10 PASS** plus CLI workflow test (`test_cli_workflow_policy_health_and_reports`)
and policy-change detection test
(`test_policy_change_detected_without_explicit_policy_flag`).

## MCP protocol validation

Real subprocess stdio server + official MCP Python SDK client:
- initialize (version 0.3.0), `list_tools` (14 expected tools, strict object schemas),
- `begin_task` → `get_task` → `evaluate_task(complete)` for file and tests requirements,
- `add_task_evidence` (unknown evidence rejected), duplicate/bad task ids rejected,
- `get_verification_report` (`store_integrity.ok`, completed task counts),
- clean shutdown.
Result: **2/2 MCP workflow tests PASS** (`MCP_INDEPENDENT_VALIDATION.md`). Existing 16 MCP
tests also pass with updated EXPECTED_TOOLS (14).

## Packaging and isolated install smoke

```text
.venv/bin/python -m build
Successfully built verification_gate-0.3.0.tar.gz and verification_gate-0.3.0-py3-none-any.whl

fresh venv, wheel (core deps only, no mcp extra):
  verification-gate version → verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
  verification-gate health --root . → ACTIVE, mcp.importable: false (no crash)
  plugin files bundled under verification_gate/plugin/ (hooks.json, icon.png)

fresh venv, sdist:
  verification-gate version → verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
  plugin/hooks/hooks.json present
```

## Lightweight performance measurements (local workstation, not a benchmark)

Method: small temp project/state; CLI times are subprocess wall-clock (include Python
interpreter startup); store times in-process.

| Operation | Measured |
|---|---|
| CLI `version` | median 86.8 ms (5 runs) |
| CLI `health` | median 342.0 ms (5 runs) |
| CLI `task begin` (startup + registration) | median 93.1 ms (5 runs) |
| CLI `task evaluate` (startup + validation) | median 93.9 ms (5 runs) |
| `EvidenceStore.append` (in-process) | median 0.71 ms, p95 0.81 ms (40 appends) |
| `EvidenceStore.load` verify 40 records + head | 0.47 ms |
| MCP process initialize | 309.1 ms |
| MCP `list_tools` | 1.6 ms |
| MCP `begin_task` tool call | 21.5 ms |
| MCP `evaluate_task` tool call | median 2.1 ms (5 calls) |

No always-on service; MCP is a stdio child process; hooks are not required for standalone.

## Limitations carried

- All 10 scenarios use deterministic synthetic evidence, not live agent behavior.
- HTTP test uses local loopback server + opt-in allow-private, not external deployment.
- Git test uses local temp repo; no live remote push.
- Security review findings and accepted same-user boundary are in `SECURITY_REVIEW.md`.
- Claude Code integration remains optional; authenticated live session still unvalidated.
