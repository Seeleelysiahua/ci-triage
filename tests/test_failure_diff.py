"""Unit and integration tests for ci_triage.failure_diff."""

from __future__ import annotations

import json
import re

import pytest

from ci_triage.config import CustomRule
from ci_triage.failure_diff import (
    FailureDiffReport,
    FailureDiffSummary,
    FingerprintedFailure,
    diff_failure_logs,
    diff_failure_reports,
    failure_fingerprint,
    format_failure_diff_json,
    format_failure_diff_markdown,
    format_failure_diff_report,
    format_failure_diff_text,
)
from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem, Location


def _make_item(
    *,
    framework: str = "pytest",
    target: str = "tests/test_auth.py::test_login",
    message: str = "AssertionError: expected 200, got 401",
    file: str | None = "src/app/auth.py",
    line: int | None = 42,
    column: int | None = None,
    function: str | None = None,
    error_type: str | None = "AssertionError",
    error_code: str | None = None,
    step: str | None = None,
    command: str | None = None,
    context: list[str] | None = None,
    occurrences: int = 1,
    related_targets: list[str] | None = None,
) -> FailureItem:
    loc = (
        Location(file=file, line=line, column=column, function=function)
        if file is not None
        else None
    )
    return FailureItem(
        framework=framework,
        target=target,
        message=message,
        location=loc,
        error_type=error_type,
        error_code=error_code,
        step=step,
        command=command,
        context=list(context) if context else [],
        occurrences=occurrences,
        related_targets=list(related_targets) if related_targets else [],
    )


def _make_report(source: str, failures: list[FailureItem]) -> AnalysisReport:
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


# ---------------------------------------------------------------------------
# Fingerprinting tests
# ---------------------------------------------------------------------------


class TestFailureFingerprint:
    def test_deterministic_16_char_hex(self) -> None:
        item = _make_item()
        fp1 = failure_fingerprint(item)
        fp2 = failure_fingerprint(item)
        assert fp1 == fp2
        assert re.fullmatch(r"[0-9a-f]{16}", fp1)

    def test_normalizes_volatile_memory_addresses(self) -> None:
        a = _make_item(
            message="AssertionError: <Session object at 0x7f9a8b4c2d10> != <Session object at 0x104a8c310>"
        )
        b = _make_item(
            message="AssertionError: <Session object at 0x00007ff6deadbeef> != <Session object at 0XABCDEF1234>"
        )
        assert failure_fingerprint(a) == failure_fingerprint(b)

    def test_windows_and_posix_path_parity_in_location(self) -> None:
        win = _make_item(file=r".\src\app\auth.py", line=42, column=1)
        posix = _make_item(file="src/app/auth.py", line=42, column=15)
        nested_dot = _make_item(file="./src/./app//auth.py", line=42)
        assert failure_fingerprint(win) == failure_fingerprint(posix)
        assert failure_fingerprint(posix) == failure_fingerprint(nested_dot)

    def test_windows_and_posix_path_parity_in_target_and_message(self) -> None:
        win = _make_item(
            file=None,
            target=r".\tests\unit\test_io.py::test_read",
            message=r"FileNotFoundError: missing config\prod\db.toml",
        )
        posix = _make_item(
            file=None,
            target="tests/unit/test_io.py::test_read",
            message="FileNotFoundError: missing config/prod/db.toml",
        )
        assert failure_fingerprint(win) == failure_fingerprint(posix)

    def test_normalizes_whitespace_in_message(self) -> None:
        a = _make_item(message="  TypeError:\t unsupported   operand\n  type(s)  ")
        b = _make_item(message="TypeError: unsupported operand type(s)")
        assert failure_fingerprint(a) == failure_fingerprint(b)

    def test_target_fallback_normalizes_volatile_addresses(self) -> None:
        a = _make_item(file=None, target="tests/test_x.py::test_param[<Obj at 0x7f123456>]")
        b = _make_item(file=None, target="tests/test_x.py::test_param[<Obj at 0x9a8b7c6d>]")
        assert failure_fingerprint(a) == failure_fingerprint(b)

    def test_distinct_root_causes_produce_distinct_fingerprints(self) -> None:
        base = failure_fingerprint(_make_item())
        diff_fw = failure_fingerprint(_make_item(framework="jest"))
        diff_line = failure_fingerprint(_make_item(line=99))
        diff_err = failure_fingerprint(_make_item(error_type="ValueError"))
        diff_code = failure_fingerprint(_make_item(error_code="TS2322"))
        diff_msg = failure_fingerprint(_make_item(message="AssertionError: expected 200, got 500"))
        assert len({base, diff_fw, diff_line, diff_err, diff_code, diff_msg}) == 6

    def test_framework_case_insensitive(self) -> None:
        a = _make_item(framework="PyTest")
        b = _make_item(framework="pytest")
        assert failure_fingerprint(a) == failure_fingerprint(b)


