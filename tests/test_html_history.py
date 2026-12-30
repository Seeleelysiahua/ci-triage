"""Tests for the standalone HTML history report."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from ci_triage.formatters.html_history import format_history_html

EVIL = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "&<>\"'"]


def _run(i: int, status: str = "failed", **kw: object) -> dict:
    return {"id": i, "recorded_at": f"2026-01-0{i}T00:00:00+00:00", "source": f"ci{i}.log",
            "branch": "main", "commit_sha": f"abc{i}", "status": status,
            "total_failures": 3, "unique_failures": 2, "frameworks": ["pytest"],
            "parse_time_ms": 1.0, **kw}


def _fail(**kw: object) -> dict:
    return {"fingerprint": "deadbeef", "framework": "pytest", "target": "tests/t.py::t",
            "location": None, "message": "boom", "seen_runs": 4, "total_occurrences": 6, **kw}


def _report(runs: list, recurring: list) -> dict:
    total = len(runs)
    passed = sum(r["status"] == "passed" for r in runs)
    return {"schema_version": "1.0", "command": "history", "db_path": "h.db",
            "summary": {"total_runs": total, "passed_runs": passed, "failed_runs": total - passed,
                        "pass_rate": round(passed / total, 4) if total else 0.0},
            "runs": runs, "top_recurring_failures": recurring}


class _Check(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.tags: list[str] = []
        self.srcs: list[str] = []
        self.attrs: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += [k for k, _ in attrs]
        self.srcs += [v or "" for k, v in attrs if k in ("src", "href")]
        if tag not in ("meta", "input", "br", "img", "link"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag


def test_empty_report_is_valid_html5() -> None:
    out = format_history_html(_report([], []))
    assert out.startswith("<!DOCTYPE html>")
    p = _Check()
    p.feed(out)
    assert not p.stack
    assert "No runs recorded" in out and "No recurring failures" in out
    assert "0.0%" in out


def test_populated_report() -> None:
    runs = [_run(3, "failed"), _run(2, "passed"), _run(1, "failed")]
    out = format_history_html(_report(runs, [_fail()]))
    p = _Check()
    p.feed(out)
    assert not p.stack
    for label in ("Total Runs", "Failed Runs", "Pass Rate", "Recurring Fingerprints"):
        assert label in out
    assert "33.3%" in out
    assert "<svg" in out and out.count("<rect") == 3
    assert out.count('class="pass"') == 1 and out.count('class="fail"') == 2
    assert "deadbeef" in out and 'id="search"' in out
    assert out.count("<tr data-run>") == 3 and "b-pass" in out and "abc3" in out
    assert "2 / 3" in out


def test_xss_torture_is_escaped() -> None:
    kw = {"branch": EVIL[0], "commit_sha": EVIL[1], "label": EVIL[2], "source": EVIL[0]}
    out = format_history_html(_report([_run(1, **kw)], [_fail(target=EVIL[1], message=EVIL[0],
                                                              framework=EVIL[2])]))
    assert "<script>alert(1)" not in out
    assert "<img" not in out
    assert out.count("<script>") == 1  # only the built-in filter script
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "&quot;&gt;&lt;img src=x onerror=alert(1)&gt;" in out
    assert "&amp;&lt;&gt;&quot;&#x27;" in out
    p = _Check()
    p.feed(out)
    assert "onerror" not in p.attrs and "img" not in p.tags


def test_xss_in_attributes_and_timeline() -> None:
    out = format_history_html(_report([_run(1, status=EVIL[1])], [_fail(fingerprint=EVIL[1])]))
    assert '"><img' not in out and "<img" not in out


def test_no_external_resources() -> None:
    out = format_history_html(_report([_run(1)], [_fail()]))
    p = _Check()
    p.feed(out)
    assert "link" not in p.tags
    assert not [s for s in p.srcs if s.startswith(("http://", "https://", "//"))]
    assert not re.search(r"<script[^>]+src=", out)
    assert "@import" not in out and "url(" not in out
