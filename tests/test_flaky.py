"""Unit tests for deterministic flaky test detection (`ci_triage.flaky`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ci_triage.flaky import (
    detect_flaky_texts,
    extract_test_outcomes,
    format_flaky_json,
    format_flaky_markdown,
    format_flaky_report,
    format_flaky_text,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "flaky"


def _load_flaky_fixtures() -> list[tuple[str, bytes]]:
    return [
        (f"run{i}.xml", (FIXTURE_DIR / f"run{i}.xml").read_bytes())
        for i in range(1, 5)
    ]


def test_extract_junit_xml_outcomes_including_nested_testsuite() -> None:
    xml = """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="root" tests="5">
  <testcase classname="pkg.core" name="test_pass" time="0.01" />
  <testcase classname="pkg.core" name="test_fail" time="0.02">
    <failure message="boom">trace</failure>
  </testcase>
  <testsuite name="nested" tests="3">
    <testcase classname="pkg.sub" name="test_err" time="0.03">
      <error message="crash">trace</error>
    </testcase>
    <testcase classname="pkg.sub" name="test_skip" time="0.00">
      <skipped message="macOS only" />
    </testcase>
    <testcase name="standalone_test" time="0.01" />
  </testsuite>
</testsuite>
"""
    outcomes = extract_test_outcomes(xml, source="nested.xml")
    assert outcomes == {
        "pkg.core::test_pass": "passed",
        "pkg.core::test_fail": "failed",
        "pkg.sub::test_err": "failed",
        "pkg.sub::test_skip": "skipped",
        "standalone_test": "passed",
    }


def test_extract_malformed_junit_xml_returns_empty() -> None:
    assert extract_test_outcomes("<testsuite><testcase", source="broken.xml") == {}


def test_extract_pytest_verbose_and_gha_cleaned_outcomes() -> None:
    log = (
        "2026-04-12T10:00:01.1234567Z \x1b[32mtests/test_api.py::test_login PASSED\x1b[0m [ 25%]\n"
        "2026-04-12T10:00:02.0000000Z tests/test_api.py::TestCart::test_checkout FAILED [ 50%]\n"
        "2026-04-12T10:00:03.0000000Z tests/test_api.py::test_db ERROR [ 75%]\n"
        "2026-04-12T10:00:04.0000000Z tests/test_api.py::test_gpu SKIPPED (no cuda) [100%]\n"
        "2026-04-12T10:00:05.0000000Z [gw0] [ 50%] PASSED tests/test_xdist.py::test_worker[case 1]\n"
    )
    outcomes = extract_test_outcomes(log.encode("utf-8"), source="pytest.log")
    assert outcomes == {
        "tests/test_api.py::test_login": "passed",
        "tests/test_api.py::TestCart::test_checkout": "failed",
        "tests/test_api.py::test_db": "failed",
        "tests/test_api.py::test_gpu": "skipped",
        "tests/test_xdist.py::test_worker[case 1]": "passed",
    }


def test_extract_go_test_outcomes() -> None:
    log = """
=== RUN   TestOrderCheckout
--- PASS: TestOrderCheckout (0.42s)
=== RUN   TestPaymentRetry
--- FAIL: TestPaymentRetry (1.23s)
=== RUN   TestExternalAPI
--- SKIP: TestExternalAPI
=== RUN   TestOrderCheckout/expired_card
    --- FAIL: TestOrderCheckout/expired_card (0.05s)
"""
    outcomes = extract_test_outcomes(log, source="go.log")
    assert outcomes == {
        "TestOrderCheckout": "passed",
        "TestPaymentRetry": "failed",
        "TestExternalAPI": "skipped",
        "TestOrderCheckout/expired_card": "failed",
    }


def test_extract_cargo_test_outcomes() -> None:
    log = """
running 4 tests
test engine::cache::evicts_lru ... ok
test engine::net::retries_timeout ... FAILED
test engine::gpu::bench_kernel ... ignored
test engine::parser::parses_fast ... ok <0.02s>

test result: FAILED. 2 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out
"""
    outcomes = extract_test_outcomes(log, source="cargo.log")
    assert outcomes == {
        "engine::cache::evicts_lru": "passed",
        "engine::net::retries_timeout": "failed",
        "engine::gpu::bench_kernel": "skipped",
        "engine::parser::parses_fast": "passed",
    }


def test_extract_jest_and_vitest_outcomes() -> None:
    log = """
PASS src/cart.test.ts (1.2 s)
  CartSummary
    ✓ calculates discount (184 ms)
    ✕ applies expired coupon (42 ms)
    ○ skipped legacy promo
 × src/auth.test.ts > Auth > refreshes token 95ms
 ✓ src/auth.test.ts > Auth > verifies jwt 12ms
 ↓ src/auth.test.ts > Auth > pending mfa [skipped]
