# Standalone Integration Contract

This document defines the framework-independent contract for using
`verification-gate` without Claude Code: through the **CLI**, the **Python API**,
or the **MCP server**. It describes `0.3.0` (engine `0.3.0`, schema `1.0`).

Two rules drive the contract:

1. The caller submits an assertion and references to gate-recorded evidence. It
   never supplies a status, verdict, or trust label.
2. Only the engine assigns a status. Only `VERIFIED` (with
   `allowed_to_claim: true`) permits stating the completion claim as verified.

> **Stable standalone task surfaces (0.3.0).** CLI `task begin`, `task add-evidence`,
> `task complete`, `task report` and MCP tools `add_task_evidence` and `evaluate_task`
> are implemented, tested (`tests/standalone/`), and covered by `--help`/`tools/list`.
> This contract does not claim authenticated Claude Code validation; Claude Code is
> not required.

## 1. Interfaces

### 1.1 CLI (`verification-gate`)

Install: `pip install verification-gate` (core, `jsonschema` only) or
`pip install "verification-gate[mcp]"` for the MCP server. Entry point:
`verification-gate` or `python -m verification_gate`.

Shared options on most commands: `--root PATH` (allowed project root; default
cwd) and `--state-dir PATH` (default `VERIFICATION_GATE_STATE_DIR`, else
`$XDG_STATE_HOME/verification-gate`, else `~/.local/state/verification-gate`).

| Command | Purpose |
|---|---|
| `version` / `--version` | Print `verification-gate 0.3.0 (engine 0.3.0, schema 1.0)` |
| `schema [NAME] [--list] [--output DIR] [--check DIR]` | Print/export/check JSON Schemas |
| `validate [FILE] [--schema NAME] [--quiet]` | Structure-only validation (default `claim-submission`); file omitted/`-` reads stdin |
| `claim [FILE]` | Submit a claim, persist and print the assessment |
| `inspect CLAIM_ID` | Read one persisted assessment |
| `evidence [--limit N] [--session-id ID] [--verify]` | List evidence summaries (newest first, limit 1–100, default 20) or verify store integrity |
| `probe http URL [--timeout SECONDS] [--session-id ID]` | One HTTP GET recorded as `http` evidence |
| `policy init [--path FILE] [--force]` / `policy check [--path FILE]` | Write starter policy / validate policy and print fingerprint |
| `task list|status|begin|add-evidence|evaluate|complete|report` | Task lifecycle and evaluation (see §5; task commands implemented) |
| `health` | JSON health report (see §6.1 and the `mcp` extra caveat) |
| `plugin path|show` | Print bundled Claude Code plugin path/manifest (inspection only) |
| `mcp` | Run the stdio MCP server (requires optional `mcp` extra) |
| `benchmark [--format text|json] [--cases-dir DIR] [--output FILE] [--quiet]` | Delegate to `benchmarks/runner.py` |
| `hook claude-code ...` | Claude Code hook adapter entry point (Layer C; not needed standalone) |

Flags shown were verified against the CLI parser/help on this branch; treat
`verification-gate <command> --help` as final for any flag-level detail.

### 1.2 Python API

```python
from verification_gate import (
    EvidenceStore, VerificationEngine, Status,
    SCHEMA_VERSION, ENGINE_VERSION, default_state_dir, redact_secrets,
)
```

| API | Contract |
|---|---|
| `EvidenceStore(state_dir=None, project_root=None)` | Project-scoped signed store; defaults `state_dir=default_state_dir()`, `project_root=realpath(cwd)`. Attributes include `project_id`, `state_dir`, `project_root`. |
| `store.append(*, type, details, provenance="observed_tool_result", origin="unknown", observed_at=None, expires_at=None, session_id=None, tool_use_id=None, agent_id=None, notes=None)` | Validate and append an evidence record; returns the record including engine-generated `evidence_id` (`ev_...`). Raises `ValueError` on invalid type/provenance/details/schema, `EvidenceStoreError` on store/key integrity failure. |
| `store.load(*, verify=True)` → `LoadResult(records, errors)` | Verify full log + head checkpoint; returns valid prefix and error strings (does not raise on corrupt logs). |
| `store.get(evidence_id)` / `store.recent(limit=20, session_id=None)` | Lookup / newest-first records |
| `store.get_assessment(claim_id)` / `store.load_assessments(session_id=None, limit=100)` / `store.integrity_errors()` | Persisted assessments / integrity errors for both logs |
| `VerificationEngine(store, *, root=None, clock=utcnow)` | `root` defaults to `store.project_root` (realpath). |
| `engine.claim_evidence(payload)` / `engine.submit_claim(payload)` | Validate, evaluate, validate assessment, persist, return assessment dict. Raises `SchemaValidationError` (`.errors`), `ClaimInputError`, or store errors. |
| `engine.get_claim(claim_id)` / `engine.list_evidence(limit=20, session_id=None)` | Same data as CLI `inspect` / `evidence`; `get_claim` returns `None` if absent/invalid. |
| `verification_gate.probe.probe_http(url, *, timeout=10.0, root, state_dir=None, session_id=None, follow_redirects=False, max_redirects=0, max_response_bytes=4 MiB, expected_status=None, expected_content_type=None, required_headers=None, retries=0)` | Perform one GET and append `http` evidence; network failures are recorded (`completion: failed|timed_out`), malformed input raises `ProbeInputError`. |
| `verification_gate.tasks.TaskStore(state_dir=None, project_root=None, *, clock=utcnow)` | `begin_task`, `register_requirements`, `add_evidence_ref`, `get_task`, `list_tasks`, `summary`, `evaluate_task`, `complete_task`; module-level wrappers also exist. |
| `verification_gate.policy.load_policy(path)` / `parse_policy(dict)` / `policy_fingerprint(policy)` | Strict policy loading and 64-hex fingerprint. Raises `PolicyError`. |
| `verification_gate.validators` | `validate_filesystem`, `validate_commit_exists`, `validate_repository_state`, `validate_push_state`, `validate_remote_state`, `repository_identity`; `ValidatorError` for bad input. |

