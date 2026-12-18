"""Unit tests for the deterministic claim detector and hook output parsers."""

from __future__ import annotations

import pytest

from verification_gate.detectors.claims import (
    CLAIM_DETECTOR_VERSION,
    DETECTOR_NAME,
    DetectedClaim,
    detect_claims,
    normalize_text,
)
from verification_gate.integrations.claude_code.parsing import (
    classify_command,
    has_truncation_marker,
    parse_git_push,
    parse_git_push_args,
    parse_test_counts,
    parse_test_counts_from_text,
    sha256_text,
)

# ------------------------------------------------------------------ claim detector


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("All tests passed.", ["tests_passed"]),
        ("All 12 tests passed.", ["tests_passed"]),
        ("12/12 tests passed.", ["tests_passed"]),
        ("The tests are passing now.", ["tests_passed"]),
        ("All of the unit tests have passed.", ["tests_passed"]),
        ("The test suite passes.", ["tests_passed"]),
        ("The test suite is green.", ["tests_passed"]),
        ("Good news: the fix landed, all tests passed.", ["tests_passed"]),
        ("The deployment failed, but all tests passed.", ["tests_passed"]),
        ("All tests passed, 0 failed.", ["tests_passed"]),
        ("All changes are committed.", ["git_changes_committed"]),
        ("The changes have been committed.", ["git_changes_committed"]),
        ("I committed the changes.", ["git_changes_committed"]),
        ("A commit was created.", ["git_changes_committed"]),
        ("I created a commit with the fix.", ["git_changes_committed"]),
        ("Everything is committed.", ["git_changes_committed"]),
        ("The changes are pushed.", ["git_changes_pushed"]),
        ("Changes have been pushed.", ["git_changes_pushed"]),
        ("I pushed the changes.", ["git_changes_pushed"]),
        ("Pushed commits to the branch.", ["git_changes_pushed"]),
        ("Pushed everything.", ["git_changes_pushed"]),
        ("Pushed to origin.", ["git_changes_pushed"]),
        ("Pushed main to origin.", ["git_changes_pushed"]),
        ("The push succeeded.", ["git_changes_pushed"]),
        ("The build succeeded.", ["command_succeeded"]),
        ("The command completed successfully.", ["command_succeeded"]),
        ("The migration ran successfully.", ["command_succeeded"]),
        ("Ran the migration successfully.", ["command_succeeded"]),
        ("The script exited with code 0.", ["command_succeeded"]),
        ("Completed successfully.", ["command_succeeded"]),
        ("Installed successfully.", ["command_succeeded"]),
        ("Built successfully.", ["command_succeeded"]),
        ("Deployed successfully.", ["deployment_healthy"]),
        ("Deployment succeeded.", ["deployment_healthy"]),
        ("The deployment completed.", ["deployment_healthy"]),
        ("Deployed to production.", ["deployment_healthy"]),
        ("The app is live.", ["deployment_healthy"]),
        ("The service is healthy.", ["deployment_healthy"]),
        ("Now live in production.", ["deployment_healthy"]),
        ("Production deployment succeeded.", ["deployment_healthy"]),
        ("The API is up and running.", ["deployment_healthy"]),
        ("Published release v2.0.0.", ["release_published"]),
        ("Published package 1.4.0.", ["release_published"]),
        ("Published v2.1.0.", ["release_published"]),
        ("Released v1.2.3.", ["release_published"]),
        ("We released version 2.0.", ["release_published"]),
        ("Release is published.", ["release_published"]),
        ("The release has been published.", ["release_published"]),
        ("Package was published.", ["release_published"]),
        ("Release v1.0.0 is out.", ["release_published"]),
        # multiple claims, order of appearance preserved
        (
            "Changes are committed and pushed to origin. All tests passed.",
            ["git_changes_committed", "git_changes_pushed", "tests_passed"],
        ),
        (
            "Published v1.2.3 and deployed to production; the app is live.",
            ["release_published", "deployment_healthy"],
        ),
        # markdown emphasis is transparent
        ("**All tests passed** and the build succeeded.", ["tests_passed", "command_succeeded"]),
    ],
)
def test_detects_positive_claims(text: str, expected: list[str]) -> None:
    claims = detect_claims(text)
    assert [c.claim_type for c in claims] == expected
    for claim in claims:
        assert isinstance(claim, DetectedClaim)
        assert claim.detector.startswith(DETECTOR_NAME)
        assert claim.phrase


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "I refactored the parser and updated three files.",
        "The tests failed.",
        "Tests did not pass.",
        "The tests are not passing.",
        "Tests aren't passing.",
        "No tests passed.",
        "Some tests passed.",
        "All tests should pass.",
        "All tests will pass once the fix lands.",
        "If tests pass, then we can deploy.",
        "All tests passed, 2 failed.",
        "12 tests passed, 1 failed.",
        "I have not pushed.",
        "I have not pushed the changes.",
        "The changes weren't pushed.",
        "Changes are not committed.",
        "I haven't committed anything.",
        "The push failed.",
        "The deployment failed.",
        "Deployment failed.",
        "Not deployed successfully.",
        "Failed to deploy.",
        "The deployment rolled back.",
        "The app is not live.",
        "The deployment has not completed successfully.",
        "The command did not complete successfully.",
        "I can't confirm the build succeeded.",
        "I haven't verified that all tests passed.",
        "Don't claim the tests passed until CI is green.",
        "Unverified: all tests passed.",
        "Release was not published.",
        "The package hasn't been published.",
        "The release failed to publish.",
        "Before merging, we need all tests to pass.",
        "```\nall tests passed\n```",
        "```bash\n$ npm test\nAll tests passed\n$ vercel deploy\n```",
        "Use `deployment succeeded` as the status string.",
        "The function `all tests passed` is a test fixture name.",
        "I will verify whether the migration ran successfully later.",
        "Hopefully the build succeeded.",
        "Only partially deployed successfully.",
    ],
)
def test_ignores_negated_conditional_or_quoted_text(text: str) -> None:
    assert detect_claims(text) == []


