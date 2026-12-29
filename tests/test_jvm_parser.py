"""Unit tests for the Gradle & Maven parser (`ci_triage.parsers.jvm_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "jvm"


def test_gradle_kotlin_compile_and_junit_failure_noisy_log() -> None:
    raw = (FIXTURES / "gradle_kotlin_junit_noisy.log").read_bytes()
    report = analyze_text(raw, source="gradle_kotlin_junit_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["gradle"]
    assert report.summary.raw_lines > 3000
    assert report.summary.unique_failures == 2

    kt, junit = report.failures
    assert kt.location is not None
    assert kt.location.format() == "/workspace/billing/src/main/kotlin/com/acme/OrderService.kt:64:21"
    assert "Unresolved reference: DiscountRule" in kt.message

    assert junit.target == "com.acme.OrderServiceTest > calculatesDiscount()"
    assert junit.location is not None
    assert junit.location.format() == "OrderServiceTest.kt:58"
    assert junit.error_type == "AssertionFailedError"
    assert "expected: <85> but was: <100>" in junit.message


def test_maven_compile_and_surefire_failures() -> None:
    raw = (FIXTURES / "maven_surefire_and_compile.log").read_bytes()
    report = analyze_text(raw, source="maven_surefire_and_compile.log")

    assert report.status == "failed"
    assert report.frameworks == ["maven"]
    assert report.summary.unique_failures == 3

    comp, fail, err = report.failures
    assert comp.location is not None
    assert comp.location.format() == "/workspace/src/main/java/com/acme/Auth.java:42:18"
    assert "cannot find symbol" in comp.message

    assert fail.target == "OrderTest.testTax"
    assert fail.location is not None and fail.location.line == 48
    assert "expected:<10.00> but was:<10.01>" in fail.message

    assert err.target == "OrderTest.testTimeout"
    assert "TimeoutException" in err.message