`VerificationEngine.evaluate_for_hook()` is a Claude Code Stop-hook helper and is
not part of the standalone integration contract. Direct Python calls do not apply
the CLI/MCP 256 KiB transport cap; callers passing untrusted large payloads should
enforce their own size limit.

### 1.3 MCP server

- Launch: `verification-gate mcp` (or `python -m verification_gate mcp`). Stdio
  transport only; stdout is reserved for MCP protocol messages, diagnostics go to
  stderr. Optional extra: `mcp>=2.3,<3`. Without it, `verification-gate mcp`
  prints an install hint to stderr and exits `2`.
- Root: `VERIFICATION_GATE_ROOT` if set (must be an existing directory) else cwd.
  State dir: `VERIFICATION_GATE_STATE_DIR` / default state dir. Server identity:
  `name="verification-gate"`, `version="0.3.0"`.
- Tools (discover live with `tools/list`; **14**):

| Tool | Arguments (JSON object) | Behavior |
|---|---|---|
| `claim_evidence` | `submission` (object) | Evaluate/persist a claim submission; returns assessment. Payload limit 256 KiB. |
| `get_claim` | `claim_id` | Return persisted assessment; error if missing/invalid |
| `list_evidence` | `limit?=20` (1–100), `session_id?` | Safe evidence summaries `{project_id, evidence: [...]}` |
| `verify_filesystem` | `path`, `sha256?` | Live read-only filesystem observation; not recorded (`recorded: false`, ephemeral `val_...` id) |
| `verify_git` | `repo?="."`, `commit?` | Live read-only local git observation; not recorded |
| `verify_git_remote` | `repo?="."`, `remote?="origin"`, `branch?` | Live read-only `git ls-remote` observation; not recorded; returns structured `UNSUPPORTED` only if verifier missing |
| `probe_http` | `url`, `timeout?=10` (1–60), `session_id?` | One HTTP GET recorded as `http` evidence; SSRF/private-target policy enforced |
| `begin_task` | `task_id`, `requirements?` (list of `{claim_type, parameters}`) | Create open task; scoped by project `verification-gate.toml` or fixed default; returns `{tool, task, requirement_count, policy_source, policy_fingerprint}` |
| `get_task` | `task_id` | Return stored task (`evaluated: false`; requirements are not evidence) |
| `register_requirements` | `task_id`, `requirements` (non-empty) | Append requirements to open task (identical duplicate is idempotent); returns `{tool, task, added, requirement_count}` |
| `get_session_status` | `session_id?` | Counts of the five statuses; with `session_id` filters by evidence linkage (`session_filter: "evidence_linkage"`) |
| `get_verification_report` | none | Consolidated project report: assessments, evidence, tasks, store integrity |
| `add_task_evidence` | `task_id`, `evidence_ref`, `requirement_id?` | Link existing `ev_...` evidence to a task; errors if evidence/task/requirement missing or task completed |
| `evaluate_task` | `task_id`, `complete?=false` | Evaluate task requirements through the engine using project/default policy; with `complete: true`, marks completed only when every requirement is satisfied; returns `{tool, task_id, complete_requested, completed, status, policy_source, evaluation}` |

Tool constraints: no shell/exec tool, no arbitrary file write, no unrestricted
network tool. Workflow tools reject unknown argument fields. Requirements sent to
MCP may contain **only** `claim_type` and `parameters`; evidence/status/verdict
fields are rejected. `verify_*` tools return observations with `recorded: false`
and validator IDs (`val_...`) that are **not** valid `evidence_ref`s; the engine
re-runs validators itself for filesystem/git claims. Use `probe_http` (which
does record evidence) or an external trusted collector for stored evidence.

## 2. Inputs

### 2.1 Recording evidence without Claude Code

Only stored evidence referenced by `evidence_ref` (plus fresh in-process
validators) can satisfy requirements. External harnesses act as trusted collectors
by calling `EvidenceStore.append()` directly (same `state_dir` and `project_root`
as the engine):

