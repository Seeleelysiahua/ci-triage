"""Unit tests for timing extraction and duration regression diffing."""

from __future__ import annotations

from pathlib import Path

import pytest

from ci_triage.differ import diff_texts, parse_threshold

FIXTURES = Path(__file__).parent / "fixtures" / "diff"


def test_parse_threshold_variants() -> None:
    t1 = parse_threshold("20%")
    assert t1.min_pct == 20.0 and t1.min_delta_ms is None

    t2 = parse_threshold("2s")
    assert t2.min_pct is None and t2.min_delta_ms == 2000.0

    t3 = parse_threshold("25%,500ms")
    assert t3.min_pct == 25.0 and t3.min_delta_ms == 500.0
    assert t3.matches(delta_ms=600.0, pct_change=5.0) is True
    assert t3.matches(delta_ms=100.0, pct_change=30.0) is True
    assert t3.matches(delta_ms=100.0, pct_change=10.0) is False
    assert t3.matches(delta_ms=-500.0, pct_change=-50.0) is False

    with pytest.raises(ValueError):
        parse_threshold("not-a-threshold")


def test_diff_gha_steps_handles_reordering_added_removed_and_threshold() -> None:
    base = (FIXTURES / "gha_ci_baseline.log").read_bytes()
    curr = (FIXTURES / "gha_ci_current.log").read_bytes()

    report = diff_texts(
        base,
        curr,
        baseline_source="gha_ci_baseline.log",
        current_source="gha_ci_current.log",
        threshold=parse_threshold("20%,2s"),
    )

    assert report.summary.matched_count == 7
    assert report.summary.added_count == 1
    assert report.summary.removed_count == 1
    assert report.summary.improved_count == 1
    # Only "Run integration tests" (+16.5s, +137.5%) and "Build Docker image" (+6.0s, +33.3%) exceed 20% or 2s
    assert [r.name for r in report.regressions] == [
        "Run integration tests",
        "Build Docker image",
    ]
    assert report.regressions[0].delta_ms == pytest.approx(16500.0, abs=100.0)
    assert report.regressions[0].pct_change == pytest.approx(137.5, abs=1.0)
    assert [a.name for a in report.added] == ["SBOM license check"]
    assert [r.name for r in report.removed] == ["Legacy security audit"]


def test_diff_pytest_test_case_durations() -> None:
    base = (FIXTURES / "pytest_durations_baseline.log").read_bytes()
    curr = (FIXTURES / "pytest_durations_current.log").read_bytes()

    report = diff_texts(
        base,
        curr,
        threshold=parse_threshold("20%"),
        kind="test",
    )

    assert report.summary.matched_count == 4
    assert [r.name for r in report.regressions] == [
        "tests/test_search.py::test_fulltext_index",
        "tests/test_export.py::test_csv_stream",
    ]
    assert report.regressions[0].baseline_ms == pytest.approx(450.0)
    assert report.regressions[0].current_ms == pytest.approx(3820.0)
    assert [a.name for a in report.added] == ["tests/test_search.py::test_vector_ranking"]
    assert [r.name for r in report.removed] == ["tests/test_legacy.py::test_old_xml_feed"]


def test_diff_junit_xml_regressions_and_improvements() -> None:
    base = (FIXTURES / "junit_baseline.xml").read_bytes()
    curr = (FIXTURES / "junit_current.xml").read_bytes()

    report = diff_texts(
        base,
        curr,
        baseline_source="junit_baseline.xml",
        current_source="junit_current.xml",
        threshold=parse_threshold("20%"),
    )

    assert report.summary.matched_count == 3
    assert [r.name for r in report.regressions] == [
        "tests.test_search::test_fulltext_index",
        "tests.test_export::test_csv_stream",
    ]
    assert len(report.improvements) == 1
    assert report.improvements[0].name == "tests.test_auth::test_bcrypt_hash"
    assert report.improvements[0].delta_ms == pytest.approx(-1650.0)
    assert [a.name for a in report.added] == ["tests.test_search::test_vector_search"]
    assert [r.name for r in report.removed] == ["tests.test_legacy::test_xml_feed"]

