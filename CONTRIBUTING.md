# Contributing to verification-gate

Thanks for your interest. This project is small and deliberately conservative: the
goal is to make completion claims **supportable**, not to maximize features or
detection coverage.

## Development setup

Requires Python 3.11, 3.12, or 3.13 and git. The test suite uses only temporary
directories and local fixtures; it does not need network access or credentials.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run the checks:

```bash
pytest
ruff check .
mypy
python benchmarks/runner.py --format text
python -m build
```

The package has one core runtime dependency (`jsonschema`); the MCP server is an
optional extra (`pip install -e ".[mcp,dev]"`). Keep it that way when adding code.

## Ground rules

1. **The caller never sets a status.** Statuses (`VERIFIED`, `PARTIAL`,
   `UNVERIFIED`, `CONTRADICTED`, `STALE`) are computed only by the engine.
2. **Agent statements are not evidence.** Anything self-reported, inline, or
   derived from a conversation summary is ignored for verification.
3. **No fabricated observations.** Evidence records must reflect something actually
   observed by a gate-owned collector or validator. Missing data stays missing;
   partial data yields `PARTIAL`, not a guessed pass.
4. **Read-only validators.** The filesystem and git validators inspect state only.
   They must not modify the repository, fetch from remotes, or invoke a shell.
5. **No side effects on the inspected project.** Validators and tests never modify
   the repository under inspection, and tests use temporary directories and
   isolated configuration. Never edit global agent, shell, git, or macOS settings.
6. **Fail safe for verification, fail open for hook infrastructure.** Missing or
   untrusted evidence can never produce `VERIFIED`. If a hook adapter cannot parse
   its own input or hits an internal error, it reports the diagnostic on stderr and
   does not block the session.

## Adding or changing a claim type

A claim type is a promise about which observations would prove it. To add one,
update all of the following in the same change:

1. `src/verification_gate/models.py`: add the name to `CLAIM_TYPES` and give a
   default freshness window in `DEFAULT_MAX_EVIDENCE_AGE` if needed.
2. `src/verification_gate/schema.py`: add a strict `PARAMETER_SCHEMAS` entry
   (`additionalProperties: false`; regex/allow-list validation for any value that
   reaches git). Regenerate `schemas/*.json` with the CLI `schema --output schemas`.
3. `src/verification_gate/engine.py`: implement `_eval_<name>` returning a
   requirement map and a human-readable reason. Every requirement must be one of
   `satisfied`, `missing`, `incomplete`, `stale`, or `contradicted`.
4. If the claim needs an independent observation, add a read-only validator under
   `src/verification_gate/validators/` and wire it in `_run_validators`.
5. Document the claim in `docs/EVIDENCE_CONTRACT.md`: required evidence, positive
   path, negative path, and residual limits.
6. Add unit tests covering: supported (`VERIFIED`), missing (`UNVERIFIED`), partial
   (`PARTIAL`), stale (`STALE`), contradicted (`CONTRADICTED`), wrong subject/scope,
   malformed parameters, and adversarial inputs. Add a reconstructed benchmark case
   if the claim has a realistic failure mode.

## Changing an evidence collector or integration

- Collectors must record typed `details` objects (not raw logs), use
  `verification_gate.evidence.redact_secrets` on command text, and stay within the
  documented size caps.
- Never extend the MCP server with tools that execute commands or write arbitrary
  files. The MCP surface is limited to submitting/reading claims and reading
  evidence summaries.
- Claude Code hook behavior must be verified against official documentation and
  represented honestly; do not claim `PostToolUse` can block anything.
- Do not auto-edit a user's global configuration in examples or scripts.

## Tests and style

- Use `pytest` with `tmp_path`; set `VERIFICATION_GATE_STATE_DIR` to a temporary
  directory in tests and pass `project_root` explicitly. Never write to the real
  user state directory.
- Tests that create git repositories must operate only on temporary directories and
  use `-c user.name=... -c user.email=...`, `GIT_CONFIG_GLOBAL=/dev/null`, and
  `GIT_CONFIG_NOSYSTEM=1` (or the helpers already in the suite) so contributor git
  configuration is untouched.
- `ruff check .` and `mypy` must pass. Type hints are required for `src/`.
- Keep the benchmark case schema documented in `benchmarks/README.md`. Construct
  cases from your own reasoning and label them as synthetic; never present them as
  real incident transcripts.

## Reporting security issues

Do not open a public issue for vulnerabilities. Follow `SECURITY.md`.

## License

By contributing, you agree that your contributions are licensed under the MIT
License (see `LICENSE`).