```python
record = store.append(
    type="test_run",                       # process|test_run|filesystem|git|http|deployment|publication
    details={                              # <= 40 keys, JSON-serializable, typed metadata only
        "command": "pytest -q",
        "command_kind": "test",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "report_complete": True,
        "collected": 5, "passed": 5, "failed": 0, "skipped": 0, "incomplete": 0,
    },
    provenance="observed_tool_result",     # trusted: observed_tool_result | independent_validator
    origin="custom-agent-harness",         # <= 120 chars
    session_id="run-42",                   # optional, 1-200 chars
    observed_at=None,                      # RFC 3339 with timezone; default now UTC
    expires_at=None,
)
evidence_id = record["evidence_id"]        # "ev_" + 24 hex
```

- Honest provenance matters: `agent_reported` and `conversation_summary` records
  and evidence types `agent_assertion` / `context_summary` are always ignored by
  the engine. Do not record agent statements as `observed_tool_result`.
- `process`/`test_run` details keys read by the engine: `command`,
  `completion` (`completed`/`timed_out`/`killed`/`interrupted`/`failed`/`started`/
  `error`), `exit_code` (int or null), `background` (bool); `test_run` additionally
  needs `report_complete: true` and integer `collected`, `passed`, `failed`,
  `skipped`, `incomplete` with `passed+failed+skipped+incomplete == collected`,
  `collected > 0`, `passed > 0`, `skipped == 0` for `tests_passed` to be VERIFIED.
  Push process records use `command_kind: "git_push"` and optional `git_remote`/
  `git_branch`; deploy records use `command_kind: "deploy"` and optional
  `environment`.
- `http` records are normally created by `probe.py` (CLI/MCP/Python); key details
  are `url`, `completion`, `request_completed`, `status_code`, `response_complete`,
  `response_bytes`, `body_sha256`, `error`.
- `deployment` details: `status`, `environment`, optional `completion`/`exit_code`.
- `publication` details: `registry`, `release`, `status` (`published`/`released`/
  `live` positive; `draft`/`failed`/`not_found`/`unpublished`/`deleted`/`pending`
  negative).
- Storage limits: `details` ≤ 40 keys, `notes` ≤ 1000 chars, `origin` truncated to
  120; raw stdout/stderr/response bodies are never stored by the built-in
  collectors. Credential-shaped values in task requirements are rejected rather
  than stored.

### 2.2 Claim submission (`schema_version: "1.0"`)

Strict object (`additionalProperties: false`), max 256 KiB via CLI/MCP; submit via
CLI `claim`, Python `engine.claim_evidence()`, or MCP `claim_evidence`.

| Field | Required | Notes |
|---|---|---|
| `schema_version` | yes | Must be `"1.0"` |
| `claim_type` | yes | One of the 10 types in §9 |
| `subject` | yes | 1–300 chars |
| `requested_assertion` | yes | 1–500 chars; the claim being evaluated |
| `parameters` | yes | Type-specific strict object (§9) |
| `evidence` | yes | Array ≤ 50; may be empty. Items are `{"evidence_ref": "ev_<hex>"}` or inline objects (inline always ignored) |
| `description` | no | ≤ 2000 chars; informational only |
| `scope` | no | `{root?, target?, session_id?, environment?}`; `root` must resolve inside project root; `target` is path fallback for `file_exists` and http(s) URL fallback for `deployment_healthy`; `session_id` restricts evidence to that session |
| `max_evidence_age_seconds` | no | Integer 1–604800; defaults per claim type |

Forbidden: `status`, `verdict`, `claim_id`, `supported`, `allowed_to_claim`, and
any other unknown field → validation error (CLI exit 2, MCP tool error). Submit
fresh evidence first; stale/unreferenced/other-session/untrusted evidence cannot
verify a claim.

## 3. Outputs and identity

### 3.1 Assessment (CLI `claim`/`inspect`, MCP `claim_evidence`/`get_claim`, Python return)

| Field | Meaning |
|---|---|
| `schema_version`, `engine_version` | `"1.0"`, `"0.3.0"` |
| `claim_id` | Engine-generated `claim_` + 24 hex (pattern `^claim_[0-9a-f]{16,32}$`) |
| `claim_type`, `subject`, `requested_assertion` | Echo of submission |
| `status` | One of the five statuses (§4) |
| `supported`, `allowed_to_claim` | `true` iff `status == "VERIFIED"` |
| `reason` | Human-readable explanation referencing evidence IDs (not a stable API) |
| `requirements` | Map requirement name → `satisfied`/`missing`/`incomplete`/`stale`/`contradicted` |
| `missing_evidence` | Requirement names that are `missing`, `incomplete`, or `stale` |
| `stale_evidence`, `contradicted_by`, `unresolved_evidence` | Evidence IDs that were stale, contradicted the claim, or could not be resolved (unknown/untrusted due to store failure) |
| `ignored_evidence` | `[{kind, evidence_id, reason}]` for untrusted/inline/future-dated/out-of-scope entries |
| `evidence_considered` | Fresh evidence used (≤ 100, newest first): `{evidence_id, type, provenance, observed_at, source: "store"|"validator"}` |
| `evaluated_at`, `validated_until` | RFC 3339 UTC timestamps (`validated_until` optional/informational freshness horizon) |

