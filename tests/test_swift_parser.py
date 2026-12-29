"""Unit tests for the Swift (`swift build`, `swift test`, `xcodebuild`, XCTest) parser."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.swift_parser import SwiftParser

FIXTURES = Path(__file__).parent / "fixtures" / "swift"


def test_swift_registry_aliases_and_priority() -> None:
    reg = create_default_registry()
    parser = reg.get("swift")
    assert isinstance(parser, SwiftParser)
    assert parser.priority == 75
    for alias in ("xcodebuild", "xctest"):
        assert reg.get(alias) is parser


def test_swift_noisy_gha_xctest_and_swift_testing_failures() -> None:
    raw = (FIXTURES / "swift_test_xcodebuild_noisy_gha.log").read_bytes()
    report = analyze_text(raw, source="swift_test_xcodebuild_noisy_gha.log")

    assert report.status == "failed"
    assert report.frameworks == ["swift"]
    assert report.summary.raw_lines > 3000
    assert report.summary.noise_lines_removed >= 600
    # 1 XCTest assertion (Test Case failed duplicate suppressed) + 1 XCTest Fatal error crash + 1 Swift Testing @Test issue
    assert report.summary.unique_failures == 3
    assert report.summary.total_failures == 3

    xctest, crash, stest = report.failures

    assert xctest.target == "-[AppTests.AuthTests testRefresh]"
    assert xctest.error_type == "XCTestFailure"
    assert xctest.location is not None
    assert xctest.location.format() == "Sources/Tests/AuthTests.swift:42"
    assert "XCTAssertEqual failed" in xctest.message
    assert xctest.step == "Swift Build & Test"

    assert crash.target == "-[AppTests.CartTests testOutOfBounds]"
    assert crash.error_type == "SwiftFatalError"
    assert crash.location is not None
    assert crash.location.format() == "Sources/App/Cart.swift:77"
    assert "Index out of range" in crash.message

    assert stest.target == "parses ISO dates"
    assert stest.error_type == "SwiftTestingFailure"
    assert stest.location is not None
    assert stest.location.format() == "Sources/Tests/DateTests.swift:29:9"
    assert "Expectation failed" in stest.message


def test_swift_build_and_xcodebuild_compiler_errors() -> None:
    raw = (FIXTURES / "swift_build_compiler_errors.log").read_bytes()
    report = analyze_text(raw, source="swift_build_compiler_errors.log")

    assert report.status == "failed"
    assert report.frameworks == ["swift"]
    # 3 distinct compiler errors; GHA ##[error] echo on Auth.swift:58:14 deduplicated
    assert report.summary.unique_failures == 3
    assert report.summary.total_failures == 3

    e1, e2, e3 = report.failures
    assert e1.location is not None and e1.location.format() == "Sources/App/Auth.swift:58:14"
    assert e1.error_type == "SwiftCompileError"
    assert "cannot find 'refreshToken' in scope" in e1.message
    assert any("did you mean 'refreshTokens'" in c for c in e1.context)

    assert e2.location is not None and e2.location.format() == "Sources/App/NetworkClient.swift:103:22"
    assert "no member 'statusCode'" in e2.message

    assert e3.location is not None and e3.location.format() == "Sources/App/Bootstrap.swift:4:8"
    assert "no such module 'Vapor'" in e3.message


def test_swift_does_not_steal_cpp_cmake_and_handles_passing_and_linker_fallback() -> None:
    cpp_log = clean_log(
        "src/core/parser.cpp:142:18: error: 'string_view' is not a member of 'std'\n"
        "make[2]: *** [CMakeFiles/engine.dir/build.make:76: parser.cpp.o] Error 1\n"
    )
    assert SwiftParser().detect(cpp_log) == 0.0
    assert SwiftParser().parse(cpp_log) == []

    passing = (
        "Building for debugging...\n"
        "Test Suite 'All tests' started at 2026-06-10 12:00:00.000\n"
        "Test Case '-[AppTests.AuthTests testLogin]' started.\n"
        "Test Case '-[AppTests.AuthTests testLogin]' passed (0.003 seconds).\n"
        "Test Suite 'All tests' passed at 2026-06-10 12:00:00.010.\n"
    )
    pass_report = analyze_text(passing, source="swift_pass.log")
    assert pass_report.status == "passed"
    assert pass_report.frameworks == ["swift"]
    assert pass_report.failures == []

    linker_fail = (
        "Building for debugging...\n"
        "ld: symbol(s) not found for architecture arm64\n"
        "** BUILD FAILED **\n"
    )
    ld_report = analyze_text(linker_fail, source="swift_ld.log")
    assert ld_report.status == "failed"
    assert ld_report.frameworks == ["swift"]
    assert ld_report.failures[0].error_type == "SwiftLinkerError"

    win_swift = "C:\\repo\\Sources\\App\\Auth.swift:58:14: error: cannot find 'token' in scope\n"
    win_report = analyze_text(win_swift, source="win_swift.log")
    assert win_report.status == "failed"
    assert win_report.frameworks == ["swift"]
    assert win_report.failures[0].location is not None
    assert win_report.failures[0].location.file == "C:\\repo\\Sources\\App\\Auth.swift"
    assert win_report.failures[0].location.line == 58
    assert win_report.failures[0].location.column == 14


def test_swift_10k_lines_performance() -> None:
    lines = ["Building for debugging...", "Test Suite 'All tests' started"]
    for i in range(5_000):
        lines.append(f"Test Case '-[AppTests.PerfTests test_{i:04d}]' started.")
        lines.append(f"Test Case '-[AppTests.PerfTests test_{i:04d}]' passed (0.001 seconds).")
    lines.append(
        "Sources/Tests/AuthTests.swift:42: error: -[AppTests.AuthTests testRefresh] : XCTAssertEqual failed: (\"a\") is not equal to (\"b\")"
    )
    lines.append("Test Case '-[AppTests.AuthTests testRefresh]' failed (0.042 seconds).")
    raw = ("\n".join(lines) + "\n").encode("utf-8")

    t0 = time.perf_counter()
    report = analyze_text(raw, source="swift_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.status == "failed"
    assert report.frameworks == ["swift"]
    assert report.summary.unique_failures == 1
    assert elapsed_ms < 500.0, f"swift 10k parse took {elapsed_ms:.1f}ms"
