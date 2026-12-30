#!/usr/bin/env python3
"""Zero-dependency, reproducible performance benchmark suite for ci-triage."""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ci_triage import (  # noqa: E402
    __version__,
    analyze_batch,
    analyze_text,
    detect_flaky_texts,
    diff_failure_logs,
    diff_texts,
    parse_threshold,
)

FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

FIXTURE_SPECS: list[tuple[str, str, bool]] = [
    ("pytest", "pytest/gha_multi_failure_noisy.log", True),
    ("tsc", "tsc/gha_pretty_noisy.log", False),
    ("jest", "jest/jest_gha_multi_failure_noisy.log", False),
    ("cargo", "cargo/cargo_build_noisy.log", False),
    ("docker", "docker/docker_buildkit_noisy.log", False),
    ("go", "go/go_test_noisy_gha.log", False),
    ("dotnet", "dotnet/dotnet_test_and_build_noisy_gha.log", False),
    ("bazel", "bazel/bazel_build_fail.log", True),
    ("phpunit", "php_ruby/phpunit_fail.log", True),
    ("rspec", "php_ruby/rspec_fail.log", False),
]


@dataclass(slots=True)
class BenchmarkResult:
    workload: str
    category: str
    lines: int
    iterations: int
    median_ms: float
    min_ms: float
    throughput_lines_per_sec: float
    budget_ms: float
    passed: bool
    status: str


