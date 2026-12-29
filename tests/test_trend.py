"""Unit and CLI tests for multi-run duration trend analysis (`ci-triage trend`)."""

from __future__ import annotations

import json
from pathlib import Path

from ci_triage.cli import EXIT_CLI_ERROR, EXIT_FAILURES_FOUND, EXIT_OK, main
from ci_triage.differ import parse_threshold
from ci_triage.trend import render_sparkline, trend_texts


def _make_junit(search_s: float, export_s: float, auth_s: float) -> bytes:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="3" time="{search_s + export_s + auth_s:.2f}">
    <testcase classname="tests.search" name="test_index" time="{search_s:.3f}" />
    <testcase classname="tests.export" name="test_csv" time="{export_s:.3f}" />
    <testcase classname="tests.auth" name="test_hash" time="{auth_s:.3f}" />
  </testsuite>
</testsuites>
"""
    return xml.encode("utf-8")


def test_render_sparkline_handles_growth_flat_and_missing() -> None:
    s = render_sparkline([100.0, 200.0, 400.0, 800.0])
    assert len(s) == 4
    assert s[0] == "▁" and s[-1] == "█"
    assert render_sparkline([100.0, None, 300.0]) == "▁·█"
    assert render_sparkline([50.0, 50.0, 50.0]) == "▄▄▄"


def test_trend_detects_monotonic_creeping_slowdown() -> None:
    runs = [
        ("run1.xml", _make_junit(0.40, 1.00, 2.00)),
        ("run2.xml", _make_junit(0.75, 1.15, 1.90)),
        ("run3.xml", _make_junit(1.30, 0.95, 1.85)),
        ("run4.xml", _make_junit(2.40, 1.05, 1.70)),
    ]
    report = trend_texts(runs, threshold=parse_threshold("20%"))

    assert report.total_tracked == 3
    assert report.regressed_count == 1
    top = report.entries[0]
    assert top.name == "tests.search::test_index"
    assert top.monotonic_slowdown is True
    assert top.delta_ms == 2000.0
    assert top.sparkline == "▁▂▄█"


def test_cli_trend_all_formats_and_exit_codes(tmp_path: Path, capsys) -> None:
    files = []
    for idx, (s, e, a) in enumerate(
        [(0.40, 1.00, 2.00), (0.90, 1.05, 1.90), (1.80, 1.00, 1.80)],
        start=1,
    ):
        p = tmp_path / f"run{idx}.xml"
        p.write_bytes(_make_junit(s, e, a))
        files.append(str(p))

    code_text = main(["trend", *files, "--threshold", "20%", "--no-color"])
    out_text = capsys.readouterr().out
    assert code_text == EXIT_OK
    assert "SLOWDOWN TREND" in out_text
    assert "tests.search::test_index" in out_text
    assert "[↑]" in out_text

    code_json = main(["trend", *files, "--threshold", "20%", "--format", "json", "--fail-on-regression"])
    out_json = capsys.readouterr().out
    assert code_json == EXIT_FAILURES_FOUND
    payload = json.loads(out_json)
    assert payload["command"] == "trend"
    assert payload["summary"]["runs"] == 3
    assert payload["trends"][0]["monotonic_slowdown"] is True

    code_md = main(["trend", *files, "--threshold", "20%", "--format", "markdown"])
    out_md = capsys.readouterr().out
    assert code_md == EXIT_OK
    assert "### CI Duration Trend (3 Runs)" in out_md

    # Fewer than 2 files must exit with code 2
    code_err = main(["trend", files[0]])
    capsys.readouterr()
    assert code_err == EXIT_CLI_ERROR
