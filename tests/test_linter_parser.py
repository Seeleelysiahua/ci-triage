"""Unit tests for the Ruff & ESLint linter parser (`ci_triage.parsers.linter_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "linter"


def test_ruff_full_and_concise_noisy_gha_log() -> None:
    raw = (FIXTURES / "ruff_noisy_gha.log").read_bytes()
    report = analyze_text(raw, source="ruff_noisy_gha.log")

    assert report.status == "failed"
    assert report.frameworks == ["ruff"]
    assert report.summary.raw_lines > 3000
    assert report.summary.unique_failures == 3

    codes = [f.error_code for f in report.failures]
    assert codes == ["F841", "F401", "B006"]
    assert report.failures[0].location is not None
    assert report.failures[0].location.format() == "src/billing/tax.py:42:9"
    assert report.failures[0].step == "Ruff lint check"


def test_eslint_stylish_errors_only_ignores_warnings() -> None:
    raw = (FIXTURES / "eslint_stylish_noisy.log").read_bytes()
    report = analyze_text(raw, source="eslint_stylish_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["eslint"]
    # 3 errors extracted; the 1 warning (`no-console`) must be excluded
    assert report.summary.unique_failures == 3

    rules = [f.error_code for f in report.failures]
    assert rules == [
        "@typescript-eslint/no-unused-vars",
        "@typescript-eslint/no-floating-promises",
        "prefer-const",
    ]
    assert report.failures[0].location is not None
    assert report.failures[0].location.format() == "/workspace/src/components/Checkout.tsx:42:15"

    # Alias `--framework eslint` works
    forced = analyze_text(raw, framework="eslint")
    assert forced.status == "failed"
    assert len(forced.failures) == 3
