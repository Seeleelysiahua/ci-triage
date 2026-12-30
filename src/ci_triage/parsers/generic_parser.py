"""Generic fallback failure parser for unrecognized build and test frameworks."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# File:line(:col) compiler/tool error: "src/core/parser.cpp:142:18: error: ..."
_FILE_LOC_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.[A-Za-z0-9_+]+):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?:fatal\s+)?(?:error|FAIL|panic):\s*(?P<msg>.+)$",
    re.IGNORECASE,
)
# CMake error: "CMake Error at CMakeLists.txt:42 (find_package):"
_CMAKE_ERR_RE = re.compile(
    r"^CMake Error at (?P<file>(?:[A-Za-z]:)?[^\s:]+):(?P<line>\d+)(?:\s*\((?P<func>[^)]+)\))?:?\s*(?P<msg>.*)$"
)
# Make error: "make[2]: *** [CMakeFiles/app.dir/build.make:76: src/a.o] Error 1"
_MAKE_ERR_RE = re.compile(r"^make(?:\[\d+\])?:\s+\*\*\*\s+\[(?P<target>[^\]]+)\]\s+(?P<msg>.+)$")
# General structured error/fatal/panic/exception line
_GENERIC_ERR_RE = re.compile(
    r"^(?:\[?(?:ERROR|FATAL|CRITICAL)\]?[:\s]+|fatal:\s+|panic:\s+|Unhandled\s+\w*Exception:\s+|(?:[A-Z][A-Za-z0-9_.]*(?:Error|Exception)):\s+)(?P<msg>.+)$"
)
# Non-zero exit code lines
_NONZERO_EXIT_RE = re.compile(
    r"(?:Process completed with exit code|Command failed with exit code|exited with (?:code|status)|returned non-zero exit status)\s+([1-9]\d*)",
    re.IGNORECASE,
)
# Loose file:line extractor for enriching context
_ANY_FILE_LINE_RE = re.compile(
    r"(?<![A-Za-z0-9_./\\-])(?P<file>(?:[A-Za-z]:)?[A-Za-z0-9_./\\-]*[/\\][A-Za-z0-9_.-]+\.[A-Za-z0-9_+]+):(?P<line>\d+)(?::(?P<col>\d+))?"
)
# False-positive suppression (e.g., "0 errors", "no errors", "exit code 0")
_BENIGN_RE = re.compile(
    r"(?:\b0\s+errors?\b|\bno\s+errors?\b|\bexit code\s+0\b|\b0\s+failed\b)",
    re.IGNORECASE,
)
_GENERIC_ERR_PREFIXES = (
    "ERROR",
    "FATAL",
    "CRITICAL",
    "[ERROR",
    "[FATAL",
    "[CRITICAL",
    "fatal:",
    "panic:",
    "Unhandled",
)


def _extract_location_from_window(lines: list[LogLine]) -> Location | None:
    for ll in lines:
        m = _FILE_LOC_ERR_RE.match(ll.text)
        if m:
            return Location(
                file=m.group("file").strip(),
                line=int(m.group("line")),
                column=int(m.group("col")) if m.group("col") else None,
            )
        cm = _CMAKE_ERR_RE.match(ll.text)
        if cm:
            return Location(
                file=cm.group("file").strip(),
                line=int(cm.group("line")),
                function=cm.group("func"),
            )
        am = _ANY_FILE_LINE_RE.search(ll.text)
        if am:
            return Location(
                file=am.group("file").strip(),
                line=int(am.group("line")),
                column=int(am.group("col")) if am.group("col") else None,
            )
    return None


_GENERIC_COLON_LEAD_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ[fpCm \t\r\n\v\f")
_GENERIC_NOCOLON_LEAD_CHARS = frozenset("EFC[ \t\r\n\v\f")


class GenericParser(BaseParser):
    """Heuristic fallback parser for unknown build/test frameworks."""

    name = "generic"
    priority = 10
    is_fallback = True

    def detect(self, log: CleanedLog) -> float:
        colon_lead = _GENERIC_COLON_LEAD_CHARS
        nocolon_lead = _GENERIC_NOCOLON_LEAD_CHARS
        for ll in log.lines:
            raw = ll.text
            if not raw:
                continue
            if ll.annotation == "error":
                text = raw.strip()
                if text and not _BENIGN_RE.search(text):
                    return 0.8
                continue

            has_colon = ":" in raw
            c0 = raw[0]
            if not has_colon:
                if c0 not in nocolon_lead and c0.isascii() and "x" not in raw and "X" not in raw:
                    continue
            elif (
                c0 not in colon_lead
                and c0.isascii()
                and "x" not in raw
                and "X" not in raw
                and raw.count(":") < 3
            ):
                continue

            low = raw.lower()
            if not (
                "error" in low
                or "fail" in low
                or "exit" in low
                or "fatal" in low
                or "panic" in low
                or "exception" in low
                or "critical" in low
                or "***" in low
            ):
                continue

            text = raw.strip()
            if not text or _BENIGN_RE.search(text):
                continue

            if (
                (has_colon and "." in text and _FILE_LOC_ERR_RE.match(text))
                or (has_colon and text.startswith("CMake Error at ") and _CMAKE_ERR_RE.match(text))
                or (has_colon and text.startswith("make") and "***" in text and _MAKE_ERR_RE.match(text))
                or ("exit" in low and _NONZERO_EXIT_RE.search(text))
                or (
                    (
                        text.startswith(_GENERIC_ERR_PREFIXES)
                        or (has_colon and ("Error:" in text or "Exception:" in text))
                    )
                    and _GENERIC_ERR_RE.match(text)
                )
            ):
                return 0.6
        return 0.0

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        specific_hits: list[tuple[int, str, str | None, str, Location | None]] = []
        wrapper_hits: list[tuple[int, str, str | None]] = []

        for idx, ll in enumerate(lines):
            text = ll.text.strip()
            if not text or _BENIGN_RE.search(text):
                continue

            fm = _FILE_LOC_ERR_RE.match(text)
            if fm:
                loc = Location(
                    file=fm.group("file").strip(),
                    line=int(fm.group("line")),
                    column=int(fm.group("col")) if fm.group("col") else None,
                )
                specific_hits.append(
                    (idx, "BuildError", None, fm.group("msg").strip(), loc)
                )
                continue

            cm = _CMAKE_ERR_RE.match(text)
            if cm:
                loc = Location(
                    file=cm.group("file").strip(),
                    line=int(cm.group("line")),
                    function=cm.group("func"),
                )
                msg = cm.group("msg").strip()
                if not msg and idx + 1 < n:
                    msg = lines[idx + 1].text.strip()
                specific_hits.append(
                    (idx, "CMakeError", None, msg or text, loc)
                )
                continue

            mm = _MAKE_ERR_RE.match(text)
            if mm:
                specific_hits.append(
                    (idx, "MakeError", None, f"[{mm.group('target')}] {mm.group('msg').strip()}", None)
                )
                continue

            gm = _GENERIC_ERR_RE.match(text)
            if gm:
                specific_hits.append(
                    (idx, "Error", None, gm.group("msg").strip(), None)
                )
                continue

            xm = _NONZERO_EXIT_RE.search(text)
            if xm:
                wrapper_hits.append((idx, text, f"exit_code={xm.group(1)}"))
                continue

            if ll.annotation == "error":
                wrapper_hits.append((idx, text, None))

        failures: list[FailureItem] = []

        if specific_hits:
            # Cluster closely adjacent hits (within 2 lines) to avoid splitting one diagnostic
            clustered: list[list[tuple[int, str, str | None, str, Location | None]]] = []
            for hit in specific_hits:
                if clustered and hit[0] - clustered[-1][-1][0] <= 2:
                    clustered[-1].append(hit)
                else:
                    clustered.append([hit])

            for cluster in clustered:
                lead_idx, err_type, err_code, msg, loc = cluster[0]
                end_idx = cluster[-1][0]
                win_start = max(0, lead_idx - 2)
                win_end = min(n, end_idx + 4)
                window = lines[win_start:win_end]

                if loc is None:
                    loc = _extract_location_from_window(window)

                raw_start = lines[lead_idx].raw_line_no
                raw_end = lines[end_idx].raw_line_no
                step = log.step_for_line(raw_start)
                cmd = log.command_for_line(raw_start)
                target = loc.format() if loc else (step or cmd or "build failure")
                ctx = fold_context(
                    [w.text for w in window if w.text.strip()],
                    max_lines=max_context,
                )
                failures.append(
                    FailureItem(
                        framework=self.name,
                        target=target,
                        message=msg,
                        location=loc,
                        error_type=err_type,
                        error_code=err_code,
                        step=step,
                        command=cmd,
                        context=ctx,
                        raw_line_start=raw_start,
                        raw_line_end=raw_end,
                    )
                )
            return failures

        # Fallback to exit-code / GHA ##[error] annotations if no specific diagnostic was found
        if wrapper_hits:
            idx, msg, err_code = wrapper_hits[-1]
            win_start = max(0, idx - max(max_context, 6))
            window = lines[win_start : idx + 1]
            loc = _extract_location_from_window(window)
            raw_line = lines[idx].raw_line_no
            step = log.step_for_line(raw_line)
            cmd = log.command_for_line(raw_line)
            target = step or cmd or (loc.format() if loc else "process failure")
            ctx = fold_context(
                [w.text for w in window if w.text.strip()],
                max_lines=max_context,
            )
            failures.append(
                FailureItem(
                    framework=self.name,
                    target=target,
                    message=msg,
                    location=loc,
                    error_type="ProcessError",
                    error_code=err_code,
                    step=step,
                    command=cmd,
                    context=ctx,
                    raw_line_start=raw_line,
                    raw_line_end=raw_line,
                )
            )

        return failures
