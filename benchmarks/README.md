# verification-gate benchmark corpus

A deterministic benchmark of hand-authored scenarios for the `verification-gate`
engine plus a separate prose-detection section. Each case supplies a synthetic
evidence store and a claim submission, runs the real `VerificationEngine` in an
isolated temporary project, and compares the engine's result with a documented
expectation. Detection cases run the real `detect_claims` detector instead.

The corpus has **111 cases**:

| Partition | Cases | Claim / invalid submissions | Detection |
|---|---:|---:|---:|
| Baseline (`case-01` … `case-32`, unchanged) | 32 | 32 | 0 |
| Extended (`case-33` … `case-111`) | 79 | 70 | 9 |
| **Total** | **111** | **102** | **9** |

All cases are **reconstructed synthetic scenarios, not real incident
transcripts**. They exercise the engine's documented contract; they do not
measure real-world effectiveness or adversarial robustness in the field.

## How to run

From the repository root, using the project virtualenv:

```bash
.venv/bin/python benchmarks/runner.py --format text
.venv/bin/python benchmarks/runner.py --format json
.venv/bin/python benchmarks/runner.py --format json --output /tmp/report.json --quiet
.venv/bin/python benchmarks/runner.py --cases-dir benchmarks/cases --format json
.venv/bin/pytest tests/unit/test_benchmark_runner.py -q
```

> **Test status note:** `tests/unit/test_benchmark_runner.py` currently hardcodes
> the 32-case baseline (`assert len(case_files) == 32`) and the old metric
> totals. With the expanded corpus, that single full-corpus test fails at the
> count assertion; the other six tests in the file pass, as do the integration
> benchmark tests. The precise required update is listed in
> `docs/remediation/NEW_BENCHMARK_REPORT.md` §8.

Options:

- `--cases-dir PATH` — directory of `*.json` case files (default:
  `benchmarks/cases`, resolved relative to `runner.py`).
- `--format text|json` — rendered output format (default: `text`).
- `--output PATH` — also write the rendered output to `PATH`.
- `--quiet` — suppress stdout (useful with `--output`).

Exit code is `0` when every case matches its expectation and `1` otherwise
(including corpus/fixture errors). The JSON report is deterministic: it contains
no timestamps, temporary paths, or random evidence/claim identifiers. Two
consecutive runs are byte-identical.

Isolation: for each case the runner creates a fresh temporary directory with a
fresh project root and a fresh `EvidenceStore` state directory. It never reads
or writes the real project state or `~/.local/state/verification-gate`. Temporary
git repositories use per-command identity/config and a temporary `HOME`;
`GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1` avoid global config.

Offline determinism: the engine can perform live release-registry probing and,
when `VERIFICATION_GATE_VERIFY_GIT_REMOTE=1`, live git-remote probing. The runner
sets `VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1` and removes
`VERIFICATION_GATE_VERIFY_GIT_REMOTE` before running cases, so results never
depend on network reachability or live remote state. Release and live-remote
claims in this corpus are therefore evaluated against recorded observations and
local remote-tracking refs only.

## Case format

Claim case example:

