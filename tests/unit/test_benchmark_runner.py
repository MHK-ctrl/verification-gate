"""Tests for the benchmark corpus runner (benchmarks/runner.py)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "benchmarks" / "runner.py"
CASES_DIR = ROOT / "benchmarks" / "cases"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import runner  # noqa: E402

SUBSET_FILES = (
    "case-01-timed-out-process-reported-successful.json",
    "case-29-forged-status-invalid-submission.json",
    "case-30-tests-passed-complete-valid.json",
)


def _run_cli(
    cases_dir: Path, *extra: str, timeout: float = 60.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--cases-dir",
            str(cases_dir),
            *extra,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _make_subset(tmp_path: Path, names: tuple[str, ...] = SUBSET_FILES) -> Path:
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy(CASES_DIR / name, cases_dir / name)
    return cases_dir


@pytest.fixture(scope="module")
def full_report() -> dict[str, Any]:
    proc = _run_cli(CASES_DIR, "--format", "json")
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout[:2000]}"
    return json.loads(proc.stdout)


def test_full_corpus_has_zero_unexpected_failures(full_report: dict[str, Any]) -> None:
    case_files = sorted(CASES_DIR.glob("*.json"))
    assert len(case_files) == 111
    counts = full_report["counts"]
    assert counts["total"] == len(case_files)
    assert counts["failed"] == 0
    assert counts["passed"] == counts["total"]
    results = full_report["results"]
    assert [r["id"] for r in results if not r["passed"]] == []
    assert len({r["id"] for r in results}) == len(results)
    for result in results:
        assert set(result) >= {
            "id",
            "title",
            "claim_type",
            "expected",
            "actual",
            "requirements",
            "passed",
            "notes",
        }
        assert result["passed"] is True
        assert result["notes"] == ""

    expected_counts = {
        "VERIFIED": 20,
        "CONTRADICTED": 32,
        "PARTIAL": 21,
        "UNVERIFIED": 15,
        "STALE": 5,
        "REJECTED": 9,
    }
    assert counts["expected_status"] == expected_counts
    assert counts["actual_status"] == expected_counts

    allowed_statuses = {"VERIFIED", "PARTIAL", "UNVERIFIED", "CONTRADICTED", "STALE"}
    for result in results:
        actual = result["actual"]
        expected = result["expected"]
        if result.get("kind") == "detection":
            assert actual["outcome"] == "detected"
            assert actual["claims"] == expected["claims"]
            continue
        if "outcome" in expected:
            assert expected["outcome"] == "rejected"
            assert actual["outcome"] == "rejected"
            assert actual["status"] is None
            assert actual["supported"] is False
            assert actual["exception"] in ("SchemaValidationError", "ClaimInputError")
        else:
            assert actual["outcome"] == "assessed"
            assert actual["status"] == expected["status"]
            assert actual["status"] in allowed_statuses
            assert actual["supported"] is (actual["status"] == "VERIFIED")

    metrics = full_report["metrics"]
    assert metrics["unsupported_claims"] == 82
    assert metrics["caught_unsupported"] == 82
    assert metrics["catch_rate"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["supported_claims"] == 20
    assert metrics["accepted_supported"] == 20
    assert metrics["correct_acceptance_rate"] == 1.0
    assert metrics["false_positives"] == 0
    assert metrics["false_positive_rate"] == 0.0
    assert metrics["true_positive_rate"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["accepted_unsupported"] == 0
    assert metrics["status_exact_matches"] == 102
    assert metrics["status_accuracy"] == 1.0

    baselines = full_report["baselines"]
    assert set(baselines) == {"always_accept", "always_reject"}
    assert baselines["always_accept"]["caught_unsupported"] == 0
    assert baselines["always_accept"]["precision"] is None
    assert baselines["always_accept"]["status_exact_matches"] == 20
    assert baselines["always_accept"]["status_accuracy"] == pytest.approx(20 / 102, abs=1e-6)
    assert baselines["always_reject"]["caught_unsupported"] == 82
    assert baselines["always_reject"]["false_positives"] == 20
    assert baselines["always_reject"]["precision"] == pytest.approx(82 / 102, abs=1e-6)
    assert baselines["always_reject"]["status_exact_matches"] == 82
    assert baselines["always_reject"]["status_accuracy"] == pytest.approx(82 / 102, abs=1e-6)


def test_subset_json_shape_metrics_and_baselines(tmp_path: Path) -> None:
    cases_dir = _make_subset(tmp_path)
    proc = _run_cli(cases_dir, "--format", "json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    assert data["engine_version"] == "0.2.0"
    assert set(data) >= {"engine_version", "counts", "metrics", "baselines", "results"}
    assert data["counts"]["total"] == 3
    assert data["counts"]["passed"] == 3
    assert data["counts"]["failed"] == 0
    assert data["counts"]["expected_status"] == {
        "VERIFIED": 1,
        "PARTIAL": 0,
        "UNVERIFIED": 0,
        "CONTRADICTED": 1,
        "STALE": 0,
        "REJECTED": 1,
    }
    assert data["counts"]["actual_status"] == data["counts"]["expected_status"]

    metrics = data["metrics"]
    assert metrics["unsupported_claims"] == 2
    assert metrics["caught_unsupported"] == 2
    assert metrics["catch_rate"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["supported_claims"] == 1
    assert metrics["accepted_supported"] == 1
    assert metrics["correct_acceptance_rate"] == 1.0
    assert metrics["false_positives"] == 0
    assert metrics["false_positive_rate"] == 0.0
    assert metrics["true_positive_rate"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["accepted_unsupported"] == 0
    assert metrics["status_exact_matches"] == 3
    assert metrics["status_accuracy"] == 1.0
    definitions = metrics["definitions"]
    assert isinstance(definitions, dict)
    for key in (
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
        "status_exact_matches",
        "status_accuracy",
    ):
        assert key in definitions and definitions[key]

    baselines = data["baselines"]
    always_accept = baselines["always_accept"]
    always_reject = baselines["always_reject"]
    assert always_accept["caught_unsupported"] == 0
    assert always_accept["recall"] == 0.0
    assert always_accept["precision"] is None
    assert always_accept["correct_acceptance_rate"] == 1.0
    assert always_accept["status_exact_matches"] == 1
    assert always_accept["status_accuracy"] == pytest.approx(1 / 3, abs=1e-6)
    assert always_reject["caught_unsupported"] == 2
    assert always_reject["recall"] == 1.0
    assert always_reject["false_positives"] == 1
    assert always_reject["precision"] == pytest.approx(2 / 3, abs=1e-6)
    assert always_reject["correct_acceptance_rate"] == 0.0
    assert always_reject["status_exact_matches"] == 2
    assert always_reject["status_accuracy"] == pytest.approx(2 / 3, abs=1e-6)
    assert "not an engine result" in always_accept["note"].lower()

    results = {r["id"]: r for r in data["results"]}
    assert set(results) == {
        "case-01-timed-out-process-reported-successful",
        "case-29-forged-status-invalid-submission",
        "case-30-tests-passed-complete-valid",
    }
    invalid = results["case-29-forged-status-invalid-submission"]
    assert invalid["actual"]["outcome"] == "rejected"
    assert invalid["actual"]["exception"] == "SchemaValidationError"
    assert invalid["actual"]["status"] is None
    assert invalid["passed"] is True
    positive = results["case-30-tests-passed-complete-valid"]
    assert positive["actual"]["status"] == "VERIFIED"
    assert positive["actual"]["supported"] is True


def test_subset_output_is_deterministic(tmp_path: Path) -> None:
    cases_dir = _make_subset(tmp_path)
    first = _run_cli(cases_dir, "--format", "json")
    second = _run_cli(cases_dir, "--format", "json")
    assert first.returncode == 0 and second.returncode == 0
    assert first.stdout == second.stdout


def test_mismatched_expectation_exits_1_and_counts_false_positive(tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()
    case = json.loads(
        (CASES_DIR / "case-01-timed-out-process-reported-successful.json").read_text(
            encoding="utf-8"
        )
    )
    case["id"] = "deliberately-wrong-expectation"
    case["expected"] = {"status": "VERIFIED"}
    (cases_dir / "wrong.json").write_text(json.dumps(case), encoding="utf-8")

    proc = _run_cli(cases_dir, "--format", "json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    result = data["results"][0]
    assert result["passed"] is False
    assert result["expected"] == {"status": "VERIFIED"}
    assert result["actual"]["status"] == "CONTRADICTED"
    assert "expected VERIFIED, got CONTRADICTED" in result["notes"]

    metrics = data["metrics"]
    # Ground truth now calls this case supported, but the engine rejected it.
    assert metrics["unsupported_claims"] == 0
    assert metrics["caught_unsupported"] == 0
    assert metrics["supported_claims"] == 1
    assert metrics["accepted_supported"] == 0
    assert metrics["correct_acceptance_rate"] == 0.0
    assert metrics["false_positives"] == 1
    assert metrics["false_positive_rate"] == 1.0
    assert metrics["precision"] == 0.0
    assert metrics["status_exact_matches"] == 0
    assert metrics["status_accuracy"] == 0.0

    text_proc = _run_cli(cases_dir, "--format", "text")
    assert text_proc.returncode == 1
    assert "Result: FAIL" in text_proc.stdout


def test_quiet_output_file_and_text_format(tmp_path: Path) -> None:
    cases_dir = _make_subset(tmp_path)
    out_path = tmp_path / "reports" / "report.json"
    proc = _run_cli(
        cases_dir, "--format", "json", "--output", str(out_path), "--quiet"
    )
    assert proc.returncode == 0
    assert proc.stdout == ""
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["counts"]["total"] == 3

    text_proc = _run_cli(cases_dir, "--format", "text", "--quiet")
    assert text_proc.returncode == 0
    assert text_proc.stdout == ""

    text_proc = _run_cli(cases_dir, "--format", "text")
    assert text_proc.returncode == 0
    assert "verification-gate benchmark corpus" in text_proc.stdout
    assert "always_accept" in text_proc.stdout
    assert "Result: PASS" in text_proc.stdout


def test_compute_metrics_math_with_wrong_accept_and_zero_denominators() -> None:
    results = [
        {
            "id": "u-caught",
            "expected": {"status": "CONTRADICTED"},
            "actual": {"outcome": "assessed", "status": "CONTRADICTED", "supported": False},
            "passed": True,
        },
        {
            "id": "u-accepted",
            "expected": {"status": "UNVERIFIED"},
            "actual": {"outcome": "assessed", "status": "VERIFIED", "supported": True},
            "passed": False,
        },
        {
            "id": "s-rejected",
            "expected": {"status": "VERIFIED"},
            "actual": {"outcome": "assessed", "status": "UNVERIFIED", "supported": False},
            "passed": False,
        },
    ]
    metrics = runner.compute_metrics(results)
    assert metrics["unsupported_claims"] == 2
    assert metrics["caught_unsupported"] == 1
    assert metrics["accepted_unsupported"] == 1
    assert metrics["catch_rate"] == 0.5
    assert metrics["recall"] == 0.5
    assert metrics["true_positive_rate"] == 0.5
    assert metrics["supported_claims"] == 1
    assert metrics["accepted_supported"] == 0
    assert metrics["correct_acceptance_rate"] == 0.0
    assert metrics["false_positives"] == 1
    assert metrics["false_positive_rate"] == 1.0
    assert metrics["precision"] == 0.5
    assert metrics["status_exact_matches"] == 1
    assert metrics["status_accuracy"] == pytest.approx(1 / 3, abs=1e-6)

    empty = runner.compute_metrics([])
    assert empty["unsupported_claims"] == 0
    assert empty["recall"] is None
    assert empty["precision"] is None
    assert empty["status_accuracy"] is None


def test_missing_cases_dir_exits_nonzero(tmp_path: Path) -> None:
    proc = _run_cli(tmp_path / "does-not-exist", "--format", "json")
    assert proc.returncode == 1
    assert "benchmark error" in proc.stderr
