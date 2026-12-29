"""Focused unit tests for v0.3.1 backlog fixes."""

from __future__ import annotations

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.differ import _compute_total_ms, diff_texts, parse_threshold
from ci_triage.models import TimingItem
from ci_triage.parsers import pytest_parser
from ci_triage.timing import extract_timings
from ci_triage.trend import trend_texts

# ---------------------------------------------------------------------------
# 1. Nested ##[group] exclusion from total_ms (GHA & gh run view --log)
# ---------------------------------------------------------------------------


def test_cleaner_marks_nested_gha_groups_and_gh_step_groups() -> None:
    gha_raw = (
        "2026-05-05T10:00:00Z ##[group]Outer step\n"
        "2026-05-05T10:00:02Z ##[group]Inner detail\n"
        "2026-05-05T10:00:07Z doing work\n"
        "2026-05-05T10:00:08Z ##[endgroup]\n"
        "2026-05-05T10:00:10Z ##[endgroup]\n"
        "2026-05-05T10:00:10Z ##[group]Sibling step\n"
        "2026-05-05T10:00:15Z ##[endgroup]\n"
    )
    cleaned = clean_log(gha_raw, parse_timestamps=True)
    by_name = {g.name: g for g in cleaned.groups}
    assert by_name["Outer step"].is_nested is False
    assert by_name["Inner detail"].is_nested is True
    assert by_name["Sibling step"].is_nested is False

    timings = {t.name: t for t in extract_timings(cleaned, kind="step")}
    assert timings["Outer step"].is_nested is False
    assert timings["Inner detail"].is_nested is True
    assert timings["Sibling step"].is_nested is False

    gh_raw = (
        "CI\tRun tests\t2026-05-05T10:00:00Z ##[group]Run pytest\n"
        "CI\tRun tests\t2026-05-05T10:00:10Z 5 passed\n"
        "CI\tRun tests\t2026-05-05T10:00:20Z ##[endgroup]\n"
    )
    gh_cleaned = clean_log(gh_raw, parse_timestamps=True)
    gh_by_name = {g.name: g for g in gh_cleaned.groups}
    assert gh_by_name["CI / Run tests"].is_nested is False
    assert gh_by_name["Run pytest"].is_nested is True

    gh_timings = {t.name: t for t in extract_timings(gh_cleaned, kind="step")}
    assert gh_timings["CI / Run tests"].is_nested is False
    assert gh_timings["Run pytest"].is_nested is True


def test_diff_gh_log_with_nested_groups_does_not_double_count_total_ms() -> None:
    base_raw = (
        "CI\tRun tests\t2026-05-05T10:00:00Z ##[group]Run pytest\n"
        "CI\tRun tests\t2026-05-05T10:00:10Z running...\n"
        "CI\tRun tests\t2026-05-05T10:00:20Z ##[endgroup]\n"
    )
    curr_raw = (
        "CI\tRun tests\t2026-05-06T10:00:00Z ##[group]Run pytest\n"
        "CI\tRun tests\t2026-05-06T10:00:15Z running...\n"
        "CI\tRun tests\t2026-05-06T10:00:30Z ##[endgroup]\n"
    )

    for kind in ("auto", "step", "all"):
        report = diff_texts(
            base_raw,
            curr_raw,
            threshold=parse_threshold("20%"),
            kind=kind,
        )
        assert report.summary.baseline_total_ms == pytest.approx(20_000.0)
        assert report.summary.current_total_ms == pytest.approx(30_000.0)
        assert report.summary.total_delta_ms == pytest.approx(10_000.0)
        assert report.summary.total_pct_change == pytest.approx(50.0)
        # Both outer synthetic step and inner group remain individually diffed
        assert report.summary.matched_count == 2

    # trend_texts reuses _compute_total_ms and must also avoid double-counting
    trend = trend_texts([("run1.log", base_raw), ("run2.log", curr_raw)])
    assert trend.run_totals_ms == [pytest.approx(20_000.0), pytest.approx(30_000.0)]


