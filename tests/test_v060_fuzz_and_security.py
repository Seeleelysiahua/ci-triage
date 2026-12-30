"""v0.6.0 security, GHA injection, JUnit XML, HTML XSS, ReDoS, and 10k-line benchmarks."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.batch import BatchCluster, BatchLogResult, BatchReport, BatchSummary
from ci_triage.cleaner import clean_log
from ci_triage.failure_diff import FailureDiffReport, FailureDiffSummary, FingerprintedFailure
from ci_triage.flaky import FlakyEntry, FlakyReport
from ci_triage.formatters.gha_annotations import (
    format_analysis_gha, format_diff_gha, format_failure_diff_gha, format_flaky_gha,
)
from ci_triage.formatters.html_reports_v6 import format_batch_html, format_trend_html
from ci_triage.formatters.junit_fmt import format_analysis_junit, format_batch_junit
from ci_triage.models import (
    AnalysisReport, AnalysisSummary, DiffEntry, DiffReport, DiffSummary,
    FailureItem, Location, ThresholdSpec, TrendEntry, TrendReport,
)
from ci_triage.parsers import create_default_registry

_ALL_PARSERS = create_default_registry().all_parsers()
_VALID_GHA_PREFIXES = ("::error ", "::warning ", "::notice ")
_VALID_GHA_PROP_KEYS = frozenset({"file", "line", "col", "title"})
_GHA_INJECTION_PAYLOADS = [
    "boom\n::add-mask::secret",
    "boom\r\n::error::injected",
    "%0A::warning::spoof",
    ",title=fake,file=evil:",
    "x\r::stop-commands::end\n::notice::forged",
]
_UNIFORM_REDOS_LINES: list[tuple[str, str]] = [
    ("colons", "ERROR: " + ":" * 5_500 + " fail"),
    ("spaces", "FAIL: " + " " * 5_500 + "FAILED"),
    ("parens", "ERROR: " + "(" * 2_600 + ")" * 2_600 + ": error"),
    ("brackets", "[" * 2_600 + "]" * 2_600 + " ERROR: FAIL"),
    ("slashes", "ERROR: " + "/" * 5_500 + ":1:1: fail"),
    ("quotes", "FAIL " + '"' * 2_600 + "'" * 2_600 + " ERROR"),
]


def _assert_safe_gha_output(output: str, expected_lines: int) -> None:
    assert "\r" not in output, f"Unescaped CR in GHA output: {output!r}"
    lines = output.split("\n")
    assert len(lines) == expected_lines, f"Forged newline: expected {expected_lines}, got {len(lines)}"
    for line in lines:
        prefix = next((p for p in _VALID_GHA_PREFIXES if line.startswith(p)), None)
        assert prefix is not None, f"Invalid GHA prefix: {line!r}"
        props_str, sep, _data = line[len(prefix) :].partition("::")
        assert sep == "::", f"Malformed GHA separator: {line!r}"
        seen: set[str] = set()
        for prop in props_str.split(","):
            key, eq, val = prop.partition("=")
            assert eq == "=" and key in _VALID_GHA_PROP_KEYS, f"Forged GHA prop {prop!r}"
            assert key not in seen and ":" not in val, f"Injected GHA prop {prop!r}"
            seen.add(key)


# --- 1. GHA Workflow-Command Injection Audit ---


@pytest.mark.parametrize("evil", _GHA_INJECTION_PAYLOADS)
def test_gha_workflow_command_injection_audit(evil: str) -> None:
    item = FailureItem(
        framework=f"cpp{evil}", target=f"target{evil}", message=f"msg{evil}",
        location=Location(file=f"src/{evil}.cpp", line=42, column=7),
        error_type=f"Err{evil}", error_code=f"E{evil}",
    )
    s_ok = AnalysisSummary(1, 1, 0, 0, 0, 1.0)
    arep = AnalysisReport(source=f"log{evil}", status="failed", frameworks=["cpp"], summary=AnalysisSummary(1, 1, 0, 1, 1, 1.0), failures=[item])
    arep_ok = AnalysisReport(source=f"log{evil}", status="passed", frameworks=[], summary=s_ok, failures=[])
    drep = DiffReport(
        baseline=evil, current=evil, threshold=ThresholdSpec(),
        summary=DiffSummary(1, 1, 0, 0, 0, 100.0, 250.0, 150.0, 150.0),
        regressions=[DiffEntry(name=evil, kind="test", baseline_ms=100.0, current_ms=250.0, delta_ms=150.0, pct_change=150.0)],
        added=[], removed=[],
    )
    ff = FingerprintedFailure(fingerprint="a1b2c3d4e5f60708", item=item)
    fdrep = FailureDiffReport(baseline=evil, current=evil, summary=FailureDiffSummary(1, 1, 1, 1, 0), new_failures=[ff], existing_failures=[ff], fixed_failures=[])
    frep = FlakyReport(
        sources=[evil, evil], total_tests=1, flaky_count=1, always_failing_count=0,
        entries=[FlakyEntry(name=evil, runs=2, pass_count=1, fail_count=1, skip_count=0, flips=1, flip_rate=1.0, pass_rate=0.5, history=f"✓✗{evil}", is_flaky=True)],
    )
    for out, count in (
        (format_analysis_gha(arep), 1), (format_analysis_gha(arep_ok), 1),
        (format_diff_gha(drep), 1), (format_failure_diff_gha(fdrep, include_existing=True), 2),
        (format_flaky_gha(frep), 1),
    ):
        _assert_safe_gha_output(out, count)
        if "%0A" in evil:
            assert "%250A" in out and "%0A::warning" not in out


# --- 2. JUnit XML Sanitization & Well-Formedness + HTML v6 XSS Audit ---


def test_junit_xml_sanitization_and_well_formedness() -> None:
    ctrl = "".join(chr(c) for c in range(0x00, 0x20)) + "\x7f\ufffd\ufffe\uffff"
    nasty = f"{ctrl} ]]> <![CDATA[x]]> <>&\"' " + "A" * 10_000
    item = FailureItem(
        framework=f"cpp{ctrl}", target=f"t{nasty[:150]}", message=nasty,
        location=Location(file=f"src/{ctrl}a.cpp", line=42, function=f"fn{ctrl}"),
        error_type=f"Err{ctrl}]]>", error_code=f"C{ctrl}", step=f"step{ctrl}",
        command=f"cmd{ctrl}", context=[nasty, "ctx ]]> <&>"], related_targets=[f"rel{ctrl}"],
    )
    arep = AnalysisReport(source=f"src{nasty[:80]}", status="failed", frameworks=["cpp"], summary=AnalysisSummary(10, 10, 0, 1, 1, 12.3), failures=[item])
    brep = BatchReport(
        summary=BatchSummary(2, 1, 1, 1, 1, 20.0),
        logs=[
            BatchLogResult(source=f"f{ctrl}.log", status="failed", frameworks=["cpp"], total_failures=1, unique_failures=1, parse_time_ms=10.0),
            BatchLogResult(source=f"p{nasty[:80]}.log", status="passed", frameworks=[], total_failures=0, unique_failures=0, parse_time_ms=5.0),
        ],
        clusters=[BatchCluster(fingerprint=f"fp{ctrl}", item=item, affected_logs=[f"f{nasty[:80]}.log"])],
    )
    assert ET.fromstring(format_analysis_junit(arep)).tag == "testsuites"
    assert ET.fromstring(format_batch_junit(brep)).tag == "testsuites"


def test_html_v6_reports_xss_escape() -> None:
    xss = '</script><script>alert(1)</script>"><img src=x onerror=alert(1)>\''
    trep = TrendReport(
        sources=[xss, xss], threshold=ThresholdSpec(), run_totals_ms=[100.0, 250.0],
        entries=[TrendEntry(name=xss, kind=xss, series_ms=[100.0, 250.0], first_ms=100.0, median_ms=175.0, last_ms=250.0, delta_ms=150.0, pct_change=150.0, sparkline="▁█", monotonic_slowdown=True)],
        total_tracked=1, regressed_count=1,
    )
    brep = BatchReport(
        summary=BatchSummary(1, 1, 0, 1, 1, 10.0),
        logs=[BatchLogResult(source=xss, status="failed", frameworks=[xss], total_failures=1, unique_failures=1, parse_time_ms=10.0)],
        clusters=[BatchCluster(fingerprint=xss, item=FailureItem(framework=xss, target=xss, message=xss, location=Location(file=xss, line=1), error_type=xss, context=[xss]), affected_logs=[xss])],
    )
    for doc in (format_trend_html(trep), format_batch_html(brep)):
        assert "<script>alert(1)</script>" not in doc and "<img src=x" not in doc


# --- 3. All-16-Parser Uniform ReDoS Torture & Targeted v0.6.0 ReDoS Guards ---


def test_default_registry_has_16_parsers_including_v060() -> None:
    names = {p.name for p in _ALL_PARSERS}
    assert len(_ALL_PARSERS) >= 16 and {"cpp", "elixir-dart"}.issubset(names)


@pytest.mark.parametrize("parser", _ALL_PARSERS, ids=[p.name for p in _ALL_PARSERS])
def test_all_16_parsers_uniform_redos_torture(parser) -> None:
    for label, line in _UNIFORM_REDOS_LINES:
        cleaned = clean_log(line + "\n", source=label, parse_timestamps=False)
        t0 = time.perf_counter()
        score, items = parser.detect(cleaned), parser.parse(cleaned)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert 0.0 <= score <= 1.0 and isinstance(items, list)
        assert elapsed_ms < 100.0, f"{parser.name} took {elapsed_ms:.1f}ms on {label} (budget 100ms)"


@pytest.mark.parametrize(
    ("parser_name", "label", "payload"),
    [
        ("cpp", "msvc_lnk_spaces", "a" + " " * 6_000 + "!"),
        ("elixir-dart", "exunit_hdr_cubic", "1) test " + " " * 600 + "!"),
        ("elixir-dart", "dart_test_cubic", "00:01 +0 -1: a.dart: " + " " * 600 + "!"),
        ("elixir-dart", "dart_analyzer_cubic", "error - " + " " * 600 + "!"),
        ("elixir-dart", "dart_stack_quad", "00:01 +0 -1: a.dart: x [E]\n  " + "a" * 6_000 + "!"),
    ],
    ids=["cpp_msvc_lnk", "exunit_hdr", "dart_test", "dart_analyzer", "dart_stack"],
)
def test_v060_targeted_parser_redos_guards(parser_name: str, label: str, payload: str) -> None:
    parser = create_default_registry().get(parser_name)
    assert parser is not None
    cleaned = clean_log(payload + "\n", source=label, parse_timestamps=False)
    t0 = time.perf_counter()
    parser.detect(cleaned)
    parser.parse(cleaned)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"{parser_name} ReDoS on {label}: {elapsed_ms:.1f}ms (budget 100ms)"


# --- 4. 10,000-Line C++ & Elixir/Flutter Benchmarks (< 500 ms) ---


def _build_10k_v060_log(kind: str) -> str:
    if kind == "cpp":
        lines = [f"[{i}/10000] Building CXX object src/m_{i % 20}/f_{i}.cpp.o" for i in range(9_996)] + [
            "src/core/engine.cpp:42:15: error: use of undeclared identifier 'foo'",
            "   42 |   return foo + 1;", "The following tests FAILED:", "\t  3 - engine_unit_test (Failed)",
        ]
    elif kind == "elixir":
        lines = [f".................................................. {i}" for i in range(9_994)] + [
            "  1) test creates invoice with tax (MyApp.BillingTest)", "     test/billing_test.exs:42",
            "     Assertion with == failed", "     left:  105", "Finished in 3.2 seconds", "5000 tests, 1 failure",
        ]
    else:
        lines = [f"00:{i % 60:02d} +{i}: test/w_{i % 20}_test.dart: renders {i}" for i in range(9_995)] + [
            "01:12 +9995 -1: test/checkout_test.dart: applies promo [E]", "  Expected: <42>",
            "    Actual: <40>", "  test/checkout_test.dart 88:5  main.<fn>", "01:12 +9995 -1: Some tests failed.",
        ]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("kind", ["cpp", "elixir", "dart"])
def test_10k_line_cpp_elixir_flutter_benchmarks(kind: str) -> None:
    log_text = _build_10k_v060_log(kind)
    assert log_text.count("\n") >= 10_000
    t0 = time.perf_counter()
    report = analyze_text(log_text, source=f"{kind}_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 500.0, f"{kind} 10k-line took {elapsed_ms:.1f}ms (budget 500ms)"
    assert report.status == "failed" and kind in report.frameworks
