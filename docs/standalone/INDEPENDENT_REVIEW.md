# Independent Review — Standalone Release Readiness (v0.3)

## Independence and scope

Separate reviewer agent (fresh context, read-only) that did not author this milestone;
only this file was created. No network, no Claude Code invocation, and no full-suite run
were used. Reviewed branch `v0.3/standalone-release-readiness`, diff `612f106..6f7d21e`
(the lead committed the working tree as `6f7d21e` mid-review; the final test run below is
on that clean commit). Scope: `src/verification_gate/{cli,policy,mcp/server}.py`,
`tests/standalone/*`, `tests/integration/test_mcp_tools.py`, `docs/standalone/*`, and the
changed README/INTEGRATIONS/LIMITATIONS/ARCHITECTURE docs.

## Commands actually run

- `git status --short`, `git diff`, `git diff --stat main`, `git show --stat HEAD`,
  `git diff 612f106..HEAD`, targeted `grep`/source reads.
- `.venv/bin/pytest tests/standalone tests/integration/test_cli.py tests/integration/test_policy_cli.py tests/integration/test_mcp.py tests/integration/test_mcp_tools.py -o addopts="" -q`
  → **53 passed in 31.09s** (identical run before the commit: 53 passed in 33.83s).
- `.venv/bin/pytest tests/standalone --collect-only -q -o addopts=""` → 14 tests.
- `.venv/bin/verification-gate task --help` / `task begin|complete|report --help` /
  `evidence --help` / `version`; `policy check --path examples/policy/verification-gate.toml`
  → `ok: true`, exit 0.
- Temp-dir CLI runs: `task begin` (explicit JSON and `--policy`), `add-evidence` (valid/
  unknown), `evaluate`, `complete`, `report` (text/JSON), `evidence --verify`, exit codes,
  policy edit/delete, requirement with `"status"` field.
- Python import hook blocking `mcp`: core/CLI/mcp package imports succeeded; `health`
  returned exit 0 with `mcp.importable: false`; CLI/MCP default policy fingerprints equal.

## Verified (no defect found)

1. **Core independence:** `engine`, `evidence`, `tasks`, `policy`, `validators`, `probe`,
   `detectors` do not import `claude_code` or `mcp`; only `cli.py` lazily imports the hook
   adapter inside `_cmd_hook_claude_code`, and `_cmd_health` handles a missing `mcp` extra.
2. **CLI workflow:** `task begin/add-evidence/complete/report` and `evidence --verify` work;
   exit codes 0/1/2 match docs; unknown evidence exits 2; incomplete `complete` exits 1 and
   leaves the task open; caller-supplied `status` is rejected; tampered store fails verify.
3. **MCP additions:** 14 tools discovered/asserted; `add_task_evidence` validates ID regex,
   existing evidence, existing task/requirement; `evaluate_task` validates `task_id`/`complete`,
   requires an existing task, uses the engine, and sets completed only when all requirements
   are satisfied. No shell or arbitrary file-write tools. `EXPECTED_TOOLS` updated (14).
4. **E2E tests:** scenarios 1–10 assert concrete expected statuses/exit codes (not
   tautologies), use real CLI/engine/store/validators, local git and a loopback HTTP server
   only; no Claude Code or external network; 14 standalone tests collect and pass.
5. **SEC-01 honesty:** `docs/standalone/SECURITY_REVIEW.md` clearly records SEC-01 as HIGH,
   states a same-user shell can forge evidence via `hook claude-code`/`store.append`, and says
   it is an accepted, disclosed boundary—not solved. README and LIMITATIONS L26 repeat it.
   No doc claims malicious same-user shell cannot forge evidence. Default policy is shared
   CLI/MCP (`policy.default_policy()`, equal fingerprints).
6. **Docs vs CLI:** new command flags match `--help`; example policy parses; docs explicitly
   state no authenticated/live Claude Code validation was performed and Claude Code is optional.
7. **Lead-reported only (not re-run):** full suite 973 passed/3 skipped, wheel-only smoke test
   without `mcp`, lint/mypy/benchmark.

## Findings

