"""v0.4.0 ReDoS guards, adversarial fuzzing, 50k-line benchmarks, and stdlib-only AST audit."""

from __future__ import annotations

import ast
import sys
import time
from pathlib import Path

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.failure_diff import diff_failure_logs, failure_fingerprint, format_failure_diff_report
from ci_triage.flaky import detect_flaky_texts, extract_test_outcomes, format_flaky_report
from ci_triage.models import FailureItem, Location
from ci_triage.platform_ci import clean_platform_line_prefix, parse_platform_marker
from ci_triage.pr_comment import make_sticky_marker, wrap_sticky_body

SRC_PKG = Path(__file__).resolve().parents[1] / "src" / "ci_triage"
PATHOLOGICAL_CHARS: list[tuple[str, str]] = [
    ("colons", ":" * 10_000),
    ("spaces", " " * 10_000),
    ("quotes", '"' * 10_000),
    ("slashes", "/" * 10_000),
    ("brackets", "[" * 10_000 + "]" * 10_000),
]


def _assert_under_ms(label: str, limit_ms: float, fn) -> None:
    t0 = time.perf_counter()
    fn()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < limit_ms, f"{label} took {elapsed_ms:.1f}ms (budget: {limit_ms:.0f}ms)"


# --- 1. ReDoS linear-time guards (< 100 ms per pathological input) ---


@pytest.mark.parametrize(("name", "blob"), PATHOLOGICAL_CHARS, ids=[c[0] for c in PATHOLOGICAL_CHARS])
def test_redos_clean_log_platform_markers(name: str, blob: str) -> None:
    for label, payload in (
        (f"gitlab:{name}", f"section_start:1700000000:{blob}\r\x1b[0K{blob}\nsection_end:1700000001:{blob}\r\x1b[0K"),
        (f"buildkite:{name}", f"\x1b_bk;t=1710000000123\x07--- {blob}\n+++ {blob}\n~~~ {blob}"),
        (f"azure:{name}", f"##[section]Starting: {blob}\n##[section]Finishing: {blob}"),
    ):
        _assert_under_ms(f"clean_log({label})", 100.0, lambda p=payload: clean_log(p))


def test_redos_clean_log_progress_bar_blocks() -> None:
    # Bounded repro for O(N^3) backtracking in cleaner._PROGRESS_BAR_RE branch 2
    _assert_under_ms("clean_log(progress_blocks)", 100.0, lambda: clean_log("█" * 400 + "%"))


@pytest.mark.parametrize(("name", "blob"), PATHOLOGICAL_CHARS, ids=[c[0] for c in PATHOLOGICAL_CHARS])
def test_redos_extract_test_outcomes_basic(name: str, blob: str) -> None:
    _assert_under_ms(f"extract_test_outcomes({name})", 100.0, lambda: extract_test_outcomes(blob))


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("pytest_spaces", "a::" + " " * 10_000 + " X"),
        ("pytest_prefix_colons", "PASSED " + ":" * 5_000 + " X"),
        ("cargo_spaces", "test" + " " * 600 + " ... X"),
        ("js_spaces", "✓ a" + " " * 5_000 + "b"),
    ],
    ids=["pytest_spaces", "pytest_prefix_colons", "cargo_spaces", "js_spaces"],
)
def test_redos_extract_test_outcomes_framework_patterns(name: str, payload: str) -> None:
    _assert_under_ms(f"extract_test_outcomes({name})", 100.0, lambda: extract_test_outcomes(payload))


@pytest.mark.parametrize(("name", "blob"), PATHOLOGICAL_CHARS, ids=[c[0] for c in PATHOLOGICAL_CHARS])
def test_redos_failure_fingerprint(name: str, blob: str) -> None:
    item = FailureItem(
        framework="pytest",
        target=f"./{blob}/0x{'a' * 10_000}",
        message=f"Error at 0x{'f' * 10_000} {blob}",
        location=Location(file=f"C:\\{blob}\\test.py", line=42),
    )
    _assert_under_ms(f"failure_fingerprint({name})", 100.0, lambda: failure_fingerprint(item))


