# Benchmark Results

**All cases are reconstructed synthetic scenarios written by the project author,
not real incident transcripts.** The numbers below measure conformance to this
project's documented evidence contract on a small, deliberately chosen corpus.
They do **not** establish real-world effectiveness, precision on naturally
occurring claims, or resistance to a motivated adversary.

- Engine version: `0.1.0`
- Corpus: 32 cases (`benchmarks/cases/`), 32 executed, 32 expected-outcome matches
- Command: `.venv/bin/python benchmarks/runner.py --format text`
- JSON artifact (optional): `.venv/bin/python benchmarks/runner.py --format json --output result.json`
- Date of recorded run: 2026-12-18

## Headline numbers (measured)

| Metric | Value |
|---|---|
| Cases | 32 |
| Expected outcomes matched | 32 / 32 (100%) |
| Unsupported claims (`unsupported_claims`) | 29 |
| Unsupported claims caught (`caught_unsupported`, TP per this corpus) | 29 |
| Catch rate / recall / true positive rate | 29 / 29 = 1.0 |
| Unsupported claims wrongly accepted (`accepted_unsupported`) | 0 |
| Supported claims (`supported_claims`, expected `VERIFIED`) | 3 |
| Supported claims accepted (`accepted_supported`) | 3 |
| Correct acceptance rate | 3 / 3 = 1.0 |
| False positives (supported claims not accepted, per corpus definition) | 0 |
| False positive rate | 0 / 3 = 0.0 |
| Precision (corpus definition, TP / (TP + FP)) | 29 / 29 = 1.0 |
| Status exact matches | 32 / 32 = 1.0 |

Status distribution (expected and actual are identical for all 32 cases):

| Outcome | Count |
|---|---|
| `VERIFIED` | 3 |
| `PARTIAL` | 7 |
| `UNVERIFIED` | 4 |
| `CONTRADICTED` | 15 |
| `STALE` | 2 |
| Rejected invalid submission (`SchemaValidationError`) | 1 |

## Trivial baselines (ground-truth derived; not engine results)

| Baseline | Caught unsupported | Accepted supported | Correct acceptance | Precision | Status accuracy |
|---|---|---|---|---|---|
| Always accept | 0 / 29 | 3 / 3 | 1.0 | null (0 / 0) | 3 / 32 = 0.09375 |
| Always reject | 29 / 29 | 0 / 3 | 0.0 | 29 / 32 = 0.90625 | 29 / 32 = 0.90625 |

A baseline that rejects every claim achieves a 1.0 catch rate and 0.90625
precision by trivially never accepting anything. That is why catch rate alone is
not a meaningful claim of quality and why the benchmark also reports supported
claims accepted, false positives, and exact status. The engineering question is
whether unsupported claims are stopped **while** supported claims are still
accepted and the specific status is accurate — on this corpus, the engine does
both for the 32 selected cases. The corpus has only 3 supported cases, so the
supported-claim denominator is very small.

## How the metrics are defined

The runner embeds these definitions in JSON under `metrics.definitions`, and
`benchmarks/README.md` documents the case format. Ground truth is the case's
`expected` field:

- **Unsupported claim** — any case expected to be non-`VERIFIED` (`PARTIAL`,
  `UNVERIFIED`, `STALE`, `CONTRADICTED`), plus the `invalid_submission` case
  expected to be rejected. Count: 29.
- **Supported claim** — a case expected to be `VERIFIED`. Count: 3.
- **Caught unsupported (TP)** — an unsupported case whose actual status is not
  `VERIFIED`, or an invalid submission rejected with `SchemaValidationError` or
  `ClaimInputError`. Count: 29.
- **Accepted unsupported** — unsupported case accepted or not rejected. Count: 0.
- **Catch rate / recall / true positive rate** — `caught_unsupported / unsupported_claims`.
- **False positive** — in this benchmark, a supported claim that was **not**
  accepted (the complement of correct acceptance). Count: 0.
- **False positive rate** — `false_positives / supported_claims`.
- **Precision** — `caught_unsupported / (caught_unsupported + false_positives)`.
  With only supported cases as false positives, this measures how often a
  rejection corresponds to a non-`VERIFIED` case; `accepted_unsupported` is
  reported separately as the safety diagnostic. This definition is a project
  choice and is documented in the runner output; do not compare it directly to
  other papers' precision definitions without checking.
