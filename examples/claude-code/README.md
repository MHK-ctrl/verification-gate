# verification-gate × Claude Code hooks

This directory contains a ready-to-copy project-local hook configuration for Claude Code
and a transcript of real adapter output.

- `settings.json` — recommended **advisory** configuration (does not block).
- `settings.strict.example.json` — **strict** configuration (blocks unsupported completion
  claims at `Stop` / `SubagentStop`).
- `demo_transcript.md` — real JSON emitted by the adapter for each event type.

Hook behavior below follows Anthropic's official hooks reference
(<https://code.claude.com/docs/en/hooks>, fetched 2026-12-18).

## Install

1. Install the package into the environment Claude Code will run hooks from:

   ```bash
   cd verification-gate
   python -m venv .venv && source .venv/bin/activate
   pip install -e .
   ```

   `verification-gate hook claude-code --mode ...` must be resolvable on the `PATH`
   Claude Code uses. If you do not activate the venv for Claude Code (for example when
   launching the desktop app), put the absolute path to the executable in the `command`
   field instead, e.g. `"/Users/you/projects/verification-gate/.venv/bin/verification-gate hook claude-code --mode advisory"`.
   The equivalent module entry point is `python -m verification_gate hook claude-code --mode advisory`.

2. Copy the example into **your project's** `.claude/settings.json` **manually**:

   ```bash
   mkdir -p .claude
   cp /path/to/verification-gate/examples/claude-code/settings.json .claude/settings.json
   ```

   If `.claude/settings.json` already exists, merge the `hooks` object by hand.
   To opt into enforcement, start from `settings.strict.example.json` instead.

   **verification-gate does not edit global or project Claude Code configuration for
   you.** Never copy these examples into `~/.claude/settings.json` or any global config
   automatically; review and apply them per project.

3. Restart Claude Code (or open `/hooks` in the session) so the new
   `.claude/settings.json` is loaded. Hooks run as your user with your project `cwd`.

## Modes

| Mode | `PostToolUse` / `PostToolUseFailure` | `Stop` / `SubagentStop` with unsupported claim |
|---|---|---|
| `advisory` (default) | record evidence, return `additionalContext` with the `evidence_id` | print `systemMessage` warning, **never** block |
| `strict` | same as advisory | print `{"decision":"block","reason":...}` until the local cap, then allow with a `systemMessage` warning |
| `disabled` | no-op: stdin is not even read, nothing is stored or printed | no-op |

The CLI flag `--mode` is the primary switch (`verification-gate hook claude-code --mode ...`).
`VERIFICATION_GATE_MODE` is reserved for wrappers that want to read a mode from the
environment; the adapter itself always receives the mode chosen by the CLI.

## Why these four events

- **`PostToolUse` (matcher `Bash`)** fires after a Bash call succeeds. The adapter records a
  tamper-evident `test_run` or `process` observation (hashes and byte counts only — never
  raw stdout/stderr, redacted truncated command) and returns
  `hookSpecificOutput.additionalContext` of the form
  `[verification-gate] evidence recorded: ev_… (test_run, completed, exit 0). Reference this evidence_id in claim_evidence when claiming completion.`
  Because `PostToolUse` fires only after success, `exit_code: 0` is **inferred from the
  event itself**; failures arrive on `PostToolUseFailure`.
- **`PostToolUseFailure` (matcher `Bash`)** fires when a started tool fails. `Exit code N`
  is recorded as `completion: "completed", exit_code: N` (the process ran to completion
  with a non-zero status), timeout text as `completion: "timed_out"`, `is_interrupt` as
  `"interrupted"`, anything else as `"failed"` with unknown exit code. Test counts in the
  error text are parsed with the same parsers.
- **`Stop`** fires when the main agent finishes responding. `last_assistant_message` is
  scanned by a deterministic, narrow detector; each detected claim is evaluated by the
  engine against evidence recorded for the same session. This is the actual enforcement
  point.
- **`SubagentStop`** does the same for subagent completion, with block counters keyed per
  `(session_id, agent_id, event)`.

Events that are deliberately **not** configured: `MessageDisplay` is display-only and
cannot block; `SessionEnd` runs after the session ended. `PreToolUse` could block tool
execution, which is out of scope for this evidence contract.

## What is enforced — and what is not

Enforced (strict mode only):

- When Claude tries to finish a turn (`Stop`) or a subagent tries to finish
  (`SubagentStop`) and the final message contains a detected completion claim whose
  assessment is not `VERIFIED`, the hook returns `{"decision":"block","reason":"..."}`.
  Claude Code keeps working, shows it the reason, and asks it to record evidence and call
  `claim_evidence`, or to retract/correct the claim.
- Consecutive blocks are capped at **3** per `(session_id, agent_id, event)` by a
  file-locked counter in the project's state directory. After 3 blocks the stop is allowed
  with a `systemMessage` warning and the counter resets, so the session is not trapped.
  (Claude Code also caps 8 consecutive stop-hook continuations and sets `stop_hook_active`.)
- Advisory mode never blocks; it only surfaces a `systemMessage` warning.

Not enforced / limits you should know:

- `PostToolUse` and `PostToolUseFailure` are **observation-only**. They cannot block, undo
  or edit the completed tool call; they only add `additionalContext` for Claude and record
  evidence for later verification.
- The assistant's text cannot be stopped from streaming or being displayed. Enforcement
  happens when Claude attempts to *stop*; advisory warnings are shown at that point.
- Tool execution itself cannot be intercepted.
- If the user interrupts Claude (or an API error occurs), `Stop` does not run.
- Claims that the detector does not recognise are not enforced. Detection is
  deterministic pattern matching with high precision and deliberately low recall:
  negations ("tests did not pass", "wasn't pushed"), conditionals ("if tests pass"), and
  text inside code fences/inline code are ignored; paraphrases are often missed.
- A claim is checked against evidence recorded for the **same session** (the project
  namespace scopes the store). Evidence from other sessions does not verify it.
- `command_succeeded` claims only require *some* completed process/test record in the
  session (the engine's hook-mode matching), and in hook mode git claims run the
  repository validators against the project directory and match push evidence for
  `origin`.
- Strict mode blocks only unsupported *detected claims*; it does not block neutral
  summaries or verified claims.

## State, privacy and failure behavior

- Evidence lives in the per-project namespace of `~/.local/state/verification-gate` (or
  `$XDG_STATE_HOME/verification-gate`), overridable with `VERIFICATION_GATE_STATE_DIR`.
  Each project is identified by a hash of its resolved path.
- Stored observations contain only a redacted/truncated command, completion/exit status,
  SHA-256 hashes and byte counts of stdout/stderr, parsed test counts and the strict-mode
  block counter. Raw output and raw secrets are never written by the adapter.
- **Fail-open:** malformed JSON, oversized input (> 2 MiB), unknown modes, or internal
  errors write one short diagnostic to **stderr** and exit `0` with no stdout, so a broken
  hook cannot wedge Claude Code. Set `VERIFICATION_GATE_DEBUG=1` to see a traceback on
  stderr when diagnosing locally.

## Testing status

A live Claude Code CLI is **not installed** in the environment where this integration was
built. The adapter is tested against JSON fixtures taken from the documented hook
contract (`tests/integration/test_claude_code_hooks.py`), including real end-to-end runs
through `verification-gate hook claude-code`. Validate the hooks in your own Claude Code
installation with `/hooks` before relying on strict mode.
