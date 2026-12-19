# Standalone Security Review (lead review)

> **Lead review, not an independent review.** Written by the lead subagent for the
> standalone release-readiness pass on branch `v0.3/standalone-release-readiness`
> (base `612f106`, 2026-12-19). No source, tests, or other docs were modified.
> Source was inspected directly; line numbers are a snapshot and other standalone
> doc/tooling edits were in progress in the same worktree.

Scope: `evidence.py`, `engine.py`, `schema.py`, `validators/{filesystem,git,release}.py`,
`probe.py`, `tasks.py`, `policy.py`, `mcp/server.py`, `cli.py`, plus the hook collector
path in `integrations/claude_code/adapter.py` where it feeds trusted evidence.

Method: focused source reading plus short local reproductions in a temp project/state
dir (no network, no long suites, no credential access). Commands run included
`git diff`/`git status`, targeted `python -m verification_gate` invocations, and
small `pytest`-free Python snippets.

## Verdict

**No BLOCKER found. One HIGH (SEC-01), six MEDIUM (SEC-02..SEC-07), two LOW (SEC-08,
SEC-09).** SEC-01 is a forgery path available to an agent that can run shell commands
as the user; under `SECURITY.md` that is the disclaimed same-user boundary, not a
privilege escalation. If the standalone release claims protection against a
malicious agent with shell/CLI access, SEC-01 is a HIGH blocker-style gap. If the
threat model is only an honest-but-wrong agent that submits claims through the API,
it is an accepted boundary that should be stated explicitly.

The earlier `docs/v0.3/SECURITY_REVIEW.md` ("no BLOCKER/HIGH") covered the v0.3 diff,
not the standalone task/CLI/hook workflow; SEC-01 and SEC-02 were not in that scope.

## Threat table

| Actor | Protected? | What holds | What does not hold |
|---|---|---|---|
| Accidental / mistaken agent | **Yes (primary)** | Caller cannot set status/claim_id/provenance; inline evidence always ignored; engine computes status from trusted, fresh evidence; task/policy requirements bind commands; contradictory/failed evidence wins over success. | Honest agent can still submit an under-specified claim (SEC-02) or cite a stored historical assessment after expiry (SEC-03); hook exit-code inference can misread untrusted output (SEC-01 note). |
| Malicious agent — claim API only | **Partial** | Schema forbids status/evidence forgery fields; inline/untrusted provenance ignored; references must resolve to signed records in this project; each use is freshness-checked; policy/task requirements constrain command/path/ref values where declared. | Can choose weak/un-scoped claim parameters (SEC-02), reuse evidence across sessions/tasks (SEC-06), and read stale assessments (SEC-03). |
| Malicious agent with shell (same OS user) | **No** (same-user boundary) | Nothing beyond ordinary same-user limits: it cannot set status through `claim_evidence`, but it can write state/tasks/key directly or via Python API. | Can invoke the shipped hook CLI with crafted stdin to append `observed_tool_result` evidence (SEC-01, verified), call `EvidenceStore.append`, attach any existing evidence to any task (SEC-06), read `signing.key`, rewrite log+head, or edit task/policy JSON. |
| Malicious repository content | **Mostly** | Filesystem/git paths confined by realpath/containment, symlink escapes rejected, fixed argv without shell, git remote allowlist/env sanitization, strict policy/TOML parser, safe task-id filenames. | Repo-local `verification-gate.toml` sets the default policy for new tasks (fingerprint recorded, not signed); repo-local `benchmarks/runner.py` is executed by `verification-gate benchmark` (SEC-08); git remote DNS names are not resolved/blocked and `file://` remote can point outside the root (SEC-07). |
| Untrusted local process (other UID/limited FS) | **Mostly** | State project dirs `0700`, key `0600` on POSIX, no network listener, MCP only on stdio; a corrupted/edited log causes the engine to distrust stored evidence and appends to refuse. | Same-UID processes and anything with write access to state/task files are inside the boundary; advisory locks are not a security control; lock backend can be a no-op on unsupported platforms (reported by `health`). |
| Same-user attacker | **No (explicit out of scope)** | Tamper-evident only: HMAC chain + signed head detect partial edits, reordering, middle tamper and head tamper. | Can read/replace `signing.key`, rewrite log+head consistently, delete head to hide suffix truncation (SEC-04), edit unsigned task JSON, modify policy/plugin/code, or use the documented Python `store.append` path. Local HMAC is not tamper-proof. |
| Privileged attacker (root/admin) | **No** | None. | Can read key/state, ptrace, modify binaries/Python/git, or change clocks; OS permissions do not constrain it. |
| Compromised host | **No** | Narrow failure-only property: malformed/invalid logs are distrusted and not appended to. | Key, log, head, task JSON, binaries, TLS roots, git, Python, DNS are all host-controlled; no external anchoring, TPM/hardware key, or transparency log. History can be rewritten consistently. |