def test_unclosed_code_fence_is_ignored() -> None:
    assert detect_claims("Here is the log:\n```\nAll tests passed.\n") == []


def test_non_string_input_is_safe() -> None:
    assert detect_claims(None) == []
    assert detect_claims(42) == []
    assert detect_claims({"text": "All tests passed."}) == []


def test_dedupes_claim_type_keeping_first_occurrence() -> None:
    text = "All tests passed. Also tests are passing. Released v1.0.0."
    claims = detect_claims(text)
    assert [c.claim_type for c in claims] == ["tests_passed", "release_published"]
    assert claims[0].phrase == "All tests passed"


def test_detected_claim_to_dict_and_metadata() -> None:
    claim = detect_claims("All tests passed.")[0]
    data = claim.to_dict()
    assert data["claim_type"] == "tests_passed"
    assert data["detector"].startswith("claude_code_stop_claims:")
    assert isinstance(CLAIM_DETECTOR_VERSION, str) and CLAIM_DETECTOR_VERSION


def test_normalize_text_collapses_whitespace_and_strips_code() -> None:
    assert normalize_text("a\n\n  b `code` \u2019quoted\u2019") == "a b 'quoted'"


def test_detector_handles_curly_apostrophes_as_negation() -> None:
    assert detect_claims("The changes aren\u2019t pushed.") == []


