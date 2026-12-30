"""Jest and Vitest failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# Jest suite header: "FAIL src/cart.test.ts" or "FAIL src/cart.test.ts (12.34 s)"
_JEST_FAIL_SUITE_RE = re.compile(
    r"^\s*FAIL\s+(?P<file>[^\s>][^\s]*\.(?:(?:spec|test)\.)?[cm]?[jt]sx?)(?:\s+\([^)]+\))?\s*$"
)
# Jest individual failure block: "  ● CartSummary › calculates discount" or "  ● Test suite failed to run"
_JEST_BULLET_RE = re.compile(r"^\s*●\s+(?P<name>.+?)\s*$")
# Jest summary lines
_JEST_SUMMARY_RE = re.compile(r"^\s*Test Suites:\s+.*(?:failed|passed)")

# Vitest failure block header:
# " FAIL  src/auth/service.test.ts > AuthService > refreshes expired token"
_VITEST_FAIL_BLOCK_RE = re.compile(
    r"^\s*FAIL\s+(?P<file>[^\s]+\.[cm]?[jt]sx?)\s+>\s+(?P<test>.+?)\s*$"
)
_VITEST_SECTION_RE = re.compile(r"^[⎯─=-]{3,}\s*Failed (?:Tests|Suites)\s+\d+")
_VITEST_DIVIDER_RE = re.compile(r"^[⎯─]{6,}$")

# Stack trace frames:
# Jest/Node: "at Object.<anonymous> (src/cart.test.ts:48:19)" or "at src/utils/pricing.ts:22:11"
_NODE_STACK_PAREN_RE = re.compile(
    r"^\s*at\s+(?:(?P<func>[^\s(]+(?:\s+[^\s(]+)?)\s+)?\((?P<file>[^()]+):(?P<line>\d+):(?P<col>\d+)\)\s*$"
)
_NODE_STACK_BARE_RE = re.compile(
    r"^\s*at\s+(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.[cm]?[jt]sx?):(?P<line>\d+):(?P<col>\d+)\s*$"
)
# Vitest stack frame: " ❯ src/auth/service.test.ts:63:22" or " ❯ AuthService.refresh src/auth/service.ts:41:11"
_VITEST_STACK_RE = re.compile(
    r"^\s*❯\s+(?:(?P<func>[^\s]+)\s+)?(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.[cm]?[jt]sx?):(?P<line>\d+):(?P<col>\d+)\s*$"
)

# Error message lines
_JS_ERROR_RE = re.compile(
    r"^\s*(?P<exc>(?:[A-Z][A-Za-z0-9_]*)?(?:Error|Exception)):\s*(?P<msg>.+)$"
)
_EXPECT_RE = re.compile(r"^\s*expect\([^)]*\)\.[A-Za-z0-9_]+\([^)]*\).*$")
_STOP_SUMMARY_RE = re.compile(
    r"^\s*(?:Test Suites:|Tests:|Snapshots:|Time:|Ran all test suites|Test Files\s+\d+|Start at|Duration\s+\d|PASS\s+)"
)

_LIB_HINTS = (
    "node_modules/",
    "node_modules\\",
    "node:internal/",
    "(internal/",
    "jest-circus",
    "jest-runner",
    "@vitest/",
)


def _is_lib_frame(path: str) -> bool:
    return any(hint in path for hint in _LIB_HINTS)


def _extract_js_location(
    lines: list[LogLine],
    fallback_file: str | None = None,
) -> Location | None:
    """Pick the first (closest-to-failure) non-library JS/TS stack frame."""
    all_locs: list[Location] = []
    user_locs: list[Location] = []

    for ll in lines:
        text = ll.text
        m = _VITEST_STACK_RE.match(text) or _NODE_STACK_PAREN_RE.match(text) or _NODE_STACK_BARE_RE.match(text)
        if not m:
            continue
        fpath = m.group("file").strip()
        lineno = int(m.group("line"))
        col = int(m.group("col"))
        func = m.groupdict().get("func")
        if func:
            func = func.strip()
        loc = Location(file=fpath, line=lineno, column=col, function=func)
        all_locs.append(loc)
        if not _is_lib_frame(fpath):
            user_locs.append(loc)

    if user_locs:
        return user_locs[0]
    if all_locs:
        return all_locs[0]
    if fallback_file:
        return Location(file=fallback_file)
    return None


def _extract_js_error(lines: list[LogLine]) -> tuple[str | None, str]:
    """Extract error type and concise message from a Jest/Vitest failure block."""
    expect_line: str | None = None
    expected_val: str | None = None
    received_val: str | None = None

    for ll in lines:
        stripped = ll.text.strip()
        if not stripped:
            continue
        em = _JS_ERROR_RE.match(stripped)
        if em:
            return em.group("exc"), em.group("msg").strip()
        if expect_line is None and _EXPECT_RE.match(stripped):
            expect_line = stripped
        elif stripped.startswith("Expected:") and expected_val is None:
            expected_val = stripped
        elif stripped.startswith("Received:") and received_val is None:
            received_val = stripped

    if expect_line:
        detail_parts = [expect_line]
        if expected_val and received_val:
            detail_parts.append(f"({expected_val} / {received_val})")
        return "AssertionError", " ".join(detail_parts)

    for ll in lines:
        stripped = ll.text.strip()
        if stripped and not stripped.startswith(("at ", "❯", ">", "|")):
            return "TestFailure", stripped

    return "TestFailure", "Test failed"


class JestParser(BaseParser):
    """Parser for Jest and Vitest test suite failures."""

    name = "jest"
    aliases = ("vitest",)
    priority = 90

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        bullet_match = _JEST_BULLET_RE.match
        vitest_fail_match = _VITEST_FAIL_BLOCK_RE.match
        vitest_section_match = _VITEST_SECTION_RE.match
        jest_fail_suite_match = _JEST_FAIL_SUITE_RE.match
        jest_summary_match = _JEST_SUMMARY_RE.match
        lead_chars = frozenset("●FT⎯─=- \t\r\n\v\f")
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            ch = text[0]
            if ch in lead_chars or ch > "\x7f":
                if "●" in text and bullet_match(text):
                    return 1.0
                if "FAIL" in text:
                    if ">" in text and vitest_fail_match(text):
                        return 1.0
                    if jest_fail_suite_match(text):
                        if score < 0.9:
                            score = 0.9
                        continue
                if ch in "⎯─=-" and "Failed " in text and vitest_section_match(text):
                    return 1.0
                if score < 0.85 and "Test " in text and (
                    ("Test Suites:" in text and jest_summary_match(text))
                    or (
                        "Test Files" in text
                        and text.lstrip().startswith("Test Files")
                        and ("failed" in text or "passed" in text)
                    )
                ):
                    if score < 0.8:
                        score = 0.8
                    continue
            if score < 0.85 and "expect(received)" in text:
                score = 0.85

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:jest|vitest)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def _is_vitest_log(self, log: CleanedLog) -> bool:
        for ll in log.lines:
            t = ll.text
            if _VITEST_FAIL_BLOCK_RE.match(t) or _VITEST_SECTION_RE.match(t):
                return True
            if t.lstrip().startswith("RUN  v") and "vitest" in log.text.lower():
                return True
        for _ln, cmd, _grp in log.commands:
            if "vitest" in cmd.lower():
                return True
        return False

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        if self._is_vitest_log(log):
            items = self._parse_vitest(log, max_context=max_context)
            if items:
                return items
        return self._parse_jest(log, max_context=max_context)

    def _parse_jest(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        failures: list[FailureItem] = []

        current_suite: str | None = None
        i = 0
        while i < n:
            text = lines[i].text
            sm = _JEST_FAIL_SUITE_RE.match(text)
            if sm:
                current_suite = sm.group("file").strip()
                i += 1
                continue

            if text.lstrip().startswith("PASS "):
                current_suite = None
                i += 1
                continue

            bm = _JEST_BULLET_RE.match(text)
            if not bm:
                i += 1
                continue

            test_name = bm.group("name").strip()
            start_line = lines[i].raw_line_no
            end_line = start_line
            i += 1

            block: list[LogLine] = []
            while i < n:
                cur = lines[i]
                ctext = cur.text
                if (
                    _JEST_BULLET_RE.match(ctext)
                    or _JEST_FAIL_SUITE_RE.match(ctext)
                    or _STOP_SUMMARY_RE.match(ctext)
                    or ctext.startswith("Summary of all failing tests")
                ):
                    break
                block.append(cur)
                end_line = cur.raw_line_no
                i += 1

            loc = _extract_js_location(block, fallback_file=current_suite)
            err_type, msg = _extract_js_error(block)
            target = f"{current_suite} › {test_name}" if current_suite else test_name
            ctx_raw = [b.text for b in block if b.text.strip()]
            failures.append(
                FailureItem(
                    framework="jest",
                    target=target,
                    message=msg,
                    location=loc,
                    error_type=err_type,
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_raw, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        return failures

    def _parse_vitest(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        failures: list[FailureItem] = []

        i = 0
        while i < n:
            vm = _VITEST_FAIL_BLOCK_RE.match(lines[i].text)
            if not vm:
                i += 1
                continue

            suite_file = vm.group("file").strip()
            test_path = vm.group("test").strip()
            start_line = lines[i].raw_line_no
            end_line = start_line
            i += 1

            block: list[LogLine] = []
            while i < n:
                cur = lines[i]
                ctext = cur.text
                if (
                    _VITEST_FAIL_BLOCK_RE.match(ctext)
                    or _VITEST_DIVIDER_RE.match(ctext.strip())
                    or _STOP_SUMMARY_RE.match(ctext)
                ):
                    break
                block.append(cur)
                end_line = cur.raw_line_no
                i += 1

            loc = _extract_js_location(block, fallback_file=suite_file)
            err_type, msg = _extract_js_error(block)
            target = f"{suite_file} > {test_path}"
            ctx_raw = [b.text for b in block if b.text.strip()]
            failures.append(
                FailureItem(
                    framework="vitest",
                    target=target,
                    message=msg,
                    location=loc,
                    error_type=err_type,
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_raw, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        return failures
