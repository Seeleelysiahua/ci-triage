"""Elixir (ExUnit / `mix test`) and Dart/Flutter (`dart test` / `flutter test`) parser.

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support. Emits `framework="elixir"` or `framework="dart"`.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Elixir / ExUnit patterns (strictly O(N), zero ReDoS backtracking)
_EXUNIT_NUM_PREFIX_RE = re.compile(r"^(?P<num>\d+)\)\s+test\s+")
_EXUNIT_MOD_RE = re.compile(r"^[A-Z][A-Za-z0-9_.]+$")
_EXUNIT_LOC_RE = re.compile(
    r"^\s*(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.exs?):(?P<line>\d+)\s*$"
)
_EXUNIT_SUMMARY_FAIL_RE = re.compile(
    r"^\d+\s+tests?,\s+[1-9]\d*\s+failures?\b"
)
_EXUNIT_SUMMARY_OK_RE = re.compile(r"^\d+\s+tests?,\s+0\s+failures?\b")
_ELIXIR_COMPILE_HDR_RE = re.compile(
    r"^==\s*Compilation error in file\s+(?P<file>\S+)\s*==$"
)
_ELIXIR_EXC_RE = re.compile(
    r"^\*\*\s+\((?P<etype>[A-Za-z0-9_.]+)\)\s+(?:(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.exs?):(?P<line>\d+):\s*)?(?P<msg>.+)$"
)

# Dart / Flutter patterns (strictly O(N), zero ReDoS backtracking)
_DART_TEST_PREFIX_RE = re.compile(
    r"^\d{2}:\d{2}\s+\+\d+(?:\s+~\d+)?\s+-\d+:\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.dart):\s+"
)
_DART_FILE_LINE_COL_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.dart):(?P<line>\d+):(?P<col>\d+)$"
)
_DART_STACK_LOC_RE = re.compile(
    r"(?:^|[\s(])(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:()]+\.dart)\s+(?P<line>\d+):(?P<col>\d+)"
)
_DART_ALL_PASSED_RE = re.compile(r"^\d{2}:\d{2}\s+\+\d+:\s+All tests passed!$")


def _match_exunit_fail_hdr(text: str) -> tuple[str, str] | None:
    """Parse `1) test desc (Mod.Name)` in strictly O(N) time."""
    if not text.endswith(")") or ") " not in text or " (" not in text:
        return None
    if not _EXUNIT_NUM_PREFIX_RE.match(text):
        return None
    head, mod = text[:-1].rsplit(" (", 1)
    if not _EXUNIT_MOD_RE.match(mod):
        return None
    _num, _sep, rest = head.partition(")")
    test_desc = rest.strip()
    if not test_desc.startswith("test "):
        return None
    return test_desc, mod


def _match_dart_test_fail(text: str) -> tuple[str, str] | None:
    """Parse `MM:SS +N -M: path.dart: test name [E]` in strictly O(N) time."""
    if not text.endswith("[E]") or ".dart:" not in text:
        return None
    m = _DART_TEST_PREFIX_RE.match(text)
    if not m:
        return None
    name = text[m.end() : -3].strip()
    if not name:
        return None
    return m.group("file"), name


def _match_dart_analyzer_err(text: str) -> tuple[str, str, int, int, str | None] | None:
    """Parse `error • msg • file.dart:line:col [• code]` in strictly O(N) time."""
    if ".dart:" not in text or not text.startswith("error"):
        return None
    for sep in (" • ", " - "):
        if sep in text:
            parts = [p.strip() for p in text.split(sep)]
            if len(parts) >= 3 and parts[0] == "error":
                loc_m = _DART_FILE_LINE_COL_RE.match(parts[2])
                if loc_m:
                    code = parts[3] if len(parts) >= 4 and parts[3] else None
                    return (
                        parts[1],
                        loc_m.group("file"),
                        int(loc_m.group("line")),
                        int(loc_m.group("col")),
                        code,
                    )
    return None


_DETECT_LEAD_CHARS = frozenset("=eS0123456789")


class ElixirDartParser(BaseParser):
    """Multi-framework parser for Elixir (ExUnit/mix) and Dart/Flutter CI logs."""

    name = "elixir-dart"
    aliases = ("elixir", "exunit", "mix", "dart", "flutter")
    priority = 45

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        lead_chars = _DETECT_LEAD_CHARS

        for ll in log.lines:
            raw = ll.text
            if not raw:
                continue
            c0 = raw[0]
            if c0 in lead_chars:
                text = raw.rstrip()
            elif c0.isascii():
                if c0 not in " \t\r\n\v\f":
                    continue
                text = raw.strip()
                if not text:
                    continue
                c0 = text[0]
                if c0 not in lead_chars and (c0.isascii() or not c0.isdigit()):
                    continue
            else:
                text = raw.strip()
                if not text:
                    continue
                c0 = text[0]
                if c0 not in lead_chars and (c0.isascii() or not c0.isdigit()):
                    continue

            if c0 == "=":
                if (
                    text.startswith("==")
                    and "Compilation error in file" in text
                    and _ELIXIR_COMPILE_HDR_RE.match(text)
                ):
                    return 0.95
            elif c0 == "e":
                if (
                    text.startswith("error")
                    and ".dart:" in text
                    and _match_dart_analyzer_err(text) is not None
                ):
                    return 0.95
            elif c0 == "S":
                if text == "Some tests failed.":
                    if score < 0.70:
                        score = 0.70
            else:
                if text.endswith(")") and _match_exunit_fail_hdr(text) is not None:
                    return 0.95
                if text.endswith("[E]") and ".dart:" in text and _match_dart_test_fail(text) is not None:
                    return 0.95
                if "failure" in text and "test" in text:
                    if score < 0.90 and _EXUNIT_SUMMARY_FAIL_RE.match(text):
                        score = 0.90
                    elif score < 0.35 and _EXUNIT_SUMMARY_OK_RE.match(text):
                        score = 0.35
                elif score < 0.35 and text.endswith("All tests passed!") and _DART_ALL_PASSED_RE.match(text):
                    score = 0.35

        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        items: list[FailureItem] = []
        items.extend(self._parse_elixir(log, max_context=max_context))
        items.extend(self._parse_dart(log, max_context=max_context))
        return items

    def _parse_elixir(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            text = lines[i].text.strip()
            if not text:
                i += 1
                continue

            # 1. Elixir compilation error
            cm = _ELIXIR_COMPILE_HDR_RE.match(text)
            if cm:
                file_p = cm.group("file")
                loc: Location | None = Location(file=file_p, line=None)
                etype = "CompileError"
                msg = f"Compilation error in {file_p}"
                ctx = [lines[i].text]
                end_raw = lines[i].raw_line_no
                j = i + 1
                while j < n and j <= i + 14:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        j += 1
                        continue
                    if _ELIXIR_COMPILE_HDR_RE.match(nxt_s) or _match_exunit_fail_hdr(nxt_s) is not None:
                        break
                    ctx.append(nxt)
                    end_raw = lines[j].raw_line_no
                    em = _ELIXIR_EXC_RE.match(nxt_s)
                    if em:
                        etype = em.group("etype")
                        msg = em.group("msg").strip()
                        if em.group("file") and em.group("line"):
                            loc = Location(
                                file=em.group("file"),
                                line=int(em.group("line")),
                            )
                    j += 1
                items.append(
                    FailureItem(
                        framework="elixir",
                        target=file_p,
                        message=msg,
                        location=loc,
                        error_type=etype,
                        step=lines[i].group,
                        context=fold_context(ctx, max_lines=max_context),
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            # 2. ExUnit numbered test failure
            hm = _match_exunit_fail_hdr(text)
            if hm is not None:
                test_desc, mod_name = hm
                target = f"{mod_name}: {test_desc}"
                start_raw = lines[i].raw_line_no
                end_raw = start_raw
                step = lines[i].group
                loc = None
                etype = "ExUnitFailure"
                msg = ""
                ctx = [lines[i].text]
                j = i + 1
                while j < n:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if (
                        _match_exunit_fail_hdr(nxt_s) is not None
                        or _EXUNIT_SUMMARY_FAIL_RE.match(nxt_s)
                        or _ELIXIR_COMPILE_HDR_RE.match(nxt_s)
                        or nxt_s.startswith("Finished in ")
                    ):
                        break
                    if nxt_s:
                        ctx.append(nxt)
                        end_raw = lines[j].raw_line_no
                        lm = _EXUNIT_LOC_RE.match(nxt_s)
                        if lm and loc is None:
                            loc = Location(
                                file=lm.group("file"),
                                line=int(lm.group("line")),
                            )
                        else:
                            em = _ELIXIR_EXC_RE.match(nxt_s)
                            if em and not msg:
                                etype = em.group("etype")
                                msg = em.group("msg").strip()
                            elif not msg and (
                                nxt_s.startswith(("Assertion ", "Expected ", "MatchError"))
                            ):
                                etype = "AssertionError"
                                msg = nxt_s
                    j += 1

                items.append(
                    FailureItem(
                        framework="elixir",
                        target=target,
                        message=msg or f"ExUnit failure in {target}",
                        location=loc,
                        error_type=etype,
                        step=step,
                        context=fold_context(ctx, max_lines=max_context),
                        raw_line_start=start_raw,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            i += 1

        return items

    def _parse_dart(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            text = lines[i].text.strip()
            if not text:
                i += 1
                continue

            # 1. `dart analyze` error line
            am = _match_dart_analyzer_err(text)
            if am is not None:
                a_msg, file_p, line_no, col_no, code = am
                items.append(
                    FailureItem(
                        framework="dart",
                        target=f"{file_p}:{line_no}",
                        message=a_msg,
                        location=Location(file=file_p, line=line_no, column=col_no),
                        error_type="DartAnalyzerError",
                        error_code=code,
                        step=lines[i].group,
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            # 2. `dart test` / `flutter test` `[E]` failure block
            dm = _match_dart_test_fail(text)
            if dm is not None:
                file_p, test_name = dm
                target = f"{file_p} :: {test_name}"
                start_raw = lines[i].raw_line_no
                end_raw = start_raw
                step = lines[i].group
                loc: Location | None = Location(file=file_p, line=None)
                msg_parts: list[str] = []
                ctx = [lines[i].text]
                j = i + 1

                while j < n and j <= i + 25:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        j += 1
                        continue
                    if (
                        _match_dart_test_fail(nxt_s) is not None
                        or _match_dart_analyzer_err(nxt_s) is not None
                        or nxt_s == "Some tests failed."
                        or (len(nxt_s) >= 6 and nxt_s[2] == ":" and nxt_s[:2].isdigit() and " +" in nxt_s)
                    ):
                        break
                    ctx.append(nxt)
                    end_raw = lines[j].raw_line_no
                    sm = _DART_STACK_LOC_RE.search(nxt_s) if ".dart" in nxt_s else None
                    if sm and loc is not None and loc.line is None:
                        loc = Location(
                            file=sm.group("file"),
                            line=int(sm.group("line")),
                            column=int(sm.group("col")),
                        )
                    elif len(msg_parts) < 2 and not nxt_s.startswith(("package:", "dart:")):
                        msg_parts.append(nxt_s)
                    j += 1

                items.append(
                    FailureItem(
                        framework="dart",
                        target=target,
                        message=" | ".join(msg_parts) or f"Dart/Flutter test failed: {test_name}",
                        location=loc,
                        error_type="DartTestFailure",
                        step=step,
                        context=fold_context(ctx, max_lines=max_context),
                        raw_line_start=start_raw,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            i += 1

        return items
