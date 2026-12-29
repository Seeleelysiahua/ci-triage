"""CLI and output format tests for `ci-triage analyze`."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main

FIXTURES = Path(__file__).parent / "fixtures"


def test_cli_analyze_passing_log_exits_zero(capsys) -> None:
    log_path = str(FIXTURES / "generic" / "passing_ci.log")
    code = main(["analyze", log_path, "--no-color"])
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "PASSED" in captured.out
    assert "No failures detected." in captured.out


def test_cli_analyze_json_schema(capsys) -> None:
    log_path = str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log")
    code = main(["analyze", log_path, "--format", "json"])
    captured = capsys.readouterr()

    assert code == EXIT_FAILURES_FOUND
    data = json.loads(captured.out)
    assert data["schema_version"] == "1.0"
    assert data["command"] == "analyze"
    assert data["status"] == "failed"
    assert data["frameworks"] == ["pytest"]
    assert data["summary"]["unique_failures"] == 3
    assert len(data["failures"]) == 3


def test_cli_analyze_markdown_collapsible_output(capsys) -> None:
    log_path = str(FIXTURES / "tsc" / "gha_pretty_noisy.log")
    code = main(["analyze", log_path, "--format", "markdown"])
    captured = capsys.readouterr()

    assert code == EXIT_FAILURES_FOUND
    assert "### CI Triage Summary — ❌ Failed" in captured.out
    assert "<details>" in captured.out
    assert "TS2345" in captured.out
    assert "`src/api/client.ts:87:23`" in captured.out


def test_cli_analyze_missing_file_exits_two(capsys) -> None:
    code = main(["analyze", "/nonexistent/path/build.log"])
    captured = capsys.readouterr()

    assert code == EXIT_CLI_ERROR
    assert "Log file not found" in captured.err


def test_cli_analyze_stdin_pipe() -> None:
    log_bytes = (FIXTURES / "tsc" / "standard_monorepo_errors.log").read_bytes()
    proc = subprocess.run(
        [sys.executable, "-m", "ci_triage", "analyze", "--format", "json"],
        input=log_bytes,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == EXIT_FAILURES_FOUND
    payload = json.loads(proc.stdout.decode("utf-8"))
    assert payload["source"] == "<stdin>"
    assert payload["frameworks"] == ["tsc"]
    assert payload["summary"]["unique_failures"] == 3
