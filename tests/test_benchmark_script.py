"""Unit and CLI subprocess tests for scripts/benchmark.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from ci_triage import analyze_text, detect_flaky_texts, diff_texts, parse_threshold

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCHMARK_SCRIPT = REPO_ROOT / "scripts" / "benchmark.py"


def _load_benchmark_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ci_triage_benchmark", BENCHMARK_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BENCHMARK_SCRIPT), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def test_benchmark_quick_json_cli() -> None:
    proc = _run_cli("--quick", "--format", "json")
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"

    payload = json.loads(proc.stdout)
    assert isinstance(payload["python_version"], str) and payload["python_version"]
    assert isinstance(payload["platform"], str) and payload["platform"]
    assert isinstance(payload["ci_triage_version"], str) and payload["ci_triage_version"]
    assert payload["quick"] is True
    assert payload["iterations"] == 1
    assert payload["all_passed"] is True

    results = payload["results"]
    assert isinstance(results, list) and len(results) >= 8

    required_keys = {
        "workload",
        "category",
        "lines",
        "iterations",
        "median_ms",
        "min_ms",
        "throughput_lines_per_sec",
        "budget_ms",
        "passed",
        "status",
    }
    categories: set[str] = set()
    by_workload: dict[str, dict] = {}
    for entry in results:
        assert required_keys.issubset(entry.keys())
        assert entry["lines"] > 0
        assert entry["median_ms"] >= 0
        assert entry["min_ms"] <= entry["median_ms"]
        assert entry["throughput_lines_per_sec"] > 0
        assert entry["passed"] is True, f"Budget exceeded: {entry}"
        assert entry["status"] == "PASS"
        assert entry["median_ms"] <= entry["budget_ms"]
        categories.add(entry["category"])
        by_workload[entry["workload"]] = entry

    assert {"analyze", "diff", "diff-failures", "flaky", "batch"}.issubset(categories)
    assert by_workload["analyze (synthetic 10k failing)"]["lines"] == 10_000
    assert by_workload["analyze (synthetic 10k failing)"]["budget_ms"] == 500.0
    assert by_workload["analyze (synthetic 10k passing)"]["lines"] == 10_000
    assert by_workload["analyze (synthetic 10k passing)"]["budget_ms"] == 500.0


def test_benchmark_quick_markdown_cli() -> None:
    proc = _run_cli("--quick", "--format", "markdown")
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"

    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert lines[0] == "| Workload | Lines | Median (ms) | Throughput (lines/s) | Budget | Status |"
    assert lines[1].startswith("| --- |")
    assert len(lines) >= 10
    for row in lines[2:]:
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert len(cells) == 6
        assert cells[4].endswith(" ms")
        assert cells[5] == "PASS"


def test_benchmark_quick_text_and_iterations_cli() -> None:
    proc = _run_cli("--quick", "--format", "text", "--iterations", "2")
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
    assert "ci-triage " in proc.stdout
    assert "Workload" in proc.stdout
    assert "PASS" in proc.stdout
    assert "FAIL" not in proc.stdout


def test_benchmark_rejects_invalid_iterations() -> None:
    proc = _run_cli("--quick", "--iterations", "0")
    assert proc.returncode == 2
    assert "--iterations must be >= 1" in proc.stderr


def test_benchmark_fixtures_and_synthetic_generators() -> None:
    mod = _load_benchmark_module()

    expected_frameworks = {
        "pytest", "tsc", "jest", "cargo", "docker",
        "go", "dotnet", "bazel", "phpunit", "rspec",
    }
    declared_frameworks = {name for name, _, _ in mod.FIXTURE_SPECS}
    assert expected_frameworks == declared_frameworks
    for _name, rel, _in_quick in mod.FIXTURE_SPECS:
        fixture_path = mod.FIXTURES_DIR / rel
        assert fixture_path.is_file(), f"Missing fixture: {fixture_path}"
        assert fixture_path.read_bytes().count(b"\n") >= 3_000

    fail_log = mod.build_synthetic_log(10_000, failing=True)
    pass_log = mod.build_synthetic_log(10_000, failing=False)
    assert fail_log.count(b"\n") == 10_000
    assert pass_log.count(b"\n") == 10_000

    fail_report = analyze_text(fail_log, source="fail.log")
    assert fail_report.status == "failed"
    assert fail_report.summary.unique_failures == 1

    pass_report = analyze_text(pass_log, source="pass.log")
    assert pass_report.status == "passed"
    assert pass_report.summary.unique_failures == 0

    head, _, _ = fail_log.rsplit(b"\n", 2)
    curr_log = head + b"\n2026-04-22T08:01:05.0000000Z ##[endgroup]\n"
    diff_report = diff_texts(fail_log, curr_log, threshold=parse_threshold("20%"))
    assert diff_report.summary.regressed_count >= 1

    flaky_runs = mod.build_flaky_runs(num_runs=5, tests_per_run=100)
    assert len(flaky_runs) == 5
    flaky_report = detect_flaky_texts(flaky_runs)
    assert flaky_report.flaky_count >= 1

    over_budget = mod.measure("forced-fail", "test", 10, 0.0, 1, lambda: sum(range(1000)))
    assert over_budget.passed is False
    assert over_budget.status == "FAIL"
