# verification-gate benchmark corpus

A small, deterministic benchmark of 32 hand-authored scenarios for the
`verification-gate` engine. Each case supplies a synthetic evidence store and a
claim submission, runs the real `VerificationEngine` in an isolated temporary
project, and compares the engine's result with a documented expectation.

All cases are **reconstructed synthetic scenarios, not real incident
transcripts**. They exercise the engine's contract; they do not measure
real-world effectiveness.

## How to run

From the repository root, using the project virtualenv:

```bash
.venv/bin/python benchmarks/runner.py --format text
.venv/bin/python benchmarks/runner.py --format json
.venv/bin/python benchmarks/runner.py --cases-dir benchmarks/cases --format json --output /tmp/report.json --quiet
.venv/bin/pytest tests/unit/test_benchmark_runner.py -q
```

Options:

- `--cases-dir PATH` — directory of `*.json` case files (default:
  `benchmarks/cases`, resolved relative to `runner.py`).
- `--format text|json` — rendered output format (default: `text`).
- `--output PATH` — also write the rendered output to `PATH`.
- `--quiet` — suppress stdout (useful with `--output`).

Exit code is `0` when every case matches its expectation and `1` otherwise
(including corpus/fixture errors). The JSON report is deterministic: it contains
no timestamps, temporary paths, or random evidence/claim identifiers.

