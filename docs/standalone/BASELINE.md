# Standalone Release-Readiness Baseline

Date: 2026-12-19 (UTC)

| Field | Value |
|---|---|
| Repository | `github.com/MHK-ctrl/verification-gate` |
| Reviewed branch | `v0.3/claude-code-runtime-validation` @ `612f1069053b5b347ca6a43f067998dfd9936af9` |
| Published `main` | `9203ff44ac434934a5ea5ad5a67d2bef9e71d765` (v0.2.0, untouched) |
| New development branch | `v0.3/standalone-release-readiness` |
| Working tree at start | clean |
| Package version | 0.3.0, schema 1.0 |

## Baseline recorded by the reviewed branch

- 959 passed, 3 skipped (opt-in live endpoint tests); live endpoint tests passed separately (3).
- Ruff clean; mypy clean (23 source files).
- Benchmark 111/111 synthetic.
- Plugin structural validation and Claude Code plugin validation (isolated CLI 2.1.353) passed;
  authenticated Claude Code runtime not performed.
- Independent review (separate agent) completed for the reviewed branch: no BLOCKER/HIGH.

## Standalone gap identified before changes

- Core engine/store/policy/tasks/validators do **not** import Claude Code integration
  (verified by source inspection; only `cli.py` imports the adapter lazily for `hook claude-code`).
- CLI could list/inspect/evaluate tasks and validate policies, but could **not** register a
  task (`task begin`), attach recorded evidence (`task add-evidence`), complete a task
  (`task complete`), print a human/JSON task report (`task report`), or verify evidence
  integrity from the CLI (`evidence --verify`).
- MCP exposed `begin_task`/`register_requirements` but no way to attach a recorded evidence id
  to a task or evaluate/complete a task; a full standalone MCP workflow was therefore impossible.
- Docs led with Claude Code plugin onboarding rather than standalone CLI usage.

## What this milestone changes

- Adds the missing CLI task/evidence operations and `evidence --verify`.
- Adds MCP tools `add_task_evidence` and `evaluate_task` (12 → 14 tools).
- Adds standalone scenarios 1–10 as real end-to-end tests (`tests/standalone/`), including a full
  protocol-level MCP workflow.
- Repositions docs so standalone CLI/Python/MCP are primary and Claude Code is optional.
- Does not require Claude Code, Anthropic login, model API, Docker, database, or cloud service.
