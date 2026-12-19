"""Tests for the TOML policy loader, fingerprints and task-scoped verification."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from verification_gate import EvidenceStore, VerificationEngine
from verification_gate.policy import (
    Policy,
    PolicyError,
    load_policy,
    parse_policy,
    policy_fingerprint,
)
from verification_gate.tasks import (
    TaskError,
    TaskExistsError,
    TaskNotCompleteError,
    TaskStore,
    add_evidence_ref,
    begin_task,
    complete_task,
    evaluate_task,
    register_requirements,
)

VALID_POLICY = """
schema_version = "1.0"

[project]
name = "verification-gate"
root = "."

[verification]
mode = "strict"

[requirements]
required_claims = [
  { claim_type = "tests_passed", params = { command = "pytest -q" } },
  { claim_type = "git_changes_pushed", params = { remote = "origin", branch = "main" } },
]
required_test_commands = ["pytest -q"]
protected_paths = ["src/**", "tests/**"]
required_branch = "main"
remote = "origin"
environments = ["production"]
health_urls = ["https://app.example.test/health"]
release_registries = ["pypi"]
max_evidence_age_seconds = 3600

[task_requirements]
required_claims = [
  { claim_type = "tests_passed", params = { command = "pytest -q tests/test_a.py" } },
]
max_evidence_age_seconds = 600
"""

VALID_POLICY_REORDERED = """
schema_version = "1.0"

[requirements]
required_claims = [
  { claim_type = "tests_passed", params = { command = "pytest -q" } },
  { claim_type = "git_changes_pushed", params = { remote = "origin", branch = "main" } },
]
required_test_commands = ["pytest -q"]
protected_paths = ["src/**", "tests/**"]
required_branch = "main"
remote = "origin"
environments = ["production"]
health_urls = ["https://app.example.test/health"]
release_registries = ["pypi"]
max_evidence_age_seconds = 3600

[verification]
mode = "strict"

[task_requirements]
required_claims = [
  { claim_type = "tests_passed", params = { command = "pytest -q tests/test_a.py" } },
]
max_evidence_age_seconds = 600