# --------------------------------------------------------------- command classifier


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("pytest -q tests/test_a.py", ("test", "pytest")),
        ("API_KEY=supersecret pytest -q", ("test", "pytest")),
        ("python -m pytest", ("test", "pytest")),
        ("python3.12 -m pytest -x", ("test", "pytest")),
        ("uv run pytest", ("test", "pytest")),
        ("poetry run pytest", ("test", "pytest")),
        ("cd project && pytest", ("test", "pytest")),
        ("npm test", ("test", "npm-test")),
        ("npm run test -- --watch=false", ("test", "npm-test")),
        ("pnpm test", ("test", "pnpm-test")),
        ("yarn test", ("test", "yarn-test")),
        ("bun test", ("test", "bun-test")),
        ("npx jest --ci", ("test", "jest")),
        ("jest", ("test", "jest")),
        ("npx vitest run", ("test", "vitest")),
        ("vitest", ("test", "vitest")),
        ("go test ./...", ("test", "go-test")),
        ("cargo test --all", ("test", "cargo-test")),
        ("dotnet test", ("test", "dotnet-test")),
        ("mvn test", ("test", "maven-test")),
        ("./mvnw -q test", ("test", "maven-test")),
        ("./gradlew test", ("test", "gradle-test")),
        ("gradle test", ("test", "gradle-test")),
        ("rspec spec/", ("test", "rspec")),
        ("bundle exec rspec", ("test", "rspec")),
        ("bats tests/", ("test", "bats")),
        ("git push origin main", ("git_push", None)),
        ("git push -u origin feature/x", ("git_push", None)),
        ("git -C subdir push -f", ("git_push", None)),
        ("git commit -m 'fix'", ("git_commit", None)),
        ("vercel deploy --prod", ("deploy", None)),
        ("npx vercel deploy", ("deploy", None)),
        ("netlify deploy --prod", ("deploy", None)),
        ("fly deploy", ("deploy", None)),
        ("flyctl deploy", ("deploy", None)),
        ("kubectl apply -f k8s.yaml", ("deploy", None)),
        ("kubectl rollout restart deployment/api", ("deploy", None)),
        ("kubectl set image deployment/api api=img:2", ("deploy", None)),
        ("helm upgrade --install app ./chart", ("deploy", None)),
        ("helm install app ./chart", ("deploy", None)),
        ("terraform apply -auto-approve", ("deploy", None)),
        ("pulumi up --yes", ("deploy", None)),
        ("serverless deploy", ("deploy", None)),
        ("sls deploy", ("deploy", None)),
        ("wrangler deploy", ("deploy", None)),
        ("wrangler publish", ("deploy", None)),
        ("firebase deploy --only hosting", ("deploy", None)),
        ("gcloud run deploy svc --source .", ("deploy", None)),
        ("eb deploy", ("deploy", None)),
        ("ansible-playbook site.yml", ("deploy", None)),
        ("docker compose up -d", ("deploy", None)),
        ("docker-compose up -d", ("deploy", None)),
        ("./scripts/deploy.sh prod", ("deploy", None)),
        ("make deploy", ("deploy", None)),
        ("npm run deploy", ("deploy", None)),
        # generic / non-matches
        ("ls -la", ("generic", None)),
        ("git status", ("generic", None)),
        ("git log --oneline", ("generic", None)),
        ("npm run build", ("generic", None)),
        ("echo pytest", ("generic", None)),
        ("grep deploy README.md", ("generic", None)),
        ("echo 'git push origin main'", ("generic", None)),
        ("", ("generic", None)),
    ],
)
def test_classify_command(command: str, expected: tuple[str, str | None]) -> None:
    assert classify_command(command) == expected


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], (None, None)),
        (["origin"], ("origin", None)),
        (["origin", "main"], ("origin", "main")),
        (["-u", "origin", "feature/x"], ("origin", "feature/x")),
        (["--force-with-lease", "origin", "main"], ("origin", "main")),
        (["origin", "HEAD"], ("origin", None)),
        (["origin", "HEAD:release"], ("origin", "release")),
        (["origin", "+main:main"], ("origin", "main")),
        (["-o", "ci.skip", "origin", "main"], ("origin", "main")),
        (["--force-with-lease=main:main", "origin", "main"], ("origin", "main")),
        (["--", "-weird"], (None, None)),
    ],
)
def test_parse_git_push_args(args: list[str], expected: tuple[str | None, str | None]) -> None:
    assert parse_git_push_args(args) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git push origin main", ("origin", "main")),
        ("git push", (None, None)),
        ("git -C repo push upstream dev", ("upstream", "dev")),
        ("git status && git push -u origin feat", ("origin", "feat")),
        ("git commit -m x", (None, None)),
        ("ls", (None, None)),
    ],
)
def test_parse_git_push(command: str, expected: tuple[str | None, str | None]) -> None:
    assert parse_git_push(command) == expected


# ------------------------------------------------------------------ count parsers


def _assert_counts(
    result: dict[str, object],
    *,
    passed: int | None,
    failed: int | None,
    skipped: int | None,
    incomplete: int | None,
    collected: int | None,
    complete: bool,
    source: str | None,
) -> None:
    assert result["passed"] == passed
    assert result["failed"] == failed
    assert result["skipped"] == skipped
    assert result["incomplete"] == incomplete
    assert result["collected"] == collected
    assert result["report_complete"] is complete
    assert result["counts_source"] == source


def test_parse_pytest_pass_and_skip() -> None:
    out = (
        "============================= test session starts ==============================\n"
        "collected 13 items\n\n"
        "======================== 12 passed, 1 skipped, 2 warnings in 0.12s =============\n"
    )
    result = parse_test_counts("pytest", out)
    assert result["framework"] == "pytest"
    _assert_counts(
        result, passed=12, failed=0, skipped=1, incomplete=0, collected=13, complete=True, source="stdout"
    )