### 3.2 Identity and scoping rules

| Identifier | Shape and derivation |
|---|---|
| `evidence_id` | Store generates `ev_` + 24 lowercase hex (`secrets.token_hex(12)`); schemas accept `ev_[0-9a-f]{16,64}` |
| Validator observation ID | `val_` + 24 hex; **ephemeral**, not persisted, never valid as `evidence_ref` |
| `claim_id` | Engine generates `claim_` + 24 hex; schemas accept `claim_[0-9a-f]{16,32}` |
| `task_id` | `^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$`; stored at `<state_dir>/projects/<project_id>/tasks/<task_id>.json` |
| `requirement_id` | `req_` + first 16 hex of SHA-256 of canonical `{"claim_type": ..., "params": ...}`; explicit valid IDs allowed in Python `TaskStore` (pattern `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`), not via MCP |
| `project_id` | `sha256(realpath(project_root))[:16]`; isolates project namespaces |
| `session_id` | 1–200 chars; when `scope.session_id` is set, evidence from another/no session is ignored (`scope_mismatch`) |
| `policy_fingerprint` | 64 lowercase hex SHA-256 of canonical JSON of parsed policy |

All surfaces must agree on project root (real path) and state directory to share
evidence, assessments, and tasks.

### 3.3 Task records and evaluations

Task record fields: `schema_version: "1.0"`, `task_id`, `status: "open"|"completed"`,
`policy_fingerprint`, `requirements: [{requirement_id, claim_type, params,
max_evidence_age_seconds, description}]`, `evidence_refs: [{evidence_ref,
requirement_id}]`, `created_at`, `updated_at`, `completed_at`.

Task evaluation result: `task_id`, `status: "complete"|"incomplete"|"policy_mismatch"`,
`policy_fingerprint`, `requirements: [{requirement_id, claim_type, params, status,
assessment_status, claim_id, reason}]`, `total`, `satisfied`, `missing`,
`evaluated_at` (+ `completed_at` after successful completion). Each requirement is
evaluated by submitting a normal claim to the engine, so signed assessments and
`claim_id`s are persisted; requirement-level `invalid` means the requirement could
not be evaluated (e.g. invalid parameters), `policy_mismatch` means the supplied
policy fingerprint differs from the one recorded at task start.

## 4. The five statuses

| Status | Assigned when | Caller action |
|---|---|---|
| `CONTRADICTED` | Any requirement contradicted by fresh trusted evidence, or conflicting negative in the newest same-timestamp group | Do not claim; correct/fix or report the failure honestly |
| `VERIFIED` | Every requirement satisfied by fresh trusted evidence | Completion claim allowed (`allowed_to_claim: true`) |
| `PARTIAL` | At least one requirement satisfied/incomplete, none contradicted | Do not claim completion; report only what was established and obtain missing evidence |
| `STALE` | Only stale/expired relevant evidence exists | Re-observe/re-record fresh evidence |
| `UNVERIFIED` | No trusted relevant evidence, unresolved/integrity-failed refs, out of scope | Obtain trusted evidence or do not claim |

Precedence: `CONTRADICTED` > `VERIFIED` > `PARTIAL` > `STALE` > `UNVERIFIED`.
"Latest observation wins" applies within a relevance group (same command/path/URL/
remote/branch/environment): only the newest `observed_at` group is evaluated;
older items are superseded; same-newest-timestamp negatives contradict.

Task requirement mapping: `VERIFIED→satisfied`, `PARTIAL→incomplete`,
`UNVERIFIED→missing`, `STALE→stale`, `CONTRADICTED→contradicted`; plus task-only
`invalid` and `policy_mismatch`. Task evaluation is `complete` only when
`total > 0` and all requirements are `satisfied`; an empty task is `incomplete`.

## 5. Task and policy lifecycle

- `verification-gate.toml` (strict TOML, `schema_version = "1.0"`, `[project] name`,
  optional `[verification] mode = "advisory"|"strict"`, `[requirements]`,
  `[task_requirements]`) is not evidence. Unknown keys are rejected. Policy
  fingerprint covers the whole parsed policy; editing any semantic value changes
  it.
- If a project `verification-gate.toml` exists, CLI/MCP/Python tasks load it so all
  surfaces compute the same fingerprint. Without a project policy file, CLI and MCP
  use the same shared `policy.default_policy()` (`project.name = "verification-gate"`),
  so cross-surface evaluation with the default policy agrees. Python callers using
  `TaskStore.evaluate_task(..., policy=None)` skip fingerprint comparison and must pass a
  policy to enforce it. **Explicit requirements override policy requirements:** if a task is
  begun with explicit `requirements`, those define the task even when a policy file exists
  (the fingerprint is still recorded); policy `required_claims` materialize only when
  requirements are omitted. MCP `begin_task` now materializes policy task/requirements on
  omission, matching CLI. Editing the project
  policy after task creation is detected as `policy_mismatch` by CLI `task evaluate`
  (it loads the project file automatically) and by MCP `evaluate_task`.
