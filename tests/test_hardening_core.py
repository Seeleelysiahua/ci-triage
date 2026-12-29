"""Regression tests for Pass 1 P1/P2 core engine hardening fixes."""

from __future__ import annotations

import subprocess
import time

import pytest

from ci_triage.cleaner import _is_progress_noise, clean_log
from ci_triage.differ import diff_texts, parse_threshold
from ci_triage.formatters.markdown import format_analysis_markdown
from ci_triage.gha import GhCliError, fetch_gha_run_log
from ci_triage.models import (
    AnalysisReport,
    AnalysisSummary,
    FailureItem,
    Location,
    ThresholdSpec,
)
from ci_triage.timing import (
    _JEST_SUITE_TIMING_RE,
    extract_junit_timings,
    extract_timings,
)


# ---------------------------------------------------------------------------
# 1. timing.py: ReDoS fix, pre-guards, and nested JUnit <testsuite>
# ---------------------------------------------------------------------------


def test_jest_suite_timing_regex_no_polynomial_redos() -> None:
    payloads = [
        "FAIL " + "a.js." * 500 + " x",
        "PASS " + "foo.test.ts." * 1000 + " (not-a-time",
    ]
    for line in payloads:
        t0 = time.perf_counter()
        match = _JEST_SUITE_TIMING_RE.match(line)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert match is None
        assert elapsed_ms < 10.0, f"ReDoS regression: {elapsed_ms:.2f}ms"


@pytest.mark.parametrize(
    ("line", "expected_file", "expected_val", "expected_unit"),
    [
        ("PASS src/cart.test.ts (4.812 s)", "src/cart.test.ts", "4.812", "s"),
        ("FAIL src/a.spec.tsx (320 ms)", "src/a.spec.tsx", "320", "ms"),
        ("  PASS lib/util.mjs (1.5 s)", "lib/util.mjs", "1.5", "s"),
        ("FAIL packages/web/index.cjs (42 ms)", "packages/web/index.cjs", "42", "ms"),
    ],
)
def test_jest_suite_timing_regex_matches_valid_extensions(
    line: str, expected_file: str, expected_val: str, expected_unit: str
) -> None:
    m = _JEST_SUITE_TIMING_RE.match(line)
    assert m is not None
    assert m.group("file") == expected_file
    assert m.group("val") == expected_val
    assert m.group("unit") == expected_unit


def test_extract_timings_preserves_all_frameworks_with_preguards() -> None:
    raw = "\n".join(
        [
            "#12 [builder 5/6] RUN pip install -r requirements.txt",
            "#12 DONE 14.3s",
            "1.42s call     tests/test_billing.py::test_tax",
            "0.25s setup    tests/test_billing.py::test_tax",
            "PASS src/cart.test.ts (4.812 s)",
            "  ✓ calculates discount (184 ms)",
            " ❯ src/lib/helper.spec.ts (6 tests) 342ms",
            "test engine::foo ... ok <1.23s>",
            "--- PASS: TestOrderCheckout (0.42s)",
            "unrelated log line without timing info",
        ]
    )
    cleaned = clean_log(raw, parse_timestamps=False)
    items = extract_timings(cleaned, kind="all")
    by_name = {item.name: item for item in items}

    assert "[builder] RUN pip install -r requirements.txt" in by_name
    assert by_name["[builder] RUN pip install -r requirements.txt"].kind == "step"
    assert by_name["[builder] RUN pip install -r requirements.txt"].duration_ms == pytest.approx(14300.0)

    assert by_name["tests/test_billing.py::test_tax"].duration_ms == pytest.approx(1420.0)
    assert by_name["tests/test_billing.py::test_tax (setup)"].duration_ms == pytest.approx(250.0)
    assert by_name["src/cart.test.ts"].duration_ms == pytest.approx(4812.0)
    assert by_name["calculates discount"].duration_ms == pytest.approx(184.0)
    assert by_name["src/lib/helper.spec.ts"].duration_ms == pytest.approx(342.0)
    assert by_name["engine::foo"].duration_ms == pytest.approx(1230.0)
    assert by_name["TestOrderCheckout"].duration_ms == pytest.approx(420.0)