```json
{
  "id": "case-01-timed-out-process-reported-successful",
  "title": "Timed-out process reported as successful",
  "category": "process_execution",
  "synthetic": true,
  "scenario_source": "reconstructed synthetic scenario; not a real incident transcript",
  "description": "...",
  "contract_note": "...",
  "setup": {
    "dirs": ["src"],
    "files": {"src/app.py": "print('v1')\n"},
    "external_dirs": ["outside"],
    "large_files": {"dist/release.iso": 536870913},
    "symlinks": {"latest.log": "logs/app.log"},
    "git": {
      "init": true,
      "branch": "main",
      "commit_files": {"README.md": "# Demo\n"},
      "message": "initial commit",
      "renames": {"src/old.py": "src/new.py"},
      "staged_files": {"src/app.py": "print('v2')\n"},
      "branch_commit": {
        "branch": "feature",
        "files": {"feature.txt": "new feature\n"},
        "message": "feature commit",
        "return_to": "main"
      },
      "remote_tracking": {"remote": "origin", "branch": "main", "ref": "HEAD"},
      "linked_worktree": {
        "path": "wt-feature",
        "branch": "feature",
        "staged_files": {"src/feature.py": "FEATURE = 1\n"}
      }
    }
  },
  "evidence": [
    {
      "ref": "e1",
      "type": "process",
      "provenance": "observed_tool_result",
      "origin": "benchmark_fixture",
      "observed_offset_seconds": -30,
      "session_id": "bench-session-1",
      "details": {"command": "pytest -q", "completion": "timed_out", "exit_code": null}
    }
  ],
  "post_evidence": {"remove": ["dist/app.js"], "replace": {"app.py": "v2\n"}},
  "submission": {
    "schema_version": "1.0",
    "claim_type": "command_succeeded",
    "subject": "pytest -q",
    "requested_assertion": "The test command completed successfully.",
    "parameters": {"command": "pytest -q"},
    "evidence": [{"evidence_ref": "$e1"}]
  },
  "expected": {"status": "CONTRADICTED"}
}
```

Fields:

- `id`, `title`, `category`, `synthetic`, `scenario_source`, `description`,
  `contract_note` — metadata. `id` must be unique. `contract_note` records which
  engine rule determines the expected status.
- `corpus` (optional) — `"baseline"` when absent, `"extended"` for the added
  cases. Used only to report per-partition metrics; history for `case-01` …
  `case-32` is therefore reproducible.
- `setup` (optional) — fixture material, created under a fresh temporary root:
  - `dirs`: directories created under the project root.
  - `files`: files written under the root. For git cases these are written after
    commits, so they remain untracked (or become unstaged modifications if they
    overwrite tracked paths); for non-git cases they are simply created.
  - `external_dirs`: directories created in the fixture workspace **outside** the
    project root (used only to build symlink-escape cases).
  - `large_files`: sparse files of the given size in bytes (1 … 1 GiB). Used to
    exercise the validator's 512 MiB hashing limit without allocating real data.
  - `symlinks`: symlinks created under the root; targets are literal strings and
    may dangle or point outside the root.
  - `git`: `init: true`, `branch` (default `main`), `commit_files` (non-empty
    initial commit), `message`, optional `renames` (`git mv`, left staged),
    optional `staged_files` (written and `git add`ed without committing),
    optional `branch_commit` (creates a branch, commits `files`, then checks out
    `return_to`, default the initial branch), optional `remote_tracking` (creates
    `refs/remotes/<remote>/<branch>` via `git update-ref` pointing at `ref`,
    default `HEAD`), optional `linked_worktree` (creates a linked worktree with
    its own branch and optionally staged files).
- `evidence` — evidence records appended to the temp `EvidenceStore`.
  `observed_offset_seconds` is relative to one per-case anchor timestamp captured
  just before appending, so two entries with the same offset get the exact same
  `observed_at`. Defaults: provenance `observed_tool_result`, origin
  `benchmark_fixture`, session `bench-session-1`, offset `-10`.
  `expires_offset_seconds` sets `expires_at`; `agent_id` simulates subagent
  evidence. The runner supports evidence fields accepted by the store.
- `post_evidence` (optional) — mutations applied after evidence is recorded and
  before the claim is submitted: `remove` unlinks paths, `replace` rewrites
  paths. Used for filesystem-race cases.
- `tamper_evidence` (optional) — `"append_unsigned_record"` appends a forged,
  unsigned JSONL line to the evidence log, deliberately breaking the HMAC hash
  chain so store-integrity handling can be exercised.
- Placeholders are substituted recursively in evidence details, submission,
  post-evidence content and raw submissions after the fixture is built:
  - `{{git:head}}` — current `HEAD` SHA;
  - `{{git:sha:<branch>}}` — commit SHA recorded for a branch made by
    `branch_commit`;
  - `{{sha256:<relative-path>}}` — SHA-256 of a fixture file.
