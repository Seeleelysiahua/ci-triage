"""Tests for interactive HTML5 formatters for `trend` and `batch` (v0.6.0)."""

from __future__ import annotations

from ci_triage.batch import BatchCluster, BatchLogResult, BatchReport, BatchSummary
from ci_triage.formatters.html_reports_v6 import format_batch_html, format_trend_html
from ci_triage.models import (
    FailureItem,
    Location,
    ThresholdSpec,
    TrendEntry,
    TrendReport,
)


def test_format_trend_html_populated_and_svg_sparklines() -> None:
    report = TrendReport(
        sources=["run1.log", "run2.log", "run3.log"],
        threshold=ThresholdSpec(min_pct=20.0),
        run_totals_ms=[10_000.0, 12_500.0, 18_000.0],
        entries=[
            TrendEntry(
                name="Run integration tests",
                kind="step",
                series_ms=[4000.0, 6000.0, 9500.0],
                first_ms=4000.0,
                median_ms=6000.0,
                last_ms=9500.0,
                delta_ms=5500.0,
                pct_change=137.5,
                sparkline="▁▄█",
                monotonic_slowdown=True,
            )
        ],
        total_tracked=8,
        regressed_count=1,
    )
    out = format_trend_html(report)
    assert out.startswith("<!DOCTYPE html>")
    assert "<svg" in out and "<polyline" in out
    assert "Run integration tests" in out
    assert "monotonic" in out
    assert "137.5%" in out


def test_format_trend_html_clean_empty() -> None:
    report = TrendReport(
        sources=["r1.log", "r2.log"],
        threshold=ThresholdSpec(),
        run_totals_ms=[1000.0, 900.0],
        entries=[],
        total_tracked=4,
        regressed_count=0,
    )
    out = format_trend_html(report)
    assert "Stable" in out
    assert "No slowing duration trends" in out


def test_format_batch_html_populated_and_clean() -> None:
    item = FailureItem(
        framework="pytest",
        target="tests/test_api.py::test_auth",
        message="AssertionError: 401 != 200",
        location=Location(file="src/api.py", line=42),
        error_type="AssertionError",
        context=["assert resp.status == 200", "E   AssertionError: 401 != 200"],
        occurrences=2,
    )
    report = BatchReport(
        summary=BatchSummary(
            total_logs=2,
            failed_logs=1,
            passed_logs=1,
            total_failures=2,
            unique_clusters=1,
            parse_time_ms=14.2,
        ),
        logs=[
            BatchLogResult("py311.log", "failed", ["pytest"], 2, 1, 8.1),
            BatchLogResult("py312.log", "passed", ["pytest"], 0, 0, 6.1),
        ],
        clusters=[BatchCluster("a1b2c3d4e5f60718", item, ["py311.log"])],
    )
    out = format_batch_html(report)
    assert out.startswith("<!DOCTYPE html>")
    assert "1/2 FAILED" in out
    assert "a1b2c3d4e5f60718" in out
    assert "src/api.py:42" in out
    assert "<details>" in out

    clean = BatchReport(
        summary=BatchSummary(1, 0, 1, 0, 0, 2.0),
        logs=[BatchLogResult("ok.log", "passed", ["pytest"], 0, 0, 2.0)],
        clusters=[],
    )
    clean_out = format_batch_html(clean)
    assert "ALL 1 PASSED" in clean_out
    assert "No failures detected" in clean_out


def test_html_v6_reports_xss_escaped() -> None:
    payload = '<script>alert("xss")</script>"><img src=x onerror=alert(1)>'
    trend = TrendReport(
        sources=[payload, "run2.log"],
        threshold=ThresholdSpec(),
        run_totals_ms=[100.0, 200.0],
        entries=[
            TrendEntry(
                name=payload,
                kind="step",
                series_ms=[100.0, 200.0],
                first_ms=100.0,
                median_ms=150.0,
                last_ms=200.0,
                delta_ms=100.0,
                pct_change=100.0,
                sparkline="▁█",
                monotonic_slowdown=True,
            )
        ],
        total_tracked=1,
        regressed_count=1,
    )
    t_html = format_trend_html(trend)
    assert "<script>alert" not in t_html
    assert "onerror=alert(1)>" not in t_html
    assert "&lt;script&gt;alert" in t_html

    batch = BatchReport(
        summary=BatchSummary(1, 1, 0, 1, 1, 1.0),
        logs=[BatchLogResult(payload, "failed", [payload], 1, 1, 1.0)],
        clusters=[
            BatchCluster(
                payload,
                FailureItem(
                    framework=payload,
                    target=payload,
                    message=payload,
                    location=Location(file=payload, line=1),
                    error_type=payload,
                    context=[payload],
                ),
                [payload],
            )
        ],
    )
    b_html = format_batch_html(batch)
    assert "<script>alert" not in b_html
    assert "onerror=alert(1)>" not in b_html
    assert "&lt;script&gt;alert" in b_html
