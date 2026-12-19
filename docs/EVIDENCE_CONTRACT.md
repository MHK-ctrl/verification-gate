# Evidence Contract (schema `1.0`)

This document defines what `verification-gate` accepts as evidence, how a claim is
evaluated, and why a status is assigned. It describes the implementation in
`src/verification_gate/` as of engine `0.2.0`, schema `1.0`, including the Claude
Code plugin scaffolding and the optional live git/release observations present in
the working tree on 2026-12-18. The generated JSON Schemas under `schemas/` are
the machine-readable counterpart of this document.

## 1. The one rule

> A completion claim is `VERIFIED` only when fresh evidence from a trusted gate
> collector or independent validator satisfies every requirement of that claim
> type. The claimant never supplies a status, provenance, or result.

Everything else in this contract follows from that rule.

## 2. Claim submission

The caller submits a claim (Python: `VerificationEngine.claim_evidence(payload)`
or its alias `submit_claim`; MCP: the `claim_evidence` tool; CLI:
`verification-gate claim`). The payload is validated against
`schemas/claim-submission.schema.json` with `additionalProperties: false`.

| Field | Required | Meaning |
|---|---|---|
| `schema_version` | yes | Must be exactly `"1.0"`. |
| `claim_type` | yes | One of the ten claim types in §5. |
| `subject` | yes | Short identifier of what the claim is about (1–300 chars). |
| `requested_assertion` | yes | The completion statement being evaluated (1–500 chars). |
| `description` | no | Optional free-text context (≤ 2000 chars). Not used for evaluation. |
| `scope` | no | `{root, target, session_id, environment}`. All optional. |
| `parameters` | yes | Claim-type-specific parameters, validated by §5. Unknown keys are rejected. |
| `evidence` | yes | Up to 50 entries; may be empty. Either `{"evidence_ref": "ev_…"}` or an inline evidence object. |
| `max_evidence_age_seconds` | no | Integer in `[1, 604800]`; defaults per claim type. |

Forbidden by the schema: `status`, `claim_id`, `supported`, `allowed_to_claim`,
`provenance` on inline evidence, unknown top-level fields, and any unknown field in
`parameters` or `scope`. A submission carrying `"status": "VERIFIED"` is rejected
with a schema error (CLI exit code 2; MCP `ToolError`), not silently accepted.

### 2.1 References vs. inline evidence

- `{"evidence_ref": "ev_<hex>"}` names a record previously written to the local,
  HMAC-protected evidence store. The record's own type, provenance, observation
  time, and session are used.
- An inline object `{"type", "details", "observed_at"?, "notes"?}` is never stored
  and never trusted. The engine lists it under `ignored_evidence` with kind
  `inline_<type>` and reason "inline evidence is agent-reported, not independently
  observed; it was ignored". The submission has no way to label inline evidence
  as observed or validated.

Only evidence explicitly referenced by the submission is considered, except in the
Claude Code Stop/SubagentStop hook path (`evaluate_for_hook`), which materializes
references to all recorded evidence for the current session (bounded to the 100
most recent records). Built-in validators (§5) always run fresh at evaluation time
for filesystem and git claim types; their observations are listed in
`evidence_considered` with `"source": "validator"` and are not persisted to the
evidence store.

The `evidence` array is **required but may be empty** (`minItems` is not set). A
filesystem or git claim can therefore reach `VERIFIED` from the in-process
validator alone; process, HTTP, deployment and release claims cannot.

### 2.2 Provenance and fields in 0.2.0

**No new provenance values** were added: the four values in §3 still cover every
record. The evidence-record and assessment schemas are still `1.0`; the only
schema change is `engine_version` `0.2.0`.

Newly possible evidence *details* (not top-level fields):

- `git` with `operation: "remote_state"` — a live `git ls-remote` observation
  (`remote_sha`, `remote_exists`, `in_sync`, `method: "ls-remote"`, `remote_url`,
  `local_sha`), recorded by `validators/git.py::validate_remote_state` with
  `provenance: independent_validator`.
- `publication` from the built-in release probe — `registry`, `release`,
  `status` (`published`/`not_found`/`error`), `url`, `method`, and
  `observed_by: "verification-gate.validators.release"`, with
  `provenance: independent_validator`.

**No policy fingerprint, task id, worktree identity or session id is stored on the
evidence record or assessment.** Task and policy state live outside the evidence
contract:

