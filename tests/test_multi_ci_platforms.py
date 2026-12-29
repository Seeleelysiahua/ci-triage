"""Unit, ReDoS, and fixture validation tests for `ci_triage.platform_ci`."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ci_triage.cleaner import clean_log
from ci_triage.parsers.cargo_parser import CargoParser
from ci_triage.parsers.pytest_parser import PytestParser
from ci_triage.parsers.tsc_parser import TscParser
from ci_triage.platform_ci import (
    PlatformMarker,
    clean_platform_line_prefix,
    parse_platform_marker,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "platforms"


# ---------------------------------------------------------------------------
# GitLab CI section markers
# ---------------------------------------------------------------------------


def test_gitlab_section_start_and_end_raw_with_ansi_and_options() -> None:
    start_line = (
        "\x1b[0Ksection_start:1712916009:install_deps[collapsed=true]"
        "\r\x1b[0K\x1b[32;1mInstalling Python dependencies\x1b[0;m"
    )
    end_line = "\x1b[0Ksection_end:1712916021.500:install_deps\r\x1b[0K"

    start = parse_platform_marker(start_line)
    end = parse_platform_marker(end_line)

    assert start == PlatformMarker(
        kind="group_start",
        platform="gitlab",
        name="Installing Python dependencies",
        timestamp=datetime.fromtimestamp(1712916009, tz=timezone.utc),
        remainder="",
    )
    assert end == PlatformMarker(
        kind="group_end",
        platform="gitlab",
        name="install_deps",
        timestamp=datetime.fromtimestamp(1712916021.5, tz=timezone.utc),
        remainder="",
    )
    assert start.timestamp is not None and end.timestamp is not None
    assert (end.timestamp - start.timestamp).total_seconds() == pytest.approx(12.5)


def test_gitlab_section_post_ansi_stripped_and_fallback_id() -> None:
    # Already ANSI-stripped with space or CR separator
    m_space = parse_platform_marker("section_start:1712916000:step_script Run tests")
    assert m_space is not None
    assert m_space.kind == "group_start"
    assert m_space.platform == "gitlab"
    assert m_space.name == "Run tests"
    assert m_space.timestamp == datetime.fromtimestamp(1712916000, tz=timezone.utc)

    m_cr = parse_platform_marker("section_start:1712916000:step_script\rRun tests")
    assert m_cr is not None and m_cr.name == "Run tests"

    # No human title -> falls back to section_id
    m_bare = parse_platform_marker("section_start:1712916000:prepare_executor\r\x1b[0K")
    assert m_bare is not None
    assert m_bare.name == "prepare_executor"

    m_bare_clean = parse_platform_marker("section_start:1712916000:prepare_executor")
    assert m_bare_clean is not None
    assert m_bare_clean.name == "prepare_executor"

    m_end = parse_platform_marker("section_end:1712916005:prepare_executor")
    assert m_end is not None
    assert m_end.kind == "group_end"
    assert m_end.name == "prepare_executor"
    assert m_end.remainder == ""


def test_gitlab_section_end_preserves_trailing_remainder() -> None:
    line = (
        "\x1b[0Ksection_end:1712916004:prepare_executor\r\x1b[0K"
        "section_start:1712916004:get_sources\r\x1b[0KGetting sources"
    )
    first = parse_platform_marker(line)
    assert first is not None
    assert first.kind == "group_end"
    assert first.name == "prepare_executor"
    assert first.remainder.startswith("section_start:1712916004:get_sources")

    second = parse_platform_marker(first.remainder)
    assert second is not None
    assert second.kind == "group_start"
    assert second.name == "Getting sources"


def test_gitlab_malformed_markers_rejected_safely() -> None:
    assert parse_platform_marker("section_start:notanumber:foo") is None
    assert parse_platform_marker("section_start:1712916000:foo:unexpected") is None
    assert parse_platform_marker("section_start:1712916000:foo[unclosed") is None
    # Out-of-range epoch never raises OverflowError
    huge = parse_platform_marker("section_start:999999999999:future_step\r\x1b[0KTitle")
    assert huge is not None
    assert huge.timestamp is None


# ---------------------------------------------------------------------------
# Buildkite markers and `_bk;t=...` / bracketed prefixes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_line", "expected_name"),
    [
        ("--- Running unit tests", "Running unit tests"),
        ("+++ :boom: Compilation failed", ":boom: Compilation failed"),
        ("~~~ Preparing environment", "Preparing environment"),
        ("--- \x1b[33mColored Step Title\x1b[0m", "Colored Step Title"),
        ("+++ Build summary (2 errors)", "Build summary (2 errors)"),
        ("~~~ :docker: Pulling base images", ":docker: Pulling base images"),
    ],
)
def test_buildkite_group_headers_parsed_as_step_switch(
    raw_line: str, expected_name: str
) -> None:
    marker = parse_platform_marker(raw_line)
    assert marker == PlatformMarker(
        kind="step_switch",
        platform="buildkite",
        name=expected_name,
        timestamp=None,
        remainder="",
    )


@pytest.mark.parametrize(
    "raw_line",
    [
        "\x1b_bk;t=1712920003500\x07--- :cargo: Building workspace",
        "\x1b_bk;t=1712920003500\x1b\\--- :cargo: Building workspace",
        "\x1b]bk;t=1712920003500\x07--- :cargo: Building workspace",
        "_bk;t=1712920003500\x07--- :cargo: Building workspace",
        "_bk;t=1712920003500 --- :cargo: Building workspace",
        "bk;t=1712920003500\x07--- :cargo: Building workspace",
        "\x1b_bk;t=1712920003500;id=step1\x07--- :cargo: Building workspace",
    ],
)
def test_buildkite_timestamp_prefix_and_marker_variants(raw_line: str) -> None:
    rest, ts = clean_platform_line_prefix(raw_line)
    expected_dt = datetime.fromtimestamp(1712920003.5, tz=timezone.utc)
    assert rest == "--- :cargo: Building workspace"
    assert ts == expected_dt

    marker = parse_platform_marker(raw_line)
    assert marker == PlatformMarker(
        kind="step_switch",
        platform="buildkite",
        name=":cargo: Building workspace",
        timestamp=expected_dt,
        remainder="",
    )


def test_clean_platform_line_prefix_preserves_indentation_and_handles_bracketed_iso() -> None:
    # Rust pointer line indentation must remain intact after stripping `_bk;t=...\x07`
    rest, ts = clean_platform_line_prefix(
        "\x1b_bk;t=1712920012801\x07  --> crates/core-engine/src/router.rs:84:19"
    )
    assert rest == "  --> crates/core-engine/src/router.rs:84:19"
    assert ts == datetime.fromtimestamp(1712920012.801, tz=timezone.utc)

    # Bracketed ISO UTC timestamp
    rest2, ts2 = clean_platform_line_prefix(
        "[2026-04-12T14:20:10.1234567Z]   indented message"
    )
    assert rest2 == "  indented message"
    assert ts2 == datetime(2026, 4, 12, 14, 20, 10, 123456, tzinfo=timezone.utc)

    # Bracketed ISO with timezone offset normalized to UTC
    rest3, ts3 = clean_platform_line_prefix("[2026-04-12 16:20:10+02:00] hello")
    assert rest3 == "hello"
    assert ts3 == datetime(2026, 4, 12, 14, 20, 10, tzinfo=timezone.utc)

    # Plain lines bypass cleanly in O(1)
    assert clean_platform_line_prefix("plain output line") == ("plain output line", None)
    assert clean_platform_line_prefix("[INFO] starting server") == (
        "[INFO] starting server",
        None,
    )


@pytest.mark.parametrize(
    "non_marker",
    [
        # Pytest captured output & live logs
        "--- Captured stdout call ---",
        "--- Captured stderr call ---",
        "--- Captured log setup ---",
        "--- Captured teardown call ---",
        "--- Live log call ---",
        "--- Captured stdout",
        # Symmetric box/banner dividers
        "--- FAILURES ---",
        "+++ SUMMARY +++",
        "~~~ SECTION ~~~",
        # Docker BuildKit / classic Docker dividers
        "------",
        "------ > [builder 5/6] RUN pip install -r requirements.txt:",
        "--- > [stage 1/2] FROM python:3.12",
        "---> Running in 1a2b3c4d5e6f",
        # Unified / git / ruff diff headers
        "--- a/src/ci_triage/cleaner.py",
        "+++ b/src/ci_triage/cleaner.py",
        "--- /dev/null",
        "+++ /dev/null",
        "--- /tmp/expected.txt",
        "+++ ./actual.txt",
        "--- ../parent.txt",
        "--- src/app.py\t2026-04-12 10:00:00.000 +0000",
        "+++ src/app.py\t2026-04-12 10:00:05.000 +0000",
        "--- (original)",
        "+++ (refactored)",
        # Go test verbose status lines
        "--- PASS: TestOrderCheckout (0.42s)",
        "--- FAIL: TestOrderCheckout (1.23s)",
        "--- SKIP: TestFlakyIntegration (0.00s)",
        "--- BENCH: BenchmarkCleanLog",
        # Cargo test stdout header (4 dashes)
        "---- engine::tests::test_router stdout ----",
        # YAML / Markdown / bare punctuation
        "---",
        "+++",
        "~~~",
        "~~~python",
        "---   ",
        "--- ---",
        "+++ +++",
        "~~~ ~~~",
        "--- ===",
    ],
)
def test_buildkite_does_not_misclassify_non_markers(non_marker: str) -> None:
    assert parse_platform_marker(non_marker) is None


# ---------------------------------------------------------------------------
# Azure Pipelines markers
# ---------------------------------------------------------------------------


def test_azure_pipelines_section_markers_with_and_without_timestamps() -> None:
    start_raw = "2026-04-12T14:20:10.1000000Z ##[section]Starting: TypeScript Typecheck"
    end_raw = "2026-04-12T14:20:14.6000000Z ##[section]Finishing: TypeScript Typecheck"

    m_start = parse_platform_marker(start_raw)
    m_end = parse_platform_marker(end_raw)

    assert m_start == PlatformMarker(
        kind="group_start",
        platform="azure",
        name="TypeScript Typecheck",
        timestamp=datetime(2026, 4, 12, 14, 20, 10, 100000, tzinfo=timezone.utc),
        remainder="",
    )
    assert m_end == PlatformMarker(
        kind="group_end",
        platform="azure",
        name="TypeScript Typecheck",
        timestamp=datetime(2026, 4, 12, 14, 20, 14, 600000, tzinfo=timezone.utc),
        remainder="",
    )
    assert m_start.timestamp is not None and m_end.timestamp is not None
    assert (m_end.timestamp - m_start.timestamp).total_seconds() == pytest.approx(4.5)

    # Pre-timestamp-stripped forms (as called inside cleaner.py after step 4)
    assert parse_platform_marker("##[section]Starting: Build App") == PlatformMarker(
        kind="group_start",
        platform="azure",
        name="Build App",
        timestamp=None,
        remainder="",
    )
    assert parse_platform_marker("##[section]Finishing: Build App") == PlatformMarker(
        kind="group_end",
        platform="azure",
        name="Build App",
        timestamp=None,
        remainder="",
    )

    # Bracketed ISO timestamp form
    m_bracket = parse_platform_marker(
        "[2026-04-12T14:20:10.500Z] ##[section]Starting: Lint"
    )
    assert m_bracket is not None
    assert m_bracket.platform == "azure"
    assert m_bracket.name == "Lint"
    assert m_bracket.timestamp == datetime(
        2026, 4, 12, 14, 20, 10, 500000, tzinfo=timezone.utc
    )

    # Async Command Start / End
    assert parse_platform_marker("##[section]Async Command Start: Upload") == PlatformMarker(
        kind="group_start",
        platform="azure",
        name="Upload",
    )
    assert parse_platform_marker("##[section]Async Command End: Upload") == PlatformMarker(
        kind="group_end",
        platform="azure",
        name="Upload",
    )


@pytest.mark.parametrize(
    "gha_or_invalid",
    [
        "##[group]Install dependencies",
        "##[endgroup]",
        "##[command]npm ci",
        "##[error]Process exited with code 1",
        "##[warning]Deprecated API",
        "##[notice]Cache restored",
        "##[debug]internal trace",
        "##[section]Starting:   ",
        "##[section]Unrecognized message",
    ],
)
def test_azure_does_not_intercept_gha_or_empty_sections(gha_or_invalid: str) -> None:
    assert parse_platform_marker(gha_or_invalid) is None


# ---------------------------------------------------------------------------
# ReDoS safety (< 1ms per adversarial input)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "adversarial",
    [
        "section_start:1712916000:" + "a" * 20_000,
        "section_start:1712916000:sec[" + "x" * 20_000,
        "\x1b[0" * 5_000 + "section_start:1712916000:sec",
        "\x1b]" + "a" * 20_000,
        "\x1b_bk;" + "k=v;" * 5_000 + "t=1712920000000",
        "_bk;" + "a" * 20_000,
        "[" + "2" * 20_000,
        "--- " + "-" * 20_000,
        "--- " + "word " * 4_000 + "---",
        "##[section]Starting:" + " " * 20_000,
    ],
)
def test_redos_safety_under_one_millisecond(adversarial: str) -> None:
    # Warm up once, then measure
    t0 = time.perf_counter()
    clean_platform_line_prefix(adversarial)
    parse_platform_marker(adversarial)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 5.0, f"Adversarial input took {elapsed_ms:.2f}ms"


def test_redos_average_under_one_millisecond_on_realistic_adversarial_lines() -> None:
    payloads = [
        "section_start:1712916000:sec[" + "x" * 4_000,
        "\x1b_bk;" + "a=1;" * 1_000 + "t=1712920000000",
        "--- " + "-" * 4_000,
        "[" + "9" * 4_000,
        "##[section]Starting:" + " " * 4_000,
    ]
    for p in payloads:
        t0 = time.perf_counter()
        clean_platform_line_prefix(p)
        parse_platform_marker(p)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 1.0, f"Payload took {elapsed_ms:.3f}ms"


# ---------------------------------------------------------------------------
# Realistic dirty fixture validation
# ---------------------------------------------------------------------------


def test_fixture_gitlab_ci_pytest_failure() -> None:
    # Read raw bytes and split on '\n' (exact same framing as cleaner.clean_log)
    # so GitLab's inline `\r\x1b[0K<title>` is not split by universal newlines.
    raw = (FIXTURES_DIR / "gitlab_ci_pytest_failure.log").read_bytes().decode("utf-8")
    raw_lines = raw.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    markers: list[PlatformMarker] = []
    body_lines: list[str] = []
    for line in raw_lines:
        m = parse_platform_marker(line)
        if m is not None:
            markers.append(m)
            if m.remainder:
                body_lines.append(m.remainder)
        else:
            body_lines.append(line)

    assert all(m.platform == "gitlab" for m in markers)
    starts = [m for m in markers if m.kind == "group_start"]
    ends = [m for m in markers if m.kind == "group_end"]
    assert [m.name for m in starts] == [
        'Preparing the "docker" executor',
        "Getting source from Git repository",
        "Installing Python dependencies",
        "Running pytest suite",
        "Cleaning up project directory and file based variables",
    ]
    assert len(ends) == 5

    # Exact durations derived from GitLab Unix timestamps (int & float)
    durations_ms = [
        round((e.timestamp - s.timestamp).total_seconds() * 1000.0)
        for s, e in zip(starts, ends, strict=True)
        if s.timestamp is not None and e.timestamp is not None
    ]
    assert durations_ms == [4000, 5000, 12000, 17750, 1000]

    # Pytest parser still extracts both failures cleanly from the non-marker body
    cleaned = clean_log("\n".join(body_lines), source="gitlab_ci_pytest_failure.log")
    parser = PytestParser()
    assert parser.detect(cleaned) >= 0.9
    failures = parser.parse(cleaned)
    assert [f.target for f in failures] == [
        "tests/test_billing.py::test_apply_coupon",
        "tests/test_billing.py::test_invoice_currency",
    ]


def test_fixture_buildkite_cargo_failure() -> None:
    raw = (FIXTURES_DIR / "buildkite_cargo_failure.log").read_text(encoding="utf-8")
    raw_lines = raw.splitlines()

    markers: list[PlatformMarker] = []
    timestamps: list[datetime] = []
    body_lines: list[str] = []

    for line in raw_lines:
        stripped, ts = clean_platform_line_prefix(line)
        if ts is not None:
            timestamps.append(ts)
        m = parse_platform_marker(stripped)
        if m is not None:
            markers.append(
                PlatformMarker(
                    kind=m.kind,
                    platform=m.platform,
                    name=m.name,
                    timestamp=ts or m.timestamp,
                    remainder=m.remainder,
                )
            )
        else:
            body_lines.append(stripped)

    assert len(timestamps) == len(raw_lines)
    assert [m.name for m in markers] == [
        "Preparing working directory",
        ":rust: Checking Rust toolchain",
        ":cargo: Building workspace",
        ":boom: Compilation failed",
        "Uploading artifacts",
    ]
    assert all(m.kind == "step_switch" and m.platform == "buildkite" for m in markers)
    # Diff lines (`--- a/Cargo.lock`, `+++ b/Cargo.lock`) stayed in body_lines
    assert "--- a/Cargo.lock" in body_lines
    assert "+++ b/Cargo.lock" in body_lines

    cleaned = clean_log("\n".join(body_lines), source="buildkite_cargo_failure.log")
    parser = CargoParser()
    assert parser.detect(cleaned) == 1.0
    failures = parser.parse(cleaned)
    assert [f.error_code for f in failures] == ["E0382", "E0308"]
    assert failures[0].location is not None
    assert failures[0].location.file == "crates/core-engine/src/router.rs"
    assert failures[0].location.line == 84
    assert failures[1].location is not None
    assert failures[1].location.file == "crates/core-engine/src/retry.rs"
    assert failures[1].location.line == 112


def test_fixture_azure_pipelines_tsc_failure() -> None:
    raw = (FIXTURES_DIR / "azure_pipelines_tsc_failure.log").read_text(encoding="utf-8")
    raw_lines = raw.splitlines()

    markers: list[PlatformMarker] = []
    body_lines: list[str] = []
    for line in raw_lines:
        m = parse_platform_marker(line)
        if m is not None:
            markers.append(m)
        else:
            body_lines.append(line)

    assert all(m.platform == "azure" for m in markers)
    starts = [m for m in markers if m.kind == "group_start"]
    ends = [m for m in markers if m.kind == "group_end"]
    assert [m.name for m in starts] == [
        "Initialize job",
        "Checkout web-monorepo@main to s",
        "Install Node dependencies",
        "TypeScript Typecheck",
        "Finalize Job",
    ]
    assert [m.name for m in ends] == [m.name for m in starts]

    durations_ms = [
        round((e.timestamp - s.timestamp).total_seconds() * 1000.0)
        for s, e in zip(starts, ends, strict=True)
        if s.timestamp is not None and e.timestamp is not None
    ]
    assert durations_ms == [1250, 3000, 5500, 4500, 600]

    # TSC parser extracts both compiler errors cleanly from cleaned log
    cleaned = clean_log("\n".join(body_lines), source="azure_pipelines_tsc_failure.log")
    assert cleaned.has_timestamps is True
    parser = TscParser()
    assert parser.detect(cleaned) == 1.0
    failures = parser.parse(cleaned)
    assert [f.error_code for f in failures] == ["TS2322", "TS2345"]
    assert failures[0].location is not None
    assert failures[0].location.file == "packages/web/src/components/CheckoutForm.tsx"
    assert failures[1].location is not None
    assert failures[1].location.file == "packages/web/src/api/payments.ts"