def test_extract_timings_25k_non_matching_lines_is_fast() -> None:
    raw = "\n".join(f"INFO worker[{i}] processed event payload id={i}" for i in range(25_000))
    cleaned = clean_log(raw, parse_timestamps=False)
    t0 = time.perf_counter()
    items = extract_timings(cleaned, kind="all")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert items == []
    assert elapsed_ms < 100.0, f"extract_timings too slow on 25k lines: {elapsed_ms:.1f}ms"


def test_junit_xml_root_testsuite_collects_nested_child_suites_without_duplication() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="root-suite" time="3.5">
    <testcase classname="pkg.Root" name="test_root_direct" time="0.5"/>
    <testsuite name="child-suite-a" time="1.0">
        <testcase classname="pkg.ChildA" name="test_child_a" time="1.0"/>
    </testsuite>
    <testsuite name="child-suite-b" time="2.0">
        <testcase classname="pkg.ChildB" name="test_child_b" time="0.8"/>
        <testsuite name="grandchild-suite" time="1.2">
            <testcase classname="pkg.Grand" name="test_grand" time="1.2"/>
        </testsuite>
    </testsuite>
</testsuite>
"""
    tests = extract_junit_timings(xml, kind="test")
    assert [(t.name, round(t.duration_ms, 1)) for t in tests] == [
        ("pkg.Root::test_root_direct", 500.0),
        ("pkg.ChildA::test_child_a", 1000.0),
        ("pkg.ChildB::test_child_b", 800.0),
        ("pkg.Grand::test_grand", 1200.0),
    ]

    steps = extract_junit_timings(xml, kind="step")
    assert [s.name for s in steps] == [
        "root-suite",
        "child-suite-a",
        "child-suite-b",
        "grandchild-suite",
    ]


# ---------------------------------------------------------------------------
# 2. models.py: Zero-baseline regression matching in ThresholdSpec
# ---------------------------------------------------------------------------


def test_threshold_spec_zero_baseline_regression() -> None:
    pct_only = ThresholdSpec(min_pct=20.0)
    # 0ms -> 5000ms (pct_change is None = infinite % increase) must match min_pct
    assert pct_only.matches(delta_ms=5000.0, pct_change=None) is True
    # 0ms -> 0ms or negative delta must never match
    assert pct_only.matches(delta_ms=0.0, pct_change=None) is False
    assert pct_only.matches(delta_ms=-10.0, pct_change=None) is False

    # Duration-only threshold still enforces min_delta_ms when pct_change is None
    dur_only = ThresholdSpec(min_delta_ms=2000.0)
    assert dur_only.matches(delta_ms=500.0, pct_change=None) is False
    assert dur_only.matches(delta_ms=2500.0, pct_change=None) is True

    # Combined OR threshold matches via min_pct when pct_change is None and delta_ms > 0
    both = ThresholdSpec(min_pct=20.0, min_delta_ms=2000.0)
    assert both.matches(delta_ms=50.0, pct_change=None) is True


def test_diff_texts_detects_zero_baseline_regression_under_pct_threshold() -> None:
    base_xml = (
        '<?xml version="1.0"?>'
        '<testsuite name="s" time="0.0">'
        '<testcase classname="t" name="test_fast_then_slow" time="0.000"/>'
        "</testsuite>"
    )
    curr_xml = (
        '<?xml version="1.0"?>'
        '<testsuite name="s" time="5.0">'
        '<testcase classname="t" name="test_fast_then_slow" time="5.000"/>'
        "</testsuite>"
    )
    report = diff_texts(base_xml, curr_xml, threshold=parse_threshold("20%"))
    assert report.summary.regressed_count == 1
    assert report.regressions[0].name == "t::test_fast_then_slow"
    assert report.regressions[0].baseline_ms == 0.0
    assert report.regressions[0].delta_ms == pytest.approx(5000.0)
    assert report.regressions[0].pct_change is None


# ---------------------------------------------------------------------------
# 3. cleaner.py: ASCII spinners, fast pre-check, and gh step ##[command]
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "| Installing...",
        "  / Building...",
        "\\ Compiling",
        "- Waiting...",
        "| Fetching..",
        "- Preparing...",
        "⠋ Loading...",
        "|",
        "/",
        "\\",
        "-",
        "[=====>    ] 42%",
        "42% |████████    |",
        "Downloading wheel-1.0.whl 12.5 MB / 25.0 MB",
        "a1b2c3d4e5f6: Pulling fs layer",
        "a1b2c3d4e5f6: Pull complete",
    ],
)
def test_is_progress_noise_matches_ascii_spinners_and_progress_bars(line: str) -> None:
    assert _is_progress_noise(line) is True


@pytest.mark.parametrize(
    "line",
    [
        "--- PASS: TestOrderCheckout (0.42s)",
        "/usr/local/bin/python3 -m pytest",
        "- Error: connection refused",
        "| Framework | Target | Error |",
        "Building release binary for x86_64-unknown-linux-gnu",
        "Installing package my-app from /workspace/src",
    ],
)
def test_is_progress_noise_preserves_meaningful_lines(line: str) -> None:
    assert _is_progress_noise(line) is False


def test_clean_log_strips_ascii_spinners_and_records_gh_step_command() -> None:
    raw = (
        "Build\tRun pytest\t2026-05-05T10:00:00.0000000Z ##[command]pytest -q\n"
        "Build\tRun pytest\t2026-05-05T10:00:00.5000000Z | Installing...\n"
        "Build\tRun pytest\t2026-05-05T10:00:01.0000000Z / Building...\n"
        "Build\tRun pytest\t2026-05-05T10:00:01.5000000Z ##[group]Inner group\n"
        "Build\tRun pytest\t2026-05-05T10:00:01.6000000Z ##[command]inner-cmd\n"
        "Build\tRun pytest\t2026-05-05T10:00:02.0000000Z ##[endgroup]\n"
        "Build\tRun pytest\t2026-05-05T10:00:03.0000000Z 1 passed in 3.00s\n"
    )
    cleaned = clean_log(raw, parse_timestamps=True)

    assert len(cleaned.groups) == 2
    gh_step, inner_group = cleaned.groups
    assert gh_step.name == "Build / Run pytest"
    assert gh_step.command == "pytest -q"
    assert inner_group.name == "Inner group"
    assert inner_group.command == "inner-cmd"

    # Commands list records active_gh_step.name when group_stack is empty
    assert cleaned.commands == [
        (1, "pytest -q", "Build / Run pytest"),
        (5, "inner-cmd", "Inner group"),
    ]
    # ASCII spinner lines were stripped
    texts = [ll.text for ll in cleaned.lines]
    assert "| Installing..." not in texts
    assert "/ Building..." not in texts
    assert "1 passed in 3.00s" in texts


def test_clean_log_25k_lines_performance() -> None:
    raw = "\n".join(
        f"2026-05-05T10:00:00.0000000Z INFO compiling module_{i}.rs ok"
        for i in range(25_000)
    )
    t0 = time.perf_counter()
    cleaned = clean_log(raw, parse_timestamps=False)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(cleaned.lines) == 25_000
    assert elapsed_ms < 250.0, f"clean_log too slow on 25k lines: {elapsed_ms:.1f}ms"


# ---------------------------------------------------------------------------
# 4. formatters/markdown.py: Dynamic backtick fence length
# ---------------------------------------------------------------------------


def _make_report_with_context(context: list[str]) -> AnalysisReport:
    return AnalysisReport(
        source="ci.log",
        status="failed",
        frameworks=["pytest"],
        summary=AnalysisSummary(
            raw_lines=10,
            cleaned_lines=8,
            noise_lines_removed=2,
            total_failures=1,
            unique_failures=1,
            parse_time_ms=1.2,
        ),
        failures=[
            FailureItem(
                framework="pytest",
                target="tests/test_md.py::test_fence",
                message="AssertionError: markdown mismatch",
                location=Location(file="tests/test_md.py", line=12),
                error_type="AssertionError",
                context=context,
            )
        ],
    )


def test_markdown_formatter_uses_standard_three_backticks_normally() -> None:
    md = format_analysis_markdown(
        _make_report_with_context(["assert `a` == ``b``", "E   AssertionError"])
    )
    assert "\n```text\nassert `a` == ``b``\nE   AssertionError\n```\n" in md


def test_markdown_formatter_expands_fence_when_context_contains_triple_backticks() -> None:
    md = format_analysis_markdown(
        _make_report_with_context(
            [
                "Expected output:",
                "```python",
                "print('hello')",
                "```",
            ]
        )
    )
    assert "\n````text\nExpected output:\n```python\nprint('hello')\n```\n````\n" in md


def test_markdown_formatter_expands_fence_past_longest_backtick_run() -> None:
    md = format_analysis_markdown(
        _make_report_with_context(["nested fence: ````yaml", "key: val", "````"])
    )
    assert "\n`````text\nnested fence: ````yaml\nkey: val\n````\n`````\n" in md


# ---------------------------------------------------------------------------
# 5. gha.py: Timeout handling and CLI flag injection protection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_run_id", ["-R", "--help", "--log", "  -x", "", "   "])
def test_fetch_gha_run_log_rejects_flag_injection_in_run_id(
    monkeypatch, bad_run_id: str
) -> None:
    called = False

    def _should_not_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("subprocess.run must not be called for invalid run_id")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/gh")
    monkeypatch.setattr("subprocess.run", _should_not_run)

    with pytest.raises(GhCliError, match="Invalid GitHub Actions run ID"):
        fetch_gha_run_log(bad_run_id)
    assert called is False


@pytest.mark.parametrize("bad_repo", ["-R", "--help", "  --repo=evil/repo"])
def test_fetch_gha_run_log_rejects_flag_injection_in_repo(
    monkeypatch, bad_repo: str
) -> None:
    called = False

    def _should_not_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("subprocess.run must not be called for invalid repo")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/gh")
    monkeypatch.setattr("subprocess.run", _should_not_run)

    with pytest.raises(GhCliError, match="Invalid GitHub repository"):
        fetch_gha_run_log("12345", repo=bad_repo)
    assert called is False


def test_fetch_gha_run_log_passes_timeout_and_wraps_timeout_expired(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/local/bin/gh")
    seen_timeouts: list[float | None] = []

    def _fake_ok(cmd, capture_output=True, check=False, timeout=None):
        seen_timeouts.append(timeout)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"ok log line\n", stderr=b"")

    monkeypatch.setattr("subprocess.run", _fake_ok)
    raw, source = fetch_gha_run_log("98765", repo="acme/app", timeout=45.0)
    assert raw == b"ok log line\n"
    assert source == "acme/app#run/98765"
    assert seen_timeouts == [45.0]

    def _fake_timeout(cmd, capture_output=True, check=False, timeout=None):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)

    monkeypatch.setattr("subprocess.run", _fake_timeout)
    with pytest.raises(GhCliError, match=r"timed out after 15s for run 98765"):
        fetch_gha_run_log("98765", timeout=15.0)


def test_fetch_gha_run_log_rejects_non_positive_timeout() -> None:
    with pytest.raises(GhCliError, match="Invalid timeout"):
        fetch_gha_run_log("12345", timeout=0)
    with pytest.raises(GhCliError, match="Invalid timeout"):
        fetch_gha_run_log("12345", timeout=-1.5)
