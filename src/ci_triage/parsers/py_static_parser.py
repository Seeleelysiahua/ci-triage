"""Python static-analysis failure parser (`mypy`, `pyright`/`basedpyright`, `flake8`).

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support. Emits `framework="mypy"`, `"pyright"`, or `"flake8"`.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# ---------------------------------------------------------------------------
# Strictly O(N) linear regexes (no nested or overlapping quantifiers)
# ---------------------------------------------------------------------------

# mypy:
#   "src/app.py:42:12: error: Argument 1 has incompatible type "str"; expected "int"  [arg-type]"
#   "src/app.py:42: error: Missing return statement  [return]"
#   "C:\repo\src\app.py:42:12:42:20: error: ...  [arg-type]" (--show-error-end)
_MYPY_ERR_RE = re.compile(
    r"^[ \t]*(?P<file>(?:[A-Za-z]:)?[^\s:]+\.pyi?):(?P<line>\d{1,9})(?::(?P<col>\d{1,9})(?::\d{1,9}:\d{1,9})?)?:\s+error:\s+(?P<rest>.+)$"
)
_MYPY_NOTE_RE = re.compile(
    r"^[ \t]*(?:(?:[A-Za-z]:)?[^\s:]+\.pyi?:\d+(?::\d+){0,3}:\s+)?note:\s+.*$"
)
_MYPY_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$")
_MYPY_FOUND_RE = re.compile(
    r"^Found\s+\d+\s+errors?\s+in\s+\d+\s+files?\s+\(checked\s+\d+\s+source\s+files?\)"
)
_MYPY_SUCCESS_RE = re.compile(
    r"^Success:\s+no\s+issues\s+found\s+in\s+\d+\s+source\s+files?\s*$"
)
_MYPY_CARET_RE = re.compile(r"^[ \t]+\^~*[ \t]*$")

# pyright / basedpyright:
#   "  /repo/src/app.py:42:12 - error: Type "str" is not assignable to type "int" (reportAssignmentType)"
#   "  C:\repo\src\app.py:42:12 - warning: ..." (ignored)
#   "  /repo/src/app.py:42:12 - information: ..." (ignored)
_PYRIGHT_DIAG_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<file>(?:[A-Za-z]:)?[^\s:]+\.pyi?):(?P<line>\d{1,9})(?::(?P<col>\d{1,9}))?\s+-\s+(?P<sev>error|warning|information|hint):\s+(?P<rest>.+)$"
)
_PYRIGHT_CODE_RE = re.compile(r"^report[A-Za-z0-9]{1,64}$")
_PYRIGHT_SUMMARY_FAIL_RE = re.compile(
    r"^[1-9]\d*\s+errors?,\s+\d+\s+warnings?(?:,\s+\d+\s+(?:informations?|notes?|hints?))?\s*$"
)
_PYRIGHT_SUMMARY_OK_RE = re.compile(
    r"^0\s+errors?,\s+\d+\s+warnings?(?:,\s+\d+\s+(?:informations?|notes?|hints?))?\s*$"
)

# flake8:
#   "src/app.py:42:80: E501 line too long (95 > 79 characters)"
_FLAKE8_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.pyi?):(?P<line>\d{1,9}):(?P<col>\d{1,9}):\s+(?P<code>[EFWC]\d{3})\s+(?P<msg>.+)$"
)

# Ruff disambiguation markers (prevent duplicate flake8 detection on ruff logs)
_RUFF_FOUND_RE = re.compile(r"^Found\s+\d+\s+errors?\.(?:\s|$)")
_RUFF_LOC_RE = re.compile(r"^\s*-->\s+(?:[A-Za-z]:)?[^\s:]+\.pyi?:\d+:\d+\s*$")
_RUFF_FIXABLE_RE = re.compile(r"^\[\*\]\s+\d+\s+fixable\b")
_RUFF_STAR_LINE_RE = re.compile(
    r"^(?:[A-Za-z]:)?[^\s:]+\.pyi?:\d+:\d+:\s+[A-Z]{1,6}\d{3,4}\s+\[\*\]\s+"
)

# Command hints
_CMD_MYPY_RE = re.compile(r"\bmypy\b", re.IGNORECASE)
_CMD_PYRIGHT_RE = re.compile(r"\b(?:based)?pyright\b", re.IGNORECASE)
_CMD_FLAKE8_RE = re.compile(r"\bflake8\b", re.IGNORECASE)
_CMD_RUFF_RE = re.compile(r"\bruff\b", re.IGNORECASE)


def _extract_mypy_code(rest: str) -> tuple[str, str | None]:
    """Split optional trailing ``[error-code]`` from a mypy message in O(N)."""
    s = rest.rstrip()
    if s.endswith("]"):
        lb = s.rfind("[")
        if lb > 0 and s[lb - 1].isspace():
            candidate = s[lb + 1 : -1]
            if _MYPY_CODE_RE.fullmatch(candidate):
                msg = s[:lb].rstrip()
                if msg:
                    return msg, candidate
    return s, None


def _extract_pyright_code(rest: str) -> tuple[str, str | None]:
    """Split optional trailing ``(reportRuleName)`` from a pyright message in O(N)."""
    s = rest.rstrip()
    if s.endswith(")"):
        lp = s.rfind("(")
        if lp > 0 and s[lp - 1].isspace():
            candidate = s[lp + 1 : -1]
            if _PYRIGHT_CODE_RE.fullmatch(candidate):
                msg = s[:lp].rstrip()
                if msg:
                    return msg, candidate
    return s, None


def _has_ruff_markers(log: CleanedLog) -> bool:
    """Return True if the log contains Ruff-specific output markers."""
    for ll in log.lines:
        text = ll.text
        if not text:
            continue
        if text.startswith("Found ") and _RUFF_FOUND_RE.match(text):
            return True
        if text.startswith("[*]") and _RUFF_FIXABLE_RE.match(text):
            return True
        if "-->" in text and _RUFF_LOC_RE.match(text):
            return True
        if "[*]" in text and ".py" in text and _RUFF_STAR_LINE_RE.match(text):
            return True
    return False


_DETECT_DIGIT_OR_WS = frozenset("0123456789 \t\r\n\v\f")


class PyStaticParser(BaseParser):
    """Multi-framework parser for mypy, pyright/basedpyright, and flake8 CI logs."""

    name = "py-static"
    aliases = ("mypy", "pyright", "basedpyright", "flake8")
    priority = 81

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        has_flake8_err = False
        has_ruff_marker = False
        has_mypy_ok = False
        has_pyright_ok = False
        digit_or_ws = _DETECT_DIGIT_OR_WS

        for ll in log.lines:
            text = ll.text
            if not text:
                continue

            if ":" in text:
                if ".py" in text:
                    if ": error:" in text and _MYPY_ERR_RE.match(text):
                        return 0.95
                    if " - " in text:
                        pm = _PYRIGHT_DIAG_RE.match(text)
                        if pm:
                            if pm.group("sev") == "error":
                                return 0.95
                            has_pyright_ok = True
                            continue
                    if not has_ruff_marker:
                        if "-->" in text and _RUFF_LOC_RE.match(text):
                            has_ruff_marker = True
                        elif "[*]" in text and _RUFF_STAR_LINE_RE.match(text):
                            has_ruff_marker = True
                    if not has_flake8_err and ": " in text:
                        fm = _FLAKE8_RE.match(text)
                        if fm and not fm.group("msg").startswith("[*]"):
                            has_flake8_err = True
                elif text.startswith("Success:") and _MYPY_SUCCESS_RE.match(text):
                    has_mypy_ok = True
                    continue

            c0 = text[0]
            if c0 == "F":
                if text.startswith("Found "):
                    if not has_ruff_marker and _RUFF_FOUND_RE.match(text):
                        has_ruff_marker = True
                    if _MYPY_FOUND_RE.match(text):
                        if score < 0.85:
                            score = 0.85
            elif c0 == "[":
                if not has_ruff_marker and text.startswith("[*]") and _RUFF_FIXABLE_RE.match(text):
                    has_ruff_marker = True
            elif c0 in digit_or_ws or (not c0.isascii() and (c0.isspace() or c0.isdigit())):
                if "," in text and "warning" in text and "error" in text:
                    stripped = text.strip()
                    if _PYRIGHT_SUMMARY_FAIL_RE.match(stripped):
                        if score < 0.85:
                            score = 0.85
                    elif _PYRIGHT_SUMMARY_OK_RE.match(stripped):
                        has_pyright_ok = True

        has_mypy_cmd = False
        has_pyright_cmd = False
        has_flake8_cmd = False
        has_ruff_cmd = False
        for _ln, cmd, _grp in log.commands:
            if _CMD_MYPY_RE.search(cmd):
                has_mypy_cmd = True
            if _CMD_PYRIGHT_RE.search(cmd):
                has_pyright_cmd = True
            if _CMD_FLAKE8_RE.search(cmd):
                has_flake8_cmd = True
            if _CMD_RUFF_RE.search(cmd):
                has_ruff_cmd = True

        if has_flake8_err and not has_ruff_marker and (has_flake8_cmd or not has_ruff_cmd):
            score = max(score, 0.95 if has_flake8_cmd else 0.90)

        if score == 0.0:
            if has_mypy_ok or has_pyright_ok or has_mypy_cmd or has_pyright_cmd or has_flake8_cmd:
                score = 0.35

        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        claimed_lines: set[int] = set()
        mypy_items = self._parse_mypy(
            log, max_context=max_context, claimed_lines=claimed_lines
        )
        pyright_items = self._parse_pyright(
            log, max_context=max_context, claimed_lines=claimed_lines
        )
        flake8_items = self._parse_flake8(
            log,
            max_context=max_context,
            claimed_lines=claimed_lines,
            has_other_py_static=bool(mypy_items or pyright_items),
        )

        items = mypy_items + pyright_items + flake8_items
        if mypy_items and (pyright_items or flake8_items) or (pyright_items and flake8_items):
            items.sort(key=lambda it: it.raw_line_start or 0)
        return items

    def _parse_mypy(
        self,
        log: CleanedLog,
        *,
        max_context: int,
        claimed_lines: set[int],
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text
            if ": error:" not in text or ".py" not in text:
                i += 1
                continue

            m = _MYPY_ERR_RE.match(text)
            if not m:
                i += 1
                continue

            file_p = m.group("file").strip()
            line_no = int(m.group("line"))
            col_str = m.group("col")
            col_no = int(col_str) if col_str is not None else None
            msg, code = _extract_mypy_code(m.group("rest"))

            loc = Location(file=file_p, line=line_no, column=col_no)
            start_raw = ll.raw_line_no
            end_raw = start_raw
            claimed_lines.add(start_raw)
            ctx_lines = [text]

            # Capture immediately following `note:` lines (and `--pretty` snippet/caret lines)
            j = i + 1
            while j < n:
                nxt_ll = lines[j]
                nxt = nxt_ll.text
                if not nxt.strip():
                    break
                if (
                    (": error:" in nxt and ".py" in nxt and _MYPY_ERR_RE.match(nxt))
                    or (nxt.startswith("Found ") and _MYPY_FOUND_RE.match(nxt))
                    or (nxt.startswith("Success:") and _MYPY_SUCCESS_RE.match(nxt))
                    or (" - " in nxt and ".py" in nxt and _PYRIGHT_DIAG_RE.match(nxt))
                ):
                    break

                if "note:" in nxt and _MYPY_NOTE_RE.match(nxt):
                    ctx_lines.append(nxt)
                    end_raw = nxt_ll.raw_line_no
                    claimed_lines.add(nxt_ll.raw_line_no)
                    j += 1
                    continue

                # Optional `--pretty` source snippet immediately followed by caret line
                if _MYPY_CARET_RE.match(nxt):
                    ctx_lines.append(nxt)
                    end_raw = nxt_ll.raw_line_no
                    claimed_lines.add(nxt_ll.raw_line_no)
                    j += 1
                    continue
                if (
                    nxt.startswith(("    ", "\t"))
                    and j + 1 < n
                    and _MYPY_CARET_RE.match(lines[j + 1].text)
                ):
                    ctx_lines.append(nxt)
                    end_raw = nxt_ll.raw_line_no
                    claimed_lines.add(nxt_ll.raw_line_no)
                    j += 1
                    continue

                break

            items.append(
                FailureItem(
                    framework="mypy",
                    target=loc.format(),
                    message=msg,
                    location=loc,
                    error_type="MypyError",
                    error_code=code,
                    step=log.step_for_line(start_raw),
                    command=log.command_for_line(start_raw),
                    context=fold_context(ctx_lines, max_lines=max_context)
                    if max_context > 0
                    else [],
                    raw_line_start=start_raw,
                    raw_line_end=end_raw,
                )
            )
            i = j

        return items

    def _parse_pyright(
        self,
        log: CleanedLog,
        *,
        max_context: int,
        claimed_lines: set[int],
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text
            if " - " not in text or ".py" not in text:
                i += 1
                continue

            m = _PYRIGHT_DIAG_RE.match(text)
            if not m:
                i += 1
                continue

            sev = m.group("sev")
            base_indent = len(m.group("indent"))

            # Ignore warnings, information, and hints (skipping their indented continuation lines too)
            if sev != "error":
                claimed_lines.add(ll.raw_line_no)
                j = i + 1
                while j < n:
                    nxt = lines[j].text
                    if not nxt.strip():
                        break
                    nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                    if nxt_indent > base_indent and not _PYRIGHT_DIAG_RE.match(nxt):
                        j += 1
                        continue
                    break
                i = j
                continue

            file_p = m.group("file").strip()
            line_no = int(m.group("line"))
            col_str = m.group("col")
            col_no = int(col_str) if col_str is not None else None
            msg, code = _extract_pyright_code(m.group("rest"))

            loc = Location(file=file_p, line=line_no, column=col_no)
            start_raw = ll.raw_line_no
            end_raw = start_raw
            claimed_lines.add(start_raw)
            ctx_lines = [text.strip()]

            # Capture indented continuation lines of multi-line pyright diagnostics
            min_cont_indent = base_indent + 2 if base_indent > 0 else 2
            j = i + 1
            while j < n:
                nxt_ll = lines[j]
                nxt = nxt_ll.text
                if not nxt.strip():
                    break
                nxt_indent = len(nxt) - len(nxt.lstrip(" \t"))
                if nxt_indent < min_cont_indent:
                    break
                if (
                    (" - " in nxt and ".py" in nxt and _PYRIGHT_DIAG_RE.match(nxt))
                    or (": error:" in nxt and ".py" in nxt and _MYPY_ERR_RE.match(nxt))
                    or _PYRIGHT_SUMMARY_FAIL_RE.match(nxt.strip())
                    or _PYRIGHT_SUMMARY_OK_RE.match(nxt.strip())
                ):
                    break

                if code is None:
                    _cont_msg, cont_code = _extract_pyright_code(nxt)
                    if cont_code is not None:
                        code = cont_code
                ctx_lines.append(nxt.rstrip())
                end_raw = nxt_ll.raw_line_no
                claimed_lines.add(nxt_ll.raw_line_no)
                j += 1

            items.append(
                FailureItem(
                    framework="pyright",
                    target=loc.format(),
                    message=msg,
                    location=loc,
                    error_type="PyrightError",
                    error_code=code,
                    step=log.step_for_line(start_raw),
                    command=log.command_for_line(start_raw),
                    context=fold_context(ctx_lines, max_lines=max_context)
                    if max_context > 0
                    else [],
                    raw_line_start=start_raw,
                    raw_line_end=end_raw,
                )
            )
            i = j

        return items

    def _parse_flake8(
        self,
        log: CleanedLog,
        *,
        max_context: int,
        claimed_lines: set[int],
        has_other_py_static: bool,
    ) -> list[FailureItem]:
        has_flake8_cmd = any(_CMD_FLAKE8_RE.search(cmd) for _ln, cmd, _grp in log.commands)
        # In mixed mypy/pyright + ruff logs, avoid duplicating Ruff concise lines as flake8.
        if has_other_py_static and not has_flake8_cmd and _has_ruff_markers(log):
            return []

        items: list[FailureItem] = []
        for ll in log.lines:
            if ll.raw_line_no in claimed_lines:
                continue
            text = ll.text
            if ".py" not in text or ": " not in text:
                continue

            m = _FLAKE8_RE.match(text)
            if not m:
                continue

            msg = m.group("msg").strip()
            # Never match Ruff's `[*]` fixable concise lines
            if msg.startswith("[*]"):
                continue

            cmd = log.command_for_line(ll.raw_line_no)
            if cmd and _CMD_RUFF_RE.search(cmd) and not _CMD_FLAKE8_RE.search(cmd):
                continue

            file_p = m.group("file").strip()
            line_no = int(m.group("line"))
            col_no = int(m.group("col"))
            code = m.group("code")
            loc = Location(file=file_p, line=line_no, column=col_no)

            items.append(
                FailureItem(
                    framework="flake8",
                    target=loc.format(),
                    message=msg,
                    location=loc,
                    error_type="Flake8Error",
                    error_code=code,
                    step=log.step_for_line(ll.raw_line_no),
                    command=cmd,
                    context=fold_context([text], max_lines=max_context)
                    if max_context > 0
                    else [],
                    raw_line_start=ll.raw_line_no,
                    raw_line_end=ll.raw_line_no,
                )
            )

        return items
