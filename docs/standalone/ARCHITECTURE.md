# Standalone Architecture

`verification-gate` `0.3.0` (engine `0.3.0`, schema `1.0`) is a local verification
layer. It has three layers:

| Layer | Role | Paths | Needs Claude Code? |
|---|---|---|---|
| **A — Core** | Evidence contract, engine, evidence store, validators, policy, tasks | `src/verification_gate/` (core modules) | No |
| **B — Standalone interfaces** | CLI, Python API, MCP server | `cli.py`, `__init__.py` + core API, `mcp/server.py` | No |
| **C — Optional Claude Code integration** | Hook adapter and plugin assets (hooks, skills, commands, agents) | `integrations/claude_code/`, plugin dirs at repo root | Only if you use Claude Code |

Layer A is the only status authority. Layers B and C are adapters around the same
engine and evidence store. No top-level core module imports Layer C.

> Final v0.3 standalone state: CLI `task begin|add-evidence|complete|report` and MCP
> tools `add_task_evidence` and `evaluate_task` are implemented and tested in
> `tests/standalone/`. `health` tolerates a missing optional `mcp` extra (reports
> `mcp.importable: false`), and CLI/MCP share one default policy fingerprint. See
> `docs/standalone/INTEGRATION_CONTRACT.md` for the caller contract.

## 1. Component map

### Layer A — Core

| Component | Path | Responsibility |
|---|---|---|
| Models/constants | `src/verification_gate/models.py` | `SCHEMA_VERSION="1.0"`, `ENGINE_VERSION="0.3.0"`, `Status` (5 values), `Provenance` (4 values), evidence/claim types, per-claim freshness defaults, timestamp and canonical-JSON helpers |
| Schemas/validation | `src/verification_gate/schema.py` | In-code Draft 2020-12 schemas (`claim-submission`, `evidence-record`, `claim-assessment`), bounded JSON parsing (256 KiB), strict validation, schema export/check |
| Evidence store | `src/verification_gate/evidence.py` | `EvidenceStore`: per-project HMAC-SHA256 signed hash-chained JSONL logs, head checkpoints, project namespaces, secret redaction, load/append/get/recent and assessment persistence |
| Verification engine | `src/verification_gate/engine.py` | `VerificationEngine`: claim preparation, fresh validator execution, evidence resolution, freshness/scoping, claim evaluators, status computation (the only place a status is assigned), assessment persistence |
| Filesystem validator | `src/verification_gate/validators/filesystem.py` | Root-contained path resolution (no traversal/symlink escape), `lstat` metadata, SHA-256 up to 512 MiB, final symlinks never followed |
| Git validator | `src/verification_gate/validators/git.py` | Fixed-argv, no-shell read-only `commit_exists`, `repository_state`, `push_state`; optional live `ls-remote` `remote_state`; `repository_identity` |
| Release validator | `src/verification_gate/validators/release.py` | Read-only, unauthenticated GitHub Releases / PyPI / npm probes; returns observation only (`published`/`not_found`/`error`/`unsupported`) |
| HTTP probe | `src/verification_gate/probe.py` | One HTTP GET; http(s) only, no URL credentials, DNS-pinned connect, private/loopback targets blocked unless `VERIFICATION_GATE_ALLOW_PRIVATE=1`, size/timeout bounds, no body stored; appends `http` evidence with `independent_validator` provenance |
| Policy loader | `src/verification_gate/policy.py` | Strict `verification-gate.toml` parser (schema `1.0`), requirement sets, `policy_fingerprint` (SHA-256 of canonical policy JSON), `validate_claim_parameters` |
| Task lifecycle | `src/verification_gate/tasks.py` | `TaskStore`: `begin_task`, `register_requirements`, `add_evidence_ref`, `get_task`, `list_tasks`, `summary`, `evaluate_task`, `complete_task`; file-locked atomic task JSON |
| Locking | `src/verification_gate/locking.py` | Portable advisory exclusive file lock (`fcntl` / `msvcrt` / no-op fallback) |

`detectors/claims.py` also lives at package top level, but it is **Layer C support**:
it is imported only by the Claude Code hook adapter and is not imported by the
engine, CLI dispatch, MCP server, or any core module.

### Layer B — Standalone interfaces