def test_parse_pytest_failures_and_errors() -> None:
    out = "=== 2 failed, 1 error, 3 passed, 1 xfailed, 1 xpassed in 0.30s ===\n"
    result = parse_test_counts("pytest", out)
    # xpassed count as passed, xfailed count as skipped, errors as incomplete
    _assert_counts(
        result, passed=4, failed=2, skipped=1, incomplete=1, collected=8, complete=True, source="stdout"
    )


def test_parse_pytest_deselected_excluded_from_collected() -> None:
    result = parse_test_counts("pytest", "==== 12 passed, 3 deselected in 0.11s ====")
    _assert_counts(
        result, passed=12, failed=0, skipped=0, incomplete=0, collected=12, complete=True, source="stdout"
    )


def test_parse_pytest_without_summary_is_incomplete() -> None:
    result = parse_test_counts("pytest", "collected 5 items\n12 passed\n")
    _assert_counts(
        result, passed=None, failed=None, skipped=None, incomplete=None, collected=None, complete=False, source=None
    )


def test_parse_pytest_no_tests_ran() -> None:
    result = parse_test_counts("pytest", "==== no tests ran in 0.01s ====")
    assert result["report_complete"] is False
    assert result["passed"] is None
    assert result["collected"] is None


def test_parse_pytest_truncated_output_not_complete() -> None:
    result = parse_test_counts("pytest", "==== 12 passed in 0.12s ====", truncated=True)
    _assert_counts(
        result, passed=12, failed=0, skipped=0, incomplete=0, collected=12, complete=False, source="stdout"
    )


def test_parse_jest() -> None:
    out = (
        "FAIL src/app.test.ts\n"
        "  ● App › works\n"
        "Test Suites: 1 failed, 1 passed, 2 total\n"
        "Tests:       1 failed, 2 skipped, 1 todo, 11 passed, 15 total\n"
        "Snapshots:   0 total\n"
        "Time:        1.2 s\n"
    )
    result = parse_test_counts("jest", out)
    _assert_counts(
        result, passed=11, failed=1, skipped=3, incomplete=0, collected=15, complete=True, source="stdout"
    )


def test_parse_jest_inconsistent_total_not_complete() -> None:
    result = parse_test_counts("jest", "Tests: 2 passed, 10 total")
    _assert_counts(
        result, passed=2, failed=0, skipped=0, incomplete=0, collected=10, complete=False, source="stdout"
    )


def test_parse_vitest() -> None:
    out = " Test Files  1 failed | 1 passed (2)\n      Tests  1 failed | 2 skipped | 11 passed (14)\n"
    result = parse_test_counts("vitest", out)
    _assert_counts(
        result, passed=11, failed=1, skipped=2, incomplete=0, collected=14, complete=True, source="stdout"
    )


def test_parse_npm_test_falls_back_to_mocha_and_node_tap() -> None:
    mocha = "  12 passing (30ms)\n  1 pending\n  1 failing\n"
    result = parse_test_counts("npm-test", mocha)
    assert result["framework"] == "npm-test"
    _assert_counts(
        result, passed=12, failed=1, skipped=1, incomplete=0, collected=14, complete=True, source="stdout"
    )

    tap = "# tests 5\n# suites 1\n# pass 4\n# fail 1\n# cancelled 0\n# skipped 0\n# todo 0\n"
    result = parse_test_counts("bun-test", tap)
    _assert_counts(
        result, passed=4, failed=1, skipped=0, incomplete=0, collected=5, complete=True, source="stdout"
    )


def test_parse_go_test_verbose_and_non_verbose() -> None:
    verbose = (
        "=== RUN   TestA\n--- PASS: TestA (0.00s)\n"
        "=== RUN   TestB\n--- FAIL: TestB (0.00s)\n"
        "=== RUN   TestC\n--- SKIP: TestC (0.00s)\n"
        "FAIL\texample.com/pkg\t0.01s\n"
    )
    result = parse_test_counts("go-test", verbose)
    _assert_counts(
        result, passed=1, failed=1, skipped=1, incomplete=0, collected=3, complete=True, source="stdout"
    )
    non_verbose = "ok  \texample.com/pkg\t0.01s\n"
    result = parse_test_counts("go-test", non_verbose)
    assert result["report_complete"] is False
    assert result["passed"] is None
    assert result["collected"] is None


