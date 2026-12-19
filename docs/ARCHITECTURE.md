# Architecture

`verification-gate` is a small, framework-agnostic verification layer. It has one
job: decide whether recorded evidence supports an agent's completion claim, and
refuse to say `VERIFIED` when it does not.

## 1. Design goals and non-goals

Goals:

- **Framework-agnostic core.** `VerificationEngine` and `EvidenceStore` know
  nothing about Claude Code, MCP, or any agent loop. Integrations are adapters
  around the same engine.
- **Evidence-first.** The engine consumes observations made by gate-owned
  collectors and read-only validators; it never trusts agent prose, inline
  evidence, or caller-supplied status.
- **Auditable.** Every assessment states which requirements are satisfied, which
  evidence was used, what was ignored and why, and which observations contradicted
  the claim.
- **Bounded and local.** Small dependency surface (`jsonschema`; optional `mcp`),
  no network access from the core engine; optional explicit probes (HTTP, release registry, opt-in live git remote) are bounded; explicit size/time limits, local
  per-project state.

Non-goals: being a sandbox, linter, security scanner, proof assistant, model
evaluator, or remote attestation service. See `LIMITATIONS.md` and
`THREAT_MODEL.md`.

## 2. Component map

```
src/verification_gate/
├── models.py              enums (Status, Provenance), claim/evidence types, defaults, timestamp helpers
├── schema.py              versioned JSON Schema definitions, bounded JSON parsing, validation
├── evidence.py            HMAC-signed hash-chained store, redaction, locking, project namespaces
├── engine.py              requirement evaluators, status computation, assessment persistence
├── validators/
│   ├── filesystem.py      contained path resolution, lstat, bounded SHA-256
│   ├── git.py             read-only git state + optional live `ls-remote` remote_state
│   └── release.py         read-only GitHub Releases / PyPI / npm probes
├── detectors/
│   └── claims.py          layered completion detector (structured/deterministic/ambiguous)
├── policy.py              verification-gate.toml loader, strict schema, SHA-256 fingerprint
├── tasks.py               task requirements, evidence refs, evaluation/complete gate
├── locking.py             portable advisory file lock (fcntl / msvcrt)
├── integrations/claude_code/
│   ├── adapter.py         Claude Code hooks: 16 lifecycle events; warn/block Stop + TaskCompleted
│   └── parsing.py         Bash/test-output parsing and command classification
├── mcp/server.py          MCP stdio server: 14 claim, validator, probe, task and status tools
├── probe.py               CLI/MCP HTTP probe: SSRF policy, DNS pinning, redirect/size bounds
└── cli.py                 argparse CLI incl. validate, claim, inspect, evidence, probe, hook, mcp,
                           schema, benchmark, health, plugin, policy, task, version
```

Outside the package:

- `schemas/` — generated JSON Schema files shipped with the source.
- `benchmarks/` — reconstructed synthetic case corpus and reproducible runner.
- `examples/` — project-local Claude Code hook and MCP client examples.
- `tests/` — unit, integration, and adversarial suites.

## 3. Trust boundaries and data flow

```
      agent text / tool call
              │
   ┌──────────▼──────────┐        stdin JSON         ┌─────────────────────────┐
   │ Claude Code runtime │──────────────────────────▶│ hook adapter            │
   │ (not controlled by  │  PostToolUse[Failure]     │  - parses bounded input │
   │  this project)      │  Stop / SubagentStop      │  - collects evidence    │
   └──────────┬──────────┘◀──────────────────────────│  - evaluates claims     │
              │ stdout hook JSON                     └───────────┬─────────────┘
              │                                                   │ append / read
              │                                     ┌─────────────▼─────────────┐
              │                                     │ EvidenceStore             │
              │                                     │ HMAC + hash-chain JSONL   │
              │                                     │ per-project namespace     │
              │                                     └─────────────▲─────────────┘
              │                                                   │ append / read
   ┌──────────▼──────────┐   claim_evidence / get_claim   ┌───────┴──────────────┐
   │ MCP client (agent)  │───────────────────────────────▶│ MCP server (stdio)   │
   │                     │◀───────────────────────────────│ 14 tools, no shell/fs │
   └─────────────────────┘   assessments                └───────┬──────────────┘
                                                                 │ same engine API
   ┌─────────────────────┐   claim / inspect / probe      ┌───────▼──────────────┐
   │ Developer / CI      │───────────────────────────────▶│ CLI                  │
   └─────────────────────┘                                └───────┬──────────────┘
                                                                 │
                                                        ┌────────▼─────────┐
                                                        │ VerificationEngine│
                                                        │ + read-only       │
                                                        │   validators      │
                                                        └───────────────────┘
```