- `src/verification_gate/tasks.py` keeps one JSON record per task under the project
  state directory with `task_id`, `policy_fingerprint`, requirements and evidence
  refs. It is a requirement tracker; it is not evidence and it is not read by the
  engine's status computation.
- `src/verification_gate/policy.py` parses `verification-gate.toml` and computes a
  SHA-256 fingerprint over the canonical policy. MCP `begin_task` loads the
  project policy (or a fixed empty default) and records its fingerprint; the CLI
  `task evaluate --policy` compares it and reports `policy_mismatch`. MCP has no
  evaluate/complete tool.
- `validators/git.py::repository_identity` reports `toplevel`, `git_dir`,
  `common_dir` and `is_worktree` for a repository. The engine does not persist this
  as evidence; it is used to scope the live remote probe.

The plugin lifecycle hooks write only `context_summary` records (provenance
`conversation_summary`) whose `details` may contain a `task_id`, `session_source`,
`project_root`, `worktree_create`/`worktree_remove`, `path`, `branch`,
`interruption`, `stop_failure`, `cwd_changed`, `directory_added`, `ledger`,
`compact_summary`, `batch_size` or `tool_names`. Those keys are audit metadata:
`context_summary` is always untrusted (§3), so none of them can satisfy a
requirement. No field is promoted into claim semantics by its presence.

## 3. Provenance levels

| `provenance` value | Trusted? | Typical source | Effect |
|---|---|---|---|
| `observed_tool_result` | yes | Gate-owned Claude Code `PostToolUse` / `PostToolUseFailure` collector | Can satisfy requirements when fresh and in scope. |
| `independent_validator` | yes | In-process filesystem/git validators, CLI HTTP probe, or an integrator's independent check | Can satisfy requirements when fresh and in scope. |
| `agent_reported` | no | A statement recorded by or on behalf of the agent | Ignored (`provenance_agent_reported`). |
| `conversation_summary` | no | Compacted or summarized conversation context | Ignored (`provenance_conversation_summary`). |

Two evidence **types** are also never evidence regardless of recorded provenance:
`agent_assertion` and `context_summary`. They are always ignored with kind
`recorded_agent_assertion` or `recorded_context_summary`.

The plugin lifecycle handlers (`SessionStart`, `UserPromptSubmit`, `TaskCompleted`,
`PostToolBatch`, `PreCompact`, `PostCompact`, `Interrupt`, `StopFailure`,
`CwdChanged`, `DirectoryAdded`, `WorktreeCreate`, `WorktreeRemove`) write
`context_summary` records with `conversation_summary` provenance. They are useful
for audit and for showing context to the agent, but they are **never evidence** and
cannot verify a claim. In particular, a recorded `task_id` or
`worktree_create: true` does not prove that a task or worktree operation succeeded
in the sense of a claim type.

The store's `append` API accepts every provenance value because honest collectors
may need to record untrusted context for inspection. Only collectors trusted by the
deployment can write records; the trust boundary is discussed in
`THREAT_MODEL.md`. Self-reported evidence cannot verify a claim even if it reaches
the store with a trusted-looking provenance string, because an agent has no
legitimate tool for appending records (the MCP server and hook adapter offer no
such interface).

## 4. Statuses and precedence

Status is computed by the engine from a requirement map. Each requirement receives
one of `satisfied`, `missing`, `incomplete`, `stale`, or `contradicted`. The status
is chosen in this order:

1. **`CONTRADICTED`** — any requirement is contradicted (a trusted, fresh
   observation of the relevant subject shows the claimed state does not hold), or
   the latest group of relevant observations contains both a negative and no
   overriding later positive. Conflicting observations with the same timestamp are
   treated as contradiction.
2. **`VERIFIED`** — every requirement is `satisfied`. `supported` and
   `allowed_to_claim` are `true` only in this state.
3. **`PARTIAL`** — at least one requirement is `satisfied` or `incomplete`, and none
   is contradicted. Something was observed, but not everything needed to confirm
   the claim. An agent may accurately describe what was established, but the
   requested completion assertion is not verified.
4. **`STALE`** — no fresh relevant evidence exists, but relevant evidence exists
   outside its freshness window or past `expires_at`. Re-observation is required.
