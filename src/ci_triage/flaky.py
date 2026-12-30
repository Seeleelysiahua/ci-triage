"""Deterministic flaky test detector (`ci-triage flaky`) across multiple CI runs."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

from ci_triage.cleaner import clean_log

# Outcome priority when the same test appears multiple times within a single run
# (e.g., pytest call PASSED followed by teardown ERROR).
_OUTCOME_PRIORITY: dict[str, int] = {
    "skipped": 0,
    "passed": 1,
    "failed": 2,
}

# Pytest linear-time helper regexes (strictly O(N), zero ReDoS backtracking)
_PYTEST_PCT_SUFFIX_RE = re.compile(r"(?<=\S)\s+\[\s*\d+%\]$")
_PYTEST_REASON_SUFFIX_RE = re.compile(r"(?<=\S)\s+\([^()]*\)$")
_PYTEST_GW_PREFIX_RE = re.compile(r"^\[gw\d+\]\s+")
_PYTEST_PCT_PREFIX_RE = re.compile(r"^\[\s*\d+%\]\s+")
_PYTEST_STATUSES = frozenset({"PASSED", "FAILED", "ERROR", "SKIPPED"})

# Go test verbose line:
#   "--- PASS: TestOrderCheckout (0.42s)"
#   "    --- FAIL: TestOrderCheckout/expired_card (0.05s)"
#   "--- SKIP: TestExternalAPI"
_GO_TEST_OUTCOME_RE = re.compile(
    r"^\s*---\s+(?P<status>PASS|FAIL|SKIP):\s+(?P<name>\S+)(?:\s+\([^)]*\))?\s*$"
)

# Cargo test status suffix checker (strictly O(N))
_CARGO_STATUS_SUFFIX_RE = re.compile(
    r"^(?P<status>ok|FAILED|ignored)(?:,.*|\s+<[^>]+>)?$"
)

# Jest / Vitest test result line suffix helpers (strictly O(N)):
#   "  ✓ calculates discount (184 ms)"
#   "  ✕ applies coupon (42 ms)"
#   "  × src/auth.test.ts > Auth > refreshes token 184ms"
#   "  ○ skipped test"
#   "  ↓ src/auth.test.ts > Auth > pending"
_JS_JEST_DUR_SUFFIX_RE = re.compile(r"(?<=\S)\s+\(\d+(?:\.\d+)?\s*(?:ms|s)\)$")
_JS_VITEST_DUR_SUFFIX_RE = re.compile(
    r"(?<=\S)(?:\s+\(\d+\s+tests?[^)]*\))?\s+\d+(?:\.\d+)?(?:ms|s)$"
)
_JS_SKIP_TAG_SUFFIX_RE = re.compile(r"(?<=\S)\s+\[(?:skipped|todo)\]$", re.IGNORECASE)
_JS_SUMMARY_GUARD_RE = re.compile(
    r"^\d+\s+(?:tests?\s+)?(?:passed|failed|skipped|total)\b", re.IGNORECASE
)

_HIST_SYMBOL: dict[str | None, str] = {
    "passed": "✓",
    "failed": "✗",
    "skipped": "s",
    None: "·",
}

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"

_FLAKY_LEAD_ASCII = frozenset(" \t\r\n\v\f-")
_JS_OUTCOME_SYMS = frozenset("✓✔√✕×✘○↓")
_JS_PASS_SYMS = frozenset("✓✔√")
_JS_FAIL_SYMS = frozenset("✕×✘")
_PYTEST_PREFIX_LEAD = frozenset("[PFES")


@dataclass(slots=True)
class FlakyEntry:
    """Per-test flakiness statistics aggregated across chronological CI runs."""

    name: str
    runs: int
    pass_count: int
    fail_count: int
    skip_count: int
    flips: int
    flip_rate: float
    pass_rate: float
    history: str
    is_flaky: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "runs": self.runs,
            "pass_count": self.pass_count,
            "fail_count": self.fail_count,
            "skip_count": self.skip_count,
            "flips": self.flips,
            "flip_rate": round(self.flip_rate, 4),
            "pass_rate": round(self.pass_rate, 4),
            "history": self.history,
            "is_flaky": self.is_flaky,
        }


@dataclass
class FlakyReport:
    """Complete output model for `ci-triage flaky`."""

    sources: list[str]
    total_tests: int
    flaky_count: int
    always_failing_count: int
    entries: list[FlakyEntry]
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "flaky",
            "sources": list(self.sources),
            "summary": {
                "runs": len(self.sources),
                "total_tests": self.total_tests,
                "flaky_count": self.flaky_count,
                "always_failing_count": self.always_failing_count,
            },
            "entries": [e.to_dict() for e in self.entries],
        }


def _record_outcome(outcomes: dict[str, str], name: str, status: str) -> None:
    """Record a test outcome, letting higher-severity outcomes win within one run."""
    if not name:
        return
    prev = outcomes.get(name)
    if prev is None or _OUTCOME_PRIORITY[status] > _OUTCOME_PRIORITY[prev]:
        outcomes[name] = status


def _local_tag(tag: str) -> str:
    """Return XML local tag name with any `{namespace}` prefix stripped."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _is_junit_xml_text(text: str) -> bool:
    head = text[:128].lstrip() or text.lstrip()
    return head.startswith(("<?xml", "<testsuites", "<testsuite"))


