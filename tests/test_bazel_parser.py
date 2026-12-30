"""Tests for Bazel / Bazelisk parser (`BazelParser`)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.bazel_parser import BazelParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "bazel"


def test_bazel_build_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "bazel_build_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="bazel_build_fail.log")
    parser = BazelParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2
    assert all(it.framework == "bazel" for it in items)

    cpp_err = items[0]
    assert cpp_err.target == "//services/auth:token_lib"
    assert cpp_err.location is not None
    assert cpp_err.location.file == "services/auth/token.cc"
    assert cpp_err.location.line == 118
    assert cpp_err.location.column == 24
    assert "verify_hmac" in cpp_err.message
    assert cpp_err.step == "Bazel build //services/..."

    starlark_err = items[1]
    assert starlark_err.error_type == "StarlarkError"
    assert starlark_err.location is not None
    assert starlark_err.location.file == "/workspace/tools/rules/deploy.bzl"
    assert starlark_err.location.line == 19
    assert "nonexistent_provider" in starlark_err.message


def test_bazel_test_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "bazel_test_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="bazel_test_fail.log")
    parser = BazelParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 2

    auth_test = items[0]
    assert auth_test.target == "//services/auth:auth_test"
    assert auth_test.error_type == "BazelTestFailure"
    assert "revoked signing key" in auth_test.message
    assert auth_test.location is not None
    assert auth_test.location.file == "services/auth/auth_test.py"
    assert auth_test.location.line == 64
    assert auth_test.step == "Bazel test //services/..."

    ledger_test = items[1]
    assert ledger_test.target == "//services/billing:ledger_test"
    assert "ledger_test/test.log" in ledger_test.message


def test_bazel_passing_log_produces_zero_failures() -> None:
    parser = BazelParser()
    log = clean_log(
        "INFO: Analyzed 42 targets (0 packages loaded, 0 targets configured).\n"
        "INFO: Found 42 targets...\n"
        "INFO: Build completed successfully, 12 total actions\n"
        "Executed 42 out of 42 tests: 42 tests pass.\n",
        source="bazel_ok.log",
    )
    assert parser.parse(log) == []


def test_bazel_windows_paths_supported() -> None:
    parser = BazelParser()
    log = clean_log(
        "INFO: Analyzed 4 targets.\n"
        "ERROR: C:\\src\\repo\\app\\BUILD.bazel:12:4: Compiling app/main.cc failed: (from target //app:bin)\n"
        "C:\\src\\repo\\app\\main.cc:45:9: error: undeclared identifier 'foo'\n"
        "Target //app:bin failed to build\n",
        source="bazel_win.log",
    )
    items = parser.parse(log)
    assert len(items) == 1
    assert items[0].target == "//app:bin"
    assert items[0].location is not None
    assert items[0].location.file == "C:\\src\\repo\\app\\main.cc"
    assert items[0].location.line == 45
    assert items[0].location.column == 9


def test_bazel_parser_linear_redos_guard() -> None:
    parser = BazelParser()
    evil = "\n".join(
        [
            "ERROR: " + "a:" * 5000 + "msg",
            "FAIL: //" + "x/" * 4000,
            "Target //" + "y:" * 4000 + " failed to build",
        ]
    )
    log = clean_log(evil, source="evil_bazel.log")
    t0 = time.perf_counter()
    parser.detect(log)
    parser.parse(log)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"BazelParser took {elapsed_ms:.1f}ms on adversarial input"