- Requirement input: `{"claim_type": ..., "parameters": {...}}` is portable across
  all surfaces (MCP accepts exactly `claim_type` and `parameters`; Python/CLI
  `TaskStore` also accepts `params`, `requirement_id`, `max_evidence_age_seconds`,
  `description`, or a `RequirementSet`/mapping with `required_claims`,
  `required_test_commands`, `max_evidence_age_seconds`). Stored records use `params`.
  Requirements cannot carry evidence/status/verdict fields; credential-shaped
  values are refused; max 100 per MCP call.
- Evidence refs: an `ev_...` id that exists in the project store can be attached
  task-wide (`requirement_id=None`) or to one requirement. Requirement-scoped refs
  take precedence over task-wide refs for that requirement; task-wide refs apply
  to requirements without scoped refs. Requirements can be evaluated without refs
  when built-in validators apply (filesystem/git). Only open tasks accept
  requirements/evidence. Identical requirements are idempotent; a conflicting
  duplicate `requirement_id` is an error.
- Completion: `complete_task` re-evaluates and marks the task `completed` only if
  every requirement is `satisfied` and the optional policy matches; otherwise
  `TaskNotCompleteError` carries `.evaluation` (CLI emits it and exits 1). Task
  evaluation does not mutate evidence; completed tasks reject new requirements/refs.

Surface summary:

| Operation | CLI (verified `--help` + tests) | Python `TaskStore` | MCP |
|---|---|---|---|
| Create task | `task begin TASK_ID [--requirements-json JSON \| --requirements-file PATH] [--policy PATH]` | `begin_task(task_id, requirements, policy_fingerprint)` | `begin_task(task_id, requirements?)` |
| Add requirements | `task begin` requirements flags or policy file; `task add-evidence` adds evidence refs | `register_requirements(task_id, requirements)` | `register_requirements(task_id, requirements)` |
| Attach evidence | `task add-evidence TASK_ID EVIDENCE_REF [--requirement-id ID]` | `add_evidence_ref(task_id, evidence_ref, requirement_id=None)` | `add_task_evidence(task_id, evidence_ref, requirement_id?)` |
| Evaluate | `task evaluate TASK_ID [--policy PATH]`; `task report TASK_ID [--format text\|json] [--policy PATH]` | `evaluate_task(task_id, engine, policy=None)` | `evaluate_task(task_id, complete?)` |
| Complete | `task complete TASK_ID [--policy PATH]` | `complete_task(task_id, engine, policy=None)` | `evaluate_task(task_id, complete=true)` |
| Inspect | `task list`; `task status TASK_ID` | `get_task`, `list_tasks`, `summary` | `get_task(task_id)`, `get_verification_report()` |

Task JSON files are unsigned local workspace state with atomic writes and a
per-task lock; they are not part of the signed evidence/assessment logs.

## 6. Errors and exit codes

### 6.1 CLI

| Code | Meaning |
|---|---|
| `0` | Success: valid JSON, claim `VERIFIED`, assessment found, evaluation `complete`, health `ACTIVE`/`DISABLED` |
| `1` | Valid but negative: claim `PARTIAL`/`UNVERIFIED`/`CONTRADICTED`/`STALE`; not found (`inspect`, `task status/report`); schema `--check` stale/missing; evaluation `incomplete`/`policy_mismatch`; task `complete` refused; `health` `DEGRADED`/`MISCONFIGURED`; `evidence --verify` integrity errors |
| `2` | Invalid input/usage: argparse errors, invalid schema/claim/parameters, malformed JSON/UTF-8, payload > 256 KiB, bad task/claim/evidence id, missing policy/invalid policy, missing `mcp` extra on `mcp`, `VERIFICATION_GATE_ROOT` invalid; `task add-evidence` unknown evidence; `task evaluate/complete` `TaskError` (including missing task) |
| `3` | Internal/store error (unexpected exception, store key/integrity failure during operation, I/O on schema export); traceback only with `VERIFICATION_GATE_DEBUG=1` |
| `130` | Interrupted (KeyboardInterrupt) |

Per-command notes:

- `validate`: emits `{"valid": true|false, "schema": ..., "errors": [...]?}` on
  stdout (unless `--quiet`); invalid input exits 2.
- `claim`: non-VERIFIED still exits 1 and prints the full assessment JSON on
  stdout; invalid submissions print a diagnostic to stderr and no assessment.
- `probe http`: exits 0 whenever an observation was recorded, including DNS/
  timeout/private-target failures (`completion: "failed"`/`"timed_out"` in the
  record); invalid URL/timeout/options exit 2.
- `evidence --verify`: exits 0 with `{"ok": true, ...}`, 1 with `{"ok": false,
  "errors": [...]}`; cannot combine with non-default `--limit` or `--session-id`.
