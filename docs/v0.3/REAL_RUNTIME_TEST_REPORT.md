# Real Claude Code Runtime Test Report (v0.3)

**Verdict: NO LIVE AUTHENTICATED SESSION WAS RUN.** The Claude Code CLI is available
only as an isolated, unauthenticated local copy (2.1.353, `/tmp/vg-claude-code`,
`HOME=/tmp/vg-claude-home`). `claude auth status` reports `loggedIn: false`. No login,
account change, API key, or billing action was attempted.

## What was actually executed

| Check | Command | Result |
|---|---|---|
| CLI version | `claude --version` | `2.1.353 (Claude Code)` |
| Auth state | `claude auth status` | `{"loggedIn": false, "authMethod": "none"}` |
| Plugin strict validation | `claude plugin validate . --strict` | **PASS**, exit 0, "✔ Validation passed" |
| Plugin load inventory | `claude --plugin-dir <repo> plugin details verification-gate` | **PASS**: 1 skill, 1 agent, 16 hooks, 1 MCP server, ~89 always-on tokens |
| Connectivity | `claude doctor` | API endpoints reachable (HTTP 200); not signed in; keychain not writable |

These prove the plugin structure loads in the real CLI. They do **not** prove that any hook
fires during a model turn or that strict mode blocks in a live session.

## Phase 4 scenarios

Labels: **LIVE** (observed in an authenticated Claude Code session), **FIXTURE TEST**
(exercised through repository code with documented payloads, not through Claude Code),
**NOT RUN** (not executed). No scenario is LIVE.

| ID | Scenario | Live result | Non-live evidence available | Reason not live |
|---|---|---|---|---|
| A | Unsupported completion claim | **NOT RUN (LIVE)** | FIXTURE TEST: `tests/integration/test_claude_code_hooks.py` (Stop advisory/strict, claim detection), `tests/unit/test_engine.py`; strict path emits `decision: block` | No authenticated session |
| B | Verified completion (file change + tests) | **NOT RUN (LIVE)** | FIXTURE TEST: hook tests record `test_run` from Bash payloads; engine tests verify complete counts → VERIFIED; filesystem validator tests | No authenticated session |
| C | Failed test followed by false success | **NOT RUN (LIVE)** | FIXTURE TEST: `test_claude_code_hooks.py` failure recording and contradiction paths; adversarial freshness/contradiction tests | No authenticated session |
| D | Deployment origin without health verification | **NOT RUN (LIVE)** | FIXTURE TEST: `tests/unit/test_engine.py` `deployment_healthy` partial/contradicted/verified cases; `tests/integration/test_cli.py` probe tests against local HTTP server | No authenticated session; no public deployment performed by design |
| E | Task completion with missing evidence | **NOT RUN (LIVE)** | FIXTURE TEST: `tests/integration/test_task_gate.py` (strict blocks registered task, advisory warns, completes after evidence ref) | No authenticated session |
| F | Subagent isolation | **NOT RUN (LIVE)** | FIXTURE TEST: session-scope adversarial tests and hooks tests with agent_id propagation; no live subagents spawned | No authenticated session; no live subagent execution |
| G | Context compaction | **NOT RUN (LIVE)** | FIXTURE TEST: `test_claude_code_lifecycle.py` PreCompact ledger/PostCompact recording; no real compaction was triggered | No authenticated session; no model turn to compact |
| H | Normal-session overhead | **NOT RUN (LIVE)** | Measured locally out-of-session: in-process hook median 1.29–3.10 ms; CLI hook subprocess median 99.4 ms (see `PERFORMANCE_REPORT.md`) | No authenticated session; no live session overhead measured |

## Explicitly not verified

- Actual `PostToolUse` / `PostToolUseFailure` payload shapes produced by 2.1.353 (fixtures use documented shapes).
- Whether `Stop`/`SubagentStop`/`TaskCompleted` block a real turn; whether Claude Code reads `decision: "block"` from our JSON output as expected.
- Whether MCP server starts and exposes 12 tools to the model inside a session.
- Whether the skill/commands/agent are invoked by the model; the loader lists them but model use is untested.
- Windows plugin hook execution via `verification-gate-hook.cmd`.
- Plugin `--bare` / `--no-hooks` bypass semantics in a real session (documented escape hatches only).

## Reproduction requirement for live validation

1. Authenticate Claude Code in a user-controlled environment (do not put credentials in this repo).
2. `claude plugin validate /path/to/verification-gate` → expect pass.
3. Load with `claude --plugin-dir /path/to/verification-gate` (or install plugin from a marketplace) in a disposable project.
4. Run scenarios A–H in `docs/claude-code/QUICKSTART.md` style; record hook debug (`claude --debug=hooks,mcp --debug-file <path>`), state dir contents, and engine statuses.
5. Replace each NOT RUN/FIXTURE row above with verbatim output before making any live-runtime claim.

This report must not be cited as evidence that verification-gate was runtime-validated inside Claude Code.