# ---------------------------------------------------------------------------
# Report-level diff tests
# ---------------------------------------------------------------------------


class TestDiffFailureReports:
    def test_classifies_new_existing_and_fixed(self) -> None:
        kept_base = _make_item(
            target="tests/test_a.py::test_kept",
            file=r"src\core.py",
            line=10,
            message="RuntimeError: bad state at 0x7f1111111111",
            error_type="RuntimeError",
        )
        kept_curr = _make_item(
            target="tests/test_a.py::test_kept",
            file="src/core.py",
            line=10,
            message="RuntimeError: bad state at 0x7f2222222222",
            error_type="RuntimeError",
            occurrences=3,
        )
        fixed_item = _make_item(
            target="tests/test_b.py::test_fixed",
            file="src/legacy.py",
            line=55,
            message="KeyError: 'token'",
            error_type="KeyError",
        )
        new_item = _make_item(
            target="tests/test_c.py::test_new",
            file="src/payments.py",
            line=88,
            message="ZeroDivisionError: division by zero",
            error_type="ZeroDivisionError",
        )

        report = diff_failure_reports(
            _make_report("base.log", [kept_base, fixed_item]),
            _make_report("curr.log", [kept_curr, new_item]),
        )

        assert report.baseline == "base.log"
        assert report.current == "curr.log"
        assert report.summary == FailureDiffSummary(
            baseline_count=2,
            current_count=2,
            new_count=1,
            existing_count=1,
            fixed_count=1,
        )
        assert [f.item.target for f in report.new_failures] == ["tests/test_c.py::test_new"]
        assert [f.item.target for f in report.existing_failures] == ["tests/test_a.py::test_kept"]
        assert report.existing_failures[0].item.occurrences == 3
        assert [f.item.target for f in report.fixed_failures] == ["tests/test_b.py::test_fixed"]

    def test_all_fixed_passing_current_report(self) -> None:
        f1 = _make_item(target="tests/test_1.py::test_one", line=10)
        f2 = _make_item(target="tests/test_2.py::test_two", line=20)
        report = diff_failure_reports(
            _make_report("base.log", [f1, f2]),
            _make_report("curr.log", []),
        )
        assert report.summary.baseline_count == 2
        assert report.summary.current_count == 0
        assert report.summary.new_count == 0
        assert report.summary.existing_count == 0
        assert report.summary.fixed_count == 2
        assert report.new_failures == []
        assert report.existing_failures == []
        assert len(report.fixed_failures) == 2

    def test_deduplicates_identical_fingerprints_within_single_report(self) -> None:
        dup1 = _make_item(message="ValueError: obj at 0x11111111")
        dup2 = _make_item(message="ValueError: obj at 0x22222222")
        report = diff_failure_reports(
            _make_report("base.log", [dup1, dup2]),
            _make_report("curr.log", [dup2]),
        )
        assert report.summary.baseline_count == 1
        assert report.summary.current_count == 1
        assert report.summary.existing_count == 1
        assert report.summary.new_count == 0
        assert report.summary.fixed_count == 0

    def test_to_dict_schema(self) -> None:
        new_item = _make_item(target="tests/test_new.py::test_boom")
        report = diff_failure_reports(
            _make_report("base.log", []),
            _make_report("curr.log", [new_item]),
        )
        data = report.to_dict()
        assert data["schema_version"] == "1.0"
        assert data["command"] == "diff-failures"
        assert data["baseline"] == "base.log"
        assert data["current"] == "curr.log"
        assert data["summary"] == {
            "baseline_count": 0,
            "current_count": 1,
            "new_count": 1,
            "existing_count": 0,
            "fixed_count": 0,
        }
        assert len(data["new_failures"]) == 1
        entry = data["new_failures"][0]
        assert entry["fingerprint"] == failure_fingerprint(new_item)
        assert entry["target"] == "tests/test_new.py::test_boom"
        assert data["existing_failures"] == []
        assert data["fixed_failures"] == []


# ---------------------------------------------------------------------------
# End-to-end log diffing tests
# ---------------------------------------------------------------------------

_PYTEST_BASELINE = """\
============================= test session starts ==============================
collected 3 items

tests/test_math.py .FF                                                   [100%]

=================================== FAILURES ===================================
_______________________________ test_div_by_zero _______________________________

    def test_div_by_zero():
>       assert 1 / 0 == 0
E       ZeroDivisionError: division by zero

tests/test_math.py:12: ZeroDivisionError
______________________________ test_object_check _______________________________

    def test_object_check():
>       assert repr(obj) == "expected"
E       AssertionError: <Widget object at 0x7f1122334455> != expected

tests/test_math.py:24: AssertionError
=========================== short test summary info ============================
FAILED tests/test_math.py::test_div_by_zero - ZeroDivisionError: division by zero
FAILED tests/test_math.py::test_object_check - AssertionError: <Widget object at 0x7f1122334455> != expected
========================= 2 failed, 1 passed in 0.14s ==========================
"""