## Verified controls (what holds)

- **Evidence integrity (`evidence.py`)**: HMAC-SHA256 over canonical body, `seq` from 1, `prev_hash` = SHA-256 of previous exact line, signed `.head` containing `{version, seq, last_hash, records, log}`. Load stops at first invalid line and returns prefix + error; engine ignores all stored evidence when any error exists (`engine.py:461-475`); append refuses a broken log or missing final newline; log fsync + atomic head replace; key created `O_EXCL` `0600` with a state-level key lock. Cross-project references do not resolve (per-project `projects/<sha256(realpath)[:16]>`). **Gaps:** SEC-04.
- **Freshness/contradiction (`engine.py`)**: `max_evidence_age_seconds` 1..604800, `expires_at`, future >60 s ignored; latest-timestamp group evaluated, negative outcomes win on ties; stale vs missing vs contradicted distinguished. **Gaps:** SEC-02, SEC-03, clock rollback remains a documented time-based limitation.
- **Path traversal / symlinks (`validators/filesystem.py`)**: relative `..`, NUL, overlong paths rejected; absolute paths and parent symlinks resolved via `realpath` and checked with `os.path.commonpath` against real root; final component `lstat`ed (symlink reported, not followed); hashing uses `O_NOFOLLOW` + `fstat`, 512 MiB cap. `scope.root` is realpath-contained with `commonpath` (no sibling-prefix bug). Git `_repo_dir` follows directory symlinks but re-checks realpath containment. Residual: TOCTOU between check and read by a writer inside the root/same user.
- **Injection (`validators/git.py`, `validators/release.py`, `probe.py`, `mcp/server.py`, `cli.py`)**: git uses fixed argv and no shell; local commands set `core.fsmonitor=false`, `core.untrackedCache=false`, `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, bounded timeout; live remote additionally uses `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_ALLOW_PROTOCOL=file:https:ssh`, empty credential helper, `GIT_SSH_COMMAND=ssh -oBatchMode=yes`; remote/ref/commit/URL patterns reject leading `-`, whitespace/control, `..`, `//`, `::`. Release probe uses fixed hosts, strict regexes + `quote()`, HTTPS verification, no redirects, no proxies, 2 MiB cap, body not stored. Probe uses stdlib sockets/http.client, no shell. MCP exposes no shell and no arbitrary file write. Exception: repo-local benchmark script (SEC-08).
- **Schema / input validation (`schema.py`, `policy.py`, `mcp/server.py`)**: `additionalProperties: false` at claim levels, bounded lengths/array sizes/patterns, caller `status`/`claim_id`/unknown fields rejected, inline provenance rejected; `parse_json_bounded` rejects >256 KiB and NaN/Infinity (CLI); MCP `claim_evidence` enforces 256 KiB JSON size. Policy loader rejects unknown keys at every level, validates types/ranges/refs/URLs, takes SHA-256 of canonical policy JSON. Workflow MCP tools read raw args and reject unknown keys. Task/requirement/evidence/claim IDs use anchored `fullmatch` regexes; task paths are `<validated-id>.json`/`.lock` (no traversal). **Gap:** SEC-02.
- **SSRF / private-net / DNS (`probe.py`, `mcp/server.py`)**: probe resolves host once, rejects loopback/private/link-local/multicast/reserved/unspecified/non-global addresses (including IPv4-mapped IPv6), pins validated `sockaddr` for connect (DNS rebinding blocked), verifies TLS hostname, rejects URL credentials/control chars/zone IDs, redirects off by default (opt-in ≤3 same-host+same-scheme re-resolved hops), 4 MiB default cap (16 MiB configurable), body hashed only. MCP pre-checks plus probe enforces. Public GETs are allowed by design; `VERIFICATION_GATE_ALLOW_PRIVATE=1` explicitly opens private targets; per-read timeout allows slow-drip duration beyond timeout. **Gap:** git remote checks do not resolve/block DNS names and allow `file://` outside root (SEC-07); release probe only fixed hosts (good).
- **Tasks/policy (`tasks.py`, `policy.py`)**: requirements are validated claim specs separate from evidence/status; evidence and assessment fields rejected; deterministic requirement IDs; duplicate-ID content conflicts rejected; per-task lock + `mkstemp`+fsync+`os.replace` atomic write with `0600`; task records store policy fingerprint and report `policy_mismatch` when a supplied policy differs. **Gaps:** SEC-05 (default fingerprint not checked, completion TOCTOU), SEC-06 (cross-task/session evidence reuse; unsigned task JSON).
- **MCP surface**: stdio only, stdout protocol-only, generic `internal_error` to client (traceback to stderr); local caller is trusted (no auth); `probe_http` allows public GETs; `get_claim` returns stored assessment without expiry check (SEC-03); new standalone `add_task_evidence`/`evaluate_task` validate IDs/existence and `evaluate_task` loads project policy, but evidence refs are still not task/session-bound (SEC-06).
- **Secrets**: commands truncated/redacted, raw stdout/stderr stored only as SHA-256+byte counts, probe/release bodies not stored, release errors redacted; task requirements reject credential-shaped canonical JSON. Residuals in SEC-09.