def build_synthetic_log(num_lines: int, *, failing: bool = True) -> bytes:
    """Synthesize a deterministic noisy GHA log with timestamps, ANSI, and progress lines."""
    cur = datetime(2026, 4, 22, 8, 0, 0, tzinfo=timezone.utc)
    tail_size = 9 if failing else 2
    remaining = max(2, num_lines - 2 - tail_size)
    pair_count = remaining // 2
    lines: list[str] = [
        "2026-04-22T08:00:00.0000000Z ##[group]Build and test",
        "2026-04-22T08:00:00.0100000Z ##[command]pytest -vv",
    ]
    if remaining % 2 == 1:
        lines.append(f"2026-04-22T08:00:00.0150000Z collected {pair_count} items")
    for i in range(pair_count):
        ts = cur.strftime("%Y-%m-%dT%H:%M:%S.") + f"{cur.microsecond:06d}0Z "
        cur += timedelta(milliseconds=2)
        lines.append(f"{ts}\x1b[36mDownloading\x1b[0m pkg-{i % 100} [=======>  ] {i % 100}% 16.4 MB/s")
        lines.append(f"{ts}\x1b[32mtests/test_mod_{i % 50}.py::test_case_{i:05d} PASSED\x1b[0m")
    end_ts = (cur + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z ")
    if failing:
        lines.extend([
            f"{end_ts}=================================== FAILURES ===================================",
            f"{end_ts}__________________________ test_hot_path_regression ___________________________",
            f"{end_ts}tests/test_hot_path.py:88: in test_hot_path_regression",
            f"{end_ts}    assert latency_ms < 50",
            f"{end_ts}\x1b[31mE   AssertionError: assert 142.3 < 50\x1b[0m",
            f"{end_ts}=========================== short test summary info ============================",
            f"{end_ts}FAILED tests/test_hot_path.py::test_hot_path_regression - AssertionError: assert 142.3 < 50",
            f"{end_ts}==================== 1 failed, {pair_count} passed in 25.03s ===========================",
            f"{end_ts}##[endgroup]",
        ])
    else:
        lines.extend([
            f"{end_ts}==================== {pair_count} passed in 25.03s ===========================",
            f"{end_ts}##[endgroup]",
        ])
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_flaky_runs(num_runs: int = 5, tests_per_run: int = 400) -> list[tuple[str, bytes]]:
    """Synthesize chronological pytest logs containing deterministic flaky & stable tests."""
    runs: list[tuple[str, bytes]] = []
    for r in range(num_runs):
        lines = [f"collected {tests_per_run} items"]
        for i in range(tests_per_run):
            is_flaky_fail = (i % 25 == 0) and (r % 2 == 1)
            status = "FAILED" if is_flaky_fail else "PASSED"
            lines.append(f"tests/test_suite_{i % 20}.py::test_case_{i:04d} {status}")
        runs.append((f"run_{r + 1}.log", ("\n".join(lines) + "\n").encode("utf-8")))
    return runs


def measure(
    workload: str,
    category: str,
    lines: int,
    budget_ms: float,
    iterations: int,
    fn: Callable[[], Any],
) -> BenchmarkResult:
    """Warm up once, time N iterations, and compute median, min, and throughput."""
    fn()
    samples: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    median_ms = statistics.median(samples)
    min_ms = min(samples)
    throughput = (lines / (median_ms / 1000.0)) if median_ms > 0 else 0.0
    passed = median_ms <= budget_ms
    return BenchmarkResult(
        workload=workload,
        category=category,
        lines=lines,
        iterations=iterations,
        median_ms=round(median_ms, 2),
        min_ms=round(min_ms, 2),
        throughput_lines_per_sec=round(throughput, 1),
        budget_ms=budget_ms,
        passed=passed,
        status="PASS" if passed else "FAIL",
    )


def run_benchmarks(*, iterations: int = 3, quick: bool = False) -> list[BenchmarkResult]:
    """Execute the full or quick ci-triage benchmark suite."""
    results: list[BenchmarkResult] = []
    loaded_fixtures: list[tuple[str, Path, bytes, int]] = []
    for name, rel, in_quick in FIXTURE_SPECS:
        path = FIXTURES_DIR / rel
        raw = path.read_bytes()
        n_lines = raw.count(b"\n")
        loaded_fixtures.append((name, path, raw, n_lines))
        if quick and not in_quick:
            continue
        results.append(measure(
            f"analyze ({name} fixture)", "analyze", n_lines, 300.0, iterations,
            lambda b=raw, s=rel: analyze_text(b, source=s),
        ))

    log_10k_fail = build_synthetic_log(10_000, failing=True)
    log_10k_pass = build_synthetic_log(10_000, failing=False)
    results.append(measure(
        "analyze (synthetic 10k failing)", "analyze", log_10k_fail.count(b"\n"), 500.0, iterations,
        lambda: analyze_text(log_10k_fail, source="synth_10k_fail.log"),
    ))
    results.append(measure(
        "analyze (synthetic 10k passing)", "analyze", log_10k_pass.count(b"\n"), 500.0, iterations,
        lambda: analyze_text(log_10k_pass, source="synth_10k_pass.log"),
    ))

    if not quick:
        log_50k = build_synthetic_log(50_000, failing=True)
        results.append(measure(
            "analyze (synthetic 50k noisy)", "analyze", log_50k.count(b"\n"), 2500.0, iterations,
            lambda: analyze_text(log_50k, source="synth_50k.log"),
        ))

    head, _, _ = log_10k_fail.rsplit(b"\n", 2)
    diff_curr = head + b"\n2026-04-22T08:01:05.0000000Z ##[endgroup]\n"
    thresh = parse_threshold("20%")
    results.append(measure(
        "diff (2x 10k GHA logs)", "diff", log_10k_fail.count(b"\n") + diff_curr.count(b"\n"),
        1000.0, iterations, lambda: diff_texts(log_10k_fail, diff_curr, threshold=thresh),
    ))

    pytest_raw = loaded_fixtures[0][2]
    pytest_curr = pytest_raw + b"FAILED tests/test_new.py::test_added - ValueError: new boom\n"
    results.append(measure(
        "diff-failures (2x 3.7k logs)", "diff-failures",
        pytest_raw.count(b"\n") + pytest_curr.count(b"\n"), 500.0, iterations,
        lambda: diff_failure_logs(pytest_raw, pytest_curr),
    ))

    flaky_runs = build_flaky_runs(num_runs=5, tests_per_run=200 if quick else 400)
    flaky_lines = sum(raw.count(b"\n") for _, raw in flaky_runs)
    results.append(measure(
        "flaky (5 runs)", "flaky", flaky_lines, 500.0, iterations,
        lambda: detect_flaky_texts(flaky_runs),
    ))

    batch_subset = loaded_fixtures[:4] if quick else loaded_fixtures
    batch_paths = [item[1] for item in batch_subset]
    batch_lines = sum(item[3] for item in batch_subset)
    results.append(measure(
        f"batch ({len(batch_paths)} matrix logs)", "batch", batch_lines, 2000.0, iterations,
        lambda: analyze_batch(batch_paths),
    ))
    return results


def format_markdown(results: list[BenchmarkResult]) -> str:
    rows = [
        "| Workload | Lines | Median (ms) | Throughput (lines/s) | Budget | Status |",
        "| --- | ---: | ---: | ---: | ---: | :---: |",
    ]
    for r in results:
        rows.append(
            f"| {r.workload} | {r.lines:,} | {r.median_ms:.2f} | "
            f"{r.throughput_lines_per_sec:,.0f} | {r.budget_ms:.0f} ms | {r.status} |"
        )
    return "\n".join(rows) + "\n"


def format_text(results: list[BenchmarkResult]) -> str:
    hdr = f"{'Workload':<34} {'Lines':>8} {'Median(ms)':>11} {'Min(ms)':>9} {'Lines/s':>11} {'Budget':>9} {'Status':>6}"
    lines = [
        f"ci-triage {__version__} benchmark | Python {platform.python_version()} | {platform.platform()}",
        hdr,
        "-" * len(hdr),
    ]
    for r in results:
        lines.append(
            f"{r.workload:<34} {r.lines:>8,} {r.median_ms:>11.2f} {r.min_ms:>9.2f} "
            f"{r.throughput_lines_per_sec:>11,.0f} {r.budget_ms:>6.0f} ms {r.status:>6}"
        )
    return "\n".join(lines) + "\n"


def format_json(results: list[BenchmarkResult], *, iterations: int, quick: bool) -> str:
    payload = {
        "ci_triage_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "iterations": iterations,
        "quick": quick,
        "all_passed": all(r.passed for r in results),
        "results": [asdict(r) for r in results],
    }
    return json.dumps(payload, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Performance benchmark suite for ci-triage.")
    parser.add_argument("--format", choices=("markdown", "json", "text"), default="markdown")
    parser.add_argument("--iterations", type=int, default=None, help="Timed iterations per workload (default: 3, or 1 with --quick).")
    parser.add_argument("--quick", action="store_true", help="Run a lightweight subset for fast CI verification.")
    args = parser.parse_args(argv)
    iterations = args.iterations if args.iterations is not None else (1 if args.quick else 3)
    if iterations < 1:
        parser.error("--iterations must be >= 1")

    results = run_benchmarks(iterations=iterations, quick=args.quick)
    if args.format == "json":
        sys.stdout.write(format_json(results, iterations=iterations, quick=args.quick))
    elif args.format == "text":
        sys.stdout.write(format_text(results))
    else:
        sys.stdout.write(format_markdown(results))
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
