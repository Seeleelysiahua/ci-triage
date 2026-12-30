"""Duration extraction engine for CI steps and test cases."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ci_triage.models import CleanedLog, TimingItem

# Pytest `--durations` line: "1.42s call     tests/test_billing.py::test_tax"
_PYTEST_DUR_RE = re.compile(
    r"^\s*(?P<val>\d+(?:\.\d+)?)s\s+(?P<phase>call|setup|teardown)\s+(?P<node>\S+)\s*$"
)

# Jest suite line: "PASS src/cart.test.ts (4.812 s)" or "FAIL src/a.test.ts (320 ms)"
_JEST_SUITE_TIMING_RE = re.compile(
    r"^\s*(?:PASS|FAIL)\s+(?P<file>[^\s]+\.(?:(?:spec|test)\.)?[cm]?[jt]sx?)\s+\((?P<val>\d+(?:\.\d+)?)\s*(?P<unit>ms|s)\)\s*$"
)
# Jest verbose test line: "  ✓ calculates discount (184 ms)"
_JEST_TEST_TIMING_RE = re.compile(
    r"^\s*[✓✔✕×]\s+(?P<name>.+?)\s+\((?P<val>\d+(?:\.\d+)?)\s*(?P<unit>ms|s)\)\s*$"
)
# Vitest file/test line: " ✓ src/lib/helper.spec.ts (6 tests) 342ms" or " × Auth > refreshes 184ms"
_VITEST_TIMING_RE = re.compile(
    r"^\s*[✓✔✕×❯]\s+(?P<name>.+?)(?:\s+\(\d+\s+tests?[^)]*\))?\s+(?P<val>\d+(?:\.\d+)?)(?P<unit>ms|s)\s*$"
)

# Cargo test with `--report-time`: "test engine::foo ... ok <1.23s>"
_CARGO_TEST_TIMING_RE = re.compile(
    r"^test\s+(?P<name>\S+)\s+\.\.\.\s+(?:ok|FAILED)\s+<(?P<val>\d+(?:\.\d+)?)(?P<unit>ms|s)>\s*$"
)

# Go test verbose timing: "--- PASS: TestOrderCheckout (0.42s)" or "--- FAIL: TestX (1.23s)"
_GO_TEST_TIMING_RE = re.compile(
    r"^\s*---\s+(?:PASS|FAIL):\s+(?P<name>\S+)\s+\((?P<val>\d+(?:\.\d+)?)(?P<unit>ms|s)\)\s*$"
)

# Docker BuildKit step header & DONE duration:
# "#12 [builder 5/6] RUN pip install ..." paired with "#12 DONE 14.3s"
_BK_STEP_HDR_RE = re.compile(r"^#(?P<id>\d+)\s+(?P<desc>\[[^\]]+\].+)$")
_BK_STAGE_IDX_RE = re.compile(r"^\[(?P<stage>[^\s\]]+)\s+\d+/\d+\]\s*(?P<rest>.+)$")
_BK_DONE_RE = re.compile(r"^#(?P<id>\d+)\s+DONE\s+(?P<val>\d+(?:\.\d+)?)s\s*$")

# ASCII characters that can start a timing line (after optional leading whitespace)
_TIMING_LEAD_ASCII = frozenset(" \t\r\n\v\f0123456789PF-")
_JS_TIMING_SYMS = frozenset("✓✔✕×❯")


def _to_ms(value: str, unit: str) -> float:
    num = float(value)
    if unit == "ms":
        return num
    if unit == "s":
        return num * 1000.0
    if unit == "m":
        return num * 60_000.0
    return num


def _normalize_buildkit_desc(desc: str) -> str:
    """Strip volatile stage step counters like `[builder 5/6]` -> `[builder]`."""
    m = _BK_STAGE_IDX_RE.match(desc.strip())
    if m:
        return f"[{m.group('stage')}] {m.group('rest').strip()}"
    return desc.strip()


def _is_junit_xml(log: CleanedLog) -> bool:
    for ll in log.lines[:5]:
        s = ll.text.lstrip()
        if not s:
            continue
        return s.startswith(("<?xml", "<testsuites", "<testsuite"))
    return False


def extract_junit_timings(xml_text: str, *, kind: str = "auto") -> list[TimingItem]:
    """Parse standard JUnit XML reports into TimingItems (zero third-party deps)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    steps: list[TimingItem] = []
    tests: list[TimingItem] = []

    if root.tag == "testsuite":
        raw_suites = [root, *root.findall(".//testsuite")]
    else:
        raw_suites = list(root.findall(".//testsuite"))
    seen_ids: set[int] = set()
    suites: list[ET.Element] = []
    for s in raw_suites:
        sid = id(s)
        if sid not in seen_ids:
            seen_ids.add(sid)
            suites.append(s)
    for suite in suites:
        suite_name = (suite.attrib.get("name") or "").strip()
        suite_time = suite.attrib.get("time")
        if suite_name and suite_time is not None:
            try:
                steps.append(
                    TimingItem(
                        name=suite_name,
                        kind="step",
                        duration_ms=max(0.0, float(suite_time) * 1000.0),
                    )
                )
            except ValueError:
                pass

        for tc in suite.findall("testcase"):
            tc_name = (tc.attrib.get("name") or "").strip()
            tc_cls = (tc.attrib.get("classname") or "").strip()
            tc_time = tc.attrib.get("time")
            if not tc_name or tc_time is None:
                continue
            try:
                dur_ms = max(0.0, float(tc_time) * 1000.0)
            except ValueError:
                continue
            full_name = f"{tc_cls}::{tc_name}" if tc_cls else tc_name
            tests.append(TimingItem(name=full_name, kind="test", duration_ms=dur_ms))

    if kind == "step":
        return steps
    if kind == "test":
        return tests
    # For JUnit XML in `auto` mode, test cases are the primary signal (include suites too in `all`)
    if kind == "auto" and tests:
        return tests
    return steps + tests