def test_diff_nested_gha_groups_does_not_double_count_total_ms() -> None:
    base_raw = (
        "2026-05-05T10:00:00Z ##[group]Build\n"
        "2026-05-05T10:00:02Z ##[group]Compile\n"
        "2026-05-05T10:00:08Z ##[endgroup]\n"
        "2026-05-05T10:00:10Z ##[endgroup]\n"
        "2026-05-05T10:00:10Z ##[group]Test\n"
        "2026-05-05T10:00:15Z ##[endgroup]\n"
    )
    curr_raw = (
        "2026-05-06T10:00:00Z ##[group]Build\n"
        "2026-05-06T10:00:02Z ##[group]Compile\n"
        "2026-05-06T10:00:12Z ##[endgroup]\n"
        "2026-05-06T10:00:14Z ##[endgroup]\n"
        "2026-05-06T10:00:14Z ##[group]Test\n"
        "2026-05-06T10:00:19Z ##[endgroup]\n"
    )

    report = diff_texts(base_raw, curr_raw, threshold=parse_threshold("20%"))
    assert report.summary.baseline_total_ms == pytest.approx(15_000.0)
    assert report.summary.current_total_ms == pytest.approx(19_000.0)
    assert report.summary.total_delta_ms == pytest.approx(4_000.0)


def test_compute_total_ms_fallback_when_only_nested_steps_exist() -> None:
    items = [TimingItem(name="Inner", kind="step", duration_ms=4000.0, is_nested=True)]
    assert _compute_total_ms(items, kind="auto") == pytest.approx(4000.0)
    assert _compute_total_ms(items, kind="step") == pytest.approx(4000.0)


# ---------------------------------------------------------------------------
# 2. Strict alias scoping for multi-framework parsers
# ---------------------------------------------------------------------------


def test_strict_alias_scoping_linter_ruff_vs_eslint() -> None:
    eslint_only = (
        "/workspace/src/App.tsx\n"
        "  12:5  error  'unused' is defined but never used  @typescript-eslint/no-unused-vars\n"
        "\n"
        "✖ 1 problem (1 error, 0 warnings)\n"
    )
    ruff_only = (
        "src/app.py:10:1: F401 [*] `os` imported but unused\n"
        "Found 1 error.\n"
    )
    mixed = ruff_only + "\n" + eslint_only

    # Requesting ruff on ESLint-only log must return 0 failures (passed)
    r_ruff_on_eslint = analyze_text(eslint_only, framework="ruff")
    assert r_ruff_on_eslint.status == "passed"
    assert r_ruff_on_eslint.failures == []
    assert r_ruff_on_eslint.summary.total_failures == 0
    assert r_ruff_on_eslint.frameworks == ["ruff"]

    # Requesting eslint on Ruff-only log must return 0 failures (passed)
    r_eslint_on_ruff = analyze_text(ruff_only, framework="eslint")
    assert r_eslint_on_ruff.status == "passed"
    assert r_eslint_on_ruff.failures == []
    assert r_eslint_on_ruff.summary.total_failures == 0
    assert r_eslint_on_ruff.frameworks == ["eslint"]

    # Requesting ruff or eslint on mixed log keeps only the requested sub-framework
    r_mixed_ruff = analyze_text(mixed, framework="ruff")
    assert r_mixed_ruff.status == "failed"
    assert len(r_mixed_ruff.failures) == 1
    assert r_mixed_ruff.failures[0].framework == "ruff"

    r_mixed_eslint = analyze_text(mixed, framework="eslint")
    assert r_mixed_eslint.status == "failed"
    assert len(r_mixed_eslint.failures) == 1
    assert r_mixed_eslint.failures[0].framework == "eslint"

    # Canonical parser name `linter` still returns both
    r_mixed_linter = analyze_text(mixed, framework="linter")
    assert r_mixed_linter.status == "failed"
    assert {f.framework for f in r_mixed_linter.failures} == {"ruff", "eslint"}


