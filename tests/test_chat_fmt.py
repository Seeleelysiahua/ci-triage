"""Tests for Slack Block Kit / Discord Embed payload formatters."""

from __future__ import annotations

import json

from ci_triage.batch import BatchCluster, BatchLogResult, BatchReport, BatchSummary
from ci_triage.formatters.chat_fmt import (
    _escape_slack_mrkdwn,
    _truncate,
    format_analysis_discord,
    format_analysis_slack,
    format_batch_slack,
    format_diff_slack,
)
from ci_triage.models import (
    AnalysisReport,
    AnalysisSummary,
    DiffEntry,
    DiffReport,
    DiffSummary,
    FailureItem,
    Location,
    ThresholdSpec,
)


def _item(i: int = 1, message: str = "boom", **kw) -> FailureItem:
    return FailureItem(
        framework="pytest",
        target=f"tests/test_{i}.py::test_x",
        message=message,
        location=Location(f"tests/test_{i}.py", 10),
        error_type="AssertionError",
        **kw,
    )


def _report(failures: list[FailureItem]) -> AnalysisReport:
    n = len(failures)
    return AnalysisReport(
        source="ci.log",
        status="failed" if n else "passed",
        frameworks=["pytest"],
        summary=AnalysisSummary(100, 90, 10, n, n, 1.0),
        failures=failures,
    )


def _all_text(blocks: list[dict]) -> list[str]:
    out = []
    for b in blocks:
        if "text" in b:
            out.append(b["text"]["text"])
        for el in b.get("elements", []):
            out.append(el["text"])
    return out


def test_escape_and_truncate():
    assert _escape_slack_mrkdwn("a<b>&c") == "a&lt;b&gt;&amp;c"
    assert _escape_slack_mrkdwn("&lt;") == "&amp;lt;"
    assert _truncate("abc", 5) == "abc"
    assert _truncate("abcdef", 5) == "ab..."
    assert _truncate("abcdef", 2) == ".."
    assert _truncate("abc", 0) == ""
    assert len(_truncate("x" * 10_000, 100)) == 100


def test_slack_failed_structure_and_determinism():
    r = _report([_item(1), _item(2)])
    raw = format_analysis_slack(r)
    assert raw == format_analysis_slack(r)
    data = json.loads(raw)
    assert "FAILED" in data["text"]
    blocks = data["blocks"]
    assert blocks[0]["type"] == "header"
    assert blocks[0]["text"]["type"] == "plain_text"
    assert blocks[1]["type"] == "context"
    sections = [b for b in blocks if b["type"] == "section"]
    assert len(sections) == 2
    assert "tests/test_1.py::test_x" in sections[0]["text"]["text"]
    assert sections[0]["text"]["type"] == "mrkdwn"


def test_slack_passing_report():
    data = json.loads(format_analysis_slack(_report([])))
    assert "PASSED" in data["text"]
    texts = _all_text(data["blocks"])
    assert any("All checks passed" in t for t in texts)
    assert [b["type"] for b in data["blocks"]] == ["header", "context", "section"]


def test_slack_escapes_mrkdwn():
    r = _report([_item(1, message="<script>alert(1)</script> & <!channel>")])
    raw = format_analysis_slack(r)
    text = json.loads(raw)["blocks"][2]["text"]["text"]
    assert "<script>" not in text and "<!channel>" not in text
    assert "&lt;script&gt;" in text and "&amp;" in text


def test_slack_max_items_and_overflow_note():
    r = _report([_item(i) for i in range(1, 21)])
    blocks = json.loads(format_analysis_slack(r, max_items=3))["blocks"]
    assert len([b for b in blocks if b["type"] == "section"]) == 3
    assert "17 more" in _all_text(blocks)[-1]
    blocks = json.loads(format_analysis_slack(r, max_items=0))["blocks"]
    assert [b["type"] for b in blocks][2:] == ["context"]


def test_slack_block_and_text_limits_on_giant_message():
    r = _report([_item(i, message="<&>" * 4000) for i in range(1, 80)])
    data = json.loads(format_analysis_slack(r, max_items=1000))
    assert len(data["blocks"]) <= 50
    for t in _all_text(data["blocks"]):
        assert len(t) <= 3000
    sec = [b for b in data["blocks"] if b["type"] == "section"][0]
    assert sec["text"]["text"].endswith("...")


def test_slack_header_limit():
    r = _report([])
    r.source = "s" * 500
    data = json.loads(format_analysis_slack(r))
    assert len(data["blocks"][0]["text"]["text"]) <= 150


