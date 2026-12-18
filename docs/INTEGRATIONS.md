# Integrations

This document describes how to integrate `verification-gate` with agent frameworks
and tools. The core engine is framework-agnostic; each integration is an adapter
around the same `VerificationEngine` and `EvidenceStore`.

## 1. Python API (core)

```python
from verification_gate import VerificationEngine, EvidenceStore
from pathlib import Path

# Initialize with project root
store = EvidenceStore(project_root=Path("/path/to/project"))
engine = VerificationEngine(store)

# Submit a claim with evidence references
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

Integrators that observe tool execution (e.g., a custom agent loop) should record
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
- Use `provenance="independent_validator"` for independent checks (e.g., HTTP probe).
- Never use `provenance="agent_reported"` or `conversation_summary` for evidence
  intended to verify claims — those are ignored.
- Record typed `details` objects (not raw logs).
- Apply `verification_gate.evidence.redact_secrets` on command text.
- Stay within size caps: `details` ≤ 40 keys, command ≤ 2000 chars.

## 2. Command-line interface

Install in a virtual environment or via pipx:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"   # or: pip install verification-gate
```

### 2.1 Commands

```bash
# Validate a claim submission JSON without evaluating
verification-gate validate --input claim.json

# Submit a claim (requires evidence in store)
verification-gate claim --input claim.json --root /path/to/project

# Inspect a persisted assessment
verification-gate inspect claim_abc123... --root /path/to/project

# List recent evidence
verification-gate evidence --root /path/to/project --limit 20

# Probe an HTTP endpoint and record evidence
verification-gate probe http https://example.com/health --root /path/to/project

# Run the hook adapter for Claude Code (see §3)
verification-gate hook claude-code --mode advisory

# Run the MCP stdio server (see §4)
verification-gate mcp

# Generate JSON Schema files
verification-gate schema --output schemas/

# Run the benchmark suite
verification-gate benchmark

# Version
verification-gate version
```

### 2.2 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success / claim `VERIFIED` / assessment found |
| 1 | Valid but negative (`PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`) or not found |
| 2 | Invalid input / usage / schema validation error |
| 3 | Internal / store error (integrity failure, key missing, I/O) |

Machine-readable JSON goes to stdout; diagnostics go to stderr.

### 2.3 Environment variables

| Variable | Purpose |
|---|---|
| `VERIFICATION_GATE_STATE_DIR` | Override state directory (default `~/.local/state/verification-gate` or `$XDG_STATE_HOME/verification-gate`) |
| `VERIFICATION_GATE_DEBUG=1` | Print tracebacks on stderr for hook/CLI errors |

## 3. Claude Code hooks

### 3.1 Quick start

1. Install the package where hooks will run:

```bash
cd /path/to/verification-gate
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

2. Copy the example configuration into **your project's** `.claude/settings.json`:

```bash
mkdir -p /your/project/.claude
cp /path/to/verification-gate/examples/claude-code/settings.json /your/project/.claude/settings.json
```

If `.claude/settings.json` already exists, merge the `hooks` object by hand.
To enable enforcement, start from `settings.strict.example.json` instead.

3. Restart Claude Code (or open `/hooks` in the session).

### 3.2 Configuration modes

| Mode | `PostToolUse` / `PostToolUseFailure` | `Stop` / `SubagentStop` |
|---|---|---|
| `advisory` (default) | Record evidence; return `additionalContext` with evidence ID | Print `systemMessage` warning; **never blocks** |
| `strict` | Same as advisory | Block unsupported claims with `{"decision":"block","reason":...}`; local cap (default 3) then allow with warning |
| `disabled` | No-op: stdin not read, nothing stored/printed | No-op |

The CLI flag `--mode` is primary (`verification-gate hook claude-code --mode advisory`).

### 3.3 Events used and why

| Event | Purpose |
|---|---|
| `PostToolUse` (matcher `Bash`) | Observe successful Bash calls; record `process`/`test_run` evidence; return evidence ID via `additionalContext` |
| `PostToolUseFailure` (matcher `Bash`) | Observe failed/started-executing Bash calls; record completion/exit status; parse test counts from error text |
| `Stop` | When main agent finishes: scan `last_assistant_message` for completion claims; evaluate against session evidence |
| `SubagentStop` | Same for subagent completion; per-(session, agent) block counter |

**Deliberately not used:**
- `MessageDisplay` — display-only, cannot block
- `SessionEnd` — runs after session ends, no decision control
- `PreToolUse` — could block tool execution (out of scope)
- `PostToolBatch` — batch-level, not needed for evidence capture

### 3.4 What is enforced (strict mode only)

When Claude attempts to end a turn (`Stop`) or a subagent ends (`SubagentStop`)
and the final message contains a **detected** completion claim whose assessment
is not `VERIFIED`, the hook returns:

```json
{
  "decision": "block",
  "reason": "Claim 'tests passed' is PARTIAL: test run started but never finished (ev_abc123). Record evidence and call claim_evidence, or retract the claim."
}
```

Claude Code keeps working, shows the reason, and asks the agent to submit
evidence or correct the claim.

**Limits you must know:**
- `PostToolUse` / `PostToolUseFailure` are **observation-only** — they cannot
  block, undo, or edit the completed tool call.
- Text already streamed to the user cannot be retracted.
- Enforcement happens only when Claude attempts to *stop*.
- Consecutive blocks capped at 3 per `(session_id, agent_id, event)`; then
  allowed with warning (Claude Code also caps at 8).
- Detector is narrow: negations, conditionals, code-fenced text, and paraphrases
  are often missed (false negatives by design).
- Claims about operations outside the ten claim types are not evaluated.
- Hooks can be disabled by the user at any time.

### 3.5 State and privacy

- Evidence lives in per-project namespace under
  `~/.local/state/verification-gate/projects/<project_id>/`
  (or `$VERIFICATION_GATE_STATE_DIR`).
- Stored observations contain only redacted/truncated command, completion/exit
  status, SHA-256 hashes and byte counts of stdout/stderr, parsed test counts,
  and the strict-mode block counter. **Raw output and secrets are never written.**
- Fail-open: malformed JSON, oversized input (>2 MiB), unknown modes, or
  internal errors → stderr diagnostic, exit 0, no stdout.

## 4. MCP server

### 4.1 Install and run

```bash
pip install -e ".[mcp]"   # or: pip install "verification-gate[mcp]"
verification-gate mcp
```

### 4.2 Client configuration

For an MCP client (e.g., a compatible agent), configure stdio transport:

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

The server uses the same project namespace and engine as the CLI and hooks.

### 4.3 Exposed tools

| Tool | Description |
|---|---|
| `claim_evidence(submission)` | Submit a claim; same validation and engine as CLI/Python. Returns assessment. |
| `get_claim(claim_id)` | Read a persisted assessment from the signed log. |
| `list_evidence(limit?, session_id?)` | Safe summaries of recent evidence (IDs, type, provenance, time, command/path/URL summary). Never raw output. |

**No shell, filesystem-write, or network tools are exposed.** Standard output is
reserved for the MCP protocol; diagnostics go to stderr.

## 5. HTTP probe (CLI-only)

```bash
verification-gate probe http https://api.example.com/health --root /path/to/project
```

Records an `http` evidence record with:
- `url`, `method` (`GET`), `status_code`, `completion`, `request_completed`,
  `response_complete`, `content_type`, `response_bytes`, `body_sha256`, `error`

**Limits:** http/https only; no embedded credentials; no redirect following;
30s timeout; 4 MiB body cap; body never stored (only hash + byte count for
complete responses). Not exposed as an MCP tool because it performs network
requests.

## 6. Adding a new integration

To integrate with another agent framework:

1. Call `VerificationEngine.claim_evidence()` or the MCP server from the
   framework's post-tool / stop handlers.
2. Record evidence through `EvidenceStore.append()` with honest provenance.
3. Only the adapter code is framework-specific; the engine and store are shared.

See `CONTRIBUTING.md` § "Changing an evidence collector or integration" for
ground rules.