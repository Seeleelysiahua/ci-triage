"""Unit and DOM-level XSS tests for v0.5.0 HTML5 report formatters (`html_reports_v4.py`)."""

from __future__ import annotations

from html.parser import HTMLParser
import re

from ci_triage.failure_diff import (
    FailureDiffReport,
    FailureDiffSummary,
    FingerprintedFailure,
    diff_failure_logs,
)
from ci_triage.flaky import FlakyEntry, FlakyReport, detect_flaky_texts
from ci_triage.formatters.html_reports_v4 import (
    format_failure_diff_html,
    format_flaky_html,
)
from ci_triage.models import FailureItem, Location

XSS_SCRIPT = "<script>alert(1)</script>"
XSS_ATTR = '"><img onerror=alert(1)>'


class _DomAuditParser(HTMLParser):
    """Collect parsed tags, attributes, classes, and script bodies for DOM/XSS auditing."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attr_names: list[str] = []
        self.attrs_by_tag: list[tuple[str, dict[str, str | None]]] = []
        self.scripts: list[str] = []
        self._in_script = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        attr_map = {name.lower(): val for name, val in attrs}
        self.attrs_by_tag.append((tag, attr_map))
        for name in attr_map:
            self.attr_names.append(name)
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


def _sample_failure_diff_report() -> FailureDiffReport:
    return FailureDiffReport(
        baseline="main-run-101.log",
        current="pr-run-102.log",
        summary=FailureDiffSummary(
            baseline_count=2,
            current_count=2,
            new_count=1,
            existing_count=1,
            fixed_count=1,
        ),
        new_failures=[
            FingerprintedFailure(
                fingerprint="a1b2c3d4e5f60708",
                item=FailureItem(
                    framework="pytest",
                    target="tests/test_billing.py::test_charge",
                    message="AssertionError: expected 201 got 500",
                    location=Location(
                        file="tests/test_billing.py",
                        line=88,
                        column=9,
                        function="test_charge",
                    ),
                    error_type="AssertionError",
                    step="Run unit tests",
                    command="pytest -q",
                    context=[
                        "def test_charge():",
                        ">   assert resp.status_code == 201",
                        "E   assert 500 == 201",
                    ],
                    occurrences=3,
                    related_targets=[
                        "tests/test_billing.py::test_refund",
                        "tests/test_billing.py::test_void",
                        "tests/test_billing.py::test_capture",
                        "tests/test_billing.py::test_invoice",
                        "tests/test_billing.py::test_receipt",
                        "tests/test_billing.py::test_credit",
                    ],
                ),
            )
        ],
        existing_failures=[
            FingerprintedFailure(
                fingerprint="1122334455667788",
                item=FailureItem(
                    framework="tsc",
                    target="src/api/client.ts",
                    message="Type 'string' is not assignable to type 'number'.",
                    location=Location(file="src/api/client.ts", line=19, column=12),
                    error_code="TS2322",
                    step="Typecheck",
                    context=["const port: number = process.env.PORT;"],
                ),
            )
        ],
        fixed_failures=[
            FingerprintedFailure(
                fingerprint="deadbeefcafebabe",
                item=FailureItem(
                    framework="cargo",
                    target="engine::cache::test_evict",
                    message="assertion failed: cache.len() == 0",
                    error_type="Panic",
                ),
            )
        ],
    )


def test_failure_diff_html_structure_kpis_filters_chips_and_details() -> None:
    doc = format_failure_diff_html(_sample_failure_diff_report())
    assert doc.startswith("<!DOCTYPE html>\n")
    assert '<html lang="en">' in doc
    assert "prefers-color-scheme:dark" in doc
    assert "http://" not in doc and "https://" not in doc

    # Header & KPIs
    assert "1 NEW FAILURE(S)" in doc
    assert "main-run-101.log" in doc and "pr-run-102.log" in doc
    assert '<div class="k">New</div>' in doc
    assert '<div class="k">Pre-existing</div>' in doc
    assert '<div class="k">Fixed</div>' in doc

    # Interactive filter buttons, live search, expand/collapse controls
    assert 'data-filter=""' in doc and "All (3)" in doc
    assert 'data-filter="new"' in doc and "New (1)" in doc
    assert 'data-filter="existing"' in doc and "Pre-existing (1)" in doc
    assert 'data-filter="fixed"' in doc and "Fixed (1)" in doc
    assert 'id="q"' in doc and 'id="exp"' in doc and 'id="col"' in doc and 'id="cnt"' in doc

    # Fingerprint chips, metadata, related_targets truncation, occurrences, folded context
    assert '<span class="fp" title="Fingerprint">a1b2c3d4e5f60708</span>' in doc
    assert '<span class="fp" title="Fingerprint">1122334455667788</span>' in doc
    assert '<span class="fp" title="Fingerprint">deadbeefcafebabe</span>' in doc
    assert "tests/test_billing.py:88:9" in doc
    assert "test_charge" in doc
    assert "&times;3" in doc
    assert "(+1 more)" in doc
    assert "TS2322" in doc
    assert "<details><summary>Folded context (3 lines)</summary>" in doc
    assert "<details><summary>Folded context (1 lines)</summary>" in doc

    # DOM audit: 1 static script, 2 details (fixed entry has empty context), no data interpolated in JS
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert dom.tags.count("details") == 2
    assert "a1b2c3d4e5f60708" not in dom.scripts[0]
    assert "test_charge" not in dom.scripts[0]
    assert "dataset" in dom.scripts[0] and "textContent" in dom.scripts[0]


def test_failure_diff_html_empty_preexisting_and_all_fixed_states() -> None:
    # Clean / empty state
    empty = FailureDiffReport(
        baseline="b.log",
        current="c.log",
        summary=FailureDiffSummary(0, 0, 0, 0, 0),
        new_failures=[],
        existing_failures=[],
        fixed_failures=[],
    )
    empty_doc = format_failure_diff_html(empty)
    assert empty_doc.startswith("<!DOCTYPE html>\n")
    assert "NO FAILURES" in empty_doc
    assert "No failures detected in baseline or current run." in empty_doc
    assert 'data-row="1"' not in empty_doc

    # Pre-existing only
    pre_only = FailureDiffReport(
        baseline="b.log",
        current="c.log",
        summary=FailureDiffSummary(1, 1, 0, 1, 0),
        new_failures=[],
        existing_failures=[
            FingerprintedFailure("0123456789abcdef", FailureItem("pytest", "t::x", "boom"))
        ],
        fixed_failures=[],
    )
    assert "PRE-EXISTING ONLY" in format_failure_diff_html(pre_only)

    # All fixed
    all_fixed = FailureDiffReport(
        baseline="b.log",
        current="c.log",
        summary=FailureDiffSummary(1, 0, 0, 0, 1),
        new_failures=[],
        existing_failures=[],
        fixed_failures=[
            FingerprintedFailure("fedcba9876543210", FailureItem("pytest", "t::y", "fixed"))
        ],
    )
    assert "ALL FIXED" in format_failure_diff_html(all_fixed)


def test_failure_diff_html_escapes_xss_in_every_field() -> None:
    evil_item = FailureItem(
        framework=XSS_ATTR,
        target=f"target-{XSS_SCRIPT}-{XSS_ATTR}",
        message=f"msg-{XSS_SCRIPT}-{XSS_ATTR}",
        location=Location(file=f"dir/{XSS_ATTR}.py", line=12, column=3, function=XSS_SCRIPT),
        error_type=XSS_SCRIPT,
        error_code=XSS_ATTR,
        step=f"step-{XSS_SCRIPT}",
        command=f"cmd {XSS_ATTR}",
        context=[XSS_SCRIPT, XSS_ATTR],
        occurrences=2,
        related_targets=[f"rel-{XSS_SCRIPT}", f"rel-{XSS_ATTR}"],
    )
    evil_item_type_only = FailureItem(
        framework=XSS_SCRIPT,
        target=f"t2-{XSS_ATTR}",
        message=f"m2-{XSS_SCRIPT}",
        error_type=XSS_SCRIPT,
    )
    report = FailureDiffReport(
        baseline=f"base/{XSS_SCRIPT}/{XSS_ATTR}.log",
        current=f"curr/{XSS_ATTR}/{XSS_SCRIPT}.log",
        summary=FailureDiffSummary(2, 2, 1, 1, 1),
        new_failures=[FingerprintedFailure(f"fp-{XSS_SCRIPT}-{XSS_ATTR}", evil_item)],
        existing_failures=[FingerprintedFailure(f"fp2-{XSS_ATTR}", evil_item_type_only)],
        fixed_failures=[FingerprintedFailure(f"fp3-{XSS_SCRIPT}", evil_item_type_only)],
    )
    doc = format_failure_diff_html(report)
    assert XSS_SCRIPT not in doc
    assert XSS_ATTR not in doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert "&quot;&gt;&lt;img onerror=alert(1)&gt;" in doc

    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "img" not in dom.tags
    assert "onerror" not in dom.attr_names
    assert "alert(1)" not in dom.scripts[0]


def test_failure_diff_html_end_to_end_from_logs() -> None:
    base_log = "FAILED tests/test_a.py::test_old - AssertionError: old\n"
    curr_log = (
        "FAILED tests/test_a.py::test_old - AssertionError: old\n"
        "FAILED tests/test_b.py::test_new - ValueError: bad input\n"
    )
    report = diff_failure_logs(base_log, curr_log, baseline_source="base.log", current_source="curr.log")
    doc = format_failure_diff_html(report)
    assert "1 NEW FAILURE(S)" in doc
    assert "tests/test_b.py::test_new" in doc
    assert "tests/test_a.py::test_old" in doc
    assert report.new_failures[0].fingerprint in doc


def _sample_flaky_report() -> FlakyReport:
    return FlakyReport(
        sources=["run1.log", "run2.log", "run3.log", "run4.log"],
        total_tests=12,
        flaky_count=1,
        always_failing_count=1,
        entries=[
            FlakyEntry(
                name="tests/test_net.py::test_retry",
                runs=4,
                pass_count=2,
                fail_count=1,
                skip_count=1,
                flips=2,
                flip_rate=1.0,
                pass_rate=2 / 3,
                history="✓✗s✓·",
                is_flaky=True,
            ),
            FlakyEntry(
                name="tests/test_db.py::test_migration",
                runs=4,
                pass_count=0,
                fail_count=4,
                skip_count=0,
                flips=0,
                flip_rate=0.0,
                pass_rate=0.0,
                history="✗✗✗✗",
                is_flaky=False,
            ),
        ],
    )


def test_flaky_html_structure_kpis_bars_and_history_chips() -> None:
    doc = format_flaky_html(_sample_flaky_report())
    assert doc.startswith("<!DOCTYPE html>\n")
    assert '<html lang="en">' in doc
    assert "prefers-color-scheme:dark" in doc
    assert "http://" not in doc and "https://" not in doc

    # Header & KPIs
    assert "1 FLAKY TEST(S)" in doc
    assert '<div class="k">Total</div>' in doc
    assert '<div class="k">Flaky</div>' in doc
    assert '<div class="k">Always Failing</div>' in doc
    assert "run1.log" in doc and "run4.log" in doc

    # Interactive live search & filter buttons
    assert 'id="q"' in doc and 'id="cnt"' in doc
    assert 'data-filter=""' in doc and "All (2)" in doc
    assert 'data-filter="flaky"' in doc and "Flaky (1)" in doc
    assert 'data-filter="always-failing"' in doc and "Always Failing (1)" in doc

    # Visual pass-rate & flip-rate bars
    assert re.search(r'class="fill fill-flip" style="width:100\.0%"', doc)
    assert re.search(r'class="fill fill-pass" style="width:66\.7%"', doc)
    assert re.search(r'class="fill fill-flip" style="width:0\.0%"', doc)
    assert re.search(r'class="fill fill-pass" style="width:0\.0%"', doc)

    # Color-coded history chips (✓ green, ✗ red, s muted, · dim)
    assert '<span class="chip ch-p" title="Passed">✓</span>' in doc
    assert '<span class="chip ch-f" title="Failed">✗</span>' in doc
    assert '<span class="chip ch-s" title="Skipped">s</span>' in doc
    assert '<span class="chip ch-m" title="Not run">·</span>' in doc

    # DOM audit: 1 static script, zero dynamic data interpolated in JS
    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "test_retry" not in dom.scripts[0]
    assert "dataset" in dom.scripts[0] and "textContent" in dom.scripts[0]


def test_flaky_html_clean_and_always_failing_states() -> None:
    clean = FlakyReport(
        sources=["r1.log", "r2.log"],
        total_tests=8,
        flaky_count=0,
        always_failing_count=0,
        entries=[],
    )
    clean_doc = format_flaky_html(clean)
    assert clean_doc.startswith("<!DOCTYPE html>\n")
    assert "NO FLAKY TESTS" in clean_doc
    assert "No flaky tests detected." in clean_doc
    assert 'data-row="1"' not in clean_doc

    always = FlakyReport(
        sources=["r1.log", "r2.log"],
        total_tests=3,
        flaky_count=0,
        always_failing_count=1,
        entries=[
            FlakyEntry("t::broken", 2, 0, 2, 0, 0, 0.0, 0.0, "✗✗", False),
        ],
    )
    always_doc = format_flaky_html(always)
    assert "ALWAYS FAILING" in always_doc
    assert 'data-cat="always-failing"' in always_doc


def test_flaky_html_escapes_xss_in_every_field() -> None:
    report = FlakyReport(
        sources=[f"src/{XSS_SCRIPT}.log", f"src/{XSS_ATTR}.log"],
        total_tests=2,
        flaky_count=1,
        always_failing_count=1,
        entries=[
            FlakyEntry(
                name=f"test-{XSS_SCRIPT}-{XSS_ATTR}",
                runs=2,
                pass_count=1,
                fail_count=1,
                skip_count=0,
                flips=1,
                flip_rate=1.0,
                pass_rate=0.5,
                history=f"✓✗{XSS_SCRIPT}{XSS_ATTR}",
                is_flaky=True,
            ),
            FlakyEntry(
                name=f"broken-{XSS_ATTR}",
                runs=2,
                pass_count=0,
                fail_count=2,
                skip_count=0,
                flips=0,
                flip_rate=0.0,
                pass_rate=0.0,
                history=f"✗{XSS_ATTR}",
                is_flaky=False,
            ),
        ],
    )
    doc = format_flaky_html(report)
    assert XSS_SCRIPT not in doc
    assert XSS_ATTR not in doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert "&quot;&gt;&lt;img onerror=alert(1)&gt;" in doc

    dom = _audit_dom(doc)
    assert dom.tags.count("script") == 1
    assert "img" not in dom.tags
    assert "onerror" not in dom.attr_names
    assert "alert(1)" not in dom.scripts[0]


def test_flaky_html_end_to_end_from_logs() -> None:
    run1 = "tests/test_api.py::test_flake PASSED\ntests/test_api.py::test_stable PASSED\n"
    run2 = "tests/test_api.py::test_flake FAILED\ntests/test_api.py::test_stable PASSED\n"
    run3 = "tests/test_api.py::test_flake PASSED\ntests/test_api.py::test_stable PASSED\n"
    report = detect_flaky_texts([("r1.log", run1), ("r2.log", run2), ("r3.log", run3)])
    doc = format_flaky_html(report)
    assert "1 FLAKY TEST(S)" in doc
    assert "tests/test_api.py::test_flake" in doc
    assert '<span class="chip ch-p" title="Passed">✓</span>' in doc
    assert '<span class="chip ch-f" title="Failed">✗</span>' in doc