def test_discord_failed_structure():
    r = _report([_item(1), _item(2)])
    raw = format_analysis_discord(r)
    assert raw == format_analysis_discord(r)
    data = json.loads(raw)
    assert list(data) == ["embeds"]
    e = data["embeds"][0]
    assert e["color"] == 15158332
    assert "FAILED" in e["title"]
    assert "ci.log" in e["description"]
    assert len(e["fields"]) == 2
    assert e["fields"][0]["name"] == "1. [pytest]"
    assert "AssertionError" in e["fields"][0]["value"]
    assert e["footer"]["text"]


def test_discord_passing_report():
    e = json.loads(format_analysis_discord(_report([])))["embeds"][0]
    assert e["color"] == 3066993
    assert "PASSED" in e["title"]
    assert e["fields"] == []
    assert "All checks passed" in e["description"]


def test_discord_limits():
    # 1. Per-embed 25-field cap with normal-sized entries
    r_short = _report([_item(i, message="boom") for i in range(1, 60)])
    e_short = json.loads(format_analysis_discord(r_short, max_items=100))["embeds"][0]
    assert len(e_short["fields"]) == 25
    assert "34 more" in e_short["footer"]["text"]

    # 2. Hard 6,000-char total embed cap & per-field truncation on giant inputs
    r = _report([_item(i, message="x" * 10_000) for i in range(1, 60)])
    r.source = "d" * 10_000
    e = json.loads(format_analysis_discord(r, max_items=100))["embeds"][0]
    assert len(e["description"]) <= 4096
    assert 1 <= len(e["fields"]) <= 25
    assert all(len(f["value"]) <= 1024 and len(f["name"]) <= 256 for f in e["fields"])
    assert e["fields"][0]["value"].endswith("...")
    total = (
        len(e["title"]) + len(e["description"]) + len(e["footer"]["text"])
        + sum(len(f["name"]) + len(f["value"]) for f in e["fields"])
    )
    assert total <= 6000
    assert "more" in e["footer"]["text"]
    assert len(json.loads(format_analysis_discord(r, max_items=2))["embeds"][0]["fields"]) <= 2


def _diff(regs: list[DiffEntry]) -> DiffReport:
    return DiffReport(
        baseline="base.log",
        current="cur<1>.log",
        threshold=ThresholdSpec(),
        summary=DiffSummary(5, len(regs), 1, 0, 0, 10_000.0, 15_000.0, 5_000.0, 50.0),
        regressions=regs,
        added=[],
        removed=[],
    )


def test_diff_slack_with_regressions():
    regs = [DiffEntry(f"step{i}", "step", 1000.0, 3000.0 + i, 2000.0 + i, 200.0) for i in range(5)]
    data = json.loads(format_diff_slack(_diff(regs), max_items=2))
    assert "REGRESSIONS" in data["text"]
    texts = _all_text(data["blocks"])
    assert any("10.00s -> 15.00s" in t and "+50.0%" in t for t in texts)
    assert any("cur&lt;1&gt;.log" in t for t in texts)
    assert len([b for b in data["blocks"] if b["type"] == "section"]) == 3  # total + 2
    assert "3 more" in texts[-1]


def test_diff_slack_no_regressions():
    data = json.loads(format_diff_slack(_diff([])))
    assert "NO REGRESSIONS" in data["text"]
    assert [b["type"] for b in data["blocks"]] == ["header", "context", "section"]


def _batch(n_clusters: int, failed: int = 2) -> BatchReport:
    clusters = [
        BatchCluster(f"fp{i:04d}", _item(i, message="<bad>" + "y" * 10_000), ["a.log", "b.log"])
        for i in range(n_clusters)
    ]
    logs = [BatchLogResult("a.log", "failed", ["pytest"], 1, 1, 1.0)]
    summary = BatchSummary(4, failed, 4 - failed, n_clusters * 2, n_clusters, 2.0)
    return BatchReport(summary=summary, logs=logs, clusters=clusters)


def test_batch_slack_clusters():
    data = json.loads(format_batch_slack(_batch(12), max_items=3))
    assert "FAILED" in data["text"] and "2/4" in data["text"]
    texts = _all_text(data["blocks"])
    assert any("*Failed:* 2" in t for t in texts)
    sections = [b["text"]["text"] for b in data["blocks"] if b["type"] == "section"][1:]
    assert len(sections) == 3
    for t in sections:
        assert len(t) <= 3000
        assert "fp0000" in sections[0] and "affects 2/4 log(s)" in t
        assert "<bad>" not in t
    assert "9 more" in texts[-1]


def test_batch_slack_passing():
    data = json.loads(format_batch_slack(_batch(0, failed=0)))
    assert "PASSED" in data["text"]
    assert any("All logs passed" in t for t in _all_text(data["blocks"]))
