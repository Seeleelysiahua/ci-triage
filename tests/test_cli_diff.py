"""CLI and output format tests for `ci-triage diff`."""

from __future__ import annotations

import json
from pathlib import Path

from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main

DIFF_FIXTURES = Path(__file__).parent / "fixtures" / "diff"


def test_cli_diff_text_and_fail_on_regression(capsys) -> None:
    base = str(DIFF_FIXTURES / "gha_ci_baseline.log")
    curr = str(DIFF_FIXTURES / "gha_ci_current.log")

    code = main(["diff", base, curr, "--threshold", "20%,2s", "--no-color"])
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "Run integration tests" in out
    assert "Build Docker image" in out
    assert "SBOM license check" in out
    assert "Legacy security audit" in out

    code_fail = main(
        ["diff", base, curr, "--threshold", "20%,2s", "--fail-on-regression", "--no-color"]
    )
    capsys.readouterr()
    assert code_fail == EXIT_FAILURES_FOUND


def test_cli_diff_json_schema(capsys) -> None:
    base = str(DIFF_FIXTURES / "pytest_durations_baseline.log")
    curr = str(DIFF_FIXTURES / "pytest_durations_current.log")

    code = main(
        ["diff", base, curr, "--kind", "test", "--threshold", "50%", "--format", "json"]
    )
    out = capsys.readouterr().out
    assert code == EXIT_OK
    data = json.loads(out)
    assert data["schema_version"] == "1.0"
    assert data["command"] == "diff"
    assert data["threshold"]["min_pct"] == 50.0
    assert data["summary"]["regressed_count"] == 2
    assert len(data["added"]) == 1
    assert len(data["removed"]) == 1


def test_cli_diff_markdown_output(capsys) -> None:
    base = str(DIFF_FIXTURES / "gha_ci_baseline.log")
    curr = str(DIFF_FIXTURES / "gha_ci_current.log")

    code = main(["diff", base, curr, "--threshold", "20%", "--format", "markdown"])
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "### CI Duration Diff" in out
    assert "| # | Kind | Step / Test |" in out
    assert "<details>" in out


def test_cli_diff_invalid_threshold_and_missing_file_exit_two(capsys) -> None:
    base = str(DIFF_FIXTURES / "gha_ci_baseline.log")
    curr = str(DIFF_FIXTURES / "gha_ci_current.log")

    code_bad_thresh = main(["diff", base, curr, "--threshold", "bogus"])
    err = capsys.readouterr().err
    assert code_bad_thresh == EXIT_CLI_ERROR
    assert "Invalid threshold" in err

    code_missing = main(["diff", "/nonexistent/base.log", curr])
    err2 = capsys.readouterr().err
    assert code_missing == EXIT_CLI_ERROR
    assert "Log file not found" in err2