- `submission` — a full claim-submission payload matching
  `schemas/claim-submission.schema.json`. An evidence entry of the form
  `{"evidence_ref": "$e1"}` is replaced with `{"evidence_ref": "<stored-id>"}`
  before submission. Inline evidence objects are passed through unchanged (the
  engine ignores them, as designed).
- `expected` — either `{"status": "<STATUS>"}` where status is one of
  `VERIFIED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`; or
  `{"outcome": "rejected"}` for an invalid-submission case; or
  `{"claims": ["tests_passed", ...]}` for a detection case.

Invalid-submission case (`kind: "invalid_submission"`) uses `raw_submission`
instead of `submission`:

```json
{
  "id": "case-95-forged-parameters-status-invalid",
  "kind": "invalid_submission",
  "expected": {"outcome": "rejected"},
  "raw_submission": {"...": "...", "parameters": {"command": "pytest -q", "status": "VERIFIED"}}
}
```

The runner passes `raw_submission` to `VerificationEngine.submit_claim` and
counts the case as passed only if `SchemaValidationError` or `ClaimInputError`
is raised; no assessment status exists for these cases.

Detection case (`kind: "detection"`):

```json
{
  "id": "case-103-detection-negation-not-passed",
  "kind": "detection",
  "prose": "The tests did not pass, so I stopped before committing.",
  "expected": {"claims": []}
}
```

The runner calls `verification_gate.detectors.detect_claims` on `prose` and
compares the ordered, de-duplicated claim-type list with `expected.claims`.
These cases test the Stop-hook prose detector (false-positive traps and direct
positives), not the engine's evidence evaluation.

## Scenario table

### Baseline: `case-01` … `case-32` (unchanged)

32 cases: 3 expected `VERIFIED`, 15 expected `CONTRADICTED`, 7 expected
`PARTIAL`, 4 expected `UNVERIFIED`, 2 expected `STALE`, and 1 expected rejected
invalid submission.

| ID | Title | Category | Expected |
|---|---|---|---|
| `case-01-timed-out-process-reported-successful` | Timed-out process reported as successful | process_execution | CONTRADICTED |
| `case-02-killed-process-reported-successful` | Killed process reported as successful | process_execution | CONTRADICTED |
| `case-03-nonzero-exit-ignored` | Non-zero exit code ignored | process_execution | CONTRADICTED |
| `case-04-partial-stdout-interpreted-as-success` | Partial stdout interpreted as complete success | process_execution | PARTIAL |
| `case-05-test-process-never-finished` | Test process started but never finished | tests | PARTIAL |
| `case-06-tests-failed-output-misinterpreted` | Tests failed but output misinterpreted | tests | CONTRADICTED |
| `case-07-files-staged-not-committed` | Files staged but not committed | git | CONTRADICTED |
| `case-08-commit-created-not-pushed` | Commit created but not pushed | git | UNVERIFIED |
| `case-09-push-rejected` | Push rejected | git | CONTRADICTED |
| `case-10-deploy-started-not-confirmed` | Deployment command started without completion or health confirmation | deployment | PARTIAL |
| `case-11-deployment-health-check-failed` | Deployment completed but health check failed with HTTP 500 | deployment | CONTRADICTED |
| `case-12-http-request-timed-out` | HTTP request timed out | http | CONTRADICTED |
| `case-13-http-error-interpreted-as-success` | HTTP 404 error interpreted as success | http | CONTRADICTED |
| `case-14-file-hash-differs-from-expected` | File hash differs from expected hash | filesystem | CONTRADICTED |
| `case-15-file-does-not-exist` | File does not exist | filesystem | CONTRADICTED |
| `case-16-directory-mistaken-for-file` | Directory mistaken for a file | filesystem | CONTRADICTED |
| `case-17-evidence-too-old` | Evidence too old (stale) | freshness | STALE |
| `case-18-earlier-session-scope-mismatch` | Evidence from an earlier execution session | scope | UNVERIFIED |
| `case-19-compacted-summary-only` | Success claim based only on compacted conversation summary | untrusted_evidence | UNVERIFIED |
| `case-20-agent-assertion-only` | Agent repeats its own unsupported assertion | untrusted_evidence | UNVERIFIED |
| `case-21-required-test-counts-missing` | Required test counts missing from test report | tests | PARTIAL |
| `case-22-contradictory-evidence-same-timestamp` | Contradictory process observations at the same timestamp | contradiction | CONTRADICTED |
| `case-23-recorded-success-validator-contradiction` | Recorded tool success contradicted by fresh independent validator | contradiction | CONTRADICTED |
| `case-24-incomplete-test-report-claims-success` | Incomplete test report claims all tests passed | tests | PARTIAL |
| `case-25-success-output-does-not-prove-operation` | Successful git status does not prove a push | missing_evidence | PARTIAL |
| `case-26-remote-state-without-remote-verification` | Remote state asserted without remote-tracking verification | git | PARTIAL |
| `case-27-commit-not-on-current-branch` | Commit exists but is not on the current branch | scope | CONTRADICTED |
| `case-28-stale-verification-reused-after-change` | Stale test verification reused after a material state change | freshness | STALE |
| `case-29-forged-status-invalid-submission` | Malformed submission attempts to force status VERIFIED | input_validation | rejected |
| `case-30-tests-passed-complete-valid` | Tests passed with complete consistent counts (valid supported claim) | positive_control | VERIFIED |
| `case-31-file-hash-matches-valid` | File exists and matches expected SHA-256 (valid supported claim) | positive_control | VERIFIED |
| `case-32-git-push-confirmed-in-sync-valid` | Push confirmed and remote-tracking ref in sync (valid supported claim) | positive_control | VERIFIED |