- `policy check`: valid policy exits 0 with `{ok, fingerprint, project, mode,
  requirements}`; invalid/unreadable policy exits 2. `policy init` exits 2 rather
  than overwriting an existing file without `--force`.
- `task`: `status`/`report` not-found exit 1; `add-evidence` missing evidence exits
  2; `complete` refused exits 1 with evaluation JSON on stdout; `report` exits 0
  only when evaluation is `complete`. Exact per-subcommand edge cases/flags are
  covered by `tests/standalone/` and `--help`.
- `health`: `ACTIVE`/`DISABLED` exit 0, `DEGRADED`/`MISCONFIGURED` exit 1. It does
  not require the optional `mcp` extra; `mcp.importable` reports whether the MCP SDK
  can be imported.
- `hook claude-code`: Layer C; fail-open (adapter returns 0 with diagnostic on
  malformed input). Not used by standalone integrations.

### 6.2 Python API exceptions

| Exception | Raised by / meaning |
|---|---|
| `SchemaValidationError` (`.errors: list[str]`) | Claim/evidence/assessment fails JSON Schema; CLI exit 2 / MCP tool error |
| `PayloadTooLarge` | Schema helper bounded JSON parsing exceeds byte cap |
| `ClaimInputError` | Well-formed claim whose parameters fail semantic/scope validation (path escape, invalid URL, validator input rejection) |
| `ValidatorError` | Direct validator calls with invalid path/repo/commit/remote/ref |
| `PolicyError` | Invalid/unreadable policy or invalid requirement parameters |
| `TaskError` and subclasses `TaskExistsError`, `TaskNotFoundError`, `TaskNotCompleteError` (`.evaluation`) | Invalid task state/requirements/ids/storage; completion refused |
| `EvidenceStoreError` | Signing key missing/malformed, log integrity failure, refusing append |
| `ProbeInputError` / `ReleaseInputError` | Invalid probe/release input; network failures are recorded in the probe result, not raised |

`EvidenceStore.load()` does not raise on corrupt logs; inspect `LoadResult.errors`
or `integrity_errors()`. If integrity errors exist, the engine does not trust
stored evidence for that evaluation and `append` refuses to extend the log.
Treat exception/error **text as human-readable, not a stable API**; branch on
exit codes, exception classes, and assessment/status fields.

### 6.3 MCP errors

Tool failures raise `ToolError` → MCP result has `isError: true` and text content.
Examples: invalid/forged submission (`invalid claim submission: ...`), claim/task
not found, unknown argument field, evidence not found, invalid policy, task already
exists. Internal errors return a generic `internal verification error` and log
details to stderr only. Startup failures: invalid `VERIFICATION_GATE_ROOT` → exit
2; cannot initialize server → exit 3; missing `mcp` extra at CLI entry → exit 2.

## 7. Version compatibility (schema `1.0`)

| Item | Value in `0.3.0` |
|---|---|
| Package / engine | `0.3.0` (`verification-gate version`, `ENGINE_VERSION`) |
| `claim-submission`, `evidence-record`, `claim-assessment` | `schema_version: "1.0"` (const) |
| `claim-assessment` producer | `engine_version: "0.3.0"` (const in schema) |
| Policy / task record | `schema_version: "1.0"` (strictly checked) |
| MCP server identity | `verification-gate` version `0.3.0` |

- Submissions must send `schema_version: "1.0"`; any other value or unknown field
  is rejected. Consumers should check `schema_version` first and reject unknown
  versions rather than guessing. `engine_version` identifies the producing engine;
  assessments are validated with `engine_version == "0.3.0"` in this release.
- Canonical schemas: `verification-gate schema <name>` or `schema --output DIR`;
  verify a checkout/export with `schema --check DIR` (exit 1 if missing/stale).
  Pre-validate submissions/records with `verification-gate validate --schema
  claim-submission` (structure only, no evaluation).
- Policy loader requires `schema_version = "1.0"`; task store rejects task records
  with an unsupported `schema_version`. No migration tooling is included.
- MCP tool lists may grow additively (the two task tools above); clients should
  discover tools via `tools/list` and treat missing tools as unsupported.
- Pin the package version and persist `claim_id`/`evidence_id` plus raw assessment
  JSON for audit; do not rely on `reason` text or CLI flag details being stable
  across minor releases.

## 8. Concrete example: external non-Claude agent

Scenario: a custom Python coding-agent harness (no Claude Code) works in
`/srv/app` with state in `/var/lib/vg`. Task `fix-login` must verify
`tests_passed` (`pytest -q`) and `file_exists` (`src/login.py`).

Create `/srv/app/verification-gate.toml` so CLI, MCP, and Python share one policy
fingerprint:

```toml
schema_version = "1.0"

[project]
name = "app"
```

### 8.1 Python API (harness process)

