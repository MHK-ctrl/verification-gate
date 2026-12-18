"""Narrow, deterministic completion-claim detector for assistant prose.

Used by the Claude Code ``Stop`` / ``SubagentStop`` hook adapter to find claims in
``last_assistant_message`` before asking the engine whether recorded evidence supports
them. This is deliberately a *pattern* detector, not a language model:

* High precision over recall. A missed claim is merely not enforced; a false positive
  would spuriously block a neutral summary, so patterns require completion wording and
  are rejected when negated, conditional or quantified inside the same clause.
* Fenced code blocks and inline code spans are stripped first, so test output or
  documentation quoted by the assistant is never treated as a claim.
* Only the claim types with hook-relevant evidence are detected:
  ``tests_passed``, ``git_changes_committed``, ``git_changes_pushed``,
  ``command_succeeded``, ``deployment_healthy`` and ``release_published``.
* Limitations: paraphrases ("the suite is green" is only recognised in the fixed
  "test suite is green" form), pronouns ("it worked"), other languages, claims split
  across sentences, and implications (e.g. "shipped v2" without the word
  "published"/"released") are not detected. Sarcasm/irony is not detected. Detection
  is best-effort and never a substitute for the engine's evidence evaluation.
* Negation/condition cues are only inspected in the clause prefix (at most 64 chars
  before the match, cut at punctuation or contrast conjunctions). Phrases such as
  "if tests pass" or "not deployed successfully" are therefore ignored, while
  "the fix landed, all tests passed" is still detected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

DETECTOR_NAME = "claude_code_stop_claims"
CLAIM_DETECTOR_VERSION = "1.0.0"
_MAX_TEXT_CHARS = 200_000

_FENCED_BLOCK = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]+`")
_WHITESPACE = re.compile(r"\s+")

_CLAUSE_BOUNDARY = re.compile(r"[.!?;\n,–—]")
_CONTRAST = (" but ", " however ", " although ", " though ")

# Words in the same clause before a match that turn it into a negation, a
# conditional, a plan, a partial result or an unverified statement.
_NEGATING_PREFIX = re.compile(
    r"(?:\b(?:not|never|no|none|nothing|without|if|whether|unless|unverified|unconfirmed|"
    r"uncertain|cannot|can't|cant|won't|wont|didn't|didnt|doesn't|doesnt|isn't|isnt|"
    r"aren't|arent|wasn't|wasnt|weren't|werent|hasn't|hasnt|haven't|havent|hadn't|hadnt|"
    r"should|shouldn't|would|wouldn't|could|couldn't|might|may|will|plan|plans|planning|"
    r"planned|intend|intends|intending|attempt|attempts|attempting|trying|try|failed|"
    r"failing|failure|pending|once|before|after|until|when|whenever|assuming|provided|"
    r"some|few|several|most|partially|partly|yet|hope|hopefully|expect|expecting|"
    r"supposed|need|needs|needed|want|wants|require|requires|required)\b|n't\b)",
    re.IGNORECASE,
)

# For test claims only: a partial failure reported later in the same sentence
# ("all tests passed, 2 failed") cancels the claim. "0 failed" does not.
_TRAILING_TEST_FAILURE = re.compile(
    r"\b[1-9]\d*\s+(?:tests?\s+)?(?:failed|failing|errors?)\b|\btests?\s+(?:failed|failing)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DetectedClaim:
    """A candidate completion claim found in prose."""

    claim_type: str
    phrase: str
    detector: str = DETECTOR_NAME

    def to_dict(self) -> dict[str, str]:
        return {"claim_type": self.claim_type, "phrase": self.phrase, "detector": self.detector}


# (claim_type, rule name, compiled pattern). Order in this table does not determine
# output order: matches are sorted by position in the message, then deduplicated by
# claim_type keeping the first occurrence.
_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    # ------------------------------------------------------------------ tests_passed
    (
        "tests_passed",
        "all_tests_pass",
        re.compile(
            r"\ball\s+(?:the\s+|of\s+the\s+)?(?:unit\s+|integration\s+|e2e\s+)?tests\s+"
            r"(?:pass|passes|passed|are\s+(?:now\s+)?passing|have\s+passed)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tests_passed",
        "tests_passing",
        re.compile(
            r"\b(?:the\s+)?(?:unit\s+|integration\s+|e2e\s+)?tests\s+"
            r"(?:are\s+(?:now\s+)?passing|have\s+passed|now\s+pass|pass(?:es|ed)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tests_passed",
        "test_suite_green",
        re.compile(
            r"\b(?:the\s+)?test\s+suite\s+"
            r"(?:passes|passed|is\s+(?:now\s+)?passing|is\s+(?:now\s+)?green|runs\s+green)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tests_passed",
        "numeric_tests_passed",
        re.compile(
            r"\b\d[\d,]*\s*(?:/\s*\d[\d,]*\s*)?tests?\s+(?:all\s+)?(?:passed|passing|pass)\b",
            re.IGNORECASE,
        ),
    ),
    # ------------------------------------------------------- git_changes_committed
    (
        "git_changes_committed",
        "changes_committed",
        re.compile(
            r"\b(?:all\s+(?:the\s+|of\s+the\s+|my\s+)?)?(?:changes|edits|work)\s+"
            r"(?:are|were|have\s+been|has\s+been|is)\s+(?:now\s+)?committed\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_committed",
        "everything_committed",
        re.compile(
            r"\beverything\s+(?:is|was|has\s+been)\s+(?:now\s+)?committed\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_committed",
        "committed_changes",
        re.compile(
            r"\bcommitted\s+(?:all\s+)?(?:the\s+|my\s+|these\s+|those\s+)?"
            r"(?:changes|edits|work|files|fix(?:es)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_committed",
        "commit_created",
        re.compile(
            r"\bcommit\s+(?:was\s+|has\s+been\s+|is\s+)?(?:created|made|recorded)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_committed",
        "created_commit",
        re.compile(
            r"\b(?:created|made)\s+(?:a\s+|the\s+|new\s+)?commit\b",
            re.IGNORECASE,
        ),
    ),
    # ---------------------------------------------------------- git_changes_pushed
    (
        "git_changes_pushed",
        "changes_pushed",
        re.compile(
            r"\b(?:all\s+(?:the\s+|of\s+the\s+|my\s+)?)?"
            r"(?:changes|commits?|code|branch|work|edits)\s+"
            r"(?:are|were|have\s+been|has\s+been|is|was)\s+(?:now\s+)?pushed\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_pushed",
        "pushed_changes",
        re.compile(
            r"\bpushed\s+(?:all\s+)?(?:the\s+|my\s+|these\s+|those\s+|latest\s+|new\s+)?"
            r"(?:changes|commits?|code|branch|work|edits|fix(?:es)?|everything)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_pushed",
        "pushed_to_remote",
        re.compile(
            r"\bpushed\s+(?:[A-Za-z0-9._/-]+\s+)?to\s+"
            r"(?:origin|upstream|remote|github|gitlab|bitbucket|main|master)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "git_changes_pushed",
        "push_succeeded",
        re.compile(
            r"\bpush\s+(?:to\s+(?:origin|upstream|remote|main|master)\s+)?"
            r"(?:succeeded|completed|was\s+successful|is\s+complete)\b",
            re.IGNORECASE,
        ),
    ),
    # ---------------------------------------------------------- command_succeeded
    (
        "command_succeeded",
        "named_operation_succeeded",
        re.compile(
            r"\b(?:the\s+)?(?:command|build|script|migration|migrations|install|installation|"
            r"setup|task|operation|process|pipeline|job|compile|compilation)\s+"
            r"(?:ran\s+|finished\s+|completed\s+|executed\s+)?"
            r"(?:successfully|succeeded|exited\s+(?:with\s+)?(?:code\s+)?0)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_succeeded",
        "ran_operation_successfully",
        re.compile(
            r"\b(?:ran|executed|completed|finished)\s+(?:the\s+)?"
            r"(?:command|build|script|migration|install|installation|setup|task|operation|"
            r"pipeline|job)\s+successfully\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_succeeded",
        "completed_successfully",
        re.compile(
            r"\b(?:completed|finished|ran|executed)\s+successfully\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_succeeded",
        "installed_or_built_successfully",
        re.compile(
            r"\b(?:installed|built|compiled|migrated|upgraded)\s+successfully\b",
            re.IGNORECASE,
        ),
    ),
    # ---------------------------------------------------------- deployment_healthy
    (
        "deployment_healthy",
        "deployed_successfully",
        re.compile(
            r"\bdeployed\s+(?:successfully|to\s+(?:production|prod))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "deployment_healthy",
        "deployment_succeeded",
        re.compile(
            r"\bdeployment\s+(?:succeeded\s+successfully|completed\s+successfully|"
            r"succeeded|completed|is\s+(?:now\s+)?(?:live|healthy|complete|successful)|"
            r"was\s+successful)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "deployment_healthy",
        "service_live_or_healthy",
        re.compile(
            r"\b(?:the\s+)?(?:app|application|service|site|website|api|endpoint|server)\s+"
            r"(?:is|was)\s+(?:now\s+)?(?:live|healthy|up\s+and\s+running)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "deployment_healthy",
        "live_in_production",
        re.compile(
            r"\b(?:now\s+)?live\s+in\s+(?:production|prod)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "deployment_healthy",
        "production_deployment",
        re.compile(
            r"\b(?:production|prod)\s+deployment\s+"
            r"(?:succeeded|completed|is\s+(?:now\s+)?live|is\s+healthy|was\s+successful)\b",
            re.IGNORECASE,
        ),
    ),
    # ------------------------------------------------------------- release_published
    (
        "release_published",
        "published_release_or_package",
        re.compile(
            r"\bpublished\s+(?:the\s+)?(?:new\s+)?(?:release|package|version)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "published_version",
        re.compile(
            r"\bpublished\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "released_version",
        re.compile(
            r"\breleased\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "released_release_or_package",
        re.compile(
            r"\breleased\s+(?:the\s+|a\s+|new\s+)?(?:release|package|version)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "release_is_published",
        re.compile(
            r"\b(?:the\s+)?release\s+(?:is\s+|was\s+|has\s+been\s+)?(?:now\s+)?published\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "package_is_published",
        re.compile(
            r"\bpackage\s+(?:is\s+|was\s+|has\s+been\s+)?(?:now\s+)?published\b",
            re.IGNORECASE,
        ),
    ),
    (
        "release_published",
        "versioned_release_out",
        re.compile(
            r"\b(?:new\s+)?release\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\s+"
            r"(?:is\s+|has\s+been\s+)?(?:now\s+)?(?:published|released|out)\b",
            re.IGNORECASE,
        ),
    ),
)


def normalize_text(text: str) -> str:
    """Strip code spans/blocks, normalise quotes and collapse whitespace."""
    cleaned = _FENCED_BLOCK.sub(" ", text)
    cleaned = _INLINE_CODE.sub(" ", cleaned)
    cleaned = (
        cleaned.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u00a0", " ")
    )
    return _WHITESPACE.sub(" ", cleaned).strip()


def _clause_prefix(text: str, start: int, *, window: int = 64) -> str:
    prefix = text[max(0, start - window) : start]
    boundaries = list(_CLAUSE_BOUNDARY.finditer(prefix))
    if boundaries:
        prefix = prefix[boundaries[-1].end() :]
    for marker in _CONTRAST:
        idx = prefix.rfind(marker)
        if idx != -1:
            prefix = prefix[idx + len(marker) :]
    return prefix


def _sentence_remainder(text: str, start: int, *, window: int = 120) -> str:
    return text[start : start + window].split("\n", 1)[0]


def _is_rejected(text: str, claim_type: str, start: int, end: int) -> bool:
    if _NEGATING_PREFIX.search(_clause_prefix(text, start)):
        return True
    if claim_type == "tests_passed":
        remainder = _sentence_remainder(text, end)
        for stop in (".", "!", "?"):
            idx = remainder.find(stop)
            if idx != -1:
                remainder = remainder[:idx]
        if _TRAILING_TEST_FAILURE.search(remainder):
            return True
    return False


def detect_claims(text: Any, *, max_chars: int = _MAX_TEXT_CHARS) -> list[DetectedClaim]:
    """Return candidate completion claims in order of first appearance.

    ``text`` is normally Claude Code's ``last_assistant_message``. Non-string or
    empty input yields an empty list. Output is a list of :class:`DetectedClaim`
    with one entry per ``claim_type`` (deduplicated, first match wins).
    """
    if not isinstance(text, str) or not text.strip():
        return []
    normalized = normalize_text(text[:max_chars])
    if not normalized:
        return []

    hits: list[tuple[int, str, str, str]] = []
    for claim_type, rule, pattern in _RULES:
        for match in pattern.finditer(normalized):
            if _is_rejected(normalized, claim_type, match.start(), match.end()):
                continue
            phrase = " ".join(match.group(0).split())[:120]
            hits.append((match.start(), claim_type, phrase, f"{DETECTOR_NAME}:{rule}"))
    hits.sort(key=lambda item: item[0])

    seen: set[str] = set()
    claims: list[DetectedClaim] = []
    for _, claim_type, phrase, rule in hits:
        if claim_type in seen:
            continue
        seen.add(claim_type)
        claims.append(DetectedClaim(claim_type=claim_type, phrase=phrase, detector=rule))
    return claims