@pytest.mark.parametrize(("name", "blob"), PATHOLOGICAL_CHARS, ids=[c[0] for c in PATHOLOGICAL_CHARS])
def test_redos_wrap_sticky_body(name: str, blob: str) -> None:
    body = f"```text\n{blob}\n{'`' * 10_000}\n{blob}\n"
    _assert_under_ms(f"wrap_sticky_body({name})", 100.0, lambda: wrap_sticky_body(body, tag=blob, max_chars=2_000))


# --- 2. Adversarial / dirty input fuzzing (zero uncaught exceptions) ---


def _dirty_payloads() -> list[tuple[str, bytes]]:
    deep_gitlab = "\n".join(
        [f"section_start:1700000000:s{i}\r\x1b[0KSection {i}" for i in range(250)]
        + ["FAILED tests/test_deep.py::test_x - AssertionError: boom"]
        + [f"section_end:1700000001:s{i}\r\x1b[0K" for i in range(249, -1, -1)]
    ).encode("utf-8")
    deep_buildkite = "\n".join(
        f"\x1b_bk;t=171000000{i:04d}\x07--- Step {i}\n+++ Sub {i}\n~~~ Fold {i}"
        for i in range(200)
    ).encode("utf-8")
    return [
        ("utf16le_bom", b"\xff\xfe" + "FAILED tests/a.py::test_1\n".encode("utf-16-le")),
        ("utf16be_bom", b"\xfe\xff" + "FAILED tests/a.py::test_1\n".encode("utf-16-be")),
        ("null_bytes", b"\x00FAILED tests/a.py::test_1\x00\nsection_start:1700000000:s1\r\x1b[0K\x00t\n"),
        ("lone_cr", b"step1\rstep2\rstep3\r\r\r"),
        ("crlf", b"##[group]Build\r\nFAILED tests/a.py::test_1 - Boom\r\n##[endgroup]\r\n"),
        ("corrupt_junit_trunc", b"<testsuite><testcase"),
        ("corrupt_junit_unclosed", b'<?xml version="1.0"?><testsuite><testcase name="a"><failure>eof'),
        ("corrupt_junit_null", b'<?xml version="1.0"?><testsuite>\x00</testsuite>'),
        ("empty", b""),
        ("whitespace_only", b"   \t\r\n  \n\t "),
        ("deep_gitlab", deep_gitlab),
        ("deep_buildkite", deep_buildkite),
        ("unmatched_ends", b"section_end:1700000000:ghost\r\x1b[0K\n##[endgroup]\n##[section]Finishing: X\n"),
    ]


@pytest.mark.parametrize(("name", "payload"), _dirty_payloads(), ids=[p[0] for p in _dirty_payloads()])
def test_adversarial_dirty_inputs_never_crash(name: str, payload: bytes) -> None:
    cleaned = clean_log(payload, source=name)
    report = analyze_text(payload, source=name)
    outcomes = extract_test_outcomes(payload, source=name)
    diff = diff_failure_logs(payload, payload, baseline_source=name, current_source=name)
    rendered = format_failure_diff_report(diff, fmt="markdown")

    assert cleaned.raw_line_count >= 0
    assert report.status in ("passed", "failed")
    assert isinstance(outcomes, dict)
    assert diff.summary.new_count == 0
    assert isinstance(rendered, str)

    for line in payload.decode("utf-8", errors="replace").splitlines():
        clean_platform_line_prefix(line)
        parse_platform_marker(line)


def test_adversarial_flaky_and_pr_comment_duplicate_markers() -> None:
    flaky_rep = detect_flaky_texts([("r1", b"<testsuite><testcase"), ("r2", b"\xff\xfe\x00\r")])
    assert flaky_rep.flaky_count == 0
    assert isinstance(format_flaky_report(flaky_rep, fmt="markdown"), str)

    marker = make_sticky_marker("ci-triage")
    dup_body = f"{marker}\n{marker}\n### Report\n{marker}\nDetails"
    wrapped = wrap_sticky_body(dup_body, tag="ci-triage", max_chars=500)
    assert wrapped.startswith(marker)
    assert len(wrapped) <= 500