Trust distinctions:

- **Trusted collectors:** the hook adapter (writing `observed_tool_result`
  records from documented Claude Code hook payloads), the CLI HTTP probe (writing
  `independent_validator` records), and in-process validators. These run as the
  user and can write the store.
- **Untrusted input:** agent-submitted claim payloads, inline evidence, project
  files inspected as data, tool output, and any evidence claiming provenance
  `agent_reported` or `conversation_summary`.
- **Same-user boundary:** the store and key are protected by file permissions and
  integrity checks against accidental or out-of-band modification, not against a
  malicious process running as the same user. That process could rewrite both the
  log and the key, or call the store API directly. See `THREAT_MODEL.md`.

## 4. Evaluation pipeline

`VerificationEngine.claim_evidence(payload)` (alias `submit_claim`):

1. **Schema validation** against `claim-submission` (strict, no extra fields,
   bounded by the transport: 256 KiB CLI/MCP, 2 MiB hook input). Any `status`
   supplied by the caller fails here.
2. **Scope and parameter checks.** Resolve `scope.root` inside the project root;
   reject invalid paths before any validator runs. Claim-type validators then run
   fresh and read-only (`_run_validators`) to produce `independent_validator`
   items.
3. **Evidence resolution.**
   - `evidence_ref` entries are looked up in the project's signed log. Records
     are usable only if the log passes integrity verification, provenance is
     trusted, and the type is not `agent_assertion`/`context_summary`.
   - If `scope.session_id` is set, records from other sessions (or none) are
     ignored as `scope_mismatch`.
   - Inline entries are always ignored as agent-reported.
   - Future-dated records (> 60 s ahead) are ignored as `future_dated`.
   - Fresh vs. stale is computed from `observed_at`, `expires_at`, and the claim's
     maximum evidence age.
4. **Requirement evaluation.** A claim-type evaluator (`_eval_*`) selects relevant
   fresh items — matching command, path, URL, remote/branch, or environment as the
   claim type defines — and compares the latest timestamp group. Validator
   observations are always fresh. It returns a requirement map, a reason, any
   contradicting evidence IDs, and stale IDs.
5. **Status computation.** `CONTRADICTED` > `VERIFIED` > `PARTIAL` > `STALE` >
   `UNVERIFIED`, as defined in `EVIDENCE_CONTRACT.md`.
6. **Assessment validation and persistence.** The assessment is validated against
   `claim-assessment` and appended to the signed assessments log. The engine
   generates `claim_id`; the caller only receives it.

`evaluate_for_hook()` is a narrower path used by Stop/SubagentStop hooks: the
claim was detected in prose rather than submitted, so there is no schema
submission; it loads up to the 100 most recent records for the hook's session,
runs any relevant validators, and returns an unpersisted assessment used only to
decide whether to warn or block.

### Why validators are re-run

A file can be changed or deleted, and a repository can gain new commits, after
evidence is recorded. For `file_exists`, `file_hash_matches`, `git_commit_exists`,
`git_changes_committed`, and the tracking-ref half of `git_changes_pushed`, the
engine observes current state at evaluation time instead of trusting a stored
snapshot. Recorded evidence still covers what validators cannot see (HTTP probes,
process completion, deployment/publication collectors, push invocation).

