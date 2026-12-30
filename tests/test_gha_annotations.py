"""Unit tests for the GitHub Actions workflow command annotations formatter."""

from __future__ import annotations

from ci_triage.failure_diff import (
    FailureDiffReport,
    FailureDiffSummary,
    FingerprintedFailure,
)
from ci_triage.flaky import FlakyEntry, FlakyReport
from ci_triage.formatters.gha_annotations import (
    _escape_data,
    _escape_property,
    format_analysis_gha,
    format_diff_gha,
    format_failure_diff_gha,
    format_flaky_gha,
)
from ci_triage.models import (
    AnalysisReport,
    AnalysisSummary,
    DiffEntry,
    DiffReport,
    DiffSummary,
    FailureItem,
    Location,
    ThresholdSpec,
)


def _make_analysis_report(
    failures: list[FailureItem], *, source: str = "ci.log"
) -> AnalysisReport:
    return AnalysisReport(
        source=source,
        status="failed" if failures else "passed",
        frameworks=sorted({f.framework for f in failures}),
        summary=AnalysisSummary(
            raw_lines=100,
            cleaned_lines=80,
            noise_lines_removed=20,
            total_failures=sum(f.occurrences for f in failures),
            unique_failures=len(failures),
            parse_time_ms=1.5,
        ),
        failures=failures,
    )


def _make_diff_report(regressions: list[DiffEntry]) -> DiffReport:
    return DiffReport(
        baseline="base.log",
        current="curr.log",
        threshold=ThresholdSpec(min_pct=20.0),
        summary=DiffSummary(
            matched_count=len(regressions),
            regressed_count=len(regressions),
            improved_count=0,
            added_count=0,
            removed_count=0,
            baseline_total_ms=1000.0,
            current_total_ms=2500.0,
            total_delta_ms=1500.0,
            total_pct_change=150.0,
        ),
        regressions=regressions,
        added=[],
        removed=[],
    )


def test_escape_helpers() -> None:
    assert _escape_data("50% done\r\nnext: a, b") == "50%25 done%0D%0Anext: a, b"
    assert _escape_data("%0A literal") == "%250A literal"
    assert (
        _escape_property("C:\\a:b, 100%\r\nline2")
        == "C%3A\\a%3Ab%2C 100%25%0D%0Aline2"
    )
    assert _escape_property("a:b,c%d\re\nf") == "a%3Ab%2Cc%25d%0De%0Af"


def test_format_analysis_gha_locations_and_omissions() -> None:
    failures = [
        FailureItem(
            framework="pytest",
            target="tests/test_math.py::test_add",
            message="assert 1 == 2",
            error_type="AssertionError",
            location=Location(file="src/math.py", line=42, column=7),
        ),
        FailureItem(
            framework="tsc",
            target="src/index.ts",
            message="TS2322: Type string is not assignable",
            error_code="TS2322",
            location=Location(file="src/index.ts", line=10, column=None),
            occurrences=3,
        ),
        FailureItem(
            framework="cargo",
            target="crate::parse",
            message="mismatched types",
            location=Location(file="src/lib.rs", line=None, column=5),
        ),
        FailureItem(
            framework="generic",
            target="build-step",
            message="exit code 1",
            location=None,
        ),
    ]
    out = format_analysis_gha(_make_analysis_report(failures))
    lines = out.splitlines()
    assert len(lines) == 4
    assert lines[0] == (
        "::error file=src/math.py,line=42,col=7,"
        "title=[pytest] tests/test_math.py%3A%3Atest_add::AssertionError: assert 1 == 2"
    )
    assert lines[1] == (
        "::error file=src/index.ts,line=10,title=[tsc] src/index.ts::"
        "TS2322: Type string is not assignable (x3)"
    )
    assert lines[2] == (
        "::error file=src/lib.rs,title=[cargo] crate%3A%3Aparse::mismatched types"
    )
    assert lines[3] == "::error title=[generic] build-step::exit code 1"


def test_format_analysis_gha_windows_paths_and_special_chars() -> None:
    item = FailureItem(
        framework="dotnet",
        target="Suite,Case:100%",
        message="expected 100%\r\ngot 50%",
        location=Location(file=r"C:\work\app\src\a,b.cs", line=15, column=3),
    )
    out = format_analysis_gha(_make_analysis_report([item]))
    assert "\n" not in out and "\r" not in out
    assert out == (
        "::error file=C%3A/work/app/src/a%2Cb.cs,line=15,col=3,"
        "title=[dotnet] Suite%2CCase%3A100%25::expected 100%25%0D%0Agot 50%25"
    )


def test_format_analysis_gha_clean_report() -> None:
    out = format_analysis_gha(_make_analysis_report([], source="runs/build.log"))
    assert out == "::notice title=ci-triage::No failures detected (runs/build.log)"