5. **`UNVERIFIED`** — no trusted relevant evidence exists, references could not be
   resolved, the store failed its integrity check, or the subject is out of scope.

"Latest observation wins" applies **only** to evidence with the same relevance
key (same claim type, command, path, URL, remote/branch, or environment as
applicable) when timestamps differ. Evidence older than the newest relevant item in
that group is ignored for that evaluation; among items with the identical newest
timestamp, any negative observation forces `CONTRADICTED`. Stale evidence is
excluded before this comparison.

### 4.1 Assessment fields

`submit_claim`/`claim_evidence` returns, persists, and the MCP server returns the
assessment defined by `schemas/claim-assessment.schema.json`:

- `claim_id` — engine-generated `claim_<24 hex>`; caller cannot supply it.
- `status`, `supported`, `allowed_to_claim` — computed; the last two are true iff
  `status == "VERIFIED"`.
- `reason` — human-readable explanation grounded in evidence IDs.
- `requirements` — requirement map.
- `missing_evidence` — requirements that are `missing`, `incomplete`, or `stale`.
- `stale_evidence` — IDs of stale evidence that prevented verification.
- `contradicted_by` — IDs of trusted evidence that contradicted the claim.
- `unresolved_evidence` — referenced IDs that were unknown, unavailable, or
  untrusted because the store failed integrity checks.
- `ignored_evidence` — entries `{kind, evidence_id, reason}` for untrusted,
  inline, future-dated, or out-of-scope evidence.
- `evidence_considered` — fresh evidence actually used (cap 100, newest first;
  validators included).
- `evaluated_at` — engine clock time (UTC, RFC 3339).
- `validated_until` — `evaluated_at` + the applied maximum evidence age. It is an
  informational horizon, not a guarantee that the underlying state cannot change.

Assessments are stored in a signed, hash-chained per-project log and can be read
with `verification-gate inspect CLAIM_ID`, the CLI/MCP claims APIs, or
`EvidenceStore.get_assessment`.

### 4.2 Freshness and scope

- Default maximum evidence age per claim type is defined in
  `models.DEFAULT_MAX_EVIDENCE_AGE` (5 minutes for file/git-state/HTTP claims,
  10 minutes for push/deployment claims, 1 hour for command/test/release claims,
  and at most 7 days when overridden).
- A record is stale when `now - observed_at > max_evidence_age_seconds`, or when
  `expires_at` is set and `expires_at <= now`.
- A record whose `observed_at` is more than 60 seconds in the future is ignored and
  listed under `ignored_evidence` as `future_dated`.
- Records have timestamps and metadata but are not cryptographically tied to a
  specific wall-clock moment; a forged record written by a process with write
  access to the store is outside the trust model.
- If the claim specifies `scope.session_id`, evidence recorded for another session
  (including a record with no session) is ignored. The Stop/SubagentStop hook
  automatically filters to the hook's `session_id`.
- `scope.root` selects a subdirectory inside the evaluated project root. It must
  resolve (after symlinks) to an existing directory inside the root. All validator
  paths are contained within that root. `scope.root` cannot expand the allowed
  area.
- `scope.target` is a fallback path for `file_exists`, and a fallback URL for
  `deployment_healthy` when it starts with `http://` or `https://` (the engine
  copies it into `parameters.url` before validation). `file_hash_matches` requires
  `parameters.path` because the schema mandates both `path` and `sha256`. Other
  claim types do not read `scope.target`.

### 4.3 Integrity failure handling

Evidence and assessment logs are JSONL files in which every line is
`{"body": …, "signature": …}`, signed with HMAC-SHA256 using a random 32-byte key
stored at `<state_dir>/signing.key` (mode `0600`), and chained with `seq` and
`prev_hash` (SHA-256 of the previous line). If any line fails verification, loading
returns the valid prefix plus an error. The engine then:

- refuses to trust any stored evidence (`unresolved_evidence` / store error note);
- reports integrity errors in the CLI `validate`-adjacent operations and hook
  stderr; `EvidenceStore.integrity_errors()` exposes them;
- still allows in-process independent validators (filesystem, git) to observe
  current state, because they do not depend on the log;
- never upgrades a claim to `VERIFIED` because of tampered evidence.

`EvidenceStore.append` refuses to append when the existing log fails verification,
so a tampered log is not silently extended.

Storage notes:

- Each log has a signed `<log>.head` checkpoint beside it containing
  `version`, `seq`, `last_hash`, `records` and `log`. On load, the checkpoint is
  verified against the JSONL count/last hash; a shortened or deleted suffix is
  reported as suffix truncation instead of being silently accepted. The head is
  written under the same lock and key, and lives under the same trust boundary:
  a same-user attacker can remove or rewrite both files.
- The signing key is **shared by every project** under a state directory
  (`<state_dir>/signing.key`). Each project has its own `evidence.jsonl` and
  `assessments.jsonl` under `projects/<project_id>/`, chained independently.
- `project_id` is `SHA-256(realpath(project_root))[:16]`. Two paths to the same
  real directory share a project namespace; a copy is a different project.
- The evidence store uses the portable `file_lock` from
  `src/verification_gate/locking.py` (`fcntl`/`msvcrt`, or a no-op fallback when
  neither is available). Windows CI has been added but not executed locally.
- There is **no key rotation and no log rotation/retention** in this tree. Deleting
  or replacing the key makes existing lines fail verification; appends are then
  refused. Deleting the log or state directory destroys history. See
  `LIMITATIONS.md` L24/L26.
- `append` also refuses when an existing log is missing its trailing newline,
  because the chain's last-line hash cannot be computed unambiguously.

## 5. Claim types and requirements

Parameters are validated strictly by `schema.py`. Timestamps in evidence are
RFC 3339 with an explicit timezone. All details objects are validated only for
size (`≤ 40` keys) and are interpreted defensively by the engine.

### 5.1 `command_succeeded`

- **Parameters:** `command` (optional, 1–2000 chars). When provided, evidence must
  have an equal command after whitespace normalization; when omitted, any
  process/test-run evidence from the referenced set is considered.
- **Evidence types used:** `process`, `test_run`.
- **Required details:** `completion`, `exit_code`, `background`.
- **Requirements:** `process_completed`, `exit_code_zero`.
- **Satisfied:** latest relevant group has `completion == "completed"`,
  integer `exit_code == 0`, and `background is not True`.
- **Contradicted:** latest relevant group includes any item with completion
  `timed_out`, `killed`, `interrupted`, `failed`, or `error`, or an integer
  `exit_code != 0`, or a non-zero exit at the same newest timestamp as a zero
  exit.
- **Partial:** process started or still running (`background: true` or
  `completion: "started"`), or completed without an observed exit code.
- **Limits:** A command's exit status says nothing about whether it did what the
  agent intended (see `LIMITATIONS.md`), and only the referenced command's
  evidence is matched. In the Stop/SubagentStop hook path no `command` parameter is
  available, so **any** fresh completed `process`/`test_run` record for the session
  can satisfy the claim; the hook cannot know which command the prose referred to.

### 5.2 `tests_passed`

- **Parameters:** `command` (optional, same matching rule), `framework` (optional
  label, informational).
- **Evidence types used:** `test_run` only. Plain `process` records do not satisfy
  a test claim.
- **Required details:** `completion`, `exit_code`, `report_complete`, and integer
  `collected`, `passed`, `failed`, `skipped`, `incomplete`.
- **Requirements:** `test_run_completed`, `zero_exit_code`,
  `all_tests_passed_with_complete_counts`.
- **Satisfied:** completion is `completed`, exit code is `0`, `report_complete`
  is `true`, counts are non-negative integers, `collected > 0`,
  `passed + failed + skipped + incomplete == collected`, and `passed > 0` with
  `skipped == 0`. (A run where every test is skipped, or where some tests are
  skipped, does not establish that all tests passed.)
- **Contradicted:** bad completion, non-zero exit, integer `failed > 0`, integer
  `incomplete > 0`, or a completed run with `collected == 0`.
- **Partial:** completed with exit 0 and consistent counts but `passed == 0` or
  `skipped > 0`; missing/invalid/inconsistent counts or `report_complete` not
  `true`; started/not finished; completion without observed exit status.
- **Benchmark relevance:** counts must be parsed from real output by the
  collector; the engine never invents counts. Incomplete or truncated test output
  should leave counts `null` and `report_complete: false`.

### 5.3 `file_exists`

- **Parameters:** `path` is optional only if `scope.target` supplies it.
- **Evidence:** in-process independent filesystem validator, always re-run at
  evaluation time; recorded `filesystem` references are also considered if fresh.
