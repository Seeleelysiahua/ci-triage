"""Unit tests for the pytest failure parser (`ci_triage.parsers.pytest_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "pytest"


def test_pytest_noisy_gha_multi_failure_log() -> None:
    raw = (FIXTURES / "gha_multi_failure_noisy.log").read_bytes()
    report = analyze_text(raw, source="gha_multi_failure_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["pytest"]
    assert report.summary.raw_lines > 3000
    assert report.summary.noise_lines_removed > 1500
    # 6 total failures: 1 tax_rounding + 4 identical FX_API_KEY + 1 jwt -> 3 unique
    assert report.summary.total_failures == 6
    assert report.summary.unique_failures == 3

    by_target = {f.target: f for f in report.failures}

    tax = by_target["tests/test_billing.py::TestInvoice::test_tax_rounding"]
    assert tax.location is not None
    assert tax.location.format() == "src/billing/tax.py:84"
    assert tax.error_type == "AssertionError"
    assert "Decimal('10.01') == Decimal('10.00')" in tax.message
    assert tax.step == "Run unit tests"
    assert tax.command == "pytest -vv --tb=short"
    # Captured log noise must not leak into context
    assert not any("evaluating invoice tax rule" in line for line in tax.context)

    fx = by_target["tests/test_billing.py::test_currency_rate[usd]"]
    assert fx.occurrences == 4
    assert len(fx.related_targets) == 3
    assert fx.location is not None
    assert fx.location.format() == "src/billing/fx.py:39"
    assert fx.error_type == "KeyError"

    jwt_err = by_target["tests/test_auth.py::test_token_signature"]
    assert jwt_err.location is not None
    assert jwt_err.location.format() == "src/auth/jwt.py:112"
    assert jwt_err.error_type == "ValueError"
    assert "Invalid JWT audience" in jwt_err.message


def test_pytest_recursive_stack_and_collection_error() -> None:
    raw = (FIXTURES / "recursive_and_collection_error.log").read_bytes()
    report = analyze_text(raw, source="recursive_and_collection_error.log", max_context=10)

    assert report.status == "failed"
    assert report.frameworks == ["pytest"]
    assert report.summary.unique_failures == 2

    collection_err = next(f for f in report.failures if "test_migrations.py" in f.target)
    assert collection_err.location is not None
    assert collection_err.location.format() == "src/db/migrate.py:14"
    assert collection_err.error_type == "ModuleNotFoundError"
    assert "alembic_extra" in collection_err.message

    rec_err = next(f for f in report.failures if "test_deep_graph_traversal" in f.target)
    assert rec_err.location is not None
    assert rec_err.location.format() == "src/graph/resolver.py:67"
    assert rec_err.error_type == "RecursionError"
    assert any("repeated cycles" in line for line in rec_err.context)


def test_pytest_tb_no_short_summary_fallback() -> None:
    raw = (
        "=== test session starts ===\n"
        "collected 2 items\n"
        "tests/test_quick.py F.\n"
        "=== short test summary info ===\n"
        "FAILED tests/test_quick.py::test_broken - RuntimeError: boom\n"
        "=== 1 failed, 1 passed in 0.12s ===\n"
    )
    report = analyze_text(raw)
    assert report.status == "failed"
    assert report.frameworks == ["pytest"]
    assert len(report.failures) == 1
    assert report.failures[0].target == "tests/test_quick.py::test_broken"
    assert report.failures[0].error_type == "RuntimeError"
    assert report.failures[0].message == "boom"
