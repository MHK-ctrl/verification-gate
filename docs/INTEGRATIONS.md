# Integrations

This document describes how to integrate `verification-gate` (`0.3.0`) with agent
frameworks and tools. The core engine is framework-agnostic and the **CLI, Python API and
MCP server work standalone with no Claude Code dependency** (start with
`docs/standalone/QUICKSTART.md`). Claude Code is an **optional** integration; each adapter
calls the same `VerificationEngine` and `EvidenceStore`.

## 1. Python API (core)

```python
from verification_gate import VerificationEngine, EvidenceStore
from pathlib import Path

store = EvidenceStore(project_root=Path("/path/to/project"))
engine = VerificationEngine(store)

assessment = engine.claim_evidence({
    "schema_version": "1.0",
    "claim_type": "command_succeeded",
    "subject": "build",
    "requested_assertion": "the build completed successfully",
    "parameters": {"command": "python -m pytest"},
    "evidence": [{"evidence_ref": "ev_abc123..."}],
})

print(assessment["status"])          # VERIFIED | PARTIAL | UNVERIFIED | CONTRADICTED | STALE
print(assessment["supported"])       # True iff status == VERIFIED
print(assessment["claim_id"])        # Engine-generated
print(assessment["reason"])          # Human-readable explanation
print(assessment["requirements"])    # Requirement map
```

### 1.1 Recording evidence

Integrators that observe tool execution (e.g. a custom agent loop) record
evidence through the store directly:

```python
record = store.append(
    type="process",
    details={
        "command": "pytest -q",
        "command_kind": "test",
        "completion": "completed",
        "exit_code": 0,
        "background": False,
        "output_complete": True,
        "framework": "pytest",
        "report_complete": True,
        "collected": 42,
        "passed": 42,
        "failed": 0,
        "skipped": 0,
        "incomplete": 0,
    },
    provenance="observed_tool_result",
    origin="my-agent-loop",
    session_id="session-123",
    tool_use_id="tool-456",
)
# record["evidence_id"] can now be referenced in claim_evidence
```

**Rules for collectors:**

- Use `provenance="observed_tool_result"` for directly observed executions.
- Use `provenance="independent_validator"` for independent checks (HTTP probe,
  release probe, git validators).
- Never use `provenance="agent_reported"` or `conversation_summary` for evidence
  intended to verify claims — those are ignored.
- Record typed `details` objects (not raw logs).
- Apply `verification_gate.evidence.redact_secrets` on command text.
- Stay within size caps: `details` ≤ 40 keys, command ≤ 2000 chars.

The task and policy modules are also importable
(`verification_gate.tasks.TaskStore`, `verification_gate.policy.load_policy`), but
they are not wired into the engine's status computation.

## 2. Command-line interface

Install in a virtual environment or via pipx:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"   # or: pip install verification-gate
```

### 2.1 Commands

```bash
# Validate a claim submission JSON without evaluating
verification-gate validate claim.json

# Submit a claim (requires evidence in the store, or a live validator)
verification-gate claim claim.json --root /path/to/project

# Inspect a persisted assessment
verification-gate inspect claim_abc123... --root /path/to/project

# List recent evidence
verification-gate evidence --root /path/to/project --limit 20 --session-id SESSION

# Probe an HTTP endpoint and record evidence
verification-gate probe http https://example.com/health --root /path/to/project --timeout 10

# Run the hook adapter (see §3)
verification-gate hook claude-code --event post-tool-use --mode advisory

# Report enforcement/store health as JSON
verification-gate health --root /path/to/project

# Inspect the bundled Claude Code plugin
verification-gate plugin path
verification-gate plugin show

# Policy and standalone task workflow
verification-gate policy init --path verification-gate.toml
verification-gate policy check --path verification-gate.toml
verification-gate task begin TASK_ID --requirements-file reqs.json --root .
verification-gate task add-evidence TASK_ID ev_... --root .
verification-gate task list --root .
verification-gate task status TASK_ID --root .
verification-gate task evaluate TASK_ID --root . --policy verification-gate.toml
verification-gate task complete TASK_ID --root .
verification-gate task report TASK_ID --root . [--format json]
verification-gate evidence --verify --root .

# Generate or check JSON Schemas
verification-gate schema --output schemas/
verification-gate schema --check schemas/

# Run the MCP stdio server (see §5)
verification-gate mcp

# Run the benchmark suite
verification-gate benchmark

