"""Tests for extended CI platform markers & timestamps (Jenkins, TeamCity)."""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from ci_triage.platform_ci import PlatformMarker
from ci_triage.platform_ci_ext import (
    clean_jenkins_timestamp,
    parse_extended_platform_marker,
    unescape_teamcity,
)


class TestUnescapeTeamCity:
    def test_all_escape_sequences(self) -> None:
        raw = "it|'s|nline2|r|[bracket|]pipe||end"
        assert unescape_teamcity(raw) == "it's\nline2\r[bracket]pipe|end"

    def test_single_pass_no_double_unescape(self) -> None:
        assert unescape_teamcity("||n||r||'||[||]") == "|n|r|'|[|]"
        assert unescape_teamcity("||n") == "|n"
        assert unescape_teamcity("|||'") == "|'"
        assert unescape_teamcity("unknown|x") == "unknown|x"
        assert unescape_teamcity("plain text") == "plain text"


class TestCleanJenkinsTimestamp:
    def test_bracketed_iso_utc(self) -> None:
        rest, ts = clean_jenkins_timestamp("[2026-04-12T10:15:32.123Z] + pytest -q")
        assert rest == "+ pytest -q"
        assert ts == datetime(2026, 4, 12, 10, 15, 32, 123000, tzinfo=timezone.utc)

    def test_bracketed_iso_offsets_and_variants(self) -> None:
        rest1, ts1 = clean_jenkins_timestamp("[2026-04-12T12:15:32.5+02:00] ok")
        assert rest1 == "ok"
        assert ts1 == datetime(2026, 4, 12, 10, 15, 32, 500000, tzinfo=timezone.utc)

        rest2, ts2 = clean_jenkins_timestamp("[2026-04-12 10:15:32+0000] ok")
        assert rest2 == "ok"
        assert ts2 == datetime(2026, 4, 12, 10, 15, 32, tzinfo=timezone.utc)

        rest3, ts3 = clean_jenkins_timestamp("[2026-04-12T10:15:32Z]")
        assert rest3 == ""
        assert ts3 == datetime(2026, 4, 12, 10, 15, 32, tzinfo=timezone.utc)

    def test_short_time_only_prefix(self) -> None:
        assert clean_jenkins_timestamp("10:15:32 Building project") == (
            "Building project",
            None,
        )
        assert clean_jenkins_timestamp("09:05:01.250 Running tests") == (
            "Running tests",
            None,
        )

    @pytest.mark.parametrize(
        "line",
        [
            "",
            "plain log line",
            "25:15:32 invalid hour",
            "10:65:32 invalid minute",
            "[2026-13-45T10:15:32Z] invalid date",
            "[Pipeline] { (Build)",
        ],
    )
    def test_non_matching_or_invalid_unchanged(self, line: str) -> None:
        assert clean_jenkins_timestamp(line) == (line, None)


class TestJenkinsPipelineMarkers:
    def test_stage_start_and_end(self) -> None:
        start = parse_extended_platform_marker("[Pipeline] { (Build & Test)")
        assert start == PlatformMarker(
            kind="group_start", platform="jenkins", name="Build & Test"
        )
        end = parse_extended_platform_marker("[Pipeline] }")
        assert end == PlatformMarker(kind="group_end", platform="jenkins", name="")

    def test_nested_parens_and_timestamps_and_ansi(self) -> None:
        m = parse_extended_platform_marker(
            "[2026-04-12T10:15:32.123Z] [Pipeline] { (Build (Linux x86_64))"
        )
        assert m is not None
        assert m.platform == "jenkins"
        assert m.kind == "group_start"
        assert m.name == "Build (Linux x86_64)"
        assert m.timestamp == datetime(2026, 4, 12, 10, 15, 32, 123000, tzinfo=timezone.utc)

        m2 = parse_extended_platform_marker("\x1b[32m10:15:32  [Pipeline] }\x1b[0m")
        assert m2 == PlatformMarker(kind="group_end", platform="jenkins", name="")

    @pytest.mark.parametrize(
        "line",
        [
            "[Pipeline] stage",
            "[Pipeline] // stage",
            "[Pipeline] {",
            "[Pipeline] { ()",
            "[Pipeline] sh",
            "Running on agent-1",
        ],
    )
    def test_non_matching_jenkins_lines(self, line: str) -> None:
        assert parse_extended_platform_marker(line) is None


class TestTeamCityMarkers:
    def test_block_opened_and_closed_with_timestamp(self) -> None:
        opened = parse_extended_platform_marker(
            "##teamcity[blockOpened name='Compile' flowId='1' "
            "timestamp='2026-04-12T10:15:32.123+0000']"
        )
        assert opened == PlatformMarker(
            kind="group_start",
            platform="teamcity",
            name="Compile",
            timestamp=datetime(2026, 4, 12, 10, 15, 32, 123000, tzinfo=timezone.utc),
        )
        closed = parse_extended_platform_marker(
            "##teamcity[blockClosed name='Compile' timestamp='2026-04-12T12:15:35.000+0200']"
        )
        assert closed == PlatformMarker(
            kind="group_end",
            platform="teamcity",
            name="Compile",
            timestamp=datetime(2026, 4, 12, 10, 15, 35, tzinfo=timezone.utc),
        )

    def test_test_suite_started_and_finished_with_escapes(self) -> None:
        started = parse_extended_platform_marker(
            "##teamcity[testSuiteStarted name='Suite |[1|] |'alpha|' ||']"
        )
        assert started == PlatformMarker(
            kind="group_start", platform="teamcity", name="Suite [1] 'alpha' |"
        )
        finished = parse_extended_platform_marker(
            "##teamcity[testSuiteFinished name='Suite |[1|] |'alpha|' ||']"
        )
        assert finished == PlatformMarker(
            kind="group_end", platform="teamcity", name="Suite [1] 'alpha' |"
        )

    @pytest.mark.parametrize(
        "line",
        [
            "",
            "plain log line",
            "##teamcity[message text='hello' status='NORMAL']",
            "##teamcity[blockOpened flowId='1']",
            "##teamcity[blockOpened name='']",
            "##teamcity[blockOpened name='unterminated]",
            "##teamcity[blockOpened name='unclosed'",
            "echo \"##teamcity[blockOpened name='Compile']\"",
        ],
    )
    def test_non_matching_or_malformed_returns_none(self, line: str) -> None:
        assert parse_extended_platform_marker(line) is None


class TestLinearTimeNoReDoS:
    def test_adversarial_10k_inputs_under_50ms(self) -> None:
        payloads = [
            "##teamcity[blockOpened name='" + "|'" * 5000 + "']",
            "##teamcity[blockOpened name='" + "|" * 10000,
            "##teamcity[blockOpened " + "a='b' " * 1700 + "]",
            "[Pipeline] { (" + "a" * 10000,
            "[" + "2" * 10000 + "] rest",
            "10:15:32 " + "x" * 10000,
        ]
        t0 = time.perf_counter()
        for p in payloads:
            parse_extended_platform_marker(p)
            clean_jenkins_timestamp(p)
            unescape_teamcity(p)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 50.0, f"Too slow: {elapsed_ms:.2f}ms"
