# Limitations — Engineering Status Register

This register keeps the original v0.1.0 limitations (identifiers `L1`–`L30` and
their names) and records, for each one, what the current source tree actually
does. It is a status register, not a wish list: "Remediation" names work that is
present in this repository today, and "Evidence" cites the file, function or test
that demonstrates it.

**Classification used below**

| Class | Meaning |
|---|---|
| **Eliminated** | The boundary no longer exists in the current implementation. |
| **Mitigated** | A control materially reduces the risk, but the boundary still exists. |
| **Irreducible** | No local technical control in this design removes it; it is a scope or trust boundary that must be stated honestly. |

**Result for this cycle: 3 eliminated, 16 mitigated, 11 irreducible.** v0.2/v0.3
adds real release-registry and live-git observations, a 14-tool MCP surface,
portable locking for evidence/tasks/hooks, policy/task CLI + MCP workflow,
standalone CLI/Python usage without Claude Code, layered detection, signed head
checkpoint and a 111-case benchmark. It does not remove the same-user, intent,
already-displayed-text or storage-retention boundaries.

## Register

| Limitation | Original status | Remediation | Evidence | Remaining risk |
|---|---|---|---|---|
| **L1 — Only 10 claim types** | **Irreducible** · Scope · Medium · hardcoded | None. The contract still exposes exactly ten claim types and no extension registry. | `models.CLAIM_TYPES` (10); `schema.PARAMETER_SCHEMAS`; `engine._evaluate_claim` fixed `_eval_*` dispatch. | Work outside these ten types cannot be verified; stretching another type produces false coverage. |
| **L2 — Exit status ≠ correctness** | **Irreducible** · Scope · documented boundary | Documented. The engine checks recorded exit status and completion flags, not semantics. | `engine._eval_command` requires `completion == "completed"`, integer `exit_code == 0`, `background` false; `tests/unit/test_engine.py::test_command_succeeded_verified`. | A process can exit 0 while doing the wrong thing or using unintended arguments. |
| **L3 — Test counts depend on collector parsers** | **Mitigated** · Scope · Medium | Parsers cover pytest, jest, vitest, mocha and cargo-test; missing/inconsistent counts yield `PARTIAL`, never `VERIFIED`. | `integrations/claude_code/parsing.py` (`classify_command`, `parse_test_counts`, `_parse_pytest/_parse_jest/_parse_vitest/_parse_mocha/_parse_cargo`); `engine._eval_tests` requires `report_complete` and consistent counts; `tests/adversarial/test_freshness_contradiction.py::test_tests_passed_incomplete_counts_are_partial`. | An unsupported output format leaves counts missing; a parser can still misread unusual output. |
| **L4 — Parameters taken at face value** | **Mitigated** · Scope · no automatic policy enforcement | A strict `verification-gate.toml` loader, task records and `verification-gate task evaluate` now let a project bind claims to requirements and report satisfied/missing per requirement. Enforcement is explicit, not inferred from conversation. | `policy.py` (`load_policy`, `policy_fingerprint`); `tasks.py` (`TaskStore.evaluate_task`, `complete_task`); `cli._cmd_task` (`task list|status|evaluate --policy`); `cli._cmd_policy` (`policy init|check`); MCP `begin_task` stores requirements. | Claims are still evaluated exactly as submitted unless someone runs task evaluation; MCP now exposes `add_task_evidence` and `evaluate_task` for the workflow, and CLI task evaluation auto-loads the project policy or shared default. |
| **L5 — Evidence must be referenced** | **Mitigated** · Architecture · Medium | The Stop/SubagentStop path auto-includes same-session evidence (newest 100); MCP exposes live `verify_filesystem`/`verify_git` and a recording `probe_http`; normal claims still require explicit refs. | `engine.evaluate_for_hook`; `adapter._handle_stop`; `mcp/server.py` tools; `tests/integration/test_mcp_tools.py`; `tests/adversarial/test_store_tamper.py::test_cross_project_evidence_reference_is_not_resolved`. | Unreferenced evidence is not auto-discovered for CLI/MCP submissions; session evidence is capped at 100 records. |
| **L6 — Freshness is time-based, not event-based** | **Mitigated** · Architecture · Medium | Filesystem and git claims re-run validators at evaluation time; live remote and release observations are point-in-time; freshness/expiry bound recorded evidence. | `engine._run_validators`; `validators/filesystem.py`; `validators/git.py`; `engine._evaluate`; `tests/unit/test_engine.py::test_expired_evidence_is_stale`. | A change outside the re-observed paths is invisible; time windows cannot detect state changes. |
| **L7 — `validated_until` informational** | **Irreducible** · Architecture · Low | Still computed and informational; no strict-expiry mode. | `engine._evaluate` sets `validated_until`; no consumer enforces it. | Readers may treat the horizon as a guarantee; it is not one. |
| **L8 — PostToolUse cannot block** | **Irreducible** · Claude Code · hook API | Observation-only; enforcement remains at Stop/SubagentStop. | `adapter._handle_post_tool_use` returns `hookSpecificOutput.additionalContext`; `tests/integration/test_claude_code_hooks.py::test_post_tool_use_bash_pytest_records_test_run_and_additional_context`. | A completed tool call cannot be undone or hidden. |
| **L9 — Stop/SubagentStop enforcement capped** | **Mitigated** · Claude Code · Medium | Local cap defaults to 3 consecutive blocks per `(session_id, agent_id, event)`, configurable with `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` (1..10), with an explicit warning listing unsupported claims and a counter reset. | `adapter.DEFAULT_STOP_BLOCK_CAP`, `_bump_stop_count`, `_strict_cap_message`; `tests/integration/test_claude_code_hooks.py::test_stop_strict_cap_allows_stop_with_warning_then_resets`. | After the cap the turn is allowed with a warning; an agent can end with unsupported claims. |
| **L10 — Already-displayed text cannot be retracted** | **Irreducible** · Claude Code · hook API | Bound to early detection; no display rewriting. | `adapter._handle_stop` reads `last_assistant_message` after text is produced; no `MessageDisplay` handler. | Text streamed before the Stop check remains visible. |
| **L11 — Narrow claim detection heuristic** | **Mitigated** · Detection · High | Detector `2.0.0` adds a layered API (`classify_claim`) with structured/deterministic/ambiguous methods, confidence thresholds, and negation/conditional/quote/history handling, while `detect_claims` remains the blockable subset. It is still deterministic pattern matching. | `detectors/claims.py` (`CLAIM_DETECTOR_VERSION = "2.0.0"`, `BLOCK_CONFIDENCE_THRESHOLD`, `DetectionResult`, `classify_claim`, `detect_claims`); `tests/unit/test_detectors.py`; benchmark cases 103–111. | Paraphrases, other languages, pronoun references, sarcasm and claims split across sentences are still missed; no independently measured precision/recall. |
| **L12 — Hook input parsing depends on documented shapes** | **Mitigated** · Integration · Medium | Size/type checks, strict field extraction and fail-open behavior cover all handled events; payload-shape dependency remains. | `adapter._read_payload` (2 MiB cap), `_field_str`, `_project_root`; `tests/integration/test_claude_code_hooks.py::test_malformed_input_fails_open_with_stderr_only`, `test_oversized_input_fails_open`. | A payload-shape change can silently skip or misrecord an observation. |
| **L13 — Fail-open on infrastructure errors** | **Mitigated** · Integration · Medium | Fail-open remains, but `verification-gate health` now reports `ACTIVE`/`DEGRADED`/`DISABLED`/`MISCONFIGURED`, store integrity and MCP importability. It is a manual check, not hook telemetry. | `adapter.run_hook`; `cli._cmd_health`; `tests/integration/test_health.py`. | A broken installation still fails open, and nobody may run `health`. |
| **L14 — Hooks can be disabled/bypassed** | **Irreducible** · Integration · configuration | Hooks remain user-installed configuration; no tamper-proof installation. | `hooks/hooks.json`; `adapter.SUPPORTED_EVENTS`; fail-open path. | `--no-hooks`, disabled plugins, edited settings, or another agent framework means no collection and no stop check. |
| **L15 — User interrupts bypass Stop** | **Irreducible** · Claude Code · hook API | `Interrupt` records an untrusted `context_summary` marker for audit only. | `adapter._handle_interrupt`; `context_summary` in `UNTRUSTED_EVIDENCE_TYPES`; `engine._evaluate`. | Stop does not run on interrupt; a later claim is evaluated only against whatever evidence exists. |
| **L16 — No live Claude Code runtime test** | **Irreducible** · Testing · Critical | Authenticated live session remains blocked, not resolved. An isolated unauthenticated Claude Code CLI 2.1.353 was used to verify `claude plugin validate . --strict` (pass) and `--plugin-dir` loading (1 skill, 1 agent, 16 hooks, 1 MCP server); fixture tests cover hook adapters. No login/credentials were used, so no live hook firing or strict-blocking session was observed. | `docs/v0.3/PLUGIN_RUNTIME_VALIDATION.md`, `docs/v0.3/REAL_RUNTIME_TEST_REPORT.md`, `tests/integration/test_claude_code_hooks.py` (fixtures), `tests/standalone/` for standalone workflows. | Plugin installation, real hook dispatch, MCP-in-session, compaction/task events remain unverified live; standalone CLI/Python/MCP workflow does not depend on Claude Code. |
| **L17 — No session-boundary provenance** | **Mitigated** · Security · Medium | Records carry `session_id`, `tool_use_id` and `agent_id`; claims can filter by session; the hook uses a non-null sentinel; `get_session_status(session_id)` uses evidence linkage because assessments carry no session id. | `evidence.EvidenceStore.append`; `engine._evaluate` `scope_mismatch`; `adapter._NO_SESSION`; `mcp._session_assessments`; `tests/integration/test_claude_code_hooks.py::test_stop_without_session_id_does_not_borrow_session_evidence`. | Same-user processes can append records; `agent_id` is not used to isolate sibling subagents; assessment session filtering is heuristic. |
| **L18 — MCP exposes no evidence collection** | **Eliminated** · MCP · High | The server now exposes live observations (`verify_filesystem`, `verify_git`, `verify_git_remote`) and a recording probe (`probe_http`), plus task/session/report tools. | `mcp/server.py` registers 14 tools (incl. `add_task_evidence`, `evaluate_task`); `tests/standalone/test_mcp_standalone_workflow.py`, `tests/integration/test_mcp_tools.py`. | File/git observations are not persisted until a claim re-runs them; probe egress policy still applies; task evaluation requires explicit evidence refs and `evaluate_task`. |
| **L19 — HTTP probe: single GET, no auth, SSRF risk** | **Mitigated** · HTTP · High | Private/loopback/link-local/multicast/reserved/unspecified targets are denied by default; DNS is resolved once and the validated IP is pinned; redirects are off by default (opt-in max 3, same-origin, revalidated); timeout 1–60 s; 4 MiB default cap (API up to 16 MiB); body never stored. `VERIFICATION_GATE_ALLOW_PRIVATE=1` is an explicit opt-in. | `probe._blocked_address`, `_resolve_target`, `_connect`, `_single_request`, `_validate_redirects`; `tests/adversarial/test_http_policy.py`; MCP `probe_http`. | The opt-in allows private targets; public GETs can have side effects; no authentication, proxy policy or egress firewall. |
| **L20 — git_changes_pushed: local tracking ref only** | **Mitigated** · Git · Critical | Default remains local, but `validate_remote_state` performs a read-only `git ls-remote` with a URL/name allowlist, sanitized env (`HOME` unset, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_SSH_COMMAND=ssh -oBatchMode=yes`), empty credential helper and bounded timeout. Engine uses it only with `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`; MCP `verify_git_remote` delegates to it when available. | `validators/git.py::validate_remote_state`, `repository_identity`, `_remote_env`; `engine._run_validators`, `_eval_git_pushed`; `tests/unit/test_git_remote.py`, `tests/unit/test_engine_git_remote.py`. | Live mode is opt-in and point-in-time; remote/DNS/TLS/SSH lies, force-pushes after the probe and unavailable credentials remain. The engine still needs a push observation alongside the live remote item. |
| **L21 — release_published: no built-in registry probe** | **Eliminated** · Release · Critical | `probe_release` covers GitHub Releases, PyPI and npm. Engine probes when both `registry` and `release` are supplied (unless `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`), recording `publication` with independent-validator provenance when the probe returns `published` or `not_found` (probe errors are skipped, so the claim stays `UNVERIFIED` unless other evidence exists). Unsupported registries never call the network. | `validators/release.py` (`probe_release`, `_probe_github/_probe_pypi/_probe_npm`); `engine._run_validators`; `tests/unit/test_release.py`, `tests/unit/test_engine_release_probe.py`. | Probe observes one registry API response; caching, propagation, private registries, deleted releases, registry/TLS compromise and package contents remain unverified. Other registries still need a trusted collector. |
| **L22 — Filesystem hashing skips >512 MiB** | **Mitigated** · Filesystem · Medium | Streaming 1 MiB chunks with `O_NOFOLLOW`; over-cap files are reported partial, never `VERIFIED`. | `validators/filesystem.py` (`MAX_HASH_BYTES`, `_hash_regular_file`); `engine._eval_file_hash`; `tests/adversarial/test_path_security.py::test_hash_helper_enforces_size_cap_and_no_follow`. | Very large files cannot be hash-verified; the cap is fixed. |
| **L23 — POSIX only (fcntl.flock)** | **Eliminated** · Platform · High | `locking.py` provides a portable `file_lock` (`fcntl`/`msvcrt`/no-op), now used by the evidence store, task store and hook-state counter. CI includes macOS and Windows 3.13 jobs. | `locking.py`; `evidence.py` (`from .locking import file_lock`); `tasks.py`; `adapter._state_lock`; `mcp` uses `TaskStore`; `.github/workflows/ci.yml` matrix; `tests/integration/test_health.py` (`lock_backend`). | Windows CI was added but not executed in this environment; the no-op fallback (when neither primitive exists) provides no inter-process locking. |
| **L24 — Evidence logs grow unbounded** | **Mitigated** · Storage · Medium | Append-only JSONL still grows without segmentation, pruning or key rotation, but each append writes a signed `<log>.head` checkpoint (seq, last hash, record count). `load()` reports suffix truncation, a deleted log, or a missing head for a non-empty log; appends refuse a broken log; key mode must be 0600 on POSIX and `get`/`get_assessment` fail closed on integrity errors. | `evidence._ChainLog._write_head`, `_verify_head`, `load`, `append`, `_read_key`, `get`, `get_assessment`; `tests/unit/test_store_head.py`; `tests/adversarial/test_store_tamper.py`. | No retention/rotation; a same-user attacker who rewrites or removes both log and head consistently is not detectable (same trust boundary); crash between log append and head replace fails closed (append refused until manually reconciled); reads remain linear. |
| **L25 — Secret redaction best-effort** | **Mitigated** · Security · Medium | Command text is pattern-redacted and truncated; raw stdout/stderr is never stored; new probe/release/git outputs are metadata only. | `evidence._SECRET_PATTERNS`/`redact_secrets`; `adapter._base_details`; `release._result_dict` (redacts error text); `tests/adversarial/test_secret_redaction.py`; `tests/integration/test_claude_code_hooks.py::test_post_tool_use_secrets_in_command_and_output_are_never_stored`. | Unusual encodings/multiline secrets can survive; stored hashes allow confirmation attacks on low-entropy output. |
| **L26 — Same-user attacker can rewrite store/key** | **Irreducible** · Security · fundamental | HMAC-SHA256 + hash chain + `0600`/`0700` detect casual/partial tampering and refuse appends to a broken log; task JSON is unsigned. v0.3 standalone review (SEC-01) explicitly confirms a same-user agent with shell can invoke `verification-gate hook claude-code` / `store.append` and create trusted-format records, or attach any project evidence to a task by explicit ref. | `evidence._ChainLog`; `tests/adversarial/test_store_tamper.py`; `docs/standalone/SECURITY_REVIEW.md`. | A same-user process/agent with shell can forge evidence, rewrite logs/keys/tasks, reuse project evidence across tasks (command params are the isolation), or modify engine/plugin code; sandbox untrusted agents away from state dir/key/CLI. |
| **L27 — TOCTOU races remain** | **Mitigated** · Security · Medium | File/git claims are re-observed immediately before evaluation; live remote/release checks are point-in-time; freshness bounds recorded evidence. | `engine._run_validators`; `validators/filesystem.py`; `validators/git.py`; `tests/adversarial/test_freshness_contradiction.py`. | A file, branch, endpoint or registry record can change after observation; a caching endpoint can pass one probe. |
| **L28 — No formal security audit / field study** | **Irreducible** · Security · Low | Automated tests plus lead and separate-agent security/release reviews exist (`docs/standalone/SECURITY_REVIEW.md`, `docs/standalone/INDEPENDENT_REVIEW.md`, `docs/release/`); no external certified audit or field study. | `tests/` suites; CI lint/mypy/pytest/benchmark; security/release review reports. | Unknown defect classes and real-world effectiveness remain unmeasured. |
| **L29 — Benchmark is synthetic, small** | **Mitigated** · Benchmark · High | Corpus expanded from 32 to 111 cases, including positive controls, detector cases, path/SSRF policy and validator cases. `docs/remediation/NEW_BENCHMARK_REPORT.md` records 111/111 expectations matched (engine 0.2.0). It remains synthetic and author-designed. | `benchmarks/cases/` (111 files); `benchmarks/runner.py`; `docs/remediation/NEW_BENCHMARK_REPORT.md`; `tests/unit/test_benchmark_runner.py` (7 passed). | No independently annotated corpus or field study; a passing run measures agreement with the corpus's own expectations, not field effectiveness. |
| **L30 — Python 3.11–3.13 only** | **Irreducible** · Platform · Low | Unchanged; CI tests 3.11/3.12/3.13 (plus macOS/Windows on 3.13). | `pyproject.toml` (`requires-python = ">=3.11"`); `.github/workflows/ci.yml`. | Other Python versions are untested and unsupported. |

## What this register does not say

- "Mitigated" does not mean a claim type is trustworthy in general; it means a
  specific control reduces a specific risk. Read the remaining-risk column.
- The plugin adds 16 configured lifecycle events. Most record only **untrusted**
  `context_summary` notes or advisory text; only `Stop`/`SubagentStop` (detected claim types) and
  `TaskCompleted` for registered task requirements enforce in `strict` mode.
  `SessionStart`, `UserPromptSubmit`, `PostToolBatch`, `PreCompact`,
  `PostCompact`, `Interrupt`, `StopFailure`, `CwdChanged`, `DirectoryAdded`,
  `WorktreeCreate` and `WorktreeRemove` do not create verifiable evidence.
- v0.3 removed the manifest `userConfig` block. Enforcement/freshness/cap are set
  with `VERIFICATION_GATE_MODE`, `VERIFICATION_GATE_STRICT_BLOCK_LIMIT`,
  `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` (or `--mode`); hooks and MCP share
  `VERIFICATION_GATE_STATE_DIR` from the environment. `[verification] mode` in
  `verification-gate.toml` is not consumed by hooks.
- `verification-gate.toml` and `tasks.py` are wired through CLI commands
  (`policy init|check`, `task begin|add-evidence|list|status|evaluate|complete|report`)
  and MCP tools (`begin_task`, `register_requirements`, `add_task_evidence`,
  `evaluate_task`). Repeat completion on an already-completed task is rejected;
  evidence ids are project-scoped and may be attached to multiple tasks by explicit ref.
- The benchmark's 111 cases are documented in
  `docs/remediation/NEW_BENCHMARK_REPORT.md`, including the working-tree caveat
  and the 111/111 point-in-time result. The 32-case v0.1.0 numbers remain the
  historical baseline.

- v0.3 verified plugin structure and loading with Claude Code CLI 2.1.353 (isolated,
  unauthenticated): `claude plugin validate . --strict` passes and `plugin details` lists 1
  skill, 1 agent, 16 hooks, 1 MCP server. No authenticated session was run, so live hook
  firing and strict blocking remain unverified (see `docs/v0.3/REAL_RUNTIME_TEST_REPORT.md`).
- v0.3 adds `VERIFICATION_GATE_MAX_EVIDENCE_AGE_SECONDS` as a default freshness override
  (explicit claim value still wins) and `VERIFICATION_GATE_STRICT_BLOCK_LIMIT` for the
  consecutive-block cap. Plugin manifest `userConfig` was removed; the environment is the
  supported configuration path.
- Policy limitation (POL-01/POL-02): task requirements materialize only `required_claims`
  and `required_test_commands` (plus `max_evidence_age_seconds`); `required_branch`,
  `remote`, `protected_paths`, `environments`, `health_urls`, `release_registries` are
  validated metadata not enforced by task evaluation in 0.3. Explicit task requirements
  replace policy-derived ones while the policy fingerprint still records the policy;
  workflows relying on a mandatory project policy must not let callers supply weaker
  explicit requirements or must review task requirements. `policy check` reports this.
- Wildcard claim limitation (CLAIM-01/SEC-02): `command_succeeded` and `tests_passed`
  accept omitted `command` (matches any latest process/test_run), and `release_published`
  accepts omitted `registry`/`release` (matches any publication). Always include explicit
  command/registry/release identifiers in task requirements.
- PostToolUse exit semantics (SEC-01-B): a successful PostToolUse event is treated as exit 0
  when the captured output has no `Exit code N` marker; failure output lacking that marker
  (e.g. from a managed hook firing on a failed call) could be misrecorded as success.
  `PostToolUseFailure` failures/timeouts are recorded from error text; fixtures cover both.
- Git remote (NET-01) limitations: literal private IPs and legacy numeric forms are blocked;
  hostnames are not DNS-resolved before git (documented residual), and MCP `verify_git_remote`
  can call read-only `ls-remote` directly including `file://` paths outside the project root
  (engine claim path remains env-gated). Do not expose the MCP server to untrusted clients.
- Benchmark command (SEC-08) locates `benchmarks/runner.py` in cwd/ancestors and executes it;
  run only from a trusted checkout.
- Key rotation, log segmentation and retention/pruning remain unimplemented; the signed
  head checkpoint detects suffix truncation but lives beside the log under the same
  same-user trust boundary. Live registry calls were verified read-only from the dev host;
  negative TLS/IPv6/live-DNS-rebinding cases were not live-tested.

See `THREAT_MODEL.md` for the threat-by-threat analysis and
`EVIDENCE_CONTRACT.md` for exact claim semantics.
