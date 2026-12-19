# Baseline Report — verification-gate v0.1.0

**Date:** 2026-12-18  
**Repository:** https://github.com/MHK-ctrl/verification-gate  
**Local path:** `$WORKSPACE/verification-gate`  
**Current commit:** `6652649c6956a61214df388591ba2e21ed85077c` (main, up to date with origin)  
**Package version:** 0.1.0  
**Python:** 3.13.0 (venv), supports 3.11–3.13  
**Claude Code CLI:** Not installed in development environment

---

## 1. Repository State

| Aspect | Status |
|---|---|
| Git repository | Initialized, clean working tree |
| Remote | `origin` → `https://github.com/MHK-ctrl/verification-gate` |
| Default branch | `main` |
| Public accessibility | Verified via `gh repo view` |
| Last published commit | `6652649` matches local HEAD |
| CI workflow | `.github/workflows/ci.yml` present (SHA-pinned actions) |

---

## 2. Test Suite Baseline

| Suite | Tests | Passed | Failed |
|---|---|---|---|
| `tests/unit/test_schema.py` | 11 | 11 | 0 |
| `tests/unit/test_store.py` | 18 | 18 | 0 |
| `tests/unit/test_engine.py` | 52 | 52 | 0 |
| `tests/unit/test_benchmark_runner.py` | 7 | 7 | 0 |
| `tests/unit/test_detectors.py` | 8 | 8 | 0 |
| `tests/integration/test_cli.py` | 14 | 14 | 0 |
| `tests/integration/test_mcp.py` | 8 | 8 | 0 |
| `tests/integration/test_claude_code_hooks.py` | 12 | 12 | 0 |
| `tests/adversarial/test_forged_status.py` | 3 | 3 | 0 |
| `tests/adversarial/test_freshness_contradiction.py` | 4 | 4 | 0 |
| `tests/adversarial/test_git_validators.py` | 5 | 5 | 0 |
| `tests/adversarial/test_path_security.py` | 4 | 4 | 0 |
| `tests/adversarial/test_schema_adversarial.py` | 12 | 12 | 0 |
| `tests/adversarial/test_secret_redaction.py` | 3 | 3 | 0 |
| `tests/adversarial/test_store_tamper.py` | 3 | 3 | 0 |
| **Total** | **164** | **164** | **0** |

Lint: `ruff check .` — **clean**  
Type-check: `mypy` — **clean** (19 source files)

---

## 3. Benchmark Baseline (v0.1.0, 32 cases)

| Metric | Value |
|---|---|
| Cases | 32 (3 VERIFIED, 7 PARTIAL, 4 UNVERIFIED, 15 CONTRADICTED, 2 STALE, 1 rejected) |
| Expected outcomes matched | 32 / 32 (100%) |
| Unsupported claims caught | 29 / 29 = 1.0 (catch rate) |
| Supported claims accepted | 3 / 3 = 1.0 |
| False positives | 0 / 3 = 0.0 |
| Precision (TP / (TP+FP)) | 29 / 29 = 1.0 |
| Status exact matches | 32 / 32 = 1.0 |

**Limitations:** Synthetic, author-designed corpus; not real incidents; only 3 positive controls; no live Claude Code runtime testing.

---

## 4. Limitations Register (from `docs/LIMITATIONS.md`)

