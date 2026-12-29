"""Unit tests for the Go (`go test` / `go build`) parser and timing extraction."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.timing import extract_timings

FIXTURES = Path(__file__).parent / "fixtures" / "go"


def test_go_test_noisy_gha_failures_and_panics() -> None:
    raw = (FIXTURES / "go_test_noisy_gha.log").read_bytes()
    report = analyze_text(raw, source="go_test_noisy_gha.log")

    assert report.status == "failed"
    assert report.frameworks == ["go"]
    assert report.summary.raw_lines > 3000
    # Parent TestOrderCheckout wrapper should be skipped in favor of leaf subtest + TestSliceBounds
    assert report.summary.unique_failures == 2

    sub, pan = report.failures
    assert sub.target == "TestOrderCheckout/expired_coupon"
    assert sub.location is not None
    assert sub.location.format() == "order_test.go:84"
    assert "expected status 200, got 422" in sub.message

    assert pan.target == "TestSliceBounds"
    assert pan.error_type == "GoPanic"
    assert pan.location is not None
    assert pan.location.format() == "pkg/engine/slice.go:42"
    assert "index out of range" in pan.message


def test_go_build_compiler_errors() -> None:
    raw = (FIXTURES / "go_build_errors.log").read_bytes()
    report = analyze_text(raw, source="go_build_errors.log")

    assert report.status == "failed"
    assert report.frameworks == ["go"]
    assert report.summary.unique_failures == 2
    assert report.failures[0].location is not None
    assert report.failures[0].location.format() == "pkg/api/handler.go:53:12"
    assert "undefined: ValidateToken" in report.failures[0].message


def test_go_test_timings_extracted() -> None:
    raw = (FIXTURES / "go_test_noisy_gha.log").read_bytes()
    cleaned = clean_log(raw, parse_timestamps=True)
    timings = extract_timings(cleaned, kind="test")
    by_name = {t.name: t.duration_ms for t in timings}
    assert by_name["TestOrderCheckout/expired_coupon"] == 140.0
    assert by_name["TestOrderCheckout"] == 150.0
