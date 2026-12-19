# Security Risk Disposition — v0.3

Date: 2026-12-19 (UTC). This matrix records whether each known finding/limitation is a
defect, an accepted risk, or an unsupported capability, and whether it blocks the v0.3
standalone release. **None may be represented as a solved guarantee.**

Sources: `docs/standalone/SECURITY_REVIEW.md` (lead + separate security audit),
`docs/standalone/INDEPENDENT_REVIEW.md`, `docs/v0.3/SECURITY_REVIEW.md`,
`docs/release/SECURITY_RISK_DISPOSITION.md` (this file), README, LIMITATIONS.

| ID / Risk | Nature | Accurately disclosed? | Violates standalone contract? | Mitigation required before release? | Disposition |
|---|---|---|---|---|---|
| **SEC-01** Same-user shell can invoke `hook claude-code`/CLI or `EvidenceStore.append` and create trusted-format evidence; same-user can read key and rewrite logs/head | Known trust-boundary limitation (HIGH while reviewed as a guarantee gap; **not** a defect in the local-account trust model) | Yes — README Security, LIMITATIONS L26, QUICKSTART, SECURITY_REVIEW (SEC-01 explicit, disposition table) | No, provided the product does not claim protection against a compromised same-user process; intended use is a trusted local account | No code change claimed as fix. Owner must explicitly accept; operators should sandbox untrusted agents away from state dir, signing key, and CLI | **Accepted limitation (explicit owner acceptance required)** |
| Project-scoped evidence reuse: any existing `ev_…` can be attached to any open task by explicit ref; evidence has no task_id | Known product-scope limitation | Yes — SECURITY_REVIEW SEC-06 + disposition, LIMITATIONS L26, CLI_WORKFLOW note | No; isolation relies on distinct claim parameters/commands, explicit refs, and policy | No; document that same-command project evidence is reusable | **Accepted limitation** |
| Key rotation / backup not implemented; key loss makes old log unverifiable and appends refuse | Unsupported capability | Yes — STORAGE_SECURITY_REPORT, LIMITATIONS, security review | No; limitation disclosed | No new crypto under release audit | **Accepted limitation** |
| Log segmentation / retention / pruning not implemented; unbounded JSONL growth; manual deletion breaks chain | Unsupported capability | Yes — LIMITATIONS L24, storage report | No; acceptable for current local scale | No | **Accepted limitation** |
| Historical assessment display: `inspect`/`get_claim`/MCP `get_claim` return stored assessment without re-checking expiry/freshness (SEC-03) | Known behavior | Yes — SECURITY_REVIEW SEC-03 + disposition | No; statuses are point-in-time; re-evaluate for current state | No; docs state re-evaluate | **Accepted limitation** |
| Command matching: `command_succeeded`/`tests_passed` `command` is optional; omitted command matches any latest process/test_run; exit code inference from hook output is textual (SEC-02/SEC-01 secondary) | Known contract limitation | Yes — SECURITY_REVIEW SEC-02, EVIDENCE_CONTRACT | No; standalone task examples include explicit commands | No; recommend explicit `command` in task requirements | **Accepted limitation (use explicit commands)** |
| Git remote policy: `validate_remote_state`/MCP `verify_git_remote` allow `file://` outside project root and do not resolve/block private DNS hostnames; engine live mode is env opt-in, MCP calls read-only directly (SEC-07) | Known limitation (read-only) | Yes — SECURITY_REVIEW SEC-07 + disposition, LIMITATIONS L20 | No; read-only, no mutations, no stored evidence; local trusted MCP clients only | No; do not expose MCP to untrusted clients | **Accepted limitation** |
| Complete-task check-then-lock race: `complete_task` evaluates before taking lock, then re-locks to mark completed; concurrent `register_requirements` could add requirement in between (SEC-05 residual) | Real but narrow concurrency defect | Yes — SECURITY_REVIEW SEC-05 residual + disposition | No for single-user local CLI; could matter under concurrent editors | Not required for v0.3; document; future fix re-check under lock | **Accepted narrow risk (documented)** |
| Head checkpoint crash window / head deletion (SEC-04): deleting `.head` disables truncation detection; crash between log append and head replace yields integrity error and refuses appends (fail-closed, no auto-repair) | Known limitation (same-user deletion) + fail-closed reliability edge | Yes — SECURITY_REVIEW SEC-04, STORAGE_SECURITY_REPORT, release risk matrix | No; fail-closed preserves evidence integrity; no silent acceptance | No; document fail-closed behavior and manual inspection | **Accepted limitation** |
| Claude Code authenticated runtime not validated; plugin structural validation/load only (CLI 2.1.353 isolated, unauthenticated) | Optional integration gap | Yes — README, LIMITATIONS L16, REAL_RUNTIME_TEST_REPORT, QUICKSTART | No — standalone product does not depend on Claude Code; milestone explicitly does not require live Claude runtime | No for standalone release; release notes must state plugin runtime unverified | **Accepted limitation for standalone; optional integration** |
| Benchmark 111/111 synthetic; no real-world precision/recall; detector heuristic | Known evaluation limitation | Yes — README, BENCHMARKS, VALIDATION_ACCURACY_REPORT | No | No | **Accepted limitation** |
| MCP stdio has no authentication; inherits local user trust; `probe_http` allows arbitrary public GETs by design; SSRF private targets denied unless env opt-in | Known design boundary | Yes — SECURITY_REVIEW, LIMITATIONS L19 | No | No | **Accepted limitation** |
| Git remote hostname DNS not pre-resolved (part of SEC-07); file:// allowed | Known limitation | Yes | No | No | **Accepted limitation** |
| Benchmark CLI walks cwd ancestors to find `benchmarks/runner.py` and executes it (SEC-08) | Low local-tool behavior | Yes — SECURITY_REVIEW SEC-08 | No for trusted checkout | No; run only in trusted checkouts | **Accepted LOW** |
| Secret redaction best-effort; probe URL query persisted; Windows POSIX mode bits not enforced; no-op lock fallback when neither primitive exists (SEC-09) | Known limitations | Yes — SECURITY_REVIEW SEC-09, LIMITATIONS L25 | No | No | **Accepted LOW/INFO** |