| Component | Path | Responsibility |
|---|---|---|
| Entry point | `src/verification_gate/__main__.py` | `python -m verification_gate` → `cli.main` |
| CLI | `src/verification_gate/cli.py` | `argparse` CLI (`verification-gate` console script): `version`, `schema`, `validate`, `claim`, `inspect`, `evidence`, `probe http`, `hook claude-code`, `policy init|check`, `task list|status|begin|add-evidence|evaluate|complete|report`, `health`, `plugin path|show`, `mcp`, `benchmark`; exit codes 0/1/2/3 |
| Python API | `src/verification_gate/__init__.py` plus core modules | Package exports `VerificationEngine`, `EvidenceStore`, `Status`, `SCHEMA_VERSION`, `ENGINE_VERSION`, `default_state_dir`, `redact_secrets`; direct imports expose `verification_gate.tasks`, `.policy`, `.probe`, `.validators` |
| MCP server | `src/verification_gate/mcp/__init__.py`, `src/verification_gate/mcp/server.py` | Stdio MCP server built on the official Python SDK (`mcp>=2.3,<3`, optional extra). 14 tools: `claim_evidence`, `get_claim`, `list_evidence`, `verify_filesystem`, `verify_git`, `verify_git_remote`, `probe_http`, `begin_task`, `get_task`, `register_requirements`, `add_task_evidence`, `evaluate_task`, `get_session_status`, `get_verification_report` |

### Layer C — Optional Claude Code integration

| Component | Path | Responsibility |
|---|---|---|
| Hook adapter | `src/verification_gate/integrations/claude_code/adapter.py` | Handles 16 documented hook events; observation hooks record `process`/`test_run` evidence; `Stop`/`SubagentStop` detect claims in assistant text and warn/block; `TaskCompleted` evaluates registered tasks; lifecycle events record untrusted `context_summary` audit notes; fail-open on plumbing errors |
| Hook parsing | `src/verification_gate/integrations/claude_code/parsing.py` | Command classification (`test`, `git_push`, `git_commit`, `deploy`, `generic`), test-output parsers, git push argument parsing, hashing/truncation helpers |
| Package exports | `src/verification_gate/integrations/__init__.py`, `integrations/claude_code/__init__.py` | Export `run_hook`, mode/event constants and parsers; importable without the `mcp` extra |
| Plugin assets | `.claude-plugin/plugin.json`, `.mcp.json`, `hooks/hooks.json`, `bin/verification-gate-hook` (+ `.cmd`), `skills/verification-gate/SKILL.md`, `commands/verify*.md`, `agents/evidence-reviewer.md` | Claude Code plugin manifest, MCP entry, hook commands, prompts and reviewer agent. Prompt/command assets, not a second implementation |
| Packaging | `pyproject.toml` `[tool.hatch.build.targets.wheel.force-include]` | Bundles plugin dirs into the wheel under `verification_gate/plugin/`; `verification-gate plugin path|show` inspects them |

## 2. Import boundaries (verified in source)

- **Core → Layer C:** no core module (`engine`, `evidence`, `validators`, `policy`,
  `tasks`, `schema`, `models`, `locking`, `probe`, `detectors`) imports
  `verification_gate.integrations.claude_code` or `mcp`. A grep over
  `src/verification_gate` found `claude_code` references only in `cli.py`
  (`_cmd_hook_claude_code`), `integrations/`, and the detector name constant.
- **CLI → adapter:** `cli.py` imports core modules at top level. The Claude Code
  adapter is imported lazily inside `_cmd_hook_claude_code` (`from
  .integrations.claude_code.adapter import run_hook`) and only for
  `verification-gate hook claude-code`.
- **CLI → MCP:** `_cmd_mcp` imports `.mcp.server` lazily and returns exit 2 with an
  install hint (`pip install "verification-gate[mcp]"`) when the optional `mcp`
  dependency is missing. `mcp/__init__.py` uses lazy `__getattr__`, so importing
  `verification_gate.mcp` does not import the SDK; `mcp/server.py` imports
  `mcp.server.mcpserver` at module top.
- **Optional extra:** `pyproject.toml` core dependency is `jsonschema>=4.23,<5`
  only. `mcp = ["mcp>=2.3,<3"]` is an optional extra (`dev` also includes it).
- **Layer C without MCP:** `verification_gate.integrations.claude_code` imports
  core modules and `detectors.claims`, never `mcp` or `cli`.
