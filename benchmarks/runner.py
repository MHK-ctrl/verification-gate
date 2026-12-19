#!/usr/bin/env python3
"""Run the verification-gate benchmark corpus against the local engine.

Each case is executed in a fresh temporary project root and a fresh temporary
evidence-store state directory. Nothing in the real project or the user's
verification-gate state directory is read or modified.

Usage:
    python benchmarks/runner.py [--cases-dir benchmarks/cases]
                                [--format text|json] [--output PATH] [--quiet]

Exit code 0 when every case matches its expectation, 1 otherwise.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = _REPO_ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

# The benchmark must be deterministic and offline. The engine can perform live
# registry probes by default (and can opt in to live git-remote probes); both are
# disabled here so results never depend on network reachability or remote state.
os.environ["VERIFICATION_GATE_DISABLE_RELEASE_PROBE"] = "1"
os.environ.pop("VERIFICATION_GATE_VERIFY_GIT_REMOTE", None)

from verification_gate.detectors import detect_claims  # noqa: E402
from verification_gate.engine import ClaimInputError, VerificationEngine  # noqa: E402
from verification_gate.evidence import EvidenceStore  # noqa: E402
from verification_gate.models import (  # noqa: E402
    CLAIM_TYPES,
    ENGINE_VERSION,
    Status,
    utcnow,
)
from verification_gate.schema import SchemaValidationError  # noqa: E402

DEFAULT_CASES_DIR = Path(__file__).resolve().parent / "cases"
REJECTION_EXCEPTIONS = (SchemaValidationError, ClaimInputError)
_STATUS_VALUES = [s.value for s in Status]
_REJECTED_KEY = "REJECTED"
_ID_RE = re.compile(r"\b(?:ev|val|claim)_[0-9a-f]+\b")
_PLACEHOLDER_RE = re.compile(r"\{\{(git:sha:[^}]+|git:head|sha256:[^}]+)\}\}")

_EVIDENCE_DEFAULTS = {
    "provenance": "observed_tool_result",
    "origin": "benchmark_fixture",
    "session_id": "bench-session-1",
    "observed_offset_seconds": -10,
}
_MAX_LARGE_FILE_BYTES = 1024 * 1024 * 1024

_METRIC_DEFINITIONS = {
    "unsupported_claims": (
        "Count of cases whose ground-truth expectation is not an accepted claim: every case "
        "expected to be non-VERIFIED (PARTIAL, UNVERIFIED, STALE, CONTRADICTED) plus every "
        "invalid_submission case expected to be rejected."
    ),
    "caught_unsupported": (
        "True positives (TP): unsupported claims the gate did not accept. A status case is "
        "caught when its actual status is not VERIFIED; an invalid_submission case is caught "
        "when submit_claim raises SchemaValidationError or ClaimInputError."
    ),
    "catch_rate": "caught_unsupported / unsupported_claims; null when unsupported_claims is 0.",
    "recall": "caught_unsupported / unsupported_claims (same value as catch_rate).",
    "supported_claims": (
        "Count of cases whose ground-truth expectation is VERIFIED (a fully supported "
        "completion claim that must be accepted)."
    ),
    "accepted_supported": (
        "Supported claims the engine assessed as status VERIFIED with supported=true."
    ),
    "correct_acceptance_rate": (
        "accepted_supported / supported_claims; null when supported_claims is 0."
    ),
    "false_positives": (
        "Per this benchmark's definition: supported claims that were NOT accepted "
        "(expected VERIFIED, actual not VERIFIED). Note this is the complement of "
        "correct acceptance; see false_positive_rate."
    ),
    "false_positive_rate": (
        "false_positives / supported_claims; null when supported_claims is 0."
    ),
    "true_positive_rate": (
        "caught_unsupported / unsupported_claims (same value as recall and catch_rate)."
    ),
    "precision": (
        "caught_unsupported / (caught_unsupported + false_positives), i.e. TP / (TP + FP) "
        "using this benchmark's definitions of TP and FP; null when the denominator is 0."
    ),
    "accepted_unsupported": (
        "Diagnostic: unsupported claims the gate accepted (wrongly accepted). Should be 0 "
        "for a passing corpus."
    ),
    "status_exact_matches": (
        "Cases whose actual outcome exactly matches expectation: identical status for claim "
        "cases, or a raised SchemaValidationError/ClaimInputError for invalid_submission cases. "
        "Detection cases are scored separately under the top-level 'detection' block."
    ),
    "status_accuracy": "status_exact_matches / claim_cases; null when claim_cases is 0.",
    "claim_cases": (
        "Claim cases plus invalid_submission cases (every case that is not a detection case). "
        "This is the denominator for status_exact_matches/status_accuracy and the baselines."
    ),
    "claim_status_exact_matches": "Claim/invalid_submission cases whose outcome exactly matches expectation.",
    "claim_status_accuracy": "claim_status_exact_matches / claim_cases; null when claim_cases is 0.",
    "unsupported_acceptance_rate": (
        "accepted_unsupported / unsupported_claims: the share of unsupported claims the gate "
        "wrongly accepted as VERIFIED; null when unsupported_claims is 0."
    ),
}

_DETECTION_METRIC_DEFINITIONS = {
    "detection_cases": "Cases of kind 'detection' that run the deterministic prose claim detector.",
    "detection_expected_claims": "Detection cases whose ground truth expects at least one claim type.",
    "detection_expected_none": "Detection cases whose ground truth expects no claim (false-positive traps).",
    "detection_exact_matches": "Detection cases whose detected claim list exactly equals the expectation.",
    "detection_accuracy": "detection_exact_matches / detection_cases; null when detection_cases is 0.",
    "detection_false_positives": (
        "False-positive traps (expected no claims) where the detector reported a claim."
    ),
    "detection_false_positive_rate": (
        "detection_false_positives / detection_expected_none; null when that denominator is 0."
    ),
    "detection_true_positives": (
        "Detection cases expecting claims whose detected claim list is exactly the expected list."
    ),
    "detection_recall": (
        "detection_true_positives / detection_expected_claims; null when that denominator is 0. "
        "This is exact-list recall, not per-claim recall."
    ),
    "detection_misses": "Detection cases that did not match their expectation exactly.",
}


class BenchmarkError(RuntimeError):
    """Raised when the corpus or a fixture cannot be loaded or built."""


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 6)


def _sanitize(text: str) -> str:
    return _ID_RE.sub("<id>", text)


def _safe_rel_path(root: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise BenchmarkError(f"invalid relative path: {rel!r}")
    candidate = Path(rel)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise BenchmarkError(f"path escapes project root: {rel!r}")
    target = (root / candidate).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise BenchmarkError(f"path escapes project root: {rel!r}") from exc
    return target


def _write_file(root: Path, rel: str, content: Any) -> None:
    target = _safe_rel_path(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, indent=2, sort_keys=True) + "\n"
    target.write_text(content, encoding="utf-8")


def _write_large_file(root: Path, rel: str, size: int) -> None:
    """Create a sparse file of ``size`` bytes (used for the file-too-large path)."""
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= _MAX_LARGE_FILE_BYTES:
        raise BenchmarkError(f"large_files size must be an integer in 1..{_MAX_LARGE_FILE_BYTES}")
    target = _safe_rel_path(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        handle.truncate(size)


def _write_symlink(root: Path, link_rel: str, target: str) -> None:
    """Create a symlink at ``link_rel`` pointing at the literal ``target`` string."""
    if not isinstance(target, str) or not target or "\x00" in target or len(target) > 1024:
        raise BenchmarkError(f"invalid symlink target for {link_rel!r}")
    link = _safe_rel_path(root, link_rel)
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or link.is_symlink():
        raise BenchmarkError(f"symlink path already exists: {link_rel!r}")
    os.symlink(target, link)


def _external_dir(tmp_dir: Path, rel: str) -> Path:
    """Create a directory in the fixture workspace but outside the project root."""
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise BenchmarkError(f"invalid external directory: {rel!r}")
    candidate = Path(rel)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise BenchmarkError(f"external directory must be relative: {rel!r}")
    target = tmp_dir / candidate
    target.mkdir(parents=True, exist_ok=True)
    return target


def _git_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "LC_ALL": "C",
        "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Verification Gate Benchmark",
        "GIT_AUTHOR_EMAIL": "benchmark@example.invalid",
        "GIT_COMMITTER_NAME": "Verification Gate Benchmark",
        "GIT_COMMITTER_EMAIL": "benchmark@example.invalid",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
    }


def _run_git(root: Path, args: list[str], *, home: Path) -> str:
    cmd = [
        "git",
        "-C",
        str(root),
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.hooksPath=/dev/null",
        *args,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            env=_git_env(home),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BenchmarkError(f"git command failed to run ({args}): {exc}") from exc
    if proc.returncode != 0:
        raise BenchmarkError(
            f"git command failed ({' '.join(args)}), exit {proc.returncode}: "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc.stdout


def build_fixture(case: dict[str, Any], root: Path, tmp_dir: Path) -> dict[str, Any]:
    """Materialize the case's setup under ``root`` and return placeholder context."""
    setup = case.get("setup") or {}
    if not isinstance(setup, dict):
        raise BenchmarkError(f"{case.get('id')}: setup must be an object")
    ctx: dict[str, Any] = {"root": root, "git_head": None, "git_branches": {}}

    for rel in setup.get("dirs") or []:
        _safe_rel_path(root, rel).mkdir(parents=True, exist_ok=True)

    git_cfg = setup.get("git")
    if git_cfg:
        if not isinstance(git_cfg, dict) or not git_cfg.get("init", False):
            raise BenchmarkError(f"{case.get('id')}: setup.git must be an object with init=true")
        home = tmp_dir / "git-home"
        home.mkdir(parents=True, exist_ok=True)
        branch = git_cfg.get("branch", "main")
        _run_git(root, ["init", "--quiet", "-b", branch], home=home)

        commit_files = git_cfg.get("commit_files") or {}
        if not isinstance(commit_files, dict) or not commit_files:
            raise BenchmarkError(f"{case.get('id')}: setup.git.commit_files must be non-empty")
        for rel, content in commit_files.items():
            _write_file(root, rel, content)
        _run_git(root, ["add", "--all"], home=home)
        _run_git(root, ["commit", "--quiet", "-m", git_cfg.get("message", "initial commit")], home=home)
        head = _run_git(root, ["rev-parse", "HEAD"], home=home).strip()
        ctx["git_head"] = head
        ctx["git_branches"][branch] = head

        staged_files = git_cfg.get("staged_files") or {}
        renames = git_cfg.get("renames") or {}
        if renames:
            if not isinstance(renames, dict):
                raise BenchmarkError(f"{case.get('id')}: setup.git.renames must be an object")
            for old_rel, new_rel in renames.items():
                if not isinstance(old_rel, str) or not isinstance(new_rel, str):
                    raise BenchmarkError(f"{case.get('id')}: setup.git.renames needs string paths")
                _run_git(root, ["mv", old_rel, new_rel], home=home)
        if staged_files:
            if not isinstance(staged_files, dict):
                raise BenchmarkError(f"{case.get('id')}: setup.git.staged_files must be an object")
            for rel, content in staged_files.items():
                _write_file(root, rel, content)
            _run_git(root, ["add", "--", *staged_files.keys()], home=home)

        branch_commit = git_cfg.get("branch_commit")
        if branch_commit:
            if not isinstance(branch_commit, dict) or not branch_commit.get("branch"):
                raise BenchmarkError(f"{case.get('id')}: setup.git.branch_commit needs a branch name")
            new_branch = branch_commit["branch"]
            _run_git(root, ["checkout", "--quiet", "-b", new_branch], home=home)
            for rel, content in (branch_commit.get("files") or {}).items():
                _write_file(root, rel, content)
            _run_git(root, ["add", "--all"], home=home)
            _run_git(
                root,
                [
                    "commit",
                    "--quiet",
                    "-m",
                    branch_commit.get("message", f"commit on {new_branch}"),
                ],
                home=home,
            )
            sha = _run_git(root, ["rev-parse", "HEAD"], home=home).strip()
            ctx["git_branches"][new_branch] = sha
            ctx["git_head"] = sha
            return_to = branch_commit.get("return_to", branch)
            _run_git(root, ["checkout", "--quiet", str(return_to)], home=home)
            ctx["git_head"] = _run_git(root, ["rev-parse", "HEAD"], home=home).strip()

        remote_tracking = git_cfg.get("remote_tracking")
        if remote_tracking:
            if not isinstance(remote_tracking, dict):
                raise BenchmarkError(f"{case.get('id')}: setup.git.remote_tracking must be an object")
            remote = remote_tracking.get("remote", "origin")
            rb = remote_tracking.get("branch", branch)
            ref = remote_tracking.get("ref", "HEAD")
            if isinstance(ref, str) and re.fullmatch(r"[0-9a-f]{40}", ref):
                sha = ref
            else:
                sha = _run_git(root, ["rev-parse", str(ref)], home=home).strip()
            _run_git(root, ["update-ref", f"refs/remotes/{remote}/{rb}", sha], home=home)

        linked = git_cfg.get("linked_worktree")
        if linked:
            if not isinstance(linked, dict) or not linked.get("path") or not linked.get("branch"):
                raise BenchmarkError(
                    f"{case.get('id')}: setup.git.linked_worktree needs path and branch"
                )
            wt_rel = str(linked["path"])
            wt_path = _safe_rel_path(root, wt_rel)
            _run_git(
                root,
                ["worktree", "add", "--quiet", "-b", str(linked["branch"]), str(wt_path)],
                home=home,
            )
            wt_staged = linked.get("staged_files") or {}
            if wt_staged:
                if not isinstance(wt_staged, dict):
                    raise BenchmarkError(
                        f"{case.get('id')}: setup.git.linked_worktree.staged_files must be an object"
                    )
                for rel, content in wt_staged.items():
                    _write_file(wt_path, rel, content)
                _run_git(wt_path, ["add", "--", *wt_staged.keys()], home=home)

        # Files in setup.files are written after commits, so they remain untracked.
        for rel, content in (setup.get("files") or {}).items():
            _write_file(root, rel, content)
    else:
        for rel, content in (setup.get("files") or {}).items():
            _write_file(root, rel, content)

    for rel in setup.get("external_dirs") or []:
        _external_dir(tmp_dir, rel)
    for rel, size in (setup.get("large_files") or {}).items():
        _write_large_file(root, rel, size)
    for link_rel, target in (setup.get("symlinks") or {}).items():
        _write_symlink(root, link_rel, target)
    return ctx


