# verification-gate

**An evidence contract for AI agent completion claims.**

`verification-gate` is a framework-independent verification engine that checks whether
the evidence recorded for a completion claim actually supports that claim. Statuses are
computed by the engine (`VERIFIED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`);
the claimant cannot assign them.

**Standalone first:** it works entirely from a terminal (CLI + Python API + optional MCP
stdio server) with no Claude Code, AI account, model API, Docker, database, or cloud
service. The Claude Code plugin is an **optional** integration. Start with
`docs/standalone/QUICKSTART.md`.

[![CI](https://github.com/MHK-ctrl/verification-gate/actions/workflows/ci.yml/badge.svg)](https://github.com/MHK-ctrl/verification-gate/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## The problem

AI coding agents frequently present tasks as completed, tested, deployed, or
verified when the available evidence does not actually support those claims.

| Agent says… | Reality |
|---|---|
| "Tests passed" | Test command timed out or was killed |
| "Changes pushed" | Local commit exists; push never ran or was rejected |
| "Deployment healthy" | Deploy command ran; health endpoint returned 500 |
| "File created" | File is a directory, or doesn't exist |
| "All good" | Agent is relying on a compacted conversation summary |

These are not wording problems. Incorrect completion claims lead developers to
publish broken releases, trust nonexistent security fixes, or assume production
systems are functioning when they are not.

---

## The solution: an evidence contract

`verification-gate` introduces an explicit contract between an AI agent and its
completion claims.

**Core principle:** *A successful-sounding statement is not evidence of success.*

The engine evaluates claims against **trusted, fresh evidence**:

- **`VERIFIED`** — Every requirement satisfied by independent, recent evidence.
- **`PARTIAL`** — Something was observed, but not everything needed.
- **`UNVERIFIED`** — No trusted evidence exists for this claim.
- **`CONTRADICTED`** — Fresh evidence shows the claim is false.
- **`STALE`** — Evidence exists but is too old; re-observation required.

The agent **never supplies a status** — the engine computes it.

---

## Quick demonstration

`file_exists` is verified by a live, in-process validator, so this demo needs no
network and no pre-recorded evidence:

```bash
# 1. Install
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. Create a file to check
printf 'hello\n' > README.md

# 3. Claim that it exists
cat > claim.json <<'EOF'
{
  "schema_version": "1.0",
  "claim_type": "file_exists",
  "subject": "readme",
  "requested_assertion": "README.md exists",
  "parameters": {"path": "README.md"},
  "evidence": []
}
EOF
verification-gate claim claim.json --root .
# → status VERIFIED, supported true

# 4. The same claim about a missing path
sed 's/README.md/missing.txt/' claim.json > claim-missing.json
verification-gate claim claim-missing.json --root .
# → status CONTRADICTED (exit code 1)
```

For process evidence, the Claude Code hooks record `PostToolUse` observations
automatically; a custom integration can record them with
`EvidenceStore.append(...)`. Inline evidence inside a claim is always ignored.

---

## How the verification contract works

### 1. Claim submission
The agent (or integration) submits a structured claim:
```json
{
  "schema_version": "1.0",
  "claim_type": "tests_passed",
  "subject": "unit-tests",
  "requested_assertion": "all unit tests passed",
  "parameters": {"command": "pytest -q", "framework": "pytest"},
  "evidence": [{"evidence_ref": "ev_..."}]
}
```

### 2. Evidence resolution
- `evidence_ref` entries are looked up in the local, HMAC-signed evidence store.
- Inline evidence is **always ignored** (agent-reported, not independently observed).
- Provenance matters: only `observed_tool_result` (gate-owned collectors) and
  `independent_validator` (validators, HTTP/release probes) can satisfy requirements.
- `agent_reported` and `conversation_summary` provenance are ignored.
- Evidence types `agent_assertion` and `context_summary` are always ignored.
- Freshness is enforced via `max_evidence_age_seconds` and `expires_at`.

### 3. Independent validation
For filesystem and git claims, the engine **re-observes current state** at
evaluation time (validators are read-only, fixed-argv, contained paths). Optional
network observations are explicit and bounded: the HTTP probe, the GitHub/PyPI/npm
release probe, and a live `git ls-remote` (only with
`VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`).

### 4. Requirement evaluation
Each claim type defines specific requirements (e.g., `tests_passed` requires
`test_run_completed`, `zero_exit_code`, `all_tests_passed_with_complete_counts`).
The engine checks the latest relevant evidence group against each requirement.

### 5. Status computation
Precedence: `CONTRADICTED` > `VERIFIED` > `PARTIAL` > `STALE` > `UNVERIFIED`.

### 6. Assessment persistence
The signed assessment is stored with:
- `claim_id`, `status`, `supported`, `allowed_to_claim`
- `reason`, `requirements`, `missing_evidence`, `stale_evidence`
- `contradicted_by`, `unresolved_evidence`, `ignored_evidence`
- `evidence_considered`, `evaluated_at`, `validated_until`

---

## Supported claim types

| Claim type | What it verifies |
|---|---|
| `command_succeeded` | Process completed with exit code 0 |
| `tests_passed` | Test run completed, exit 0, all tests passed (complete counts, no skips) |
| `file_exists` | Path exists and is a regular file (not dir/symlink) |
| `file_hash_matches` | Regular file exists and SHA-256 matches |
| `git_commit_exists` | Commit object exists in repository |
| `git_changes_committed` | Worktree clean; commit (or HEAD) on current branch |
| `git_changes_pushed` | Push confirmed **and** local tracking ref (or optional live remote) matches |
| `http_endpoint_ok` | HTTP GET completed, 2xx status, response complete |
| `deployment_healthy` | Deploy leg completed **and** health check passed |
| `release_published` | Trusted `publication` evidence **or** a built-in GitHub/PyPI/npm probe confirms it |

---

## Architecture

```
┌──────────────────────────────┐   ┌──────────────────────────────┐
│ Claude Code                  │   │ MCP client / CLI / Python    │
│  plugin: hooks, skill,       │   │  14 MCP tools, claim files   │
│  commands, reviewer agent    │   │                              │
└──────────────┬───────────────┘   └──────────────┬───────────────┘
               │ hooks (collect / enforce)        │ claims, observations
               ▼                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                    VerificationEngine (0.3.0)                   │
│  strict schema → scope/params → evidence resolution → freshness │
│  → requirements → engine-computed status → signed assessment    │
└───────┬───────────────────────┬─────────────────────┬───────────┘
        │                       │                     │
        ▼                       ▼                     ▼
┌───────────────┐      ┌──────────────────┐   ┌────────────────────┐
│ Evidence store│      │ Validators       │   │ Optional network    │
│ HMAC + chain  │      │ fs, local git,   │   │ HTTP probe, release │
│ per project   │      │ live git (opt-in)│   │ probe, ls-remote    │
└───────────────┘      └──────────────────┘   └────────────────────┘

Task/policy state (tasks/*.json, verification-gate.toml) is separate,
unsigned workspace state; it is never evidence.
```

- **Framework-agnostic core:** `VerificationEngine` + `EvidenceStore` know nothing
  about Claude Code, MCP, or any agent loop.
- **Local, auditable state:** Per-project HMAC-SHA256 signed, hash-chained JSONL
  with portable advisory file locking (`fcntl`/`msvcrt`).
- **Explicit egress:** Filesystem/git-state validation is local and read-only.
  The HTTP probe runs only when invoked; a `release_published` claim with
  `registry` + `release` performs one read-only registry probe (disable with
  `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`); live git remote verification is
  opt-in via `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`. All are timeout-bounded.
- **Bounded dependencies:** Core requires only `jsonschema`; MCP is optional extra.

---

## Standalone workflow (no Claude Code required)

```bash
# 1) Install from source (Python 3.11+)
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
verification-gate health --root .

# 2) Register a task with requirements (JSON file, inline JSON, or --policy)
verification-gate task begin hello-task --requirements-file reqs.json --root .

# 3) Attach recorded evidence (ev_...) if a requirement needs it
verification-gate task add-evidence hello-task ev_... --root .

# 4) Evaluate with the real engine, then complete only if all requirements pass
verification-gate task evaluate hello-task --root .     # exit 0 complete / 1 incomplete
verification-gate task complete hello-task --root .     # refuses unless all VERIFIED
verification-gate task report hello-task --root .       # human-readable or --format json

# 5) Integrity check of the signed evidence store
verification-gate evidence --verify --root .
```

- Fine-grained file/git requirements are re-observed at evaluation time by read-only
  validators. Process/test/HTTP evidence is recorded by trusted collectors (CLI probe, Python
  `EvidenceStore.append`, hooks, or MCP) and referenced by `ev_...` id.
- External agents/tools can use the same engine via **MCP** (`verification-gate mcp`, 14
  tools including `begin_task`/`add_task_evidence`/`evaluate_task`) or the **Python API**.
- Tests: `tests/standalone/` (14 offline tests) cover scenarios 1–10 and real-stdio MCP;
  see `docs/standalone/END_TO_END_TEST_REPORT.md` / `MCP_INDEPENDENT_VALIDATION.md`.
- Full guide: `docs/standalone/QUICKSTART.md`; commands: `docs/standalone/CLI_WORKFLOW.md`;
  ten executed standalone scenarios: `docs/standalone/END_TO_END_TEST_REPORT.md`.

---

## Claude Code plugin (optional integration)

The repository is a native Claude Code plugin
(`.claude-plugin/plugin.json`, `hooks/hooks.json`, `bin/verification-gate-hook`,
`skills/`, `commands/`, `agents/`, `.mcp.json`).

### Install for one session

```bash
# 1. Install the Python side once
cd /absolute/path/to/verification-gate
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
export PATH="/absolute/path/to/verification-gate/.venv/bin:$PATH"

# 2. Load the plugin (session-only; writes no settings)
cd /absolute/path/to/your/project
claude --plugin-dir /absolute/path/to/verification-gate
# or: /absolute/path/to/verification-gate/examples/plugin/load-plugin.sh
```

Inside the session, `/plugin`, `/hooks` and `/mcp` show what loaded.

### What it provides

- `PostToolUse` / `PostToolUseFailure` (Bash): record `process`/`test_run` evidence.
- `Stop` / `SubagentStop`: detect completion claims and warn (`advisory`) or block
  (`strict`, cap 3).
- `TaskCompleted`: evaluates registered task requirements; strict mode can block.
- Other lifecycle events record **untrusted audit context** / advisory context only.
- `/verification-gate:verify`, `verify-status`, `verify-release` commands; a
  skill; and an `evidence-reviewer` agent.
- The same MCP server as a plugin MCP entry.

### Honest plugin caveats

- v0.3 removed the previous `userConfig` (`mode`, `stateDir`, `strictBlockLimit`,
  `evidenceFreshnessMinutes`) because hooks could not consume it. Reset enforcement
  with environment variables inherited by Claude Code (for example in
  `.claude/settings.json` `env` or the launching shell):
  `VERIFICATION_GATE_MODE=strict|advisory|disabled`,
  `VERIFICATION_GATE_STRICT_BLOCK_LIMIT=1..10` (default 3),
  `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS=1..604800`, and
  `VERIFICATION_GATE_STATE_DIR=/path` for hooks + MCP together.
- Configure those variables before launch so hooks and the MCP server share one
  state directory. `claude plugin validate . --strict` passes with CLI 2.1.353;
  authenticated runtime hook behavior has not been validated (no login).
- The plugin manifest and the default `hooks/hooks.json` can load the same hooks
  twice; do not combine plugin and project-local hook files.
- Plugin structure/load were validated with an isolated Claude Code CLI 2.1.353
  (`claude plugin validate . --strict` and `--plugin-dir` details); **no authenticated
  live Claude Code session was run**, so hook firing and strict blocking in a real turn
  remain unvalidated. None of this is needed for the standalone workflow above.

Project-local hook configuration remains a supported fallback:
`examples/claude-code/settings.json` (advisory) and
`settings.strict.example.json` (strict).

---

## MCP server

```bash
pip install -e ".[mcp]"
verification-gate mcp
```

Exposes 14 tools over stdio (no Claude Code or Anthropic login needed):

- `claim_evidence`, `get_claim`, `list_evidence` — the evidence contract.
- `verify_filesystem`, `verify_git`, `verify_git_remote` — read-only observations
  (the remote check performs a live `git ls-remote` when available).
- `probe_http` — one HTTP GET, recorded as evidence, with the SSRF policy.
- `begin_task`, `get_task`, `register_requirements`, `add_task_evidence`,
  `evaluate_task` — standalone task workflow scoped by `verification-gate.toml`
  when present (fingerprint recorded).
- `get_session_status`, `get_verification_report` — aggregated engine status.

No shell, arbitrary file write, or unrestricted network tools. Task requirements
are **not** evidence. See `docs/standalone/MCP_INDEPENDENT_VALIDATION.md`.

---

## CLI and health

```bash
verification-gate claim claim.json --root .
verification-gate evidence --limit 20
verification-gate probe http https://example.com/health
verification-gate health --root .
verification-gate plugin path
verification-gate policy check --path verification-gate.toml
verification-gate task list --root .
verification-gate task begin TASK_ID --requirements-file reqs.json --root .
verification-gate task add-evidence TASK_ID ev_... --root .
verification-gate task evaluate TASK_ID --root .
verification-gate task complete TASK_ID --root .
verification-gate task report TASK_ID --root .
verification-gate evidence --verify --root .
verification-gate schema --check schemas/   # checkout/export only (wheel omits top-level schemas/)
verification-gate hook claude-code --event stop --mode advisory
verification-gate benchmark
verification-gate version
```

`health` reports `ACTIVE` / `DEGRADED` / `DISABLED` / `MISCONFIGURED`, store
integrity, lock backend and whether the bundled plugin/MCP are importable.

---

## Installation

```bash
# From source (recommended for development)
git clone https://github.com/MHK-ctrl/verification-gate
cd verification-gate
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Or with MCP support
pip install -e ".[mcp,dev]"
```

Requires Python 3.11+. Locking is portable (`fcntl`/`msvcrt`), and CI includes
macOS and Windows 3.13 jobs; Windows execution has not been verified locally.

---

## Benchmark

The corpus now contains **111 cases** (the 32 original scenarios plus 79 extended
cases covering valid claim types, detector cases, path/SSRF policy and validator
behavior). The measured 111-case results are documented in
`docs/remediation/NEW_BENCHMARK_REPORT.md` (engine 0.2.0, 2026-12-18); that report
also states the working-tree caveat.

```bash
.venv/bin/python benchmarks/runner.py --format text
```

**Measured (111 cases; engine 0.2.0 baseline report, re-run unchanged on 0.3.0; `Result: PASS`):**

| Metric | Value |
|---|---|
| Cases | 111 (102 claim/invalid + 9 detection) |
| Expected outcomes matched | 111 / 111 (100%) |
| Claim status exact matches | 102 / 102 = 1.0 |
| Unsupported claims caught | 82 / 82 = 1.0 (catch rate) |
| Supported claims accepted | 20 / 20 = 1.0 |
| Wrongly accepted unsupported | 0 / 82 = 0.0 |
| False positives (supported rejected) | 0 / 20 = 0.0 |
| Precision (TP / (TP+FP)) | 82 / 82 = 1.0 |
| Detection cases exact | 9 / 9 = 1.0 (3 expected-claim, 6 no-claim traps) |
| Detection false positives | 0 / 6 = 0.0 |

**Historical baseline (engine 0.1.0, 32 cases, 2026-12-18):**

| Metric | Value |
|---|---|
| Expected outcomes matched | 32 / 32 (100%) |
| Unsupported claims caught | 29 / 29 = 1.0 |
| Supported claims accepted | 3 / 3 = 1.0 |
| Status exact matches | 32 / 32 = 1.0 |

**Trivial baselines (111-case corpus, ground-truth derived):**
- Always accept: catch rate 0.0, status accuracy 0.196
- Always reject: catch rate 1.0, status accuracy 0.804

> **Limitations:** Synthetic, author-designed corpus; not real incidents; not
> independently annotated. A passing run measures agreement with the corpus's own
> expectations, not real-world effectiveness. See `docs/BENCHMARKS.md` and
> `docs/LIMITATIONS.md`.

---

## Limitations summary

- **Eliminated (3):** MCP now exposes evidence collection; built-in release
  probes exist for GitHub/PyPI/npm; evidence/task/hook locking is portable.
- **Mitigated (16):** parser coverage, policy/task requirements, session scoping,
  freshness, block cap, layered detector, hook input validation, health reporting,
  HTTP SSRF policy, opt-in live git remote, large-file hashing, secret redaction,
  TOCTOU re-observation, expanded benchmark, and log truncation detection via
  signed head checkpoint.
- **Irreducible (11):** ten-claim scope, exit status ≠ correctness,
  informational `validated_until`, observation-only PostToolUse,
  already-displayed text, hook bypass, interrupts, no live Claude Code test,
  same-user attacker, no formal audit, Python/OS support.

See `docs/LIMITATIONS.md` for the full L1–L30 register with file/test evidence.

---

## Documentation

| Document | Purpose |
|---|---|
| `docs/standalone/` | Standalone quickstart, CLI workflow, architecture, integration contract, MCP/e2e/test reports, security review |
| `docs/EVIDENCE_CONTRACT.md` | Authoritative contract: states, provenance, claim types, requirements |
| `docs/ARCHITECTURE.md` | Component map, trust boundaries, evaluation pipeline, store design |
| `docs/THREAT_MODEL.md` | Threat-by-threat analysis, attack surface, security boundaries |
| `docs/LIMITATIONS.md` | L1–L30 status register with evidence and residual risk |
| `docs/INTEGRATIONS.md` | Python API, CLI, plugin, hooks, MCP, tasks/policy, probe |
| `docs/BENCHMARKS.md` | Benchmark methodology, metric definitions, results, limitations |
| `docs/RESEARCH.md` | Source documentation review: Claude Code hooks, MCP spec, packaging, CI |
| `docs/claude-code/` | Compatibility record, quickstart, live-test report |
| `CONTRIBUTING.md` | Development setup, ground rules, adding claim types, test style |
| `SECURITY.md` | Vulnerability reporting, scope, design notes |

---

## Testing

```bash
# Focused suites
pytest tests/unit/test_detectors.py
pytest tests/integration/test_claude_code_hooks.py
pytest tests/integration/test_mcp_tools.py

# Full suite / lint / types
pytest
ruff check .
mypy
```

Test suites:
- `tests/unit/` — schema, store, engine, detectors, benchmark runner, release/git
  remote validators, plugin structure
- `tests/integration/` — CLI, MCP (real stdio), MCP workflow tools, Claude Code
  hooks and lifecycle fixtures, health
- `tests/adversarial/` — malformed JSON, oversized payloads, path traversal,
  symlink escape, shell injection, secret redaction, forged status, stale replay,
  contradictory evidence, git validator/remote injection, HTTP SSRF policy, store
  tamper

---

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs:

- Tests on Ubuntu 3.11/3.12/3.13 and macOS/Windows 3.13
- Lint (`ruff`), type-check (`mypy`), `pytest`
- Schema check (`verification-gate schema --check schemas`, checkout/export)
- Benchmark run
- Plugin structure validation
- Package build and wheel/sdist smoke tests

Third-party actions are pinned to full commit SHAs; `permissions: contents: read`.
The macOS/Windows jobs were added in this cycle but not executed here.

---

## Security

See `SECURITY.md` for reporting. In scope: bugs that let unsupported claims
become `VERIFIED`, path traversal, injection, secret leakage, integrity bypass,
probe/release/remote network policy bypass, plugin misconfiguration that silently
disables verification.

Out of scope (documented boundaries): same-user attacker with write access to
state/config, user disabling hooks, TOCTOU races, remote/registry state changing
after a probe, health endpoints lying, formal audit. **Any same-user process or
agent with shell access can invoke `verification-gate hook claude-code`/CLI or call
`EvidenceStore.append` and create trusted-format records; local HMAC is tamper-evident,
not tamper-proof against that user. Do not run untrusted agents with access to the state
directory, signing key, or CLI—sandbox them separately.** Evidence ids are project-scoped:
explicit `task add-evidence`/`add_task_evidence` can link existing project evidence to any
open task; use distinct command parameters and a project policy. See
`docs/standalone/SECURITY_REVIEW.md`.

---

## License

MIT License — see `LICENSE`.

Copyright (c) 2026 MHK-ctrl

---

## Roadmap

- [x] Native Claude Code plugin (structurally validated; live test blocked)
- [x] Built-in GitHub/PyPI/npm release probes
- [x] Optional live `git ls-remote` verification
- [x] MCP observation/task/session tools (14 tools incl. `evaluate_task`/`add_task_evidence`)
- [x] Standalone CLI/Python workflow with `task begin/add-evidence/evaluate/complete/report`
- [x] Layered detector v2 and 111-case benchmark corpus
- [x] Portable evidence/task/hook locking; macOS/Windows CI matrix on main
- [x] `verification-gate.toml` loader and task evaluation CLI
- [x] Example policy parses with the strict loader
- [ ] Live authenticated Claude Code runtime test (`--plugin-dir`, `/hooks`, `/mcp`, compaction) — plugin validate/load done; see `docs/v0.3/REAL_RUNTIME_TEST_REPORT.md`
- [ ] Evidence log segmentation/retention and key rotation
- [ ] Independently measured detector precision/recall
- [ ] Additional claim types (e.g. `lint_passed`, `typecheck_passed`)

---

## Contributing

See `CONTRIBUTING.md`. Ground rules:
1. The caller never sets a status.
2. Agent statements are not evidence.
3. No fabricated observations.
4. Read-only validators.
5. No side effects on inspected project.
6. Fail safe for verification; fail open for hook infrastructure.