- **Verified isolation:** with an import hook blocking `mcp`, importing
  `verification_gate`, `cli`, `engine`, `evidence`, `tasks`, `policy`, `validators`,
  `detectors`, `integrations.claude_code`, and `verification_gate.mcp` succeeded
  without loading any `mcp` module. `verification-gate mcp` exited 2 with the
  install hint; see the `health` caveat in §7.

## 3. Data flow

```
 trusted collectors                    untrusted / caller input
 ──────────────────                    ───────────────────────
 Claude Code hooks (Layer C)           claim submission JSON
 CLI/MCP/Python HTTP probe             (schema 1.0, evidence_refs)
 external harness -> EvidenceStore.append()
                 │                              │
                 ▼                              ▼
        EvidenceStore (signed,        VerificationEngine
        hash-chained JSONL)  ───────▶ 1. schema validation
                 │                     2. scope/param checks
                 │                     3. fresh in-process validators
                 │                        (filesystem, git, optional release probe)
                 │                     4. resolve evidence_refs against store
                 │                        (integrity, provenance, type, session, freshness)
                 │                     5. claim evaluator -> requirement map
                 │                     6. compute status (engine only)
                 │                     7. persist assessment
                 ▼                              │
        assessments.jsonl  ◀────────────────────┘
                 │
                 ▼
 inspect / list_evidence / get_claim / get_verification_report / task evaluation
```

1. **Evidence acquisition.** Gate-owned collectors append typed observations to
   `EvidenceStore` with honest provenance:
   - Claude Code `PostToolUse`/`PostToolUseFailure` (Layer C) write `process` /
     `test_run` with `observed_tool_result`.
   - HTTP probe (CLI `probe http`, MCP `probe_http`, Python `probe_http()`) writes
     `http` with `independent_validator`.
   - Any external trusted collector (e.g. a non-Claude agent harness) can call
     `EvidenceStore.append()` directly with `process`, `test_run`, `deployment`,
     `publication`, `http`, or `git` records. The CLI and MCP server have no
     generic shell/process capture tool.
2. **Claim evaluation.** `VerificationEngine.claim_evidence()` / `submit_claim()`
   validates the submission, runs fresh in-process validators (filesystem and git
   claims can succeed from validators alone; `file_exists`/`git_*` observations are
   ephemeral and not written to the store), resolves referenced recorded evidence
   only if the store integrity check passes, ignores untrusted provenance/types,
   inline evidence, out-of-session evidence and future-dated records, applies
   freshness, and evaluates the claim type's requirements using the latest
   timestamp group. It then computes one of five statuses and persists the
   assessment to the signed `assessments.jsonl` log.
3. **Reads/aggregates.** CLI `inspect` / `evidence`, MCP `get_claim` /
   `list_evidence` / `get_session_status` / `get_verification_report`, and Python
   `get_claim` / `list_evidence` / `load_assessments` read stored results. The
   report/summary tools only aggregate engine-computed assessments.
4. **Task lifecycle.** A task records *what must be proven*, not evidence:
   `verification-gate.toml` is loaded (strict TOML, schema `1.0`) and its
   `policy_fingerprint` stored on the task; requirements are normalized with
   deterministic `requirement_id`s and optional evidence refs. `evaluate_task`
   submits one normal claim per requirement to the engine (persisting signed
   assessments and recording their `claim_id`s), maps engine statuses to
   requirement states, and reports `complete`/`incomplete`/`policy_mismatch`.
   `complete_task` succeeds only when `total > 0` and every requirement is
   `satisfied` and the optional supplied policy matches the stored fingerprint.
   Task files are unsigned workspace state under the same project directory; they
   are never read as evidence.

### Store layout and identity

State directory: `--state-dir` > `VERIFICATION_GATE_STATE_DIR` >
`$XDG_STATE_HOME/verification-gate` > `~/.local/state/verification-gate`.

```
<state_dir>/
├── signing.key                              # 32 random bytes, mode 0600, shared by projects
└── projects/<project_id>/                   # project_id = sha256(realpath(project_root))[:16]
    ├── evidence.jsonl                       # signed hash-chained evidence records
    ├── evidence.jsonl.head                  # signed head checkpoint (count/seq/last_hash)
    ├── assessments.jsonl                    # signed hash-chained assessments
    ├── assessments.jsonl.head
    ├── store.lock                           # advisory exclusive lock
    └── tasks/
        ├── <task_id>.json                   # unsigned task record, atomic write, mode 0600
        └── <task_id>.lock
```

