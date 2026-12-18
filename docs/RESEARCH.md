# verification-gate — Research Record

**Access date:** 2026-12-18 (UTC). All URLs were fetched on this date; versions and SHAs are point-in-time snapshots.
**Labels:** `[Source]` = stated by the cited official documentation/metadata; `[Local]` = observed read-only in this workspace or `.venv` on 2026-12-18; `[Design choice]` = project decision derived from the evidence, not an external claim.
**Scope:** `pyproject.toml`, `LICENSE`, `README.md`, `CONTRIBUTING.md`, `benchmarks/runner.py`, `src/verification_gate/`, and `.venv` (Python 3.13.0; `mcp==2.3.0`, `jsonschema==4.26.0`, `pytest==9.2.0`). The project was **not a git repository** at inspection (`git status` failed); `.github/` and `.claude/` did not exist. This document is the only file written by this task.

---

## 1. Claude Code hooks

**Sources:** hooks reference [R1] and hooks guide [R2] (both reached 2026-12-18).

### 1.1 Lifecycle and event list

`[Source]` Cadence: **per session** `SessionStart` / `SessionEnd`; **per turn** `UserPromptSubmit` / `Stop` / `StopFailure` / `Interrupt`; **per tool call inside the agentic loop** `PreToolUse` / `PostToolUse` (except `EndConversation`, which skips both). `PostToolUse` fires once per tool (concurrently for parallel calls); `PostToolBatch` fires once after all calls in a batch resolve.