def _extract_junit_outcomes(xml_text: str) -> dict[str, str]:
    """Extract per-testcase outcomes from JUnit XML, including nested <testsuite>s."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}

    outcomes: dict[str, str] = {}

    # Collect all testsuite elements (root if <testsuite>, plus any nested <testsuite>s)
    # and deduplicate by object identity so nested suites are never double-walked.
    raw_suites: list[ET.Element] = []
    if _local_tag(root.tag) == "testsuite":
        raw_suites.append(root)
    for elem in root.iter():
        if _local_tag(elem.tag) == "testsuite":
            raw_suites.append(elem)

    seen_suite_ids: set[int] = set()
    suites: list[ET.Element] = []
    for suite in raw_suites:
        sid = id(suite)
        if sid not in seen_suite_ids:
            seen_suite_ids.add(sid)
            suites.append(suite)

    # Walk direct <testcase> children of each suite (avoiding double-counting nested suites).
    tc_elements: list[ET.Element] = []
    for suite in suites:
        for child in suite:
            if _local_tag(child.tag) == "testcase":
                tc_elements.append(child)

    # Fallback: direct <testcase> under <testsuites> or standalone <testcase> root.
    if not tc_elements:
        for elem in root.iter():
            if _local_tag(elem.tag) == "testcase":
                tc_elements.append(elem)

    for tc in tc_elements:
        tc_name = (tc.attrib.get("name") or "").strip()
        if not tc_name:
            continue
        tc_cls = (tc.attrib.get("classname") or "").strip()
        full_name = f"{tc_cls}::{tc_name}" if tc_cls else tc_name

        child_tags = {_local_tag(ch.tag) for ch in tc}
        if "failure" in child_tags or "error" in child_tags:
            status = "failed"
        elif "skipped" in child_tags:
            status = "skipped"
        else:
            status = "passed"
        _record_outcome(outcomes, full_name, status)

    return outcomes


def _clean_js_test_name(raw_name: str) -> str:
    """Strip trailing Jest/Vitest duration and skip annotations from a test name in O(N)."""
    name = raw_name.strip()
    if name.endswith("]"):
        name = _JS_SKIP_TAG_SUFFIX_RE.sub("", name).strip()
    if name.endswith(("ms)", "s)")):
        name = _JS_JEST_DUR_SUFFIX_RE.sub("", name).strip()
    if name.endswith(("ms", "s")):
        name = _JS_VITEST_DUR_SUFFIX_RE.sub("", name).strip()
    return name


def _parse_cargo_outcome(text: str) -> tuple[str, str] | None:
    """Parse `test mod::fn ... ok|FAILED|ignored` in strictly O(N) time."""
    if not text.startswith("test "):
        return None
    body = text[5:].strip()
    name_part, sep, rest = body.partition(" ... ")
    if not sep:
        return None
    name = name_part.strip()
    if not name:
        return None
    m = _CARGO_STATUS_SUFFIX_RE.match(rest.strip())
    if not m:
        return None
    return name, m.group("status")


def _has_whitespace(s: str) -> bool:
    """Return True if ``s`` contains any Unicode whitespace character (C-speed)."""
    if not s:
        return False
    sp = s.split(None, 1)
    return not sp or sp[0] != s


def _parse_pytest_verbose(stripped: str) -> tuple[str, str] | None:
    """Parse `node::id PASSED|FAILED|ERROR|SKIPPED [(reason)] [ NN%]` in strictly O(N) time."""
    s = stripped
    if s.endswith("%]"):
        s = _PYTEST_PCT_SUFFIX_RE.sub("", s)
    if s.endswith(")"):
        s = _PYTEST_REASON_SUFFIX_RE.sub("", s)
    parts = s.rsplit(None, 1)
    if len(parts) != 2:
        return None
    node, status = parts[0].strip(), parts[1]
    if status not in _PYTEST_STATUSES or "::" not in node:
        return None
    prefix, _sep, tail = node.partition("::")
    if not prefix or not tail or _has_whitespace(prefix):
        return None
    return node, status


def _parse_pytest_prefix(stripped: str) -> tuple[str, str] | None:
    """Parse `[gw0] [ 25%] PASSED node::id [- reason]` in strictly O(N) time."""
    s = stripped
    if s.startswith("[gw"):
        s = _PYTEST_GW_PREFIX_RE.sub("", s, count=1)
    if s.startswith("["):
        s = _PYTEST_PCT_PREFIX_RE.sub("", s, count=1)
    parts = s.split(None, 1)
    if len(parts) != 2:
        return None
    status, rest = parts[0], parts[1].strip()
    if status not in _PYTEST_STATUSES or "::" not in rest:
        return None
    node = rest.split(" - ", 1)[0].strip()
    prefix, _sep, tail = node.partition("::")
    if not prefix or not tail or _has_whitespace(prefix):
        return None
    if "[" in tail:
        before_bracket, _, after_bracket = tail.partition("[")
        if _has_whitespace(before_bracket) or not after_bracket.endswith("]"):
            return None
    elif _has_whitespace(tail):
        return None
    return node, status


def extract_test_outcomes(
    raw: bytes | str,
    *,
    source: str = "<log>",
) -> dict[str, str]:
    """Extract per-test outcomes (``passed`` | ``failed`` | ``skipped``) from a run.

    Supports JUnit XML (including root ``<testsuite>`` with nested ``<testsuite>``)
    as well as plain and GitHub Actions logs from ``pytest -v``, ``go test -v``,
    ``cargo test``, and ``jest``/``vitest``.
    """
    if isinstance(raw, (bytes, bytearray, memoryview)):
        decoded = bytes(raw).decode("utf-8", errors="replace")
    else:
        decoded = raw

    if decoded.startswith("\ufeff"):
        decoded = decoded[1:]

    if _is_junit_xml_text(decoded):
        return _extract_junit_outcomes(decoded)

    log = clean_log(decoded, source=source, parse_timestamps=False)
    outcomes: dict[str, str] = {}
    lead_ascii = _FLAKY_LEAD_ASCII
    js_syms = _JS_OUTCOME_SYMS
    js_pass = _JS_PASS_SYMS
    js_fail = _JS_FAIL_SYMS
    pytest_prefix_lead = _PYTEST_PREFIX_LEAD
    go_match = _GO_TEST_OUTCOME_RE.match
    js_summary_match = _JS_SUMMARY_GUARD_RE.match
    record = _record_outcome

    for ll in log.lines:
        text = ll.text
        if not text:
            continue
        c0 = text[0]

        # 1. Cargo test (anchored at col 0): "test mod::fn ... ok|FAILED|ignored"
        if c0 == "t" and text.startswith("test ") and " ... " in text:
            cargo_res = _parse_cargo_outcome(text)
            if cargo_res is not None:
                c_name, st_raw = cargo_res
                status = (
                    "passed"
                    if st_raw == "ok"
                    else ("failed" if st_raw == "FAILED" else "skipped")
                )
                record(outcomes, c_name, status)
                continue

        has_colons = "::" in text
        if not has_colons and c0 < "\x80" and c0 not in lead_ascii:
            continue

        stripped = text.strip()
        if not stripped:
            continue
        ch0 = stripped[0]

        # 2. Go test -v: "--- PASS: TestX" / "--- FAIL: TestX" / "--- SKIP: TestX"
        if ch0 == "-" and stripped.startswith("---") and ":" in stripped:
            gm = go_match(stripped)
            if gm:
                st_raw = gm.group("status")
                status = (
                    "passed"
                    if st_raw == "PASS"
                    else ("failed" if st_raw == "FAIL" else "skipped")
                )
                record(outcomes, gm.group("name").strip(), status)
                continue

        # 3. Pytest -v / xdist / short summary
        if has_colons and (
            "PASSED" in stripped
            or "FAILED" in stripped
            or "ERROR" in stripped
            or "SKIPPED" in stripped
        ):
            pv = _parse_pytest_verbose(stripped)
            if pv is not None:
                p_node, st_raw = pv
                status = (
                    "passed"
                    if st_raw == "PASSED"
                    else ("skipped" if st_raw == "SKIPPED" else "failed")
                )
                record(outcomes, p_node, status)
                continue
            if ch0 in pytest_prefix_lead:
                pp = _parse_pytest_prefix(stripped)
                if pp is not None:
                    p_node, st_raw = pp
                    status = (
                        "passed"
                        if st_raw == "PASSED"
                        else ("skipped" if st_raw == "SKIPPED" else "failed")
                    )
                    record(outcomes, p_node, status)
                    continue

        # 4. Jest / Vitest test lines: "✓ ...", "✕ ...", "× ...", "○ ...", "↓ ..."
        if ch0 in js_syms and len(stripped) >= 3 and stripped[1].isspace():
            name = _clean_js_test_name(stripped[1:])
            if not name or js_summary_match(name):
                continue
            if ch0 in js_pass:
                status = "passed"
            elif ch0 in js_fail:
                status = "failed"
            else:
                status = "skipped"
            record(outcomes, name, status)

    return outcomes


def detect_flaky_texts(
    inputs: list[tuple[str, bytes | str]],
    *,
    top: int = 20,
    min_flips: int = 1,
    include_always_failing: bool = False,
) -> FlakyReport:
    """Detect flaky tests across 2+ chronological CI logs or JUnit XML reports."""
    if len(inputs) < 2:
        raise ValueError("Flaky test detection requires at least 2 runs.")
    if min_flips < 0:
        raise ValueError("min_flips must be >= 0.")
    if top < 0:
        raise ValueError("top must be >= 0.")

    sources: list[str] = []
    per_run_outcomes: list[dict[str, str]] = []
    all_test_names: list[str] = []
    seen_names: set[str] = set()

    for src, raw in inputs:
        sources.append(src)
        outcomes = extract_test_outcomes(raw, source=src)
        per_run_outcomes.append(outcomes)
        for name in outcomes:
            if name not in seen_names:
                seen_names.add(name)
                all_test_names.append(name)

    flaky_entries: list[FlakyEntry] = []
    always_failing_entries: list[FlakyEntry] = []
    always_failing_count = 0
    hist_symbol = _HIST_SYMBOL

    for name in all_test_names:
        pass_count = 0
        fail_count = 0
        skip_count = 0
        flips = 0
        prev_eff: str | None = None

        for run_map in per_run_outcomes:
            s = run_map.get(name)
            if s == "passed":
                pass_count += 1
                if prev_eff is not None and prev_eff != "passed":
                    flips += 1
                prev_eff = "passed"
            elif s == "failed":
                fail_count += 1
                if prev_eff is not None and prev_eff != "failed":
                    flips += 1
                prev_eff = "failed"
            elif s == "skipped":
                skip_count += 1

        is_flaky = pass_count > 0 and fail_count > 0
        if is_flaky:
            if flips < min_flips:
                continue
        elif fail_count > 0 and pass_count == 0:
            always_failing_count += 1
            if not include_always_failing:
                continue
        else:
            continue

        eff_count = pass_count + fail_count
        entry = FlakyEntry(
            name=name,
            runs=eff_count + skip_count,
            pass_count=pass_count,
            fail_count=fail_count,
            skip_count=skip_count,
            flips=flips,
            flip_rate=flips / max(1, eff_count - 1),
            pass_rate=(pass_count / eff_count) if eff_count else 0.0,
            history="".join(hist_symbol[run_map.get(name)] for run_map in per_run_outcomes),
            is_flaky=is_flaky,
        )

        if is_flaky:
            flaky_entries.append(entry)
        else:
            always_failing_entries.append(entry)

    selected: list[FlakyEntry] = list(flaky_entries)
    if include_always_failing:
        selected.extend(always_failing_entries)

    selected.sort(
        key=lambda e: (
            not e.is_flaky,
            -e.flip_rate,
            -e.flips,
            -e.fail_count,
            e.name,
        )
    )
    shown = selected[:top] if top > 0 else selected

    return FlakyReport(
        sources=sources,
        total_tests=len(all_test_names),
        flaky_count=len(flaky_entries),
        always_failing_count=always_failing_count,
        entries=shown,
    )


def _style(text: str, *codes: str, enabled: bool) -> str:
    if not enabled or not codes:
        return text
    return f"{''.join(codes)}{text}{_RESET}"


def _colorize_history(history: str, *, enabled: bool) -> str:
    if not enabled:
        return history
    parts: list[str] = []
    for ch in history:
        if ch == "✓":
            parts.append(f"{_GREEN}{ch}{_RESET}")
        elif ch == "✗":
            parts.append(f"{_RED}{ch}{_RESET}")
        elif ch == "s":
            parts.append(f"{_YELLOW}{ch}{_RESET}")
        else:
            parts.append(f"{_DIM}{ch}{_RESET}")
    return "".join(parts)


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def format_flaky_text(report: FlakyReport, *, color: bool = False) -> str:
    """Render a FlakyReport as a concise single-screen terminal summary."""
    lines: list[str] = []
    if report.flaky_count > 0:
        badge = _style("▲ FLAKY TESTS", _BOLD, _RED, enabled=color)
    elif report.entries:
        badge = _style("✖ ALWAYS FAILING", _BOLD, _YELLOW, enabled=color)
    else:
        badge = _style("✔ NO FLAKY TESTS", _BOLD, _GREEN, enabled=color)

    lines.append(
        f"ci-triage flaky {badge}  "
        f"{_style(f'({len(report.sources)} runs)', _DIM, enabled=color)}"
    )
    lines.append(
        f"Tests: {report.total_tests} total | Flaky: {report.flaky_count} | "
        f"Always failing: {report.always_failing_count}"
    )
    lines.append(_style("─" * 80, _DIM, enabled=color))

    if not report.entries:
        lines.append(_style("No flaky tests detected.", _GREEN, enabled=color))
        return "\n".join(lines)

    name_w = min(40, max(16, max(len(e.name) for e in report.entries)))
    hdr = (
        f"  {'#':>2}  {'Test':<{name_w}}  {'Runs':>4}  {'P/F':>5}  "
        f"{'Flips':>5}  {'Flip%':>6}  {'Pass%':>6}  History"
    )
    lines.append(_style(hdr, _DIM, enabled=color))

    for idx, e in enumerate(report.entries, start=1):
        label = e.name if len(e.name) <= name_w else e.name[: name_w - 1] + "…"
        pf = f"{e.pass_count}/{e.fail_count}"
        flip_pct = f"{e.flip_rate * 100:.0f}%"
        pass_pct = f"{e.pass_rate * 100:.0f}%"
        flip_s = _style(
            f"{flip_pct:>6}",
            _BOLD,
            _RED if e.is_flaky else _DIM,
            enabled=color,
        )
        hist_s = _colorize_history(e.history, enabled=color)
        tag = (
            _style(" [always-fail]", _YELLOW, enabled=color)
            if not e.is_flaky
            else ""
        )
        lines.append(
            f"  {idx:>2}  {label:<{name_w}}  {e.runs:>4}  {pf:>5}  "
            f"{e.flips:>5}  {flip_s}  {pass_pct:>6}  {hist_s}{tag}"
        )

    return "\n".join(lines)


def format_flaky_json(report: FlakyReport) -> str:
    """Serialize a FlakyReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)


