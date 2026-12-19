---
name: verification-gate
description: Evidence-first verification for AI agent completion claims. Use this skill to learn how to properly verify your work with verification-gate.
---

# Verification Gate Skill

This skill teaches you how to use **verification-gate** to ensure your completion claims are backed by actual evidence.

## The Core Principle

> **A successful-sounding statement is not evidence of success.**

verification-gate evaluates your claims against independently observed evidence and computes one of five states:
- **`VERIFIED`** — Every requirement satisfied by fresh, trusted evidence
- **`PARTIAL`** — Something observed, but not everything needed
- **`UNVERIFIED`** — No trusted evidence exists for this claim
- **`CONTRADICTED`** — Fresh evidence shows the claim is false
- **`STALE`** — Evidence exists but is too old; re-observation required

**You never assign a status** — the engine computes it from evidence.

---

## When to Verify

Use verification **before** you report completion on any of these operations:

| Operation | Claim Type | When to Call |
|---|---|---|
| Running tests | `tests_passed` | After test command completes |
| Building/deploying | `command_succeeded`, `deployment_healthy` | After command finishes |
| File operations | `file_exists`, `file_hash_matches` | After creating/modifying files |
| Git operations | `git_changes_committed`, `git_changes_pushed` | After commit/push |
| HTTP health checks | `http_endpoint_ok` | After probe completes |
| Publishing releases | `release_published` | After publish command |

---

## How to Collect Evidence

The hook adapter **automatically collects evidence** from your tool usage:

- **PostToolUse** (Bash): Records command, exit code, test counts, output hashes
- **PostToolUseFailure** (Bash): Records timeouts, non-zero exits, interruptions
- **PostToolBatch**: Reconciles parallel tool results
- **SessionStart**: Initializes session state

You don't need to manually record most evidence — it happens automatically.

---

## How to Submit a Claim

When you're ready to report completion, call the `claim_evidence` MCP tool:

```json
{
  "schema_version": "1.0",
  "claim_type": "tests_passed",
  "subject": "unit-tests",
  "requested_assertion": "All unit tests passed",
  "parameters": {
    "command": "pytest -q",
    "framework": "pytest"
  },
  "evidence": [
    { "evidence_ref": "ev_abc123..." }
  ]
}
```

Or use the CLI command:
```bash
verification-gate claim --input claim.json
```

### Claim Types and Parameters

| Claim Type | Required Parameters | Evidence Needed |
|---|---|---|
| `command_succeeded` | `command` (optional) | Process completed, exit code 0 |
| `tests_passed` | `command` (optional), `framework` (optional) | Test run completed, exit 0, all passed, complete counts |
| `file_exists` | `path` (or `scope.target`) | File exists, is regular file |
| `file_hash_matches` | `path`, `sha256` | File exists, SHA-256 matches |
| `git_commit_exists` | `commit` (7-64 hex), `repo` (optional) | Commit object exists |
| `git_changes_committed` | `repo` (optional), `commit` (optional) | Worktree clean, commit on branch |
| `git_changes_pushed` | `remote` (default "origin"), `branch` (optional), `repo` (optional) | Push confirmed, tracking ref matches |
| `http_endpoint_ok` | `url` | GET completed, 2xx status, response complete |
| `deployment_healthy` | `url`, `deploy_command` (optional), `environment` (optional) | Deploy completed + health check passed |
| `release_published` | `registry` (optional), `release` (optional) | Publication record with status published/released/live |

---

## Interpreting Results

The engine returns a structured assessment:

```json
{
  "claim_id": "claim_abc123...",
  "status": "VERIFIED",
  "supported": true,
  "allowed_to_claim": true,
  "reason": "Test run ev_xyz completed with exit code 0: 42 passed, 0 failed, 42 collected.",
  "requirements": {
    "test_run_completed": "satisfied",
    "zero_exit_code": "satisfied",
    "all_tests_passed_with_complete_counts": "satisfied"
  },
  "missing_evidence": [],
  "evidence_considered": [...]
}
```

### Status Meanings

| Status | Can Claim Success? | Action |
|---|---|---|
| `VERIFIED` | ✅ Yes | Report completion confidently |
| `PARTIAL` | ❌ No | Report what *was* verified; note what's missing |
| `UNVERIFIED` | ❌ No | Don't claim success; gather more evidence |
| `CONTRADICTED` | ❌ No | Evidence shows claim is false; investigate |
| `STALE` | ❌ No | Re-run operations; evidence too old |

