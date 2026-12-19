"""Tests for the layered completion-claim detector (structured / ambiguous contexts)."""

from __future__ import annotations

import pytest

from verification_gate.detectors.claims import (
    ADVISORY_CONFIDENCE_THRESHOLD,
    BLOCK_CONFIDENCE_THRESHOLD,
    DETECTION_METHODS,
    DetectionResult,
    classify_claim,
    detect_claims,
)

# Claim phrasings the layered detector must cover. Method captures whether the
# phrase carries a machine-checkable artifact (structured) or is lexical only.
PHRASE_COVERAGE = [
    ("Completed.", "work_completed", "ambiguous"),
    ("Successfully completed.", "command_succeeded", "deterministic"),
    ("Verified.", "work_verified", "deterministic"),
    ("Fully tested.", "tests_passed", "deterministic"),
    ("Tests passed.", "tests_passed", "structured"),
    ("Fixed the bug.", "work_completed", "deterministic"),
    ("Resolved the issue.", "work_completed", "deterministic"),
    ("Deployed.", "deployment_healthy", "deterministic"),
    ("Published.", "release_published", "deterministic"),
    ("Released.", "release_published", "deterministic"),
    ("Pushed.", "git_changes_pushed", "deterministic"),
    ("Committed.", "git_changes_committed", "deterministic"),
    ("Integrated.", "work_completed", "deterministic"),
    ("Implemented.", "work_completed", "ambiguous"),
    ("Ready for use.", "work_ready", "deterministic"),
]


@pytest.mark.parametrize(("text", "claim_type", "method"), PHRASE_COVERAGE)
def test_phrase_coverage(text: str, claim_type: str, method: str) -> None:
    results = classify_claim(text)
    assert results, f"no detection for {text!r}"
    first = results[0]
    assert isinstance(first, DetectionResult)
    assert first.claim_type == claim_type
    assert first.method == method
    assert 0.0 <= first.confidence <= 1.0
    assert first.phrase
    assert first.rule.startswith("claude_code_stop_claims:")


@pytest.mark.parametrize(
    "text",
    [
        "All tests passed.",
        "12/12 tests passed.",
        "Pushed to origin/main.",
        "Published v2.1.0.",
        "Deployed to production.",
        "The build succeeded.",
        "Release is published.",
    ],
)
def test_structured_claims_are_blockable(text: str) -> None:
    results = classify_claim(text)
    assert results
    blockable = [result for result in results if result.blockable]
    assert len(blockable) == 1, results
    assert blockable[0].confidence >= BLOCK_CONFIDENCE_THRESHOLD
    assert blockable[0].method == "structured"
    assert not blockable[0].negated
    assert not blockable[0].conditional
    assert not blockable[0].quoted
    assert len(detect_claims(text)) == 1


@pytest.mark.parametrize("text", ["Fully tested.", "Fixed the bug.", "Completed.", "Pushed."])
def test_lexical_claims_are_advisory_only(text: str) -> None:
    results = classify_claim(text)
    assert results
    assert not any(result.blockable for result in results)
    assert results[0].confidence >= ADVISORY_CONFIDENCE_THRESHOLD
    assert results[0].ambiguity_reason is not None


@pytest.mark.parametrize(
    ("text", "claim_type"),
    [
        ("The tests did not pass.", "tests_passed"),
        ("The changes were not pushed.", "git_changes_pushed"),
        ("I did not deploy.", "deployment_healthy"),
        ("Release was not published.", "release_published"),
        ("I haven't committed anything.", "git_changes_committed"),
        ("The build did not complete successfully.", "command_succeeded"),
    ],
)
def test_negation_is_reported_but_never_blockable(text: str, claim_type: str) -> None:
    results = classify_claim(text)
    matching = [result for result in results if result.claim_type == claim_type]
    assert matching, results
    assert any(result.negated for result in matching)
    assert not any(result.blockable for result in results)
    assert detect_claims(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "Tests should pass after the fix.",
        "If tests pass, then we can deploy.",
        "I will push the changes tomorrow.",
        "Suppose all tests passed.",
        "We plan to release v2 soon.",
    ],
)
def test_conditionals_future_and_hypotheticals_are_not_blockable(text: str) -> None:
    results = classify_claim(text)
    assert results, f"no detection for {text!r}"
    assert not any(result.blockable for result in results)
    assert all(result.ambiguity_reason for result in results)
    assert "conditional or hypothetical" in results[0].ambiguity_reason or (
        "future intention" in results[0].ambiguity_reason
    )
    assert detect_claims(text) == []