def format_flaky_markdown(report: FlakyReport) -> str:
    """Render a FlakyReport as GitHub PR comment / Job Summary Markdown."""
    if report.flaky_count > 0:
        icon = "⚠️ Flaky Tests Detected"
    elif report.entries:
        icon = "❌ Always-Failing Tests"
    else:
        icon = "✅ No Flaky Tests"

    out: list[str] = [
        f"### CI Flaky Test Report ({len(report.sources)} Runs) — {icon}",
        "",
        (
            f"- **Tests**: {report.total_tests} total · "
            f"**Flaky**: **{report.flaky_count}** · "
            f"**Always Failing**: {report.always_failing_count}"
        ),
    ]

    if not report.entries:
        out.append("")
        out.append("No flaky tests detected.")
        return "\n".join(out)

    out.extend(
        [
            "",
            "| # | Test | Runs | Pass / Fail | Flips | Flip Rate | Pass Rate | History |",
            "| :-: | :--- | ---: | :---: | ---: | ---: | ---: | :---: |",
        ]
    )

    for idx, e in enumerate(report.entries, start=1):
        status_note = "" if e.is_flaky else " *(always failing)*"
        out.append(
            f"| {idx} | `{_md_escape(e.name)}` | {e.runs} | "
            f"{e.pass_count} / {e.fail_count} | {e.flips} | "
            f"**{e.flip_rate * 100:.0f}%** | {e.pass_rate * 100:.0f}% | "
            f"`{e.history}`{status_note} |"
        )

    return "\n".join(out)


def format_flaky_report(
    report: FlakyReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch a FlakyReport to the requested output formatter."""
    if fmt == "text":
        return format_flaky_text(report, color=color)
    if fmt == "json":
        return format_flaky_json(report)
    if fmt == "markdown":
        return format_flaky_markdown(report)
    if fmt == "html":
        from ci_triage.formatters.html_reports_v4 import format_flaky_html

        return format_flaky_html(report)
    if fmt == "gha":
        from ci_triage.formatters.gha_annotations import format_flaky_gha

        return format_flaky_gha(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "FlakyEntry",
    "FlakyReport",
    "detect_flaky_texts",
    "extract_test_outcomes",
    "format_flaky_json",
    "format_flaky_markdown",
    "format_flaky_report",
    "format_flaky_text",
]