- Each log line is canonical JSON `{"body": <record>, "signature": <hex HMAC-SHA256>}`.
  `body` includes `seq` (starting at 1) and `prev_hash` (SHA-256 of the previous
  line's exact bytes; genesis is 64 zeros). HMAC covers canonical JSON of the body.
- Loads verify every line and the head checkpoint; on failure they return the valid
  prefix plus `errors`, and the engine refuses to trust stored evidence for that
  evaluation. `EvidenceStore.append` refuses to extend a log that fails integrity.
- Appends/reads take the per-project advisory file lock; evidence and assessments
  are fsynced; imports and state directories use `0700`/`0600` permissions where
  supported.
- `EvidenceStore.append` removes nothing from raw tool output: process evidence
  stores metadata/hashes, and command text is truncated/redacted best-effort via
  `redact_secrets`.
- `project_id` depends on the **real path** of the project root. CLI `--root`
  (default cwd), MCP `VERIFICATION_GATE_ROOT`/cwd, Python `project_root`, and hooks
  must agree, and must share the state dir, to see the same evidence, assessments,
  and tasks.

## 4. Schemas and status semantics

Canonical machine-readable schemas are generated from `schema.py` into
`schemas/` (`verification-gate schema --check schemas/` currently reports `ok:
true`):

| Schema | File | Required/notable fields |
|---|---|---|
| `claim-submission` | `schemas/claim-submission.schema.json` | Required: `schema_version` (`const "1.0"`), `claim_type`, `subject` (1–300), `requested_assertion` (1–500), `parameters`, `evidence` (array ≤ 50, may be empty). Optional: `description`, `scope` (`root`, `target`, `session_id`, `environment`), `max_evidence_age_seconds` (1–604800). `additionalProperties: false`; no `status`/`verdict`/`claim_id`. |
| `evidence-record` | `schemas/evidence-record.schema.json` | Required: `schema_version` (`"1.0"`), `evidence_id`, `seq` ≥ 1, `prev_hash`, `recorded_at`, `observed_at`, `project_id` (16 hex), `type`, `provenance`, `origin`, `details` (≤ 40 keys). Optional: `expires_at`, `session_id`, `tool_use_id`, `agent_id`, `notes`. |
| `claim-assessment` | `schemas/claim-assessment.schema.json` | Required: `schema_version` (`"1.0"`), `engine_version` (`const "0.3.0"`), `claim_id`, `claim_type`, `subject`, `requested_assertion`, `status`, `supported`, `allowed_to_claim`, `reason`, `missing_evidence`, `stale_evidence`, `contradicted_by`, `unresolved_evidence`, `ignored_evidence`, `requirements`, `evidence_considered`, `evaluated_at`. Optional: `validated_until`. |

**Claim types (10):** `command_succeeded`, `tests_passed`, `file_exists`,
`file_hash_matches`, `git_commit_exists`, `git_changes_committed`,
`git_changes_pushed`, `http_endpoint_ok`, `deployment_healthy`,
`release_published`.

**Evidence types (9):** `process`, `test_run`, `filesystem`, `git`, `http`,
`deployment`, `publication`, `agent_assertion`, `context_summary`.

**Provenance:**

| Value | Trusted? | Effect |
|---|---|---|
| `observed_tool_result` | yes | Can satisfy requirements when fresh/in scope |
| `independent_validator` | yes | Can satisfy requirements when fresh/in scope |
| `agent_reported` | no | Ignored (`provenance_agent_reported`) |
| `conversation_summary` | no | Ignored (`provenance_conversation_summary`) |

Evidence types `agent_assertion` and `context_summary` are never evidence
regardless of recorded provenance. Inline evidence in a submission is always
ignored.

**The five statuses** (computed by the engine; precedence top to bottom):

| Status | Meaning | `supported` / `allowed_to_claim` |
|---|---|---|
| `CONTRADICTED` | Any requirement is contradicted by fresh trusted evidence (or latest same-timestamp group contains a negative observation) | `false` |
| `VERIFIED` | Every requirement is `satisfied` | `true` |
| `PARTIAL` | At least one requirement is `satisfied` or `incomplete`, none contradicted; not everything needed was observed | `false` |
| `STALE` | No fresh relevant evidence, but stale/expired relevant evidence exists | `false` |
| `UNVERIFIED` | No trusted relevant evidence, unresolved refs, out-of-scope evidence, or store integrity failure | `false` |

Engine requirement states are `satisfied`, `missing`, `incomplete`, `stale`,
`contradicted`. `missing_evidence` lists requirements in `missing`, `incomplete`,
or `stale`.

**Task/policy status vocabulary (distinct from the five engine statuses):**

- Task record `status`: `open`, `completed`.
- Task requirement `status`: `satisfied`, `incomplete`, `missing`, `stale`,
  `contradicted`, `invalid` (requirement could not be evaluated), `policy_mismatch`.
  Mapping: `VERIFIED→satisfied`, `PARTIAL→incomplete`, `UNVERIFIED→missing`,
  `STALE→stale`, `CONTRADICTED→contradicted`; `assessment_status` keeps the engine
  status and `claim_id` links the persisted assessment.
- Task evaluation `status`: `complete` (only when `total > 0` and all requirements
  are `satisfied`), `incomplete`, `policy_mismatch` (supplied policy fingerprint
  differs from the one stored at task start).

**Freshness defaults** (`models.DEFAULT_MAX_EVIDENCE_AGE`, seconds):
`command_succeeded` 3600, `tests_passed` 3600, `file_exists` 300,
`file_hash_matches` 300, `git_commit_exists` 300, `git_changes_committed` 300,
`git_changes_pushed` 600, `http_endpoint_ok` 300, `deployment_healthy` 600,
`release_published` 3600. A claim may override within 1–604800; env
`VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` overrides the default within the same
range. Records older than the window or past `expires_at` are stale; records
observed more than 60 s in the future are ignored (`future_dated`).

**Network egress (local-first, bounded):** no telemetry or cloud dependency.
Egress happens only through: the explicit HTTP probe (CLI/MCP/Python), the
read-only registry probe automatically attempted for `release_published` when
`registry` + `release` are present and no trusted recorded publication exists
(disable with `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`), and the live
`git ls-remote` observation for `git_changes_pushed` when
`VERIFICATION_GATE_VERIFY_GIT_REMOTE=1` or via MCP `verify_git_remote`.

## 5. What works without Claude Code

| Capability | Without Claude Code | How |
|---|---|---|
| Engine evaluation + signed evidence/assessment store | Yes | Python API, CLI, MCP |
| CLI `validate`, `claim`, `inspect`, `evidence`, `probe http`, `policy`, `task`, `schema`, `plugin`, `benchmark`, `version` | Yes | Standalone CLI |
| MCP stdio server (14 tools) | Yes, with optional extra | `pip install "verification-gate[mcp]"`; `verification-gate mcp` |
| Filesystem / local git / optional live git remote claims | Yes | Engine re-runs in-process read-only validators; `evidence: []` is valid |
| HTTP endpoint / deployment health claims | Yes | Record observations via CLI/MCP/Python HTTP probe or a trusted collector |
| Tests/process evidence without hooks | Yes, via integration code | External harness appends `test_run`/`process` evidence with `EvidenceStore.append()`; CLI/MCP have no shell/process capture |
| Deployment/publication evidence without hooks | Yes, via collector | External trusted collector appends `deployment`/`publication`; `release_published` also has the built-in registry probe |
| Tasks + policy | Yes | Python `TaskStore`; CLI `task` commands; MCP `begin_task`/`register_requirements`/`add_task_evidence`/`evaluate_task` |
| Claude Code hooks, skills, commands, reviewer agent | No (requires Claude Code runtime) | Layer C assets; adapter itself can be invoked on JSON stdin, but it exists for Claude Code hooks |
| Bundled plugin asset inspection | Yes | `verification-gate plugin path` / `plugin show` only read bundled files |

Authenticated Claude Code runtime validation is **not** claimed by this document.
Layer C is covered by fixture-based unit/integration tests and static plugin
structure validation; standalone behavior is exercised without any Claude Code
binary or login.

### Known caveat in this revision: `health` and the `mcp` extra

`verification-gate health` performs an eager `from .mcp import server` check so it
can report `"mcp": {"importable": true}`. Because that imports the optional `mcp`
SDK, an environment **without** the `mcp` extra currently gets exit code 3
(`internal error: No module named 'mcp'`) from `health`, even though all core
commands and Python API work. Verified with an import hook blocking `mcp`.