"""
    outcomes = extract_test_outcomes(log, source="js.log")
    assert outcomes == {
        "calculates discount": "passed",
        "applies expired coupon": "failed",
        "skipped legacy promo": "skipped",
        "src/auth.test.ts > Auth > refreshes token": "failed",
        "src/auth.test.ts > Auth > verifies jwt": "passed",
        "src/auth.test.ts > Auth > pending mfa": "skipped",
    }


def test_detect_flaky_from_junit_fixtures_ranking_and_metrics() -> None:
    report = detect_flaky_texts(_load_flaky_fixtures())

    assert report.sources == ["run1.xml", "run2.xml", "run3.xml", "run4.xml"]
    assert report.total_tests == 4
    assert report.flaky_count == 2
    assert report.always_failing_count == 1
    assert len(report.entries) == 2

    first, second = report.entries
    assert first.name == "tests.checkout::test_payment_webhook"
    assert first.runs == 4
    assert first.pass_count == 2
    assert first.fail_count == 2
    assert first.skip_count == 0
    assert first.flips == 3
    assert first.flip_rate == pytest.approx(1.0)
    assert first.pass_rate == pytest.approx(0.5)
    assert first.history == "✓✗✓✗"
    assert first.is_flaky is True

    assert second.name == "tests.search::test_cache_invalidation"
    assert second.runs == 4
    assert second.pass_count == 2
    assert second.fail_count == 2
    assert second.flips == 1
    assert second.flip_rate == pytest.approx(1 / 3)
    assert second.pass_rate == pytest.approx(0.5)
    assert second.history == "✓✓✗✗"
    assert second.is_flaky is True


def test_min_flips_and_include_always_failing_and_top() -> None:
    fixtures = _load_flaky_fixtures()

    filtered = detect_flaky_texts(fixtures, min_flips=2)
    assert filtered.flaky_count == 1
    assert [e.name for e in filtered.entries] == ["tests.checkout::test_payment_webhook"]

    with_failing = detect_flaky_texts(fixtures, include_always_failing=True)
    assert with_failing.flaky_count == 2
    assert with_failing.always_failing_count == 1
    assert [e.name for e in with_failing.entries] == [
        "tests.checkout::test_payment_webhook",
        "tests.search::test_cache_invalidation",
        "tests.billing::test_tax_rounding",
    ]
    always_fail = with_failing.entries[2]
    assert always_fail.is_flaky is False
    assert always_fail.flips == 0
    assert always_fail.pass_rate == 0.0
    assert always_fail.history == "✗✗✗✗"

    capped = detect_flaky_texts(fixtures, top=1, include_always_failing=True)
    assert len(capped.entries) == 1
    assert capped.entries[0].name == "tests.checkout::test_payment_webhook"


def test_skipped_and_absent_runs_in_history_and_flips() -> None:
    runs = [
        ("r1", "tests/a.py::test_net PASSED\n"),
        ("r2", "tests/a.py::test_net SKIPPED\n"),
        ("r3", ""),
        ("r4", "tests/a.py::test_net FAILED\n"),
        ("r5", "tests/a.py::test_net PASSED\n"),
    ]
    report = detect_flaky_texts(runs)
    assert report.flaky_count == 1
    entry = report.entries[0]
    assert entry.runs == 4
    assert entry.pass_count == 2
    assert entry.fail_count == 1
    assert entry.skip_count == 1
    assert entry.history == "✓s·✗✓"
    # Effective non-skipped sequence is [passed, failed, passed] -> 2 flips / 2 transitions
    assert entry.flips == 2
    assert entry.flip_rate == pytest.approx(1.0)
    assert entry.pass_rate == pytest.approx(2 / 3)
    assert entry.is_flaky is True


def test_detect_flaky_validation_errors() -> None:
    with pytest.raises(ValueError, match="at least 2 runs"):
        detect_flaky_texts([("only.log", "tests/a.py::test_x PASSED")])
    with pytest.raises(ValueError, match="min_flips"):
        detect_flaky_texts([("a", ""), ("b", "")], min_flips=-1)
    with pytest.raises(ValueError, match="top"):
        detect_flaky_texts([("a", ""), ("b", "")], top=-1)


def test_formatters_text_json_markdown_and_dispatch() -> None:
    report = detect_flaky_texts(_load_flaky_fixtures(), include_always_failing=True)

    # Text (no color)
    txt = format_flaky_text(report, color=False)
    assert "\x1b" not in txt
    assert "FLAKY TESTS" in txt
    assert "tests.checkout::test_payment_webhook" in txt
    assert "✓✗✓✗" in txt
    assert "[always-fail]" in txt

    # Text (with color)
    txt_color = format_flaky_text(report, color=True)
    assert "\x1b[" in txt_color

    # JSON
    raw_json = format_flaky_json(report)
    payload = json.loads(raw_json)
    assert payload["schema_version"] == "1.0"
    assert payload["command"] == "flaky"
    assert payload["summary"] == {
        "runs": 4,
        "total_tests": 4,
        "flaky_count": 2,
        "always_failing_count": 1,
    }
    assert len(payload["entries"]) == 3
    assert payload["entries"][0]["name"] == "tests.checkout::test_payment_webhook"
    assert payload["entries"][0]["flip_rate"] == 1.0
    assert payload["entries"][0]["history"] == "✓✗✓✗"

    # Markdown
    md = format_flaky_markdown(report)
    assert "### CI Flaky Test Report (4 Runs)" in md
    assert "| # | Test | Runs | Pass / Fail | Flips | Flip Rate | Pass Rate | History |" in md
    assert "`tests.checkout::test_payment_webhook`" in md
    assert "`✓✗✓✗`" in md
    assert "*(always failing)*" in md

    # Dispatch
    assert format_flaky_report(report, fmt="text", color=False) == txt
    assert format_flaky_report(report, fmt="json") == raw_json
    assert format_flaky_report(report, fmt="markdown") == md
    with pytest.raises(ValueError, match="Unsupported format"):
        format_flaky_report(report, fmt="sarif")

    # Clean report with no flaky tests
    clean_report = detect_flaky_texts(
        [
            ("r1", "tests/a.py::test_ok PASSED\n"),
            ("r2", "tests/a.py::test_ok PASSED\n"),
        ]
    )
    assert "NO FLAKY TESTS" in format_flaky_text(clean_report, color=False)
    assert "No flaky tests detected." in format_flaky_markdown(clean_report)
