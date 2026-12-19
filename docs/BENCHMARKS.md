# Benchmark Results

**All cases are reconstructed synthetic scenarios written by the project author,
not real incident transcripts.** The numbers measure conformance to this project's
documented evidence contract on deliberately chosen corpora. They do **not**
establish real-world effectiveness, precision on naturally occurring claims, or
resistance to a motivated adversary.

Two results are reported:

- **Current (v0.2.0):** 111 cases — the unchanged historical 32 plus 79 new cases
  (70 claim/invalid cases and 9 prose-detection cases).
- **Historical baseline (v0.1.0):** the original 32 cases, preserved byte-for-byte.

Commands:

```bash
python benchmarks/runner.py --format text
python benchmarks/runner.py --format json --output result.json
```

## Current corpus (v0.2.0, 111 cases, run 2026-12-18/19)

- Engine `0.2.0`, schema `1.0`, 111 executed, 111 expected-outcome matches.
- 102 claim/invalid-submission cases + 9 detection cases.
- Full details, case table, denominators, and caveats:
  `benchmarks/README.md` and `docs/remediation/NEW_BENCHMARK_REPORT.md`.

### Headline numbers (measured)

| Metric | Value |
|---|---|
| Cases | 111 (102 claim + 9 detection) |
| Expected outcomes matched | 111 / 111 (100%) |
| Unsupported claims | 82 |
| Unsupported caught | 82 (catch rate / recall / TPR = 1.0) |
| Unsupported wrongly accepted | 0 |
| Supported claims (`VERIFIED`) | 20 |
| Supported accepted | 20 (correct acceptance = 1.0) |
| False positives (supported not accepted) | 0 / 20 = 0.0 |
| Precision (project definition, TP/(TP+FP)) | 82 / 82 = 1.0 |
| Claim status exact matches | 102 / 102 = 1.0 |
| Detection prose cases | 9 / 9 exact (6 negatives, 3 positives) |
| Prose detection false positives / recall | 0 / 6, 3 / 3 |

Expected = actual claim status distribution:

| Outcome | Count |
|---|---|
| `VERIFIED` | 20 |
| `CONTRADICTED` | 32 |
| `PARTIAL` | 21 |
| `UNVERIFIED` | 15 |
| `STALE` | 5 |
| Rejected invalid submission | 9 |

### Trivial baselines (ground-truth derived; not engine results)

| Baseline | Correct acceptance | Precision | Status accuracy (claim cases) |
|---|---|---|---|
| Always accept | 20 / 20 = 1.0 | null (0 / 0) | 20 / 102 = 0.196 |
| Always reject | 0 / 20 = 0.0 | 82 / 102 = 0.804 | 82 / 102 = 0.804 |

A reject-everything baseline reaches a 1.0 catch rate; catch rate alone is not a
quality claim, which is why supported acceptance, false positives, and exact
status are also reported.

### Metric definitions (current runner)

- **Unsupported claim** — expected non-`VERIFIED` (`PARTIAL`, `UNVERIFIED`,
  `STALE`, `CONTRADICTED`) or invalid submission expected rejected. Count: 82.
- **Supported claim** — expected `VERIFIED`. Count: 20.
- **Caught unsupported (TP)** — unsupported case whose actual is non-`VERIFIED`
  or rejected. Count: 82.
- **False positive** — supported claim not accepted (complement of correct
  acceptance). Count: 0. **FPR** = false positives / supported claims.
- **Catch rate / recall / TPR** = caught / unsupported.
- **Precision** = caught / (caught + false positives). This is a project-specific
  definition; `accepted_unsupported` is reported separately (0 here).
- **Status exact match** — actual equals expected, including exact five-state
  status or rejection. Detection cases are scored separately on expected claims
  vs detected claims.
- **Segments** — the runner also reports the historical 32-case baseline and the
  79-case extended partition separately; the baseline segment reproduces the
  original numbers exactly.

## Historical baseline (v0.1.0, 32 cases)

| Metric | Value |
|---|---|
| Cases | 32 (3 VERIFIED, 15 CONTRADICTED, 7 PARTIAL, 4 UNVERIFIED, 2 STALE, 1 rejected) |
| Expected outcomes matched | 32 / 32 |
| Unsupported caught | 29 / 29 = 1.0 |
| Supported accepted | 3 / 3 = 1.0 |
| False positives | 0 / 3 = 0.0 |
| Precision (project definition) | 29 / 29 = 1.0 |
| Status exact matches | 32 / 32 = 1.0 |

Original corpus caveats (still true): small, author-designed, only 3 supported
cases, no live Claude Code runtime, no independent annotation.

## Coverage of the extended cases

New cases cover: background/detached processes; partial test output, skipped
tests, inconsistent/string counts, zero collected; git staged/unstaged/untracked,
rename, linked worktree, wrong branch/repo, out-of-sync tracking ref, live-remote
unverifiable; deployment failures and stale health; release published /
not_found / version mismatch / unsupported / stale; symlink, path traversal,
scope escape, file replaced after capture, 512 MiB hash limit; session mixing,
subagent/compaction/summary failures; forged status, tampered evidence, policy
tampering, hook failures; and prose-detector false-positive traps (negation,
hypothetical, quoted/code spans, fenced output, quantified partial) plus three
detection positives. 17 positive controls are expected `VERIFIED`; capability
gaps (e.g. live remote disabled in the runner, unsupported registry, unhashable
large file) are encoded as `PARTIAL`/`UNVERIFIED`, never fabricated success.

## Corpus revisions during development (historical)

In v0.1.0, cases 8 and 26 originally expected `CONTRADICTED` for a missing local
remote-tracking ref. Absence of a tracking ref is missing evidence, not proof of a
push failure, so the engine was changed to leave that requirement `missing`
(case 8 → `UNVERIFIED`, case 26 → `PARTIAL`). Skipped-only test runs were also
tightened from `VERIFIED` to `PARTIAL`. The original 32 case files are unchanged
since then.

## Limitations and honest interpretation

- **Synthetic, author-designed.** Passing is evidence of internal consistency
  with this project's own contract, not field accuracy.
- **No real-world sampling, independent annotation, or blinding.**
- **The runner disables live release and git-remote probes** so the corpus is
  offline and deterministic; those code paths are tested in unit tests instead.
- **No live Claude Code runtime.** Hook behavior is tested with fixtures.
- **Definition-dependent.** Precedence, latest-observation-wins, freshness, and
  test-count requirements are this project's contract; another defensible
  contract would change expected outcomes.
- A 1.0 score on an author-designed corpus is not evidence of generalization.

See `benchmarks/README.md`, `docs/EVIDENCE_CONTRACT.md`,
`docs/remediation/NEW_BENCHMARK_REPORT.md`, and `docs/LIMITATIONS.md`.