| # | Limitation | Category | Severity | Current Implementation | Proposed Remediation | Acceptance Criteria |
|---|---|---|---|---|---|---|
| L1 | Only 10 claim types | Scope | Medium | Hardcoded in `models.CLAIM_TYPES`, `schema.PARAMETER_SCHEMAS`, `engine._eval_*` | Add extensible claim-type registry; implement `lint_passed`, `typecheck_passed` | New claim types loadable without engine modification |
| L2 | Exit status ≠ correctness | Scope | Irreducible | Documented; engine only validates exit code 0 | Cannot eliminate; improve documentation | Clear docs, user understands distinction |
| L3 | Test counts depend on collector parsers | Scope | Medium | `parsing.py` extracts counts from pytest/jest output | Add more framework parsers; make parser extensible | Parser registry; configurable patterns |
| L4 | Parameters taken at face value | Scope | Irreducible | Engine validates submitted params only | Introduce task-scoped requirements (Phase 4) | Policy mechanism links user intent to claims |
| L5 | Evidence must be referenced | Architecture | Medium | Only referenced evidence + fresh validators considered | Auto-discover session evidence in more paths | Session-scoped evidence auto-inclusion |
| L6 | Freshness is time-based, not event-based | Architecture | Medium | `max_evidence_age_seconds` + `expires_at` | Add event-based invalidation hooks | File/git validators already re-observe; extend |
| L7 | `validated_until` informational | Architecture | Low | Computed but not enforced | Document clearly; consider expiry enforcement | Clear docs; optional strict expiry mode |
| L8 | PostToolUse cannot block | Claude Code | Irreducible | Used as observation point only | Use Stop/SubagentStop for enforcement; add PostToolBatch | Enforcement at correct lifecycle points |
| L9 | Stop/SubagentStop enforcement capped | Claude Code | Medium | 8-continuation cap (Claude); local cap 3 | Document escape mechanism; visible degraded state | Explicit escape; enforcement health reporting |
| L10 | Already-displayed text cannot be retracted | Claude Code | Irreducible | `MessageDisplay` display-only | Structured workflows + early detection | Skills + MCP + early lifecycle checks |
| L11 | Narrow claim detection heuristic | Detection | High | `detectors/claims.py` — limited phrase patterns | Layered detection (Phase 3): structured claims + improved detector + optional LLM | Precision/recall measured on adversarial corpus |
| L12 | Hook input parsing depends on documented shapes | Integration | Medium | Adapter parses specific Bash output formats | Robust parsing with fallbacks; version detection | Handles payload variations gracefully |
| L13 | Fail-open on infrastructure errors | Integration | Medium | Stderr diagnostic, exit 0, no block | Enforcement health state; visible degradation | `ACTIVE`/`DEGRADED`/`DISABLED`/`MISCONFIGURED` states |
| L14 | Hooks can be disabled/bypassed | Integration | Irreducible | User controls `.claude/settings.json` | Diagnostics + visible enforcement health | Clear status when hooks inactive |
| L15 | User interrupts bypass Stop | Claude Code | Irreducible | Stop doesn't fire on interrupt | Record interruption as incomplete/failed | Interrupt/StopFailure handlers mark evidence |
| L16 | No live Claude Code runtime test | Testing | Critical | Tested against fixtures only | Phase 10: real integration testing | Documented blocker or successful live test |
| L17 | No session-boundary provenance | Security | Medium | Trusted because gate-owned process wrote it | Cryptographic session binding; external trust anchors | Session IDs in evidence; optional external signing |
| L18 | MCP exposes no evidence collection | MCP | High | Only `claim_evidence`, `get_claim`, `list_evidence` | Add `verify_filesystem`, `verify_git`, `probe_http`, task tools (Phase 7) | Complete MCP verification workflow |
| L19 | HTTP probe: single GET, no auth, SSRF risk | HTTP | High | CLI-only; 4 MiB cap; no redirects; rejects `@` | Configurable methods, auth via env, network policy (Phase 6C) | Safe defaults; explicit opt-in for localhost |
| L20 | git_changes_pushed: local tracking ref only | Git | Critical | Compares `refs/heads` vs `refs/remotes` locally | Optional live `git ls-remote` verification (Phase 6B) | Remote state independently verified |
| L21 | release_published: no built-in registry probe | Release | Critical | Requires trusted collector to record `publication` | Implement GitHub Releases, PyPI, npm probes (Phase 6E) | Verified registry checks for major providers |
| L22 | Filesystem hashing skips >512 MiB | Filesystem | Medium | Cap at 512 MiB; reports PARTIAL | Streaming hash for large files (Phase 6A) | Configurable limit; no silent truncation |
| L23 | POSIX only (fcntl.flock) | Platform | High | `fcntl.flock` for locking | Cross-platform locking abstraction (Phase 8) | Windows/Linux/macOS support with CI |
| L24 | Evidence logs grow unbounded | Storage | Medium | JSONL append-only, no pruning | Segmented logs with checkpoints; retention (Phase 8.4) | Configurable retention; safe archive export |
| L25 | Secret redaction best-effort | Security | Medium | Regex patterns on command text | Improved redaction; env var references; don't store raw output (Phase 8.5) | Comprehensive test coverage; documented limits |
| L26 | Same-user attacker can rewrite store/key | Security | Irreducible | Local HMAC + hash chain | External trust anchors; key rotation; secure key storage (Phase 8.3) | Optional external signing; key rotation |
| L27 | TOCTOU races remain | Security | Medium | File/git re-observed at eval time | Revalidate near completion; document race | Clear docs; fresh validators at enforcement points |
| L28 | No formal security audit / field study | Security | Low | Automated tests only | Phase 12: comprehensive security review | Adversarial test coverage; threat model updated |
| L29 | Benchmark is synthetic, small | Benchmark | High | 32 author-designed cases | Phase 11: expand to 75+ cases with more positive controls | Measured metrics on expanded corpus |
| L30 | Python 3.11–3.13 only | Platform | Low | CI matrix 3.11/3.12/3.13 | Extend if dependencies allow | Tested on supported versions |