[project]
name = "verification-gate"
root = "."
"""


def write_policy(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "verification-gate.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_valid_policy(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))
    assert isinstance(policy, Policy)
    assert policy.schema_version == "1.0"
    assert policy.project_name == "verification-gate"
    assert policy.project_root == "."
    assert policy.mode == "strict"
    assert policy.is_strict
    requirements = policy.requirements
    assert len(requirements.required_claims) == 2
    assert requirements.required_claims[0].claim_type == "tests_passed"
    assert requirements.required_claims[0].params == {"command": "pytest -q"}
    assert requirements.required_test_commands == ("pytest -q",)
    assert requirements.protected_paths == ("src/**", "tests/**")
    assert requirements.required_branch == "main"
    assert requirements.remote == "origin"
    assert requirements.environments == ("production",)
    assert requirements.health_urls == ("https://app.example.test/health",)
    assert requirements.release_registries == ("pypi",)
    assert requirements.max_evidence_age_seconds == 3600
    assert len(policy.task_requirements.required_claims) == 1
    assert policy.task_requirements.max_evidence_age_seconds == 600


def test_policy_defaults(tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, 'schema_version = "1.0"\n[project]\nname = "demo"\n'))
    assert policy.project_root == "."
    assert policy.mode == "advisory"
    assert not policy.is_strict
    assert policy.requirements.is_empty
    assert policy.task_requirements.is_empty


def test_required_test_commands_materialise_as_claims() -> None:
    policy = parse_policy(
        {
            "schema_version": "1.0",
            "project": {"name": "demo"},
            "requirements": {"required_test_commands": ["pytest -q", "pytest tests/unit"]},
        }
    )
    claims = policy.requirements.as_claim_requirements()
    assert [claim.claim_type for claim in claims] == ["tests_passed", "tests_passed"]
    assert [claim.params["command"] for claim in claims] == ["pytest -q", "pytest tests/unit"]


def test_fingerprint_is_stable_and_formatting_independent(tmp_path: Path) -> None:
    first = load_policy(write_policy(tmp_path, VALID_POLICY))
    again = load_policy(write_policy(tmp_path, VALID_POLICY))
    reordered = load_policy(write_policy(tmp_path, VALID_POLICY_REORDERED))
    fingerprint = policy_fingerprint(first)
    assert len(fingerprint) == 64
    assert set(fingerprint) <= set("0123456789abcdef")
    assert policy_fingerprint(again) == fingerprint
    assert policy_fingerprint(reordered) == fingerprint


def test_fingerprint_detects_tampering(tmp_path: Path) -> None:
    original = load_policy(write_policy(tmp_path, VALID_POLICY))
    tampered = load_policy(write_policy(tmp_path, VALID_POLICY.replace('mode = "strict"', 'mode = "advisory"')))
    assert policy_fingerprint(original) != policy_fingerprint(tampered)

    broadened = load_policy(
        write_policy(tmp_path, VALID_POLICY.replace('"pytest -q tests/test_a.py"', '"pytest -q"'))
    )
    assert policy_fingerprint(original) != policy_fingerprint(broadened)


INVALID_POLICIES = [
    ("missing schema_version", '[project]\nname = "demo"\n'),
    ("wrong schema_version", 'schema_version = "2.0"\n[project]\nname = "demo"\n'),
    ("missing project table", 'schema_version = "1.0"\n'),
    ("missing project name", 'schema_version = "1.0"\n[project]\nroot = "."\n'),
    ("unknown top-level key", 'schema_version = "1.0"\nfoo = 1\n[project]\nname = "demo"\n'),
    ("unknown project key", 'schema_version = "1.0"\n[project]\nname = "demo"\ncolour = "red"\n'),
    (
        "unknown requirements key",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[requirements]\nbogus = []\n',
    ),
    (
        "unknown verification key",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[verification]\nmode = "strict"\nextra = true\n',
    ),
    (
        "invalid mode",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[verification]\nmode = "blocking"\n',
    ),
    (
        "unknown claim type",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nrequired_claims = [{ claim_type = "everything_works" }]\n',
    ),
    (
        "unknown claim parameter",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nrequired_claims = [{ claim_type = "tests_passed", params = { bogus = 1 } }]\n',
    ),
    (
        "invalid parameter type",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nrequired_claims = [{ claim_type = "tests_passed", params = { command = 5 } }]\n',
    ),
    (
        "max evidence age out of range",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[requirements]\nmax_evidence_age_seconds = 0\n',
    ),
    (
        "health url with credentials",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nhealth_urls = ["https://user:pass@app.example.test/health"]\n',
    ),
    (
        "non-http health url",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nhealth_urls = ["ftp://app.example.test/health"]\n',
    ),
    (
        "invalid branch",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[requirements]\nrequired_branch = "../main"\n',
    ),
    (
        "absolute protected path",
        'schema_version = "1.0"\n[project]\nname = "demo"\n[requirements]\nprotected_paths = ["/etc/passwd"]\n',
    ),
    (
        "protected path traversal",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nprotected_paths = ["src/../../etc/passwd"]\n',
    ),
    (
        "required_claims not an array",
        'schema_version = "1.0"\n[project]\nname = "demo"\n'
        '[requirements]\nrequired_claims = "tests_passed"\n',
    ),
    ("malformed toml", 'schema_version = "1.0"\n[project\nname = "demo"\n'),
]


@pytest.mark.parametrize(("case", "text"), INVALID_POLICIES)
def test_invalid_policies_are_rejected(tmp_path: Path, case: str, text: str) -> None:
    with pytest.raises(PolicyError):
        load_policy(write_policy(tmp_path, text))


def test_missing_policy_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        load_policy(tmp_path / "absent.toml")


def test_parse_policy_rejects_non_mapping() -> None:
    with pytest.raises(PolicyError):
        parse_policy([])  # type: ignore[arg-type]


# --------------------------------------------------------------- task lifecycle


def run_details(command: str = "pytest -q", **overrides: Any) -> dict[str, Any]:
    details: dict[str, Any] = {
        "command": command,
        "framework": "pytest",
        "completion": "completed",
        "exit_code": 0,
        "report_complete": True,
        "collected": 5,
        "passed": 5,
        "failed": 0,
        "skipped": 0,
        "incomplete": 0,
    }
    details.update(overrides)
    return details


def record_test_run(project: SimpleNamespace, command: str = "pytest -q", **overrides: Any) -> dict[str, Any]:
    return project.store.append(
        type="test_run",
        details=run_details(command, **overrides),
        provenance="observed_tool_result",
        origin="test",
        observed_at=datetime.now(UTC) - timedelta(seconds=5),
    )


@pytest.fixture
def project(tmp_path: Path) -> SimpleNamespace:
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    store = EvidenceStore(state_dir=state, project_root=root)
    engine = VerificationEngine(store, root=root)
    return SimpleNamespace(root=root, state=state, store=store, engine=engine)


REQUIREMENTS = [{"claim_type": "tests_passed", "params": {"command": "pytest -q"}}]


def begin(project: SimpleNamespace, task_id: str, requirements: Any, fingerprint: str) -> dict[str, Any]:
    return begin_task(
        task_id,
        requirements,
        fingerprint,
        state_dir=project.state,
        project_root=project.root,
    )


def test_task_begin_register_and_persist(project: SimpleNamespace) -> None:
    fingerprint = "a" * 64
    record = begin(project, "task-1", REQUIREMENTS, fingerprint)
    assert record["status"] == "open"
    assert record["policy_fingerprint"] == fingerprint
    assert len(record["requirements"]) == 1
    assert record["evidence_refs"] == []
    assert record["created_at"] and record["completed_at"] is None

    store = TaskStore(state_dir=project.state, project_root=project.root)
    persisted = store.get_task("task-1")
    assert persisted is not None
    assert persisted["requirements"] == record["requirements"]

    merged = register_requirements(
        "task-1",
        [{"claim_type": "git_changes_pushed", "params": {"remote": "origin", "branch": "main"}}],
        state_dir=project.state,
        project_root=project.root,
    )
    assert len(merged["requirements"]) == 2
    again = register_requirements(
        "task-1",
        [{"claim_type": "git_changes_pushed", "params": {"remote": "origin", "branch": "main"}}],
        state_dir=project.state,
        project_root=project.root,
    )
    assert len(again["requirements"]) == 2
    assert [task["task_id"] for task in store.list_tasks()] == ["task-1"]
    summary = store.summary()
    assert summary["total_tasks"] == 1
    assert summary["total_requirements"] == 2
    assert summary["latest_updated_at"]


def test_task_requirement_accepts_mcp_parameters_field(project: SimpleNamespace) -> None:
    record = begin(
        project,
        "task-mcp",
        [
            {
                "claim_type": "file_exists",
                "parameters": {"path": "hello.txt"},
                "description": "the file exists",
            }
        ],
        "3" * 64,
    )
    item = record["requirements"][0]
    assert item["params"] == {"path": "hello.txt"}
    assert item["description"] == "the file exists"
    assert re.fullmatch(r"req_[0-9a-f]{16}", item["requirement_id"])
    with pytest.raises(TaskError):
        begin(
            project,
            "task-mcp-2",
            [{"claim_type": "file_exists", "params": {}, "parameters": {"path": "hello.txt"}}],
            "4" * 64,
        )
    with pytest.raises(TaskError):
        begin(
            project,
            "task-mcp-3",
            [{"claim_type": "file_exists", "params": {"path": "hello.txt"}, "expected": "x"}],
            "5" * 64,
        )


def test_missing_evidence_yields_incomplete_task(project: SimpleNamespace) -> None:
    begin(project, "task-2", REQUIREMENTS, "b" * 64)
    evaluation = evaluate_task(
        "task-2", project.engine, state_dir=project.state, project_root=project.root
    )
    assert evaluation["status"] == "incomplete"
    assert evaluation["satisfied"] == 0
    assert evaluation["requirements"][0]["status"] == "missing"
    assert evaluation["missing"] == [evaluation["requirements"][0]["requirement_id"]]
    with pytest.raises(TaskNotCompleteError):
        complete_task("task-2", project.engine, state_dir=project.state, project_root=project.root)
    store = TaskStore(state_dir=project.state, project_root=project.root)
    assert store.get_task("task-2")["status"] == "open"


def test_evidence_satisfies_requirement_and_completes(project: SimpleNamespace) -> None:
    begin(project, "task-3", REQUIREMENTS, "c" * 64)
    evidence = record_test_run(project)
    task = add_evidence_ref(
        "task-3", evidence["evidence_id"], state_dir=project.state, project_root=project.root
    )
    assert task["evidence_refs"] == [{"evidence_ref": evidence["evidence_id"], "requirement_id": None}]

    evaluation = evaluate_task(
        "task-3", project.engine, state_dir=project.state, project_root=project.root
    )
    assert evaluation["status"] == "complete"
    assert evaluation["satisfied"] == 1
    assert evaluation["requirements"][0]["status"] == "satisfied"
    assert evaluation["requirements"][0]["assessment_status"] == "VERIFIED"
    assert evaluation["missing"] == []

    completed = complete_task(
        "task-3", project.engine, state_dir=project.state, project_root=project.root
    )
    assert completed["completed_at"]
    assert TaskStore(state_dir=project.state, project_root=project.root).get_task("task-3")["status"] == (
        "completed"
    )
    with pytest.raises(TaskError):
        add_evidence_ref(
            "task-3", evidence["evidence_id"], state_dir=project.state, project_root=project.root
        )


def test_narrower_evidence_cannot_satisfy_broader_requirement(project: SimpleNamespace) -> None:
    begin(project, "task-4", REQUIREMENTS, "d" * 64)
    narrow = record_test_run(project, command="pytest -q tests/test_a.py")
    add_evidence_ref("task-4", narrow["evidence_id"], state_dir=project.state, project_root=project.root)
    evaluation = evaluate_task(
        "task-4", project.engine, state_dir=project.state, project_root=project.root
    )
    assert evaluation["status"] == "incomplete"
    assert evaluation["requirements"][0]["status"] != "satisfied"
    with pytest.raises(TaskNotCompleteError):
        complete_task("task-4", project.engine, state_dir=project.state, project_root=project.root)


def test_requirements_and_evidence_stay_separate(project: SimpleNamespace) -> None:
    begin(project, "task-5", REQUIREMENTS, "e" * 64)
    evidence = record_test_run(project)
    before = TaskStore(state_dir=project.state, project_root=project.root).get_task("task-5")
    assert before is not None
    requirements_before = before["requirements"]
    add_evidence_ref("task-5", evidence["evidence_id"], state_dir=project.state, project_root=project.root)
    after = TaskStore(state_dir=project.state, project_root=project.root).get_task("task-5")
    assert after is not None
    assert after["requirements"] == requirements_before
    assert after["evidence_refs"] != requirements_before
    assert all("evidence_id" not in item for item in after["requirements"])


def test_policy_fingerprint_mismatch_blocks_completion(project: SimpleNamespace, tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))
    tampered = load_policy(write_policy(tmp_path, VALID_POLICY.replace('mode = "strict"', 'mode = "advisory"')))
    begin(project, "task-6", policy.task_requirements, policy_fingerprint(policy))

    evaluation = evaluate_task(
        "task-6",
        project.engine,
        policy=tampered,
        state_dir=project.state,
        project_root=project.root,
    )
    assert evaluation["status"] == "policy_mismatch"
    assert evaluation["requirements"][0]["status"] == "policy_mismatch"
    with pytest.raises(TaskNotCompleteError) as excinfo:
        complete_task(
            "task-6",
            project.engine,
            policy=tampered,
            state_dir=project.state,
            project_root=project.root,
        )
    assert excinfo.value.evaluation["status"] == "policy_mismatch"


def test_task_scoped_policy_requirements_are_evaluated(project: SimpleNamespace, tmp_path: Path) -> None:
    policy = load_policy(write_policy(tmp_path, VALID_POLICY))
    begin(project, "task-7", policy.task_requirements, policy_fingerprint(policy))
    evidence = record_test_run(project, command="pytest -q tests/test_a.py")
    add_evidence_ref("task-7", evidence["evidence_id"], state_dir=project.state, project_root=project.root)
    evaluation = evaluate_task(
        "task-7",
        project.engine,
        policy=policy,
        state_dir=project.state,
        project_root=project.root,
    )
    assert evaluation["status"] == "complete"
    assert evaluation["policy_fingerprint"] == policy_fingerprint(policy)


def test_invalid_task_inputs_are_rejected(project: SimpleNamespace) -> None:
    with pytest.raises(TaskError):
        begin(project, "../escape", REQUIREMENTS, "f" * 64)
    with pytest.raises(TaskError):
        begin(project, "task-8", REQUIREMENTS, "not-a-fingerprint")
    begin(project, "task-8", REQUIREMENTS, "1" * 64)
    with pytest.raises(TaskExistsError):
        begin(project, "task-8", REQUIREMENTS, "1" * 64)
    with pytest.raises(TaskError):
        add_evidence_ref("task-8", "not-an-evidence-ref", state_dir=project.state, project_root=project.root)
    with pytest.raises(TaskError):
        register_requirements(
            "task-8",
            [{"claim_type": "tests_passed", "params": {"command": "pytest -q"}, "bogus": 1}],
            state_dir=project.state,
            project_root=project.root,
        )
    with pytest.raises(TaskError):
        register_requirements(
            "task-8",
            [{"claim_type": "command_succeeded", "params": {"command": "API_KEY=supersecret pytest -q"}}],
            state_dir=project.state,
            project_root=project.root,
        )


def test_duplicate_requirement_id_with_different_content_is_rejected(project: SimpleNamespace) -> None:
    begin(project, "task-9", REQUIREMENTS, "2" * 64)
    with pytest.raises(TaskError):
        register_requirements(
            "task-9",
            [
                {
                    "requirement_id": "req_custom",
                    "claim_type": "tests_passed",
                    "params": {"command": "pytest -q"},
                },
                {
                    "requirement_id": "req_custom",
                    "claim_type": "tests_passed",
                    "params": {"command": "pytest tests/unit"},
                },
            ],
            state_dir=project.state,
            project_root=project.root,
        )
