# LinkedIn Launch Announcement — DRAFT

**Exact post content for approval:**

---

Just published `verification-gate` — an open-source evidence contract for AI agent completion claims.

## The problem

AI coding agents (Claude Code, etc.) frequently present tasks as "completed," "tested," "deployed," or "verified" when the actual evidence doesn't support those claims. A test command times out but the agent says "tests passed." A local commit exists but the agent says "changes pushed." A deployment command runs but the health endpoint returns 500.

These aren't just wording issues — they lead to broken releases, false confidence in security fixes, and production incidents.

## The approach

`verification-gate` introduces an explicit contract: **a successful-sounding statement is not evidence of success.**

The engine evaluates claims against trusted, fresh evidence and computes one of five states:
- `VERIFIED` — every requirement satisfied by independent observation
- `PARTIAL` — something observed, but not everything needed
- `UNVERIFIED` — no trusted evidence exists
- `CONTRADICTED` — fresh evidence shows the claim is false
- `STALE` — evidence exists but is too old; re-observation required

**The agent never supplies a status** — the engine computes it from evidence.

## What's implemented

- **Core engine** — framework-agnostic, 10 claim types (`command_succeeded`, `tests_passed`, `file_exists`, `file_hash_matches`, `git_commit_exists`, `git_changes_committed`, `git_changes_pushed`, `http_endpoint_ok`, `deployment_healthy`, `release_published`)
- **Evidence store** — HMAC-SHA256 signed, hash-chained JSONL per project, integrity-checked on every load
- **Read-only validators** — filesystem (path containment, symlink refusal) and git (fixed argv, sanitized env, no network)
- **Claude Code hooks** — `PostToolUse`/`PostToolUseFailure` collectors + `Stop`/`SubagentStop` enforcement (advisory/strict/disabled modes)
- **MCP server** — stdio transport, exposes `claim_evidence`, `get_claim`, `list_evidence` (no shell/fs/network tools)
- **CLI** — `validate`, `claim`, `inspect`, `evidence`, `probe http`, `hook`, `mcp`, `schema`, `benchmark`, `version`
- **Benchmark** — 32 reconstructed synthetic scenarios, reproducible runner, explicit metrics (catch rate 1.0, precision 1.0 on this corpus)
- **Documentation** — evidence contract, architecture, threat model, limitations, integrations, benchmarks

## Honest limitations

- Synthetic benchmark (32 author-designed cases, not real incidents) — demonstrates internal consistency, not field accuracy
- No live Claude Code runtime in dev environment — adapter tested against documented hook fixtures
- `git_changes_pushed` checks local tracking refs, not the live remote
- No built-in release registry probe — `release_published` needs a trusted integrator
- POSIX only (fcntl.flock), no Windows support yet
- Same-user attacker with write access to state directory can rewrite logs/key

## Get started

```bash
git clone https://github.com/MHK-ctrl/verification-gate
cd verification-gate
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
verification-gate version
```

Repo: **https://github.com/MHK-ctrl/verification-gate**

Feedback, issues, and contributions welcome. This is early (0.1.0, pre-1.0) — the contract and API may evolve.

---

#AIAgents #Verification #EvidenceBased #ClaudeCode #MCP #Python #OpenSource #DeveloperTools #Reliability