---

## 5. Key Documentation Status

| Document | Status | Notes |
|---|---|---|
| `README.md` | Complete | Polished, includes demo, architecture, benchmark |
| `docs/ARCHITECTURE.md` | Complete | Component map, trust boundaries, evaluation pipeline |
| `docs/EVIDENCE_CONTRACT.md` | Complete | Authoritative contract: states, provenance, claim types |
| `docs/THREAT_MODEL.md` | Complete | Threat-by-threat analysis, attack surface |
| `docs/LIMITATIONS.md` | Complete | 30+ limitations documented (see table above) |
| `docs/INTEGRATIONS.md` | Complete | Python API, CLI, Claude Code hooks, MCP, HTTP probe |
| `docs/BENCHMARKS.md` | Complete | Methodology, metrics, results, limitations |
| `docs/RESEARCH.md` | Complete | Claude hooks, MCP spec, packaging, CI research |
| `docs/EXECUTION_REPORT.md` | Complete | v0.1.0 delivery report |
| `CONTRIBUTING.md` | Complete | Ground rules, adding claim types, test style |
| `SECURITY.md` | Complete | Reporting, scope, design notes |
| `CHANGELOG.md` | Complete | v0.1.0 entry |

---

## 6. Claude Code Integration Baseline

### Current Adapter (`src/verification_gate/integrations/claude_code/adapter.py`)

| Event | Implemented | Behavior |
|---|---|---|
| `PostToolUse` (Bash) | ✅ | Records `process`/`test_run` evidence; returns `additionalContext` with evidence ID |
| `PostToolUseFailure` (Bash) | ✅ | Records completion/exit status; parses test counts from error text |
| `Stop` | ✅ | Scans `last_assistant_message`; evaluates claims; advisory/strict/disabled modes |
| `SubagentStop` | ✅ | Same as Stop; per-(session,agent) block counter |
| `PostToolBatch` | ❌ | Not implemented |
| `SessionStart` | ❌ | Not implemented |
| `UserPromptSubmit` | ❌ | Not implemented |
| `TaskCompleted` | ❌ | Not implemented |
| `TeammateIdle` | ❌ | Not implemented |
| `PreCompact` / `PostCompact` | ❌ | Not implemented |
| `Interrupt` / `StopFailure` / `SessionEnd` | ❌ | Not implemented |
| `CwdChanged` / `DirectoryAdded` / `Worktree` | ❌ | Not implemented |

### Modes
- `advisory` (default): warnings via `systemMessage`, never blocks
- `strict`: blocks unsupported claims at Stop/SubagentStop (cap: 3)
- `disabled`: no-op

