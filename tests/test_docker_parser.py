"""Unit tests for the Docker BuildKit parser (`ci_triage.parsers.docker_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "docker"


def test_docker_buildkit_noisy_stage_failure() -> None:
    raw = (FIXTURES / "docker_buildkit_noisy.log").read_bytes()
    report = analyze_text(raw, source="docker_buildkit_noisy.log", max_context=10)

    assert report.status == "failed"
    assert report.frameworks == ["docker"]
    assert report.summary.raw_lines > 3000
    assert report.summary.unique_failures == 1

    item = report.failures[0]
    assert item.target == "[builder 5/6] RUN pip wheel --no-cache-dir -r requirements.txt"
    assert item.location is not None
    assert item.location.format() == "Dockerfile:24"
    assert item.error_code == "exit_code=1"
    assert "did not complete successfully: exit code: 1" in item.message
    assert item.step == "Build production container image"
    assert any("pg_config executable not found" in line for line in item.context)


def test_docker_multistage_copy_missing_file() -> None:
    raw = (FIXTURES / "docker_multistage_copy_error.log").read_bytes()
    report = analyze_text(raw, source="docker_multistage_copy_error.log")

    assert report.status == "failed"
    assert report.frameworks == ["docker"]
    assert report.summary.unique_failures == 1

    item = report.failures[0]
    assert "[runtime 3/4] COPY --from=builder" in item.target
    assert item.location is not None
    assert item.location.format() == "docker/web.Dockerfile:37"
    assert "/app/dist/bundle.js" in item.message
    assert "not found" in item.message
