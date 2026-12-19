# Standalone (Claude Code–independent) documentation

verification-gate is a framework-independent verification engine. Everything in this
directory works with Python + a terminal; the Claude Code plugin is optional.

| Document | Purpose |
|---|---|
| `QUICKSTART.md` | Install and complete a first standalone task in minutes |
| `CLI_WORKFLOW.md` | Command-by-command workflow with outputs and exit codes |
| `ARCHITECTURE.md` | Core / standalone interfaces / optional Claude Code layer separation |
| `INTEGRATION_CONTRACT.md` | Framework-independent contract for external agents/tools |
| `END_TO_END_TEST_REPORT.md` | Ten executed deterministic standalone scenarios |
| `MCP_INDEPENDENT_VALIDATION.md` | Real stdio MCP protocol workflow (14 tools) |
| `FINAL_TEST_REPORT.md` | Final integrated test, packaging, and performance results |
| `SECURITY_REVIEW.md` | Standalone security review, findings, lead disposition, limits |
| `BASELINE.md` | Baseline commit/branch and gap analysis |
| `INDEPENDENT_REVIEW.md` | Independent review of the standalone branch (separate reviewer) |

Related docs: `../EVIDENCE_CONTRACT.md`, `../THREAT_MODEL.md`, `../LIMITATIONS.md`,
`../INTEGRATIONS.md` (including optional Claude Code), `../claude-code/QUICKSTART.md`.

Optional Claude Code note: plugin structure and loading were validated with an isolated
Claude Code CLI 2.1.353 without authentication; authenticated live hook behavior has not
been validated and is not required for standalone use.