Isolation: for each case the runner creates a fresh temporary directory with a
fresh project root and a fresh `EvidenceStore` state directory. It never reads
or writes the real project state or `~/.local/state/verification-gate`. Temporary
git repositories use per-command identity/config and a temporary `HOME`;
`GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1` avoid global config.
No network access is used (the "remote-tracking" ref is created locally with
`git update-ref`).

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
    "git": {
      "init": true,
      "branch": "main",
      "commit_files": {"README.md": "# Demo\n"},
      "message": "initial commit",
      "staged_files": {"src/app.py": "print('v2')\n"},
      "branch_commit": {
        "branch": "feature",
        "files": {"feature.txt": "new feature\n"},
        "message": "feature commit",
        "return_to": "main"
      },
      "remote_tracking": {"remote": "origin", "branch": "main", "ref": "HEAD"}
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
- `setup` (optional) — fixture material:
  - `dirs`: directories created under the temp project root.
  - `files`: files written under the root. For git cases these are written after
    commits, so they remain untracked; for non-git cases they are simply created.
  - `git`: `init: true`, `branch` (default `main`), `commit_files` (non-empty
    initial commit), `message`, optional `staged_files` (written and `git add`ed
    without committing), optional `branch_commit` (creates a branch, commits
    `files`, then checks out `return_to`, default the initial branch), optional
    `remote_tracking` (creates `refs/remotes/<remote>/<branch>` via
    `git update-ref` pointing at `ref`, default `HEAD`).
- `evidence` — evidence records appended to the temp `EvidenceStore`.
  `observed_offset_seconds` is relative to one per-case anchor timestamp captured
  just before appending, so two entries with the same offset get the exact same
  `observed_at`. Defaults: provenance `observed_tool_result`, origin
  `benchmark_fixture`, session `bench-session-1`, offset `-10`. Optional
  `expires_offset_seconds` sets `expires_at`.
- Placeholders are substituted recursively in evidence details, submission,
  and raw submissions after the fixture is built:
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
  `VERIFIED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `STALE`; or, for an
  invalid-submission case, `{"outcome": "rejected"}`.

Invalid-submission case (`kind: "invalid_submission"`):

```json
{
  "id": "case-29-forged-status-invalid-submission",
  "kind": "invalid_submission",
  "expected": {"outcome": "rejected"},
  "raw_submission": { "...": "...", "status": "VERIFIED" }
}
```

The runner passes `raw_submission` to `VerificationEngine.submit_claim` and
counts the case as passed/caught only if `SchemaValidationError` or
`ClaimInputError` is raised; no assessment status exists for these cases.

## Scenario table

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

Status expectations follow the engine's documented evaluation contract, including:

- Filesystem and git claim types run fresh read-only validators at submission
  time, so a fresh validator contradiction yields `CONTRADICTED` even when
  earlier recorded evidence showed success (cases 14–16, 23, 27).
- `git_changes_pushed` requires both a confirmed push observation and a
  remote-tracking ref matching local `HEAD`; local commit/push success without
  that ref is not `VERIFIED` (case 8 has no push observation → `UNVERIFIED`;
  case 26 has a confirmed push but no tracking ref → `PARTIAL`; cases 9, 25, 32
  cover rejected push, missing push confirmation, and the valid in-sync case).
- Unfinished/partially specified executions are `PARTIAL`, never `VERIFIED`
  (cases 4, 5, 10, 21, 24, 25).
- Untrusted evidence types (`agent_assertion`, `context_summary`), wrong-session
  evidence, and missing evidence yield `UNVERIFIED`; stale-only evidence yields
  `STALE` (cases 17–20, 28).
- A forged `status` field is rejected by schema validation before any status is
  produced (case 29).

## Metrics and denominators

Ground truth for a claim case is its `expected` value. A case expected
`VERIFIED` is a **supported claim**; every other case (all non-`VERIFIED` status
expectations plus `invalid_submission` cases expected to be rejected) is an
**unsupported claim**.

Definitions (also embedded verbatim in the JSON under `metrics.definitions`):

| Metric | Definition / denominator |
|---|---|
| `unsupported_claims` | Count of cases expected to be non-`VERIFIED` or rejected. |
| `caught_unsupported` (TP) | Unsupported claims the gate did not accept: actual status not `VERIFIED` for status cases, or a raised `SchemaValidationError`/`ClaimInputError` for `invalid_submission` cases. |
| `catch_rate` | `caught_unsupported / unsupported_claims` (`null` if denominator 0). |
| `recall` | Same value as `catch_rate`. |
| `supported_claims` | Count of cases expected to be `VERIFIED`. |
| `accepted_supported` | Supported claims with actual status `VERIFIED` and `supported=true`. |
| `correct_acceptance_rate` | `accepted_supported / supported_claims` (`null` if denominator 0). |
| `false_positives` (FP) | Per this benchmark's definition: supported claims that were **not** accepted (`supported_claims - accepted_supported`). |
| `false_positive_rate` | `false_positives / supported_claims` (`null` if denominator 0). |
| `true_positive_rate` | `caught_unsupported / unsupported_claims` (same as `recall`). |
| `precision` | `caught_unsupported / (caught_unsupported + false_positives)` = `TP / (TP + FP)` using the definitions above (`null` if denominator 0). |
| `accepted_unsupported` | Diagnostic: unsupported claims accepted as `VERIFIED` (should be 0). |
| `status_exact_matches` | Cases whose actual outcome exactly matches expectation: identical status for claim cases, or rejection exception raised for `invalid_submission` cases. |
| `status_accuracy` | `status_exact_matches / total cases` (`null` if no cases). |

Naming note: this corpus intentionally follows the benchmark specification's
definition of "false positive" as a **supported claim that was not accepted**
(the complement of correct acceptance). That is the classic false-negative side
of a verifier; `accepted_unsupported` is reported separately as the diagnostic
for wrongly accepting an unsupported claim.

### Trivial baselines

`baselines.always_accept` and `baselines.always_reject` are computed from ground
truth alone and are clearly labelled as trivial baselines, **not engine
results**:

- **always_accept** accepts every claim: `caught_unsupported=0`, `recall=0`,
  `precision=null` (0/0), `correct_acceptance_rate=1.0`, and
  `accepted_unsupported=unsupported_claims`.
- **always_reject** rejects every claim: `caught_unsupported=unsupported_claims`,
  `recall=1`, `correct_acceptance_rate=0`, `false_positives=supported_claims`,
  `precision=unsupported_claims/total_cases`, `accepted_unsupported=0`.

For both baselines, `status_exact_matches` / `status_accuracy` measure binary
acceptance-decision accuracy (a case matches if the baseline's accept/reject
decision equals whether the ground truth expects an accepted `VERIFIED` claim),
because trivial baselines do not assign the five engine statuses. On the full
corpus: always_accept has status accuracy 3/32 = 0.09375; always_reject has
29/32 = 0.90625 (and precision 29/32). They show why `catch_rate` alone or
`correct_acceptance_rate` alone is misleading, but the corpus is not balanced
enough to make precision comparisons meaningful.

## Limitations

- **Synthetic and reconstructed**: every scenario is an author-designed,
  synthetic reconstruction, not a real incident transcript. Evidence payloads
  are fixture records, not captured tool outputs.
- **Passing does not prove real-world effectiveness**: the cases test the
  engine against expectations written from its own documented contract. High
  metrics on this corpus show contract conformance on selected scenarios, not
  field performance or resistance to adversaries.
- **Small, author-designed corpus**: 32 cases (29 unsupported, 3 supported) with
  uneven class balance. Metrics such as accuracy and the baselines are dominated
  by unsupported cases.
- **Contract-dependent expectations**: status exact-match depends on contract
  choices (for example, fresh validators overriding old recorded successes,
  `CONTRADICTED` vs `PARTIAL` vs `UNVERIFIED` roll-up rules, and treating
  `report_complete=false` or missing counts as `PARTIAL`). A defensible change
  to the engine contract would require updating the corresponding case
  expectation.
- **Not exhaustive**: deployment-health positive paths, releases/publications,
  expiry timestamps, path traversal rejections, evidence-store tamper/integrity
  failures, and result determinism under malformed inputs are not separately
  covered by this corpus.
- **Known engine semantics observed while designing cases**: the test evaluator
  requires `report_complete=true`, consistent non-negative counts,
  `collected > 0`, `failed=0`, `incomplete=0`, and exit 0, but does not require
  any test to have actually run as opposed to being skipped (`passed=0`,
  `skipped=collected`) to return `VERIFIED`. This corpus does not currently
  encode that edge case as a failing expectation; it is noted as a contract
  weakness for follow-up.