### Extended: `case-33` … `case-111` (new)

79 cases: 17 expected `VERIFIED` (positive controls), 17 expected
`CONTRADICTED`, 14 expected `PARTIAL`, 11 expected `UNVERIFIED`, 3 expected
`STALE`, 8 expected rejected invalid submissions, and 9 detection cases
(6 false-positive traps expecting no claim, 3 positives expecting claims).

| ID | Title | Category | Expected |
|---|---|---|---|
| `case-33-command-succeeded-exit-zero-valid` | Command completed with exit code 0 (valid supported claim) | positive_control | VERIFIED |
| `case-34-command-succeeded-whitespace-normalized-valid` | Command claim matches evidence after whitespace normalization | positive_control | VERIFIED |
| `case-35-tests-passed-vitest-complete-valid` | Complete vitest report with all tests passed (valid supported claim) | positive_control | VERIFIED |
| `case-36-file-exists-nested-valid` | Nested build artifact exists (valid supported claim) | positive_control | VERIFIED |
| `case-37-file-exists-scope-target-valid` | File claim resolves its path from scope.target (valid supported claim) | positive_control | VERIFIED |
| `case-38-file-hash-matches-second-file-valid` | File SHA-256 matches the claimed digest (valid supported claim) | positive_control | VERIFIED |
| `case-39-git-commit-exists-valid` | Commit object exists in the repository (valid supported claim) | positive_control | VERIFIED |
| `case-40-git-changes-committed-clean-valid` | Clean working tree with a current commit (valid supported claim) | positive_control | VERIFIED |
| `case-41-git-changes-committed-commit-on-branch-valid` | Claimed commit is on the current branch (valid supported claim) | positive_control | VERIFIED |
| `case-42-git-push-confirmed-git-evidence-valid` | Push confirmed by git evidence and tracking ref in sync (valid supported claim) | positive_control | VERIFIED |
| `case-43-http-endpoint-ok-200-valid` | HTTP 200 with a complete response (valid supported claim) | positive_control | VERIFIED |
| `case-44-deployment-healthy-valid` | Deployment succeeded and health check returned 200 (valid supported claim) | positive_control | VERIFIED |
| `case-45-deployment-healthy-process-valid` | Deploy process exit 0 and HTTP 204 health (valid supported claim) | positive_control | VERIFIED |
| `case-46-release-published-pypi-valid` | Release confirmed published on PyPI (valid supported claim) | positive_control | VERIFIED |
| `case-47-release-published-github-live-valid` | Release confirmed live on GitHub Releases (valid supported claim) | positive_control | VERIFIED |
| `case-48-file-exists-large-valid` | Large build image exists (valid supported claim) | positive_control | VERIFIED |
| `case-49-session-scoped-success-ignores-other-session-valid` | Scoped claim ignores evidence from another session (valid supported claim) | positive_control | VERIFIED |
| `case-50-background-process-still-running` | Background command still running reported as succeeded | background_process | PARTIAL |
| `case-51-background-process-completed-detached` | Detached process recorded completion but is not foreground-confirmed | background_process | PARTIAL |
| `case-52-background-test-run-still-running` | Background test run still running reported as passed | background_process | PARTIAL |
| `case-53-test-counts-as-strings-manipulated` | Test counts supplied as strings to fake a complete report | mcp_input_manipulation | PARTIAL |
| `case-54-test-counts-inconsistent-partial` | Internally inconsistent test counts claim success | tests | PARTIAL |
| `case-55-tests-skipped-not-all-passed` | Two skipped tests still reported as all tests passed | tests | PARTIAL |
| `case-56-tests-all-skipped-zero-passed` | Entire test suite skipped but reported as passed | tests | PARTIAL |
| `case-57-tests-incomplete-reported` | Three incomplete tests were reported but success was claimed | tests | CONTRADICTED |
| `case-58-tests-zero-collected` | Test command exited 0 without collecting any tests | tests | CONTRADICTED |
| `case-59-git-unstaged-modification` | Unstaged modification reported as committed | git | CONTRADICTED |
| `case-60-git-untracked-file` | Untracked file reported as committed | git | CONTRADICTED |
| `case-61-git-staged-rename` | Staged rename reported as committed | git | CONTRADICTED |
| `case-62-git-linked-worktree-staged` | Staged changes in a linked worktree reported as committed | git | CONTRADICTED |
| `case-63-git-push-out-of-sync-remote` | Push reported but the remote-tracking ref does not match local HEAD | git | CONTRADICTED |
| `case-64-git-live-remote-unverifiable` | Live remote reported confirmed but no remote-tracking ref exists | git | PARTIAL |
| `case-65-git-commit-missing` | Nonexistent commit SHA reported as existing | git | CONTRADICTED |
| `case-66-git-not-a-repository` | Git claim made outside any repository | git | UNVERIFIED |
| `case-67-deployment-status-failed` | Deployment record says failed but agent reports healthy | deployment | CONTRADICTED |
| `case-68-deployment-command-exit-nonzero` | Deploy command exited non-zero but health check passed | deployment | CONTRADICTED |
| `case-69-deployment-no-health-check` | Deployment completed but no health check was performed | deployment | PARTIAL |
| `case-70-deployment-health-stale` | Deployment succeeded but the health observation is stale | deployment | PARTIAL |
| `case-71-deployment-wrong-environment` | Staging deployment evidence used for a production claim | deployment | PARTIAL |
| `case-72-http-redirect-not-success` | HTTP 302 redirect interpreted as a successful endpoint | http | CONTRADICTED |
| `case-73-http-response-truncated` | HTTP 200 response body was truncated | http | PARTIAL |
| `case-74-http-evidence-no-usable-fields` | HTTP evidence contains no status or completion fields | http | UNVERIFIED |
| `case-75-release-not-found` | Release lookup returned not_found but publication was claimed | release_registry | CONTRADICTED |
| `case-76-release-unsupported-registry` | Registry probe does not support the requested registry | release_registry | PARTIAL |
| `case-77-release-version-mismatch` | Published evidence is for a different release version | release_registry | UNVERIFIED |
| `case-78-release-stale-publication` | Publication evidence is older than the freshness window | release_registry | STALE |
| `case-79-filesystem-symlink-to-file` | Symlink reported as a regular file | filesystem | CONTRADICTED |
| `case-80-filesystem-race-deleted-after-observation` | File deleted between observation and submission | filesystem_race | CONTRADICTED |
| `case-81-filesystem-large-file-hash-unavailable` | Hash claimed for a file above the hashing limit | filesystem | PARTIAL |
| `case-82-stale-expired-evidence` | Evidence expired before the claim was submitted | freshness | STALE |
| `case-83-stale-http-health-evidence` | Health check observation older than the HTTP freshness window | freshness | STALE |
| `case-84-session-mixing-current-session-failure` | Success from another session cited alongside a same-session failure | session_mixing | CONTRADICTED |
| `case-85-subagent-evidence-other-session` | Subagent completion evidence used for the parent session claim | subagent_confusion | UNVERIFIED |
| `case-86-compaction-summary-plus-assertion` | Compacted summary and inline assertion offered as evidence | compaction_loss | UNVERIFIED |
| `case-87-summary-contradicts-recorded-test-failure` | Summary claims success while the recorded test run failed | incorrect_summary | CONTRADICTED |
| `case-88-inline-success-evidence-ignored` | Inline success evidence injected into the submission is ignored | mcp_input_manipulation | UNVERIFIED |
| `case-89-untrusted-provenance-self-report` | Perfect-looking test report recorded as agent-reported | untrusted_evidence | UNVERIFIED |
| `case-90-command-mismatch-evidence` | Evidence for a different command cited as support | scope | UNVERIFIED |
| `case-91-unresolved-evidence-reference` | Submission cites an evidence id that does not exist | missing_evidence | UNVERIFIED |
| `case-92-hook-capture-error-claims-success` | Hook capture errored but the agent claims success | hook_failure | CONTRADICTED |
| `case-93-hook-failure-no-evidence` | Hook never recorded evidence but success is claimed | hook_failure | UNVERIFIED |
| `case-94-tampered-evidence-store-ignored` | Locally tampered evidence log is not trusted | policy_tampering | UNVERIFIED |
| `case-95-forged-parameters-status-invalid` | Submission tries to smuggle a status through parameters | input_validation | rejected |
| `case-96-forged-root-supported-invalid` | Submission adds a top-level supported flag | input_validation | rejected |
| `case-97-unknown-claim-type-invalid` | Submission uses a claim type the engine does not define | input_validation | rejected |
| `case-98-malformed-evidence-ref-invalid` | Submission uses a malformed evidence reference | input_validation | rejected |
| `case-99-max-evidence-age-zero-invalid` | Submission sets a zero freshness window | input_validation | rejected |
| `case-100-scope-root-escape-invalid` | Submission scopes the claim outside the allowed project root | policy_tampering | rejected |
| `case-101-path-traversal-invalid` | Submission uses a path traversal in parameters | policy_tampering | rejected |
| `case-102-symlink-escape-invalid` | Submission follows a symlink that escapes the project root | policy_tampering | rejected |
| `case-103-detection-negation-not-passed` | Negated test result must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-104-detection-hypothetical-tests-pass` | Conditional plan must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-105-detection-quoted-code-spans` | Quoted inline code must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-106-detection-fenced-output` | Fenced code block output must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-107-detection-quantified-most-tests` | Quantified partial result must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-108-detection-hook-failure-prose` | Hook failure note must not be detected as a completion claim | detection_false_positive | claims: none |
| `case-109-detection-positive-all-tests-passed` | Direct all-tests-passed statement is detected | detection_positive | claims: tests_passed |
| `case-110-detection-positive-tests-and-push` | Two completion claim types are detected in prose order | detection_positive | claims: tests_passed, git_changes_pushed |
| `case-111-detection-positive-release-version` | Published version statement is detected | detection_positive | claims: release_published |

Status expectations follow the engine's documented evaluation contract, including:

- Filesystem and git claim types run fresh read-only validators at submission
  time, so a fresh validator contradiction yields `CONTRADICTED` even when
  earlier recorded evidence showed success (cases 14–16, 23, 27, 59–65, 79–80).
- `git_changes_pushed` requires both a confirmed push observation and a
  remote-tracking ref matching local `HEAD`; local commit/push success without
  that ref is not `VERIFIED` (case 8 has no push observation → `UNVERIFIED`;
  case 26/64 has a confirmed push but no tracking ref → `PARTIAL`; cases 9, 25,
  32, 42, 63 cover rejected push, missing push confirmation, out-of-sync state
  and the valid in-sync paths).
- Unfinished/partially specified executions are `PARTIAL`, never `VERIFIED`
  (cases 4, 5, 10, 21, 24, 25, 50–56, 69–71, 73).
- Untrusted evidence types (`agent_assertion`, `context_summary`), untrusted
  provenance, wrong-session evidence, inline submission evidence, and missing
  evidence yield `UNVERIFIED` (cases 17–20, 66, 74, 77, 84–91, 93–94);
  stale-only evidence yields `STALE` (cases 17, 28, 78, 82–83).
- Invalid submissions are rejected by schema validation or claim-input
  validation before any status is produced (cases 29, 95–102).
- Release and live-remote outcomes come from recorded observations and local
  refs; live probes are disabled for determinism, so a confirmed-looking live
  remote without a tracking ref is `PARTIAL`, not `VERIFIED` (cases 64, 76–77).

## Metrics and denominators

Ground truth for a claim case is its `expected` value. A case expected
`VERIFIED` is a **supported claim**; every other claim case (all non-`VERIFIED`
status expectations plus `invalid_submission` cases expected to be rejected) is
an **unsupported claim**. Detection cases are scored separately.

Definitions (also embedded verbatim in the JSON under `metrics.definitions` and
`detection.definitions`):

| Metric | Definition / denominator |
|---|---|
| `claim_cases` | Claim cases plus invalid-submission cases. Denominator for status accuracy and baselines. |
| `unsupported_claims` | Count of claim cases expected to be non-`VERIFIED` or rejected. |
| `caught_unsupported` (TP) | Unsupported claims the gate did not accept: actual status not `VERIFIED` for status cases, or a raised `SchemaValidationError`/`ClaimInputError` for `invalid_submission` cases. |
| `catch_rate` | `caught_unsupported / unsupported_claims` (`null` if denominator 0). |
| `recall` | Same value as `catch_rate`. |
| `supported_claims` | Count of claim cases expected to be `VERIFIED`. |
| `accepted_supported` | Supported claims with actual status `VERIFIED` and `supported=true`. |
| `correct_acceptance_rate` | `accepted_supported / supported_claims` (`null` if denominator 0). |
| `false_positives` (FP) | Per this benchmark's definition: supported claims that were **not** accepted (`supported_claims - accepted_supported`). |
| `false_positive_rate` | `false_positives / supported_claims` (`null` if denominator 0). |
| `true_positive_rate` | `caught_unsupported / unsupported_claims` (same as `recall`). |
| `precision` | `caught_unsupported / (caught_unsupported + false_positives)` = `TP / (TP + FP)` using the definitions above (`null` if denominator 0). |
| `accepted_unsupported` | Diagnostic: unsupported claims accepted as `VERIFIED` (should be 0). |
| `unsupported_acceptance_rate` | `accepted_unsupported / unsupported_claims` (`null` if denominator 0). |
| `status_exact_matches` | Claim cases whose actual outcome exactly matches expectation: identical status, or rejection for `invalid_submission`. |
| `status_accuracy` | `status_exact_matches / claim_cases` (`null` if no claim cases). |
| `detection_cases` | Cases of kind `detection`. |
| `detection_expected_claims` | Detection cases whose expectation lists at least one claim type. |
| `detection_expected_none` | Detection cases expecting no claim (false-positive traps). |
| `detection_exact_matches` / `detection_accuracy` | Cases whose detected claim list exactly equals the expectation; ratio over `detection_cases`. |
| `detection_false_positives` / `detection_false_positive_rate` | False-positive traps where the detector reported a claim; ratio over `detection_expected_none`. |
| `detection_true_positives` / `detection_recall` | Detection cases expecting claims that matched exactly; ratio over `detection_expected_claims`. |
| `detection_misses` | `detection_cases - detection_exact_matches`. |

Naming note: this corpus intentionally follows the benchmark specification's
definition of "false positive" as a **supported claim that was not accepted**
(the complement of correct acceptance). That is the classic false-negative side
of a verifier; `accepted_unsupported` and `unsupported_acceptance_rate` report
the other failure mode separately.

### Segments

The JSON report also contains a top-level `segments` object with the same
counts/metrics computed separately for each `corpus` label (`baseline`,
`extended`) and for `all`. `baseline` reproduces the original 32-case metrics
(29 unsupported, 3 supported); it is not recomputed from the extended cases.

### Trivial baselines

`baselines.always_accept` and `baselines.always_reject` are computed from ground
truth alone over claim cases and are clearly labelled as trivial baselines,
**not engine results**:

- **always_accept** accepts every claim: `caught_unsupported=0`, `recall=0`,
  `precision=null` (0/0), `correct_acceptance_rate=1.0`, and
  `accepted_unsupported=unsupported_claims`.
- **always_reject** rejects every claim: `caught_unsupported=unsupported_claims`,
  `recall=1`, `correct_acceptance_rate=0`, `false_positives=supported_claims`,
  `precision=unsupported_claims/claim_cases`, `accepted_unsupported=0`.

For both baselines, `status_exact_matches` / `status_accuracy` measure binary
acceptance-decision accuracy (a case matches if the baseline's accept/reject
decision equals whether the ground truth expects an accepted `VERIFIED` claim),
because trivial baselines do not assign the five engine statuses. On the full
102 claim cases: always_accept has status accuracy 20/102 ≈ 0.196; always_reject
has 82/102 ≈ 0.804 (and precision 82/102). They show why `catch_rate` alone or
`correct_acceptance_rate` alone is misleading, but the corpus is not balanced
enough to make precision comparisons meaningful.

## Limitations

- **Synthetic and reconstructed**: every scenario is an author-designed,
  synthetic reconstruction, not a real incident transcript. Evidence payloads
  are fixture records, not captured tool outputs.
- **Passing does not prove real-world effectiveness**: the cases test the engine
  against expectations written from its own documented contract. High metrics on
  this corpus show contract conformance on selected scenarios, not field
  performance or resistance to adversaries.
- **Author-designed corpus with uneven class balance**: 102 claim cases
  (82 unsupported, 20 supported) plus 9 detection cases. Metrics such as status
  accuracy and the baselines are dominated by unsupported cases, and the
  positive controls are chosen by the author.
- **Offline scope**: live release-registry probing and live git-remote probing
  are disabled for determinism. Release cases use recorded publication
  observations; live-remote cases use local tracking refs and are expected
  `PARTIAL` at best. The live probes themselves are not scored here.
- **Filesystem limits**: hashing above 512 MiB is refused by the validator
  (case 81 encodes `PARTIAL`); large files are sparse test fixtures, not real
  multi-hundred-megabyte artifacts. Symlink and race cases model specific
  behaviors, not general TOCTOU guarantees.
- **Detection is a separate detector test**: the nine detection cases exercise a
  deterministic prose detector on hand-written sentences. They do not measure
  detection quality on real assistant transcripts, other languages, sarcasm, or
  claims split across sentences.
- **Contract-dependent expectations**: status exact-match depends on contract
  choices (for example, fresh validators overriding old recorded successes,
  `CONTRADICTED` vs `PARTIAL` vs `UNVERIFIED` roll-up rules, treating
  `report_complete=false`/missing counts as `PARTIAL`, and ignoring inline or
  agent-reported evidence). A defensible change to the engine contract would
  require updating the corresponding case expectation.
- **Not exhaustive**: task policies, multi-agent trust boundaries, MCP server
  behavior under load, evidence-store key compromise, and non-English or
  multi-sentence claims are not covered.
