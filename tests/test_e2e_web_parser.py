"""Tests for Playwright and Cypress E2E parser (`E2EWebParser`)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.e2e_web_parser import E2EWebParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "e2e_web"


def test_playwright_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "playwright_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3200

    log = clean_log(raw, source="playwright_fail.log")
    parser = E2EWebParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "playwright" for it in items)

    first = items[0]
    assert first.target == "[chromium] Checkout › completes payment"
    assert first.error_type == "Error"
    assert first.message == "expect(locator).toBeVisible()"
    assert first.location is not None
    assert first.location.format() == "tests/checkout.spec.ts:42:7"
    assert first.step == "Run Playwright E2E tests"
    assert first.context

    second = items[1]
    assert second.target == "[firefox] Auth › logs in with SSO"
    assert second.error_type == "TimeoutError"
    assert "Timeout 30000ms exceeded" in second.message
    assert second.location is not None
    assert second.location.format() == "tests/auth.spec.ts:18:5"
    assert second.step == "Run Playwright E2E tests"


def test_cypress_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "cypress_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3200

    log = clean_log(raw, source="cypress_fail.log")
    parser = E2EWebParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "cypress" for it in items)

    first = items[0]
    assert first.target == "Checkout Flow › completes payment"
    assert first.error_type == "AssertionError"
    assert "Timed out retrying after 4000ms" in first.message
    assert first.location is not None
    assert first.location.file == "cypress/e2e/checkout.cy.ts"
    assert first.location.line == 34
    assert first.location.column == 12
    assert first.location.function == "Context.eval"
    assert first.step == "Run Cypress E2E suite"
    assert first.context

    second = items[1]
    assert second.target == "Checkout Flow › applies expired promo code"
    assert second.error_type == "CypressError"
    assert "detached from the DOM" in second.message
    assert second.location is not None
    assert second.location.format() == "cypress/e2e/checkout.cy.ts:58:23"
    assert second.step == "Run Cypress E2E suite"


def test_passing_logs_produce_zero_failures() -> None:
    parser = E2EWebParser()

    pw_ok = clean_log(
        "Running 42 tests using 4 workers\n"
        "  ✓  1 [chromium] › tests/smoke.spec.ts:5:3 › Smoke › renders home (120ms)\n"
        "  42 passed (12.4s)\n",
        source="pw_ok.log",
    )
    assert parser.detect(pw_ok) >= 0.4
    assert parser.parse(pw_ok) == []

    cyp_ok = clean_log(
        "  Running:  checkout.cy.ts (1 of 1)\n"
        "  Checkout Flow\n"
        "    ✓ completes payment (412ms)\n"
        "  1 passing (2s)\n"
        "  (Run Finished)\n"
        "  ✔  All specs passed!\n",
        source="cyp_ok.log",
    )
    assert parser.detect(cyp_ok) >= 0.4
    assert parser.parse(cyp_ok) == []


def test_windows_paths_and_ascii_separator() -> None:
    parser = E2EWebParser()

    pw_win = clean_log(
        "  1) [chromium] > C:\\repo\\tests\\checkout.spec.ts:42:7 > Checkout > completes payment\n"
        "    Error: expect(locator).toBeVisible()\n"
        "      at C:\\repo\\tests\\checkout.spec.ts:42:65\n"
        "  1 failed\n",
        source="pw_win.log",
    )
    pw_items = parser.parse(pw_win)
    assert len(pw_items) == 1
    assert pw_items[0].framework == "playwright"
    assert pw_items[0].target == "[chromium] Checkout › completes payment"
    assert pw_items[0].location is not None
    assert pw_items[0].location.file == "C:\\repo\\tests\\checkout.spec.ts"
    assert pw_items[0].location.line == 42
    assert pw_items[0].location.column == 7

    cyp_win = clean_log(
        "  1) Checkout Flow\n"
        "       completes payment:\n"
        "     AssertionError: Timed out retrying after 4000ms: Expected visible\n"
        "      at Context.eval (C:\\repo\\cypress\\e2e\\checkout.cy.ts:34:12)\n"
        "  2) Auth Flow\n"
        "       signs in:\n"
        "     CypressError: cy.visit() failed\n"
        "      at Context.eval (webpack:///C:/repo/cypress/e2e/auth.cy.ts:19:4)\n",
        source="cyp_win.log",
    )
    cyp_items = parser.parse(cyp_win)
    assert len(cyp_items) == 2
    assert cyp_items[0].location is not None
    assert cyp_items[0].location.file == "C:\\repo\\cypress\\e2e\\checkout.cy.ts"
    assert cyp_items[0].location.line == 34
    assert cyp_items[0].location.column == 12
    assert cyp_items[1].location is not None
    assert cyp_items[1].location.file == "C:/repo/cypress/e2e/auth.cy.ts"
    assert cyp_items[1].location.line == 19
    assert cyp_items[1].location.column == 4


def test_metadata_and_no_non_e2e_false_positives() -> None:
    parser = E2EWebParser()
    assert parser.name == "e2e-web"
    assert parser.aliases == ("playwright", "cypress")
    assert parser.priority == 49

    php_log = clean_log(
        "PHPUnit 10.5.17\n"
        "There was 1 error:\n"
        "1) App\\Tests\\FooTest::testBar\n"
        "RuntimeException: boom\n"
        "/workspace/src/Foo.php:12\n",
        source="php.log",
    )
    assert parser.detect(php_log) == 0.0
    assert parser.parse(php_log) == []


def test_e2e_web_parser_linear_redos_guard() -> None:
    parser = E2EWebParser()
    evil = "\n".join(
        [
            "1) " + " " * 10000 + "tail",
            "1) " + "a:" * 5000,
            "1) " + "›" * 5000,
            "1) " + " › " * 3000,
            "   " + "Error:" * 3000,
            "   at " + "(" * 5000 + ")" * 5000,
            "   at Context.eval (" + "a(" * 4000,
            " " * 10000 + "failing",
        ]
    )
    log = clean_log(evil, source="evil.log")
    t0 = time.perf_counter()
    parser.detect(log)
    parser.parse(log)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"E2EWebParser took {elapsed_ms:.1f}ms on adversarial input"
