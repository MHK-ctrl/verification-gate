# verification-gate

**An evidence contract for AI agent completion claims.**

`verification-gate` is a verification layer that checks whether the evidence
recorded for an AI coding agent's completion claim actually supports that claim.
Statuses are computed by the engine (`VERIFIED`, `PARTIAL`, `UNVERIFIED`,
`CONTRADICTED`, `STALE`); an agent cannot assign them to itself.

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

```bash
# 1. Install
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. Record evidence (simulated tool execution)
verification-gate evidence --root . --type process \
  --details '{"command":"pytest -q","completion":"completed","exit_code":0,"background":false}'

# 3. Submit a claim referencing that evidence
cat > claim.json <<'EOF'
{
  "schema_version": "1.0",
  "claim_type": "command_succeeded",
  "subject": "test-suite",
  "requested_assertion": "pytest completed successfully",
  "parameters": {"command": "pytest -q"},
  "evidence": [{"evidence_ref": "ev_abc123..."}]
}
EOF
verification-gate claim --input claim.json --root .
# → {"status": "VERIFIED", "supported": true, "reason": "..."}
```

If the evidence showed `exit_code: 1` or `completion: "timed_out"`, the same
claim would return `CONTRADICTED`.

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
  `independent_validator` (read-only validators, HTTP probe) can satisfy requirements.
- `agent_reported` and `conversation_summary` provenance are ignored.
- Evidence types `agent_assertion` and `context_summary` are always ignored.
- Freshness is enforced via `max_evidence_age_seconds` and `expires_at`.

### 3. Independent validation
For filesystem and git claims, the engine **re-observes current state** at
evaluation time (validators are read-only, fixed-argv, contained paths).
Recorded evidence covers what validators cannot see (HTTP, process completion,
deployment, push invocation).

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
| `git_changes_pushed` | Push confirmed **and** local tracking ref matches local branch |
| `http_endpoint_ok` | HTTP GET completed, 2xx status, response complete |
| `deployment_healthy` | Deploy leg completed **and** health check passed |
| `release_published` | Trusted integrator recorded `publication` with status `published`/`released`/`live` |

---

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Agent     │     │    CLI      │     │ MCP Client  │
│  (claims)   │     │  (validate) │     │ (claim_ev)  │
└──────┬──────┘     └──────┬──────┘     └──────┬──────┘
       │                   │                   │
       ▼                   ▼                   ▼
┌─────────────────────────────────────────────────────────┐
│                 VerificationEngine                       │
│  Schema validation → Scope/params → Evidence resolution │
│  → Validators (fresh) → Requirements → Status            │
└──────────────────────────┬──────────────────────────────┘
                           │
       ┌───────────────────┼───────────────────┐
       ▼                   ▼                   ▼
┌──────────────┐    ┌──────────────┐    ┌──────────────┐
│  File Store  │    │  Validators  │    │  Collectors  │
│  (HMAC +     │    │  (read-only) │    │  (hooks,     │
│   hash chain)│    │  fs, git     │    │   probe)     │
└──────────────┘    └──────────────┘    └──────────────┘
```

- **Framework-agnostic core:** `VerificationEngine` + `EvidenceStore` know nothing
  about Claude Code, MCP, or any agent loop.
- **Local, auditable state:** Per-project HMAC-SHA256 signed, hash-chained JSONL
  with `fcntl.flock` locking.
- **Bounded dependencies:** Core requires only `jsonschema`; MCP is optional extra.
- **No network from core/validators:** All I/O is explicit (CLI probe, MCP client).

---

## Integrations

### Claude Code hooks
Project-local, no global config edits. Three modes:

| Mode | Behavior |
|---|---|
| `advisory` | Records evidence; warns via `systemMessage` at `Stop`/`SubagentStop` |
| `strict` | Blocks unsupported claims at `Stop`/`SubagentStop` (cap: 3 consecutive) |
| `disabled` | No-op |

```bash
# In your project:
mkdir -p .claude
cp /path/to/verification-gate/examples/claude-code/settings.json .claude/settings.json
# For strict mode: cp settings.strict.example.json .claude/settings.json
```

See `examples/claude-code/README.md` for full details and `docs/INTEGRATIONS.md`.

### MCP server
```bash
pip install -e ".[mcp]"
verification-gate mcp
```

Exposes three tools over stdio:
- `claim_evidence` — submit a claim (same engine as CLI)
- `get_claim` — read a persisted assessment
- `list_evidence` — safe summaries of recent evidence

No shell, filesystem-write, or network tools. See `docs/INTEGRATIONS.md`.

### Python API
```python
from verification_gate import VerificationEngine, EvidenceStore
from pathlib import Path