| ID | Severity | File | Issue | Remediation |
|---|---|---|---|---|
| IR-01 | MEDIUM | `src/verification_gate/cli.py` (`_project_policy_for_evaluation`) | When no project `verification-gate.toml` exists, CLI passes `policy=None` (no fingerprint check). Verified: begin task with project policy → delete policy → `task evaluate` returns `complete`/`VERIFIED` (no `policy_mismatch`); task begun with external `--policy` then evaluated without `--policy` also skips mismatch. MCP compares against `default_policy()` and would report mismatch. SEC-05 is marked "Mitigated"; this edge is not. | Return `default_policy(), "default"` when no policy file (match MCP), or always compare the stored fingerprint; add a deletion test alongside the edit test. Requirements remain enforced from the task record, so this is a policy-change signal gap, not a verification bypass. |
| IR-02 | LOW | `docs/standalone/ARCHITECTURE.md` §"Known caveat in this revision" | Stale caveat says `health` exits 3 without `mcp`; actual code (verified) exits 0 with `mcp.importable: false`, and the same doc's header says the fix is in place. | Remove the caveat or replace it with the fixed behavior. |
| IR-03 | LOW | `docs/standalone/INTEGRATION_CONTRACT.md` header and §6.1 | Still labels task surfaces "In-progress ... subject to final `--help`/`tools/list`/tests" and edge cases "while task commands are being finished"; they are implemented, committed and tested. | Change to final/stable wording. |
| IR-04 | LOW | `docs/standalone/CLI_WORKFLOW.md` §B; `docs/INTEGRATIONS.md` §6 | `policy_source` docs say `default`/`file`/`--policy` path and that CLI/MCP "record `policy_source: \"file\"`". Actual CLI emits the resolved policy path for a project file too; MCP emits `"file"`; the task record stores only `policy_fingerprint`. | Document CLI = `"default"` or resolved path, MCP = `"default"`/`"file"`; note `policy_source` is response metadata, not stored in the task. |
| IR-05 | LOW | `src/verification_gate/cli.py`, `mcp/server.py` | Repeat completion is inconsistent/undocumented: `task complete` on a completed task exits 2 ("already completed"); MCP `evaluate_task(complete=true)` on a completed task returns a ToolError. | Document the behavior, or treat already-completed as idempotent/negative exit 1 with the evaluation. |
| IR-06 | LOW | `CHANGELOG.md` Added section | Says `tests/standalone/` is "11 ... scenario/CLI tests ... and 2 ... MCP" (13); actual is 14 (12 scenario/CLI including the policy-change test + 2 MCP). Other reports already say 14. | Update the count to 14 (12 + 2). |
| IR-07 | INFO | `docs/standalone/END_TO_END_TEST_REPORT.md`; `tests/standalone/test_standalone_workflows.py` | Scenario 1 "Expected" mentions a wrong-hash negative case not asserted in that test; scenario 6 asserts `!= VERIFIED` and scenario 9 allows `UNVERIFIED`/`CONTRADICTED` (meaningful, not tautological, but looser than exact). | Tighten assertions or align the report wording; optional. |
| IR-08 | INFO | `docs/LIMITATIONS.md` L16; `docs/standalone/QUICKSTART.md` line 88 | Pre-existing L16 still says no `claude` CLI exists/`plugin validate` never ran, contradicting L84 and README's isolated CLI 2.1.353 structural validation. QUICKSTART's "cannot set a status" is narrowly true but lacks a same-user-shell caveat pointer. | Refresh L16; add a one-line pointer to the SEC-01 same-user boundary in QUICKSTART. |

## Verdict

**PASS WITH CONDITIONS** (for release review, not release itself). No BLOCKER; the
standalone core, CLI, MCP additions, E2E tests, and SEC-01 disclosure meet the milestone's
claim of a Claude Code–independent workflow. Conditions: resolve IR-01 (or explicitly
document the CLI fallback edge) and correct the stale doc statements IR-02..IR-06 before
release. **Standalone is ready for release review; it is not itself a release approval.**
No authenticated Claude Code runtime validation is needed for this standalone milestone;
Claude Code remains optional.

## Lead remediation disposition (post-review)

| ID | Status | Action |
|---|---|---|
| IR-01 MEDIUM | **Fixed** | CLI `_project_policy_for_evaluation` now returns the shared `default_policy()` when no project policy exists (matching MCP), so policy deletion and external-`--policy` omission produce `policy_mismatch`; deletion case added to `test_policy_change_detected_without_explicit_policy_flag`. |
| IR-02 LOW | **Fixed** | `docs/standalone/ARCHITECTURE.md` caveat replaced with the actual behavior (`health` exits 0, `mcp.importable: false` without extra). |
| IR-03 LOW | **Fixed** | `docs/standalone/INTEGRATION_CONTRACT.md` now describes task surfaces as stable/implemented and tested. |
| IR-04 LOW | **Fixed** | `CLI_WORKFLOW.md`/`INTEGRATIONS.md` now state CLI `policy_source` is `"default"` or the resolved path, MCP uses `"default"`/`"file"`, and source is response metadata (task stores fingerprint only). |
| IR-05 LOW | **Documented** | Repeated `task complete` on a completed task exits 2 ("already completed"); MCP returns a tool error. Documented in CLI_WORKFLOW/INTEGRATIONS. |
| IR-06 LOW | **Fixed** | CHANGELOG updated to 12 standalone scenario/CLI tests + 2 MCP tests = 14. |
| IR-07 INFO | **Fixed/Clarified** | Scenario 1 now asserts wrong-hash → CONTRADICTED; scenario 6/9 assertions remain meaningful status checks documented in the report. |
| IR-08 INFO | **Fixed** | LIMITATIONS L16 updated to reflect isolated CLI 2.1.353 validation/load (no authenticated session); QUICKSTART adds SEC-01 same-user caveat pointer. |

Re-run after fixes: `.venv/bin/pytest tests/standalone tests/integration/test_policy_cli.py -o addopts="" -q` → 17 passed in 7.96s; ruff/mypy clean. Full-suite result recorded in `FINAL_TEST_REPORT.md` after final commit.