def extract_timings(log: CleanedLog, *, kind: str = "auto") -> list[TimingItem]:
    """Extract step and/or test-case durations from a CleanedLog or JUnit XML.

    Args:
        log: A ``CleanedLog`` created with ``parse_timestamps=True``.
        kind: Filter mode: ``"auto"``, ``"all"``, ``"step"``, or ``"test"``.
    """
    if _is_junit_xml(log):
        return extract_junit_timings(log.text, kind=kind)

    steps: list[TimingItem] = []
    tests: list[TimingItem] = []
    want_steps = kind != "test"
    want_tests = kind != "step"
    steps_append = steps.append
    tests_append = tests.append
    timing_cls = TimingItem

    # 1. GitHub Actions ##[group] spans with parsed timestamps
    if want_steps:
        for grp in log.groups:
            dur = grp.duration_ms
            if dur is not None and grp.name:
                steps_append(
                    timing_cls(
                        name=grp.name,
                        kind="step",
                        duration_ms=dur,
                        source_line=grp.start_line,
                        is_nested=grp.is_nested,
                    )
                )

    # 2. Framework-native step & test timings
    bk_desc_by_id: dict[str, tuple[str, int]] = {}
    bk_hdr_match = _BK_STEP_HDR_RE.match
    bk_done_match = _BK_DONE_RE.match
    pytest_match = _PYTEST_DUR_RE.match
    jest_suite_match = _JEST_SUITE_TIMING_RE.match
    jest_test_match = _JEST_TEST_TIMING_RE.match
    vitest_match = _VITEST_TIMING_RE.match
    cargo_match = _CARGO_TEST_TIMING_RE.match
    go_match = _GO_TEST_TIMING_RE.match
    lead_ascii = _TIMING_LEAD_ASCII
    js_syms = _JS_TIMING_SYMS
    to_ms = _to_ms

    for ll in log.lines:
        text = ll.text
        if not text:
            continue
        c0 = text[0]

        # Docker BuildKit step timing (anchored at column 0)
        if c0 == "#":
            if want_steps:
                if "[" in text:
                    hm = bk_hdr_match(text)
                    if hm:
                        bk_desc_by_id.setdefault(
                            hm.group("id"),
                            (_normalize_buildkit_desc(hm.group("desc")), ll.raw_line_no),
                        )
                        continue
                if "DONE" in text:
                    dm = bk_done_match(text)
                    if dm:
                        info = bk_desc_by_id.get(dm.group("id"))
                        if info is not None:
                            steps_append(
                                timing_cls(
                                    name=info[0],
                                    kind="step",
                                    duration_ms=float(dm.group("val")) * 1000.0,
                                    source_line=info[1],
                                )
                            )
            continue

        if not want_tests:
            continue

        # Cargo test timing (anchored at column 0)
        if c0 == "t":
            if text.startswith("test") and "..." in text and "s>" in text:
                cm = cargo_match(text)
                if cm:
                    tests_append(
                        timing_cls(
                            name=cm.group("name").strip(),
                            kind="test",
                            duration_ms=to_ms(cm.group("val"), cm.group("unit")),
                            source_line=ll.raw_line_no,
                        )
                    )
            continue

        if c0 < "\x80" and c0 not in lead_ascii:
            continue

        stripped = text.strip()
        if not stripped:
            continue
        ch = stripped[0]

        # Pytest `--durations`
        if "0" <= ch <= "9":
            if "s" in stripped and (
                "call" in stripped or "setup" in stripped or "teardown" in stripped
            ):
                pm = pytest_match(stripped)
                if pm:
                    phase = pm.group("phase")
                    node = pm.group("node")
                    label = node if phase == "call" else f"{node} ({phase})"
                    tests_append(
                        timing_cls(
                            name=label,
                            kind="test",
                            duration_ms=float(pm.group("val")) * 1000.0,
                            source_line=ll.raw_line_no,
                        )
                    )
            continue

        # Jest suite timing
        if ch in ("P", "F"):
            if stripped.endswith("s)") and stripped.startswith(("PASS", "FAIL")):
                jsm = jest_suite_match(stripped)
                if jsm:
                    tests_append(
                        timing_cls(
                            name=jsm.group("file").strip(),
                            kind="test",
                            duration_ms=to_ms(jsm.group("val"), jsm.group("unit")),
                            source_line=ll.raw_line_no,
                        )
                    )
            continue

        # Jest verbose test timing & Vitest timing
        if ch in js_syms:
            if ch != "❯" and stripped.endswith("s)"):
                jtm = jest_test_match(stripped)
                if jtm:
                    tests_append(
                        timing_cls(
                            name=jtm.group("name").strip(),
                            kind="test",
                            duration_ms=to_ms(jtm.group("val"), jtm.group("unit")),
                            source_line=ll.raw_line_no,
                        )
                    )
                    continue
            if stripped.endswith("s"):
                vm = vitest_match(stripped)
                if vm:
                    tests_append(
                        timing_cls(
                            name=vm.group("name").strip(),
                            kind="test",
                            duration_ms=to_ms(vm.group("val"), vm.group("unit")),
                            source_line=ll.raw_line_no,
                        )
                    )
            continue

        # Go test timing
        if ch == "-":
            if stripped.endswith("s)") and stripped.startswith("---") and ":" in stripped:
                gm = go_match(stripped)
                if gm:
                    tests_append(
                        timing_cls(
                            name=gm.group("name").strip(),
                            kind="test",
                            duration_ms=to_ms(gm.group("val"), gm.group("unit")),
                            source_line=ll.raw_line_no,
                        )
                    )

    if kind == "step":
        return steps
    if kind == "test":
        return tests
    return steps + tests
