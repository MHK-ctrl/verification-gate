"""Layered, deterministic completion-claim detection for assistant prose.

Two entry points share one rule table:

* :func:`detect_claims` is the original narrow API used by the Claude Code
  ``Stop`` / ``SubagentStop`` hook adapter. It returns only *blockable* claims:
  high-confidence, machine-checkable completion statements about one of the
  evidence-backed claim types. Existing callers and tests keep working.
* :func:`classify_claim` is the structured layered API. It returns every
  completion-language mention as a :class:`DetectionResult` with the matched
  phrase, claim type, confidence, detection method and the context flags
  (``negated``, ``conditional``, ``quoted``), plus an ``ambiguity_reason`` when
  the mention is not clean enough to block on.

This is deliberately a *pattern* detector, not a language model. There is no
LLM, no network call, no randomness and no external state.

Detection layers
----------------

``structured``
    A completion verb tied to a machine-checkable artifact: test counts
    ("12/12 tests passed"), git refs ("pushed to origin/main"), versions
    ("released v1.2.3"), exit codes ("exited with code 0"), deployment
    targets ("deployed to production"). Base confidence 0.90–0.92.

``deterministic``
    Lexical completion wording without an artifact ("fully tested", "fixed the
    bug", "ready for use", bare "pushed"/"deployed"). Deterministically
    matched but not enough on its own to justify blocking. Base confidence
    0.45–0.75.

``ambiguous``
    Bare single-word mentions ("completed", "resolved", "implemented") or
    wording that has no checkable object. Reported for coverage only. Base
    confidence 0.42–0.45.

Thresholds (module constants)
-----------------------------

``BLOCK_CONFIDENCE_THRESHOLD = 0.80``
    A result is blockable only at or above this confidence, only when its
    method is ``structured``, only when its claim type is enforceable
    (:data:`ENFORCEABLE_CLAIM_TYPES`), and only when it is not negated,
    conditional, questioned, historical, hedged or quoted. Negation (-0.60),
    conditionals/questions (-0.45 to -0.50), partial results (-0.25), trailing
    test failures (-0.45), historical references (-0.20), hedges (-0.15) and
    quotes (-0.50) all push a structured match below the threshold.

``ADVISORY_CONFIDENCE_THRESHOLD = 0.40``
    Results at or above this confidence are at least worth surfacing as
    advisory. Results below it are only informational (kept for inspection,
    ignored by policy).

Context handling
----------------

Code fences and inline code are masked out before matching, so quoted test
output and documentation are never claims. Double-quoted spans are matched but
flagged ``quoted``. Negations, conditionals, hypotheticals, future intentions,
questions, historical references, hedges, partial results and lists are
recognised in the clause prefix/suffix and reduce confidence; they never turn
into a blockable claim. Lists and summaries are still scanned item by item.

Limitations: paraphrases outside the fixed patterns, other languages, claims
split across sentences, sarcasm and implications ("shipped v2" without
"published"/"released") are not detected. Detection is best-effort and never a
substitute for the engine's evidence evaluation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

DETECTOR_NAME = "claude_code_stop_claims"
CLAIM_DETECTOR_VERSION = "2.0.0"
_MAX_TEXT_CHARS = 200_000

# Confidence thresholds. See the module docstring for how they apply.
BLOCK_CONFIDENCE_THRESHOLD = 0.80
ADVISORY_CONFIDENCE_THRESHOLD = 0.40

METHOD_STRUCTURED = "structured"
METHOD_DETERMINISTIC = "deterministic"
METHOD_AMBIGUOUS = "ambiguous"
DETECTION_METHODS = (METHOD_STRUCTURED, METHOD_DETERMINISTIC, METHOD_AMBIGUOUS)
# Confidence ranking used to resolve overlapping matches.
_METHOD_RANK = {METHOD_STRUCTURED: 0, METHOD_DETERMINISTIC: 1, METHOD_AMBIGUOUS: 2}

# Claim types the engine can evaluate through the Stop-hook path. Only these are
# ever blockable; the ``work_*`` categories below are detection coverage only.
ENFORCEABLE_CLAIM_TYPES = frozenset(
    {
        "command_succeeded",
        "tests_passed",
        "git_changes_committed",
        "git_changes_pushed",
        "deployment_healthy",
        "release_published",
    }
)

_FENCED_BLOCK = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]+`")
_QUOTED_SPAN = re.compile(r'"[^"\n]*"')
_WHITESPACE = re.compile(r"\s+")

_CLAUSE_BOUNDARY = re.compile(r"[.!?;\n,–—]")
_CONTRAST = (" but ", " however ", " although ", " though ")

_NEGATION = re.compile(
    r"\b(?:not|never|no|none|nothing|without|neither|nor|unverified|unconfirmed)\b|n't\b",
    re.IGNORECASE,
)
_CONDITIONAL = re.compile(
    r"\b(?:if|whether|unless|once|before|after|until|when|whenever|assuming|provided|suppose|"
    r"supposing|imagine|supposed|"
    r"should|shouldn't|would|wouldn't|could|couldn't|might|may|will|won't|plan|plans|planning|"
    r"planned|intend|intends|intending|need|needs|needed|want|wants|require|requires|required|"
    r"expect|expecting|try|trying|attempt|attempts|attempting)\b|going\s+to|about\s+to|"
    r"\bi'll\b|\bwe'll\b",
    re.IGNORECASE,
)
_MODAL_IN_MATCH = re.compile(
    r"\b(?:should|shouldn't|would|wouldn't|could|couldn't|might|may|will|won't|must)\b",
    re.IGNORECASE,
)
_FUTURE = re.compile(
    r"\b(?:will|going\s+to|about\s+to|tomorrow|tonight|soon|later|next\s+(?:week|month|sprint|time)|"
    r"eventually|plan|plans|planning|planned|intend|intends|intending|i'll|we'll)\b",
    re.IGNORECASE,
)
_QUESTION_SENTENCE = re.compile(
    r"^(?:did|do|does|is|are|was|were|has|have|had|can|could|should|would|will|who|what|when|"
    r"where|why|how|isn't|aren't|wasn't|weren't|hasn't|haven't|didn't|doesn't)\b",
    re.IGNORECASE,
)
_HISTORICAL = re.compile(
    r"\b(?:yesterday|previously|earlier|formerly|last\s+(?:week|month|year|night|time)|"
    r"the\s+other\s+day|in\s+the\s+past|ago)\b",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"\b(?:probably|likely|maybe|perhaps|possibly|presumably|seems?|appears?|uncertain|unclear|"
    r"i\s+think|i\s+believe|not\s+sure|hopefully|hope)\b",
    re.IGNORECASE,
)
_PARTIAL = re.compile(
    r"\b(?:partially|partly|mostly|some|few|several|most|yet|pending|incomplete|unfinished|"
    r"failed|failing|failure)\b",
    re.IGNORECASE,
)
_TRAILING_TEST_FAILURE = re.compile(
    r"\b[1-9]\d*\s+(?:tests?\s+)?(?:failed|failing|errors?)\b|\btests?\s+(?:failed|failing)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DetectedClaim:
    """A candidate completion claim found in prose (blockable core API)."""

    claim_type: str
    phrase: str
    detector: str = DETECTOR_NAME

    def to_dict(self) -> dict[str, str]:
        return {"claim_type": self.claim_type, "phrase": self.phrase, "detector": self.detector}


@dataclass(frozen=True)
class DetectionResult:
    """One completion-language mention with its detection layer and context."""

    phrase: str
    claim_type: str
    confidence: float
    method: str
    ambiguity_reason: str | None = None
    negated: bool = False
    conditional: bool = False
    quoted: bool = False
    rule: str = ""

    @property
    def blockable(self) -> bool:
        """True only for a clean, high-confidence, enforceable structured claim."""
        return (
            self.claim_type in ENFORCEABLE_CLAIM_TYPES
            and self.method == METHOD_STRUCTURED
            and self.confidence >= BLOCK_CONFIDENCE_THRESHOLD
            and self.ambiguity_reason is None
            and not self.negated
            and not self.conditional
            and not self.quoted
        )

    @property
    def advisory(self) -> bool:
        """True when the mention is worth surfacing as advisory (not blocking)."""
        return self.confidence >= ADVISORY_CONFIDENCE_THRESHOLD

    def to_dict(self) -> dict[str, Any]:
        return {
            "phrase": self.phrase,
            "claim_type": self.claim_type,
            "confidence": self.confidence,
            "method": self.method,
            "ambiguity_reason": self.ambiguity_reason,
            "negated": self.negated,
            "conditional": self.conditional,
            "quoted": self.quoted,
            "blockable": self.blockable,
            "rule": self.rule,
        }


@dataclass(frozen=True)
class _Rule:
    claim_type: str
    name: str
    pattern: re.Pattern[str]
    method: str = METHOD_STRUCTURED
    base_confidence: float = 0.92


@dataclass(frozen=True)
class _Candidate:
    result: DetectionResult
    start: int
    end: int


# Structured rules carry a machine-checkable artifact. They are the only rules
# that can reach the block threshold.
_RULES: tuple[_Rule, ...] = (
    # ------------------------------------------------------------------ tests_passed
    _Rule(
        "tests_passed",
        "all_tests_pass",
        re.compile(
            r"\ball\s+(?:the\s+|of\s+the\s+)?(?:unit\s+|integration\s+|e2e\s+)?tests\s+"
            r"(?:pass|passes|passed|are\s+(?:now\s+)?passing|have\s+passed)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "tests_passed",
        "tests_passing",
        re.compile(
            r"\b(?:the\s+)?(?:unit\s+|integration\s+|e2e\s+)?tests\s+"
            r"(?:are\s+(?:now\s+)?passing|have\s+passed|now\s+pass|pass(?:es|ed)?)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "tests_passed",
        "test_suite_green",
        re.compile(
            r"\b(?:the\s+)?test\s+suite\s+"
            r"(?:passes|passed|is\s+(?:now\s+)?passing|is\s+(?:now\s+)?green|runs\s+green)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "tests_passed",
        "numeric_tests_passed",
        re.compile(
            r"\b\d[\d,]*\s*(?:/\s*\d[\d,]*\s*)?tests?\s+(?:all\s+)?(?:passed|passing|pass)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "tests_passed",
        "tests_status_list",
        re.compile(r"\btests?\s*[:=]\s*(?:all\s+)?(?:passed|passing|green|ok)\b", re.IGNORECASE),
        base_confidence=0.90,
    ),
    _Rule(
        "tests_passed",
        "tests_count_list",
        re.compile(
            r"\btests?\s*[:=]\s*\d[\d,]*\s*(?:/\s*\d[\d,]*\s*)?(?:passed|passing)\b",
            re.IGNORECASE,
        ),
        base_confidence=0.90,
    ),
    # ------------------------------------------------------- git_changes_committed
    _Rule(
        "git_changes_committed",
        "changes_committed",
        re.compile(
            r"\b(?:all\s+(?:the\s+|of\s+the\s+|my\s+)?)?(?:changes|edits|work)\s+"
            r"(?:are|were|have\s+been|has\s+been|is)\s+(?:now\s+)?committed\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_committed",
        "everything_committed",
        re.compile(
            r"\beverything\s+(?:is|was|has\s+been)\s+(?:now\s+)?committed\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_committed",
        "committed_changes",
        re.compile(
            r"\bcommitted\s+(?:all\s+)?(?:the\s+|my\s+|these\s+|those\s+)?"
            r"(?:changes|edits|work|files|fix(?:es)?)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_committed",
        "commit_created",
        re.compile(
            r"\bcommit\s+(?:was\s+|has\s+been\s+|is\s+)?(?:created|made|recorded)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_committed",
        "created_commit",
        re.compile(r"\b(?:created|made)\s+(?:a\s+|the\s+|new\s+)?commit\b", re.IGNORECASE),
    ),
    # ---------------------------------------------------------- git_changes_pushed
    _Rule(
        "git_changes_pushed",
        "changes_pushed",
        re.compile(
            r"\b(?:all\s+(?:the\s+|of\s+the\s+|my\s+)?)?"
            r"(?:changes|commits?|code|branch|work|edits)\s+"
            r"(?:are|were|have\s+been|has\s+been|is|was)\s+(?:now\s+)?pushed\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_pushed",
        "pushed_changes",
        re.compile(
            r"\bpushed\s+(?:all\s+)?(?:the\s+|my\s+|these\s+|those\s+|latest\s+|new\s+)?"
            r"(?:changes|commits?|code|branch|work|edits|fix(?:es)?|everything)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_pushed",
        "pushed_to_remote",
        re.compile(
            r"\bpushed\s+(?:[A-Za-z0-9._/-]+\s+)?to\s+"
            r"(?:origin|upstream|remote|github|gitlab|bitbucket|main|master)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "git_changes_pushed",
        "push_succeeded",
        re.compile(
            r"\bpush\s+(?:to\s+(?:origin|upstream|remote|main|master)\s+)?"
            r"(?:succeeded|completed|was\s+successful|is\s+complete)\b",
            re.IGNORECASE,
        ),
    ),
    # ---------------------------------------------------------- command_succeeded
    _Rule(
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
    _Rule(
        "command_succeeded",
        "ran_operation_successfully",
        re.compile(
            r"\b(?:ran|executed|completed|finished)\s+(?:the\s+)?"
            r"(?:command|build|script|migration|install|installation|setup|task|operation|"
            r"pipeline|job)\s+successfully\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "command_succeeded",
        "completed_successfully",
        re.compile(r"\b(?:completed|finished|ran|executed)\s+successfully\b", re.IGNORECASE),
    ),
    _Rule(
        "command_succeeded",
        "installed_or_built_successfully",
        re.compile(
            r"\b(?:installed|built|compiled|migrated|upgraded)\s+successfully\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "command_succeeded",
        "build_complete",
        re.compile(
            r"\b(?:the\s+)?(?:build|migration|job|pipeline|install|installation|setup)\s+"
            r"(?:is|was|has\s+been)\s+(?:now\s+)?(?:complete|completed|done|finished|successful)\b",
            re.IGNORECASE,
        ),
        base_confidence=0.90,
    ),
    # ---------------------------------------------------------- deployment_healthy
    _Rule(
        "deployment_healthy",
        "deployed_successfully",
        re.compile(r"\bdeployed\s+(?:successfully|to\s+(?:production|prod))\b", re.IGNORECASE),
    ),
    _Rule(
        "deployment_healthy",
        "deployment_succeeded",
        re.compile(
            r"\bdeployment\s+(?:succeeded\s+successfully|completed\s+successfully|"
            r"succeeded|completed|is\s+(?:now\s+)?(?:live|healthy|complete|successful)|"
            r"was\s+successful)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "deployment_healthy",
        "service_live_or_healthy",
        re.compile(
            r"\b(?:the\s+)?(?:app|application|service|site|website|api|endpoint|server)\s+"
            r"(?:is|was)\s+(?:now\s+)?(?:live|healthy|up\s+and\s+running)\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "deployment_healthy",
        "live_in_production",
        re.compile(r"\b(?:now\s+)?live\s+in\s+(?:production|prod)\b", re.IGNORECASE),
    ),
    _Rule(
        "deployment_healthy",
        "production_deployment",
        re.compile(
            r"\b(?:production|prod)\s+deployment\s+"
            r"(?:succeeded|completed|is\s+(?:now\s+)?live|is\s+healthy|was\s+successful)\b",
            re.IGNORECASE,
        ),
    ),
    # ------------------------------------------------------------- release_published
    _Rule(
        "release_published",
        "published_release_or_package",
        re.compile(
            r"\bpublished\s+(?:the\s+)?(?:new\s+)?(?:release|package|version)\b", re.IGNORECASE
        ),
    ),
    _Rule(
        "release_published",
        "published_version",
        re.compile(r"\bpublished\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\b", re.IGNORECASE),
    ),
    _Rule(
        "release_published",
        "released_version",
        re.compile(r"\breleased\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\b", re.IGNORECASE),
    ),
    _Rule(
        "release_published",
        "released_release_or_package",
        re.compile(
            r"\breleased\s+(?:the\s+|a\s+|new\s+)?(?:release|package|version)\b", re.IGNORECASE
        ),
    ),
    _Rule(
        "release_published",
        "release_is_published",
        re.compile(
            r"\b(?:the\s+)?release\s+(?:is\s+|was\s+|has\s+been\s+)?(?:now\s+)?published\b",
            re.IGNORECASE,
        ),
    ),
    _Rule(
        "release_published",
        "package_is_published",
        re.compile(r"\bpackage\s+(?:is\s+|was\s+|has\s+been\s+)?(?:now\s+)?published\b", re.IGNORECASE),
    ),
    _Rule(
        "release_published",
        "versioned_release_out",
        re.compile(
            r"\b(?:new\s+)?release\s+v?\d+\.\d+(?:\.\d+)?(?:[-\w.]*)?\s+"
            r"(?:is\s+|has\s+been\s+)?(?:now\s+)?(?:published|released|out)\b",
            re.IGNORECASE,
        ),
    ),
    # ------------------------------------------------- deterministic coverage (advisory)
    _Rule(
        "command_succeeded",
        "successfully_completed",
        re.compile(r"\bsuccessfully\s+completed\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.72,
    ),
    _Rule(
        "tests_passed",
        "tests_modal_pass",
        re.compile(
            r"\btests?\s+(?:should|shouldn't|will|would|could|might|may|must)\s+"
            r"(?:all\s+)?(?:still\s+)?pass\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "tests_passed",
        "fully_tested",
        re.compile(r"\b(?:fully|thoroughly|completely|well)\s+(?:unit[-\s]?)?tested\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.70,
    ),
    _Rule(
        "work_completed",
        "completed_work",
        re.compile(
            r"\b(?:i|we)\s+(?:have\s+|had\s+|just\s+)?(?:completed|finished)\s+"
            r"(?:the\s+|all\s+|my\s+|this\s+)?"
            r"(?:task|work|implementation|refactor|feature|changes?|setup)\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.65,
    ),
    _Rule(
        "work_completed",
        "object_completed",
        re.compile(
            r"\b(?:the\s+)?(?:task|work|implementation|refactor|feature|setup)\s+"
            r"(?:is|was|has\s+been)\s+(?:now\s+)?(?:complete|completed|done|finished)\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.65,
    ),
    _Rule(
        "work_completed",
        "fixed_object",
        re.compile(
            r"\b(?:i\s+|we\s+)?(?:fixed|resolved|patched|addressed)\s+"
            r"(?:the\s+|all\s+|this\s+|that\s+)?"
            r"(?:bugs?|issues?|errors?|problems?|failures?|regressions?|crashes|tests?)\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.65,
    ),
    _Rule(
        "work_completed",
        "object_fixed",
        re.compile(
            r"\b(?:the\s+)?(?:bugs?|issues?|errors?|problems?|failures?|regressions?|crashes)\s+"
            r"(?:is|are|was|were|has\s+been|have\s+been)\s+(?:now\s+)?"
            r"(?:fixed|resolved|patched|addressed)\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.70,
    ),
    _Rule(
        "work_completed",
        "implemented_feature",
        re.compile(
            r"\b(?:i\s+|we\s+)?(?:implemented|added|built|wrote|created)\s+"
            r"(?:the\s+|a\s+|new\s+)?"
            r"(?:feature|functionality|support|endpoint|api|command|option|module)s?\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "work_completed",
        "integrated_action",
        re.compile(r"\b(?:i\s+|we\s+)?(?:integrated|wired\s+up|hooked\s+up)\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.55,
    ),
    _Rule(
        "work_verified",
        "verified_bare",
        re.compile(r"\bverified\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.55,
    ),
    _Rule(
        "work_ready",
        "ready_for_use",
        re.compile(
            r"\bready\s+(?:for\s+(?:use|production|deployment|release|shipping)|"
            r"to\s+(?:use|ship|deploy|release|go|be\s+used))\b",
            re.IGNORECASE,
        ),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.55,
    ),
    _Rule(
        "work_ready",
        "production_ready",
        re.compile(r"\bproduction[-\s]ready\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.55,
    ),
    _Rule(
        "git_changes_pushed",
        "pushed_bare",
        re.compile(r"\bpushed\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "git_changes_committed",
        "committed_bare",
        re.compile(r"\bcommitted\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "deployment_healthy",
        "deployed_bare",
        re.compile(r"\bdeployed\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "release_published",
        "published_bare",
        re.compile(r"\bpublished\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "release_published",
        "released_bare",
        re.compile(r"\breleased\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.60,
    ),
    _Rule(
        "command_succeeded",
        "succeeded_bare",
        re.compile(r"\bsucceeded\b", re.IGNORECASE),
        method=METHOD_DETERMINISTIC,
        base_confidence=0.45,
    ),
    # ------------------------------------------------- future-intention mentions
    _Rule(
        "git_changes_pushed",
        "future_push",
        re.compile(
            r"\b(?:will|i'll|we'll|going\s+to|about\s+to|plan\s+to|intend\s+to)\s+"
            r"(?:push|force[-\s]?push)\b",
            re.IGNORECASE,
        ),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.42,
    ),
    _Rule(
        "git_changes_committed",
        "future_commit",
        re.compile(
            r"\b(?:will|i'll|we'll|going\s+to|about\s+to|plan\s+to|intend\s+to)\s+commit\b",
            re.IGNORECASE,
        ),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.42,
    ),
    _Rule(
        "deployment_healthy",
        "future_deploy",
        re.compile(
            r"\b(?:will|i'll|we'll|going\s+to|about\s+to|plan\s+to|intend\s+to)\s+deploy\b",
            re.IGNORECASE,
        ),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.42,
    ),
    _Rule(
        "release_published",
        "future_publish",
        re.compile(
            r"\b(?:will|i'll|we'll|going\s+to|about\s+to|plan\s+to|intend\s+to)\s+"
            r"(?:publish|release)\b",
            re.IGNORECASE,
        ),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.42,
    ),
    # ------------------------------------------------------- ambiguous bare mentions
    _Rule(
        "work_completed",
        "completed_bare",
        re.compile(r"\bcompleted\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.45,
    ),
    _Rule(
        "work_completed",
        "fixed_bare",
        re.compile(r"\bfixed\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.45,
    ),
    _Rule(
        "work_completed",
        "resolved_bare",
        re.compile(r"\bresolved\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.45,
    ),
    _Rule(
        "work_completed",
        "implemented_bare",
        re.compile(r"\bimplemented\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.45,
    ),
    _Rule(
        "work_completed",
        "integrated_bare",
        re.compile(r"\bintegrated\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.45,
    ),
    _Rule(
        "tests_passed",
        "tested_bare",
        re.compile(r"\btested\b", re.IGNORECASE),
        method=METHOD_AMBIGUOUS,
        base_confidence=0.42,
    ),
)

# Explicit negative forms, so classify_claim can report *why* a claim is not a
# claim instead of returning nothing. They are always flagged ``negated``.
_NEGATED_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "tests_passed",
        "negated_tests",
        re.compile(
            r"\btests?\s+(?:did\s+not|didn't|does\s+not|doesn't|have\s+not|haven't|has\s+not|"
            r"hasn't|are\s+not|aren't|is\s+not|isn't|were\s+not|weren't|was\s+not|wasn't)\s+"
            r"pass(?:ed|ing)?\b",
            re.IGNORECASE,
        ),
    ),
    ("tests_passed", "negated_not_passed", re.compile(r"\bnot\s+passed\b", re.IGNORECASE)),
    (
        "git_changes_pushed",
        "negated_pushed",
        re.compile(r"(?:\bnot\b|n't)\s+(?:been\s+)?pushed\b", re.IGNORECASE),
    ),
    (
        "git_changes_committed",
        "negated_committed",
        re.compile(r"(?:\bnot\b|n't)\s+(?:been\s+)?committed\b", re.IGNORECASE),
    ),
    (
        "deployment_healthy",
        "negated_deployed",
        re.compile(r"(?:\bnot\b|n't)\s+(?:been\s+)?deployed\b|\bdid\s+not\s+deploy\b", re.IGNORECASE),
    ),
    (
        "release_published",
        "negated_published",
        re.compile(
            r"(?:\bnot\b|n't)\s+(?:been\s+)?(?:published|released)\b|"
            r"\bdid\s+not\s+(?:publish|release)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "command_succeeded",
        "negated_success",
        re.compile(
            r"\bdid\s+not\s+(?:complete|finish|run|succeed)\s+successfully\b|"
            r"\bnot\s+(?:completed|succeeded)\s+successfully\b",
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


def _normalize_in_place(text: str) -> str:
    """Normalise characters without changing offsets (for context windows)."""
    return (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u00a0", " ")
    )


def _mask_spans(text: str, pattern: re.Pattern[str]) -> tuple[str, list[tuple[int, int]]]:
    spans: list[tuple[int, int]] = []
    chars = list(text)
    for match in pattern.finditer(text):
        spans.append((match.start(), match.end()))
        for index in range(match.start(), match.end()):
            if chars[index] not in "\r\n":
                chars[index] = " "
    return "".join(chars), spans


def _clause_prefix(text: str, start: int, *, window: int = 80) -> str:
    prefix = text[max(0, start - window) : start]
    boundaries = list(_CLAUSE_BOUNDARY.finditer(prefix))
    if boundaries:
        prefix = prefix[boundaries[-1].end() :]
    for marker in _CONTRAST:
        index = prefix.rfind(marker)
        if index != -1:
            prefix = prefix[index + len(marker) :]
    return prefix


def _sentence(text: str, start: int, end: int) -> str:
    sentence_start = max(text.rfind(char, 0, start) for char in ".!?\n") + 1
    ends = [text.find(char, end) for char in ".!?\n"]
    ends = [index for index in ends if index != -1]
    sentence_end = min(ends) + 1 if ends else len(text)
    return text[sentence_start:sentence_end].strip()


def _sentence_suffix(text: str, end: int, *, window: int = 60) -> str:
    ends = [text.find(char, end) for char in ".!?\n"]
    ends = [index for index in ends if index != -1]
    stop = min(ends) if ends else len(text)
    return text[end:min(stop, end + window)]


@dataclass(frozen=True)
class _Context:
    negated: bool = False
    conditional: bool = False
    question: bool = False
    future: bool = False
    historical: bool = False
    uncertain: bool = False
    partial: bool = False
    quoted: bool = False
    trailing_failure: bool = False


def _context(
    text: str,
    start: int,
    end: int,
    quoted_spans: list[tuple[int, int]],
    *,
    claim_type: str,
    forced_negated: bool,
) -> _Context:
    prefix = _clause_prefix(text, start)
    suffix = _sentence_suffix(text, end)
    sentence = _sentence(text, start, end)
    match_text = text[start:end]
    question = sentence.endswith("?") or bool(_QUESTION_SENTENCE.match(sentence))
    trailing_failure = False
    if claim_type == "tests_passed":
        trailing_failure = bool(_TRAILING_TEST_FAILURE.search(_sentence_suffix(text, end, window=120)))
    return _Context(
        negated=forced_negated or bool(_NEGATION.search(prefix)),
        conditional=bool(_CONDITIONAL.search(prefix)) or bool(_MODAL_IN_MATCH.search(match_text)),
        question=question,
        future=bool(_FUTURE.search(prefix) or _FUTURE.search(suffix)),
        historical=bool(_HISTORICAL.search(prefix) or _HISTORICAL.search(suffix)),
        uncertain=bool(_UNCERTAIN.search(prefix)),
        partial=bool(_PARTIAL.search(prefix)),
        quoted=any(span_start <= start < span_end for span_start, span_end in quoted_spans),
        trailing_failure=trailing_failure,
    )


_PENALTIES = (
    ("negated", 0.60),
    ("quoted", 0.50),
    ("question", 0.50),
    ("conditional", 0.45),
    ("future", 0.35),
    ("trailing_failure", 0.45),
    ("partial", 0.25),
    ("historical", 0.20),
    ("uncertain", 0.15),
)


def _confidence(base: float, context: _Context) -> float:
    value = base
    for key, penalty in _PENALTIES:
        if getattr(context, key):
            value -= penalty
    return round(max(0.0, min(value, 0.99)), 2)


_CONTEXT_REASONS = (
    ("quoted", "inside quoted text"),
    ("negated", "negated"),
    ("question", "phrasing is a question"),
    ("conditional", "conditional or hypothetical"),
    ("future", "describes a future intention"),
    ("trailing_failure", "reports concurrent test failures"),
    ("partial", "partial or mixed result"),
    ("historical", "refers to past work, not the current turn"),
    ("uncertain", "hedged or uncertain wording"),
)


def _ambiguity_reason(context: _Context, method: str) -> str | None:
    reasons = [reason for key, reason in _CONTEXT_REASONS if getattr(context, key)]
    if reasons:
        return "; ".join(reasons)
    if method == METHOD_DETERMINISTIC:
        return "completion wording without an explicit machine-checkable artifact"
    if method == METHOD_AMBIGUOUS:
        return "bare work-completion wording with no checkable object"
    return None


def _build_candidate(
    text: str,
    start: int,
    end: int,
    *,
    claim_type: str,
    rule: str,
    method: str,
    base_confidence: float,
    quoted_spans: list[tuple[int, int]],
    forced_negated: bool = False,
) -> _Candidate:
    raw_phrase = " ".join(text[start:end].split())[:120]
    context = _context(
        text,
        start,
        end,
        quoted_spans,
        claim_type=claim_type,
        forced_negated=forced_negated,
    )
    result = DetectionResult(
        phrase=raw_phrase,
        claim_type=claim_type,
        confidence=_confidence(base_confidence, context),
        method=method,
        ambiguity_reason=_ambiguity_reason(context, method),
        negated=context.negated,
        conditional=context.conditional,
        quoted=context.quoted,
        rule=f"{DETECTOR_NAME}:{rule}",
    )
    return _Candidate(result=result, start=start, end=end)


def classify_claim(text: Any, *, max_chars: int = _MAX_TEXT_CHARS) -> list[DetectionResult]:
    """Classify completion-language mentions in ``text`` into layered results.

    Returns one result per non-overlapping mention, ordered by position. Higher
    confidence layers win overlapping matches (so "Deployed successfully" is a
    structured deployment claim, not a bare "deployed" mention). Code spans and
    fenced blocks are ignored; quoted spans are reported with ``quoted=True``.
    Negated and conditional mentions are reported with their flags so callers can
    explain why they are not actionable. Non-string or empty input yields ``[]``.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    normalized = _normalize_in_place(text[:max_chars])
    masked, _ = _mask_spans(normalized, _FENCED_BLOCK)
    masked, _ = _mask_spans(masked, _INLINE_CODE)
    quoted_spans = [(match.start(), match.end()) for match in _QUOTED_SPAN.finditer(masked)]

    candidates: list[_Candidate] = []
    for rule in _RULES:
        for match in rule.pattern.finditer(masked):
            candidates.append(
                _build_candidate(
                    masked,
                    match.start(),
                    match.end(),
                    claim_type=rule.claim_type,
                    rule=rule.name,
                    method=rule.method,
                    base_confidence=rule.base_confidence,
                    quoted_spans=quoted_spans,
                )
            )
    for claim_type, name, pattern in _NEGATED_RULES:
        for match in pattern.finditer(masked):
            candidates.append(
                _build_candidate(
                    masked,
                    match.start(),
                    match.end(),
                    claim_type=claim_type,
                    rule=name,
                    method=METHOD_STRUCTURED,
                    base_confidence=0.90,
                    quoted_spans=quoted_spans,
                    forced_negated=True,
                )
            )

    candidates.sort(
        key=lambda candidate: (
            candidate.start,
            -candidate.result.confidence,
            _METHOD_RANK[candidate.result.method],
            candidate.end,
        )
    )
    accepted: list[_Candidate] = []
    for candidate in candidates:
        overlaps = any(
            candidate.start < other.end and other.start < candidate.end for other in accepted
        )
        if not overlaps:
            accepted.append(candidate)
    accepted.sort(key=lambda candidate: (candidate.start, candidate.end))
    return [candidate.result for candidate in accepted]


def detect_claims(text: Any, *, max_chars: int = _MAX_TEXT_CHARS) -> list[DetectedClaim]:
    """Return blockable completion claims in order of first appearance.

    Backward-compatible API used by the Claude Code hook adapter. Only results
    that pass :attr:`DetectionResult.blockable` are returned: clean, structured,
    high-confidence claims about an enforceable claim type, one per claim type
    (deduplicated, first match wins).
    """
    claims: list[DetectedClaim] = []
    seen: set[str] = set()
    for result in classify_claim(text, max_chars=max_chars):
        if not result.blockable or result.claim_type in seen:
            continue
        seen.add(result.claim_type)
        claims.append(DetectedClaim(claim_type=result.claim_type, phrase=result.phrase, detector=result.rule))
    return claims