# --- 3. 10k (< 500 ms) & 50k (< 1500 ms) noisy log stress benchmarks ---


def _build_noisy_log(total_lines: int, *, include_extra_failure: bool = False) -> bytes:
    lines = ["2026-04-22T08:00:00.0000000Z ##[group]Run pytest suite"]
    for i in range(max(1, (total_lines - 8) // 2)):
        lines.append(f"2026-04-22T08:00:01.0000000Z \x1b[36mDownloading\x1b[0m dep-{i % 50} [=====>   ] {i % 100}% 12.3 MB/s")
        lines.append(f"2026-04-22T08:00:01.0010000Z \x1b[32mtests/test_mod_{i % 20}.py::test_case_{i} PASSED\x1b[0m")
    lines.extend([
        "2026-04-22T08:00:25.0000000Z =================================== FAILURES ===================================",
        "2026-04-22T08:00:25.0010000Z _________________________________ test_boom ____________________________________",
        "2026-04-22T08:00:25.0020000Z src/app.py:42: in test_boom",
        "2026-04-22T08:00:25.0030000Z     assert ok",
        "2026-04-22T08:00:25.0040000Z E   AssertionError: boom at 0x7f1234567890",
    ])
    if include_extra_failure:
        lines.extend([
            "2026-04-22T08:00:25.0041000Z __________________________________ test_new ____________________________________",
            "2026-04-22T08:00:25.0042000Z src/new.py:99: in test_new",
            "2026-04-22T08:00:25.0043000Z E   ValueError: new regression",
        ])
    lines.extend([
        "2026-04-22T08:00:25.0050000Z =========================== short test summary info ============================",
        "2026-04-22T08:00:25.0060000Z FAILED tests/test_app.py::test_boom - AssertionError: boom at 0x7f1234567890",
    ])
    if include_extra_failure:
        lines.append("2026-04-22T08:00:25.0070000Z FAILED tests/test_app.py::test_new - ValueError: new regression")
    lines.append("2026-04-22T08:00:25.0080000Z ##[endgroup]")
    return ("\n".join(lines) + "\n").encode("utf-8")


@pytest.mark.parametrize(("line_count", "budget_ms"), [(10_000, 500.0), (50_000, 1_500.0)])
def test_stress_benchmark_clean_analyze_diff(line_count: int, budget_ms: float) -> None:
    base = _build_noisy_log(line_count, include_extra_failure=False)
    curr = _build_noisy_log(line_count, include_extra_failure=True)
    assert base.count(b"\n") >= line_count
    _assert_under_ms(f"clean_log({line_count})", budget_ms, lambda: clean_log(base))
    t0 = time.perf_counter()
    report = analyze_text(base, source=f"{line_count}.log")
    assert (time.perf_counter() - t0) * 1000.0 < budget_ms and report.summary.unique_failures == 1
    t1 = time.perf_counter()
    diff = diff_failure_logs(base, curr, baseline_source="base.log", current_source="curr.log")
    assert (time.perf_counter() - t1) * 1000.0 < budget_ms * 2.0
    assert diff.summary.existing_count == 1 and diff.summary.new_count == 1


# --- 4. Zero third-party runtime dependency AST audit ---


def test_zero_third_party_runtime_imports_ast() -> None:
    py_files = sorted(SRC_PKG.rglob("*.py"))
    assert py_files
    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".", 1)[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module.split(".", 1)[0]]
            else:
                continue
            for top in mods:
                if top != "ci_triage" and top not in sys.stdlib_module_names:
                    violations.append(f"{py_file.relative_to(SRC_PKG)}:{node.lineno}: {top}")
    assert not violations, "Non-stdlib runtime imports found:\n" + "\n".join(violations)
