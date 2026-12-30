"""Tests for Elixir (ExUnit) and Dart/Flutter multi-framework parser."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.elixir_dart_parser import ElixirDartParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "elixir_dart"


def test_exunit_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "exunit_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="exunit_fail.log")
    parser = ElixirDartParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "elixir" for it in items)

    comp, test_it = items
    assert comp.error_type == "CompileError"
    assert comp.location is not None
    assert comp.location.file == "lib/billing/ledger.ex"
    assert comp.location.line == 27
    assert "compute_vat/2" in comp.message

    assert test_it.target == "App.BillingTest: test calculates discount for VIP tier"
    assert test_it.location is not None
    assert test_it.location.file == "test/billing/billing_test.exs"
    assert test_it.location.line == 42
    assert "Assertion with == failed" in test_it.message


def test_flutter_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "flutter_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="flutter_fail.log")
    parser = ElixirDartParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "dart" for it in items)

    ana, test_it = items
    assert ana.error_type == "DartAnalyzerError"
    assert ana.error_code == "undefined_identifier"
    assert ana.location is not None
    assert ana.location.file == "lib/auth/session.dart"
    assert ana.location.line == 64
    assert ana.location.column == 12

    assert "AuthService rejects expired JWT" in test_it.target
    assert test_it.location is not None
    assert test_it.location.file == "test/auth/auth_service_test.dart"
    assert test_it.location.line == 52
    assert test_it.location.column == 7
    assert "Expected: <false>" in test_it.message


def test_passing_elixir_and_dart_produce_zero_failures() -> None:
    parser = ElixirDartParser()
    ex_ok = clean_log("Finished in 0.4 seconds\n42 tests, 0 failures\n", source="ex_ok.log")
    assert parser.parse(ex_ok) == []

    dt_ok = clean_log("00:02 +42: All tests passed!\n", source="dt_ok.log")
    assert parser.parse(dt_ok) == []


def test_elixir_dart_windows_paths_and_redos_guard() -> None:
    parser = ElixirDartParser()
    win_log = clean_log(
        "00:01 +0 -1: C:\\app\\test\\win_test.dart: handles drive paths [E]\n"
        "  Expected: <1>\n"
        "  C:\\app\\test\\win_test.dart 19:5 main.<fn>\n",
        source="win_dart.log",
    )
    items = parser.parse(win_log)
    assert len(items) == 1
    assert items[0].location is not None
    assert items[0].location.file == "C:\\app\\test\\win_test.dart"
    assert items[0].location.line == 19

    evil = "\n".join(
        [
            "1) test " + "a " * 3000 + "(App.Test)",
            "00:01 +1 -1: " + "x/" * 3000 + "a.dart: " + "b " * 2000 + "[E]",
            "error • " + "z " * 3000 + "• a.dart:1:1",
        ]
    )
    evil_log = clean_log(evil, source="evil_ed.log")
    t0 = time.perf_counter()
    parser.detect(evil_log)
    parser.parse(evil_log)
    assert (time.perf_counter() - t0) * 1000.0 < 100.0