## Findings

| ID | Severity | File / location | Evidence | Remediation |
|---|---|---|---|---|
| **SEC-01** | **HIGH** (same-user boundary; see verdict) | `cli.py:317-345`; `integrations/claude_code/adapter.py:392-482,559-578`; `engine.py:469-549` | The shipped `verification-gate hook claude-code --event post-tool-use` subcommand reads arbitrary JSON from stdin and appends `observed_tool_result` `process`/`test_run` evidence with any `cwd`/`session_id`/`command`/`tool_response`. Verified: crafted PostToolUse JSON (`cwd=<proj>`, `session_id=sess-x`, `command="pytest -q"`, `stdout="10 passed in 0.10s"`) produced an `ev_...` `test_run` (10 passed, `report_complete=true`); a `tests_passed` claim referencing it verified as `VERIFIED`, `allowed_to_claim=true` (exit 0), with no command executed and no key/code modification. Secondary: `adapter.py:412` infers exit code from the first regex match `^Exit code (-?\d+)` in combined untrusted output and defaults to 0 when absent (`:429`), so command output can be misread. | Do not treat hook/CLI stdin as gate-authenticated against an agent with shell; explicitly document that agent shell == same-user trust root (and avoid suggesting `store.append` in untrusted environments). If standalone must resist malicious agents, run the agent sandboxed without read/write access to state dir or `verification-gate` CLI/key, and/or authenticate collector invocation and bind evidence to the collector. Parse exit status from structured tool fields rather than output text; treat missing exit status as incomplete, not 0. |
| **SEC-02** | **MEDIUM** | `schema.py:57-64`; `engine.py:655-658,667-676,725-733`; `policy.py:230-247` | `command_succeeded` and `tests_passed` parameter schemas do not require `command`; `_cmd_matches(details, None)` returns true for every `process`/`test_run` record. Verified: a `tests_passed` claim with `parameters: {}` referencing a passing `test_run` for an unrelated command/session returned `VERIFIED`/`allowed_to_claim=true`. Policy/task declarations with `params={}` inherit the wildcard. Task/policy flows that use `required_test_commands` or explicit command params are not affected. | Require `command` (non-empty) for `command_succeeded` and `tests_passed` in `PARAMETER_SCHEMAS`, and reject empty params for those types in policy/task loaders; consider making `parameters` required fields explicit in the engine too. |
| **SEC-03** | **MEDIUM** | `evidence.py:354-361,376-385`; `engine.py:173-174`; `mcp/server.py:729-741`; `cli.py:262-272` | `get_assessment`/`get_claim`/`inspect` return the stored assessment verbatim forever; `validated_until` is never enforced on read, so a past `VERIFIED` + `allowed_to_claim:true` claim_id can be replayed after expiry. Both `EvidenceStore.get` and `get_assessment` ignore `LoadResult.errors` and can return records from the valid prefix of a tampered log. | Enforce or expose expiry on read (e.g. return `expired: true`/refuse VERIFIED when past `validated_until`, require re-submission for freshness); propagate log integrity errors in `get`/`get_assessment` instead of returning prefix records. |
| **SEC-04** | **MEDIUM** | `evidence.py:115-142,172-213,250-270` | `_verify_head` returns `None` when `.head` is missing even if the log exists, so head deletion silently disables suffix-truncation detection. Verified: after two appends, deleting `.head` gave `load().errors == []` with 2 records; truncating the log to one line still gave `errors == []` with 1 record. Whole-log rollback to any earlier consistent snapshot and key replacement are likewise undetectable. One shared `signing.key` covers all projects; no key rotation, key epochs, log segmentation/retention, external anchor, or directory fsync after head replace; a crash between log append and head write leaves a count/hash mismatch (fail-closed DoS until fixed). | Treat missing head with existing non-empty log as an integrity error (expose in `load`/`integrity_errors`/`health`); document accepted whole-log rollback/key-sharing risk; add key rotation/epochs, retention/segmentation, and directory fsync; back up or externally anchor head if rollback matters. (Rotation/retention remain NOT IMPLEMENTED.) |
| **SEC-05** | **MEDIUM** | `cli.py:551-608,633-648`; `tasks.py:423-454,505-525`; `adapter.py:772` | Policy fingerprint is only compared when a caller explicitly supplies a policy: CLI `task complete/report/evaluate` pass `policy=None` without `--policy`, and `TaskCompleted` calls `evaluate_task(...)` with no policy. Verified: after changing the policy file, `task evaluate` without `--policy` did not report `policy_mismatch`; with `--policy` it did. Also `complete_task` evaluates outside the task lock, then re-locks only to mark completed, so a concurrent `register_requirements` can add unsatisfied requirements before/while the status is written. | Default CLI/hook evaluation to loading the project `verification-gate.toml` (or the recorded default policy marker) and compare fingerprints unless explicitly overridden; re-check requirements/status and re-evaluate inside the lock before writing `completed`; pass effective policy from the hook. |
| **SEC-06** | **MEDIUM** | `tasks.py:355-376,409-489`; `engine.py:468-504`; `cli.py:539-550`; `mcp/server.py:1074-1114` | Task IDs, requirement IDs, per-task files and locks are sound (no traversal; malformed IDs rejected). But evidence has no `task_id` and task evaluation never sets `scope.session_id`; `add_evidence_ref`/`add_task_evidence`/CLI `add-evidence` accept any existing project evidence id for any open task. Verified: evidence recorded with session `task-A-session` for task A, attached to task B with the same `pytest -q` requirement, made task B `complete`/`VERIFIED`. Any MCP/CLI caller can also read/modify any task; task JSON is unsigned (same-user editable). | If cross-task isolation is intended, add `scope.session_id`/task binding to task evaluation and restrict `add_evidence_ref` to evidence recorded for that task/session (or carry a task id in evidence); otherwise state explicitly that project evidence is reusable across tasks and freshness is the only cross-task control. |
| **SEC-07** | **MEDIUM** | `validators/git.py:31,315-344,421-437,511-592`; `mcp/server.py:421-446,835-886` | `validate_remote_state`/MCP `verify_git_remote` allow `file://` URLs to paths outside the project root (only `..` segments in the URL path are rejected), and `_host_is_blocked` does not resolve DNS names, so `ssh://`/`https://`/scp hostnames resolving to loopback/private can be probed. MCP exposes this live check without `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1` (read-only, returns no stored evidence); engine live use remains env-gated. Literal private/loopback IPs are blocked; remote names are resolved through `git remote get-url` and allowlisted; `ext::` helpers and option-like refs rejected. | Reject `file://` URLs or confine them under `root`; resolve/refuse private DNS answers before `git ls-remote` (or document as accepted residual S-03); consider requiring explicit opt-in/env for MCP live remote checks. |
| **SEC-08** | **LOW** | `cli.py:730-778` | `verification-gate benchmark` searches `Path.cwd()` and its ancestors for `benchmarks/runner.py` (unless `VERIFICATION_GATE_BENCHMARKS` is set) and executes it with `sys.executable` and fixed argv. Running the command in an untrusted repository executes project-controlled Python. | Require an explicit runner path/confirmation, or only search the installed package tree, not cwd ancestors. |
| **SEC-09** | **LOW** | `probe.py:305-310,584,615-621`; `evidence.py:59-81,144-170`; `mcp/server.py:216-257`; `locking.py:1-65` | Probe stores the full URL verbatim in evidence (`details.url`), including query-string tokens; `probe._safe_error` does not call `redact_secrets` (release errors do); redaction is best-effort regex; claim `subject`/`requested_assertion` and task descriptions are stored unredacted; POSIX modes are set only at creation (existing state dir perms not tightened) and Windows mode bits are not enforced; advisory locks can fall back to no-op. | Redact/summarize sensitive URL query parameters (or document that queried URLs are stored), redact probe errors, clarify no-op lock diagnostics/recheck state permissions, and keep the secret-handling limits in user docs. |