# Version
verification-gate version
```

`claim` and `validate` take a positional file (or `-`/omitted for stdin); there is
no `--input` flag. `probe http` exposes only URL, timeout and session id; the
redirect/retry/expected-check options exist in the Python API.

### 2.2 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success / claim `VERIFIED` / assessment found / health `ACTIVE` or `DISABLED` |
| 1 | Valid but negative (`PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`), not found, stale schema, or health `DEGRADED`/`MISCONFIGURED` |
| 2 | Invalid input / usage / schema validation error |
| 3 | Internal / store error (integrity failure, key missing, I/O) |

Machine-readable JSON goes to stdout; diagnostics go to stderr.

### 2.3 Environment variables

| Variable | Purpose |
|---|---|
| `VERIFICATION_GATE_STATE_DIR` | Override state directory (default `~/.local/state/verification-gate` or `$XDG_STATE_HOME/verification-gate`) |
| `VERIFICATION_GATE_ROOT` | MCP project root (default cwd) |
| `VERIFICATION_GATE_DEBUG=1` | Print tracebacks on stderr for hook/CLI errors |
| `VERIFICATION_GATE_MODE` | Hook enforcement mode (`advisory`/`strict`/`disabled`); CLI `--mode` defaults to this variable, and `health` reports it |
| `VERIFICATION_GATE_ALLOW_PRIVATE=1` | Explicitly allow probe targets on loopback/private/link-local/reserved networks |
| `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1` | Enable the live `git ls-remote` observation for `git_changes_pushed` |
| `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1` | Disable the built-in GitHub/PyPI/npm release probe |
| `VERIFICATION_GATE_BENCHMARKS` | Path to a benchmark runner for the CLI delegation |

### 2.4 Health report

`verification-gate health` checks a local installation without changing state:

```json
{
  "engine_version": "0.3.0",
  "schema_version": "1.0",
  "project_root": "/path/to/project",
  "state_dir": "/home/user/.local/state/verification-gate",
  "project_id": "8c37322293b572aa",
  "mode": "advisory",
  "enforcement": "ACTIVE",
  "store": {"records": 0, "integrity_errors": []},
  "lock_backend": "fcntl",
  "plugin": {"bundled": true, "manifest": true},
  "mcp": {"importable": true}
}
```

`enforcement` is `ACTIVE`, `DEGRADED` (store integrity errors), `DISABLED`
(`VERIFICATION_GATE_MODE=disabled`) or `MISCONFIGURED` (unknown mode). It is a
manual check; hooks do not report health themselves.

## 3. Claude Code plugin (native path)

The repository is a Claude Code plugin root: `.claude-plugin/plugin.json`,
`hooks/hooks.json`, `bin/verification-gate-hook` (plus `.cmd`), `skills/`,
`commands/`, `agents/` and `.mcp.json`.

### 3.1 Prerequisites

The plugin does not bundle a Python environment. Install the package once and make
`verification-gate` resolvable:

```bash
cd /absolute/path/to/verification-gate
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'   # includes the optional mcp extra
.venv/bin/verification-gate version           # verification-gate 0.3.0 (engine 0.3.0, schema 1.0)
export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"
```

The hook script self-resolves `$PLUGIN_ROOT/.venv/bin` or
`$PLUGIN_ROOT/../.venv/bin`; the MCP server uses the bare command
`verification-gate` and therefore needs `PATH`.

### 3.2 Load for one session

```bash
cd /path/to/your/project
claude --plugin-dir /absolute/path/to/verification-gate
# or
/absolute/path/to/verification-gate/examples/plugin/load-plugin.sh
```

This is session-only: it writes no global or project settings. Check `/plugin`,
`/hooks` and `/mcp` inside the session. A marketplace install
(`claude plugin install <name>@<marketplace>`) is a separate distribution path
that was not exercised here.

### 3.3 What the hooks actually do

`hooks/hooks.json` configures **16 events**. `Stop`/`SubagentStop` and `TaskCompleted` can enforce in strict mode:

| Event | Handler behavior | Blocks? |
|---|---|---|
| `PostToolUse` (Bash) | Records `process`/`test_run` evidence; returns `additionalContext` with the evidence id | No |
| `PostToolUseFailure` (Bash) | Records completion/exit status and parsed test counts from error text | No |
| `Stop` | Detects completion claims; advisory warning or strict block (cap 3) | Strict only |
| `SubagentStop` | Same for subagents, separate counters | Strict only |
| `PostToolBatch` | Records an untrusted `context_summary` (`batch_size`, tool names) | No (placeholder) |
| `SessionStart` | Records session context; prints a reminder | No |
| `UserPromptSubmit` | Lists recent session evidence as `systemMessage` | No |
| `TaskCompleted` | Evaluates registered task requirements with the engine; advisory warning or strict block (cap 3); completes only when all requirements are VERIFIED | Strict only |
| `PreCompact` | Builds an evidence ledger and records it; returns `additionalContext` | No |
| `PostCompact` | Records the compact summary; advisory reminder | No |
| `Interrupt` | Records an untrusted interruption marker | No |
| `StopFailure` | Records an untrusted stop-failure marker | No |
| `CwdChanged` | Records old/new cwd | No |
| `DirectoryAdded` | Records the added directory | No |
| `WorktreeCreate` / `WorktreeRemove` | Records path/branch or path | No |

`PostToolUse` cannot block; text already shown to the user cannot be retracted;
enforcement happens only when Claude attempts to stop. Lifecycle records are
`context_summary`/`conversation_summary` and are always ignored by the engine.

### 3.4 Plugin configuration (honest status)

In v0.3 the plugin manifest declares **no** `userConfig`; the previous options could
not be consumed by the hook binary and caused a validation error when `${user_config.*}`
remained in `.mcp.json`. Configuration is environment-based and inherited by hooks and
the MCP server:

- `VERIFICATION_GATE_MODE` (`advisory` default, `strict`, `disabled`), or `--mode` on
  the hook command.
- `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` (1..10, default 3) for Stop/SubagentStop and
  TaskCompleted consecutive-block caps.
- `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` (1..604800) as default freshness when a
  claim does not set `max_evidence_age_seconds`.
- `VERIFICATION_GATE_STATE_DIR` shared by hooks and MCP.

`verification-gate.toml` requirements are authoritative for `policy check` and
`task evaluate --policy`; the TOML `[verification] mode` field is **not** read by hooks.
`claude plugin validate . --strict` passes with Claude Code 2.1.353; live authenticated
hook execution was not tested.

### 3.5 Commands, skill and agent

- `/verification-gate:verify` — build and submit a claim.
- `/verification-gate:verify-status` — show recent claims/evidence.
- `/verification-gate:verify-release` — verify a release (GitHub/PyPI/npm probes
  exist; other registries need a trusted collector).
- `skills/verification-gate/SKILL.md` — usage guidance for the agent.
- `agents/evidence-reviewer.md` — independent review workflow.

These are prompt/command assets, not a second implementation. They rely on the
MCP tools and CLI described below.

## 4. Manual Claude Code hooks (fallback)

Project-local configuration requires no plugin manifest:

```bash
mkdir -p .claude
cp /path/to/verification-gate/examples/claude-code/settings.json .claude/settings.json
# strict: cp examples/claude-code/settings.strict.example.json .claude/settings.json
```

The examples call `verification-gate hook claude-code --mode ...` for
`PostToolUse`, `PostToolUseFailure`, `Stop` and `SubagentStop`, so
`verification-gate` must be on the `PATH` Claude Code uses. Do not enable both the
plugin and these hooks; events would run twice.

Modes:

| Mode | Collection | Stop/SubagentStop |
|---|---|---|
| `advisory` (default) | Record evidence; return evidence id | `systemMessage` warning; never blocks |
| `strict` | Same | `{"decision":"block","reason":...}` up to 3 consecutive blocks, then warning |
| `disabled` | No-op (stdin not read) | No-op |

## 5. MCP server

### 5.1 Install and run

```bash
pip install -e ".[mcp]"   # or: pip install "verification-gate[mcp]"
verification-gate mcp
```

stdio only; stdout is the protocol, diagnostics go to stderr.
`VERIFICATION_GATE_ROOT` selects the project root; otherwise the server uses cwd.

### 5.2 Exposed tools (14)

| Tool | Arguments | Behavior |
|---|---|---|
| `claim_evidence` | `submission` | Validate and evaluate a claim; persists the assessment |
| `get_claim` | `claim_id` | Read a persisted assessment |
| `list_evidence` | `limit?=20`, `session_id?` | Safe evidence summaries (no raw output) |
| `verify_filesystem` | `path`, `sha256?` | Read-only live filesystem observation; not recorded |
| `verify_git` | `repo?="."`, `commit?` | Read-only local git observation; not recorded |
| `verify_git_remote` | `repo?="."`, `remote?="origin"`, `branch?` | Read-only live `git ls-remote` when the validator supports it; structured `UNSUPPORTED` otherwise |
| `probe_http` | `url`, `timeout?=10`, `session_id?` | One HTTP GET, recorded as evidence; SSRF policy applies |
| `begin_task` | `task_id`, `requirements?` | Create a task record scoped by the project policy; requirements are not evidence |
| `get_task` | `task_id` | Read a task; returns `evaluated: false` |
| `register_requirements` | `task_id`, `requirements` | Append requirements to an open task |
| `add_task_evidence` | `task_id`, `evidence_ref`, `requirement_id?` | Link existing recorded evidence to a task (never creates evidence) |
| `evaluate_task` | `task_id`, `complete?=false` | Evaluate requirements with the engine; optionally complete when all satisfied |
| `get_session_status` | `session_id?` | Status counts; session filtering is by evidence linkage |
| `get_verification_report` | — | Aggregated project report (assessments/evidence/tasks/integrity) |

There is no shell tool, no arbitrary file write, and no unrestricted network
access. File/repository access is contained to the project root. `verify_*`
tools return observations but do not persist them; `probe_http` is the recording
tool.

### 5.3 Client configuration

```json
{
  "mcpServers": {
    "verification-gate": {
      "command": "verification-gate",
      "args": ["mcp"],
      "cwd": "/path/to/project"
    }
  }
}
```

The plugin supplies the same server inline and in `.mcp.json` with
`alwaysLoad: true`.

## 6. Task and policy flow

`verification-gate.toml` is a strict TOML policy document parsed by
`verification_gate.policy`. When present in the project root, CLI/MCP `task begin`
loads it and returns `policy_source: "file"` (MCP) or the resolved policy path (CLI)
plus a SHA-256 `policy_fingerprint`; otherwise the shared default policy is used
(`policy_source: "default"`). `policy_source` is response metadata; the task record
stores only the fingerprint. An invalid policy fails with a visible error
(CLI exit 2 / MCP `ToolError`). `verification-gate policy init` generates a valid template.

Requirements use `claim_type` plus `parameters` (CLI tuple/JSON uses `params` or
`parameters`), optional `requirement_id` and optional `max_evidence_age_seconds`.
They are claim specifications: evidence, status and verdict fields are rejected.

Standalone flow: `task begin` (CLI) or `begin_task` (MCP) → record evidence
(probe_http, Python `EvidenceStore.append`, hook collector) → `task add-evidence`
(CLI) or `add_task_evidence` (MCP) → `task evaluate`/`evaluate_task` →
`task complete`/`evaluate_task(complete=true)`. `evaluate_task` reports
`complete|incomplete|policy_mismatch`; `complete: true` only flips task status when
every requirement's assessment is `VERIFIED`. Repeat completion on an already-completed
task is rejected (CLI exit 2 / MCP tool error). `examples/policy/verification-gate.toml`
parses with the loader. Policy fingerprint mismatches return `policy_mismatch`.
`[verification] mode` in TOML is not read by hooks (see `docs/v0.3/POLICY_ENFORCEMENT_REPORT.md`).

## 7. HTTP probe

```bash
verification-gate probe http https://api.example.com/health --root /path/to/project
```

Records `url`, `method`, `status_code`, `completion`, `request_completed`,
`response_complete`, `content_type`, `response_bytes`, `body_sha256`, `error`.
The Python API also supports `follow_redirects`/`max_redirects` (max 3,
same-origin), `max_response_bytes` (1 byte–16 MiB, default 4 MiB), `retries`
(0–3), and expected status/content-type/required-header checks.

Network policy:

- http/https only; credentials and control characters rejected.
- DNS is resolved before the request; private, loopback, link-local, multicast,
  reserved, unspecified and non-global addresses are refused by default.
- The connection uses the validated address (DNS pinning); redirects are off by
  default and revalidated when opted in.
- `VERIFICATION_GATE_ALLOW_PRIVATE=1` opts into local/private targets.
- Bodies are never stored.

## 8. Live testing status

| Area | Status |
|---|---|
| Plugin JSON/manifest and component paths | `scripts/validate_plugin.py` OK; `claude plugin validate . --strict` **passed** with isolated unauthenticated CLI 2.1.353; `--plugin-dir` load listed 1 skill, 1 agent, 16 hooks, 1 MCP server (`docs/v0.3/PLUGIN_RUNTIME_VALIDATION.md`) |
| Hook adapter | Fixture-based tests (`tests/integration/test_claude_code_hooks.py`, `test_claude_code_lifecycle.py`); no authenticated live session |
| MCP server (standalone) | Real stdio server + MCP Python SDK client: 14 tools and complete task workflow (`docs/standalone/MCP_INDEPENDENT_VALIDATION.md`) |
| MCP inside Claude Code | **Not performed** (no authenticated session) |
| Live authenticated Claude Code session | **Not performed** — `loggedIn: false`; no credentials used |
| Standalone CLI/Python | End-to-end scenarios 1–10 (`docs/standalone/END_TO_END_TEST_REPORT.md`) |
| Windows/macOS CI | Matrix in `.github/workflows/ci.yml`; passed on v0.2 `main`; branch CI not pushed/run |
| Benchmark | 111-case synthetic corpus; 111/111 (`docs/BENCHMARKS.md`) |

See `docs/claude-code/LIVE_TEST_REPORT.md` and `docs/claude-code/QUICKSTART.md` for
the plugin-specific record.

## 9. Adding a new integration

1. Call `VerificationEngine.claim_evidence()` or the MCP server from the
   framework's post-tool / stop handlers.
2. Record evidence through `EvidenceStore.append()` with honest provenance.
3. Only the adapter code is framework-specific; the engine and store are shared.

See `CONTRIBUTING.md` § "Changing an evidence collector or integration" for
ground rules.
