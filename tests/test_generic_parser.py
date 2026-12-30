"""Unit tests for the generic fallback parser (`ci_triage.parsers.generic_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "generic"


def test_generic_fallback_extracts_cmake_cpp_and_make_errors() -> None:
    raw = (FIXTURES / "cmake_make_failure_noisy.log").read_bytes()
    # Explicit generic parser verification
    report = analyze_text(raw, source="cmake_make_failure_noisy.log", framework="generic")

    assert report.status == "failed"
    assert report.frameworks == ["generic"]
    assert report.summary.unique_failures >= 1

    cpp_err = report.failures[0]
    assert cpp_err.location is not None
    assert cpp_err.location.format() == "src/core/parser.cpp:142:18"
    assert "string_view" in cpp_err.message
    assert cpp_err.step == "Compile C++ engine"
    assert cpp_err.command == "cmake --build build -j4"

    # Unknown shell/deploy tool automatically falls back to generic parser
    shell_raw = (FIXTURES / "shell_deploy_failure.log").read_bytes()
    shell_report = analyze_text(shell_raw, source="shell_deploy_failure.log")
    assert shell_report.status == "failed"
    assert shell_report.frameworks == ["generic"]


def test_generic_fallback_does_not_trigger_on_passing_log() -> None:
    raw = (FIXTURES / "passing_ci.log").read_bytes()
    report = analyze_text(raw, source="passing_ci.log")

    assert report.status == "passed"
    assert report.failures == []


def test_generic_fallback_handles_bare_exit_code_failure() -> None:
    raw = (
        "##[group]Deploy artifact\n"
        "##[command]./scripts/deploy.sh prod\n"
        "Connecting to deploy target...\n"
        "Permission denied (publickey).\n"
        "##[error]Process completed with exit code 255.\n"
        "##[endgroup]\n"
    )
    report = analyze_text(raw)
    assert report.status == "failed"
    assert report.frameworks == ["generic"]
    assert len(report.failures) == 1
    assert report.failures[0].error_code == "exit_code=255"
    assert report.failures[0].step == "Deploy artifact"
    assert any("Permission denied" in line for line in report.failures[0].context)