- **Requirements:** `path_exists`, `regular_file`.
- **Satisfied:** target exists and is a regular file (not a directory, symlink,
  device, or FIFO).
- **Contradicted:** target is absent, or exists as a directory, symlink, or other
  non-regular entry. A final-component symlink is reported as `symlink` and is
  never followed, even if it points inside the root.
- **Partial:** permission error or other lstat failure prevented an observation.
- **Path rules:** relative paths are contained in the allowed root; `..`
  components are rejected in relative paths; absolute paths must resolve inside
  the root; the final component is inspected with `lstat` semantics.

### 5.4 `file_hash_matches`

- **Parameters:** `path`, `sha256` (64 hex chars; both required by the schema).
- **Evidence:** filesystem validator with content hashing.
- **Requirements:** `regular_file_exists`, `sha256_matches`.
- **Satisfied:** target is a regular file and its SHA-256 equals `sha256`
  (case-insensitive).
- **Contradicted:** target missing, not a regular file, or hash differs.
- **Partial:** file is a regular file but cannot be hashed (read error or larger
  than 512 MiB).
- **Limits:** The file is read with `O_NOFOLLOW`; the hash reflects the file at
  evaluation time and does not prove who produced it or that it was not later
  replaced.

### 5.5 `git_commit_exists`

- **Parameters:** `commit` (7–64 hex chars), `repo` (optional, default `.`),
  relative to or inside the allowed root.
- **Evidence:** read-only git validator (`git rev-parse --verify <commit>^{commit}`
  in a sanitized environment; fixed argv, no shell, 5-second timeout, no network).
- **Requirement:** `commit_object_exists`.
- **Satisfied:** commit resolves to a commit object; the full commit SHA is
  reported in `reason` / evidence details.
- **Contradicted:** git reports the object does not exist.
- **Unverified:** not a repository, repository path invalid/escaping, or git
  command failed/timed out.

### 5.6 `git_changes_committed`

- **Parameters:** `repo` (optional, default `.`), `commit` (optional, 7–64 hex
  chars).
- **Evidence:** read-only git validator (`rev-parse`, `status --porcelain=v1 -z`,
  optional `merge-base --is-ancestor`).
- **Requirements:** `worktree_clean`, `commit_exists_on_branch`.
- **Satisfied:** worktree has no staged, unstaged, or untracked entries and (a)
  when `commit` is supplied, it exists in the repository and is an ancestor of
  the current `HEAD` (i.e., on the current branch history); or (b) when `commit`
  is omitted, `HEAD` resolves to a commit on the current branch.
- **Contradicted:** any staged/unstaged/untracked change; requested commit missing
  or not reachable from current `HEAD`; repository has no commits.
- **Unverified:** not a git repository or git status failed.
- **Limits:** This proves the local working tree and branch state at evaluation
  time. It does not prove the changes are the intended ones, that a remote branch
  has them, or that history was not rewritten.

### 5.7 `git_changes_pushed`

- **Parameters:** `remote` (optional, default `"origin"`), `branch` (optional;
  validator uses the current branch when omitted), `repo` (optional, default `.`).
- **Evidence:**
  - recorded push observation: `process`/`test_run` with `command_kind:
    "git_push"` (optional `git_remote`, `git_branch` must match when present), or
    `git` evidence with `operation: "push"` and a `push_status` field;
  - read-only git validator observation (`operation: "push_state"`) comparing
    `refs/heads/<branch>` with `refs/remotes/<remote>/<branch>`;
  - optional live remote observation (`operation: "remote_state"`) produced by
    `git ls-remote` when `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`. When present, it
    takes precedence over the local tracking ref.
- **Requirements:** `push_confirmed`, `remote_tracking_matches_local`.
- **Satisfied:** the latest push observation shows a completed, non-background
  process with exit code `0` (or `push_status: "confirmed"`), **and** either the
  live remote request reports `in_sync: true`, or (when live mode is off) the
  independent validator observes the remote-tracking ref exists and equals the
  local branch SHA.
- **Contradicted:** push process completion in `timed_out`/`killed`/`interrupted`/
  `failed`/`error` or non-zero exit; `push_status` of `rejected`, `failed`, or
  `not_pushed`; a fresh validator observation showing an existing tracking ref
  that differs from the local SHA; or a live observation showing the remote
  branch exists with a different SHA.