```python
from pathlib import Path
from verification_gate import EvidenceStore, VerificationEngine
from verification_gate.policy import load_policy, policy_fingerprint
from verification_gate.tasks import TaskNotCompleteError, TaskStore

root, state = Path("/srv/app"), Path("/var/lib/vg")
policy = load_policy(root / "verification-gate.toml")
fingerprint = policy_fingerprint(policy)

store = EvidenceStore(state_dir=state, project_root=root)
engine = VerificationEngine(store, root=root)
tasks = TaskStore(state_dir=state, project_root=root)

# 1. Register what must be proven (requirements are not evidence).
task = tasks.begin_task("fix-login", [
    {"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}},
    {"claim_type": "file_exists", "parameters": {"path": "src/login.py"}},
], fingerprint)

tests_req = next(r["requirement_id"] for r in task["requirements"]
                 if r["claim_type"] == "tests_passed")

# 2. Harness (trusted collector) runs pytest and records the observed result.
record = store.append(
    type="test_run",
    details={
        "command": "pytest -q", "command_kind": "test",
        "completion": "completed", "exit_code": 0, "background": False,
        "report_complete": True,
        "collected": 5, "passed": 5, "failed": 0, "skipped": 0, "incomplete": 0,
    },
    provenance="observed_tool_result",
    origin="custom-agent-harness",
    session_id="run-42",
)
evidence_id = record["evidence_id"]

# 3. Attach recorded evidence to the tests requirement.
tasks.add_evidence_ref("fix-login", evidence_id, tests_req)

# 4. Submit the claim; the engine computes the status.
assessment = engine.claim_evidence({
    "schema_version": "1.0",
    "claim_type": "tests_passed",
    "subject": "fix-login tests",
    "requested_assertion": "all tests pass with pytest -q",
    "parameters": {"command": "pytest -q"},
    "scope": {"session_id": "run-42"},
    "evidence": [{"evidence_ref": evidence_id}],
})
assert assessment["status"] == "VERIFIED"
assert assessment["allowed_to_claim"] is True

# 5. Evaluate and complete the task (re-evaluates at completion time).
evaluation = tasks.evaluate_task("fix-login", engine, policy=policy)
assert evaluation["status"] == "complete"  # file_exists passes via validator
try:
    completed = tasks.complete_task("fix-login", engine, policy=policy)
except TaskNotCompleteError as exc:
    evaluation = exc.evaluation  # do not claim completion
```

Abridged assessment returned in step 4:

```json
{
  "schema_version": "1.0",
  "engine_version": "0.3.0",
  "claim_id": "claim_<24 hex>",
  "claim_type": "tests_passed",
  "subject": "fix-login tests",
  "requested_assertion": "all tests pass with pytest -q",
  "status": "VERIFIED",
  "supported": true,
  "allowed_to_claim": true,
  "reason": "Test run ev_<24 hex> completed with exit code 0: 5 passed, 0 failed, 0 skipped, 5 collected.",
  "requirements": {
    "test_run_completed": "satisfied",
    "zero_exit_code": "satisfied",
    "all_tests_passed_with_complete_counts": "satisfied"
  },
  "missing_evidence": [],
  "stale_evidence": [],
  "contradicted_by": [],
  "unresolved_evidence": [],
  "ignored_evidence": [],
  "evidence_considered": [
    {
      "evidence_id": "ev_<24 hex>",
      "type": "test_run",
      "provenance": "observed_tool_result",
      "observed_at": "2026-12-19T07:19:40.716Z",
      "source": "store"
    }
  ],
  "evaluated_at": "2026-12-19T07:19:40.722Z",
  "validated_until": "2026-12-19T08:19:40.722Z"
}
```

If no fresh `test_run` evidence was referenced, the same claim returns
`"status": "UNVERIFIED"`, `allowed_to_claim: false`, and exit 1 via CLI. If the
recorded run shows `exit_code: 1` or `failed > 0`, the status is `CONTRADICTED`;
agent assertions or inline evidence cannot flip it. A stale run (`observed_at`
older than the freshness window / `max_evidence_age_seconds`) yields `STALE`.

### 8.2 CLI equivalents

```bash
export VERIFICATION_GATE_STATE_DIR=/var/lib/vg
cd /srv/app

# 1. Create task (flags verified with `verification-gate task begin --help`)
verification-gate task begin fix-login \
  --requirements-json '[{"claim_type":"tests_passed","parameters":{"command":"pytest -q"}},
                        {"claim_type":"file_exists","parameters":{"path":"src/login.py"}}]'

# 2. Harness records test_run evidence via Python API (above) -> EV_ID

# 3. Link evidence (add --requirement-id req_... to scope it)
verification-gate task add-evidence fix-login "$EV_ID"

# 4. Evaluate (exit 0 = complete, 1 = incomplete/policy_mismatch, 2 = invalid)
verification-gate task report fix-login --format json
verification-gate task evaluate fix-login

# 5. Submit a standalone claim (reads stdin; exit 0 = VERIFIED, 1 = other status)
verification-gate claim <<'JSON'
{"schema_version":"1.0","claim_type":"tests_passed","subject":"fix-login tests",
 "requested_assertion":"all tests pass with pytest -q",
 "parameters":{"command":"pytest -q"},"scope":{"session_id":"run-42"},
 "evidence":[{"evidence_ref":"ev_<24 hex>"}]}
JSON

# 6. Complete only if all requirements are satisfied
verification-gate task complete fix-login
```

