"""Swift (`swift build`, `swift test`, `xcodebuild`, XCTest) failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# XCTest assertion failure line (emitted by `swift test` and `xcodebuild test`):
# "Sources/Tests/AuthTests.swift:42: error: -[AppTests.AuthTests testRefresh] : XCTAssertEqual failed: (\"expired\") is not equal to (\"valid\")"
# "Tests/AppTests/AuthTests.swift:42: error: AppTests.AuthTests.testRefresh : XCTAssertTrue failed"
# "<unknown>:0: error: -[AppTests.AuthTests testCrash] : failed: caught error: ..."
_XCTEST_ERR_RE = re.compile(
    r"^(?P<file>(?:<unknown>|(?:[A-Za-z]:)?[^\s:]+\.(?:swift|mm?))):(?P<line>\d+):\s+error:\s+"
    r"(?P<test>-\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_.]*)\s+:\s+(?P<msg>.+)$"
)

# Swift Testing (`@Test`, Swift 6+) failure line:
# '✘ Test "token refresh" recorded an issue at AuthTests.swift:42:12: Expectation failed: ...'
_SWIFT_TESTING_ISSUE_RE = re.compile(
    r"^[✘×]\s+Test\s+(?P<test>\"[^\"]+\"|\S+)\s+recorded an issue at\s+"
    r"(?P<file>(?:[A-Za-z]:)?[^\s:]+\.swift):(?P<line>\d+):(?P<col>\d+):\s*(?P<msg>.+)$"
)

# Swift compiler error (`swift build` / `swift test` / `swiftc` / `xcodebuild`):
# "Sources/App/Auth.swift:58:14: error: cannot find 'refreshToken' in scope"
# "/Users/runner/work/app/Sources/App/Auth.swift:12:8: fatal error: no such module 'Vapor'"
_SWIFT_COMPILE_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.swift):(?P<line>\d+)(?::(?P<col>\d+))?:\s+(?:fatal\s+)?error:\s+(?P<msg>.+)$"
)

# Objective-C compiler error (only used when xcodebuild markers are present so C/C++ CMake logs stay untouched):
_OBJC_COMPILE_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.mm?):(?P<line>\d+)(?::(?P<col>\d+))?:\s+(?:fatal\s+)?error:\s+(?P<msg>.+)$"
)

# Swift compiler note/warning/snippet continuation
_SWIFT_NOTE_RE = re.compile(
    r"^(?:[A-Za-z]:)?[^\s:]+\.(?:swift|mm?):\d+(?::\d+)?:\s+note:\s+"
)
_SWIFT_DIAG_ANY_RE = re.compile(
    r"^(?:[A-Za-z]:)?[^\s:]+\.(?:swift|mm?):\d+(?::\d+)?:\s+(?:fatal\s+)?(?:error|warning):\s+"
)
_SWIFT_SNIPPET_RE = re.compile(r"^(?:\s*\d+\s*\||\s*\||\s+\^|\s+~|\s{2,}\S)")

# XCTest lifecycle lines:
# "Test Case '-[AppTests.AuthTests testRefresh]' started."
# "Test Case '-[AppTests.AuthTests testRefresh]' failed (0.142 seconds)."
# "Test Case 'AppTests.AuthTests.testRefresh' passed (0.004 seconds)."
_XCTEST_CASE_START_RE = re.compile(r"^Test Case '(?P<test>[^']+)' started\.\s*$")
_XCTEST_CASE_FAIL_RE = re.compile(
    r"^Test Case '(?P<test>[^']+)' failed \((?P<dur>[^)]+)\)\.?\s*$"
)
_XCTEST_CASE_PASS_RE = re.compile(
    r"^Test Case '(?P<test>[^']+)' passed \((?P<dur>[^)]+)\)\.?\s*$"
)
_XCTEST_SUITE_RE = re.compile(r"^Test Suite '[^']+' (?:started|passed|failed)\b")

# Swift runtime fatalError / preconditionFailure:
# "Sources/App/Cart.swift:77: Fatal error: Index out of range"
# "Fatal error: Unexpectedly found nil while unwrapping an Optional value: file Sources/App/Cart.swift, line 77"
_SWIFT_FATAL_PREFIX_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.swift):(?P<line>\d+):\s+(?P<kind>Fatal error|Precondition failed|Assertion failed):\s*(?P<msg>.+)$"
)
_SWIFT_FATAL_SUFFIX_RE = re.compile(
    r"^(?P<kind>Fatal error|Precondition failed|Assertion failed):\s*(?P<msg>.+?):\s+file\s+(?P<file>(?:[A-Za-z]:)?[^\s,]+\.swift),\s+line\s+(?P<line>\d+)"
)

# Linker / xcodebuild fallback errors
_LD_ERR_RE = re.compile(r"^ld:\s+(?P<msg>(?:symbol\(s\) not found|library not found|framework not found|Undefined symbols).*)$")
_SWIFT_TOOL_ERR_RE = re.compile(
    r"^error:\s+(?P<msg>(?:emit-module|compile|link|build|testing|package)\b.+)$"
)

_XCODE_MARKERS = (
    "** BUILD FAILED **",
    "** TEST FAILED **",
    "xcodebuild",
    "SwiftCompile ",
    "CompileSwift ",
    "CompileSwiftSources ",
    "Building for debugging...",
    "Building for release...",
    "Compiling Swift Module",
)


def _normalize_xctest_key(test_name: str) -> str:
    """Normalize `-[Module.Class method]` and `Module.Class.method` to the same key."""
    s = test_name.strip()
    if s.startswith("-[") and s.endswith("]"):
        inner = s[2:-1].strip()
        parts = inner.split(None, 1)
        if len(parts) == 2:
            return f"{parts[0]}.{parts[1]}"
    return s


def _has_xcode_markers(log: CleanedLog) -> bool:
    for ll in log.lines:
        t = ll.text
        if any(m in t for m in _XCODE_MARKERS):
            return True
    for _ln, cmd, _grp in log.commands:
        if "xcodebuild" in cmd:
            return True
    return False


class SwiftParser(BaseParser):
    """Parser for `swift build`, `swift test`, `xcodebuild`, and XCTest failures."""

    name = "swift"
    aliases = ("xcodebuild", "xctest")
    priority = 75

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        xctest_err_match = _XCTEST_ERR_RE.match
        compile_err_match = _SWIFT_COMPILE_ERR_RE.match
        testing_issue_match = _SWIFT_TESTING_ISSUE_RE.match
        case_fail_match = _XCTEST_CASE_FAIL_RE.match
        case_start_match = _XCTEST_CASE_START_RE.match
        case_pass_match = _XCTEST_CASE_PASS_RE.match
        suite_match = _XCTEST_SUITE_RE.match
        fatal_prefix_match = _SWIFT_FATAL_PREFIX_RE.match
        fatal_suffix_match = _SWIFT_FATAL_SUFFIX_RE.match
        xcode_markers = _XCODE_MARKERS
        lead_chars = frozenset("✘×T*xSCB")
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            has_error_colon = "error:" in text
            if has_error_colon:
                if ": error: " in text:
                    if xctest_err_match(text):
                        return 1.0
                    if ".swift:" in text and compile_err_match(text):
                        return 0.95
                if ": fatal error: " in text and ".swift:" in text and compile_err_match(text):
                    return 0.95
            ch = text[0]
            if ch in lead_chars:
                if ch == "✘" or ch == "×":
                    if text.startswith(("✘ Test ", "× Test ")) and testing_issue_match(text):
                        return 1.0
                elif ch == "T":
                    if text.startswith("Test Case '"):
                        if case_fail_match(text):
                            return 0.95
                        if score < 0.75 and (case_start_match(text) or case_pass_match(text)):
                            score = 0.75
                        continue
                    if score < 0.8 and text.startswith("Test Suite '") and suite_match(text):
                        score = 0.8
                        continue
                elif score < 0.85 or has_error_colon:
                    if text.startswith(xcode_markers):
                        if score < 0.85:
                            score = 0.85
                        continue
            if has_error_colon and score < 0.9 and "Fatal error:" in text and ".swift" in text:
                if fatal_prefix_match(text) or fatal_suffix_match(text):
                    score = 0.9

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:swift|swiftc|xcodebuild|xctest)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        xcode_mode = _has_xcode_markers(log)

        items: list[FailureItem] = []
        seen_xctest_keys: set[str] = set()
        seen_compile_non_annotated: set[tuple[str, int, int | None]] = set()

        # Pre-scan non-annotated compiler errors to skip GHA ##[error] echoes
        for ll in lines:
            if ll.annotation == "error":
                continue
            text = ll.text
            if ": error: " in text or ": fatal error: " in text:
                if _XCTEST_ERR_RE.match(text):
                    continue
                cm = _SWIFT_COMPILE_ERR_RE.match(text) or (
                    _OBJC_COMPILE_ERR_RE.match(text) if xcode_mode else None
                )
                if cm:
                    seen_compile_non_annotated.add(
                        (
                            cm.group("file").strip(),
                            int(cm.group("line")),
                            int(cm.group("col")) if cm.group("col") else None,
                        )
                    )

        # Track active XCTest case output to enrich `Test Case '...' failed` crashes
        active_test: str | None = None
        active_test_lines: list[LogLine] = []

        i = 0
        while i < n:
            ll = lines[i]
            text = ll.text

            # Track XCTest case start/pass boundaries
            if text.startswith("Test Case '"):
                sm = _XCTEST_CASE_START_RE.match(text)
                if sm:
                    active_test = sm.group("test").strip()
                    active_test_lines = [ll]
                    i += 1
                    continue

                pm = _XCTEST_CASE_PASS_RE.match(text)
                if pm:
                    active_test = None
                    active_test_lines = []
                    i += 1
                    continue

                fm = _XCTEST_CASE_FAIL_RE.match(text)
                if fm:
                    tname = fm.group("test").strip()
                    tkey = _normalize_xctest_key(tname)
                    if tkey not in seen_xctest_keys:
                        seen_xctest_keys.add(tkey)
                        item = self._build_case_failure(
                            log,
                            tname=tname,
                            fail_line=ll,
                            captured=(
                                active_test_lines
                                if active_test and _normalize_xctest_key(active_test) == tkey
                                else []
                            ),
                            max_context=max_context,
                        )
                        items.append(item)
                    active_test = None
                    active_test_lines = []
                    i += 1
                    continue

            # 1. XCTest assertion error line (check BEFORE compiler error regex!)
            if ": error: " in text:
                xm = _XCTEST_ERR_RE.match(text)
                if xm:
                    fpath = xm.group("file").strip()
                    lineno = int(xm.group("line"))
                    tname = xm.group("test").strip()
                    msg = xm.group("msg").strip()
                    seen_xctest_keys.add(_normalize_xctest_key(tname))

                    loc = (
                        Location(file=fpath, line=lineno)
                        if fpath != "<unknown>" and lineno > 0
                        else None
                    )
                    ctx_lines = [text]
                    end_line = ll.raw_line_no

                    # Capture any immediately following indented continuation lines
                    j = i + 1
                    while j < n and lines[j].text.startswith(("  ", "\t")):
                        if _XCTEST_ERR_RE.match(lines[j].text):
                            break
                        ctx_lines.append(lines[j].text)
                        end_line = lines[j].raw_line_no
                        j += 1

                    items.append(
                        FailureItem(
                            framework=self.name,
                            target=tname,
                            message=msg,
                            location=loc,
                            error_type="XCTestFailure",
                            step=log.step_for_line(ll.raw_line_no),
                            command=log.command_for_line(ll.raw_line_no),
                            context=fold_context(ctx_lines, max_lines=max_context),
                            raw_line_start=ll.raw_line_no,
                            raw_line_end=end_line,
                        )
                    )
                    if active_test is not None:
                        active_test_lines.append(ll)
                    i = j
                    continue

            # 2. Swift Testing (`@Test`) recorded issue
            if text.startswith(("✘ Test ", "× Test ")):
                stm = _SWIFT_TESTING_ISSUE_RE.match(text)
                if stm:
                    tname = stm.group("test").strip().strip('"')
                    loc = Location(
                        file=stm.group("file").strip(),
                        line=int(stm.group("line")),
                        column=int(stm.group("col")),
                    )
                    items.append(
                        FailureItem(
                            framework=self.name,
                            target=tname,
                            message=stm.group("msg").strip(),
                            location=loc,
                            error_type="SwiftTestingFailure",
                            step=log.step_for_line(ll.raw_line_no),
                            command=log.command_for_line(ll.raw_line_no),
                            context=fold_context([text], max_lines=max_context),
                            raw_line_start=ll.raw_line_no,
                            raw_line_end=ll.raw_line_no,
                        )
                    )
                    i += 1
                    continue

            # 3. Swift / Obj-C compiler error
            if (": error: " in text or ": fatal error: " in text) and (
                ".swift:" in text or (xcode_mode and (".m:" in text or ".mm:" in text))
            ):
                cm = _SWIFT_COMPILE_ERR_RE.match(text) or (
                    _OBJC_COMPILE_ERR_RE.match(text) if xcode_mode else None
                )
                if cm:
                    fpath = cm.group("file").strip()
                    lineno = int(cm.group("line"))
                    col = int(cm.group("col")) if cm.group("col") else None
                    msg = cm.group("msg").strip()

                    if ll.annotation == "error" and (fpath, lineno, col) in seen_compile_non_annotated:
                        i += 1
                        continue

                    start_line = ll.raw_line_no
                    end_line = start_line
                    ctx_lines = [text]
                    j = i + 1
                    while j < n and len(ctx_lines) < 20:
                        nt = lines[j].text
                        if not nt.strip():
                            break
                        if _SWIFT_DIAG_ANY_RE.match(nt) or _XCTEST_ERR_RE.match(nt):
                            break
                        if _SWIFT_NOTE_RE.match(nt) or _SWIFT_SNIPPET_RE.match(nt):
                            ctx_lines.append(nt)
                            end_line = lines[j].raw_line_no
                            j += 1
                            continue
                        break

                    loc = Location(file=fpath, line=lineno, column=col)
                    items.append(
                        FailureItem(
                            framework=self.name,
                            target=loc.format(),
                            message=msg,
                            location=loc,
                            error_type="SwiftCompileError",
                            step=log.step_for_line(start_line),
                            command=log.command_for_line(start_line),
                            context=fold_context(ctx_lines, max_lines=max_context),
                            raw_line_start=start_line,
                            raw_line_end=end_line,
                        )
                    )
                    i = j
                    continue

            if active_test is not None:
                active_test_lines.append(ll)
            i += 1

        if items:
            return items

        # Fallback: capture standalone Swift runtime fatal errors or linker/build failures
        return self._parse_fallbacks(log, max_context=max_context)

    def _build_case_failure(
        self,
        log: CleanedLog,
        *,
        tname: str,
        fail_line: LogLine,
        captured: list[LogLine],
        max_context: int,
    ) -> FailureItem:
        loc: Location | None = None
        msg = "XCTest case failed"
        err_type = "XCTestFailure"

        for cl in captured:
            ct = cl.text.strip()
            fp = _SWIFT_FATAL_PREFIX_RE.match(ct)
            if fp:
                loc = Location(file=fp.group("file").strip(), line=int(fp.group("line")))
                msg = f"{fp.group('kind')}: {fp.group('msg').strip()}"
                err_type = "SwiftFatalError"
                break
            fs = _SWIFT_FATAL_SUFFIX_RE.match(ct)
            if fs:
                loc = Location(file=fs.group("file").strip(), line=int(fs.group("line")))
                msg = f"{fs.group('kind')}: {fs.group('msg').strip()}"
                err_type = "SwiftFatalError"
                break

        ctx_raw = [c.text for c in captured if c.text.strip()]
        ctx_raw.append(fail_line.text)
        start_line = captured[0].raw_line_no if captured else fail_line.raw_line_no

        return FailureItem(
            framework=self.name,
            target=tname,
            message=msg,
            location=loc,
            error_type=err_type,
            step=log.step_for_line(start_line),
            command=log.command_for_line(start_line),
            context=fold_context(ctx_raw, max_lines=max_context),
            raw_line_start=start_line,
            raw_line_end=fail_line.raw_line_no,
        )

    def _parse_fallbacks(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        items: list[FailureItem] = []
        for ll in log.lines:
            text = ll.text
            fp = _SWIFT_FATAL_PREFIX_RE.match(text)
            if fp:
                loc = Location(file=fp.group("file").strip(), line=int(fp.group("line")))
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=loc.format(),
                        message=f"{fp.group('kind')}: {fp.group('msg').strip()}",
                        location=loc,
                        error_type="SwiftFatalError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([text], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            fs = _SWIFT_FATAL_SUFFIX_RE.match(text)
            if fs:
                loc = Location(file=fs.group("file").strip(), line=int(fs.group("line")))
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=loc.format(),
                        message=f"{fs.group('kind')}: {fs.group('msg').strip()}",
                        location=loc,
                        error_type="SwiftFatalError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([text], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            lm = _LD_ERR_RE.match(text)
            if lm:
                items.append(
                    FailureItem(
                        framework=self.name,
                        target="ld",
                        message=lm.group("msg").strip(),
                        error_type="SwiftLinkerError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([text], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            tm = _SWIFT_TOOL_ERR_RE.match(text)
            if tm:
                items.append(
                    FailureItem(
                        framework=self.name,
                        target="swift",
                        message=tm.group("msg").strip(),
                        error_type="SwiftBuildError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([text], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )

        return items
