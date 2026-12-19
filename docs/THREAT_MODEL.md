# Threat Model

This document analyzes the security boundary of `verification-gate`, identifies
what it protects against, and explicitly documents what it does not.

> **v0.3 release-audit note (2026-12-19):** this file originated as a v0.2.0 threat
> model; the audit below updated the most contradictory statements. For current
> standalone security findings, disposition, and accepted risks, treat
> `docs/standalone/SECURITY_REVIEW.md`, `docs/standalone/INDEPENDENT_REVIEW.md`, and
> `docs/release/SECURITY_RISK_DISPOSITION.md` as authoritative. Current state:
> engine `0.3.0`, schema `1.0`, 14 MCP tools incl. `add_task_evidence`/`evaluate_task`,
> CLI/MCP/Python task workflow, policy loaded by CLI/MCP (Python requires passing policy),
> signed head checkpoint, and sanitized remote git checks

## 1. Trust boundary

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                         SAME-USER TRUST BOUNDARY                             │
│                                                                              │
│  ┌───────────────┐   ┌──────────────────┐   ┌───────────────────────────┐   │
│  │ Agent / model │   │ Claude Code      │   │ User shell / same-user    │   │
│  │ (untrusted)   │   │ plugin + hooks   │   │ attacker (untrusted)      │   │
│  └──────┬────────┘   │ (gate-owned but  │   └─────────────┬─────────────┘   │
│         │            │  fail-open)      │                 │                 │
│         ▼            └────────┬─────────┘                 ▼                 │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │  Signed evidence store        │  Unsigned task/policy JSON            │   │
│  │  signing.key (shared, 0600)   │  tasks/*.json, verification-gate.toml │   │
│  │  HMAC-SHA256 hash-chained     │  per-project, not evidence            │   │
│  │  JSONL, portable file lock    │  atomic replace, portable lock        │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│  ┌──────────────────────────┐   ┌───────────────────────────────────────┐   │
│  │ MCP client / CLI caller  │   │ Network egress (only when requested)  │   │
│  │ (untrusted input)        │   │ probe, release APIs, git ls-remote    │   │
│  └──────────────────────────┘   └───────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Key property:** The evidence store relies on filesystem permissions
(`0600`/`0700`) and integrity checks (HMAC + hash chain). It is **not** protected
against a malicious process running as the same user. Such a process can rewrite
the log, replace or delete the key, modify engine or hook code, edit plugin
configuration, edit task/policy JSON, or call the store API directly. This is a
fundamental limit of a local-only scheme.

## 2. Trust levels and inputs

| Input | Trust | Notes |
|---|---|---|
| Agent prose (`last_assistant_message`, task/compact summaries) | Untrusted | Used for claim detection and `context_summary` audit notes; never evidence. |
| Claim submission (CLI, MCP, Python) | Untrusted | Strict schema; caller cannot set status, provenance or claim id. |
| Hook payload | Semi-trusted | Produced by Claude Code; parsed defensively and size-bounded; malformed input fails open. |
| Plugin configuration (`plugin.json`, `hooks/hooks.json`, `.mcp.json`, marketplace install) | User-controlled | Same-user writable; not integrity-checked; may be invalid or hostile. |
| Policy file (`verification-gate.toml`) | User-controlled | Parsed strictly by `policy.py`; loaded by CLI/MCP task commands (auto project file or `--policy`) and by hook `TaskCompleted`; Python callers must pass `policy` to enforce fingerprint. Only `required_claims`/`required_test_commands` (+ `max_evidence_age_seconds`) materialize as task requirements. |
| Task records (`tasks*.json`) | User-controlled, unsigned | Requirements and evidence refs only; not evidence; editable by the same user. |
| Evidence-store records | Trusted only if HMAC/chain verifies | Signature means "written by a holder of the local key", not "observed truth". |
| Validator observations | Trusted for current state | Read-only, contained; subject to TOCTOU. |
| HTTP probe observation | Trusted for one request at one time | Metadata/hash only; SSRF policy applies. |
| Release registry observation | Trusted for one API response at one time | GitHub/PyPI/npm only; body never stored. |
| Live git remote observation | Trusted for one `ls-remote` result | Opt-in; only when explicitly enabled or requested. |

## 3. What the gate protects against

| Threat | Mitigation | Residual risk |
|---|---|---|
| Agent claims `VERIFIED` without evidence | Schema forbids caller status/claim id; engine computes status | None within the trust boundary |
| Agent submits inline evidence as proof | Inline evidence always ignored (`ignored_evidence`) | None within the trust boundary |
| Agent references summaries / own assertions | `context_summary`/`agent_assertion` always ignored; untrusted provenance ignored | None within the trust boundary |
| Stale evidence reused | Freshness + `expires_at`; file/git claims re-run validators | TOCTOU between observation and evaluation |
| Contradictory evidence | Latest relevant group wins; equal-newest negative → `CONTRADICTED` | Stale-only evidence falls to `STALE`/`UNVERIFIED` |
| Tampered evidence log | HMAC-SHA256 + SHA-256 chain; load stops at first error; engine distrusts all stored evidence; append refused | Same-user can rewrite log and key |
| Path traversal / symlink escape | `realpath` containment, `..` rejection, final-component `lstat`, `O_NOFOLLOW` | Symlinked parent inside root can be followed after containment |
| Git argument injection | Fixed argv, sanitized env, 5 s timeout, ref/URL allowlists | Malicious `git` binary earlier on `PATH` (same-user) |
| Secret leakage | Command text redacted/truncated; raw stdout/stderr never stored | Best-effort patterns; hashes allow confirmation attacks |
| Oversized payload / DoS | 256 KiB CLI/MCP; 2 MiB hook; 50 refs; 40 detail keys; 2000-char commands; 512 MiB hash cap | Linear reads of unbounded logs |
| HTTP probe SSRF | Private/loopback/link-local/reserved denied by default; DNS resolved once and the validated IP pinned; redirects off by default (opt-in, max 3, same-origin, revalidated); 4 MiB default cap; body not stored | Explicit `VERIFICATION_GATE_ALLOW_PRIVATE=1` opt-in; GET side effects; no authentication |
| MCP tool surface expansion | 14 fixed tools; no shell; no arbitrary file write; probe/validators contained | Task JSON is writable state; probe can reach allowed public hosts; `verify_git_remote` can run read-only `git ls-remote` including `file://` outside root and unresolved hostnames (SEC-07) |
| Hook infrastructure failure traps session | Fail-open: stderr diagnostic, exit 0, no block | Session continues unverified; failure may be silent |
| Malformed hook input | Size/type checks; strict JSON; unknown events ignored | Payload-shape changes can silently skip observation |

## 4. Threat register (new and updated)

Identifiers are stable for future reviews. Status is **mitigated**, **accepted**
(documented boundary), or **open** (a real gap in this tree).

### T-01 Plugin misconfiguration / inert configuration

- **Status:** mitigated (v0.3 removed unwired manifest settings).
- **History:** v0.2 declared `userConfig` (`mode`, `stateDir`, `strictBlockLimit`,
  `evidenceFreshnessMinutes`) that hooks did not consume, and `.mcp.json` referenced
  `${user_config.stateDir}`. That was misleading and later failed loader validation.
- **Current (v0.3):** `userConfig` and that env reference are removed. Enforcement is
  controlled only by environment/CLI (`VERIFICATION_GATE_MODE`,
  `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` 1..10 default 3,
  `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS`, `VERIFICATION_GATE_STATE_DIR`), which
  hooks and MCP inherit. `[verification] mode` in `verification-gate.toml` is not read
  by hooks and is documented as unsupported-to-enforce.
- **Residual:** Invalid `VERIFICATION_GATE_MODE` produces a stderr diagnostic and
  fail-open exit 0; invalid freshness/block-limit env values silently fall back to
  defaults (documented). A user can still launch Claude Code with `--bare`/no hooks.
  Validation and load were verified with CLI 2.1.353, not in an authenticated session.

### T-02 Dependency and plugin supply-chain compromise

- **Status:** accepted (bounded), open (no lockfile/hashes).
- **Scenario:** The package is installed from an index or the plugin from a
  marketplace; the hook binary resolves `verification-gate` from `PATH` (or a
  `.venv` next to the plugin). A compromised package, marketplace entry, build
  dependency (`hatchling`, `jsonschema`, optional `mcp`, `pytest`, `mypy`, `ruff`,
  `build`) or a malicious binary earlier on `PATH` runs as the user and can read
  or write the store.
- **Mitigation:** Small runtime dependency set (`jsonschema` only); CI pins
  GitHub Actions to full commit SHAs with `permissions: contents: read`; plugin
  bundles no third-party code beyond the installed package.
- **Residual:** No committed dependency lockfile or hash verification; the project
  does not verify plugin/wheel signatures. Same-user supply-chain compromise is
  outside the store's integrity model.
- **Evidence:** `pyproject.toml`; `.github/workflows/ci.yml`;
  `bin/verification-gate-hook`; `scripts/validate_plugin.py`.

### T-03 DNS rebinding / SSRF via the HTTP probe

- **Status:** mitigated (default), accepted (explicit opt-in).
- **Scenario:** A caller supplies a hostname that resolves to a private or
  loopback address, or a redirect to an internal target.
- **Mitigation:** URL scheme/credentials/length checks; DNS resolution happens
  before the request; loopback, private, link-local, multicast, reserved,
  unspecified and non-global addresses are refused unless
  `VERIFICATION_GATE_ALLOW_PRIVATE=1`; the connection is made to the validated
  socket address, so a second DNS answer cannot redirect the request; redirects
  are off by default, and opt-in redirects are limited to three same-host,
  same-scheme hops that are revalidated; response cap and timeout apply.
- **Residual:** The opt-in deliberately allows private targets. Public GET
  requests can still have side effects on fragile services; no authentication is
  sent; there is no egress firewall, proxy policy or IP allowlist beyond the
  global/private split. A host with multiple addresses is tried in order, all
  validated.
- **Evidence:** `probe._blocked_address`, `_resolve_target`, `_connect`,
  `_single_request`, `_validate_redirects`; MCP `probe_http`;
  `tests/adversarial/test_http_policy.py` (DNS rebinding, redirect, cap tests).

### T-04 Live git remote verification is opt-in and bounded

- **Status:** mitigated (opt-in), accepted (default local-only).
- **Scenario:** A user reads `git_changes_pushed` as proof that the remote has the
  commit. By default the claim still compares local refs only. With
  `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`, the engine additionally runs one
  read-only `git ls-remote`; the MCP `verify_git_remote` tool delegates to the same
  validator when it is available.
- **Mitigation:** Remote names or URLs must be configured and must match a strict
  `file://`/`https://`/`ssh://` allowlist; transport helpers (`ext::`, `fd::`,
  `::`), option-like values, whitespace and control characters are rejected before
  git runs. The probe uses a fixed argv, `GIT_CONFIG_GLOBAL=/dev/null`,
  `GIT_CONFIG_NOSYSTEM=1`, `GIT_TERMINAL_PROMPT=0`, `GIT_SSH_COMMAND="ssh
  -oBatchMode=yes"`, an empty credential helper, no `HOME`, and a bounded timeout.
  The engine only upgrades a claim when the remote SHA matches; a mismatch is
  `CONTRADICTED`, an unreachable remote is `missing`.
- **Residual:** The observation is true only at probe time; DNS/TLS/SSH
  interception, a lying remote, force-pushes after the probe and credentials
  unavailable in the sanitized environment remain. Live mode is not the default,
  and the live evidence participates only alongside a push observation; without
  one the claim stays unverified.
- **Evidence:** `validators/git.py::validate_remote_state`,
  `_validate_remote`, `_remote_url_allowed`, `_remote_env`, `repository_identity`;
  `engine._run_validators` and `_eval_git_pushed` (`VERIFICATION_GATE_VERIFY_GIT_REMOTE`);
  `tests/unit/test_git_remote.py`, `tests/unit/test_engine_git_remote.py`.

### T-05 Release registry probes

- **Status:** mitigated (supported registries), accepted (residual).
- **Scenario:** A release claim is checked against a package registry. The engine
  now performs a read-only probe for GitHub Releases, PyPI and npm when both
  `registry` and `release` parameters are present (unless
  `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`).
- **Mitigation:** Fixed registry hosts; release values are parsed and quoted into
  the URL path; one GET; no redirects; response body cap and timeout; only JSON
  metadata is interpreted; `published`/`not_found`/`error` are recorded as
  `publication` evidence with independent-validator provenance; the body is never
  stored. Unsupported registries never call the network.
- **Residual:** Registry API caching, propagation delay, private registries,
  deleted releases after the probe, registry compromise and TLS/DNS interception
  are outside the guarantee. The probe proves an API response, not installability
  or package integrity.
- **Evidence:** `validators/release.py` (`probe_release`, `_probe_github`,
  `_probe_pypi`, `_probe_npm`, `_http_get`); `engine._run_validators`;
  `tests/unit/test_release.py`, `tests/unit/test_engine_release_probe.py`.

### T-06 Cross-session, cross-subagent and cross-task reuse

- **Status:** mitigated (session scope), open (task scope).
- **Scenario:** A claim in session A references evidence from session B, a
  subagent reuses a sibling's evidence, or a client reads another task record in
  the same project.
- **Mitigation:** `evidence_ref` resolution requires a valid signed record in the
  same project store; `scope.session_id` rejects other-session records; the Stop
  hook evaluates only its session and uses a non-null sentinel when the payload
  has no session; project state is namespaced by `SHA-256(realpath(root))[:16]`.
  Assessments do not persist a session id, so `get_session_status(session_id)`
  filters by the session ids of the evidence they considered
  (`session_filter="evidence_linkage"`), which is a heuristic.
- **Residual:** `agent_id` is recorded but not used to isolate sibling subagents;
  the task store is project-scoped, so any same-user MCP client can read or append
  to any task; a same-user process can append records with any session id.
- **Evidence:** `evidence.project_id_for`; `engine._evaluate` session filter;
  `adapter._NO_SESSION`; `mcp._session_assessments`;
  `tests/adversarial/test_store_tamper.py::test_cross_project_evidence_reference_is_not_resolved`;
  `tests/integration/test_mcp_tools.py::test_session_status_filters_by_evidence_session`.

### T-07 Policy and task-store tampering

- **Status:** open (unsigned state), mitigated (policy fingerprint).
- **Scenario:** A user or agent edits `verification-gate.toml`, a task JSON file,
  or the plugin/hook configuration to weaken what must be proven. Task records
  store a `policy_fingerprint`, but the files are plain JSON without HMAC or a
  chain.
- **Mitigation:** `policy.py` rejects unknown keys at every level and computes a
  fingerprint over canonical JSON; `tasks.py` records the fingerprint at task
  start and reports `policy_mismatch` if a later evaluation uses a different
  policy; MCP `begin_task` loads the project policy (or a fixed empty default)
  and reports `policy_source`/`policy_fingerprint`; CLI `task evaluate --policy`
  performs the fingerprint check. Task files are written atomically with `0600`
  and portable locking.
- **Residual (v0.3):** CLI/MCP have full task evaluation/completion
  (`evaluate_task`/`task complete`); Python `TaskStore.evaluate_task(policy=None)` skips
  fingerprint comparison. Explicit requirements passed to `task begin`/`begin_task`
  override policy-derived requirements while the policy fingerprint is still recorded.
  `[verification] mode` in TOML is not read by hooks. Non-claim policy fields
  (`required_branch`, `remote`, etc.) are validated metadata not materialized into task
  requirements in 0.3 (`policy check` reports this). Example policy parses. Same-user edits
  to task JSON are undetectable.
- **Evidence:** `policy.py`; `tasks.py`; `tests/unit/test_policy.py`;
  `tests/integration/test_policy_cli.py`; `tests/standalone/`;
  `docs/v0.3/POLICY_ENFORCEMENT_REPORT.md`.

### T-08 Storage rotation / key rotation

- **Status:** accepted (not implemented), open (operational risk).
- **Scenario:** The signing key is compromised or a log grows until unusable.
  There is no rotation procedure. Deleting or replacing `signing.key` makes every
  line fail HMAC verification; appends are refused until the log is removed,
  destroying history. Deleting the state directory has the same effect. A
  truncated log is detected on load, but `load()` still returns the valid prefix;
  the engine distrusts it whenever errors are non-empty.
- **Mitigation:** Key creation is serialized (`signing.key.lock`), uses
  `O_EXCL|O_CREAT` with `0600`; tampering is detected; appends refuse to extend a
  broken log; `verification-gate health` reports store integrity and lock backend.
- **Residual:** No key rotation, per-project keys, segmented logs, checkpoints or
  retention. One key covers all projects under the state directory; no forward
  security after key exposure. Locking is portable (`fcntl`/`msvcrt`, with a no-op
  fallback), but Windows CI has not been executed locally.
- **Evidence:** `evidence._ChainLog._read_key/append/load`;
  `EvidenceStore.__init__` (shared key); `locking.py`; `cli._cmd_health`;
  `tests/adversarial/test_store_tamper.py` (key deletion, tamper, append refusal,
  concurrency); `tests/integration/test_health.py`.

### T-09 Hook lifecycle events are audit records, not evidence

- **Status:** accepted (by design), open (expectation gap).
- **Scenario:** `SessionStart`, `UserPromptSubmit`, `TaskCompleted`,
  `PostToolBatch`, `PreCompact`, `PostCompact`, `Interrupt`, `StopFailure`,
  `CwdChanged`, `DirectoryAdded`, `WorktreeCreate` and `WorktreeRemove` append
  `context_summary` records. A reader might treat a recorded `task_id`,
  `worktree_create` or `interruption` as verified state.
- **Mitigation:** `context_summary` is in `UNTRUSTED_EVIDENCE_TYPES` and
  `conversation_summary` is in `UNTRUSTED_PROVENANCE`; the engine ignores both.
- **Residual:** `TaskCompleted` does not enforce requirements; `PostToolBatch`
  does not reconcile contradictions; `PreCompact` cannot list assessments by
  session because assessment records are not session-tagged, so its ledger counts
  zero assessments. These handlers add audit noise, not protection.
- **Evidence:** `adapter` lifecycle handlers; `models.UNTRUSTED_EVIDENCE_TYPES`;
  `engine._evaluate`; `adapter._handle_pre_compact`.

### T-10 Plugin/MCP surface vs. task and policy workflow

- **Status:** open (partial wiring), mitigated (documented).
- **Scenario:** The MCP server registers 14 tools (`claim_evidence`, `get_claim`,
  `list_evidence`, `verify_filesystem`, `verify_git`, `verify_git_remote`, `probe_http`,
  `begin_task`, `get_task`, `register_requirements`, `add_task_evidence`,
  `evaluate_task`, `get_session_status`, `get_verification_report`). The full
  begin → attach evidence → evaluate/complete → report workflow is available over stdio
  without Claude Code (see STANDALONE MCP_INDEPENDENT_VALIDATION.md).
- **Mitigation:** `get_task` returns `evaluated: false` (or equivalent note) and
  states that requirements are not evidence; engine/assessment schemas do not
  include task or policy fields; docs distinguish task tracking from verification.
- **Residual (v0.3):** `evaluate_task(complete=true)` is required to mark a task
  completed; requirements without evidence refs rely on built-in validators or explicit
  evidence attachment. `begin_task` fails visibly if project policy is invalid. Explicit
  requirements override policy-derived requirements (documented limitation).
- **Evidence:** `mcp/server.py` tool registrations; `mcp/server.py::get_task`;
  `tasks.py`; `policy.py`; `tests/integration/test_mcp_tools.py`.

## 5. Attack surface by component

### 5.1 Evidence store (`evidence.py`)

- **Write path:** `append()` holds an exclusive advisory `file_lock` on
  `projects/<id>/store.lock` (implementation via `fcntl`/`msvcrt`, see
  `locking.py`), loads and verifies the whole log, appends one canonical JSON
  envelope, flushes and `fsync`s. It refuses to append when the existing log
  fails verification or lacks a trailing newline.
- **Read path:** verifies envelope shape, `seq`, `prev_hash` and HMAC-SHA256 per
  line; returns the valid prefix plus an error; never silently repairs.
- **Keys:** one 32-byte key per state directory at `signing.key`, created with
  `O_EXCL` and mode `0600`; first creation serialized by `signing.key.lock`.
  Permissions are set at creation, not re-checked on read.
- **Redaction:** `redact_secrets()` is best-effort and applied before storage.

### 5.2 Validators (`validators/filesystem.py`, `validators/git.py`, `validators/release.py`)

- **Filesystem:** `lstat` on a contained path; final component never followed;
  `O_NOFOLLOW` hashing in 1 MiB chunks up to 512 MiB; `..` rejected in relative
  paths; absolute paths must resolve inside the root.
- **Git (local):** fixed argv (`rev-parse`, `status --porcelain=v1 -z`,
  `merge-base --is-ancestor`), 5 s timeout, no network.
- **Git (live, opt-in):** `git ls-remote` with URL/name allowlist, sanitized
  environment and bounded timeout as described in T-04.
- **Repository identity:** reports toplevel, git dir, common dir and worktree
  layout without network; used to scope remote probes.
- **Release:** one HTTPS GET to a fixed GitHub/PyPI/npm endpoint; path values are
  encoded; no redirects; capped JSON-only interpretation; body not stored.

### 5.3 Engine (`engine.py`)

- **Schema validation:** strict `additionalProperties: false` at every level;
  RFC 3339 timestamps; caller-supplied status/claim id rejected.
- **Provenance gating:** only `observed_tool_result` and `independent_validator`
  can satisfy requirements.
- **Scope:** `session_id` filter and `root` containment.
- **Freshness:** `max_evidence_age_seconds` (1–604800) and `expires_at`; future
  observations (>60 s) ignored.
- **Optional network observations:** live git remote only with
  `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`; release probe unless
  `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`; both are read-only and bounded.
- **Precedence:** `CONTRADICTED > VERIFIED > PARTIAL > STALE > UNVERIFIED`.

### 5.4 CLI (`cli.py`)

- 256 KiB payload cap before JSON parse; `realpath` containment for roots.
- `probe http` with URL validation, timeout 1–60 s, SSRF policy and no redirects.
- `hook claude-code --event … --mode …` maps CLI event names to official names.
- `health` reports engine/schema versions, project id, mode, enforcement state
  (`ACTIVE`/`DEGRADED`/`DISABLED`/`MISCONFIGURED`), store integrity, lock backend,
  bundled-plugin presence and MCP importability.
- `plugin path|show` inspects the bundled plugin; `schema --check DIR` compares
  generated schemas.
- `policy init|check` writes/validates a strict `verification-gate.toml` and prints
  its fingerprint; `task list|status|evaluate` reads/evaluates task requirements
  and reports per-requirement status, including `policy_mismatch`.
- Exit codes: 0 success/VERIFIED, 1 valid-negative/not found, 2 invalid input,
  3 internal/store error.

### 5.5 MCP server (`mcp/server.py`)

- stdio only; stdout reserved for protocol; diagnostics on stderr.
- 14 fixed tools; no shell and no arbitrary file write. The only write outside
  the evidence store is the project task JSON file under the state directory.
- `claim_evidence`/`get_claim`/`list_evidence` share the CLI engine and schema.
- `verify_filesystem`/`verify_git` return validator observations without recording
  them; `verify_git_remote` delegates to the live validator when present;
  `probe_http` records one HTTP evidence item and applies the SSRF policy.
- `begin_task`/`register_requirements` validate claim-type parameters and reject
  evidence/status fields; `get_task` reports `evaluated: false`; session/report
  tools aggregate engine assessments only. Task evaluation is CLI/library-only.
- `VERIFICATION_GATE_ROOT` selects the project root; otherwise cwd.

### 5.6 Claude Code adapter and plugin

- **Collectors:** `PostToolUse`/`PostToolUseFailure` (Bash only) record typed
  `process`/`test_run` evidence and return the evidence id.
- **Enforcement:** `Stop`/`SubagentStop` detect claims with the layered detector
  and evaluate same-session evidence; advisory emits `systemMessage`; strict
  emits `decision: block` up to three consecutive blocks per
  `(session_id, agent_id, event)`, then allows with a warning. Evidence, task and
  hook-state locks all use the portable `file_lock`.
- **Lifecycle:** other configured events write untrusted `context_summary` notes
  or advisory text only.
- **Fail-open:** malformed/oversized input, unknown mode or internal error →
  stderr diagnostic, exit 0, no stdout.
- **Plugin:** `bin/verification-gate-hook` (plus a `.cmd` wrapper) resolves the
  plugin root and a `verification-gate` executable (PATH, plugin `.venv`, or
  parent `.venv`). `hooks/hooks.json` wires 16 events; MCP is
  `alwaysLoad: true`, so a missing executable surfaces as an MCP startup failure.

## 6. Threat scenarios and outcomes

| Scenario | Outcome |
|---|---|
| Agent submits `{"status": "VERIFIED"}` | Schema rejection; CLI exit 2; MCP `ToolError` |
| Agent includes inline evidence with trusted-looking provenance | Ignored as inline/agent-reported; listed in `ignored_evidence` |
| Agent references another session's evidence | Ignored as `scope_mismatch` when the claim/hook has a session id |
| Agent reuses a stale record after a change | `STALE` or `UNVERIFIED`; `stale_evidence` reported |
| Same-user edits a log line | Next load detects HMAC/chain failure; all stored evidence distrusted; appends refused; validators still run |
| Same-user deletes `signing.key` | Evidence untrusted; append refused; DoS until state is recreated |
| Same-user edits a task JSON | No integrity check; task requirements/evidence refs can change silently |
| Git repo path is a symlink escaping the root | `_repo_dir` resolves realpath and rejects it before invoking git |
| Claim path is `../../etc/passwd` | Schema/validator reject; absolute paths must resolve inside root |
| `git_changes_pushed` remote is `origin; rm -rf /` | Schema pattern rejects spaces/`;`; validator rejects before git |
| Live remote name holds an `ext::` URL | `git remote get-url` result fails the URL allowlist; no network probe |
| Probe URL is `https://internal:8080/...` | Refused by default (`destination_blocked`); allowed only with `VERIFICATION_GATE_ALLOW_PRIVATE=1` |
| Probe host rebinds DNS to a private IP | Resolution is checked and the validated IP is pinned (test covers rebinding) |
| Probe redirects cross-origin to credentials | Redirect rejected; URL not echoed |
| Release probe is rate-limited / returns 5xx | `error` publication observation; claim is `PARTIAL`, not `VERIFIED` |
| Hook input > 2 MiB | Rejected, stderr diagnostic, exit 0, no block |
| Plugin mode is `strict` in user config | Not read; CLI reads `VERIFICATION_GATE_MODE` if exported, otherwise `advisory` |
| Project settings and plugin both define hooks | Hooks run twice; evidence duplicated; enforcement may differ |
| `TaskCompleted` marks a task done | Untrusted `context_summary` only; no requirement check, no block |
| `begin_task` registers requirements | Stored as claim specifications; `evaluated: false`; no automatic MCP gate |
| `verification-gate.toml` is edited after task start | Fingerprint mismatch is detected by CLI/library `task evaluate`, not by MCP |

## 7. Residual risks (accepted)

1. **Same-user attacker (explicit):** any process running as the user can rewrite
   the log, key, engine, plugin configuration, task JSON, or store API, and can
   forge observations. HMAC/chain is tamper-evident against accidental or partial
   modification, not against this attacker.
2. **Network truth is time-bound:** live git `ls-remote`, HTTP probes and release
   registry checks observe one moment; they do not prove ongoing state. Live git
   is opt-in.
3. **Probe egress:** public hosts are allowed; private targets require an explicit
   env opt-in. No authentication, proxy policy or egress firewall.
4. **Hook bypass:** hooks can be disabled; fail-open is deliberate; enforcement
   health is reported only by the manual `health` command.
5. **Human/agent intent:** the gate checks explicit parameters and a layered
   pattern detector, not intent; already-displayed text cannot be retracted.
6. **TOCTOU:** a file/branch/endpoint/registry can change after observation.
7. **No rotation/retention:** logs grow forever; key rotation is manual and
   destructive; one key covers all projects. Locking is portable but Windows CI
   has not been executed here.
8. **Partial task/policy wiring:** task tools store requirements and a policy
   fingerprint but do not gate completion; `tasks.py` evaluation is library-only;
   (v0.3 note: example policy now parses; plugin `userConfig` was removed; these historic items are superseded by the release audit docs.)
9. **No live Claude Code test or formal audit:** Claude Code was not installed in
   the development environment; no third-party security review or field study
   exists. One MCP integration test currently disagrees with the live
   `verify_git_remote` implementation.

## 8. Integrity verification checklist (pre-publication)

- [ ] No secrets, tokens, or credentials in source, tests, docs, or plugin files
- [ ] `.gitignore` excludes `.venv`, caches, `dist`, `.verification-gate`, `.DS_Store`
- [ ] `git diff --check` clean
- [ ] `ruff check .` passes
- [ ] `mypy` passes (strict)
- [ ] Full test suite passes (`pytest`)
- [ ] `.claude-plugin/plugin.json`, `hooks/hooks.json` and `.mcp.json` parse
- [ ] `claude plugin validate` passes, or its failure and blocker are documented
- [ ] `python -m verification_gate health` reports `ACTIVE`/`DISABLED` as expected
- [x] Benchmark runner reports 111/111 (synthetic corpus; 32-case historical segment included)
- [ ] Package builds (`python -m build`) and installs in clean venvs
- [ ] Schema files in `schemas/` match `verification-gate schema --check schemas/`
- [ ] README, INTEGRATIONS, LIMITATIONS and CHANGELOG reflect the actual tree
- [ ] Live Claude Code test documented, or the blocker declared explicitly
