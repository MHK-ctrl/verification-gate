"""PyPI release version matching."""

from __future__ import annotations

import pytest

from verification_gate.validators.release import (
    ReleaseInputError,
    _pypi_interpret_factory,
    _pypi_parts,
)


def test_pypi_parts_accepts_name_and_version() -> None:
    assert _pypi_parts("Demo_Pkg@1.2.3") == ("Demo_Pkg", "demo-pkg", "1.2.3")
    assert _pypi_parts("demo") == ("demo", "demo", None)


@pytest.mark.parametrize("bad", ["demo@", "demo@../1", "demo@@1", "@1.0", ""])
def test_pypi_parts_rejects_malformed(bad: str) -> None:
    with pytest.raises(ReleaseInputError):
        _pypi_parts(bad)


def test_version_mismatch_is_not_published() -> None:
    interpret = _pypi_interpret_factory("2.0.0")
    result = interpret({"info": {"version": "1.0.0"}})
    assert result.published is False
    assert result.version == "1.0.0"


def test_version_match_is_published() -> None:
    interpret = _pypi_interpret_factory("1.0.0")
    assert interpret({"info": {"version": "1.0.0"}}).published is True