## Key rotation, retention, and explicit non-goals

- **Key rotation:** NOT IMPLEMENTED. One 32-byte `signing.key` is shared by every project
  under the state dir; loss makes logs unverifiable, replacement invalidates old records;
  no epochs/old-key verification.
- **Retention/segmentation:** NOT IMPLEMENTED. Logs grow without pruning; manual deletion
  of log+head (or rolling back to an older head) is indistinguishable from a fresh store.
- **Same-user boundary:** local HMAC + chain + head is tamper-evident against accidental
  or partial modification, not tamper-proof against a same-user attacker (who can read
  the key). This is documented and accepted.
- **MCP stdio trust:** local transport has no authentication/authorization; the client
  runs as the same user and can spawn the server with chosen env (`VERIFICATION_GATE_ROOT`,
  `VERIFICATION_GATE_ALLOW_PRIVATE`, state dir). Not a network service.
- **`probe_http` public GETs:** arbitrary public HTTP(S) GETs are allowed by design
  (private/loopback denied by default unless explicitly opted in); GETs can have side
  effects, no auth is sent, and the URL is stored in evidence.
- Not tested here: full test suite, fuzz/penetration testing, live network endpoints,
  Windows runtime, or authenticated Claude Code behavior.

## Reproductions run (short, local, no network)