_PYTEST_CURRENT_MIXED = """\
============================= test session starts ==============================
collected 3 items

tests/test_math.py .FF                                                   [100%]

=================================== FAILURES ===================================
______________________________ test_object_check _______________________________

    def test_object_check():
>       assert repr(obj) == "expected"
E       AssertionError: <Widget object at 0x109988776655> != expected

tests/test_math.py:24: AssertionError
________________________________ test_new_bug __________________________________

    def test_new_bug():
>       assert parse("bad") == 42
E       ValueError: invalid literal for int()

tests/test_math.py:38: ValueError
=========================== short test summary info ============================
FAILED tests/test_math.py::test_object_check - AssertionError: <Widget object at 0x109988776655> != expected
FAILED tests/test_math.py::test_new_bug - ValueError: invalid literal for int()
========================= 2 failed, 1 passed in 0.15s ==========================
"""

_PYTEST_CURRENT_ALL_PASSING = """\
============================= test session starts ==============================
collected 3 items

tests/test_math.py ...                                                   [100%]

============================== 3 passed in 0.08s ===============================
"""


class TestDiffFailureLogs:
    def test_pytest_mixed_delta_with_volatile_address(self) -> None:
        report = diff_failure_logs(
            _PYTEST_BASELINE,
            _PYTEST_CURRENT_MIXED,
            baseline_source="main.log",
            current_source="pr.log",
        )
        assert report.baseline == "main.log"
        assert report.current == "pr.log"
        assert report.summary.baseline_count == 2
        assert report.summary.current_count == 2
        assert report.summary.new_count == 1
        assert report.summary.existing_count == 1
        assert report.summary.fixed_count == 1

        assert "test_new_bug" in report.new_failures[0].item.target
        assert "test_object_check" in report.existing_failures[0].item.target
        assert "test_div_by_zero" in report.fixed_failures[0].item.target

    def test_all_fixed_passing_current_log(self) -> None:
        report = diff_failure_logs(
            _PYTEST_BASELINE.encode("utf-8"),
            _PYTEST_CURRENT_ALL_PASSING.encode("utf-8"),
            baseline_source="base.log",
            current_source="curr.log",
        )
        assert report.summary.baseline_count == 2
        assert report.summary.current_count == 0
        assert report.summary.new_count == 0
        assert report.summary.existing_count == 0
        assert report.summary.fixed_count == 2
        assert report.new_failures == []
        assert report.existing_failures == []
        assert len(report.fixed_failures) == 2

    def test_ignore_patterns_and_custom_rules(self) -> None:
        rule = CustomRule(
            name="custom-boom",
            pattern=r"^BOOM:\s+(?P<file>[^:]+):(?P<line>\d+):\s+(?P<message>.+)$",
            error_type="BoomError",
        )
        base_log = "BOOM: src/a.py:10: flaky timeout\nBOOM: src/b.py:20: real bug\n"
        curr_log = "BOOM: src/a.py:10: flaky timeout\nBOOM: src/c.py:30: new crash\n"

        report = diff_failure_logs(
            base_log,
            curr_log,
            ignore_patterns=[r"flaky timeout"],
            custom_rules=[rule],
        )
        assert report.summary.baseline_count == 1
        assert report.summary.current_count == 1
        assert report.summary.new_count == 1
        assert report.summary.existing_count == 0
        assert report.summary.fixed_count == 1
        assert "new crash" in report.new_failures[0].item.message
        assert "real bug" in report.fixed_failures[0].item.message


# ---------------------------------------------------------------------------
# Formatter tests
# ---------------------------------------------------------------------------


