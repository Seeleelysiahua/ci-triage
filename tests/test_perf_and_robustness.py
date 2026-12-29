"""Performance benchmarks, robustness tests, and exit-code contract tests."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main
from ci_triage.differ import diff_texts, parse_threshold

FIXTURES = Path(__file__).parent / "fixtures"


def _build_10k_noisy_log() -> bytes:
    """Synthesize a realistic 10,500-line noisy GHA log with ANSI, timestamps, and progress spam."""
    cur = datetime(2026, 4, 22, 8, 0, 0, tzinfo=timezone.utc)
    lines: list[str] = [
        "2026-04-22T08:00:00.0000000Z ##[group]Install and build",
        "2026-04-22T08:00:00.0100000Z ##[command]pytest -vv",
    ]
    for i in range(5200):
        ts = cur.strftime("%Y-%m-%dT%H:%M:%S.") + f"{cur.microsecond:06d}0Z "
        cur += timedelta(milliseconds=2)
        lines.append(
            f"{ts}\x1b[36mDownloading\x1b[0m dep-{i % 100} [=======>  ] {i % 100}% 16.4 MB/s"
        )
        lines.append(
            f"{ts}\x1b[32mtests/test_perf_{i % 50}.py::test_case_{i:04d} PASSED\x1b[0m"
        )

    lines.extend(
        [
            "2026-04-22T08:00:25.0000000Z =================================== FAILURES ===================================",
            "2026-04-22T08:00:25.0050000Z __________________________ test_hot_path_regression ___________________________",
            "2026-04-22T08:00:25.0100000Z tests/test_hot_path.py:88: in test_hot_path_regression",
            "2026-04-22T08:00:25.0150000Z     assert latency_ms < 50",
            "2026-04-22T08:00:25.0200000Z \x1b[31mE   AssertionError: assert 142.3 < 50\x1b[0m",
            "2026-04-22T08:00:25.0250000Z =========================== short test summary info ============================",
            "2026-04-22T08:00:25.0300000Z FAILED tests/test_hot_path.py::test_hot_path_regression - AssertionError: assert 142.3 < 50",
            "2026-04-22T08:00:25.0350000Z ==================== 1 failed, 5200 passed in 25.03s ===========================",
            "2026-04-22T08:00:25.0400000Z ##[endgroup]",
        ]
    )
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_10k_noisy_log_analyze_under_500ms() -> None:
    raw = _build_10k_noisy_log()
    assert raw.count(b"\n") >= 10_000

    t0 = time.perf_counter()
    report = analyze_text(raw, source="10k_noisy.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.status == "failed"
    assert report.frameworks == ["pytest"]
    assert report.summary.raw_lines >= 10_000
    assert report.summary.unique_failures == 1
    assert report.failures[0].location is not None
    assert report.failures[0].location.format() == "tests/test_hot_path.py:88"
    assert elapsed_ms < 500.0, f"10k-line analyze took {elapsed_ms:.1f}ms (budget: 500ms)"


def test_10k_noisy_log_diff_under_500ms() -> None:
    base = _build_10k_noisy_log()
    curr = base.replace(b"2026-04-22T08:00:25.0400000Z", b"2026-04-22T08:00:40.0400000Z")

    t0 = time.perf_counter()
    report = diff_texts(base, curr, threshold=parse_threshold("20%"))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.summary.matched_count == 1
    assert report.summary.regressed_count == 1
    assert elapsed_ms < 500.0, f"10k-line diff took {elapsed_ms:.1f}ms (budget: 500ms)"


def test_malformed_utf8_binary_and_truncated_logs_never_crash() -> None:
    # Malformed UTF-8 bytes + NUL bytes + unclosed group + mid-traceback truncation
    corrupt_bytes = (
        b"\xff\xfe\x00\x00##[group]Broken step\n"
        b"2026-04-22T08:00:00Z \x1b[31m=== FAILURES ===\x1b[0m\n"
        b"____ test_truncated ____\n"
        b"src/corrupt.py:12: in func\n"
        b"    bad = \x80\x81\xfe\xff\n"
        b"E   ValueError: truncated"  # no trailing newline, no summary, unclosed group
    )
    report = analyze_text(corrupt_bytes, source="corrupt.log")
    assert report.status == "failed"
    assert report.frameworks == ["pytest"]
    assert len(report.failures) == 1

    # Pure random invalid UTF-8 binary blob must not crash
    binary_blob = bytes(range(256)) * 8
    bin_report = analyze_text(binary_blob, source="binary.log")
    assert bin_report.status in ("passed", "failed")


def test_deterministic_output_across_repeated_runs() -> None:
    raw = (FIXTURES / "pytest" / "gha_multi_failure_noisy.log").read_bytes()
    d1 = analyze_text(raw, source="same.log").to_dict()
    d2 = analyze_text(raw, source="same.log").to_dict()
    d1["summary"].pop("parse_time_ms")
    d2["summary"].pop("parse_time_ms")
    assert d1 == d2


def test_cli_exit_code_matrix(capsys) -> None:
    # 0 = analyze passing log
    assert main(["analyze", str(FIXTURES / "generic" / "passing_ci.log"), "--no-color"]) == EXIT_OK
    # 1 = analyze failing log
    assert main(["analyze", str(FIXTURES / "cargo" / "cargo_build_noisy.log"), "--no-color"]) == EXIT_FAILURES_FOUND
    # 2 = unknown framework
    assert main(["analyze", str(FIXTURES / "generic" / "passing_ci.log"), "--framework", "unknown_fw"]) == EXIT_CLI_ERROR
    # 2 = negative --max-failures
    assert main(["analyze", str(FIXTURES / "generic" / "passing_ci.log"), "--max-failures", "-1"]) == EXIT_CLI_ERROR
    # 2 = no subcommand
    assert main([]) == EXIT_CLI_ERROR
    # 2 = invalid option
    assert main(["analyze", "--not-a-flag"]) == EXIT_CLI_ERROR
    capsys.readouterr()
