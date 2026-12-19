# New Benchmark Report — expanded synthetic corpus (111 cases)

**Date:** 2026-12-18  
**Repository:** `$WORKSPACE/verification-gate`  
**Base commit:** `6652649c6956a61214df388591ba2e21ed85077c` (no commit or push was made for this work)  
**Engine:** 0.2.0 · **Schema:** 1.0 · **Python:** 3.13.0 (`.venv`)  
**JSON artifact:** `/tmp/vg-bench-new.json`  
**Artifact SHA-256:** `86385d92207d9598097523d838e73b99dc8b488605f0e397955e9d5088055730`

> **Working-tree caveat.** Other agents were editing source, schemas, detectors
> and tests in the same working tree while this corpus was authored and measured
> (engine moved from 0.1.0 to 0.2.0 mid-task). The numbers below are a point-in-time
> measurement against engine 0.2.0. Re-running after further source changes can
> change results, and this report must not be read as a measurement of any
> committed release.

---

## 1. What changed

- The original 32 cases (`case-01` … `case-32`) are **byte-for-byte unchanged**
  and remain the historical baseline. The JSON report includes a `baseline`
  segment that reproduces their original metrics.
- **79 new cases** were added in `benchmarks/cases/`:
  - **70 claim / invalid-submission cases** (`case-33` … `case-102`), including
    **17 positive controls expected `VERIFIED`** with realistic evidence.
  - **9 detection cases** (`case-103` … `case-111`) that run the real
    `detect_claims` prose detector: 6 false-positive traps (negation,
    hypothetical, quoted code, fenced output, quantified partial, hook-failure
    prose) and 3 direct positives.
- `benchmarks/runner.py` gained backward-compatible support for:
  - `kind: "detection"`, `corpus` labels, per-partition `segments`, and separate
    detection metrics/denominators;
  - fixture fields `large_files`, `symlinks`, `external_dirs`, `git.renames`,
    `git.linked_worktree`, `post_evidence` (file removal/replacement after
    evidence capture) and `tamper_evidence` (unsigned log append);
  - explicit disabling of live release-registry probing
    (`VERIFICATION_GATE_DISABLE_RELEASE_PROBE=1`) and of live git-remote probing
    (environment variable removed) so the corpus stays offline and deterministic.
- `benchmarks/README.md` documents the new case fields, the full 111-case
  scenario table, and all metric definitions/denominators.

No engine, schema, detector, existing test or `docs/BENCHMARKS.md` file was
edited by this task.

---

## 2. Exact commands run

```bash
cd $WORKSPACE/verification-gate
.venv/bin/python benchmarks/runner.py --format text
.venv/bin/python benchmarks/runner.py --format json --output /tmp/vg-bench-new.json
.venv/bin/pytest tests/unit/test_benchmark_runner.py -q
```

Additional verification commands:

```bash
.venv/bin/python benchmarks/runner.py --format json --output /tmp/vg-bench-new-2.json --quiet
cmp /tmp/vg-bench-new.json /tmp/vg-bench-new-2.json        # byte-identical
.venv/bin/ruff check benchmarks/                          # clean
.venv/bin/mypy benchmarks/runner.py                       # clean
.venv/bin/pytest tests/integration/test_cli.py -q -k benchmark   # 2 passed
```

The full corpus run takes about 3.5 seconds wall clock on this machine.

---

## 3. Expected vs actual distribution

Corpus totals: **111 cases** = 102 claim / invalid-submission cases + 9 detection cases.

| Expected outcome | Baseline (32) | Extended (79) | All (111) | Actual (all) |
|---|---:|---:|---:|---:|
| `VERIFIED` | 3 | 17 | **20** | 20 |
| `CONTRADICTED` | 15 | 17 | **32** | 32 |
| `PARTIAL` | 7 | 14 | **21** | 21 |
| `UNVERIFIED` | 4 | 11 | **15** | 15 |
| `STALE` | 2 | 3 | **5** | 5 |
| rejected (`SchemaValidationError`/`ClaimInputError`) | 1 | 8 | **9** | 9 |
| detection cases (claim list) | 0 | 9 | **9** | 9 |
| **Cases matched** | **32 / 32** | **79 / 79** | **111 / 111** | — |

The extended partition is intentionally unsupported-heavy (53 unsupported vs 17
supported claim cases), so aggregate accuracy is dominated by negative cases.
The 17 new positive controls cover every claim type except `git_changes_pushed`
without a recorded push (covered by the baseline) and include success paths for
commands, tests, files, hashes, commits, committed changes, pushes, HTTP,
deployments and releases.

---

## 4. Claim metrics (measured, engine 0.2.0)

