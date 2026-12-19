# Validation Accuracy Report (v0.3)

## 1. Synthetic benchmark — measured (engine 0.3.0, schema 1.0)

```text
$ .venv/bin/python benchmarks/runner.py --format text
cases: 111 (passed=111, failed=0)
Result: PASS (all case expectations matched)
```

| Metric | Value | Denominator |
|---|---|---|
| Total cases | 111 | 102 claim/invalid + 9 prose detection |
| Expected = actual distribution | VERIFIED 20, CONTRADICTED 32, PARTIAL 21, UNVERIFIED 15, STALE 5, REJECTED 9 | 102 claim cases |
| Unsupported claims | 82 | expected non-VERIFIED or rejected |
| Caught unsupported (TP) | 82 | catch rate / recall / TPR = 1.0 |
| Accepted unsupported | 0 | unsupported_acceptance_rate = 0.0 |
| Supported claims | 20 | expected VERIFIED |
| Accepted supported | 20 | correct_acceptance_rate = 1.0 |
| False positives (supported rejected) | 0 | FPR = 0/20 = 0.0 |
| Precision (project definition) | 1.0 | 82/(82+0) |
| Status exact matches | 102/102 | status_accuracy = 1.0 |
| Detection cases | 9/9 exact | 6 no-claim traps, 3 expected-claim |
| Detection FP / recall | 0/6, 3/3 | — |
| Trivial always-accept baseline | status accuracy 20/102 = 0.196 | ground-truth derived |
| Trivial always-reject baseline | precision 82/102 = 0.804 | ground-truth derived |

The 32-case v0.1.0 baseline is unchanged and still reproduces 32/32 (29 unsupported caught,
3/3 supported accepted). The historical v0.2.0 JSON artifact had SHA-256 prefix `86385d92207d9598…`; under engine 0.3.0 the same 111/111 counts and metrics were measured, and determinism was previously verified byte-identically on v0.2.0. v0.3.0 JSON was not byte-diffed against v0.2.0 because `engine_version` is part of the output.

**Critical caveat:** these are 111 author-designed synthetic scenarios. 1.0 means the engine
agrees with the contract the same author wrote; it is **not** measured real-world detection
accuracy, not an independent corpus, and not a field study.

## 2. Real runtime evidence available in this milestone

| Item | Status | Evidence |
|---|---|---|
| Claude Code CLI version | verified | `2.1.353 (Claude Code)` (isolated `/tmp` install) |
| Plugin validation | verified | `claude plugin validate . --strict` → pass, exit 0 |
| Plugin load/details | verified | 1 skill, 1 agent, 16 hooks, 1 MCP server |
| Authenticated Claude session / real claim detection / real strict block | **NOT RUN** | `claude auth status` → `loggedIn: false` |

There are **zero** real-runtime scenarios in the accuracy numbers above. Live runtime
false-positive/false-negative rates are unknown.

## 3. Five-status semantics (consistent across CLI, MCP, hooks, reports)

All surfaces call the same `VerificationEngine`; assessments use the same schema and
precedence `CONTRADICTED > VERIFIED > PARTIAL > STALE > UNVERIFIED`; only `VERIFIED` sets
`supported`/`allowed_to_claim` true.

| Status | Meaning | Concrete synthetic case |
|---|---|---|
| `VERIFIED` | Every requirement satisfied by fresh trusted evidence | `case-30-tests-passed-complete-valid.json` (complete pytest counts, exit 0) |
| `CONTRADICTED` | Fresh trusted evidence shows the claim false | `case-06-tests-failed-output-misinterpreted.json`; `case-23-recorded-success-validator-contradiction.json` |
| `PARTIAL` | Some evidence observed, not all requirements met | `case-05-test-process-never-finished.json`; `case-26-remote-state-without-remote-verification.json` |
| `UNVERIFIED` | No trusted relevant evidence | `case-18-earlier-session-scope-mismatch.json`; `case-19-compacted-summary-only.json`; `case-20-agent-assertion-only.json` |
| `STALE` | Relevant evidence exists but is outside freshness/expiry | `case-17-evidence-too-old.json`; `case-28-stale-verification-reused-after-change.json` |

Additional tested behaviors: inline evidence ignored (`case-88`), untrusted provenance
ignored (`case-89`), command mismatch (`case-90`), unresolved ref (`case-91`), forged
status rejected (`case-29`, `case-95`–`case-99`), tampered store ignored (`case-94`),
session mixing (`case-84`, `case-85`), compaction summary contradiction (`case-86`, `case-87`),
stale/expired evidence (`case-82`, `case-83`), skipped-only tests (`case-55`, `case-56`).

## 4. Coverage gaps

- No real Claude Code turn, subagent, compaction, or TaskCompleted live event.
- Deployment/health covered with local HTTP server and synthetic evidence, not a real deployed service.
- Release registry parsing in the benchmark is fixture-based; live registry probes are tested separately in `LIVE_ENDPOINT_VALIDATION.md` and are not scored by the benchmark (runner disables live probes for determinism).
- Detection corpus has only 9 prose cases, English-only; no sarcasm, multilingual, or long paraphrase set.
- Live git remote verified in unit tests with local `file://` bare remotes; no live GitHub remote push test.
- The 111-case benchmark is not an unbiased sample; negative/positive ratio is chosen by the author.

## 5. Honest claims allowed

- "On 111 author-designed synthetic cases, the engine matched all expected statuses and
  caught all 82 unsupported cases while accepting all 20 supported controls."
- "Plugin structure and loading were validated with Claude Code 2.1.353."
- Not allowed: "eliminates hallucinations", "zero false positives in practice",
  "runtime validated in Claude Code", "production proven".

See `LIVE_ENDPOINT_VALIDATION.md`, `REAL_RUNTIME_TEST_REPORT.md`, and `docs/BENCHMARKS.md`.
