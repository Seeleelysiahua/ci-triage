"""v0.5.0 adversarial ReDoS, dirty-input fuzzing, batch security, and 10k-line benchmarks."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.batch import analyze_batch, discover_log_files, format_batch_report
from ci_triage.cleaner import clean_log
from ci_triage.failure_diff import diff_failure_logs
from ci_triage.flaky import detect_flaky_texts
from ci_triage.formatters.html_reports_v4 import format_failure_diff_html, format_flaky_html
from ci_triage.parsers import create_default_registry

_ALL_PARSERS = create_default_registry().all_parsers()

_REDOS_LINES: list[tuple[str, str]] = [
    ("colons", "ERROR: " + ":" * 5_500 + " fail"),
    ("spaces", "FAIL: " + " " * 5_500 + "FAILED"),
    ("parens", "ERROR: " + "(" * 2_600 + ")" * 2_600 + ": error"),
    ("brackets", "[" * 2_600 + "]" * 2_600 + " ERROR: FAIL"),
    ("slashes", "ERROR: " + "/" * 5_500 + ":1:1: fail"),
    ("quotes", "FAIL " + '"' * 2_600 + "'" * 2_600 + " ERROR"),
]

_DIRTY_PAYLOADS: list[tuple[str, bytes]] = [
    ("utf16le_bom", b"\xff\xfe" + "ERROR: boom\n".encode("utf-16-le")),
    ("utf16be_bom", b"\xfe\xff" + "FAILED tests/a.py::t\n".encode("utf-16-be")),
    ("nul_bytes", b"\x00ERROR:\x00 /a/b.py:1:1:\x00 boom\x00\n"),
    ("lone_cr", b"step1\rstep2\rERROR: boom\r\r"),
    ("crlf", b"ERROR: //pkg:a failed\r\nFAIL: //pkg:t\r\n"),
    ("huge_100k_line", ("ERROR: " + "x" * 100_000 + "\n").encode("utf-8")),
    ("empty", b""),
]

_PASSING_LOGS: list[tuple[str, str]] = [
    ("pytest", "collected 8 items\ntests/test_err.py::test_fail_safely PASSED\n8 passed in 0.12s\n"),
    ("tsc", "tsc --noEmit\nDone in 1.15s.\n"),
    ("jest", "PASS src/app.test.ts\n  ✓ works (2 ms)\nTest Suites: 1 passed, 1 total\nTests: 1 passed, 1 total\n"),
    ("go", "=== RUN   TestOk\n--- PASS: TestOk (0.00s)\nPASS\nok\tgithub.com/org/repo/pkg\t0.01s\n"),
    ("cargo", "running 2 tests\ntest tests::ok ... ok\ntest result: ok. 2 passed; 0 failed; 0 ignored\n"),
    ("linter", "All checks passed!\nSuccess: no issues found in 14 source files\n"),
    ("docker", "#1 [1/2] FROM python:3.12-slim\n#1 DONE 0.1s\n#2 exporting to image\n#2 DONE 0.1s\n"),
    ("dotnet", "Passed! - Failed: 0, Passed: 9, Skipped: 0, Total: 9 - App.Tests.dll\nBuild succeeded.\n 0 Error(s)\n"),
    ("maven", "[INFO] Tests run: 10, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n"),
    ("gradle", "> Task :test\nBUILD SUCCESSFUL in 2s\n2 actionable tasks: 2 executed\n"),
    ("terraform", "No changes. Your infrastructure matches the configuration.\nApply complete! Resources: 0 added.\n"),
    ("swift", "Build complete! (1.2s)\nTest Suite 'All tests' passed.\nExecuted 5 tests, with 0 failures\n"),
    ("phpunit", "PHPUnit 11.1.0 by Sebastian Bergmann.\n........ 8 / 8 (100%)\nOK (8 tests, 24 assertions)\n"),
    ("rspec", "........\nFinished in 0.05 seconds\n8 examples, 0 failures\n"),
    ("bazel", "INFO: Analyzed 4 targets (6 packages loaded).\n//pkg:t PASSED in 0.2s\nINFO: Build completed successfully, 4 total actions\nExecuted 1 out of 1 test: 1 test passes.\n"),
]


# --- 1. Uniform All-Parsers ReDoS Torture Suite (< 100 ms per parser) ---


def test_registry_has_all_expected_parsers() -> None:
    assert len(_ALL_PARSERS) >= 14


@pytest.mark.parametrize("parser", _ALL_PARSERS, ids=[p.name for p in _ALL_PARSERS])
def test_all_parsers_redos_torture(parser) -> None:
    for label, line in _REDOS_LINES:
        cleaned = clean_log(line + "\n", source=label, parse_timestamps=False)
        t0 = time.perf_counter()
        score = parser.detect(cleaned)
        items = parser.parse(cleaned)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert 0.0 <= score <= 1.0
        assert isinstance(items, list)
        assert elapsed_ms < 100.0, f"{parser.name} took {elapsed_ms:.1f}ms on {label} (budget 100ms)"


# --- 2. Uniform All-Parsers Dirty Input Fuzzing & v0.5.0 HTML XSS Check ---


@pytest.mark.parametrize(("name", "payload"), _DIRTY_PAYLOADS, ids=[p[0] for p in _DIRTY_PAYLOADS])
def test_dirty_inputs_never_crash_analyze_or_parsers(name: str, payload: bytes) -> None:
    report = analyze_text(payload, source=name)
    assert report.status in ("passed", "failed")
    cleaned = clean_log(payload, source=name, parse_timestamps=False)
    for parser in _ALL_PARSERS:
        score = parser.detect(cleaned)
        items = parser.parse(cleaned)
        assert 0.0 <= score <= 1.0
        assert isinstance(items, list)


def test_html_v4_reports_xss_and_dirty_safety() -> None:
    xss = '<script>alert(1)</script>"><img src=x onerror=alert(1)>\x00'
    diff = diff_failure_logs(
        f"FAILED tests/a.py::t1 - AssertionError: {xss}\n",
        f"FAILED tests/a.py::t2 - AssertionError: {xss}\n",
        baseline_source=xss, current_source=xss,
    )
    flaky = detect_flaky_texts([
        (xss, "tests/a.py::t1 PASSED\n"),
        (xss, f"FAILED tests/a.py::t1 - AssertionError: {xss}\n"),
    ])
    for doc in (format_failure_diff_html(diff), format_flaky_html(flaky)):
        assert "<script>alert(1)</script>" not in doc and "<img src=x" not in doc


# --- 3. batch.py Edge Cases, Security & 20-File Matrix Latency ---


def test_batch_symlinks_ignored_dirs_and_malformed_utf8(tmp_path: Path) -> None:
    nested = tmp_path / "nested" / "sub"
    nested.mkdir(parents=True)
    good_log = nested / "job.log"
    good_log.write_text("FAILED tests/test_a.py::test_x - AssertionError: boom\n", encoding="utf-8")
    (tmp_path / "bad_utf8.log").write_bytes(b"\xff\xfe\x80\x81\x00\nFAILED tests/test_b.py::test_y - ValueError: bad\n")
    for ignored in (".git", "node_modules", "__pycache__", ".venv"):
        (tmp_path / ignored).mkdir()
        (tmp_path / ignored / "skip.log").write_text("FAILED tests/test_skip.py::test_z - Boom\n", encoding="utf-8")

    os.symlink(good_log, tmp_path / "alias_job.log")  # duplicate symlink -> deduplicated
    os.symlink(tmp_path / "missing.log", tmp_path / "broken.log")  # broken symlink -> skipped
    os.symlink(tmp_path, nested / "loop_dir")  # circular dir symlink -> not followed

    assert sorted(p.resolve().name for p in discover_log_files([tmp_path])) == ["bad_utf8.log", "job.log"]
    report = analyze_batch([tmp_path])
    assert report.summary.total_logs == 2 and report.summary.failed_logs == 2
    for fmt in ("text", "json", "markdown"):
        assert isinstance(format_batch_report(report, fmt=fmt), str)


def test_batch_20_file_matrix_latency(tmp_path: Path) -> None:
    for i in range(20):
        body = "collected 50 items\n" + "\n".join(f"tests/t.py::test_ok_{j} PASSED" for j in range(50)) + "\n"
        body += f"FAILED tests/t.py::test_boom - AssertionError: fail at 0x7f000000{i:04x}\n" if i % 2 == 0 else "50 passed in 0.10s\n"
        (tmp_path / f"matrix_{i:02d}.log").write_text(body, encoding="utf-8")

    t0 = time.perf_counter()
    report = analyze_batch([tmp_path])
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 500.0, f"20-file batch took {elapsed_ms:.1f}ms (budget 500ms)"
    assert (report.summary.total_logs, report.summary.failed_logs, report.summary.passed_logs, report.summary.unique_clusters) == (20, 10, 10, 1)


# --- 4. All-Parsers Passing-Log Zero-False-Positive Audit ---


@pytest.mark.parametrize(("ecosystem", "log_text"), _PASSING_LOGS, ids=[p[0] for p in _PASSING_LOGS])
def test_passing_logs_zero_false_positives(ecosystem: str, log_text: str) -> None:
    report = analyze_text(log_text, source=f"{ecosystem}_pass.log", framework="auto")
    assert report.status == "passed", f"{ecosystem} false positive: {report.failures}"
    assert report.failures == []


# --- 5. 10,000-Line Bazel & PHPUnit/RSpec Latency Benchmarks (< 500 ms) ---


def _build_10k_log(kind: str) -> str:
    if kind == "bazel":
        lines = ["INFO: Analyzed 500 targets (120 packages loaded, 4000 targets configured)."]
        lines.extend(f"[{i:05d} / 10000] Compiling src/m_{i % 20}/f_{i}.cc; 0s sandbox" for i in range(9_996))
        lines.extend([
            "ERROR: /ws/src/core/BUILD:42:11: Compiling src/core/e.cc failed: (Exit 1): gcc failed",
            "src/core/e.cc:88:14: error: expected ';' before 'return'",
            "FAIL: //src/core:engine_test (see /tmp/test.log)",
            "Executed 1 out of 1 test: 1 fails locally.",
        ])
    elif kind == "phpunit":
        lines = ["PHPUnit 11.1.0 by Sebastian Bergmann and contributors."]
        lines.extend(f".................................................... {i * 52:6d} / 520000 ({i % 100:2d}%)" for i in range(9_995))
        lines.extend([
            "There was 1 failure:",
            "1) App\\Tests\\BillingTest::testTax",
            "Failed asserting that 105 matches expected 108.",
            "/ws/tests/BillingTest.php:64",
            "FAILURES!",
            "Tests: 5000, Assertions: 12000, Failures: 1.",
        ])
    else:
        lines = ["Randomized with seed 42193"]
        lines.extend(f"  UserService#handle_{i % 20} processes item {i}" for i in range(9_992))
        lines.extend([
            "Failures:",
            "  1) AuthController POST /login rejects expired token",
            "     Failure/Error: expect(response).to have_http_status(:unauthorized)",
            "       expected :unauthorized (401), got :ok (200)",
            "     # ./spec/requests/auth_spec.rb:44:in `block in <top>'",
            "Finished in 4.12 seconds",
            "5000 examples, 1 failure",
            "Failed examples:",
            "rspec ./spec/requests/auth_spec.rb:44 # AuthController POST /login rejects expired token",
        ])
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("kind", ["bazel", "phpunit", "rspec"])
def test_10k_line_v050_parser_latency(kind: str) -> None:
    log_text = _build_10k_log(kind)
    assert log_text.count("\n") >= 10_000
    t0 = time.perf_counter()
    report = analyze_text(log_text, source=f"{kind}_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 500.0, f"{kind} 10k-line took {elapsed_ms:.1f}ms (budget 500ms)"
    assert report.status == "failed"
    assert report.summary.unique_failures >= 1
    assert kind in report.frameworks