## Blockers

**No BLOCKER-level finding remains.** SEC-01 remains a HIGH-severity boundary when
evaluated against a compromised same-user agent; it is not "fixed", and v0.3 release
notes must present it as an explicit accepted risk for a trusted-local-account tool.

## Owner acceptance required before publication

1. Explicit acceptance of SEC-01 same-user trust boundary.
2. Explicit acceptance of project-scoped evidence reuse, key rotation/retention absence,
   historical assessment behavior, command-matching limits, git-remote policy limits,
   complete-task race, fail-closed head crash window, and unvalidated Claude Code runtime.
3. Publication authorization (push/merge/tag/release/PyPI) — not granted in this audit.

## Final audit remediation status (2026-12-19)

| Finding | Status after audit actions |
|---|---|
| **POL-01** policy non-claim fields parsed but not materialized | **Mitigated/documented:** `policy init` and `examples/policy` no longer include inactive fields; `policy check` now reports `materialized_task_fields` and `not_materialized_in_0_3`; LIMITATIONS, CLI_WORKFLOW, QUICKSTART, INTEGRATION_CONTRACT and v0.3 POLICY_ENFORCEMENT_REPORT state only `required_claims`/`required_test_commands` (+ `max_evidence_age_seconds`) are enforced by task evaluation. Other fields are validated metadata, not a guarantee. |
| **POL-02** explicit requirements bypass policy required claims while fingerprint recorded | **Documented limitation:** explicit requirements define the task even when a policy file exists; policy fingerprint only detects later policy edits. MCP `begin_task` now materializes policy requirements when requirements are omitted (matching CLI). Docs warn not to let untrusted callers supply weaker explicit requirements when policy is mandatory. Recommend owner accept or require a future merge-policy option. |
| **SEC-05-R** hook TaskCompleted skipped policy fingerprint | **Fixed:** adapter loads project `verification-gate.toml` (or shared default policy) and passes it to `evaluate_task`; invalid project policy yields a non-verified warning. Test updated. Complete-task check/lock race remains documented narrow concurrency risk. |
| **SEC-01-B** PostToolUse defaults exit 0 when no marker | **Accepted/documented:** PostToolUse success-event semantics treat missing marker as exit 0; `PostToolUseFailure` records failures/timeouts from error text. Explicit limitation in LIMITATIONS; not represented as structured exit capture. |
| **NET-01** legacy numeric private IP forms, file:// outside root, DNS hostnames, MCP direct remote check | **Partially fixed/documented:** `_host_is_blocked` now normalizes trailing dots and legacy numeric IPv4 forms via `inet_aton`; SECURITY.md containment claim corrected to carve out read-only `git ls-remote`; LIMITATIONS documents file:// outside root, unresolved DNS hostnames, and MCP direct call. Residual accepted with "do not expose MCP to untrusted clients". |
| **EVID-01** missing head silently disables truncation; key mode only creation-time; get/get_assessment prefix reads | **Fixed:** missing `.head` for non-empty log now returns integrity error; POSIX signing key mode broader than 0600 is rejected; `get` and `get_assessment` return None on integrity errors; LIMITATIONS updated. Residual same-user rewrite/delete both and crash-window fail-closed behavior documented. |
| **CLAIM-01 / SEC-02** wildcard claims (optional command/registry/release) | **Documented limitation:** LIMITATIONS now explicitly states omitted command matches any process/test_run and omitted registry/release matches any publication; examples require explicit identifiers. Not changed in schema for backward compatibility. |
| **TASK-01** duplicate requirement IDs at begin_task | **Fixed:** `begin_task` validates duplicates via `_merge_requirements` like `register_requirements`. |
| **DOC-01 / D-01..D-18** stale security/threat/limitations docs, counts, version refs | **Fixed** where material: SECURITY.md versions/tool count/containment/same-user note; LIMITATIONS L4/L24/L28/L29 and summary counts; README counts/roadmap/events/schema check note/testing; ARCHITECTURE tool counts/network/probe statements; INTEGRATIONS env/TaskCompleted/relative path; INTEGRATION_CONTRACT stable wording/policy notes; SECURITY_REVIEW count/path; CHANGELOG branch/header/link; QUICKSTART CLI caveat/CI wording; MCP validation backtick/network wording; hook CLI `--event` removes unsupported `session-end`. THREAT_MODEL remains largely a v0.2-era snapshot with updated pre-publication checklist? See release readiness report residual doc notes. |
| **F-01** invalid task id in `task status/report` exited 3 | **Fixed:** catches TaskError → exit 2; pending test coverage via existing CLI tests? Verified manually. |
| **F-02** repeat complete conditional behavior | **Fixed:** `complete_task` rejects already-completed tasks before evaluating (exit 2 / MCP tool error), matching docs. |
| **F-04** explicit `--policy` source path not resolved | **Fixed:** `policy_source` resolves explicit policy path via realpath; docs updated. |