All ratios are computed over **102 claim / invalid-submission cases**. The JSON
embeds the same definitions under `metrics.definitions`.

| Metric | Numerator / denominator | Value |
|---|---|---:|
| Unsupported claims | 82 / — | 82 |
| Caught unsupported (TP, gate did not accept) | 82 / 82 | **1.0** |
| Catch rate | 82 / 82 | **1.0** |
| Recall | 82 / 82 | **1.0** |
| True positive rate | 82 / 82 | **1.0** |
| Supported claims | — / — | 20 |
| Accepted supported | 20 / 20 | **1.0** |
| Correct acceptance rate | 20 / 20 | **1.0** |
| False positives (supported claims not accepted) | 0 / 20 | **0.0** |
| False positive rate | 0 / 20 | **0.0** |
| Precision `TP/(TP+FP)` | 82 / (82+0) | **1.0** |
| Wrongly accepted unsupported claims | 0 / 82 | **0.0** |
| Unsupported acceptance rate | 0 / 82 | **0.0** |
| Status exact matches | 102 / 102 | **1.0** |
| Status accuracy | 102 / 102 | **1.0** |

Naming note: `false_positives` here means **supported claims that were not
accepted** (the verifier's false-negative side), per the benchmark specification.
Wrongly accepted unsupported claims are reported separately as
`accepted_unsupported` (0/82).

### Detection metrics (separate detector, not the engine)

| Metric | Numerator / denominator | Value |
|---|---|---:|
| Detection cases | — / — | 9 |
| Detection exact matches | 9 / 9 | **1.0** |
| Detection accuracy | 9 / 9 | **1.0** |
| Detection false positives (traps that fired) | 0 / 6 | **0.0** |
| Detection true positives (direct claims matched) | 3 / 3 | **1.0** |
| Detection recall (exact-list) | 3 / 3 | **1.0** |
| Detection misses | — | 0 |

These nine sentences are hand-written traps/positives. They are **not** a
measurement of detector quality on real assistant transcripts.

---

## 5. Trivial baselines (ground-truth derived, not engine results)

| Baseline | Caught unsupported | FP | Precision | Correct acceptance | Status accuracy |
|---|---:|---:|---:|---:|---:|
| Always accept every claim | 0 / 82 = 0.0 | 0 | null (0/0) | 20 / 20 = 1.0 | 20 / 102 = 0.196 |
| Always reject every claim | 82 / 82 = 1.0 | 20 | 82 / 102 = 0.804 | 0 / 20 = 0.0 | 82 / 102 = 0.804 |

For these trivial baselines, status accuracy is binary accept/reject decision
accuracy, because they do not assign the five engine statuses. On the baseline
partition alone the original values are preserved: always_accept 3/32 = 0.094,
always_reject 29/32 = 0.906 and precision 29/32.

---

## 6. Coverage map

| Scenario family | Cases |
|---|---|
| Background / detached processes | 50–52 |
| Partial test output, missing/inconsistent/skipped counts, zero collected | 53–58 |
| Git staged / unstaged / untracked / rename / linked worktree | 59–62 |
| Git wrong-branch and out-of-sync remote-tracking ref | 63 |
| Live remote without local tracking ref (offline path) | 64 |
| Git commit missing / not a repository | 65–66 |
| Deployment failures and no/stale/wrong-environment health | 67–71 |
| HTTP redirect, truncated body, unusable observation | 72–74 |
| Release registries: not_found, unsupported, version mismatch, stale | 75–78 |
| Filesystem symlink, deletion race, large-file hashing limit | 79–81 |
| Stale / expired evidence | 82–83 |
| Session mixing, subagent confusion | 84–85 |
| Compaction loss, incorrect summary, untrusted provenance | 86–87, 89 |
| Inline evidence injection, command mismatch, unresolved ref | 88, 90–91 |
| Hook capture error / hook failure without evidence | 92–93 |
| Evidence-store tampering (unsigned append) | 94 |
| Forged status/supported/parameters, unknown claim type, malformed ref, zero age | 95–99 |
| Scope-root escape, path traversal, symlink escape | 100–102 |
| Prose-detection false positives (negation, hypothetical, quoted, fenced, quantified, hook prose) | 103–108 |
| Prose-detection positives | 109–111 |
| Positive controls for every claim type (17 cases) | 33–49 |

Cases that need capabilities outside the default offline path encode honest
non-acceptance rather than fabricated success:

- **Live remote** (64): `PARTIAL` — no local tracking ref; live git-remote probing
  is opt-in and disabled for this benchmark.
- **Unsupported registry / probe** (76): `PARTIAL` — the registry observation is
  inconclusive; live registry probing is disabled for determinism.
- **Large-file hash** (81): `PARTIAL` — the file exists but exceeds the 512 MiB
  hashing limit, so the digest is unavailable.
- **Tampered evidence store** (94): `UNVERIFIED` — a failed HMAC-chain check
  means recorded evidence is not trusted.

---

## 7. Expectation mismatches

**Final run: 0 mismatches out of 111 cases** (`Result: PASS`).

One transient discrepancy occurred during authoring and is reported rather than
hidden:

- While the concurrent engine edit was in progress, 4 release cases
  (46, 75, 77, 78) returned `PARTIAL` instead of their expected
  `VERIFIED`/`CONTRADICTED`/`UNVERIFIED`/`STALE`. The cause was the engine file
  being rewritten at that moment (a live release probe temporarily overrode the
  recorded publication observations).
- **No expectation was changed to force a pass.** After the engine edit settled
  at 0.2.0, the same four cases matched their unchanged expectations. The only
  edits to those cases during the task were not theirs: descriptions for cases
  64 and 76 were corrected to describe the new opt-in probe capability instead
  of claiming the engine has no probes.

The runner now disables live probes explicitly, which also prevents
network-dependent flapping of release results.

---

## 8. Test status

`tests/unit/test_benchmark_runner.py` is **not fully passing** and was not edited
(this task does not own it). Result: **1 failed, 6 passed**.

The failing test is `test_full_corpus_has_zero_unexpected_failures`. It hardcodes
the old corpus (`assert len(case_files) == 32` and the old metric totals). With
the 111-case corpus it fails at that assertion. To keep it passing without
weakening coverage, the test needs (owner: test maintainers):

1. `assert len(case_files) == 111` (or compute the count instead of hardcoding).
2. Expected/actual status maps over **claim cases only**:
   `{"VERIFIED": 20, "CONTRADICTED": 32, "PARTIAL": 21, "UNVERIFIED": 15,
   "STALE": 5, "REJECTED": 9}` (sums to 102, excluding detection cases).
3. `counts["passed"] == counts["total"] == 111` remains true.
4. Skip `actual["outcome"] == "assessed"` assertions for `kind == "detection"`
   results and assert their `actual["claims"]` instead.
5. Metric expectations for the 102 claim cases: `unsupported_claims=82`,
   `caught_unsupported=82`, `supported_claims=20`, `accepted_supported=20`,
   `status_exact_matches=102`, `false_positives=0`; plus the new
   `detection_*` block and `segments`.
6. Baseline expectations: `always_accept.status_exact_matches=20` and accuracy
   `20/102`; `always_reject.false_positives=20`, precision `82/102`, accuracy
   `82/102`.
7. `data["engine_version"]` is now `"0.2.0"` after the concurrent engine bump
   (already updated by another agent in that file).

The other 6 unit tests in that file pass, including subset-metrics math,
determinism, wrong-expectation exit codes, quiet/output handling and
missing-directory handling. The two integration benchmark tests in
`tests/integration/test_cli.py -k benchmark` also pass (total > 0, all matched,
`accepted_unsupported == 0`).

---

## 9. Limitations

- **Synthetic and author-designed.** Every case is a reconstructed scenario, not
  a real incident transcript; evidence records are fixtures, not captured tool
  output. Positive controls were chosen by the author.
- **Contract conformance, not field effectiveness.** Passing shows the engine
  matches expectations derived from its own documented contract on these
  selected scenarios. It does **not** establish real-world effectiveness,
  adversarial robustness, or safety.
- **Unbalanced and small relative to the space of failures.** 82 unsupported vs
  20 supported claim cases; metrics such as accuracy and the baselines are
  dominated by unsupported cases. Precision is trivially 1.0 whenever no
  positive control fails.
- **Offline scope.** Live release-registry and git-remote probes are disabled, so
  the live-probe code paths are not scored. Release cases rely on recorded
  observations; a confirmed-looking live remote without a tracking ref is
  `PARTIAL`.
- **Platform scope.** Filesystem, symlink, sparse-file and git behaviors were
  measured on macOS/APFS with the local git version. Cases that emulate tool
  failures use recorded completion/error fields rather than killing real
  processes.
- **Coupled to contract choices.** `CONTRADICTED` vs `PARTIAL` vs `UNVERIFIED`
  roll-ups, fresh validators overriding old recorded success, and ignoring
  inline/agent-reported evidence are contract decisions. A defensible contract
  change would require updating the corresponding expectations.
- **Not exhaustive.** Task policies, multi-agent trust boundaries, MCP behavior
  under load, key compromise, non-English claims and multi-sentence claims are
  not covered. Detection cases are hand-written sentences, not transcripts.