### Plugin
- No native plugin — only manual `.claude/settings.json` copy

### Skills
- No verification skill

### Live Testing
- **Not tested** — no `claude` CLI in environment

---

## 7. MCP Server Baseline

| Tool | Implemented | Notes |
|---|---|---|
| `claim_evidence` | ✅ | Full engine integration |
| `get_claim` | ✅ | Reads persisted assessment |
| `list_evidence` | ✅ | Safe summaries (no raw output) |
| `verify_filesystem` | ❌ | — |
| `verify_git` | ❌ | — |
| `probe_http` | ❌ | CLI-only |
| Task tools | ❌ | — |

Transport: stdio only  
No shell/fs/network tools exposed

---

## 8. Storage & Evidence Baseline

| Component | Implementation |
|---|---|
| Evidence store | HMAC-SHA256 signed, hash-chained JSONL per project |
| Locking | `fcntl.flock` (POSIX only) |
| Key | 32 random bytes at `<state_dir>/signing.key` (0600) |
| Project namespace | SHA-256(realpath)[:16] |
| Redaction | Regex patterns on command text |
| Max details keys | 40 |
| Max evidence refs | 50 |
| Payload cap (CLI/MCP) | 256 KiB |
| Payload cap (hooks) | 2 MiB |

---

## 9. Validators Baseline

| Validator | Capabilities | Limitations |
|---|---|---|
| Filesystem | `lstat`, `O_NOFOLLOW`, SHA-256 streaming (1 MiB chunks), 512 MiB cap, path containment | No Windows; >512 MiB = PARTIAL; no file identity check |
| Git | `rev-parse`, `status --porcelain=v1 -z`, `merge-base --is-ancestor`, 5s timeout, sanitized env, no network | Local tracking ref only for push; no `ls-remote`; worktree handling basic |

---

## 10. Acceptance Criteria for Upgrade

The upgrade will be considered successful when:

1. **All existing tests pass** (164 baseline + new tests)
2. **Benchmark expanded** to 75+ cases with more positive controls
3. **Claude Code plugin** installable and documented
4. **Hook coverage** includes PostToolBatch, SessionStart, UserPromptSubmit, TaskCompleted, TeammateIdle, PreCompact/PostCompact, Interrupt/StopFailure/SessionEnd, CwdChanged/DirectoryAdded/Worktree
5. **Task-scoped verification** with policy mechanism (`verification-gate.toml`)
6. **Layered claim detection** with measured precision/recall
7. **Git remote verification** via `git ls-remote` (optional, configurable)
8. **Release registry probes** for GitHub Releases, PyPI, npm
9. **MCP tools** enable complete verification workflow
10. **Cross-platform** locking with Windows/Linux/macOS CI
11. **Storage** segmented with retention and checkpoints
12. **Security review** completed with critical/high findings resolved
13. **Live Claude Code test** documented (or blocker explicitly declared)
14. **All limitations** re-classified as eliminated/mitigated/irreducible with evidence
15. **Public GitHub** updated with tested changes

---

## 11. Subagent Deployment Plan

| Agent | Phase Assignment | Key Deliverables |
|---|---|---|
| Agent 1 | Phase 1 (Research) | Updated `docs/claude-code/COMPATIBILITY.md`; plugin manifest |
| Agent 2 | Phase 1 (Plugin) | `.claude-plugin/` structure; skill; commands |
| Agent 3 | Phase 2 (Hooks) | Full lifecycle hook implementations |
| Agent 4 | Phase 3 (Detection) | Layered detector; adversarial test cases |
| Agent 5 | Phase 4 (Task contracts) | Policy mechanism; task lifecycle API |
| Agent 6 | Phase 5/6 (Storage/Validators) | Provenance, integrity, Git/HTTP/Release validators |
| Agent 7 | Phase 7/8 (MCP/Platform) | MCP tools; cross-platform locking; CI matrix |
| Agent 8 | Phase 11/12/13 (Benchmark/Security/Review) | Expanded benchmark; adversarial tests; independent review |

---