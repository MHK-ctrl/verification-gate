# v0.3 — Runtime validation milestone (working directory)

This directory holds the v0.3 validation artifacts. Anything not present yet is
pending; nothing here is a claim of completed work.

| Document | Purpose | Status |
|---|---|---|
| `BASELINE_REPORT.md` | Published baseline (0.2.0 / `9203ff4`) and baseline checks | Complete |
| `CLAUDE_CODE_COMPATIBILITY_MATRIX.md` | Event-by-event compatibility with Claude Code 2.1.353 | Complete (CLI/static); LIVE: none |
| `PLUGIN_RUNTIME_VALIDATION.md` | Real CLI validation without auth | Complete |
| `REAL_RUNTIME_TEST_REPORT.md` | Scenarios A–H: what ran, what is fixture, what is blocked | Complete — none LIVE; auth blocked |
| `POLICY_ENFORCEMENT_REPORT.md` | Setting-by-setting enforcement truth table | Complete |
| `STORAGE_SECURITY_REPORT.md` | Key rotation and storage hardening | Complete — rotation/retention not implemented |
| `LIVE_ENDPOINT_VALIDATION.md` | Read-only HTTPS checks | Complete — live read-only checks run |
| `VALIDATION_ACCURACY_REPORT.md` | Synthetic vs runtime evidence, per-status semantics | Complete — synthetic only + CLI/plugin checks |
| `PERFORMANCE_REPORT.md` | Measured latency | Complete (local workstation measurements) |
| `SECURITY_REVIEW.md` | Security findings | Complete (lead review) |
| `EXECUTION_REPORT.md` | Final milestone report | Complete |
| `INDEPENDENT_REVIEW.md` | Independent final review | Complete — separate reviewer agent; no blocker/high; docs cleanups applied |

Rules for this directory:

- No file in this directory may claim a live authenticated Claude Code result
  unless one was actually executed and recorded with command output.
- Credentials, tokens, or API keys must never appear here.
- "NOT RUN" and "FIXTURE TEST" are valid, required labels, not failures of honesty.

Additional files: `FINALIZATION_WORKLOG.md`, `MIGRATION.md`.