1. **Hook forgery (SEC-01):** piped crafted PostToolUse JSON to
   `python -m verification_gate hook claude-code --event post-tool-use --mode advisory`
   with a temp `VERIFICATION_GATE_STATE_DIR`; inspected the signed store; submitted
   `tests_passed` via `python -m verification_gate claim ... --root <tmp-proj>` →
   `VERIFIED`, `allowed_to_claim=true`, exit 0.
2. **Wildcard claim (SEC-02):** same temp flow with a recorded unrelated passing
   `test_run`, `tests_passed` claim with `parameters: {}` → `VERIFIED`, exit 0.
3. **Head deletion/truncation (SEC-04):** append twice, delete `.head`, load → no errors;
   truncate log to first line, load → no errors, 1 record.
4. **Policy fingerprint (SEC-05):** `task begin` with policy A, change policy file,
   `task evaluate` without `--policy` → not `policy_mismatch`; with `--policy` →
   `policy_mismatch`.
5. **Cross-task reuse (SEC-06):** evidence recorded for session `task-A-session`,
   attached to task B with the same command requirement → task B `complete`,
   requirement `VERIFIED`.

## Lead disposition (standalone finalization)

| ID | Disposition | Note |
|---|---|---|
| SEC-01 HIGH | **Accepted boundary, documented** | Any same-user process/agent that can execute the CLI (including `hook claude-code` with crafted stdin) or `EvidenceStore.append` can create gate-trusted records. There is no local authentication that a same-user agent cannot also obtain. Do not run untrusted agents with read/write access to the state dir, signing key, or `verification-gate` CLI; sandbox them separately. This is now repeated in `docs/LIMITATIONS.md`/README. |
| SEC-02 MEDIUM | Accepted/documented | A claim without `parameters.command` matches any latest process/test_run of the type. For strict task checks always include `command` in the requirement (as CLI workflow examples do). |
| SEC-03 MEDIUM | Accepted/documented | `inspect`/`get_claim` return stored assessments; freshness is evaluated when a claim is evaluated, not on historical display. Confirm current state with a new evaluation. |
| SEC-04 MEDIUM | Accepted/documented | Deleting `.head` alongside the log is within the same-user boundary; key rotation/retention not implemented. |
| SEC-05 MEDIUM | **Mitigated** | CLI `task evaluate|report|complete` now load project `verification-gate.toml` automatically (or `--policy`) and report `policy_mismatch` after edits; test `test_policy_change_detected_without_explicit_policy_flag`. Complete-task check-then-lock remains a narrow concurrency race (documented). |
| SEC-06 MEDIUM | Accepted/documented | Evidence is project-scoped: explicit `add_task_evidence`/`add-evidence` can link any existing project evidence id to any open task. Isolation comes from distinct claim parameters/commands and explicit refs, not task ownership of evidence. Scenario 7 tests the command mismatch case; same-command reuse is acknowledged. |
| SEC-07 MEDIUM | Accepted/documented | `validate_remote_state`/MCP `verify_git_remote` remains read-only, opt-in env for engine claim path, but MCP tool can call it directly; `file://` outside root and DNS hostnames are not blocked. Do not expose MCP server to untrusted clients. |
| SEC-08 LOW | Accepted/documented | Benchmark command walks cwd ancestors for `benchmarks/runner.py` and executes Python; run only in trusted checkouts. |
| SEC-09 LOW | Accepted/documented | Best-effort redaction; URL query strings in probe evidence are persisted. |

No BLOCKER. One HIGH remains by trust-model necessity (same-user shell can invoke trusted
collectors) and is explicitly disclosed; it is not claimed solved.
