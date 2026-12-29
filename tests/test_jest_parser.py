"""Unit tests for the Jest / Vitest failure parser (`ci_triage.parsers.jest_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "jest"


def test_jest_noisy_gha_multi_failure_log() -> None:
    raw = (FIXTURES / "jest_gha_multi_failure_noisy.log").read_bytes()
    report = analyze_text(raw, source="jest_gha_multi_failure_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["jest"]
    assert report.summary.raw_lines > 3000
    assert report.summary.unique_failures == 3

    first, second, third = report.failures
    assert "CartSummary › calculates discount with promo code" in first.target
    assert first.location is not None
    assert first.location.format() == "src/components/Cart.test.tsx:48:19"
    assert first.error_type == "AssertionError"
    assert "Expected: 85" in first.message
    assert first.step == "Run Jest unit tests"
    assert first.command == "npx jest --ci --reporters=default"

    assert second.location is not None
    assert second.location.format() == "src/utils/pricing.ts:22:14"
    assert second.error_type == "TypeError"
    assert "reading 'price'" in second.message

    assert "Test suite failed to run" in third.target
    assert third.location is not None
    assert third.location.format() == "src/api/webhook.test.ts:3:1"
    assert third.error_type == "SyntaxError"


def test_vitest_failures_and_alias_selection() -> None:
    raw = (FIXTURES / "vitest_failures_noisy.log").read_bytes()
    report = analyze_text(raw, source="vitest_failures_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["vitest"]
    assert report.summary.unique_failures == 2

    first, second = report.failures
    assert first.framework == "vitest"
    assert first.target == "src/auth/service.test.ts > AuthService > refreshes expired token"
    assert first.location is not None
    assert first.location.format() == "src/auth/service.test.ts:63:22"
    assert first.error_type == "AssertionError"
    assert "expected 401 to be 200" in first.message

    assert second.location is not None
    assert second.location.format() == "src/auth/service.ts:41:11"
    assert second.location.function == "AuthService.verify"
    assert "ERR_CRYPTO_INVALID" in second.message

    # Forced framework via alias "vitest" must work
    forced = analyze_text(raw, framework="vitest")
    assert forced.status == "failed"
    assert len(forced.failures) == 2
