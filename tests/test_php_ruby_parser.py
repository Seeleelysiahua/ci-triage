"""Tests for PHPUnit and RSpec parser (`PhpRubyParser`)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.php_ruby_parser import PhpRubyParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "php_ruby"


def test_phpunit_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "phpunit_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="phpunit_fail.log")
    parser = PhpRubyParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "phpunit" for it in items)

    err_item = items[0]
    assert err_item.target == r"App\Tests\Billing\InvoiceServiceTest::testGeneratePdf"
    assert err_item.error_type == "RuntimeException"
    assert "PDF renderer timed out" in err_item.message
    # Vendor frame skipped in favor of project source frame
    assert err_item.location is not None
    assert err_item.location.file == "/workspace/src/Billing/InvoiceService.php"
    assert err_item.location.line == 88
    assert err_item.step == "Run PHPUnit test suite"

    fail_item = items[1]
    assert fail_item.target == r"App\Tests\Auth\TokenValidatorTest::testExpiredTokenRejected"
    assert "Failed asserting that true is false." in fail_item.message
    assert fail_item.location is not None
    assert fail_item.location.file == "/workspace/tests/Auth/TokenValidatorTest.php"
    assert fail_item.location.line == 42


def test_rspec_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "rspec_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="rspec_fail.log")
    parser = PhpRubyParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "rspec" for it in items)

    first = items[0]
    assert first.target == "PaymentService#charge declines expired card"
    assert "expected: :declined" in first.message
    assert "got: :approved" in first.message
    # Gem frame skipped in favor of spec file
    assert first.location is not None
    assert first.location.file == "./spec/services/payment_service_spec.rb"
    assert first.location.line == 58
    assert first.step == "Run RSpec specs"

    second = items[1]
    assert second.target == "SessionStore#fetch raises on expired key"
    assert second.error_type == "KeyError"
    assert 'key not found: "sess_999"' in second.message
    assert second.location is not None
    assert second.location.file == "./spec/store/session_store_spec.rb"
    assert second.location.line == 91


def test_passing_phpunit_and_rspec_produce_zero_failures() -> None:
    parser = PhpRubyParser()

    php_ok = clean_log(
        "PHPUnit 10.5.17 by Sebastian Bergmann.\n....\nTime: 00:00.42\nOK (42 tests, 118 assertions)\n",
        source="php_ok.log",
    )
    assert parser.parse(php_ok) == []

    rb_ok = clean_log(
        "......\nFinished in 1.24 seconds (files took 0.3s to load)\n42 examples, 0 failures\n",
        source="rb_ok.log",
    )
    assert parser.parse(rb_ok) == []


def test_windows_paths_supported() -> None:
    parser = PhpRubyParser()
    php_win = clean_log(
        "PHPUnit 11.0.0\n"
        "There was 1 failure:\n"
        "1) App\\Tests\\WinTest::testPath\n"
        "Failed asserting that 1 matches expected 2.\n"
        "C:\\repo\\tests\\WinTest.php:77\n"
        "FAILURES!\n",
        source="win_php.log",
    )
    php_items = parser.parse(php_win)
    assert len(php_items) == 1
    assert php_items[0].location is not None
    assert php_items[0].location.file == "C:\\repo\\tests\\WinTest.php"
    assert php_items[0].location.line == 77

    rb_win = clean_log(
        "Failures:\n"
        "  1) WinSpec handles drive paths\n"
        "     Failure/Error: expect(true).to be(false)\n"
        "     # C:\\app\\spec\\win_spec.rb:19:in `block in <top>'\n"
        "1 example, 1 failure\n",
        source="win_rb.log",
    )
    rb_items = parser.parse(rb_win)
    assert len(rb_items) == 1
    assert rb_items[0].location is not None
    assert rb_items[0].location.file == "C:\\app\\spec\\win_spec.rb"
    assert rb_items[0].location.line == 19


def test_rspec_failed_examples_fallback_only() -> None:
    parser = PhpRubyParser()
    log = clean_log(
        "Finished in 3.10 seconds\n"
        "10 examples, 1 failure\n"
        "Failed examples:\n"
        "rspec ./spec/models/user_spec.rb:33 # User validates email format\n",
        source="rspec_short.log",
    )
    items = parser.parse(log)
    assert len(items) == 1
    assert items[0].target == "User validates email format"
    assert items[0].location is not None
    assert items[0].location.file == "./spec/models/user_spec.rb"
    assert items[0].location.line == 33


def test_php_ruby_parser_linear_redos_guard() -> None:
    parser = PhpRubyParser()
    evil = "\n".join(
        [
            "There were 1 failures:",
            "1) " + "A" * 5000,
            "   # " + "a:" * 5000,
            "Failures:",
            "  1) " + "B" * 5000,
            "     " + "Error:" * 2000,
        ]
    )
    log = clean_log(evil, source="evil.log")
    t0 = time.perf_counter()
    parser.detect(log)
    parser.parse(log)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"PhpRubyParser took {elapsed_ms:.1f}ms on adversarial input"