### Latest-observation rule

For a given relevance group, only items with the newest `observed_at` are
evaluated. A later success supersedes an earlier failure of the same check; a
later failure supersedes an earlier success. If the newest timestamp itself
contains conflicting observations, the claim is `CONTRADICTED`. This is a
deliberate contract choice: the gate reports the current known state, not whether
a success ever occurred in the past. Freshness windows limit how long an old
observation can count at all.

## 5. Evidence store

Layout under the state directory (`VERIFICATION_GATE_STATE_DIR` or
`~/.local/state/verification-gate`):

```
<state_dir>/
├── signing.key                                   # 32 random bytes, mode 0600
└── projects/<project_id>/
    ├── store.lock                                # fcntl exclusive lock
    ├── evidence.jsonl                            # signed, hash-chained records
    └── assessments.jsonl                         # signed, hash-chained assessments
```

- `project_id` is the first 16 hex characters of SHA-256 of the real path of the
  project root, isolating projects that share a state directory.
- Each line is `{"body": <record>, "signature": <hex HMAC-SHA256>}` where the
  signature covers canonical JSON of the body and then `seq` and `prev_hash` are
  included in the body. `prev_hash` is SHA-256 of the previous line's exact bytes;
  the first record uses 64 zeroes.
- Appends hold an exclusive `fcntl.flock`, verify the entire existing log first,
  write one line, flush, and `fsync`. A failed integrity check blocks further
  appends.
- Loads stop at the first invalid line and report the line error; the valid prefix
  is returned for inspection, but the engine treats the store as failed for trust
  purposes when any error is present.
- State directory, project directories, and key are created with `0700`/`0600`.
- Stored process evidence never includes raw stdout/stderr. Commands are
  truncated and passed through best-effort `redact_secrets`.

## 6. Integrations

### 6.1 Claude Code hooks

Official hook behavior (see `RESEARCH.md`) drives the integration shape:

- `PostToolUse` / `PostToolUseFailure` fire around tool calls and **cannot block
  or undo a completed tool call**. They are used only as observation points:
  Bash command text, exit/completion status inferred from event type or error
  text, truncation markers, and parsed test counts are stored as hashed/summarized
  evidence. One extra `additionalContext` line returns the evidence ID to the
  agent so it can reference it later.
- `Stop` / `SubagentStop` fire when the assistant finishes a turn, with
  `last_assistant_message` in the input. A narrow detector looks for completion
  claims in that text and evaluates them against the current session's evidence.
  - `advisory` (default): emits `systemMessage` warnings for unsupported claims,
    never blocks.
  - `strict`: emits `decision: "block"` with an actionable reason that asks the
    model to submit evidence or retract/correct the claim. Consecutive local
    blocks are capped (default 3) per session/agent and event, after which the
    stop is allowed with a warning so a session cannot be trapped. Claude Code
    itself also caps consecutive Stop-hook continuations.
  - `disabled`: no-op.
- `PostToolBatch`, `SessionStart`, `UserPromptSubmit`, `TaskCompleted`,
  `PreCompact`/`PostCompact`, `Interrupt`/`StopFailure`, and the cwd/worktree events
  are implemented as context/audit collectors; `TaskCompleted` also evaluates
  registered task requirements and can block in strict mode. See
  `docs/claude-code/COMPATIBILITY.md` for the per-event behavior.
- Hook infrastructure errors fail open for blocking (stderr diagnostic, exit 0, no
  stdout JSON) to avoid breaking the user's session. They never produce a
  `VERIFIED` assessment.
- The adapter never edits configuration. `examples/claude-code/` contains a
  project-local settings snippet the user copies into `.claude/settings.json`.

### 6.2 MCP server

`verification-gate mcp` runs a stdio MCP server using the official Python SDK
(`mcp` 2.x, `MCPServer`). Fourteen tools are exposed, all through the same engine and
validators:

- `claim_evidence`, `get_claim`, `list_evidence` — the original claim interface.
- `verify_filesystem`, `verify_git`, `verify_git_remote` — read-only validator calls.
- `probe_http` — one GET with the same SSRF/DNS/credential/size policy as the CLI.
- `begin_task`, `get_task`, `register_requirements`, `add_task_evidence`, `evaluate_task` — standalone task workflow; requirements and evidence are separate.
- `get_session_status`, `get_verification_report` — assessment/evidence summaries.

There is no shell or arbitrary file-write tool. `probe_http` is network-capable
(denies private/loopback targets unless `VERIFICATION_GATE_ALLOW_PRIVATE=1` and never
stores a response body); `verify_git_remote` runs a read-only live `git ls-remote`.
Both are read-only/observation tools; engine claim evaluation gates live git mode by env. Standard
output is reserved for the MCP protocol; diagnostics go to stderr. All tools share
the same project namespace and engine as hooks and CLI.

### 6.3 CLI and HTTP probe

The CLI exposes schema validation, claim submission, inspection, evidence
listing, `probe http`, hook entry point, MCP entry point, benchmark, and schema
output. Exit codes: `0` success/verified, `1` negative result or not found, `2`
usage/invalid input, `3` internal/store error.

`probe http` exists in both CLI and MCP; both use the same network policy: http/https
only, no embedded credentials, no redirects by default, bounded time/response size,
body never stored, and a completed/failed observation recorded as evidence. If a URL is
attacker-influenced, the probe can be used for blind SSRF against hosts reachable
from the user's machine; treat invoking it on untrusted URLs as a user decision.
See `THREAT_MODEL.md`.

## 7. Failure behavior summary

| Condition | Engine / integration behavior |
|---|---|
| Caller supplies `status` or unknown field | Schema rejection; CLI exit 2, MCP `ToolError`. |
| Inline or self-reported evidence | Ignored; listed in `ignored_evidence`; cannot satisfy requirements. |
| Missing / untrusted / out-of-scope evidence | Requirement `missing`/`incomplete`; status never `VERIFIED`. |
| Tampered store or missing key | Stored evidence not trusted; reason notes integrity failure; appends refused. |
| Malformed hook stdin or internal hook error | stderr diagnostic, exit 0, no block, no stdout JSON. |
| Hook input/JSON above size cap | Rejected/ignored; no evidence recorded. |
| Validator path escape or bad git ref | Rejected before observation; `ClaimInputError` / schema rejection. |
| Validator timeout / non-repo / permission error | Requirement missing/incomplete; never fabricated success. |
| HTTP probe timeout, non-2xx, oversized body | Recorded honestly with completion/response flags; yields `CONTRADICTED` or `PARTIAL`. |
| Strict stop hook reaches block cap | Stop allowed with warning; session cannot be trapped indefinitely. |

## 8. Concurrency and performance

- Writes to a project store are serialized with an exclusive file lock; reads use
  the same lock to avoid observing partial appends. The implementation is intended
  for local single-user contention (hooks, CLI, MCP server).
- Schema validators are cached per process. Payloads are bounded before parsing.
- The core engine performs no network I/O; optional release probe/live git remote are bounded and explicit; git validators use short timeouts (5 s);
  file hashing caps files at 512 MiB and streams in 1 MiB chunks.

## 9. Extension points

- **New claim type:** add schema parameters, enum entry, evaluator, tests, contract
  docs, and optionally a validator (§ "Adding or changing a claim type" in
  `CONTRIBUTING.md`).
- **New collector:** write evidence through `EvidenceStore.append` with an honest
  `provenance`, typed `details`, no raw secrets or full logs, and document how
  its observations map onto claim requirements. Do not add a claim-acceptance
  shortcut.
- **Other agent frameworks:** call `VerificationEngine.claim_evidence` or the MCP
  server from the framework's post-tool / stop handlers. Only the adapter code is
  framework-specific.