def test_strict_alias_scoping_jvm_gradle_vs_maven() -> None:
    maven_only = (
        "[INFO] BUILD FAILURE\n"
        "[ERROR] /workspace/src/Auth.java:[42,18] cannot find symbol\n"
    )
    gradle_only = (
        "> Task :compileKotlin FAILED\n"
        "e: file:///workspace/src/Order.kt:64:21 Unresolved reference: Foo\n"
    )

    # Requesting gradle on Maven-only log -> 0 failures
    r_gradle_on_maven = analyze_text(maven_only, framework="gradle")
    assert r_gradle_on_maven.status == "passed"
    assert r_gradle_on_maven.failures == []
    assert r_gradle_on_maven.frameworks == ["gradle"]

    # Requesting maven / mvn on Gradle-only log -> 0 failures
    for alias in ("maven", "mvn"):
        r_maven_on_gradle = analyze_text(gradle_only, framework=alias)
        assert r_maven_on_gradle.status == "passed"
        assert r_maven_on_gradle.failures == []
        assert r_maven_on_gradle.frameworks == ["maven"]

    # Requesting mvn on Maven-only log -> still extracts Maven failures
    r_mvn_on_maven = analyze_text(maven_only, framework="mvn")
    assert r_mvn_on_maven.status == "failed"
    assert len(r_mvn_on_maven.failures) == 1
    assert r_mvn_on_maven.failures[0].framework == "maven"


def test_strict_alias_scoping_jest_vs_vitest() -> None:
    jest_only = (
        "FAIL src/cart.test.ts\n"
        "  ● Cart › totals\n"
        "\n"
        "    expect(received).toBe(expected)\n"
        "    Expected: 10\n"
        "    Received: 12\n"
        "      at Object.<anonymous> (src/cart.test.ts:14:21)\n"
    )
    vitest_only = (
        "⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯\n"
        " FAIL  src/auth.test.ts > Auth > rejects expired token\n"
        "AssertionError: expected 200 to be 401\n"
        " ❯ src/auth.test.ts:22:15\n"
    )

    # Requesting vitest on Jest-only log -> 0 failures
    r_vitest_on_jest = analyze_text(jest_only, framework="vitest")
    assert r_vitest_on_jest.status == "passed"
    assert r_vitest_on_jest.failures == []
    assert r_vitest_on_jest.frameworks == ["vitest"]

    # Requesting vitest on Vitest-only log -> extracts Vitest failure
    r_vitest = analyze_text(vitest_only, framework="vitest")
    assert r_vitest.status == "failed"
    assert len(r_vitest.failures) == 1
    assert r_vitest.failures[0].framework == "vitest"


def test_single_framework_synonym_alias_preserved() -> None:
    go_log = (
        "=== RUN   TestOrder\n"
        "    order_test.go:18: expected 200, got 500\n"
        "--- FAIL: TestOrder (0.01s)\n"
        "FAIL\tgithub.com/acme/shop\t0.02s\n"
    )
    report = analyze_text(go_log, framework="gotest")
    assert report.status == "failed"
    assert len(report.failures) == 1
    assert report.failures[0].framework == "go"


# ---------------------------------------------------------------------------
# 3. Unused _SUMMARY_FOOTER_RE removed from pytest_parser
# ---------------------------------------------------------------------------


def test_pytest_parser_removed_unused_summary_footer_re() -> None:
    assert not hasattr(pytest_parser, "_SUMMARY_FOOTER_RE")
    assert pytest_parser._parse_summary_footer("=== 5 passed in 0.12s ===") == {"passed": 5}
    assert pytest_parser._parse_summary_footer("=== 1 failed, 2 passed in 0.45s ===") == {
        "failed": 1,
        "passed": 2,
    }
    assert pytest_parser._parse_summary_footer("===" * 100) is None
