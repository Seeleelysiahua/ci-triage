"""End-to-end integration tests for v0.4.0 features (diff-failures, flaky, multi-CI platforms, gha flaky)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main
from ci_triage.timing import extract_timings

FIXTURES = Path(__file__).parent / "fixtures"


def test_cleaner_integrates_gitlab_buildkite_and_azure_platforms() -> None:
    # 1. GitLab CI -> extracts section_start/section_end groups + durations + pytest failure
    gl_raw = (FIXTURES / "platforms" / "gitlab_ci_pytest_failure.log").read_bytes()
    gl_clean = clean_log(gl_raw, source="gitlab.log", parse_timestamps=True)
    assert len(gl_clean.groups) >= 2
    assert any((g.duration_ms or 0) > 0 for g in gl_clean.groups)
    gl_report = analyze_text(gl_raw, source="gitlab.log")
    assert gl_report.status == "failed"
    assert "pytest" in gl_report.frameworks
    assert gl_report.failures[0].step is not None

    # 2. Buildkite -> extracts ---/+++/~~~ step switches + _bk;t= timestamps + cargo failure
    bk_raw = (FIXTURES / "platforms" / "buildkite_cargo_failure.log").read_bytes()
    bk_clean = clean_log(bk_raw, source="buildkite.log", parse_timestamps=True)
    assert len(bk_clean.groups) >= 2
    bk_timings = extract_timings(bk_clean, kind="step")
    assert len(bk_timings) >= 2
    bk_report = analyze_text(bk_raw, source="buildkite.log")
    assert bk_report.status == "failed"
    assert "cargo" in bk_report.frameworks

    # 3. Azure Pipelines -> extracts ##[section]Starting/Finishing + ISO timestamps + tsc failure
    az_raw = (FIXTURES / "platforms" / "azure_pipelines_tsc_failure.log").read_bytes()
    az_clean = clean_log(az_raw, source="azure.log", parse_timestamps=True)
    assert len(az_clean.groups) >= 2
    az_report = analyze_text(az_raw, source="azure.log")
    assert az_report.status == "failed"
    assert "tsc" in az_report.frameworks


def test_cli_diff_failures_all_formats_and_fail_on_new(capsys) -> None:
    base = str(FIXTURES / "pytest" / "recursive_and_collection_error.log")
    curr = str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log")

    code_json = main(["diff-failures", base, curr, "--format", "json", "--fail-on-new"])
    out = json.loads(capsys.readouterr().out)
    assert code_json == EXIT_FAILURES_FOUND
    assert out["command"] == "diff-failures"
    assert out["summary"]["new_count"] == 3
    assert out["summary"]["fixed_count"] == 2

    # Same log vs itself -> 0 new failures -> exit 0 even with --fail-on-new
    code_same = main(["diff-failures", base, base, "--format", "markdown", "--fail-on-new"])
    md = capsys.readouterr().out
    assert code_same == EXIT_OK
    assert "Pre-existing" in md or "Existing" in md


def test_cli_flaky_junit_fixtures_and_fail_on_flaky(capsys) -> None:
    runs = [str(FIXTURES / "flaky" / f"run{i}.xml") for i in range(1, 5)]

    code = main(["flaky", *runs, "--format", "json", "--fail-on-flaky"])
    payload = json.loads(capsys.readouterr().out)
    assert code == EXIT_FAILURES_FOUND
    assert payload["command"] == "flaky"
    assert payload["summary"]["flaky_count"] == 2
    assert payload["entries"][0]["flip_rate"] == 1.0

    # Fewer than 2 files -> exit 2
    assert main(["flaky", runs[0]]) == EXIT_CLI_ERROR
    capsys.readouterr()


def test_cli_gha_flaky_with_mocked_gh(monkeypatch, capsys) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/gh")

    run_logs = {
        "201": b"tests/test_a.py::test_stable PASSED\ntests/test_a.py::test_flaky PASSED\n",
        "202": b"tests/test_a.py::test_stable PASSED\ntests/test_a.py::test_flaky FAILED\n",
        "203": b"tests/test_a.py::test_stable PASSED\ntests/test_a.py::test_flaky PASSED\n",
    }

    def _fake_run(cmd, capture_output=True, check=False, timeout=None):
        if cmd[1:3] == ["run", "list"]:
            # Newest first, just like gh run list
            data = json.dumps([{"databaseId": 203}, {"databaseId": 202}, {"databaseId": 201}]).encode()
            return subprocess.CompletedProcess(cmd, 0, stdout=data, stderr=b"")
        if cmd[1:3] == ["run", "view"]:
            rid = cmd[3]
            return subprocess.CompletedProcess(cmd, 0, stdout=run_logs[rid], stderr=b"")
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"unexpected cmd")

    monkeypatch.setattr("subprocess.run", _fake_run)

    code = main(
        [
            "gha",
            "flaky",
            "--workflow",
            "ci.yml",
            "--limit",
            "3",
            "-R",
            "acme/app",
            "--format",
            "json",
            "--fail-on-flaky",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == EXIT_FAILURES_FOUND
    assert payload["summary"]["flaky_count"] == 1
    assert payload["entries"][0]["name"] == "tests/test_a.py::test_flaky"
    assert payload["entries"][0]["history"] == "✓✗✓"