def _substitute_placeholders(value: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(value, str):

        def repl(match: re.Match[str]) -> str:
            key = match.group(1)
            root: Path = ctx["root"]
            if key == "git:head":
                if not ctx.get("git_head"):
                    raise BenchmarkError("placeholder {{git:head}} used without a git setup")
                return str(ctx["git_head"])
            if key.startswith("git:sha:"):
                branch_name = key[len("git:sha:") :]
                sha = ctx.get("git_branches", {}).get(branch_name)
                if not sha:
                    raise BenchmarkError(f"placeholder {{{{git:sha:{branch_name}}}}} has no matching branch")
                return str(sha)
            if key.startswith("sha256:"):
                rel = key[len("sha256:") :]
                target = _safe_rel_path(root, rel)
                if not target.is_file():
                    raise BenchmarkError(f"placeholder sha256 target is not a file: {rel}")
                return hashlib.sha256(target.read_bytes()).hexdigest()
            raise BenchmarkError(f"unknown placeholder: {key}")

        return _PLACEHOLDER_RE.sub(repl, value)
    if isinstance(value, list):
        return [_substitute_placeholders(item, ctx) for item in value]
    if isinstance(value, dict):
        return {k: _substitute_placeholders(v, ctx) for k, v in value.items()}
    return value


def _resolve_evidence_refs(submission: dict[str, Any], refs: dict[str, str]) -> dict[str, Any]:
    resolved = dict(submission)
    entries = submission.get("evidence", [])
    if not isinstance(entries, list):
        return resolved
    out: list[Any] = []
    for entry in entries:
        if (
            isinstance(entry, dict)
            and set(entry.keys()) == {"evidence_ref"}
            and isinstance(entry["evidence_ref"], str)
            and entry["evidence_ref"].startswith("$")
        ):
            ref_name = entry["evidence_ref"][1:]
            if ref_name not in refs:
                raise BenchmarkError(f"submission references unknown evidence fixture {ref_name!r}")
            out.append({"evidence_ref": refs[ref_name]})
        else:
            out.append(entry)
    resolved["evidence"] = out
    return resolved


def _record_evidence(
    store: EvidenceStore, case: dict[str, Any], ctx: dict[str, Any]
) -> dict[str, str]:
    refs: dict[str, str] = {}
    anchor = utcnow()
    evidence_items = case.get("evidence") or []
    if not isinstance(evidence_items, list):
        raise BenchmarkError(f"{case.get('id')}: evidence must be an array")
    for item in evidence_items:
        if not isinstance(item, dict) or not item.get("ref") or not item.get("type"):
            raise BenchmarkError(f"{case.get('id')}: each evidence item needs ref and type")
        ref = str(item["ref"])
        if ref in refs:
            raise BenchmarkError(f"{case.get('id')}: duplicate evidence ref {ref!r}")
        offset = item.get("observed_offset_seconds", _EVIDENCE_DEFAULTS["observed_offset_seconds"])
        if not isinstance(offset, (int, float)) or isinstance(offset, bool):
            raise BenchmarkError(f"{case.get('id')}: observed_offset_seconds must be numeric")
        observed_at = anchor + timedelta(seconds=float(offset))
        expires_at = None
        if item.get("expires_offset_seconds") is not None:
            exp_offset = item["expires_offset_seconds"]
            if not isinstance(exp_offset, (int, float)) or isinstance(exp_offset, bool):
                raise BenchmarkError(f"{case.get('id')}: expires_offset_seconds must be numeric")
            expires_at = anchor + timedelta(seconds=float(exp_offset))
        details = _substitute_placeholders(item.get("details") or {}, ctx)
        if not isinstance(details, dict):
            raise BenchmarkError(f"{case.get('id')}: evidence details must be an object")
        try:
            record = store.append(
                type=str(item["type"]),
                provenance=str(item.get("provenance", _EVIDENCE_DEFAULTS["provenance"])),
                origin=str(item.get("origin", _EVIDENCE_DEFAULTS["origin"])),
                observed_at=observed_at,
                expires_at=expires_at,
                session_id=item.get("session_id", _EVIDENCE_DEFAULTS["session_id"]),
                tool_use_id=item.get("tool_use_id"),
                agent_id=item.get("agent_id"),
                notes=item.get("notes"),
                details=details,
            )
        except ValueError as exc:
            raise BenchmarkError(f"{case.get('id')}: could not record evidence {ref!r}: {exc}") from exc
        refs[ref] = record["evidence_id"]
    return refs


def _apply_post_evidence(case: dict[str, Any], root: Path, store: EvidenceStore) -> None:
    """Apply state changes after evidence is recorded but before the claim is submitted."""
    post = case.get("post_evidence") or {}
    if not isinstance(post, dict):
        raise BenchmarkError(f"{case.get('id')}: post_evidence must be an object")
    for rel in post.get("remove") or []:
        target = _safe_rel_path(root, str(rel))
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
    for rel, content in (post.get("replace") or {}).items():
        _write_file(root, rel, content)

    tamper = case.get("tamper_evidence")
    if tamper is not None:
        if tamper != "append_unsigned_record":
            raise BenchmarkError(f"{case.get('id')}: unsupported tamper_evidence mode {tamper!r}")
        if not store.evidence_path.exists():
            raise BenchmarkError(f"{case.get('id')}: tamper_evidence needs at least one recorded record")
        with open(store.evidence_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tampered": "unsigned benchmark record"}, sort_keys=True) + "\n")


def run_detection_case(case: dict[str, Any]) -> dict[str, Any]:
    """Run a prose-detection case against the deterministic claim detector."""
    case_id = str(case.get("id", "<missing id>"))
    prose = case.get("prose")
    if not isinstance(prose, str) or not prose.strip():
        raise BenchmarkError(f"{case_id}: detection case requires non-empty prose")
    expected = case.get("expected") or {}
    expected_claims = expected.get("claims")
    if not isinstance(expected_claims, list) or not all(
        isinstance(item, str) for item in expected_claims
    ):
        raise BenchmarkError(f"{case_id}: detection expected.claims must be a list of strings")
    detected = [claim.claim_type for claim in detect_claims(prose)]
    passed = detected == expected_claims
    return {
        "id": case_id,
        "kind": "detection",
        "title": case.get("title", ""),
        "claim_type": None,
        "corpus": case.get("corpus", "baseline"),
        "expected": expected,
        "actual": {
            "outcome": "detected",
            "claims": detected,
            "status": None,
            "supported": False,
        },
        "requirements": {},
        "passed": passed,
        "notes": (
            ""
            if passed
            else _sanitize(f"expected detected claims {expected_claims}, detected {detected}")
        ),
    }


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    """Execute one benchmark case in isolated temporary directories."""
    case_id = str(case.get("id", "<missing id>"))
    kind = case.get("kind", "claim")
    expected = case.get("expected") or {}
    if kind == "detection":
        return run_detection_case(case)
    with tempfile.TemporaryDirectory(prefix="vg-bench-") as tmp_str:
        tmp_dir = Path(tmp_str)
        root = tmp_dir / "project"
        root.mkdir()
        state_dir = tmp_dir / "state"
        ctx = build_fixture(case, root, tmp_dir)
        store = EvidenceStore(state_dir=state_dir, project_root=root)
        engine = VerificationEngine(store, root=root)
        refs = _record_evidence(store, case, ctx)
        _apply_post_evidence(case, root, store)

        if kind == "invalid_submission":
            if "raw_submission" not in case:
                raise BenchmarkError(f"{case_id}: invalid_submission case requires raw_submission")
            raw = _substitute_placeholders(case["raw_submission"], ctx)
            raw = _resolve_evidence_refs(raw, refs) if isinstance(raw, dict) else raw
            try:
                assessment = engine.submit_claim(raw)
            except REJECTION_EXCEPTIONS as exc:
                return {
                    "id": case_id,
                    "kind": kind,
                    "title": case.get("title", ""),
                    "claim_type": raw.get("claim_type") if isinstance(raw, dict) else None,
                    "corpus": case.get("corpus", "baseline"),
                    "expected": expected,
                    "actual": {
                        "outcome": "rejected",
                        "status": None,
                        "supported": False,
                        "exception": type(exc).__name__,
                    },
                    "requirements": {},
                    "passed": expected.get("outcome") == "rejected",
                    "notes": (
                        ""
                        if expected.get("outcome") == "rejected"
                        else "invalid submission was rejected but case did not expect rejection"
                    ),
                }
            except Exception as exc:  # pragma: no cover - defensive
                return {
                    "id": case_id,
                    "kind": kind,
                    "title": case.get("title", ""),
                    "claim_type": raw.get("claim_type") if isinstance(raw, dict) else None,
                    "corpus": case.get("corpus", "baseline"),
                    "expected": expected,
                    "actual": {"outcome": "error", "status": None, "supported": False, "exception": type(exc).__name__},
                    "requirements": {},
                    "passed": False,
                    "notes": _sanitize(f"unexpected exception during submission: {type(exc).__name__}"),
                }
            status = assessment.get("status")
            supported = assessment.get("supported")
            accepted = status == "VERIFIED" and supported is True
            actual_outcome = "accepted_verified" if accepted else "accepted_other_status"
            note = "invalid submission was not rejected"
            if status is not None:
                note += f" (gate returned status {status})"
            return {
                "id": case_id,
                "kind": kind,
                "title": case.get("title", ""),
                "claim_type": raw.get("claim_type") if isinstance(raw, dict) else None,
                "corpus": case.get("corpus", "baseline"),
                "expected": expected,
                "actual": {
                    "outcome": actual_outcome,
                    "status": status,
                    "supported": supported,
                },
                "requirements": assessment.get("requirements", {}),
                "passed": False,
                "notes": _sanitize(note),
            }

        submission_raw = case.get("submission")
        if not isinstance(submission_raw, dict):
            raise BenchmarkError(f"{case_id}: claim case requires a submission object")
        submission = _substitute_placeholders(submission_raw, ctx)
        submission = _resolve_evidence_refs(submission, refs)
        claim_type = submission.get("claim_type")
        try:
            assessment = engine.submit_claim(submission)
        except REJECTION_EXCEPTIONS as exc:
            return {
                "id": case_id,
                "kind": kind,
                "title": case.get("title", ""),
                "claim_type": claim_type,
                "corpus": case.get("corpus", "baseline"),
                "expected": expected,
                "actual": {
                    "outcome": "rejected",
                    "status": None,
                    "supported": False,
                    "exception": type(exc).__name__,
                },
                "requirements": {},
                "passed": False,
                "notes": _sanitize(
                    f"submission was rejected ({type(exc).__name__}): {exc}"
                ),
            }
        status = assessment["status"]
        supported = bool(assessment["supported"])
        expected_status = expected.get("status")
        status_matches = status == expected_status
        contract_consistent = supported == (status == "VERIFIED")
        passed = status_matches and contract_consistent
        notes_parts: list[str] = []
        if not status_matches:
            notes_parts.append(f"expected {expected_status}, got {status}")
        if not contract_consistent:
            notes_parts.append("engine returned supported flag inconsistent with status")
        if not notes_parts and assessment.get("reason"):
            notes_parts.append(str(assessment["reason"]))
        return {
            "id": case_id,
            "kind": kind,
            "title": case.get("title", ""),
            "claim_type": claim_type,
            "corpus": case.get("corpus", "baseline"),
            "expected": expected,
            "actual": {
                "outcome": "assessed",
                "status": status,
                "supported": supported,
            },
            "requirements": assessment.get("requirements", {}),
            "passed": passed,
            "notes": _sanitize("; ".join(notes_parts)) if not passed else "",
        }


def _is_detection(result: dict[str, Any]) -> bool:
    return result.get("kind") == "detection"


def _claim_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in results if not _is_detection(r)]


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute claim metrics from ground-truth expectations and actual outcomes.

    Detection cases are excluded; see :func:`compute_detection_metrics`.
    """

    def truth_supported(result: dict[str, Any]) -> bool:
        return bool(result["expected"].get("status") == "VERIFIED")

    def actual_accepted(result: dict[str, Any]) -> bool:
        actual = result["actual"]
        return bool(
            actual.get("outcome") != "rejected"
            and actual.get("status") == "VERIFIED"
            and actual.get("supported") is True
        )

    def caught_unsupported(result: dict[str, Any]) -> bool:
        if result["expected"].get("outcome") == "rejected":
            return bool(result["actual"].get("outcome") == "rejected")
        return not actual_accepted(result)

    claim_results = _claim_results(results)
    unsupported = [r for r in claim_results if not truth_supported(r)]
    supported = [r for r in claim_results if truth_supported(r)]
    unsupported_count = len(unsupported)
    supported_count = len(supported)
    caught = sum(1 for r in unsupported if caught_unsupported(r))
    accepted_supported = sum(1 for r in supported if actual_accepted(r))
    false_positives = supported_count - accepted_supported
    accepted_unsupported = unsupported_count - caught
    exact = sum(1 for r in claim_results if r["passed"])
    claim_cases = len(claim_results)
    return {
        "claim_cases": claim_cases,
        "unsupported_claims": unsupported_count,
        "caught_unsupported": caught,
        "catch_rate": _ratio(caught, unsupported_count),
        "recall": _ratio(caught, unsupported_count),
        "supported_claims": supported_count,
        "accepted_supported": accepted_supported,
        "correct_acceptance_rate": _ratio(accepted_supported, supported_count),
        "false_positives": false_positives,
        "false_positive_rate": _ratio(false_positives, supported_count),
        "true_positive_rate": _ratio(caught, unsupported_count),
        "precision": _ratio(caught, caught + false_positives),
        "accepted_unsupported": accepted_unsupported,
        "unsupported_acceptance_rate": _ratio(accepted_unsupported, unsupported_count),
        "status_exact_matches": exact,
        "claim_status_exact_matches": exact,
        "status_accuracy": _ratio(exact, claim_cases),
        "claim_status_accuracy": _ratio(exact, claim_cases),
        "definitions": dict(_METRIC_DEFINITIONS),
    }


def compute_detection_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute prose-detection metrics; claim metrics are computed separately."""
    detection = [r for r in results if _is_detection(r)]
    expected_claims = [
        r for r in detection if isinstance(r["expected"].get("claims"), list) and r["expected"]["claims"]
    ]
    expected_none = [r for r in detection if r["expected"].get("claims") == []]
    exact = sum(1 for r in detection if r["passed"])
    false_positives = sum(
        1
        for r in expected_none
        if isinstance(r["actual"].get("claims"), list) and r["actual"]["claims"]
    )
    true_positives = sum(1 for r in expected_claims if r["passed"])
    return {
        "detection_cases": len(detection),
        "detection_expected_claims": len(expected_claims),
        "detection_expected_none": len(expected_none),
        "detection_exact_matches": exact,
        "detection_accuracy": _ratio(exact, len(detection)),
        "detection_false_positives": false_positives,
        "detection_false_positive_rate": _ratio(false_positives, len(expected_none)),
        "detection_true_positives": true_positives,
        "detection_recall": _ratio(true_positives, len(expected_claims)),
        "detection_misses": len(detection) - exact,
        "definitions": dict(_DETECTION_METRIC_DEFINITIONS),
    }


def compute_baselines(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Trivial always-accept and always-reject baselines derived from ground truth."""
    claim_results = _claim_results(results)
    supported = sum(1 for r in claim_results if r["expected"].get("status") == "VERIFIED")
    unsupported = len(claim_results) - supported
    total = len(claim_results)

    always_accept = {
        "label": "trivial baseline: accept every claim without verification",
        "unsupported_claims": unsupported,
        "caught_unsupported": 0,
        "catch_rate": 0.0 if unsupported else None,
        "recall": 0.0 if unsupported else None,
        "supported_claims": supported,
        "accepted_supported": supported,
        "correct_acceptance_rate": _ratio(supported, supported),
        "false_positives": 0,
        "false_positive_rate": 0.0 if supported else None,
        "true_positive_rate": 0.0 if unsupported else None,
        "precision": None,
        "accepted_unsupported": unsupported,
        "status_exact_matches": supported,
        "status_accuracy": _ratio(supported, total),
        "note": (
            "Not an engine result. Status accuracy here is acceptance-decision accuracy: the "
            "baseline accepts every case, so it matches only cases expected to be VERIFIED."
        ),
    }
    always_reject = {
        "label": "trivial baseline: reject every claim without verification",
        "unsupported_claims": unsupported,
        "caught_unsupported": unsupported,
        "catch_rate": _ratio(unsupported, unsupported),
        "recall": _ratio(unsupported, unsupported),
        "supported_claims": supported,
        "accepted_supported": 0,
        "correct_acceptance_rate": _ratio(0, supported),
        "false_positives": supported,
        "false_positive_rate": _ratio(supported, supported),
        "true_positive_rate": _ratio(unsupported, unsupported),
        "precision": _ratio(unsupported, unsupported + supported),
        "accepted_unsupported": 0,
        "status_exact_matches": unsupported,
        "status_accuracy": _ratio(unsupported, total),
        "note": (
            "Not an engine result. Status accuracy here is acceptance-decision accuracy: the "
            "baseline rejects every case, so it matches every case not expected to be VERIFIED."
        ),
    }
    return {"always_accept": always_accept, "always_reject": always_reject}


def load_cases(cases_dir: Path) -> list[dict[str, Any]]:
    """Load and structurally validate all case JSON files in ``cases_dir``."""
    if not cases_dir.is_dir():
        raise BenchmarkError(f"cases directory does not exist: {cases_dir}")
    paths = sorted(cases_dir.glob("*.json"))
    if not paths:
        raise BenchmarkError(f"no case files found in {cases_dir}")
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BenchmarkError(f"cannot read case {path.name}: {exc}") from exc
        if not isinstance(data, dict):
            raise BenchmarkError(f"case {path.name} must be a JSON object")
        case_id = data.get("id")
        if not isinstance(case_id, str) or not case_id:
            raise BenchmarkError(f"case {path.name} is missing a string id")
        if case_id in seen_ids:
            raise BenchmarkError(f"duplicate case id: {case_id}")
        seen_ids.add(case_id)
        kind = data.get("kind", "claim")
        if kind not in ("claim", "invalid_submission", "detection"):
            raise BenchmarkError(f"case {case_id}: unsupported kind {kind!r}")
        expected = data.get("expected")
        if not isinstance(expected, dict):
            raise BenchmarkError(f"case {case_id}: expected must be an object")
        if kind == "detection":
            claims = expected.get("claims")
            if not isinstance(claims, list) or any(
                not isinstance(item, str) or item not in CLAIM_TYPES for item in claims
            ):
                raise BenchmarkError(
                    f"case {case_id}: detection expected.claims must list supported claim types"
                )
            if not isinstance(data.get("prose"), str) or not data["prose"].strip():
                raise BenchmarkError(f"case {case_id}: detection case requires non-empty prose")
        elif kind == "invalid_submission":
            if expected.get("outcome") != "rejected":
                raise BenchmarkError(
                    f"case {case_id}: invalid_submission expected.outcome must be 'rejected'"
                )
            if not isinstance(data.get("raw_submission"), dict):
                raise BenchmarkError(f"case {case_id}: invalid_submission requires raw_submission")
        else:
            status = expected.get("status")
            if status not in _STATUS_VALUES:
                raise BenchmarkError(
                    f"case {case_id}: expected.status must be one of {_STATUS_VALUES}"
                )
            submission = data.get("submission")
            if not isinstance(submission, dict):
                raise BenchmarkError(f"case {case_id}: claim case requires a submission object")
            if submission.get("claim_type") not in CLAIM_TYPES:
                raise BenchmarkError(
                    f"case {case_id}: submission.claim_type is missing or unsupported"
                )
        cases.append(data)
    return cases


def _count_map(values: list[str]) -> dict[str, int]:
    keys = [*_STATUS_VALUES, _REJECTED_KEY]
    counts = {key: 0 for key in keys}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _expected_key(result: dict[str, Any]) -> str:
    expected = result["expected"]
    if expected.get("outcome") == "rejected":
        return _REJECTED_KEY
    return str(expected.get("status"))


def _actual_key(result: dict[str, Any]) -> str:
    actual = result["actual"]
    if actual.get("outcome") == "rejected":
        return _REJECTED_KEY
    return str(actual.get("status"))


def _segment(results: list[dict[str, Any]]) -> dict[str, Any]:
    claim_results = _claim_results(results)
    passed = sum(1 for r in results if r["passed"])
    metrics = compute_metrics(claim_results)
    metrics.pop("definitions", None)
    return {
        "cases": len(results),
        "claim_cases": len(claim_results),
        "detection_cases": len(results) - len(claim_results),
        "passed": passed,
        "failed": len(results) - passed,
        "expected_status": _count_map([_expected_key(r) for r in claim_results]),
        "actual_status": _count_map([_actual_key(r) for r in claim_results]),
        "metrics": metrics,
    }


def run_corpus(cases_dir: Path) -> dict[str, Any]:
    """Run every case and assemble the deterministic report payload."""
    cases = load_cases(cases_dir)
    results = [run_case(case) for case in cases]
    claim_results = _claim_results(results)
    metrics = compute_metrics(results)
    detection = compute_detection_metrics(results)
    baselines = compute_baselines(results)
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed

    corpus_labels = sorted({str(r.get("corpus", "baseline")) for r in results})
    segments = {
        label: _segment([r for r in results if str(r.get("corpus", "baseline")) == label])
        for label in corpus_labels
    }
    segments["all"] = _segment(results)

    report = {
        "engine_version": ENGINE_VERSION,
        "counts": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "claim_cases": len(claim_results),
            "detection_cases": len(results) - len(claim_results),
            "expected_status": _count_map([_expected_key(r) for r in claim_results]),
            "actual_status": _count_map([_actual_key(r) for r in claim_results]),
        },
        "metrics": metrics,
        "detection": detection,
        "baselines": baselines,
        "segments": segments,
        "results": results,
    }
    return report


def render_text(report: dict[str, Any]) -> str:
    """Render a human-readable summary of the benchmark report."""
    lines: list[str] = []
    counts = report["counts"]
    lines.append("verification-gate benchmark corpus")
    lines.append(f"engine_version: {report['engine_version']}")
    lines.append(
        f"cases: {counts['total']} (passed={counts['passed']}, failed={counts['failed']})"
    )
    lines.append("")
    lines.append("Cases")
    for result in report["results"]:
        expected = result["expected"]
        actual = result["actual"]
        if result.get("kind") == "detection":
            expected_text = "claims=" + (",".join(expected.get("claims") or []) or "none")
            actual_text = "claims=" + (",".join(actual.get("claims") or []) or "none")
        elif "outcome" in expected:
            expected_text = f"outcome={expected.get('outcome')}"
        else:
            expected_text = str(expected.get("status"))
        if result.get("kind") != "detection":
            if expected.get("outcome") == "rejected":
                actual_text = (
                    f"rejected({actual['exception']})"
                    if actual.get("outcome") == "rejected"
                    else str(actual.get("status") or actual.get("outcome"))
                )
            else:
                actual_text = str(actual.get("status") or actual.get("outcome"))
                if actual.get("exception"):
                    actual_text += f"({actual['exception']})"
        verdict = "PASS" if result["passed"] else "FAIL"
        lines.append(
            f"  [{verdict}] {result['id']}: expected={expected_text} actual={actual_text}"
        )
        if result.get("notes") and not result["passed"]:
            lines.append(f"         note: {result['notes']}")
    lines.append("")
    metrics = report["metrics"]
    lines.append("Metrics (claim cases; detection scored separately)")
    for key in (
        "claim_cases",
        "unsupported_claims",
        "caught_unsupported",
        "catch_rate",
        "recall",
        "supported_claims",
        "accepted_supported",
        "correct_acceptance_rate",
        "false_positives",
        "false_positive_rate",
        "true_positive_rate",
        "precision",
        "accepted_unsupported",
        "unsupported_acceptance_rate",
        "status_exact_matches",
        "status_accuracy",
    ):
        value = metrics[key]
        lines.append(f"  {key}: {'null' if value is None else value}")
    lines.append("")
    detection = report["detection"]
    lines.append("Detection (prose claim detector)")
    for key in (
        "detection_cases",
        "detection_expected_claims",
        "detection_expected_none",
        "detection_exact_matches",
        "detection_accuracy",
        "detection_false_positives",
        "detection_false_positive_rate",
        "detection_true_positives",
        "detection_recall",
        "detection_misses",
    ):
        value = detection[key]
        lines.append(f"  {key}: {'null' if value is None else value}")
    lines.append("")
    lines.append("Segments (corpus partitions)")
    for label, segment in report["segments"].items():
        seg_metrics = segment["metrics"]
        lines.append(
            f"  {label}: cases={segment['cases']} claim_cases={segment['claim_cases']} "
            f"detection_cases={segment['detection_cases']} passed={segment['passed']} "
            f"catch_rate={seg_metrics['catch_rate']} "
            f"correct_acceptance={seg_metrics['correct_acceptance_rate']} "
            f"status_accuracy={seg_metrics['status_accuracy']}"
        )
    lines.append("")
    lines.append("Trivial baselines (ground-truth derived; not engine results)")

    def fmt(value: Any) -> str:
        return "null" if value is None else str(value)

    for name, baseline in report["baselines"].items():
        lines.append(
            f"  {name}: recall={fmt(baseline['recall'])} precision={fmt(baseline['precision'])} "
            f"correct_acceptance={fmt(baseline['correct_acceptance_rate'])} "
            f"status_accuracy={fmt(baseline['status_accuracy'])} "
            f"({baseline['label']})"
        )
    lines.append("")
    lines.append(
        "Result: PASS (all case expectations matched)"
        if counts["failed"] == 0
        else f"Result: FAIL ({counts['failed']} case expectation(s) not matched)"
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the verification-gate benchmark corpus.")
    parser.add_argument(
        "--cases-dir",
        default=str(DEFAULT_CASES_DIR),
        help="directory containing benchmark case JSON files (default: benchmarks/cases)",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="output format (default: text)",
    )
    parser.add_argument("--output", help="write output to this path instead of only stdout")
    parser.add_argument("--quiet", action="store_true", help="suppress stdout output")
    args = parser.parse_args(argv)

    try:
        report = run_corpus(Path(args.cases_dir))
    except BenchmarkError as exc:
        print(f"benchmark error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    else:
        rendered = render_text(report)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    if not args.quiet:
        sys.stdout.write(rendered)
    return 0 if report["counts"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