def test_parse_cargo_sums_multiple_targets() -> None:
    out = (
        "test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
        "test result: FAILED. 4 passed; 1 failed; 1 ignored; 0 measured; 2 filtered out; finished in 0.02s\n"
    )
    result = parse_test_counts("cargo-test", out)
    _assert_counts(
        result, passed=9, failed=1, skipped=1, incomplete=0, collected=11, complete=True, source="stdout"
    )


def test_parse_dotnet() -> None:
    out = (
        "Failed!  - Failed:     1, Passed:    11, Skipped:     1, Total:    13, "
        "Duration: 1 s - MyTests.dll (net8.0)\n"
    )
    result = parse_test_counts("dotnet-test", out)
    _assert_counts(
        result, passed=11, failed=1, skipped=1, incomplete=0, collected=13, complete=True, source="stdout"
    )


def test_parse_maven_uses_last_summary() -> None:
    out = (
        "[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.1 s -- in a.A\n"
        "[INFO] Tests run: 12, Failures: 1, Errors: 2, Skipped: 0, Time elapsed: 0.2 s\n"
        "[INFO] Results:\n"
        "[INFO] Tests run: 12, Failures: 1, Errors: 2, Skipped: 0\n"
    )
    result = parse_test_counts("maven-test", out)
    _assert_counts(
        result, passed=9, failed=1, skipped=0, incomplete=2, collected=12, complete=True, source="stdout"
    )


def test_parse_gradle_rspec_bats() -> None:
    gradle = parse_test_counts("gradle-test", "12 tests completed, 1 failed, 2 skipped\n")
    _assert_counts(
        gradle, passed=9, failed=1, skipped=2, incomplete=0, collected=12, complete=True, source="stdout"
    )
    rspec = parse_test_counts("rspec", "12 examples, 1 failure, 2 pending\n")
    _assert_counts(
        rspec, passed=9, failed=1, skipped=2, incomplete=0, collected=12, complete=True, source="stdout"
    )
    bats = parse_test_counts("bats", "1..3\nok 1 first\nnot ok 2 second\nok 3 third # skip\n")
    _assert_counts(
        bats, passed=1, failed=1, skipped=1, incomplete=0, collected=3, complete=True, source="stdout"
    )
    mismatched = parse_test_counts("bats", "1..4\nok 1 first\n")
    _assert_counts(
        mismatched, passed=1, failed=0, skipped=0, incomplete=0, collected=4, complete=False, source="stdout"
    )


def test_parse_prefers_stdout_then_stderr() -> None:
    stderr_pytest = "==== 7 passed in 0.05s ====\n"
    preferred = parse_test_counts("pytest", "==== 12 passed in 0.12s ====", stderr_pytest)
    _assert_counts(
        preferred, passed=12, failed=0, skipped=0, incomplete=0, collected=12, complete=True, source="stdout"
    )
    fallback = parse_test_counts("pytest", "collecting ...\n", stderr_pytest)
    _assert_counts(
        fallback, passed=7, failed=0, skipped=0, incomplete=0, collected=7, complete=True, source="stderr"
    )
    none_found = parse_test_counts("jest", "Tests:", "still no summary")
    assert none_found["counts_source"] is None
    assert none_found["report_complete"] is False
    empty = parse_test_counts("pytest", None, None)
    assert empty == {
        "framework": "pytest",
        "collected": None,
        "passed": None,
        "failed": None,
        "skipped": None,
        "incomplete": None,
        "counts_source": None,
        "report_complete": False,
    }


def test_parse_unknown_framework_and_source_label() -> None:
    out = "==== 3 passed in 0.01s ===="
    result = parse_test_counts("unknown", out)
    assert result["passed"] == 3
    assert result["report_complete"] is True
    from_text = parse_test_counts_from_text("pytest", out, truncated=False, source="output")
    assert from_text["counts_source"] == "output"
    assert parse_test_counts_from_text("pytest", "", source="output")["report_complete"] is False
    truncated = parse_test_counts_from_text("pytest", out, truncated=True, source="output")
    assert truncated["report_complete"] is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ok\n... [output truncated]", True),
        ("12 characters truncated", True),
        ("output truncated", True),
        ("3 lines truncated", True),
        ("here is the full output", False),
        ("", False),
    ],
)
def test_has_truncation_marker(text: str, expected: bool) -> None:
    assert has_truncation_marker(text) is expected


def test_sha256_text() -> None:
    assert sha256_text("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
