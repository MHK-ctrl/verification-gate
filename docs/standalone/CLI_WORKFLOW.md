# Standalone CLI Workflow

Everything below runs in a terminal with Python + verification-gate. No Claude Code,
Anthropic account, model API, Docker, database, or background service is involved.
Use an isolated state directory for examples (`--state-dir`) or the default
`~/.local/state/verification-gate` (or `VERIFICATION_GATE_STATE_DIR`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"     # or install the built wheel
export PATH="$PWD/.venv/bin:$PATH"
```

## A. Installation, health, configuration

```bash
verification-gate version
# verification-gate 0.3.0 (engine 0.3.0, schema 1.0)

verification-gate health --root . --state-dir .vg-state
# JSON: engine_version, schema_version, enforcement (ACTIVE/DISABLED/MISCONFIGURED/DEGRADED),
#       store.records, store.integrity_errors, lock_backend, plugin info, mcp importable

verification-gate policy init --path verification-gate.toml
verification-gate policy check --path verification-gate.toml
# JSON: ok, fingerprint (SHA-256), project, mode, requirements
```

`policy init` refuses to overwrite an existing file unless `--force` is given. Invalid policy
TOML/unknown keys exit `2` with an error on stderr. `policy check` also reports
`materialized_task_fields` and `not_materialized_in_0_3`.

## B. Register a task

Supply requirements as a JSON array (or use `--requirements-file`) or omit them to let the
project/`--policy` file supply `[task_requirements]`/`[requirements]` (only
`required_claims`/`required_test_commands` + `max_evidence_age_seconds` materialize;
`required_branch`, `remote`, `protected_paths`, `environments`, `health_urls`,
`release_registries` are validated metadata not enforced by task evaluation in 0.3—
`policy check` lists them under `not_materialized_in_0_3`). Explicit requirements replace
policy-derived ones while the fingerprint is still recorded: do not let untrusted callers
supply weaker explicit requirements when a policy is mandatory.

```bash
cat > reqs.json <<'EOF'
[
  {"claim_type": "file_hash_matches",
   "parameters": {"path": "hello.txt", "sha256": "<sha256-of-hello.txt>"}}
]
EOF

verification-gate task begin file-task \
  --requirements-file reqs.json \
  --root /path/to/project --state-dir /path/to/project/.vg-state
```

Output (JSON) includes:
`task` (task_id, status `open`, policy_fingerprint, requirements with deterministic
`req_<16 hex>` ids, `evidence_refs: []`, created_at/updated_at), `policy_source` (`"default"` or the resolved policy file path; response metadata only—the
task stores the fingerprint, not the source), `policy_fingerprint`, `requirement_count`.

Task requirements declare **what must be verified** (`claim_type` + `parameters`).
Evidence/status fields in requirements are rejected. Task ids are validated.
A project `verification-gate.toml` is used automatically when present; `--policy PATH`
overrides it. The policy fingerprint is stored so later evaluation can detect a change.

## C. Record / attach evidence

### HTTP evidence (recorded by the CLI probe)

```bash
verification-gate probe http https://example.com/health \
  --root /path/to/project --state-dir /path/to/project/.vg-state
```

Prints the recorded evidence record (including `evidence_id`: `ev_...`). Private/loopback
targets are refused unless `VERIFICATION_GATE_ALLOW_PRIVATE=1`; redirects are not followed;
bodies are never stored.

### Other evidence through the supported Python interface

```python
from verification_gate import EvidenceStore
store = EvidenceStore(state_dir=".vg-state", project_root=".")
rec = store.append(
    type="test_run",
    details={
        "command": "pytest -q", "command_kind": "test", "completion": "completed",
        "exit_code": 0, "background": False, "report_complete": True,
        "collected": 3, "passed": 3, "failed": 0, "skipped": 0, "incomplete": 0,
    },
    origin="my-ci",
)
print(rec["evidence_id"])
```

(Claude Code hooks/MCP probe also write through the same store; Claude Code is optional.)

Attach a recorded evidence id to the task:

```bash
verification-gate task add-evidence file-task ev_... \
  --root /path/to/project --state-dir /path/to/project/.vg-state
# optional: --requirement-id req_...
```

The evidence id must already exist in the project's signed store; unknown ids exit `2`.
Attaching evidence never changes evidence content and cannot set a status. Evidence is
project-scoped: any existing id can be linked to any open task by explicit ref; isolation
comes from distinct command/registry parameters, not task ownership of evidence.

## D. Evaluate, complete, and report

```bash
verification-gate task evaluate file-task --root ... --state-dir ...
# exit 0 if complete, 1 if incomplete/policy_mismatch; JSON with per-requirement status,
# assessment_status (VERIFIED/PARTIAL/UNVERIFIED/CONTRADICTED/STALE), claim_id, reason,
# satisfied/total, missing ids, policy_fingerprint, evaluated_at.

verification-gate task complete file-task --root ... --state-dir ...
# exit 0 only when every requirement is satisfied; otherwise prints the evaluation JSON
# to stdout, an error to stderr, exits 1, and the task remains open. Calling complete
# again on an already-completed task is rejected (exit 2, "already completed"); it is
# not silently treated as a fresh completion.

verification-gate task report file-task --root ... --state-dir ...
# human-readable text; --format json for machine-readable task+evaluation report
```

Example text report (actual output from a verified file task):

```text
task: t1
task_status: open
evaluation: complete
policy_fingerprint: a18a6d5aa24b5fe4e323646993a017aec00c0c1b7592e299f8c3e26fe94cd190
policy_source: default
created_at: 2026-12-19T07:17:20.067Z
evaluated_at: 2026-12-19T07:17:20.272Z
requirements: 1/1 satisfied
  - [satisfied] req_67f88c8609e8380b (file_hash_matches): File 'hello.txt' exists and its SHA-256 matches the expected value (evidence val_...).
evidence_refs: 0
missing: none
```

(File/git requirements are re-observed by read-only validators at evaluation time, so no
evidence ref is required; recorded evidence is still required for process/test/http/release
claims.)

## E. Inspect evidence and integrity

```bash
verification-gate task list --root ... --state-dir ...      # tasks + summary
verification-gate task status file-task --root ... --state-dir ...
verification-gate evidence --limit 20 --root ... --state-dir ...
verification-gate evidence --verify --root ... --state-dir ...
```

`evidence --verify` checks the signed evidence and assessment chains plus head checkpoints.
Exit `0` with `{"ok": true, ...}`; corruption, suffix truncation with head intact, a missing
head for a non-empty log, tamper, or missing key gives exit `1`, `"ok": false` and concrete
`errors`, and the engine refuses to trust that store / append to it. A same-user attacker
who consistently rewrites/removes both log and head is outside local detection (SEC-01/SEC-04).

## F. Status meanings and exit codes

| Status | Meaning |
|---|---|
| `VERIFIED` | every requirement satisfied by fresh trusted evidence |
| `PARTIAL` | some evidence observed, not all requirements satisfied |
| `UNVERIFIED` | no trusted relevant evidence |
| `CONTRADICTED` | fresh trusted evidence shows the claim false |
| `STALE` | relevant evidence exists but outside freshness/expiry |
| Task `complete` | every requirement's assessment is `VERIFIED` |
| Task `incomplete` | any requirement is not `VERIFIED` (missing entries listed) |
| Task `policy_mismatch` | supplied policy fingerprint differs from the task's recorded one |

CLI exit codes: `0` success/VERIFIED/complete; `1` negative/not found/not complete/integrity
failure; `2` invalid input/usage/policy; `3` internal/store error. JSON goes to stdout;
diagnostics to stderr. `VERIFICATION_GATE_DEBUG=1` adds tracebacks on stderr.
