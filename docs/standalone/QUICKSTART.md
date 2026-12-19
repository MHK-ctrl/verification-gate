# Standalone Quickstart — verification-gate without Claude Code

This is the primary guide. It requires only **Python 3.11+**, a terminal, and a project
directory. No Claude Code, Anthropic login, model API, Docker, database, or cloud service
is used. Claude Code is an optional integration (see `docs/INTEGRATIONS.md`).

## 1. Install

From a checkout:

```bash
git clone https://github.com/MHK-ctrl/verification-gate
cd verification-gate
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"     # the MCP extra is included in dev
verification-gate version
# verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
```

From a built wheel/sdist (no PyPI publish yet): `pip install dist/verification_gate-0.3.0-py3-none-any.whl`.
Requires Python 3.11+; CI matrix on `main` targets 3.11–3.13 across Linux/macOS/Windows (v0.3 audit branch CI not pushed/run; local runtime tested on Python 3.13 macOS).

## 2. Check health and initialize a policy (optional)

Work in your project directory; use an optional isolated state directory (`--state-dir`)
during evaluation.

```bash
verification-gate health --root .
# JSON: enforcement ACTIVE, store integrity errors [], lock_backend, plugin/mcp info

verification-gate policy init --path verification-gate.toml
verification-gate policy check --path verification-gate.toml
# JSON: ok true, fingerprint <sha256>, requirements summary
```

Edit `verification-gate.toml` to declare `[requirements]` and/or `[task_requirements]`
(`required_claims` with `claim_type` + `params`). Unknown keys are rejected. Only
`required_claims`/`required_test_commands` (+ `max_evidence_age_seconds`) become task
requirements in v0.3; other fields are validated metadata not yet enforced (`policy check`
reports `not_materialized_in_0_3`). Explicit requirements passed to `task begin` replace
policy-derived ones, so guard custom task creation when a policy must be mandatory.

## 3. Register a task with explicit requirements

Requirements declare what must be verified; they are not evidence.

```bash
sha=$(sha256sum hello.txt | awk '{print $1}')   # macOS: shasum -a 256 hello.txt
cat > reqs.json <<EOF
[
  {"claim_type": "file_hash_matches", "parameters": {"path": "hello.txt", "sha256": "$sha"}}
]
EOF

verification-gate task begin hello-task --requirements-file reqs.json --root .
```

You can also pass requirements via `--requirements-json '[...]'` or let `--policy PATH`
supply the policy's task/requirements. Output includes deterministic requirement ids
(`req_...`) and the policy fingerprint.

## 4. Produce and attach evidence

- File and git requirements are re-observed by built-in read-only validators when evaluated;
  no manual evidence is required for them.
- HTTP evidence: `verification-gate probe http http://127.0.0.1:8000/ok ...` (private targets
  require `VERIFICATION_GATE_ALLOW_PRIVATE=1`; bodies are not stored).
- Test/process/custom evidence: append via the supported Python API:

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

Attach the resulting `ev_...` id to the task:

```bash
verification-gate task add-evidence hello-task ev_... --root .
```

An agent (or you) cannot set a status; only the engine computes it. Same-user caveat: any
same-user process/agent with shell access can invoke the CLI or `EvidenceStore.append` and
create trusted-format records; run untrusted agents sandboxed without access to the state
directory, signing key, or CLI (see `docs/standalone/SECURITY_REVIEW.md` SEC-01).

## 5. Evaluate, complete, and understand the result

```bash
verification-gate task evaluate hello-task --root .
# exit 0: complete; exit 1: incomplete. JSON shows per-requirement status,
# assessment_status, reasons, missing ids, policy_fingerprint, evaluated_at.

verification-gate task complete hello-task --root .
# exits 0 only when all requirements are VERIFIED; otherwise prints the evaluation
# and leaves the task open (exit 1).

verification-gate task report hello-task --root .            # human-readable
verification-gate task report hello-task --format json --root .
```

`task report` explains why: each requirement has a status (`satisfied`/`incomplete`/`missing`/
`stale`/`contradicted`/`invalid`) and an `assessment_status` (`VERIFIED`, `PARTIAL`,
`UNVERIFIED`, `CONTRADICTED`, `STALE`), plus the reason from the engine.

## 6. Inspect and verify integrity

```bash
verification-gate task list --root .
verification-gate task status hello-task --root .
verification-gate evidence --limit 20 --root .
verification-gate evidence --verify --root .
# {"ok": true, "records": N, "errors": []} or exit 1 on corruption/tamper/truncation
```

## 7. Talk to it from an external agent or tool

- **Python:** `VerificationEngine.claim_evidence(...)`, `TaskStore`, `EvidenceStore` (same
  engine as the CLI).
- **MCP:** `verification-gate mcp` over stdio, 14 tools including `begin_task`,
  `add_task_evidence`, `evaluate_task`, `get_verification_report`. See
  `docs/standalone/MCP_INDEPENDENT_VALIDATION.md` and `docs/standalone/INTEGRATION_CONTRACT.md`.
- **CLI JSON:** feed claim JSON to `verification-gate claim file.json` (or stdin) and parse
  stdout; exit codes `0` success, `1` negative, `2` input, `3` internal.

## 8. Optional Claude Code plugin

Keep this out of the standalone path. If you use Claude Code, see
`docs/claude-code/QUICKSTART.md` and `docs/INTEGRATIONS.md`. The plugin structure and load
were validated with CLI 2.1.353; authenticated live hook behavior has **not** been tested.
Do not install Claude Code for standalone use.

## What the statuses mean

| Status | Meaning |
|---|---|
| `VERIFIED` | Every requirement satisfied by fresh, trusted evidence |
| `PARTIAL` | Some evidence observed, not all requirements satisfied |
| `UNVERIFIED` | No trusted relevant evidence |
| `CONTRADICTED` | Fresh trusted evidence shows the claim is false |
| `STALE` | Relevant evidence exists but is outside its freshness window |

A status is evidence-backed for the specific submitted requirement, not proof of every
statement about the project. Natural-language claim detection in optional hooks is heuristic;
the deterministic engine on structured claims is authoritative.

## Where to go next

- `docs/standalone/CLI_WORKFLOW.md` — full command reference and outputs
- `docs/standalone/END_TO_END_TEST_REPORT.md` — ten executed scenarios
- `docs/standalone/INTEGRATION_CONTRACT.md` — contract for external agents
- `docs/EVIDENCE_CONTRACT.md` — exact claim/evidence semantics
- `docs/standalone/ARCHITECTURE.md` — core / standalone / optional layers
