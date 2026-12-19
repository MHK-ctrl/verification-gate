# MCP Independent Validation

Date: 2026-12-19. No Claude Code, no Anthropic login, no model call, no network.

## Harness

- **Server:** real subprocess `python -m verification_gate mcp` (stdio transport).
- **Client:** official MCP Python SDK `ClientSession` + `stdio_client` from the project's
  `mcp==2.3.0` optional extra, under `anyio.fail_after(45)`.
- **Isolation:** temporary project root + temporary `VERIFICATION_GATE_STATE_DIR`.
- **Scope:** protocol-level harness; this does not claim compatibility with every MCP client.

Test file: `tests/standalone/test_mcp_standalone_workflow.py` (2 tests).
Command result: **14 passed** for `tests/standalone` (12 CLI/e2e + 2 MCP).

## Tools exposed (14)

Original 12 plus `add_task_evidence` and `evaluate_task`:
`claim_evidence`, `get_claim`, `list_evidence`, `verify_filesystem`, `verify_git`,
`verify_git_remote`, `probe_http`, `begin_task`, `get_task`, `register_requirements`,
`add_task_evidence`, `evaluate_task`, `get_session_status`, `get_verification_report`.

No shell, command execution, file-write, or arbitrary-network tools. Every tool advertises an
object input schema and rejects unknown arguments; `probe_http` is the only HTTP tool (same
private-target/DNS/size/redirect policy as CLI) and `verify_git_remote` performs a read-only
live `git ls-remote`.

## Workflow executed (actual assertions)

1. **Initialize** → `server_info.version == "0.3.0"`.
2. **Discover tools** → exactly the 14 expected names; no dangerous names; all schemas are
   `type: object`.
3. **Register task `mcp-file`** with `file_exists(hello.txt)` → `requirement_count=1`;
   `get_task` returns `evaluated: false` and requirements; `evaluate_task(complete=true)`
   → `status=complete`, `completed=true`, requirement `VERIFIED` (built-in read-only
   filesystem validator).
4. **Register task `mcp-tests`** with `tests_passed(pytest -q)`:
   - before evidence: `evaluate_task` → `incomplete`, requirement `UNVERIFIED`;
   - `add_task_evidence` with unknown `ev_…` → structured tool error "evidence not found";
   - `evaluate_task` with invalid task id `"bad id!"` → structured tool error;
   - `add_task_evidence(task_id, real evidence_ref)` → links evidence, returns task with
     `evidence_refs[0].evidence_ref`;
   - `evaluate_task(complete=true)` → `complete`, `completed=true`, `VERIFIED`.
5. **Report** → `get_verification_report` shows ≥2 tasks, ≥2 completed, and
   `store_integrity.ok: true`.
6. **Shutdown** → clean exit of stdio context/client; no lingering process.

Second test verifies duplicate task creation is rejected, and requirement objects containing
`status: "VERIFIED"` are rejected as invalid requirements.

## Existing MCP tests retained

All 16 existing MCP tests (`tests/integration/test_mcp.py`, `test_mcp_tools.py`) pass with the
expanded tool list; `EXPECTED_TOOLS` was updated from 12 to 14. Input validation, oversized
payload rejection, stdout protocol hygiene, private/loopback denial, task requirement rules,
and error redaction remain covered there.

## Limitations

- No live Claude Code or other GUI MCP client tested; transport is stdio only.
- DNS answer changing between policy check and connect remains documented residual.
- MCP servers inherit the local user's filesystem permissions; stdio trust is local-user trust.
- `evaluate_task(complete=true)` returns `completed: false` with the evaluation when
  requirements are unsatisfied (not a transport error); missing task/evidence/args are tool
  errors.