def test_format_diff_gha_regressions_and_clean() -> None:
    entries = [
        DiffEntry(
            name="Run pytest: unit, fast",
            kind="step",
            baseline_ms=1000.0,
            current_ms=2500.0,
            delta_ms=1500.0,
            pct_change=150.0,
        ),
        DiffEntry(
            name="Long build",
            kind="step",
            baseline_ms=0.0,
            current_ms=65000.0,
            delta_ms=65000.0,
            pct_change=None,
        ),
    ]
    lines = format_diff_gha(_make_diff_report(entries)).splitlines()
    assert len(lines) == 2
    assert lines[0] == (
        "::warning title=CI Duration Regression%3A Run pytest%3A unit%2C fast::"
        "1.00s -> 2.50s (+1.50s, +150.0%25)"
    )
    assert lines[1] == (
        "::warning title=CI Duration Regression%3A Long build::"
        "0ms -> 1m05.0s (+1m05.0s, n/a)"
    )

    clean = format_diff_gha(_make_diff_report([]))
    assert clean == "::notice title=ci-triage diff::No duration regressions matched threshold"


def test_format_failure_diff_gha_new_existing_and_clean() -> None:
    new_ff = FingerprintedFailure(
        fingerprint="aaaa1111bbbb2222",
        item=FailureItem(
            framework="pytest",
            target="tests/test_api.py::test_new",
            message="status 500 != 200",
            location=Location(file=r"tests\test_api.py", line=19, column=4),
        ),
    )
    existing_ff = FingerprintedFailure(
        fingerprint="cccc3333dddd4444",
        item=FailureItem(
            framework="jest",
            target="auth.spec.ts",
            message="timeout",
            location=Location(file="src/auth.spec.ts", line=8),
        ),
    )

    report_with_new = FailureDiffReport(
        baseline="base.log",
        current="pr.log",
        summary=FailureDiffSummary(1, 2, 1, 1, 0),
        new_failures=[new_ff],
        existing_failures=[existing_ff],
        fixed_failures=[],
    )
    out_default = format_failure_diff_gha(report_with_new)
    assert out_default == (
        "::error file=tests/test_api.py,line=19,col=4,"
        "title=[NEW] [pytest] tests/test_api.py%3A%3Atest_new::status 500 != 200"
    )

    out_with_existing = format_failure_diff_gha(report_with_new, include_existing=True)
    lines = out_with_existing.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("::error ")
    assert lines[1] == (
        "::warning file=src/auth.spec.ts,line=8,"
        "title=[EXISTING] [jest] auth.spec.ts::timeout"
    )

    report_clean = FailureDiffReport(
        baseline="base.log",
        current="pr.log",
        summary=FailureDiffSummary(2, 1, 0, 1, 1),
        new_failures=[],
        existing_failures=[existing_ff],
        fixed_failures=[],
    )
    assert format_failure_diff_gha(report_clean) == (
        "::notice title=ci-triage diff-failures::"
        "No new failures (1 pre-existing, 1 fixed)"
    )
    both_lines = format_failure_diff_gha(report_clean, include_existing=True).splitlines()
    assert len(both_lines) == 2
    assert both_lines[0].startswith("::warning ")
    assert both_lines[1].startswith("::notice ")


def test_format_flaky_gha_entries_and_clean() -> None:
    flaky = FlakyEntry(
        name="tests/test_net.py::test_retry",
        runs=5,
        pass_count=3,
        fail_count=2,
        skip_count=0,
        flips=3,
        flip_rate=0.75,
        pass_rate=0.6,
        history="✓✗✓✗✓",
        is_flaky=True,
    )
    always_fail = FlakyEntry(
        name="tests/test_broken.py::test_bad",
        runs=5,
        pass_count=0,
        fail_count=5,
        skip_count=0,
        flips=0,
        flip_rate=0.0,
        pass_rate=0.0,
        history="✗✗✗✗✗",
        is_flaky=False,
    )
    report = FlakyReport(
        sources=["r1.log", "r2.log", "r3.log", "r4.log", "r5.log"],
        total_tests=10,
        flaky_count=1,
        always_failing_count=1,
        entries=[flaky, always_fail],
    )
    out = format_flaky_gha(report)
    assert out == (
        "::warning title=Flaky Test%3A tests/test_net.py%3A%3Atest_retry::"
        "3 flips (75%25), pass rate 60%25, history ✓✗✓✗✓"
    )

    clean_report = FlakyReport(
        sources=["r1.log", "r2.log"],
        total_tests=4,
        flaky_count=0,
        always_failing_count=1,
        entries=[always_fail],
    )
    assert format_flaky_gha(clean_report) == (
        "::notice title=ci-triage flaky::No flaky tests detected (2 runs, 4 tests)"
    )