`[Source]` The reference lists 35 events: `SessionStart`, `Setup`, `UserPromptSubmit`, `UserPromptExpansion`, `PreSkillShellCommand`, `PreToolUse`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch`, `Notification`, `MessageDisplay`, `SubagentStart`, `SubagentStop`, `TaskCreated`, `TaskCompleted`, `Stop`, `StopFailure`, `Interrupt`, `TeammateIdle`, `InstructionsLoaded`, `ConfigChange`, `CwdChanged`, `DirectoryAdded`, `FileChanged`, `WorktreeCreate`, `WorktreeRemove`, `PreCompact`, `PostCompact`, `PreModelSwitch`, `PostModelSwitch`, `Elicitation`, `ElicitationResult`, `SessionEnd`.

### 1.2 Configuration, input, exit codes, output

- `[Source]` **Configuration:** `hooks` → event → array of matcher groups, each `{ "matcher": "...", "hooks": [ { "type": "command", "command": "...", ... } ] }`. Handler types: `command`, `http`, `mcp_tool`, `prompt`, `agent`.
- `[Source]` **Locations:** `~/.claude/settings.json` (all projects), `.claude/settings.json` (project, committable), `.claude/settings.local.json` (project, local), managed policy settings (organization), plugin `hooks/hooks.json`, and skill/subagent frontmatter. Entries merge across levels; hooks also run inside subagents with `agent_id` / `agent_type`. `allowManagedHooksOnly` restricts to managed hooks; `disableAllHooks` in non-managed settings cannot disable managed hooks.
- `[Source]` **Matchers:** `"*"`, `""`, or omitted matches all; a plain string with `,` or `|` is an exact list; any other string is an unanchored JS regex. Tool events match tool name; `SubagentStop` matches agent type; `PreCompact` / `PostCompact` match `manual` / `auto`; `SessionEnd` matches exit reason. No matcher support: `UserPromptSubmit`, `PostToolBatch`, `Stop`, `TeammateIdle`, `TaskCreated`, `TaskCompleted`, `WorktreeCreate`, `WorktreeRemove`, `MessageDisplay`.
- `[Source]` **Command hook fields:** `command` (required), `args` (exec form when present; otherwise shell form), `async`, `asyncRewake`, `shell` (`bash` / `powershell`), `timeout`, `onFailure` (`"continue"` or `"block"`). `onFailure` requires **v2.1.295+**; on `mcp_tool` hooks **v2.1.328+**; it has no effect on `Stop`, `SubagentStop`, `TaskCompleted`, `TeammateIdle`, or background `async` / `asyncRewake` hooks.
- `[Source]` **Common stdin fields:** `session_id`, `transcript_path`, `cwd`, `permission_mode` (`default`, `plan`, `acceptEdits`, `auto`, `dontAsk`, `bypassPermissions`; UI "Manual" arrives as `default`; not on every event), `hook_event_name`, `prompt_id`, `agent_id`, `agent_type`, `effort.level` (some events), `scratchpad_dir` (v2.1.257+). `transcript_path` is written asynchronously and may lag or omit the latest turn messages; `Stop` / `SubagentStop` provide `last_assistant_message` for that reason. Command hooks have no controlling terminal.
- `[Source]` **Exit codes:** `0` = success, JSON on stdout parsed only if it is one JSON object with nothing else on stdout (whitespace aside); otherwise plain text or parse failure. `2` = blocking error on events that can block; stderr is the reason on most of them. Any other code = non-blocking error and the action proceeds unless `onFailure: "block"`. Exit 1 without valid JSON is non-blocking; use exit 2 (or JSON `decision: "block"`) to enforce policy. On `Stop`, `SubagentStop`, `TaskCompleted`, `TeammateIdle`, and plugin `UserPromptSubmit`, blank stdout plus stderr containing `No such file` or `can't open` makes exit 2 non-blocking (missing-script heuristic).
- `[Source]` **JSON output:** universal fields `continue` (default `true`; `false` ends Claude's turn after the hook runs — it does not block a `PreToolUse` call), `stopReason`, `suppressOutput` ("has no effect"), `systemMessage`, `terminalSequence`. `additionalContext` becomes a system reminder; `additionalContext`, `systemMessage`, `initialUserMessage`, and plain stdout are each capped at 10,000 characters.
- `[Source]` **Decision patterns:** top-level `decision: "block"` + `reason` is used by `UserPromptSubmit`, `UserPromptExpansion`, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch`, `Stop`, `SubagentStop`, `ConfigChange`, and `PreCompact`. `MessageDisplay` uses `hookSpecificOutput.displayContent`; `SessionStart`, `SubagentStart`, and `PostModelSwitch` are context-only; `StopFailure`, `Interrupt`, `SessionEnd`, `PostCompact`, `Notification`, `InstructionsLoaded`, `CwdChanged`, `DirectoryAdded`, and `FileChanged` have no decision control.
- `[Source]` **Timeouts:** `command` / `http` / `mcp_tool` default 600s, `prompt` 30s, `agent` 60s; `UserPromptSubmit`, `Interrupt`, `PreModelSwitch`, `PostModelSwitch` 30s; `MessageDisplay` 10s; `SessionEnd` shares a **1.5s budget** (per-hook `timeout` raises the budget up to 60s, or `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS`). A timed-out hook is cancelled and output discarded unless `async: true`. On `PreToolUse`, a timeout does not block unless `onFailure: "block"`.
- `[Source]` **Security:** command hooks run with the user's **full user permissions**. Interactive sessions hold back hooks from all settings files, including `~/.claude/settings.json`, until workspace trust is accepted. `-p` / SDK sessions never show the dialog and treat the folder as trusted, so committed `.claude/settings.json` hooks run; docs suggest reviewing `.claude/`, using `--bare`, or `--settings '{"disableAllHooks": true}'`. Best practices: validate/sanitize input, quote shell variables, block path traversal, use absolute paths, skip sensitive files.

### 1.3 Events relevant to evidence capture and completion control

| Event | Fires | Can block? | Output / key notes |
| :- | :- | :- | :- |
| `PostToolUse` | After a tool call succeeds; managed-settings hooks in the main conversation also run after some failed calls | No (exit 2 shows stderr; tool already ran) | `decision:"block"`+`reason`, `additionalContext`, `updatedToolOutput`, `updatedMCPToolOutput`, `classifierContext`; `continue:false` ends turn after hook runs |
| `PostToolUseFailure` | After a tool that started executing fails | No (exit 2 shows stderr; tool already failed) | `additionalContext` event field; input adds `error`, `is_interrupt`, `duration_ms` |
| `PostToolBatch` | Once after a parallel batch resolves, before next model request | Yes (stops agentic loop before next model call) | `additionalContext`; `decision:"block"` or `continue:false` stops before next model call; input `tool_calls[]` |
| `Stop` | Main agent finishes responding (not on interrupt or API error) | Yes — prevents stopping, continues conversation | `decision:"block"`+`reason`, `hookSpecificOutput.additionalContext`; 8-continuation cap |
| `SubagentStop` | A subagent finishes responding | Yes — prevents subagent stopping | Same controls as `Stop`; subagent input fields |
| `MessageDisplay` | While assistant text streams to screen | No | `hookSpecificOutput.displayContent`; display-only; no matchers |
| `SessionEnd` | Session terminates | No | No decision control; JSON output discarded |
| `PreCompact` / `PostCompact` | Before / after context compaction | Before: yes; after: no | `decision:"block"`/exit 2 blocks compaction; non-blocking stdout becomes compaction instructions; `PostCompact` is informational |
| `SessionStart` | Session begins/resumes (`startup`, `resume`, `clear`, `compact`, `fork`) | No | Context-only; only `command` / `mcp_tool` handlers |
| `UserPromptSubmit` | Before Claude processes a submitted prompt | Yes | `decision:"block"`+`reason` or exit 2; `additionalContext` |

`[Source]` **PostToolUse:**

- *Input:* adds `tool_name`, `tool_input`, `tool_response` (per-tool schema; failed call = error text string; MCP tools also carry `mcp_server`), `tool_use_id`, optional `duration_ms` (excludes permission prompts and `PreToolUse` hooks). `Bash` structured output fields are `stdout`, `stderr`, `interrupted`, `isImage`.
- *Output:* `decision:"block"` only adds `reason` beside the tool result — Claude still sees the original output. `updatedToolOutput` replaces what Claude sees and must match the tool's output shape (ignored for some tools in Cowork cloud sessions); docs warn the tool already ran, so side effects and telemetry captured the original output — use `PreToolUse` to prevent or modify.
- *After an interrupt:* `Ctrl+Enter` ending the turn while a tool runs gives hooks **10s** to finish once the tool completes; `Enter`-queued messages do not interrupt (normal timeout); `Esc` cancels hooks at once; `async: true` allows a longer hook but then it cannot block or rewrite. Before **v2.1.319** hooks did not start after an interrupt-with-message.

`[Source]` **PostToolUseFailure:**

- *Scope:* fires only when a tool that started executing fails (threw an error or MCP error result). It does **not** fire for calls rejected before execution — unknown tool name, schema/tool validation rejection, or permission denial (validation rejections fire neither `PreToolUse` nor this event; permission denials fire `PreToolUse` + `PermissionDenied`). Cancelling a running tool does not fire it; the tool result carries the interruption message.
- *Input:* adds `error`, `is_interrupt` (optional; true when failure reached Claude Code as an abort rather than an error the tool reported), `duration_ms`.
- *Error format:* Bash/PowerShell errors start with `Exit code N` then interleaved output; bare message when the shell could not start; middle truncation marker `... [N characters truncated] ...`; inserted lines like `Command timed out after 2m 0s`. Docs say key on `tool_name`, `is_interrupt`, and `Exit code N`, and treat the rest as display text, not a stable format.

`[Source]` **Stop:**

- *Input:* adds `stop_hook_active`, `last_assistant_message`, `background_tasks`, `session_crons`. `transcript_path` may not include the final message at `Stop` time on all versions; docs direct hooks to use `last_assistant_message`.
- *Control:* `decision:"block"` prevents stopping and `reason` tells Claude why to continue; `hookSpecificOutput.additionalContext` gives non-error feedback and the conversation continues; exit 2 routes stderr as `reason`.
- *Cap:* **8-consecutive-continuation cap** — after hooks continue the turn eight times in a row, the next block is overridden and the turn ends; the count resets each time Claude calls a tool; `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it.
- *Exceptions:* with schema-constrained structured output, the turn ends and `Stop` runs but cannot keep Claude working. `Stop` does not run on user interrupts or API errors; `StopFailure` / `Interrupt` ignore output and exit code apart from `terminalSequence`.

`[Source]` **SubagentStop:**

- *Input:* matches agent type; adds `stop_hook_active`, `agent_id`, `agent_type`, `agent_transcript_path` (subagent transcript under `subagents/`), `last_assistant_message`, and parent-scoped `background_tasks` / `session_crons`. Control semantics match `Stop`.
- *SubagentHandback:* on v2.1.271+ a subagent using `SubagentHandback` delivers its report through that tool before stopping, so `last_assistant_message` is closing text, not the report (match `SubagentHandback` in `PreToolUse` / `PostToolUse` for the report).
- *Coverage:* internal agents (prompt suggestions, `/btw`) also fire it; the built-in `web-fetch` subagent runs only managed-settings `SubagentStop` hooks.

`[Source]` **MessageDisplay:** runs per batch of rendered lines; `displayContent` replaces on-screen text only. The transcript and Claude keep the original; no decision control; discards `systemMessage` and `continue`; failures/timeouts show the original; runs once per message in non-interactive runs (`index: 0`, `final: true`, full `delta`).
`[Source]` **SessionEnd:** input `reason` (`clear`, `resume`, `logout`, `prompt_input_exit`, `other`); cannot block; discards JSON output; default **1.5s** shared budget (per-hook timeout can raise budget up to 60s; `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` override).
`[Source]` **Other events:** `PostToolBatch` `tool_response` is the serialized content the model sees (shape differs from `PostToolUse` structured output). `PreCompact` can block compaction; non-blocking stdout becomes compaction instructions (10k cap). `SessionStart` stdout / `additionalContext` adds context; cannot block. `UserPromptSubmit` can block the prompt before Claude processes it.

---

## 2. Architectural consequence: evidence capture vs. enforcement

### 2.1 What the documented behavior supports `[Source]`

- **PostToolUse / PostToolUseFailure are post-execution observation points, not blockers.** Exit 2 on both shows stderr while the tool has already run or failed; `decision:"block"` on `PostToolUse` only adds a reason to the tool result; `updatedToolOutput` changes only what Claude sees. Nothing here undoes a tool's side effects or prevents execution. Universal `continue:false` ends the turn after the hook runs but still does not undo the call.
- **Nothing documented retracts text already streamed or displayed.** `MessageDisplay` replaces only on-screen rendering; the transcript and Claude keep the original. No hook rewrites an assistant message already stored in the transcript.
- **Completion control lives at `Stop` and `SubagentStop`.** Both can prevent stopping (`decision:"block"` + `reason`, or exit 2 with stderr as the reason) and continue the conversation so Claude acts on the feedback; `additionalContext` also keeps Claude working. This is bounded by the 8-consecutive-continuation cap, the structured-output exception, and the fact that the hooks do not run for user interrupts or API errors.
- **Other gates are narrower.** `PostToolBatch` stops the agentic loop before the next model call, but only after the batch already executed. `PreCompact` can block compaction. `SessionEnd` cannot block termination and discards its output.
- **Input gaps are real.** `PostToolUseFailure` misses validation rejections, permission denials, and cancellations; `PostToolUse` misses failed calls unless a managed-settings hook also runs on them. `transcript_path` may lag; `last_assistant_message` is the documented field for final text at `Stop` / `SubagentStop`.

### 2.2 Our design choice `[Design choice]`

- Use `PostToolUse` (plus `PostToolUseFailure` for failures that started executing, and `PostToolBatch` where batch context helps) as **evidence-capture observation points**. Captured records describe what a hook observed and are not proof of a claim by themselves.
- Use `Stop` and `SubagentStop` as the **enforcement points** for completion claims: inspect available evidence and, when it is insufficient, return `decision:"block"` with a `reason` (or exit 2) so Claude keeps working, subject to the documented 8-continuation cap.
- Honor the project ground rule in `CONTRIBUTING.md`: **fail safe for verification, fail open for hook infrastructure** — an adapter that cannot parse its own input or hits an internal error reports a diagnostic on stderr and does not block the session; missing or untrusted evidence never yields `VERIFIED`.
- State the limits honestly: hooks are advisory (a session can run with hooks disabled or `--bare`; `-p` / SDK treats project settings as trusted); enforcement is best-effort within the cap and structured-output exception; evidence capture depends on which events fired; model-visible rewrites are not retractions; hook commands run with the user's full permissions.

---

## 3. MCP specification and Python SDK

- `[Source]` `https://modelcontextprotocol.io/specification/latest` [R3] served revision **2026-07-28** on 2026-12-18. Key details: JSON-RPC 2.0; **stateless, self-contained requests**; **per-request capability negotiation**; servers offer Resources, Prompts, Tools; clients may offer Elicitation; utilities include progress, cancellation, subscriptions, completion, pagination, caching, error reporting; extensions (Tasks, Skills over MCP, MCP Apps) are negotiated via capabilities declared per request and `server/discover`. Security: user consent and control, data privacy, tool safety (tool annotations untrusted unless from a trusted server).
- `[Source]` PyPI JSON [R4] for `mcp`: latest **2.3.0** (uploaded 2026-10-02T22:06:52Z); `requires_python = ">=3.10"`; license MIT (classifier; `license_expression` null); classifiers for Python 3.10–3.14; dependencies include `mcp-types==2.3.0`, `jsonschema>=4.20.0`, `httpx2>=2.10.0`, `pydantic>=2.12.0`.

`[Local]` Venv introspection (`.venv/bin/python`, Python 3.13.0; `importlib.metadata`: `mcp 2.3.0`, `jsonschema 4.26.0`, `pytest 9.2.0`; `hatchling` not installed; `mcp` has no top-level `__version__`):

| Check | Result |
| :- | :- |
| `from mcp.server.mcpserver import MCPServer` | Works; module `mcp.server.mcpserver.server`; also exported as `mcp.server.MCPServer` |
| `server.run("stdio")` / `run_stdio_async()` | `run(transport='stdio', **kwargs)` defaults to `"stdio"`; `run_stdio_async(self)` exists |
| `import mcp.server.fastmcp` | Raises `ModuleNotFoundError: No module named 'mcp.server.fastmcp'`; message says FastMCP was renamed to MCPServer in mcp 2.x, links the migration guide, suggests `mcp<2` for v1 code |
| `mcp.Client`, `StdioServerParameters`, `stdio_client`, `ClientSession` | `mcp.Client` (`mcp.client.client.Client`; `list_tools`, `call_tool`, `list_resources`, `list_prompts`; default `mode='auto'`); `from mcp.client.stdio import StdioServerParameters, stdio_client`; `from mcp.client.session import ClientSession` all work; `StdioServerParameters` fields: `command`, `args`, `env`, `cwd`, `encoding`, `encoding_error_handler` |
| Protocol constants | `mcp.types.LATEST_PROTOCOL_VERSION == "2026-07-28"`; `SUPPORTED_PROTOCOL_VERSIONS` absent from `mcp.types` (migration guide: deprecated; now union of `HANDSHAKE_PROTOCOL_VERSIONS` and `MODERN_PROTOCOL_VERSIONS` in `mcp.types.version`) |

- `[Source]` SDK v2 docs [R5]: FastMCP renamed to `MCPServer`; `@mcp.tool()`, `@mcp.resource()`, `@mcp.prompt()` unchanged; `mcp.types` moved to `mcp-types`; wire fields are snake_case; protocol moved 2025-11-25 → 2026-07-28 ("no handshake, no session"). `Client` defaults to `mode='auto'`, probing `server/discover` then falling back to `initialize`; a low-level `ClientSession` you call `initialize()` on still uses the pre-2026 handshake. `LATEST_PROTOCOL_VERSION` now means the newest revision in any era and cannot be negotiated by `initialize`; use `LATEST_HANDSHAKE_VERSION` for handshake negotiation.
- `[Design choice]` Keep `mcp>=2.3,<3` as optional `mcp` extra; import `MCPServer` from `mcp.server.mcpserver`; serve stdio via `MCPServer.run("stdio")` or `run_stdio_async()`; use `mcp.Client` (or `ClientSession` + `stdio_client`) for clients/tests. SDK `requires_python >=3.10` is compatible with project `>=3.11`. SDK 2.x is a breaking major — do not assume v1 imports or `FastMCP` examples.

---

## 4. Python packaging

`[Local]` `pyproject.toml` as inspected on 2026-12-18:

| Field | Value |
| :- | :- |
| Build system | `hatchling>=1.27`, backend `hatchling.build` |
| Project | `verification-gate` 0.1.0; `requires-python = ">=3.11"`; classifiers 3.11, 3.12, 3.13 |
| License metadata | `license = { text = "MIT" }` (legacy table); classifier `License :: OSI Approved :: MIT License`; no `license-files`; `LICENSE` is MIT (2026 MHK-ctrl) |
| Dependencies / extras | `jsonschema>=4.23,<5`; `mcp = ["mcp>=2.3,<3"]`; `dev = [pytest>=8,<10, mypy>=1.11, ruff>=0.6, build>=1.2, mcp>=2.3,<3]` |
| Entry points / build | `verification-gate = "verification_gate.cli:main"`; wheel packages `src/verification_gate`; sdist includes `src`, `schemas`, `benchmarks`, `tests`, `docs`, `examples`, `README.md`, `LICENSE`, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, `pyproject.toml` |
| Tooling | pytest `testpaths=["tests"]`, `addopts="-q"`; ruff line-length 110, target `py311`; mypy `python_version="3.11"`, `strict=true`, packages `verification_gate`, `ignore_missing_imports=true` |

`[Local]` At inspection `src/verification_gate/cli.py` did **not** exist, though `[project.scripts]` points to `verification_gate.cli:main` and `README.md` / `CONTRIBUTING.md` show CLI commands (`verification-gate version`, `schema --output schemas`). The sdist include list names `examples` and `CHANGELOG.md`, which were absent; `docs/` did not exist at inspection (this record was written into a new `docs/`; parallel tasks may add other docs). CI should verify the build and avoid invoking the console script until `verification_gate.cli` exists.

- `[Source]` PEP 621 [R7] (Final) defines `[project]`; the canonical up-to-date spec is the PyPA `pyproject.toml` spec [R6]. The spec defines `license` as a **string** containing a valid SPDX expression (Core Metadata `License-Expression`) and marks the table form (`{file = ...}` / `{text = ...}`) as the "Legacy specification": "The table subkeys were deprecated by PEP 639 in favor of the string value." `license-files` is an array of valid glob patterns; if absent, tools decide how to handle license files.
- `[Source]` PEP 639 [R8] (Final) adds `License-Expression` and `License-File`, deprecates the legacy `License` field and license classifiers, and states table values for the license key (`text` / `file`) "are now deprecated". If `license-files` is present while `license` is a table, build tools MUST raise an error; if `license-files` is absent and `text` is present, tools SHOULD warn and recommend a top-level license expression. Hatchling docs [R9] show `license = "Apache-2.0 OR MIT"` and `license-files = ["LICENSES/*"]`.
- `[Design choice / recommended cleanup]` Our `license = { text = "MIT" }` and MIT license classifier are deprecated-but-supported legacy under PEP 639, not invalid. Recommended (not applied here, as only `docs/RESEARCH.md` may be written): `license = "MIT"`, `license-files = ["LICENSE"]`, and drop the deprecated license classifier.

| Package | Latest on PyPI [R10] | `requires_python` | License metadata | Project constraint | Local `.venv` |
| :- | :- | :- | :- | :- | :- |
| `hatchling` | 1.33.0 | `>=3.10` | `license_expression = "MIT"` | `>=1.27` (build-system) | not installed |
| `jsonschema` | 4.26.0 | `>=3.10` | `license_expression = "MIT"` | `>=4.23,<5` | 4.26.0 |
| `pytest` | 9.2.0 | `>=3.10` | `license_expression = "MIT"` | `>=8,<10` (dev) | 9.2.0 |
| `mcp` | 2.3.0 | `>=3.10` | MIT classifier (`license_expression` null) | `>=2.3,<3` (mcp, dev) | 2.3.0 |

`[Local]` `.venv` uses Python **3.13.0**; `uv 0.12.19` (Homebrew) is present; `uv python list` shows cpython **3.11.16** installed (uv-managed, `~/.local/share/uv/python/cpython-3.11-macos-aarch64-none/`) and **3.12.14** as `<download available>` (not installed). All declared package floors (`>=3.10`) are satisfied by project `requires-python >=3.11`; a CI matrix of 3.11/3.12/3.13 matches the classifiers, but a local 3.12 run needs `uv python install 3.12` or another interpreter.

---

## 5. GitHub Actions security and action pinning

`[Source]` GitHub Docs "Secure use reference" [R11] (accessed 2026-12-18):

- **Least-privilege token:** "it's good security practice to set the default permission for the `GITHUB_TOKEN` to read access only for repository contents" and raise permissions per job as needed (`permissions: contents: read` at workflow level).
- **Script injection:** do not interpolate untrusted expressions directly into `run` scripts; prefer passing the value as an action input or via an intermediate `env:` variable referenced as `"$VAR"`, and quote shell variables.
- **Untrusted code:** `pull_request_target` and `workflow_run` with a checkout of untrusted PR content expose privileged workflows (secrets, write token, shared cache). Avoid `pull_request_target` unless necessary; never check out untrusted code in those triggers; treat artifacts from other workflows cautiously.
- **Third-party actions:** the docs call locking workflow dependencies with a lockfile "the strongest protection available" and say it "supersedes SHA pinning for repositories that adopt it." For repositories that cannot adopt a lockfile: pin references to a **full-length commit SHA**, verify the SHA comes from the action's own repository (not a fork), and audit the action source. Pinning to a tag is acceptable only if you trust the creator, since tags can be moved or deleted. Dependabot alerts are documented as not created for SHA-pinned actions.
- Also: never store secrets as structured data; prefer OIDC for cloud credentials; self-hosted runners are risky on public repositories; Dependabot / code scanning / OpenSSF Scorecards help monitor workflows.

`[Local]` **Action tag → full commit SHA** (verified 2026-12-18 UTC; pin the last column):

| Action | Latest stable tag | Latest release published (UTC) | Tag object | Full commit SHA to pin |
| :- | :- | :- | :- | :- |
| `actions/checkout` | `v7.0.1` | 2026-07-20T15:10:05Z | `commit` (lightweight; no distinct `^{}` peeled ref) | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | `v7.1.0` | 2026-10-22T02:56:04Z | `commit` (lightweight; no distinct `^{}` peeled ref) | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
| `astral-sh/setup-uv` | `v10.4.2` | 2026-12-03T10:31:26Z | `commit` (lightweight; no distinct `^{}` peeled ref) | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` |

`[Local]` Commands (run 2026-12-18 ~13:26 UTC): `git ls-remote https://github.com/<owner>/<repo> 'refs/tags/<tag>' 'refs/tags/<tag>^{}'` returned exactly one line per repo — tag SHA equals commit SHA, with **no** separate annotated tag object and no `^{}` peeled line. Cross-checks: `https://api.github.com/repos/<owner>/<repo>/git/ref/tags/<tag>` returned `object.type == "commit"` with the same SHA; `/releases/latest` returned the tag and timestamps above. All three are pinned because tags can move; `astral-sh/setup-uv` is third-party (not in the `actions` org). Example: `uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1`.

`[Design choice]` **Suggested CI shape** (guidance only; workflow file owned by another task):

- Trigger on `pull_request` and pushes to the default branch; do **not** use `pull_request_target`. Set top-level `permissions: contents: read`. No repository secrets are needed for tests (per `CONTRIBUTING.md`).
- Matrix `python-version: ["3.11", "3.12", "3.13"]`, `runs-on: ubuntu-latest`.
- Steps: `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1`; then either
  - `actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` with `python-version: ${{ matrix.python-version }}` + `python -m pip install -e ".[dev]"` (matching `CONTRIBUTING.md`), or
  - `astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951` with `python-version: ${{ matrix.python-version }}` (input verified in that tag's `action.yml`) + `uv sync --extra dev` (no `uv.lock` exists yet; decide whether to commit one).
- Checks from `CONTRIBUTING.md`: `ruff check .`, `mypy`, `pytest`, `python benchmarks/runner.py --format text`, `python -m build` (prefix with `uv run` under uv).
- Package smoke test: install the built wheel in a clean temp venv and run `python -c "import verification_gate; print(verification_gate.__version__)"`. Do not smoke-test `verification-gate version` until `src/verification_gate/cli.py` exists.
- SHA-pinned actions get no Dependabot alerts per docs; either adopt workflow dependency lockfiles where available or keep version comments and rotate pinned commits deliberately; do not switch to movable tags.

---

## 6. Discrepancies vs. assumptions in the research brief

| # | Brief assumption / expectation | Verified finding | Evidence |
| :- | :- | :- | :- |
| 1 | `PostToolUse` fires after a tool call succeeds | Normal rule, but in the main conversation `PostToolUse` hooks from managed settings also run after some failed calls; docs say write them to handle both | [R1] §PostToolUse |
| 2 | Short list of hook events | Reference documents 35 events, including `StopFailure`, `Interrupt`, `PermissionDenied`, `PostToolBatch`, `CwdChanged`, `PreModelSwitch`, etc. | [R1] §Hook events |
| 3 | `PostToolUse` cannot block/undo | Confirmed: exit 2 shows stderr and the tool already ran; `decision:"block"` only adds a reason; `updatedToolOutput` changes only what Claude sees. Nuance: `continue:false` ends the turn after the hook runs without undoing the call | [R1] §PostToolUse, §Exit code 2 per event, §JSON output |
| 4 | Default `PostToolUse` timeout "600s?" | 600s confirmed for `command` / `http` / `mcp_tool`; `prompt` 30s; `agent` 60s; `UserPromptSubmit` / `Interrupt` / `PreModelSwitch` / `PostModelSwitch` 30s; `MessageDisplay` 10s; `SessionEnd` 1.5s shared budget (max 60s via per-hook timeout; env override) | [R1] §Timeouts, §SessionEnd |
| 5 | `onFailure` version gate | Requires v2.1.295+; `mcp_tool` hooks require v2.1.328+; no effect on `Stop`, `SubagentStop`, `TaskCompleted`, `TeammateIdle`, or background `async` / `asyncRewake` hooks | [R1] §Command hook fields, §Block the action when a hook fails |
| 6 | Interrupt behavior | `Ctrl+Enter` ending the turn while a tool runs and finishes gives `PostToolUse` 10s; `Esc` cancels hooks at once; `async:true` lets a longer hook finish but then it cannot block or rewrite; before v2.1.319 hooks did not start after interrupt-with-message | [R1] §PostToolUse after an interrupt |
| 7 | `Stop` fires on finish, not interrupt/API error | Confirmed; `StopFailure` / `Interrupt` handle the rest and ignore output/exit code apart from `terminalSequence`. `Stop` has an 8-consecutive-continuation cap (resets when Claude calls a tool; `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it) and cannot keep Claude working on schema-constrained structured output | [R1] §Stop, §StopFailure, §Interrupt |
| 8 | `SubagentStop` is analogous to `Stop` | Confirmed, plus v2.1.271+ `SubagentHandback` makes `last_assistant_message` closing text rather than the delivered report; built-in `web-fetch` subagent runs only managed-settings `SubagentStop` hooks | [R1] §SubagentStop |
| 9 | `MessageDisplay` display-only; `SessionEnd` 1.5s, cannot block | Confirmed; `MessageDisplay` has no matchers, supports only `displayContent` control, and runs once per message in non-interactive runs | [R1] §MessageDisplay, §SessionEnd |
| 10 | MCP spec revision "e.g. 2026-07-28" | Confirmed: `specification/latest` served **2026-07-28**; describes stateless, self-contained requests and per-request capability negotiation (with `server/discover`) | [R3] |
| 11 | SDK exposes `mcp.server.mcpserver.MCPServer`; FastMCP renamed | Confirmed; `mcp.server.fastmcp` raises `ModuleNotFoundError` with rename note, migration link, and `mcp<2` suggestion; `run("stdio")` defaults to stdio and `run_stdio_async()` exists; `ClientSession`, `StdioServerParameters`, `stdio_client`, and high-level `mcp.Client` all exist | [R4], [R5], local introspection |
| 12 | `LATEST_PROTOCOL_VERSION` / client-server protocol era | Local `mcp.types.LATEST_PROTOCOL_VERSION == "2026-07-28"`; in SDK v2 it cannot be negotiated by the `initialize` handshake; `SUPPORTED_PROTOCOL_VERSIONS` deprecated/absent from `mcp.types`; `Client` defaults to `mode='auto'` probing `server/discover` then `initialize`; `mcp` has no top-level `__version__` | [R5], local introspection |
| 13 | Python floors of packages | `mcp 2.3.0`, `hatchling 1.33.0`, `jsonschema 4.26.0`, `pytest 9.2.0` all require Python `>=3.10` (not 3.11); compatible with project `>=3.11` | [R4], [R10] |
| 14 | `license = { text = "MIT" }` table form | Legacy, deprecated under PEP 639 / pyproject spec, which now specify `license = "MIT"` (SPDX string) plus `license-files = ["LICENSE"]`; the license classifier is also deprecated. Current file is deprecated-but-valid; cleanup recommended | [R6], [R8], [R9] |
| 15 | Local Python support: 3.13.0 and uv-managed 3.11.16 exist | Confirmed; `uv 0.12.19` present and 3.11.16 installed under uv; **3.12.14 is `<download available>` only**, not installed locally; `hatchling` is not installed in `.venv` | Local inspection |
| 16 | Latest action tags around checkout v4/v5/v6, setup-python v5/v6 | On 2026-12-18 latest stable were `actions/checkout` **v7.0.1**, `actions/setup-python` **v7.1.0**, `astral-sh/setup-uv` **v10.4.2**; all three tags are lightweight (tag SHA == commit SHA; no distinct annotated tag object or peeled ref) | [R11], [R12], local commands |
| 17 | SHA pinning is the strongest documented third-party action control | Secure-use reference now names workflow dependency lockfiles as "the strongest protection available" that "supersedes SHA pinning for repositories that adopt it"; full-length SHA pinning is for repositories that cannot adopt a lockfile; SHA-pinned actions do not get Dependabot alerts | [R11] |
| 18 | Project ready for a workflow file | At inspection not a git repository; `.github/` and `.claude/` absent; `[project.scripts]` points to missing `verification_gate.cli:main`; sdist include list names absent `examples` and `CHANGELOG.md`; verify `python -m build` and import/CLI smoke tests before gating CI on them | Local inspection, `pyproject.toml` |

---

## References

All URLs accessed **2026-12-18**.

- **[R1]** Claude Code — Hooks reference. https://code.claude.com/docs/en/hooks
- **[R2]** Claude Code — Automate actions with hooks (hooks guide). https://code.claude.com/docs/en/hooks-guide
- **[R3]** Model Context Protocol — Specification (latest; serves 2026-07-28). https://modelcontextprotocol.io/specification/latest and https://modelcontextprotocol.io/specification/2026-07-28
- **[R4]** MCP Python SDK — PyPI project and JSON metadata. https://pypi.org/project/mcp/ and https://pypi.org/pypi/mcp/json
- **[R5]** MCP Python SDK docs — What's new in v2 and Migration Guide. https://py.sdk.modelcontextprotocol.io/whats-new/ and https://py.sdk.modelcontextprotocol.io/v2/migration/
- **[R6]** Python Packaging User Guide — `pyproject.toml` specification. https://packaging.python.org/en/latest/specifications/pyproject-toml/
- **[R7]** PEP 621 — Storing project metadata in `pyproject.toml` (Final). https://peps.python.org/pep-0621/
- **[R8]** PEP 639 — Improving License Clarity with Better Package Metadata (Final). https://peps.python.org/pep-0639/
- **[R9]** Hatch documentation — Configuring project metadata. https://hatch.pypa.io/latest/config/metadata/
- **[R10]** PyPI JSON metadata for `hatchling`, `jsonschema`, `pytest`. https://pypi.org/pypi/hatchling/json, https://pypi.org/pypi/jsonschema/json, https://pypi.org/pypi/pytest/json
- **[R11]** GitHub Docs — Secure use reference. https://docs.github.com/en/actions/reference/security/secure-use
- **[R12]** Action SHA lookups (run 2026-12-18 ~13:26 UTC): `git ls-remote https://github.com/<owner>/<repo> 'refs/tags/<tag>' 'refs/tags/<tag>^{}'`; https://api.github.com/repos/actions/checkout/git/ref/tags/v7.0.1 ; https://api.github.com/repos/actions/setup-python/git/ref/tags/v7.1.0 ; https://api.github.com/repos/astral-sh/setup-uv/git/ref/tags/v10.4.2 ; and each repo's `/releases/latest` endpoint.
- **[R13]** Local files inspected read-only (2026-12-18): `pyproject.toml`, `LICENSE`, `README.md`, `CONTRIBUTING.md`, `benchmarks/runner.py`, `.venv`.