class TestFailureDiffFormatters:
    @pytest.fixture
    def sample_report(self) -> FailureDiffReport:
        new_item = _make_item(
            target="tests/test_api.py::test_create",
            file="src/api.py",
            line=77,
            function="create_user",
            error_type="AssertionError",
            message="expected <Response 201>, got <Response 500> | body='err'",
            step="Run pytest",
            command="pytest -q",
            context=["    res = client.post('/users')", "```triple backticks```"],
            occurrences=2,
            related_targets=["tests/test_api.py::test_update"],
        )
        existing_item = _make_item(
            target="tests/test_db.py::test_pool",
            file="src/db.py",
            line=15,
            error_type="TimeoutError",
            message="connection pool exhausted",
        )
        fixed_item = _make_item(
            target="tests/test_auth.py::test_jwt",
            file="src/auth.py",
            line=33,
            error_code="E501",
            error_type=None,
            message="signature expired",
        )
        return diff_failure_reports(
            _make_report("baseline.log", [existing_item, fixed_item]),
            _make_report("current.log", [existing_item, new_item]),
        )

    def test_text_formatter_plain_and_color(self, sample_report: FailureDiffReport) -> None:
        plain = format_failure_diff_text(sample_report, color=False)
        assert "\x1b[" not in plain
        assert "ci-triage diff-failures" in plain
        assert "NEW FAILURES (1):" in plain
        assert "PRE-EXISTING (1):" in plain
        assert "FIXED (1):" in plain
        assert sample_report.new_failures[0].fingerprint in plain
        assert "src/api.py:77 (in create_user)" in plain
        assert "tests/test_db.py::test_pool" in plain
        assert "tests/test_auth.py::test_jwt" in plain

        colored = format_failure_diff_text(sample_report, color=True)
        assert "\x1b[" in colored
        assert "NEW FAILURES (1):" in colored

    def test_text_formatter_all_fixed_and_empty(self) -> None:
        fixed_only = diff_failure_reports(
            _make_report("base.log", [_make_item()]),
            _make_report("curr.log", []),
        )
        out_fixed = format_failure_diff_text(fixed_only, color=False)
        assert "ALL FIXED" in out_fixed
        assert "No new failures introduced." in out_fixed
        assert "FIXED (1):" in out_fixed

        empty = diff_failure_reports(
            _make_report("base.log", []),
            _make_report("curr.log", []),
        )
        out_empty = format_failure_diff_text(empty, color=False)
        assert "NO FAILURES" in out_empty
        assert "No failures detected in baseline or current run." in out_empty

    def test_json_formatter_round_trip(self, sample_report: FailureDiffReport) -> None:
        raw = format_failure_diff_json(sample_report)
        parsed = json.loads(raw)
        assert parsed == sample_report.to_dict()
        assert parsed["command"] == "diff-failures"
        assert parsed["schema_version"] == "1.0"
        assert parsed["summary"]["new_count"] == 1
        assert parsed["summary"]["existing_count"] == 1
        assert parsed["summary"]["fixed_count"] == 1
        assert len(parsed["new_failures"][0]["fingerprint"]) == 16

    def test_markdown_formatter_tables_details_and_html_escape(
        self, sample_report: FailureDiffReport
    ) -> None:
        md = format_failure_diff_markdown(sample_report)
        assert "### CI Failure Diff" in md
        assert "#### New Failures (1)" in md
        assert "| # | Fingerprint | Framework | Target | Location | Error |" in md
        assert "<details>" in md
        assert "</details>" in md
        assert "Pre-existing Failures (1)" in md
        assert "Fixed Failures (1)" in md
        # Verify HTML escaping of <Response 201> and pipe escaping in table
        assert "&lt;Response 201&gt;" in md
        assert "\\|" in md
        # Verify dynamic code fence handles triple backticks in context
        assert "````text" in md

    def test_markdown_escapes_html_in_summary_target(self) -> None:
        xss_item = _make_item(
            target="tests/test_x.py::test[<script>alert(1)</script>]",
            file="src/x.py",
            line=5,
            message="failed on <img src=x>",
        )
        report = diff_failure_reports(
            _make_report("base.log", []),
            _make_report("curr.log", [xss_item]),
        )
        md = format_failure_diff_markdown(report)
        assert "<script>" not in md
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in md
        assert "&lt;img src=x&gt;" in md

    def test_markdown_all_fixed_and_empty(self) -> None:
        all_fixed = diff_failure_reports(
            _make_report("base.log", [_make_item()]),
            _make_report("curr.log", []),
        )
        md_fixed = format_failure_diff_markdown(all_fixed)
        assert "All 1 Failure(s) Fixed" in md_fixed
        assert "No new failures introduced." in md_fixed
        assert "Fixed Failures (1)" in md_fixed

        empty = diff_failure_reports(
            _make_report("base.log", []),
            _make_report("curr.log", []),
        )
        md_empty = format_failure_diff_markdown(empty)
        assert "No Failures" in md_empty
        assert "No failures detected in baseline or current run." in md_empty

    def test_format_dispatcher(self, sample_report: FailureDiffReport) -> None:
        assert format_failure_diff_report(sample_report, fmt="text") == format_failure_diff_text(
            sample_report
        )
        assert format_failure_diff_report(sample_report, fmt="json") == format_failure_diff_json(
            sample_report
        )
        assert format_failure_diff_report(
            sample_report, fmt="markdown"
        ) == format_failure_diff_markdown(sample_report)

        with pytest.raises(ValueError, match="Unsupported format"):
            format_failure_diff_report(sample_report, fmt="xml")
