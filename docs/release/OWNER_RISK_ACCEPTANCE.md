# Owner Risk Acceptance Record — verification-gate v0.3.0

**Date**: 2026-12-19 (UTC)  
**Release Version**: 0.3.0  
**Reviewed Commit**: `47354b29cc56593a4a4d344481a47db1dbe7ed48` (branch `v0.3/final-release-readiness-audit`)  
**Security Risk Disposition Document**: `docs/release/SECURITY_RISK_DISPOSITION.md`  
**Security Risk Disposition SHA-256**: `0a9b875d5fd4ed50d9e2f86d7baeef9fa0cc01cce753b60b316809cb64f26715`

---

## Explicit Owner Acceptance Statement

> I explicitly ACCEPT all security risks and documented limitations listed in the v0.3.0 owner risk-acceptance gate, including SEC-01 (HIGH), POL-01, POL-02, CLAIM-01, SEC-01-B, NET-01/SEC-07, SEC-03, SEC-04, SEC-05, the key-management and retention limitations, and the unvalidated authenticated Claude Code runtime.
>
> I understand that acceptance does not mean these risks have been fixed or mitigated. I acknowledge that verification-gate v0.3.0 is intended as a trusted-local-account evidence-verification tool and must not be represented as protection against a malicious process with equivalent OS-user privileges.
>
> I authorize recording this acceptance against the exact reviewed v0.3.0 release commit and the SHA-256 of the applicable security-risk disposition document.
>
> Following successful acceptance recording and all remaining release checks, I authorize the v0.3.0 GitHub release and PyPI publication, subject to the safeguards in the release prompt. Do not bypass authentication, overwrite existing releases, or publish unverified artifacts.

---

## Accepted Risk Identifiers

| Risk ID | Severity | Description | Disposition |
|---|---|---|---|
| **SEC-01** | HIGH | Same-user shell can invoke `hook claude-code`/CLI or `EvidenceStore.append` and create trusted-format evidence; same-user can read key and rewrite logs/head | Accepted limitation (explicit owner acceptance required) |
| **POL-01** | MEDIUM | Policy non-claim fields parsed but not materialized into task requirements (`required_branch`, `remote`, `protected_paths`, `environments`, `health_urls`, `release_registries`) | Mitigated/documented; `policy check` reports `not_materialized_in_0_3` |
| **POL-02** | MEDIUM | Explicit requirements override policy-derived requirements while fingerprint records the policy | Documented limitation; docs warn not to let untrusted callers supply weaker requirements |
| **CLAIM-01 / SEC-02** | MEDIUM | Wildcard claims: `command_succeeded`/`tests_passed` with omitted `command` matches any latest process/test_run; `release_published` with omitted `registry`/`release` matches any publication | Accepted/documented; use explicit identifiers |
| **SEC-01-B** | MEDIUM | PostToolUse defaults exit 0 when no `Exit code N` marker; failure output lacking marker could misrecord as success | Accepted/documented; PostToolUseFailure parses error text |
| **NET-01 / SEC-07** | MEDIUM | `file://` allowed outside project root; DNS hostnames not pre-resolved/blocked; MCP `verify_git_remote` direct read-only call | Partially fixed (legacy IPv4 forms blocked) + documented; do not expose MCP to untrusted clients |
| **SEC-03** | MEDIUM | Historical assessments returned without re-checking expiry/freshness | Accepted/documented; docs state re-evaluate for current state |
| **SEC-04 (EVID-01)** | MEDIUM | Head checkpoint crash window: crash between log append and head replace yields integrity error, refuses appends (fail-closed, no auto-repair) | Fixed (missing head = integrity error, key mode 0600 enforced) + residual crash-window documented |
| **SEC-05-R** | MEDIUM | Complete-task check-then-lock race | Fixed (hook policy) + residual race documented |
| Key rotation / retention / segmentation | — | Not implemented | Accepted limitation |
| Claude Code authenticated runtime | — | Not validated (structural validation only) | Accepted limitation for standalone; optional integration |

---

## Scope of Acceptance

This acceptance applies **only** to the v0.3.0 standalone release of `verification-gate` at commit `47354b29cc56593a4a4d344481a47db1dbe7ed48` on branch `v0.3/final-release-readiness-audit`, based on the security risk disposition documented in `docs/release/SECURITY_RISK_DISPOSITION.md` (SHA-256: `0a9b875d5fd4ed50d9e2f86d7baeef9fa0cc01cce753b60b316809cb64f26715`).

Acceptance **does not** imply:
- Any risk has been fixed or mitigated beyond what is documented
- The product provides protection against a compromised same-user process
- Future versions will retain the same risk profile
- Authorization for publication without completing all release validation gates

---

## Publication Authorization

Following the recording of this acceptance and successful completion of all remaining release validation checks (Phase 2–7), the owner authorizes:

1. Creation of annotated Git tag `v0.3.0` on the approved release commit
2. Push of the release branch merge to `main` and the tag to `origin`
3. Creation of GitHub release `v0.3.0` with release notes and artifact attachments
4. Publication of Python wheel and source distribution to PyPI (if authentication is configured)

**No publication actions shall be executed before all release validation gates pass.**

---

## Verification

- [x] Owner explicit acceptance recorded
- [x] Exact commit SHA recorded: `47354b29cc56593a4a4d344481a47db1dbe7ed48`
- [x] Security risk disposition document SHA-256 recorded: `0a9b875d5fd4ed50d9e2f86d7baeef9fa0cc01cce753b60b316809cb64f26715`
- [x] Each accepted risk identifier listed
- [x] Acceptance date and time recorded
- [x] Explicit statement that acceptance does not mean risks are fixed