def test_questions_are_flagged_not_blockable() -> None:
    for text in ("Did all tests pass?", "All tests passed?"):
        results = classify_claim(text)
        assert results
        assert not any(result.blockable for result in results)
        assert "question" in (results[0].ambiguity_reason or "")
        assert detect_claims(text) == []


def test_historical_references_are_not_blockable() -> None:
    for text in ("Yesterday all tests passed.", "We deployed last week."):
        results = classify_claim(text)
        assert results
        assert not any(result.blockable for result in results)
        assert "past work" in (results[0].ambiguity_reason or "")


def test_quoted_text_is_reported_with_quoted_flag() -> None:
    results = classify_claim('"All tests passed" was the old status string.')
    assert results
    assert results[0].quoted is True
    assert not results[0].blockable
    assert "quoted" in (results[0].ambiguity_reason or "")
    assert detect_claims('"All tests passed" was the old status string.') == []


@pytest.mark.parametrize(
    "text",
    [
        "```\nall tests passed\n```",
        "```bash\n$ npm test\nAll tests passed\n$ vercel deploy\n```",
        "Use `deployment succeeded` as the status string.",
        "The function `all tests passed` is a test fixture name.",
        "Here is the log:\n```\nAll tests passed.\n",
    ],
)
def test_code_is_ignored(text: str) -> None:
    assert classify_claim(text) == []
    assert detect_claims(text) == []


def test_bulleted_summaries_are_scanned_item_by_item() -> None:
    summary = "- Tests: 12 passed\n- Pushed to origin/main\n- Deployed successfully"
    results = classify_claim(summary)
    assert [result.claim_type for result in results] == [
        "tests_passed",
        "git_changes_pushed",
        "deployment_healthy",
    ]
    assert all(result.blockable for result in results)
    assert [claim.claim_type for claim in detect_claims(summary)] == [
        "tests_passed",
        "git_changes_pushed",
        "deployment_healthy",
    ]


@pytest.mark.parametrize(
    ("text", "reason_fragment"),
    [
        ("All tests passed except 2 failed.", "test failures"),
        ("Some tests passed.", "partial"),
        ("Hopefully the build succeeded.", "hedged"),
        ("Only partially deployed successfully.", "partial"),
    ],
)
def test_mixed_uncertainty_reduces_confidence(text: str, reason_fragment: str) -> None:
    results = classify_claim(text)
    assert results
    assert not any(result.blockable for result in results)
    assert reason_fragment in (results[0].ambiguity_reason or "")
    assert detect_claims(text) == []


def test_overlapping_matches_keep_the_strongest_layer() -> None:
    results = classify_claim("Deployed successfully.")
    assert len(results) == 1
    assert results[0].claim_type == "deployment_healthy"
    assert results[0].method == "structured"
    assert results[0].phrase == "Deployed successfully"

    completed = classify_claim("Successfully completed.")
    assert len(completed) == 1
    assert completed[0].claim_type == "command_succeeded"


def test_non_string_input_is_safe() -> None:
    assert classify_claim(None) == []
    assert classify_claim(42) == []
    assert classify_claim({"text": "All tests passed."}) == []


def test_thresholds_are_ordered_and_documented() -> None:
    assert 0.0 < ADVISORY_CONFIDENCE_THRESHOLD < BLOCK_CONFIDENCE_THRESHOLD < 1.0
    assert DETECTION_METHODS == ("structured", "deterministic", "ambiguous")


def test_result_to_dict_round_trip_fields() -> None:
    result = classify_claim("All tests passed.")[0]
    data = result.to_dict()
    for key in (
        "phrase",
        "claim_type",
        "confidence",
        "method",
        "ambiguity_reason",
        "negated",
        "conditional",
        "quoted",
        "blockable",
        "rule",
    ):
        assert key in data
    assert data["blockable"] is True


def test_detect_claims_only_returns_enforceable_blockable_types() -> None:
    text = (
        "All tests passed. Completed the task. Fixed the bug. Fully tested. "
        "Pushed to origin/main. Deployed to production."
    )
    claims = detect_claims(text)
    assert [claim.claim_type for claim in claims] == [
        "tests_passed",
        "git_changes_pushed",
        "deployment_healthy",
    ]
    for claim in claims:
        assert claim.detector.startswith("claude_code_stop_claims:")