- **Partial:** a confirmed push with no local remote-tracking ref (missing
  evidence does not prove the push failed), tracking ref matches but no fresh
  push confirmation exists, or a push is confirmed but the tracking/remote state
  is absent or unknown.
- **Unverified:** neither push observations nor tracking state are available and
  nothing relevant is stale.
- **Live remote limits:** live mode is opt-in, performs one read-only
  `git ls-remote`, and accepts only configured remote names or
  `file://`/`https://`/`ssh://` URLs from a strict allowlist (transport helpers
  such as `ext::` are rejected). It uses a sanitized environment without `HOME`,
  `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_SSH_COMMAND="ssh -oBatchMode=yes"`, and a
  bounded timeout. It can still be blocked by network, credentials or host
  configuration; in that case the requirement is `missing`, not `satisfied`.
  Without live mode, "remote-tracking" means the local
  `refs/remotes/<remote>/<branch>` ref and no network is contacted.

### 5.8 `http_endpoint_ok`

- **Parameters:** `url` (required, `http://` or `https://`, ≤ 2048 chars, no
  whitespace, no embedded credentials/`@`).
- **Evidence:** `http` records (typically from the CLI `probe http` command) whose
  `url` matches exactly after whitespace normalization. The claim is not sent to
  the network by the engine; a fresh probe must already have been recorded and
  referenced (or, in the hook path, recorded for the session).
- **Required details:** `url`, `completion`, `request_completed`, `status_code`,
  `response_complete`.
- **Requirements:** `request_completed`, `success_status_code`,
  `response_complete`.
- **Satisfied:** request completed, status code is an integer in `200..299`, and
  the response body was read to completion within the collector's cap.
- **Contradicted:** completion in `timed_out`, `killed`, `interrupted`, `failed`,
  or `error`; `request_completed: false`; or any integer status code outside 2xx.
- **Partial:** 2xx status but request/response completeness not established.
- **Consistency rule:** `probe http` uses a single request with a 4 MiB default cap
  (configurable 1 byte–16 MiB through the Python API), does not follow redirects by
  default, and records only status/metadata/hash. Private, loopback, link-local,
  multicast, reserved and unspecified destinations are refused unless
  `VERIFICATION_GATE_ALLOW_PRIVATE=1`; see §6. A larger body is recorded with
  `response_complete: false`, yielding at most `PARTIAL`.
- **Limits:** A single GET at one moment does not prove every endpoint, method, or
  user flow works. For URLs that require authentication, the probe does not accept
  URL credentials; use a collector that can produce evidence without embedding
  secrets in the URL. Optional redirect (`follow_redirects`/`max_redirects`), retry
  and expected status/content-type/header checks exist in the Python API; when a
  check does not match, the observation is unchanged and only the boolean
  (`status_matches`, `content_type_matches`, `missing_headers`) records it.

### 5.9 `deployment_healthy`

- **Parameters:** `url` (required unless `scope.target` supplies an http(s) URL),
  `deploy_command` (optional; when given, deploy-leg process evidence must match
  it exactly after whitespace normalization; when omitted, process evidence must
  have `command_kind: "deploy"`), `environment` (optional; when given, the
  deployment leg evidence must carry a matching `environment` field — evidence
  with no environment or a different environment does not count).
- **Evidence:**
  - deployment leg: `deployment` records with `status` and `environment`, or
    `process`/`test_run` deploy-command records;
  - health leg: `http` records for the URL.
- **Requirements:** `deployment_completed`, `health_check_passed`.
- **Satisfied:** deployment leg shows completed status (`succeeded`, `completed`,
  `success`, `deployed`) or a completed, non-background process with exit code 0;
  **and** health leg shows a completed request, 2xx status, and complete response.
- **Contradicted:** deploy status in `failed`, `rolled_back`, `cancelled`,
  `error`, `rejected`; bad deploy process completion or non-zero exit; health
  check failed to complete, returned a non-2xx status, or had a bad completion.
- **Partial:** only one leg is satisfied, or either leg is incomplete.
- **Stale:** neither fresh leg is available but stale relevant evidence exists.
- **Unverified:** neither fresh nor stale relevant evidence exists.
- **Limits:** A single health URL does not prove the whole deployment is healthy.
  The engine does not execute `deploy_command`; it only matches the recorded
  evidence.

