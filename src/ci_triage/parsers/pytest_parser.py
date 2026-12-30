"""Pytest failure and collection error parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

_SESSION_RE = re.compile(r"^={3,}\s+test session starts\s+={3,}$")
_SECTION_RE = re.compile(r"^={3,}\s+(.+?)\s+={3,}$")
_BLOCK_HEADER_RE = re.compile(r"^_{3,}\s+(.+?)\s+_{3,}$")
_DIVIDER_RE = re.compile(r"^(?:[_-]\s*){5,}$")
_CAPTURED_RE = re.compile(r"^-{3,}\s+Captured\s+(?:stdout|stderr|log|teardown)\b")

# Pytest frame: "src/app/service.py:142: in process_order" or "tests/test_x.py:58: AssertionError"
_PYTEST_FRAME_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.py):(?P<line>\d+):\s*(?:in\s+(?P<func>[^\s]+)|(?P<exc>[A-Za-z_][A-Za-z0-9_.]*))?"
)
# Standard Python traceback frame: '  File "src/app.py", line 42, in func'
_STD_TB_FRAME_RE = re.compile(
    r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[^\s]+))?'
)
# Error lines prefixed with pytest's "E   "
_E_LINE_RE = re.compile(r"^E\s+(.*)$")
_EXC_LINE_RE = re.compile(
    r"^(?P<exc>(?:[A-Za-z_][A-Za-z0-9_]*\.)*[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Failure|Warning|Exit))(?::\s*(?P<msg>.*))?$"
)
# Short summary lines:
# "FAILED tests/test_a.py::TestA::test_foo - AssertionError: msg"
# "ERROR tests/test_b.py - ImportError: msg"
_SHORT_SUMMARY_RE = re.compile(
    r"^(?P<kind>FAILED|ERROR)\s+(?P<node>\S+?)(?:\s+-\s+(?P<detail>.+))?$"
)
# --tb=line style: "tests/test_a.py:42: AssertionError: expected 1 == 2"
_TB_LINE_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.py):(?P<line>\d+):\s+(?P<exc>[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Failure|Exit))(?::\s*(?P<msg>.*))?$"
)
_SUMMARY_COUNT_RE = re.compile(
    r"\b(?P<count>\d+)\s+(?P<kind>failed|passed|errors?|skipped|xfailed|xpassed)\b"
)
_SUMMARY_TIME_RE = re.compile(r"\bin\s+\d+(?:\.\d+)?s\b")


def _parse_summary_footer(text: str) -> dict[str, int] | None:
    """Linear-time parser for pytest summary footer lines like `=== 5 passed in 0.12s ===`."""
    if not (text.startswith("===") and text.endswith("===")):
        return None
    inner = text.strip("=")
    if not inner or "=" in inner:
        return None
    if not _SUMMARY_TIME_RE.search(inner):
        return None
    counts: dict[str, int] = {}
    for m in _SUMMARY_COUNT_RE.finditer(inner):
        kind = m.group("kind")
        if kind == "error":
            kind = "errors"
        counts[kind] = counts.get(kind, 0) + int(m.group("count"))
    return counts if counts else None
_LIBRARY_PATH_HINTS = (
    "site-packages",
    "dist-packages",
    "_pytest/",
    "_pytest\\",
    "pluggy/",
    "pluggy\\",
    "/usr/lib/python",
    "/usr/local/lib/python",
)


def _is_library_path(path: str) -> bool:
    return any(hint in path for hint in _LIBRARY_PATH_HINTS)


def _extract_location(lines: list[LogLine]) -> tuple[Location | None, str | None]:
    """Extract best root-cause Location and optional terminal exception name."""
    all_frames: list[Location] = []
    user_frames: list[Location] = []
    terminal_exc: str | None = None

    for ll in lines:
        text = ll.text
        m = _PYTEST_FRAME_RE.match(text)
        if m:
            fpath = m.group("file")
            lineno = int(m.group("line"))
            func = m.group("func")
            exc = m.group("exc")
            if exc:
                terminal_exc = exc
            loc = Location(file=fpath, line=lineno, function=func)
            all_frames.append(loc)
            if not _is_library_path(fpath):
                user_frames.append(loc)
            continue

        m2 = _STD_TB_FRAME_RE.match(text)
        if m2:
            fpath = m2.group("file")
            lineno = int(m2.group("line"))
            func = m2.group("func")
            loc = Location(file=fpath, line=lineno, function=func)
            all_frames.append(loc)
            if not _is_library_path(fpath):
                user_frames.append(loc)

    if user_frames:
        return user_frames[-1], terminal_exc
    if all_frames:
        return all_frames[-1], terminal_exc
    return None, terminal_exc


def _extract_error_and_message(
    lines: list[LogLine],
    terminal_exc: str | None,
) -> tuple[str | None, str]:
    """Extract exception type and concise core error message from a pytest block."""
    e_payloads: list[str] = []
    for ll in lines:
        m = _E_LINE_RE.match(ll.text)
        if m:
            payload = m.group(1).strip()
            if payload:
                e_payloads.append(payload)

    error_type: str | None = terminal_exc
    message = ""

    # 1. Look for explicit `E   SomeError: message` lines (prefer last exception if chained)
    exc_matches: list[tuple[str, str]] = []
    for payload in e_payloads:
        em = _EXC_LINE_RE.match(payload)
        if em:
            exc_matches.append((em.group("exc"), (em.group("msg") or "").strip()))

    if exc_matches:
        exc_name, exc_msg = exc_matches[-1]
        error_type = exc_name
        message = exc_msg or exc_name
        return error_type, message

    # 2. Otherwise use the primary `E   ` assertion expression (e.g. `assert 500 == 200`)
    if e_payloads:
        for payload in e_payloads:
            if not payload.startswith(("+", "-", "?", "where ", "Full diff")):
                message = payload
                break
        if not message:
            message = e_payloads[0]
        return error_type, message

    # 3. Fallback for collection/native tracebacks without `E   ` prefix
    for ll in reversed(lines):
        stripped = ll.text.strip()
        if not stripped:
            continue
        em = _EXC_LINE_RE.match(stripped)
        if em:
            error_type = em.group("exc")
            message = (em.group("msg") or "").strip() or error_type
            return error_type, message

    # 4. Last non-empty line fallback
    for ll in reversed(lines):
        stripped = ll.text.strip()
        if stripped and not _DIVIDER_RE.match(stripped):
            return error_type, stripped

    return error_type, "pytest failure"


def _build_block_context(lines: list[LogLine], *, max_context: int) -> list[str]:
    """Build a compact, folded context snippet from a pytest failure block."""
    selected: list[str] = []
    for ll in lines:
        text = ll.text
        stripped = text.strip()
        if not stripped:
            continue
        # Drop pure underscore dividers so repeating stack cycles fold cleanly
        if _DIVIDER_RE.match(stripped):
            continue
        selected.append(text)
    return fold_context(selected, max_lines=max_context)


def _resolve_target_name(
    raw_title: str,
    short_map: dict[str, str],
) -> str:
    """Map pytest block header (e.g. TestClass.test_fn) to full node ID if known."""
    title = raw_title.strip()
    if title.startswith("ERROR collecting "):
        return title
    if title in short_map:
        return short_map[title]
    # Try matching trailing component after ::
    dot_to_colons = title.replace(".", "::")
    for short_key, full_node in short_map.items():
        if full_node.endswith(f"::{dot_to_colons}") or full_node.endswith(f"::{title}"):
            return full_node
    return title


class PytestParser(BaseParser):
    """Parser for Python pytest test failures and collection errors."""

    name = "pytest"
    priority = 100

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        session_match = _SESSION_RE.match
        short_match = _SHORT_SUMMARY_RE.match
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            ch = text[0]
            if ch == "=":
                if text.startswith("==="):
                    if (
                        " FAILURES " in text
                        or " ERRORS " in text
                        or " short test summary info " in text
                    ):
                        return 1.0
                    if score < 0.75:
                        if text.endswith("===") and _parse_summary_footer(text) is not None:
                            score = 0.75
                        elif score < 0.7 and "test session starts" in text and session_match(text):
                            score = 0.7
            elif ch == "F":
                if score < 0.9 and text.startswith("FAILED") and "::" in text and short_match(text):
                    score = 0.9
            elif ch == "E":
                if score < 0.9 and text.startswith("ERROR"):
                    if ("::" in text and short_match(text)) or (
                        text.startswith("ERROR collecting ") and ".py" in text
                    ):
                        score = 0.9

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if "pytest" in cmd:
                    score = max(score, 0.4)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        # Pass 1: Locate short test summary info to enrich node IDs and serve as fallback
        short_map: dict[str, str] = {}
        short_entries: list[tuple[LogLine, str, str, str]] = []  # (ll, kind, node, detail)

        in_short = False
        for ll in lines:
            sec = _SECTION_RE.match(ll.text)
            if sec:
                in_short = sec.group(1).strip().lower() == "short test summary info"
                continue
            if in_short:
                sm = _SHORT_SUMMARY_RE.match(ll.text)
                if sm:
                    kind = sm.group("kind")
                    node = sm.group("node")
                    detail = (sm.group("detail") or "").strip()
                    short_entries.append((ll, kind, node, detail))
                    # Register lookup keys: full node, last segment, and Class.method form
                    short_map[node] = node
                    parts = node.split("::")
                    if len(parts) >= 2:
                        short_map[".".join(parts[1:])] = node
                        short_map[parts[-1]] = node

        # Pass 2: Extract detailed blocks from === ERRORS === and === FAILURES === sections
        failures: list[FailureItem] = []
        i = 0
        while i < n:
            sec = _SECTION_RE.match(lines[i].text)
            if not sec or sec.group(1).strip().upper() not in ("FAILURES", "ERRORS"):
                i += 1
                continue

            i += 1
            # Read blocks until the next === section ===
            while i < n and not _SECTION_RE.match(lines[i].text):
                hdr = _BLOCK_HEADER_RE.match(lines[i].text)
                if not hdr:
                    i += 1
                    continue

                raw_title = hdr.group(1).strip()
                start_line = lines[i].raw_line_no
                i += 1

                block_lines: list[LogLine] = []
                in_captured = False
                end_line = start_line
                while i < n:
                    cur = lines[i]
                    if _SECTION_RE.match(cur.text) or _BLOCK_HEADER_RE.match(cur.text):
                        break
                    end_line = cur.raw_line_no
                    if _CAPTURED_RE.match(cur.text):
                        in_captured = True
                    if not in_captured:
                        block_lines.append(cur)
                    i += 1

                loc, terminal_exc = _extract_location(block_lines)
                error_type, message = _extract_error_and_message(block_lines, terminal_exc)
                target = _resolve_target_name(raw_title, short_map)

                # If collection error lacked a traceback location, extract path from header
                if loc is None and raw_title.startswith("ERROR collecting "):
                    col_file = raw_title[len("ERROR collecting ") :].strip()
                    if col_file:
                        loc = Location(file=col_file)

                context = _build_block_context(block_lines, max_context=max_context)
                failures.append(
                    FailureItem(
                        framework=self.name,
                        target=target,
                        message=message,
                        location=loc,
                        error_type=error_type,
                        step=log.step_for_line(start_line),
                        command=log.command_for_line(start_line),
                        context=context,
                        raw_line_start=start_line,
                        raw_line_end=end_line,
                    )
                )

        if failures:
            return failures

        # Pass 3: Fallback for --tb=no / --tb=line / truncated logs using short summary or inline FAILED lines
        if short_entries:
            for ll, kind, node, detail in short_entries:
                exc_type: str | None = None
                msg = detail or f"pytest {kind.lower()}"
                em = _EXC_LINE_RE.match(detail)
                if em:
                    exc_type = em.group("exc")
                    msg = (em.group("msg") or "").strip() or exc_type
                file_part = node.split("::", 1)[0]
                loc = Location(file=file_part) if file_part.endswith(".py") else None
                failures.append(
                    FailureItem(
                        framework=self.name,
                        target=node,
                        message=msg,
                        location=loc,
                        error_type=exc_type,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[ll.text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
            return failures

        # Final fallback: --tb=line style or bare FAILED lines outside short summary
        # Skip --tb=line fallback if summary footer(s) indicate 0 failures and 0 errors (all passed)
        has_footer = False
        any_footer_failed = False
        for ll in lines:
            counts = _parse_summary_footer(ll.text)
            if counts is not None:
                has_footer = True
                if counts.get("failed", 0) > 0 or counts.get("errors", 0) > 0:
                    any_footer_failed = True
                    break
        all_passed = has_footer and not any_footer_failed

        for ll in lines:
            if not all_passed:
                m_line = _TB_LINE_RE.match(ll.text)
                if m_line:
                    fpath = m_line.group("file")
                    lineno = int(m_line.group("line"))
                    exc = m_line.group("exc")
                    msg = (m_line.group("msg") or "").strip() or exc
                    failures.append(
                        FailureItem(
                            framework=self.name,
                            target=f"{fpath}:{lineno}",
                            message=msg,
                            location=Location(file=fpath, line=lineno),
                            error_type=exc,
                            step=log.step_for_line(ll.raw_line_no),
                            command=log.command_for_line(ll.raw_line_no),
                            context=[ll.text],
                            raw_line_start=ll.raw_line_no,
                            raw_line_end=ll.raw_line_no,
                        )
                    )
                    continue
            sm = _SHORT_SUMMARY_RE.match(ll.text)
            if sm and "::" in sm.group("node"):
                node = sm.group("node")
                detail = (sm.group("detail") or "").strip()
                exc_type = None
                msg = detail or "pytest failure"
                em = _EXC_LINE_RE.match(detail)
                if em:
                    exc_type = em.group("exc")
                    msg = (em.group("msg") or "").strip() or exc_type
                file_part = node.split("::", 1)[0]
                loc = Location(file=file_part) if file_part.endswith(".py") else None
                failures.append(
                    FailureItem(
                        framework=self.name,
                        target=node,
                        message=msg,
                        location=loc,
                        error_type=exc_type,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[ll.text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )

        return failures
