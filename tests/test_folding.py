"""Unit tests for stack folding and failure deduplication (`ci_triage.folding`)."""

from __future__ import annotations

from ci_triage.folding import (
    deduplicate_failures,
    fold_context,
    fold_library_frames,
    fold_repeated_lines,
)
from ci_triage.models import FailureItem, Location


def test_fold_repeated_lines_collapses_single_and_periodic_cycles() -> None:
    cycle = [
        "src/graph/resolver.py:67: in resolve_node",
        "    return [resolve_node(d) for d in node.deps]",
    ]
    lines = ["entry"] + cycle * 20 + ["E   RecursionError: maximum recursion depth exceeded"]
    folded = fold_repeated_lines(lines)

    assert len(folded) == 5
    assert folded[0] == "entry"
    assert folded[1] == cycle[0]
    assert folded[2] == cycle[1]
    assert "19 repeated cycles / 38 lines folded" in folded[3]
    assert folded[4].startswith("E   RecursionError")


def test_fold_library_frames_collapses_site_packages_runs() -> None:
    lines = [
        "tests/test_api.py:12: in test_auth",
        ".venv/lib/python3.12/site-packages/jwt/a.py:10: in decode",
        ".venv/lib/python3.12/site-packages/jwt/b.py:20: in verify",
        ".venv/lib/python3.12/site-packages/jwt/c.py:30: in check",
        ".venv/lib/python3.12/site-packages/jwt/d.py:40: in raise_err",
        "src/auth/jwt.py:112: in verify_jwt",
    ]
    folded = fold_library_frames(lines)
    assert len(folded) == 4
    assert "3 library/runtime frames folded" in folded[2]
    assert folded[-1] == "src/auth/jwt.py:112: in verify_jwt"


def test_fold_context_respects_max_lines_preserving_head_and_tail() -> None:
    lines = [f"line {i}" for i in range(25)]
    folded = fold_context(lines, max_lines=7)
    assert len(folded) == 7
    assert folded[0] == "line 0"
    assert folded[-1] == "line 24"
    assert any("lines omitted" in ln for ln in folded)


def test_deduplicate_failures_groups_same_root_cause() -> None:
    items = [
        FailureItem(
            framework="pytest",
            target=f"tests/test_fx.py::test_rate[{cur}]",
            message="KeyError: 'FX_API_KEY'",
            location=Location(file="src/fx.py", line=39),
            error_type="KeyError",
        )
        for cur in ("usd", "eur", "jpy")
    ]
    unique, total = deduplicate_failures(items, group_same_root_cause=True)
    assert total == 3
    assert len(unique) == 1
    assert unique[0].occurrences == 3
    assert unique[0].related_targets == [
        "tests/test_fx.py::test_rate[eur]",
        "tests/test_fx.py::test_rate[jpy]",
    ]