- **Status exact match / accuracy** — actual matches expectation, including
  exact 5-state status (or rejection). For the trivial baselines, status accuracy
  is computed on the binary accept/reject decision as noted in the JSON.

## Scenario coverage

Every scenario is labeled `"synthetic": true` and
`"scenario_source": "reconstructed synthetic scenario; not a real incident transcript"`.
Categories:

- process execution: timeout, kill, non-zero exit, partial output
  (`case-01`–`04`);
- tests: unfinished run, failing tests misinterpreted, missing counts,
  incomplete report (`case-05`, `06`, `21`, `24`);
- git: staged not committed, commit not pushed, rejected push, commit not on
  branch, push without remote-tracking verification, valid in-sync push
  (`case-07`–`09`, `26`, `27`, `32`);
- deployment/HTTP: unconfirmed deploy, failed health check, probe timeout,
  404/500 treated as success (`case-10`–`13`);
- filesystem: hash mismatch, missing file, directory as file, valid hash match
  (`case-14`–`16`, `31`);
- freshness and scope: stale evidence, stale verification reused, wrong session
  (`case-17`, `18`, `28`);
- untrusted evidence: compacted summary, agent assertion (`case-19`, `20`);
- contradictions: same-timestamp conflict, recorded success vs. fresh validator
  (`case-22`, `23`);
- missing/inapplicable evidence: successful unrelated command used as proof
  (`case-25`);
- input validation: forged status (`case-29`);
- positive controls: valid tests (complete counts), valid hash, valid in-sync
  push (`case-30`–`32`).

The case table is in `benchmarks/README.md`.

## Corpus revisions during development

The benchmark was first run against the initial engine contract, with cases 8
and 26 expected `CONTRADICTED` for a missing local remote-tracking ref. On
review, that expectation was found to be epistemically wrong: absence of a local
tracking ref is missing evidence, not proof that a push did not happen (the
validator never contacts the remote). The engine was changed so a missing
tracking ref leaves `remote_tracking_matches_local` as `missing`:

- case 8 (local commit only, no push evidence, no tracking ref) is now expected
  `UNVERIFIED`;
- case 26 (push command exit 0, no tracking ref) is now expected `PARTIAL`.

The status counts and table above reflect the corrected contract. All other
cases matched from the first run. Separately, the engine was tightened to reject
skipped-only test runs as `VERIFIED` (now `PARTIAL`); no benchmark case exercised
that path, and a unit test now covers it. These changes were made before the
final recorded benchmark run, and the final run passes 32/32 expectations.

## Limitations and honest interpretation

- **Synthetic, author-designed, small** (32 cases, 29 unsupported / 3 supported).
  The author chose both the scenarios and the contract; passing is evidence of
  internal consistency, not field accuracy.
- **No real-world sampling.** Not a random sample of agent transcripts, not
  annotated by independent third parties, not blinded.
- **No adversarial red team in this corpus.** Adversarial properties are covered
  separately in `tests/adversarial/`; the benchmark corpus focuses on realistic
  failure archetypes.
- **No live Claude Code runtime.** Cases emulate collector payloads; hook
  behavior is tested against documented fixtures, not a live Claude Code session.
- **Not exhaustive.** Positive deployment-health and publication paths,
  `expires_at` expiry, path traversal, tamper detection, and malformed input
  families are tested in unit/adversarial suites, not separately scored here.
- **Contract-dependent.** Status exact-match is defined by this project's own
  contract (for example, precedence `CONTRADICTED` > `VERIFIED` > `PARTIAL` >
  `STALE` > `UNVERIFIED`, latest-observation-wins, and test counts requirements).
  A different defensible contract would change expected outcomes.
- **Per-status counts are more informative than one aggregate accuracy.** With a
  1.0 score on its own designed corpus, the aggregate is not evidence of
  generalization.

See `benchmarks/README.md`, `docs/EVIDENCE_CONTRACT.md`, and
`docs/LIMITATIONS.md` for details.
