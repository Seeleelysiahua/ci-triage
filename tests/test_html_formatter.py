"""Unit tests for the self-contained HTML5 formatter (`html_fmt.py`)."""

from __future__ import annotations

from html.parser import HTMLParser
import re

from ci_triage.formatters.html_fmt import format_analysis_html, format_diff_html
from ci_triage.models import (
    AnalysisReport,
    AnalysisSummary,
    DiffEntry,
    DiffReport,
    DiffSummary,
    FailureItem,
    Location,
    ThresholdSpec,
    UnmatchedTiming,
)

XSS_SCRIPT = "<script>alert(1)</script>"
XSS_ATTR = '"><img onerror=alert(1)>'


class _DomAuditParser(HTMLParser):
    """Collect parsed tags, attributes, and script bodies for XSS auditing."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attr_names: list[str] = []
        self.scripts: list[str] = []
        self._in_script = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        for name, _ in attrs:
            self.attr_names.append(name.lower())
        if tag == "script":
            self._in_script = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            self.scripts.append("".join(self._buf))
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._buf.append(data)


def _audit_dom(doc: str) -> _DomAuditParser:
    parser = _DomAuditParser()
    parser.feed(doc)
    parser.close()
    return parser


def _sample_failed_report() -> AnalysisReport:
    return AnalysisReport(
        source="ci-run-42.log",
        status="failed",
        frameworks=["pytest", "tsc"],
        summary=AnalysisSummary(
            raw_lines=4200,
            cleaned_lines=610,
            noise_lines_removed=3590,
            total_failures=3,
            unique_failures=2,
            parse_time_ms=18.4,
        ),
        failures=[
            FailureItem(
                framework="pytest",
                target="tests/test_auth.py::test_refresh",
                message="AssertionError: expected 200 got 401",
                location=Location(file="tests/test_auth.py", line=42, column=5, function="test_refresh"),
                error_type="AssertionError",
                step="Run unit tests",
                command="pytest -q",
                context=["def test_refresh():", ">   assert resp.status_code == 200", "E   assert 401 == 200"],
                occurrences=2,
                related_targets=["tests/test_auth.py::test_logout"],
            ),
            FailureItem(
                framework="tsc",
                target="src/api/client.ts",
                message="Type 'string' is not assignable to type 'number'.",
                location=Location(file="src/api/client.ts", line=19, column=12),
                error_type="TypeError",
                error_code="TS2322",
                step="Typecheck",
                command="tsc --noEmit",
                context=["const port: number = process.env.PORT;"],
            ),
        ],
    )


def test_format_analysis_html_failed_structure_and_controls() -> None:
    doc = format_analysis_html(_sample_failed_report())
    assert doc.startswith("<!DOCTYPE html>\n")
    assert '<html lang="en">' in doc
    assert "prefers-color-scheme:dark" in doc
    assert "http://" not in doc and "https://" not in doc
    assert 'id="q"' in doc and 'id="cat"' in doc
    assert 'id="exp"' in doc and 'id="col"' in doc
    assert "FAILED" in doc
    assert "ci-run-42.log" in doc
    assert "4,200" in doc and "610" in doc
    assert "tests/test_auth.py:42:5" in doc
    assert "test_refresh" in doc
    assert "&times;2" in doc
    assert "TS2322" in doc
    assert "<details><summary>Folded context (3 lines)</summary>" in doc
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert dom.tags.count("details") == 2
    assert "test_refresh" not in dom.scripts[0]


def test_format_analysis_html_passed_empty_state() -> None:
    report = AnalysisReport(
        source="green.log",
        status="passed",
        frameworks=[],
        summary=AnalysisSummary(100, 80, 20, 0, 0, 2.5),
        failures=[],
    )
    doc = format_analysis_html(report)
    assert doc.startswith("<!DOCTYPE html>\n")
    assert "PASSED" in doc
    assert "No build or test failures detected." in doc
    assert 'data-row="1"' not in doc


def test_format_analysis_html_escapes_xss_in_every_field() -> None:
    report = AnalysisReport(
        source=f"src/{XSS_SCRIPT}/{XSS_ATTR}.log",
        status=f"failed-{XSS_ATTR}",
        frameworks=[XSS_SCRIPT, XSS_ATTR],
        summary=AnalysisSummary(10, 8, 2, 1, 1, 1.2),
        failures=[
            FailureItem(
                framework=XSS_ATTR,
                target=f"target-{XSS_SCRIPT}-{XSS_ATTR}",
                message=f"msg-{XSS_SCRIPT}-{XSS_ATTR}",
                location=Location(file=f"a/{XSS_ATTR}.py", line=7, function=XSS_SCRIPT),
                error_type=XSS_SCRIPT,
                error_code=XSS_ATTR,
                step=f"step-{XSS_SCRIPT}",
                command=f"cmd {XSS_ATTR}",
                context=[XSS_SCRIPT, XSS_ATTR],
                occurrences=2,
                related_targets=[f"rel-{XSS_SCRIPT}", f"rel-{XSS_ATTR}"],
            )
        ],
    )
    doc = format_analysis_html(report)
    assert XSS_SCRIPT not in doc
    assert XSS_ATTR not in doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert "&quot;&gt;&lt;img onerror=alert(1)&gt;" in doc
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "img" not in dom.tags
    assert "onerror" not in dom.attr_names
    assert "alert(1)" not in dom.scripts[0]


def test_format_diff_html_regressions_improvements_added_removed() -> None:
    report = DiffReport(
        baseline="base.log",
        current="curr.log",
        threshold=ThresholdSpec(min_pct=20.0, min_delta_ms=500.0),
        summary=DiffSummary(
            matched_count=4,
            regressed_count=2,
            improved_count=1,
            added_count=1,
            removed_count=1,
            baseline_total_ms=10_000.0,
            current_total_ms=75_000.0,
            total_delta_ms=65_000.0,
            total_pct_change=650.0,
        ),
        regressions=[
            DiffEntry("Build image", "step", 5000.0, 68_000.0, 63_000.0, 1260.0),
            DiffEntry("test_cold_start", "test", 0.0, 2000.0, 2000.0, None),
        ],
        improvements=[
            DiffEntry("Install deps", "step", 4000.0, 2500.0, -1500.0, -37.5),
        ],
        added=[UnmatchedTiming("test_new_feature", "test", 420.0)],
        removed=[UnmatchedTiming("test_legacy", "test", 850.0)],
    )
    doc = format_diff_html(report)
    assert doc.startswith("<!DOCTYPE html>\n")
    assert "prefers-color-scheme:dark" in doc
    assert "2 REGRESSION(S)" in doc
    assert "+20% or +500ms" in doc
    assert "1m08.0s" in doc
    assert "n/a" in doc
    assert "fill-reg" in doc and "fill-imp" in doc
    assert re.search(r'class="fill fill-reg" style="width:\d+\.\d%"', doc)
    assert re.search(r'class="fill fill-imp" style="width:\d+\.\d%"', doc)
    assert "Regressions (2)" in doc
    assert "Improvements (1)" in doc
    assert "Added Steps / Tests (1)" in doc
    assert "Removed Steps / Tests (1)" in doc
    assert "test_new_feature" in doc and "test_legacy" in doc
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "Build image" not in dom.scripts[0]


def test_format_diff_html_no_regressions_empty_state() -> None:
    report = DiffReport(
        baseline="a.log",
        current="b.log",
        threshold=ThresholdSpec(),
        summary=DiffSummary(2, 0, 0, 0, 0, 1000.0, 1000.0, 0.0, 0.0),
        regressions=[],
        improvements=[],
        added=[],
        removed=[],
    )
    doc = format_diff_html(report)
    assert "NO REGRESSIONS" in doc
    assert "any slowdown" in doc
    assert "No duration regressions matching the active threshold." in doc


def test_format_diff_html_escapes_xss_in_every_field() -> None:
    report = DiffReport(
        baseline=f"base-{XSS_SCRIPT}",
        current=f"curr-{XSS_ATTR}",
        threshold=ThresholdSpec(min_pct=10.0),
        summary=DiffSummary(2, 1, 1, 1, 1, 1000.0, 1500.0, 500.0, 50.0),
        regressions=[DiffEntry(f"reg-{XSS_SCRIPT}-{XSS_ATTR}", XSS_ATTR, 500.0, 1200.0, 700.0, 140.0)],
        improvements=[DiffEntry(f"imp-{XSS_SCRIPT}-{XSS_ATTR}", XSS_SCRIPT, 500.0, 300.0, -200.0, -40.0)],
        added=[UnmatchedTiming(f"add-{XSS_SCRIPT}", XSS_ATTR, 120.0)],
        removed=[UnmatchedTiming(f"rem-{XSS_ATTR}", XSS_SCRIPT, 90.0)],
    )
    doc = format_diff_html(report)
    assert XSS_SCRIPT not in doc
    assert XSS_ATTR not in doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert "&quot;&gt;&lt;img onerror=alert(1)&gt;" in doc
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "img" not in dom.tags
    assert "onerror" not in dom.attr_names
    assert "alert(1)" not in dom.scripts[0]
