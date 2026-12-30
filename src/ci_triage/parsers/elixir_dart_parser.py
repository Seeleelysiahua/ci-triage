"""Elixir (ExUnit / `mix test`) and Dart/Flutter (`dart test` / `flutter test`) parser.

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support. Emits `framework="elixir"` or `framework="dart"`.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Elixir / ExUnit patterns (strictly O(N))
_EXUNIT_FAIL_HDR_RE = re.compile(
    r"^\s*(\d+)\)\s+(test\s+.+?)\s+\(([A-Z][A-Za-z0-9_.]+)\)\s*$"
)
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

# Dart / Flutter patterns (strictly O(N))
_DART_TEST_FAIL_RE = re.compile(
    r"^\d{2}:\d{2}\s+\+\d+(?:\s+~\d+)?\s+-\d+:\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.dart):\s+(?P<name>.+?)\s+\[E\]\s*$"
)
_DART_ANALYZER_ERR_RE = re.compile(
    r"^\s*error\s+[•\-]\s+(?P<msg>.+?)\s+[•\-]\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.dart):(?P<line>\d+):(?P<col>\d+)(?:\s+[•\-]\s+(?P<code>\S+))?\s*$"
)
_DART_STACK_LOC_RE = re.compile(
    r"(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:()]+\.dart)\s+(?P<line>\d+):(?P<col>\d+)"
)
_DART_ALL_PASSED_RE = re.compile(r"^\d{2}:\d{2}\s+\+\d+:\s+All tests passed!$")


class ElixirDartParser(BaseParser):
    """Multi-framework parser for Elixir (ExUnit/mix) and Dart/Flutter CI logs."""

    name = "elixir-dart"
    aliases = ("elixir", "exunit", "mix", "dart", "flutter")
    priority = 45

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            text = ll.text.strip()
            if not text:
                continue
            if _EXUNIT_FAIL_HDR_RE.match(text) or _ELIXIR_COMPILE_HDR_RE.match(text):
                score = max(score, 0.95)
            elif _EXUNIT_SUMMARY_FAIL_RE.match(text):
                score = max(score, 0.90)
            elif _EXUNIT_SUMMARY_OK_RE.match(text):
                score = max(score, 0.35)
            elif _DART_TEST_FAIL_RE.match(text) or _DART_ANALYZER_ERR_RE.match(text):
                score = max(score, 0.95)
            elif text == "Some tests failed.":
                score = max(score, 0.70)
            elif _DART_ALL_PASSED_RE.match(text):
                score = max(score, 0.35)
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
                    if _ELIXIR_COMPILE_HDR_RE.match(nxt_s) or _EXUNIT_FAIL_HDR_RE.match(nxt_s):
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
            hm = _EXUNIT_FAIL_HDR_RE.match(text)
            if hm:
                test_desc = hm.group(2).strip()
                mod_name = hm.group(3).strip()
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
                        _EXUNIT_FAIL_HDR_RE.match(nxt_s)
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
            am = _DART_ANALYZER_ERR_RE.match(text)
            if am:
                file_p = am.group("file")
                line_no = int(am.group("line"))
                col_no = int(am.group("col"))
                code = am.group("code")
                items.append(
                    FailureItem(
                        framework="dart",
                        target=f"{file_p}:{line_no}",
                        message=am.group("msg").strip(),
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
            dm = _DART_TEST_FAIL_RE.match(text)
            if dm:
                file_p = dm.group("file")
                test_name = dm.group("name").strip()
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
                        _DART_TEST_FAIL_RE.match(nxt_s)
                        or _DART_ANALYZER_ERR_RE.match(nxt_s)
                        or nxt_s == "Some tests failed."
                        or (len(nxt_s) >= 6 and nxt_s[2] == ":" and nxt_s[:2].isdigit() and " +" in nxt_s)
                    ):
                        break
                    ctx.append(nxt)
                    end_raw = lines[j].raw_line_no
                    sm = _DART_STACK_LOC_RE.search(nxt_s)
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