### 5.10 `release_published`

- **Parameters:** `registry` (optional, ≤ 60 chars; case-insensitive match),
  `release` (optional, ≤ 120 chars; exact match). PyPI accepts
  `name@version`; a published version that differs from the requested one is
  reported as `not_found` rather than accepted.
- **Evidence:**
  - a recorded `publication` record with `registry`, `release`, and `status`,
    written by a trusted collector; **and/or**
  - a built-in probe observation created by the engine when **both** `registry`
    and `release` are supplied, no trusted recorded publication for that
    registry/release exists, and `VERIFICATION_GATE_DISABLE_RELEASE_PROBE` is not
    `1`. Supported registry aliases are GitHub Releases, PyPI and npm; the probe
    performs one read-only HTTPS GET to the registry API and records a
    `publication` observation only for `published` or `not_found` (probe
    `error`/`unsupported` outcomes are not added, so the claim remains
    `UNVERIFIED` absent other evidence), never the response body.
- **Requirement:** `publication_confirmed`.
- **Satisfied:** a relevant fresh record has `status` in `published`, `released`,
  or `live`.
- **Contradicted:** a relevant fresh record has `status` in `draft`, `failed`,
  `not_found`, `unpublished`, `deleted`, or `pending`.
- **Partial:** a relevant fresh record exists with any other status, or only
  stale publication records are available (stale handling follows the general rule).
- **Limits:** A probe observes one registry API response at one moment; caching,
  propagation delay, private registries, deleted releases after the probe, and
  unsupported registries all remain outside the guarantee. When the engine
  performs the probe it is an independent validator observation, not proof that
  the package is installable or that its contents are correct.
- **Requirement:** `publication_confirmed`.
- **Satisfied:** a relevant fresh record has `status` in `published`, `released`,
  or `live`.
- **Contradicted:** a relevant fresh record has `status` in `draft`, `failed`,
  `not_found`, `unpublished`, `deleted`, or `pending`.
- **Partial:** a relevant fresh record exists with any other status.
- **Limits:** Without an independent registry checker, this claim is only as good
  as the collector that wrote the `publication` record. The MCP server and hook
  adapter do not create such records from agent statements.

## 6. Built-in collector detail formats

These are the keys the Claude Code hook collector writes and the engine reads.
Extra keys are permitted by the evidence-record schema (up to 40 keys total), but
only the documented keys affect evaluation.

### Process / test-run (`process`, `test_run`)

| Key | Type | Meaning |
|---|---|---|
| `command` | string | Redacted, truncated command text. |
| `command_kind` | string | `test`, `git_push`, `git_commit`, `deploy`, or `generic`. |
| `completion` | string | `completed`, `timed_out`, `killed`, `interrupted`, `failed`, `started`, or `error`. |
| `exit_code` | int or null | Exit status if observed. |
| `background` | bool | Whether the tool ran with background execution. |
| `output_complete` | bool | Whether the collector saw complete, untruncated output. |
| `stdout_sha256`, `stderr_sha256` | string or null | Hashes only; raw output is never stored. |
| `stdout_bytes`, `stderr_bytes` | int or null | Byte counts. |
| `output_truncated` | bool | Whether output markers indicated truncation. |
| `duration_ms` | int or null | Tool duration when reported. |
| `framework` | string, optional | Test framework label (`pytest`, `jest`, …). |
| `report_complete` | bool, test_run only | True only when a complete summary was parsed and consistent. |
| `collected`, `passed`, `failed`, `skipped`, `incomplete` | int or null | Parsed test counts; null when not seen. |
| `git_remote`, `git_branch` | string or null | Push target hints when parseable; null if unknown. |
| `environment` | string, optional | Deployment environment when provided. |

### HTTP (`http`)

`url`, `method` (`GET`), `status_code` (int or null), `request_completed` (bool),
`response_complete` (bool), `completion` (`completed`/`timed_out`/`failed`),
`content_type` (string or null), `response_bytes` (int), `body_sha256` (string or
null), `error` (string or null, truncated). Optional keys appear only when the
caller asked for them: `attempts` (retries used), `redirects` (followed URLs) and
`final_url`, `expected_status`/`status_matches`,
`expected_content_type`/`content_type_matches`,
`required_headers`/`missing_headers`. These checks are observations; they never
change `completion` or the status code.