engine = VerificationEngine(EvidenceStore(project_root=Path.cwd()))
assessment = engine.claim_evidence({...})
```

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

Requires Python 3.11+.

---

## Benchmark

The benchmark corpus consists of **32 reconstructed synthetic scenarios** (not
real incident transcripts), covering timeouts, killed processes, non-zero exits,
partial output, unfinished tests, failing tests misinterpreted, staged-not-committed,
commit-not-pushed, rejected pushes, unconfirmed deployments, failed health checks,
HTTP timeouts, error-as-success, hash mismatches, missing files, directory-as-file,
stale evidence, wrong-session evidence, compacted-summary-only, agent-assertion-only,
missing test counts, contradictory evidence, recorded-success-vs-validator,
output-does-not-prove-operation, remote-state-without-verification, wrong-branch,
stale-reuse, forged-status, and three positive controls.

```bash
python benchmarks/runner.py --format text
```

**Measured results (engine 0.1.0, 2026-12-18):**

| Metric | Value |
|---|---|
| Cases | 32 |
| Expected outcomes matched | 32 / 32 (100%) |
| Unsupported claims caught | 29 / 29 = 1.0 (catch rate) |
| Supported claims accepted | 3 / 3 = 1.0 |
| False positives | 0 / 3 = 0.0 |
| Precision (TP / (TP+FP)) | 29 / 29 = 1.0 |
| Status exact matches | 32 / 32 = 1.0 |

**Trivial baselines (for context):**
- Always accept: catch rate 0.0, status accuracy 0.094
- Always reject: catch rate 1.0, status accuracy 0.906

> **Limitations:** Synthetic, author-designed, small corpus (29 unsupported / 3
> supported). Not a random sample, not independently annotated, not a field study.
> See `docs/BENCHMARKS.md` and `docs/LIMITATIONS.md`.

---

## Documentation

| Document | Purpose |
|---|---|
| `docs/EVIDENCE_CONTRACT.md` | Authoritative contract: states, provenance, claim types, requirements |
| `docs/ARCHITECTURE.md` | Component map, trust boundaries, evaluation pipeline, store design |
| `docs/THREAT_MODEL.md` | Threat-by-threat analysis, attack surface, security boundaries |
| `docs/LIMITATIONS.md` | What the gate does not do; integration-specific limits |
| `docs/INTEGRATIONS.md` | Python API, CLI, Claude Code hooks, MCP server, HTTP probe |
| `docs/BENCHMARKS.md` | Benchmark methodology, metric definitions, results, limitations |
| `docs/RESEARCH.md` | Source documentation review: Claude Code hooks, MCP spec, packaging, CI |
| `CONTRIBUTING.md` | Development setup, ground rules, adding claim types, test style |
| `SECURITY.md` | Vulnerability reporting, scope, design notes |

---

## Testing

```bash
# Run all tests
pytest

# Lint
ruff check .

# Type-check
mypy
```

Test suites:
- `tests/unit/` — schema, store, engine, benchmark runner, detectors
- `tests/integration/` — CLI, MCP (real stdio), Claude Code hook fixtures
- `tests/adversarial/` — malformed JSON, oversized payloads, path traversal,
  symlink escape, shell injection, secret redaction, forged status, stale replay,
  contradictory evidence, git validator injection, store tamper

---

## CI

GitHub Actions workflow (`.github/workflows/ci.yml`) tests Python 3.11/3.12/3.13:

- Lint (`ruff`), type-check (`mypy`), tests (`pytest`)
- Schema validation (generated schemas match checked-in files)
- Benchmark run
- Package build (`python -m build`) + wheel/sdist smoke test in clean venvs

Third-party actions pinned to full commit SHAs; `permissions: contents: read`.

---

## Security

See `SECURITY.md` for reporting. In scope: bugs that let unsupported claims
become `VERIFIED`, path traversal, injection, secret leakage, integrity bypass.

Out of scope (documented boundaries): same-user attacker with write access to
state directory, user disabling hooks, TOCTOU races, remote git state changes,
health endpoint lying, Windows (POSIX only), formal audit.

---

## License

MIT License — see `LICENSE`.

Copyright (c) 2026 MHK-ctrl

---

## Roadmap

- [ ] Additional claim types (e.g., `lint_passed`, `typecheck_passed`)
- [ ] Evidence log pruning / rotation
- [ ] Windows support (portable locking)
- [ ] More test framework parsers
- [ ] Remote git probe (optional, explicit)
- [ ] Release registry probes (PyPI, GitHub Releases, etc.)

---

## Contributing

See `CONTRIBUTING.md`. Ground rules:
1. The caller never sets a status.
2. Agent statements are not evidence.
3. No fabricated observations.
4. Read-only validators.
5. No side effects on inspected project.
6. Fail safe for verification; fail open for hook infrastructure.