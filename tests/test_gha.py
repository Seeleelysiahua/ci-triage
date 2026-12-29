"""Unit tests for `ci-triage gha` live GitHub Actions integration (offline/mocked)."""

from __future__ import annotations

import json
import subprocess

from ci_triage.cleaner import clean_log
from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main
from ci_triage.gha import GhCliError, fetch_gha_run_log

_SAMPLE_GH_LOG = (
    "Python 3.12\tRun tests\t2026-05-05T10:00:00.0000000Z === test session starts ===\n"
    "Python 3.12\tRun tests\t2026-05-05T10:00:02.0000000Z === FAILURES ===\n"
    "Python 3.12\tRun tests\t2026-05-05T10:00:02.1000000Z ____ test_checkout ____\n"
    "Python 3.12\tRun tests\t2026-05-05T10:00:02.2000000Z src/shop.py:42: in checkout\n"
    "Python 3.12\tRun tests\t2026-05-05T10:00:02.3000000Z E   AssertionError: assert 500 == 200\n"
    "Python 3.12\tRun tests\t2026-05-05T10:00:04.0000000Z === 1 failed in 4.00s ===\n"
).encode("utf-8")

_SAMPLE_GH_LOG_SLOW = (
    "Python 3.12\tRun tests\t2026-05-06T10:00:00.0000000Z === test session starts ===\n"
    "Python 3.12\tRun tests\t2026-05-06T10:00:12.0000000Z === 10 passed in 12.00s ===\n"
).encode("utf-8")


def test_cleaner_parses_gh_cli_tab_prefixed_steps_and_durations() -> None:
    cleaned = clean_log(_SAMPLE_GH_LOG, parse_timestamps=True)
    assert len(cleaned.groups) == 1
    assert cleaned.groups[0].name == "Python 3.12 / Run tests"
    assert cleaned.groups[0].duration_ms == 4000.0
    assert cleaned.lines[0].text == "=== test session starts ==="


def test_fetch_gha_run_log_missing_gh_binary(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    try:
        fetch_gha_run_log("12345")
    except GhCliError as exc:
        assert "not found on PATH" in str(exc)
    else:
        raise AssertionError("Expected GhCliError when gh binary is missing")


def test_cli_gha_analyze_and_diff_with_mocked_gh(monkeypatch, capsys) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/gh")

    def _fake_run(cmd, capture_output=True, check=False):
        run_id = cmd[3]
        if run_id == "1001":
            return subprocess.CompletedProcess(cmd, 0, stdout=_SAMPLE_GH_LOG, stderr=b"")
        if run_id == "1002":
            return subprocess.CompletedProcess(cmd, 0, stdout=_SAMPLE_GH_LOG_SLOW, stderr=b"")
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"HTTP 404: run not found")

    monkeypatch.setattr("subprocess.run", _fake_run)

    # 1. gha analyze -> exit 1 (failure extracted)
    code_a = main(["gha", "analyze", "1001", "-R", "acme/app", "--format", "json"])
    out_a = json.loads(capsys.readouterr().out)
    assert code_a == EXIT_FAILURES_FOUND
    assert out_a["source"] == "acme/app#run/1001"
    assert out_a["frameworks"] == ["pytest"]
    assert out_a["failures"][0]["step"] == "Python 3.12 / Run tests"
    assert out_a["failures"][0]["location"]["file"] == "src/shop.py"

    # 2. gha diff -> compares synthetic step durations from gh logs (4s -> 12s, +200%)
    code_d = main(
        [
            "gha",
            "diff",
            "1001",
            "1002",
            "-R",
            "acme/app",
            "--threshold",
            "50%",
            "--format",
            "json",
            "--fail-on-regression",
        ]
    )
    out_d = json.loads(capsys.readouterr().out)
    assert code_d == EXIT_FAILURES_FOUND
    assert out_d["regressions"][0]["name"] == "Python 3.12 / Run tests"
    assert out_d["regressions"][0]["delta_ms"] == 8000.0

    # 3. Missing run ID -> exit 2
    code_err = main(["gha", "analyze", "9999", "-R", "acme/app"])
    err = capsys.readouterr().err
    assert code_err == EXIT_CLI_ERROR
    assert "404" in err

    # 4. Missing action -> exit 2
    code_missing = main(["gha"])
    capsys.readouterr()
    assert code_missing == EXIT_CLI_ERROR