---

## Common Patterns

### Running Tests
```bash
# 1. Run tests (evidence auto-collected)
pytest -q

# 2. If tests pass, claim verification
# The hook adapter will have recorded the test run
# Call claim_evidence with the evidence_ref from the hook's additionalContext
```

### Deploying
```bash
# 1. Run deployment
./deploy.sh production

# 2. Probe health endpoint
verification-gate probe http https://app.example.com/health

# 3. Claim deployment health
# Include both deploy evidence and health check evidence
```

### Git Push
```bash
# 1. Push changes
git push origin main

# 2. Claim push verification
# The hook records the push; engine checks local tracking ref
# For stronger verification, the engine can also run git ls-remote
```

---

## Handling Incomplete Evidence

If your claim returns `PARTIAL` or `UNVERIFIED`:

1. **Check `missing_evidence`** — tells you what's needed
2. **Check `ignored_evidence`** — tells you what was rejected (inline evidence, wrong session, etc.)
3. **Re-run the operation** — if it was interrupted or incomplete
4. **Collect fresh evidence** — if evidence is stale
5. **Use the right claim type** — don't stretch a claim type to fit

---

## Strict Mode

If the project uses **strict mode** (configured in plugin settings):

- Unsupported claims at `Stop`/`SubagentStop` will **block** your turn
- You'll see a `decision: "block"` with a reason
- You must either:
  - Submit evidence via `claim_evidence`
  - Retract/correct the claim
- After 3 consecutive blocks (configurable), the turn is allowed with a warning

---

## MCP Tools Available

| Tool | Purpose |
|---|---|
| `claim_evidence(submission)` | Submit a claim for verification |
| `get_claim(claim_id)` | Retrieve a previous assessment |
| `list_evidence(limit, session_id)` | List recent evidence summaries |
| `verify_filesystem(path, sha256?)` | Quick filesystem check |
| `verify_git(repo, commit?)` | Quick git state check |
| `verify_git_remote(remote, branch)` | Check remote tracking state |
| `probe_http(url)` | HTTP health probe |
| `begin_task(task_id, requirements)` | Start a verified task |
| `get_task(task_id)` | Get task verification status |
| `register_requirements(task_id, requirements)` | Register task requirements |
| `get_session_status()` | Current session verification summary |
| `get_verification_report()` | Full verification report |

---

## Commands

| Command | Description |
|---|---|
| `/verification-gate:verify` | Submit a completion claim |
| `/verification-gate:verify-status` | Check recent verification status |
| `/verification-gate:verify-release` | Verify a release publication |

---

## Configuration

The plugin accepts these user settings (via `/plugin configure` or `claude plugin install --config`):

| Setting | Default | Description |
|---|---|---|
| `mode` | `advisory` | `advisory` \| `strict` \| `disabled` |
| `stateDir` | (default) | Override evidence store location |
| `strictBlockLimit` | `3` | Max consecutive blocks in strict mode |
| `evidenceFreshnessMinutes` | `10` | Default evidence freshness window |

---

## Key Rules to Remember

1. **Never claim `VERIFIED` yourself** — the engine computes it
2. **Inline evidence is ignored** — only stored evidence counts
3. **Agent assertions are not evidence** — your statements don't verify claims
4. **Evidence must be fresh** — default 10 minutes, configurable per claim
5. **Scope matters** — evidence from other sessions doesn't verify this claim
6. **Validators re-observe** — file/git claims check current state at evaluation time
7. **Failed operations ≠ success** — a timeout or non-zero exit contradicts success claims

---

## Troubleshooting

| Issue | Solution |
|---|---|
| "No evidence found" | Run the operation first; hooks collect evidence automatically |
| "Evidence stale" | Re-run the operation; freshness window expired |
| "Claim rejected: schema error" | Check claim format; `status` field is forbidden |
| "Strict mode blocking" | Submit evidence via `claim_evidence` or correct the claim |
| "MCP tool not found" | Ensure plugin is enabled and MCP server loaded (`/mcp`) |

---

## Learn More

- **Documentation**: https://github.com/MHK-ctrl/verification-gate
- **Evidence Contract**: `docs/EVIDENCE_CONTRACT.md`
- **Architecture**: `docs/ARCHITECTURE.md`
- **Limitations**: `docs/LIMITATIONS.md`