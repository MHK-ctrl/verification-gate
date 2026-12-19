# verification-gate × Claude Code hooks (manual configuration)

This directory contains the **manual** project-local hook configuration and a
transcript of adapter output. It is an alternative to the native plugin in the
repository root; use one or the other, not both, or hooks run twice.

- `settings.json` — advisory configuration (warns, never blocks).
- `settings.strict.example.json` — strict configuration (blocks unsupported
  completion claims at `Stop`/`SubagentStop` and registered `TaskCompleted`).
- `demo_transcript.md` — JSON emitted by the adapter for representative events.

Hook behavior follows Anthropic's official hooks reference
(<https://code.claude.com/docs/en/hooks>, fetched 2026-12-18). The `claude` CLI was
not installed in the build environment, so this is not a live-tested configuration.

## Install

```bash
cd verification-gate
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

`verification-gate` must be resolvable on the `PATH` Claude Code uses; if not, use
the absolute path to `.venv/bin/verification-gate` in each `command`.

Copy **manually** into your project:

```bash
mkdir -p .claude
cp /path/to/verification-gate/examples/claude-code/settings.json .claude/settings.json
# or for enforcement:
# cp /path/to/verification-gate/examples/claude-code/settings.strict.example.json .claude/settings.json
```

The gate never edits global or project Claude Code configuration. Restart Claude
Code or run `/hooks` to load the file.

## Events configured (16)

| Event | Role |
|---|---|
| `PostToolUse` (Bash) | Record successful Bash observations; return evidence ID |
| `PostToolUseFailure` (Bash) | Record failed/timeout/interrupted Bash observations |
| `PostToolBatch` | Record a batch summary for audit (advisory) |
| `SessionStart` | Initialise session context; integrity via `health` |
| `UserPromptSubmit` | Summarise recent session evidence before Claude responds |
| `TaskCompleted` | Evaluate registered task requirements; strict mode blocks |
| `Stop` | Scan `last_assistant_message`; advisory warn or strict block |
| `SubagentStop` | Same as Stop for subagents; per-agent block counter |
| `PreCompact` | Emit an evidence ledger as compaction instructions |
| `PostCompact` | Record the compacted summary for audit |
| `Interrupt` | Record an interruption marker (untrusted context) |
| `StopFailure` | Record a stop failure marker |
| `CwdChanged` | Record working-directory change |
| `DirectoryAdded` | Record an added directory |
| `WorktreeCreate` / `WorktreeRemove` | Record worktree lifecycle |

`SessionEnd` and `MessageDisplay` are deliberately not configured: they cannot
block, and `MessageDisplay` is display-only.

## Modes

| Mode | Collection | Enforcement |
|---|---|---|
| `advisory` | yes | `systemMessage` warnings only; never blocks |
| `strict` | yes | blocks unsupported claims at Stop/SubagentStop and unsatisfied registered TaskCompleted; local cap (default 3) then allows with a warning |
| `disabled` | no | no-op; stdin is not read |

`--mode` defaults to `$VERIFICATION_GATE_MODE` when set, otherwise `advisory`. The
plugin's `userConfig` values are not wired into shell commands; export
`VERIFICATION_GATE_MODE` (and `VERIFICATION_GATE_STATE_DIR` if you use a custom
state directory) in the environment Claude Code inherits.

## Honest limits

- `PostToolUse`/`PostToolUseFailure` cannot block or undo the completed tool call.
- Text already streamed to the user cannot be retracted.
- `Stop` does not run on user interrupt or API error.
- Claim detection is deterministic and narrow: negations, conditionals, quotes and
  code are filtered, but paraphrases can be missed (false negatives by design).
- Hook infrastructure errors fail open: stderr diagnostic, exit 0, no block.
- A live Claude Code CLI was not available; adapter tests use documented payload
  fixtures (`tests/integration/test_claude_code_hooks.py` and
  `test_claude_code_lifecycle.py`).

See `docs/INTEGRATIONS.md` and `docs/claude-code/QUICKSTART.md` for the plugin
route, which is preferred for new installs.