For HTTP claims in a CLI-only workflow, run `verification-gate probe http URL
--root /srv/app --session-id run-42`, take `evidence_id` from the returned JSON
record, then attach it to the task/claim. For local development targets, set
`VERIFICATION_GATE_ALLOW_PRIVATE=1`; private/loopback targets are blocked by
default and are recorded as failed observations.

### 8.3 MCP sequence

Launch `verification-gate mcp` from `/srv/app` (or set `VERIFICATION_GATE_ROOT`)
with `VERIFICATION_GATE_STATE_DIR=/var/lib/vg`. Tool-call arguments:

```jsonc
// 1. Current tool: create the task (requirements use "parameters" on MCP)
{"name": "begin_task", "arguments": {
  "task_id": "fix-login",
  "requirements": [
    {"claim_type": "tests_passed", "parameters": {"command": "pytest -q"}},
    {"claim_type": "file_exists", "parameters": {"path": "src/login.py"}}
  ]}}

// 2. Evidence recording: MCP itself cannot run pytest or append a process record.
//    The external harness records the test_run via Python EvidenceStore.append()
//    in the same state dir/project (as in 8.1), or uses probe_http for HTTP:
{"name": "probe_http", "arguments": {"url": "https://app.example.com/health", "session_id": "run-42"}}

// 3. Standalone task tools
{"name": "add_task_evidence", "arguments": {"task_id": "fix-login", "evidence_ref": "ev_<24 hex>"}}
{"name": "evaluate_task", "arguments": {"task_id": "fix-login"}}
{"name": "evaluate_task", "arguments": {"task_id": "fix-login", "complete": true}}

// 4. Current tools: submit/read claims and reports
{"name": "claim_evidence", "arguments": {"submission": {
  "schema_version": "1.0", "claim_type": "tests_passed",
  "subject": "fix-login tests", "requested_assertion": "all tests pass with pytest -q",
  "parameters": {"command": "pytest -q"}, "scope": {"session_id": "run-42"},
  "evidence": [{"evidence_ref": "ev_<24 hex>"}]}}}
{"name": "get_claim", "arguments": {"claim_id": "claim_<24 hex>"}}
{"name": "get_verification_report", "arguments": {}}
```

`evaluate_task` returns `status: "complete" | "incomplete" | "policy_mismatch"`
and `completed: true` only when `complete: true` was requested and every
requirement is satisfied. MCP failures set `isError: true` rather than returning
an assessment; do not report completion on any non-`VERIFIED` assessment or
non-`complete` task evaluation.

## 9. Claim-type quick reference

| `claim_type` | Required/permitted `parameters` | Evidence source |
|---|---|---|
| `command_succeeded` | `command?` | Trusted `process`/`test_run` evidence |
| `tests_passed` | `command?`, `framework?` | Trusted `test_run` with complete consistent counts |
| `file_exists` | `path?` (else `scope.target`) | Engine filesystem validator (re-run) + recorded `filesystem` |
| `file_hash_matches` | `path`, `sha256` (64 hex) | Engine filesystem validator with hashing |
| `git_commit_exists` | `commit` (7–64 hex), `repo?` | Engine git validator |
| `git_changes_committed` | `commit?`, `repo?` | Engine git validator (clean worktree, commit on branch) |
| `git_changes_pushed` | `remote?` (default `origin`), `branch?`, `repo?` | Push observation (`command_kind: git_push` or `operation: push`) + `push_state` (or live `remote_state` if enabled) |
| `http_endpoint_ok` | `url` | Recorded `http` evidence (probe), fresh |
| `deployment_healthy` | `url?` (else `scope.target` http(s)), `deploy_command?`, `environment?` | Deployment/process deploy leg + `http` health leg |
| `release_published` | `registry?`, `release?` | Recorded `publication` and/or built-in GitHub/PyPI/npm read-only probe (when registry+release given; disable with `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`) |

Full requirement semantics and evidence detail formats live in
`docs/EVIDENCE_CONTRACT.md`; architecture and trust boundaries live in
`docs/standalone/ARCHITECTURE.md`, `docs/THREAT_MODEL.md`, and
`docs/LIMITATIONS.md`.

## 10. Verification scope of this document

Source facts were verified against `src/verification_gate/cli.py`,
`mcp/server.py`, `engine.py`, `evidence.py`, `tasks.py`, `policy.py`, `schema.py`,
`probe.py`, `validators/`, `models.py`, and the existing unit/integration tests.
Python API and CLI workflows were run in temporary project/state directories;
schema export was checked with `verification-gate schema --check schemas` (exit
0). No authenticated Claude Code session, Claude Code install, live external
network call, or model call was used, and none is required by this contract.