### Live remote git (`git`, `operation: "remote_state"`)

`remote`, `remote_url`, `branch`, `local_sha`, `remote_sha`, `remote_exists`,
`in_sync`, `method: "ls-remote"`, `error`. Produced only when live remote
verification is enabled (`VERIFICATION_GATE_VERIFY_GIT_REMOTE=1` for claims, or an
explicit `verify_git_remote` MCP call). Not stored by the engine; it is a fresh
validator item. It never fetches or writes.

### Release registry observation (`publication`)

From the built-in probe: `registry`, `release`, `status`, `url`, `version`,
`method: "GET"`, `status_code`, `content_type`, `response_bytes`, `body_sha256`,
`error`, `observed_by: "verification-gate.validators.release"`. Body content is
never stored. Continue to accept `publication` records from other trusted
integrators with the same `status` vocabulary.

### Deployment (`deployment`)

`environment`, `status`, optional `completion` and `exit_code`. Collector-specific
keys are allowed.

### Publication (`publication`)

`registry`, `release`, `status`, optional `url`/`observed_by`. No raw tokens.

### Lifecycle context (`context_summary`) — never evidence

Written by the plugin's lifecycle handlers with provenance `conversation_summary`.
These records are ignored by the engine. Keys seen in this tree:

| Origin | `details` keys |
|---|---|
| `hook:claude-code.post-tool-batch` | `batch_size`, `tool_names` |
| `hook:claude-code.session-start` | `session_source`, `project_root`, `engine_version` (a literal in the adapter, not `models.ENGINE_VERSION`) |
| `hook:claude-code.task-completed` | `task_id`, `session_id`, `agent_id`, `evidence_count` |
| `hook:claude-code.pre-compact` | `ledger`, `trigger`, `session_id`, `evidence_count`, `assessment_count` |
| `hook:claude-code.post-compact` | `compact_summary`, `session_id` |
| `hook:claude-code.interrupt` | `interruption`, `session_id` |
| `hook:claude-code.stop-failure` | `stop_failure`, `session_id` |
| `hook:claude-code.cwd-changed` | `cwd_changed`, `old_cwd`, `new_cwd`, `session_id` |
| `hook:claude-code.directory-added` | `directory_added`, `directory`, `session_id` |
| `hook:claude-code.worktree-create` | `worktree_create`, `path`, `branch`, `session_id` |
| `hook:claude-code.worktree-remove` | `worktree_remove`, `path`, `session_id` |

`PreCompact` filters assessments by `body.get("session_id")`, but assessments do
not carry a `session_id` field (the assessment schema forbids it), so its ledger
currently reports zero assessments regardless of session. Treat all of these
records as audit notes, not verification inputs.

### Filesystem (`filesystem`) and git (`git`)

Written by validators: filesystem `{path, exists, entry_type, size_bytes, sha256,
error}`; git operations `commit_exists`, `repository_state`, `push_state`, and
`push` as described in §5. Trusted stored records of these types are accepted, but
filesystem/git claims always re-run the validator to observe current state.

## 7. What the contract does not establish

- It does not prove the agent's interpretation of a requirement is what the user
  meant; it checks the explicit parameters.
- It does not make untrusted outputs trustworthy: tool output is recorded as an
  observation of process exit and parsed summaries, not as proof of the semantic
  claim unless the claim type's requirements say so.
- It does not cover operations for which no claim type or collector exists. Agents
  should be honest about unverified work rather than stretching another claim type.
- The Claude Code **plugin** adds lifecycle hooks and commands, but most of them
  only record untrusted `context_summary` notes or print advisory text. Only
  `Stop`/`SubagentStop` in `strict` mode can block, and only for claim types the
  layered detector recognizes. Declared plugin settings such as `mode`,
  `strictBlockLimit` and `evidenceFreshnessMinutes` are not read by the hook
  binary/adapter in this tree.
- `verification-gate.toml` and the task lifecycle are exposed through CLI
  `policy`/`task` commands; MCP `begin_task` records a policy fingerprint and
  requirements, but MCP has no evaluate/complete tool. The example policy under
  `examples/policy/` does not parse with the current loader.
- It cannot stop a same-user malicious process from editing the store, key, or
  code. See `THREAT_MODEL.md` for the full boundary and residual risks.
