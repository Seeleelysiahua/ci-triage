"""PHPUnit (PHP) and RSpec (Ruby) failure parser (`PhpRubyParser`).

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support. Emits `framework="phpunit"` or `framework="rspec"`.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Detection markers (linear O(N))
_PHPUNIT_BANNER_RE = re.compile(r"^PHPUnit\s+\d+\.\d+")
_PHPUNIT_SECTION_RE = re.compile(
    r"^There\s+(?:was|were)\s+\d+\s+(?:error|errors|failure|failures|risky test|risky tests):$"
)
_PHPUNIT_SUMMARY_FAIL_RE = re.compile(
    r"^(?:FAILURES!|ERRORS!)$|^Tests:\s+\d+,\s+Assertions:\s+\d+,\s+(?:Errors|Failures):\s+[1-9]\d*"
)
_PHPUNIT_SUMMARY_OK_RE = re.compile(r"^OK\s+\(\d+\s+tests?,\s+\d+\s+assertions?\)")

_RSPEC_FAILURES_HDR_RE = re.compile(r"^Failures:$")
_RSPEC_FAILED_EXAMPLES_HDR_RE = re.compile(r"^Failed examples:$")
_RSPEC_FINISHED_RE = re.compile(
    r"^Finished in\s+\d+(?:\.\d+)?\s+seconds?\b"
)
_RSPEC_SUMMARY_FAIL_RE = re.compile(
    r"^\d+\s+examples?,\s+[1-9]\d*\s+failures?\b"
)
_RSPEC_SUMMARY_OK_RE = re.compile(
    r"^\d+\s+examples?,\s+0\s+failures?\b"
)

# Item & location patterns (POSIX & Windows C:\... paths, strictly linear)
_NUMBERED_ITEM_RE = re.compile(r"^\s{0,6}(\d+)\)\s+(\S.*)$")
_PHP_FILE_LINE_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+\.php):(?P<line>\d+)$"
)
_PHP_STACK_LINE_RE = re.compile(
    r"^#\d+\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:(]+\.php)\((?P<line>\d+)\):"
)
_PHP_EXCEPTION_RE = re.compile(
    r"^(?P<etype>[A-Za-z_][A-Za-z0-9_\\]*(?:Exception|Error)):\s*(?P<msg>.+)$"
)

_RSPEC_FAILURE_ERROR_RE = re.compile(r"^\s*Failure/Error:\s*(?P<expr>.+)$")
_RSPEC_TRACE_LOC_RE = re.compile(
    r"^\s*#\s+(?P<file>(?:[A-Za-z]:[\\/]|/|\./)?[^\s:]+\.rb):(?P<line>\d+)(?::in\s+(?P<func>.+))?$"
)
_RSPEC_FAILED_EX_RE = re.compile(
    r"^rspec\s+(?P<file>(?:[A-Za-z]:[\\/]|/|\./)?[^\s:]+\.rb):(?P<line>\d+)\s+#\s+(?P<target>.+)$"
)
_RSPEC_EXCEPTION_RE = re.compile(
    r"^\s*(?P<etype>[A-Z][A-Za-z0-9_:]*?(?:Error|Exception|NotMetError)):\s*(?P<msg>.*)$"
)


_DETECT_LEAD_CHARS = frozenset("PTFEOr0123456789")


class PhpRubyParser(BaseParser):
    """Multi-framework parser for PHPUnit and RSpec CI test logs."""

    name = "php-ruby"
    aliases = ("phpunit", "rspec", "php", "ruby")
    priority = 47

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

            if c0 == "P":
                if text.startswith("PHPUnit") and _PHPUNIT_BANNER_RE.match(text):
                    if score < 0.45:
                        score = 0.45
            elif c0 == "T":
                if text.startswith("Tests:") and _PHPUNIT_SUMMARY_FAIL_RE.match(text):
                    return 0.95
                if text.startswith("There") and text.endswith(":") and _PHPUNIT_SECTION_RE.match(text):
                    if score < 0.90:
                        score = 0.90
            elif c0 == "F":
                if text == "FAILURES!":
                    return 0.95
                if text == "Failed examples:":
                    if score < 0.90:
                        score = 0.90
                elif text == "Failures:":
                    if score < 0.65:
                        score = 0.65
                elif text.startswith("Finished in") and _RSPEC_FINISHED_RE.match(text):
                    if score < 0.40:
                        score = 0.40
            elif c0 == "E":
                if text == "ERRORS!":
                    return 0.95
            elif c0 == "O":
                if text.startswith("OK") and "(" in text and _PHPUNIT_SUMMARY_OK_RE.match(text):
                    if score < 0.40:
                        score = 0.40
            elif c0 == "r":
                if text.startswith("rspec") and ".rb:" in text and _RSPEC_FAILED_EX_RE.match(text):
                    return 0.95
            else:
                if "example" in text and "failure" in text:
                    if _RSPEC_SUMMARY_FAIL_RE.match(text):
                        return 0.95
                    if score < 0.40 and _RSPEC_SUMMARY_OK_RE.match(text):
                        score = 0.40

        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        items: list[FailureItem] = []
        items.extend(self._parse_phpunit(log, max_context=max_context))
        items.extend(self._parse_rspec(log, max_context=max_context))
        return items

    def _parse_phpunit(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            text = lines[i].text.strip()
            sec_m = _PHPUNIT_SECTION_RE.match(text)
            if not sec_m:
                i += 1
                continue

            section_kind = "Error" if "error" in text.lower() else "AssertionFailure"
            i += 1

            while i < n:
                cur_text = lines[i].text.strip()
                if (
                    _PHPUNIT_SECTION_RE.match(cur_text)
                    or cur_text in ("FAILURES!", "ERRORS!")
                    or cur_text.startswith("Tests: ")
                    or _RSPEC_FAILURES_HDR_RE.match(cur_text)
                ):
                    break

                num_m = _NUMBERED_ITEM_RE.match(lines[i].text)
                if not num_m:
                    i += 1
                    continue

                target = num_m.group(2).strip()
                start_raw = lines[i].raw_line_no
                step = lines[i].group
                block_lines: list[str] = []
                end_raw = start_raw
                j = i + 1

                while j < n:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if (
                        _NUMBERED_ITEM_RE.match(nxt)
                        or _PHPUNIT_SECTION_RE.match(nxt_s)
                        or nxt_s in ("FAILURES!", "ERRORS!", "--")
                        or nxt_s.startswith("Tests: ")
                    ):
                        break
                    block_lines.append(nxt)
                    end_raw = lines[j].raw_line_no
                    j += 1

                item = self._build_phpunit_item(
                    target=target,
                    default_etype=section_kind,
                    block_lines=block_lines,
                    step=step,
                    start_raw=start_raw,
                    end_raw=end_raw,
                    max_context=max_context,
                )
                items.append(item)
                i = j

        return items

    def _build_phpunit_item(
        self,
        *,
        target: str,
        default_etype: str,
        block_lines: list[str],
        step: str | None,
        start_raw: int,
        end_raw: int,
        max_context: int,
    ) -> FailureItem:
        location: Location | None = None
        fallback_loc: Location | None = None
        error_type = default_etype
        message = ""

        for raw in block_lines:
            s = raw.strip()
            if not s:
                continue

            fl_m = _PHP_FILE_LINE_RE.match(s)
            if fl_m:
                loc = Location(file=fl_m.group("file"), line=int(fl_m.group("line")))
                if "vendor/" not in loc.file and "vendor\\" not in loc.file:
                    if location is None:
                        location = loc
                elif fallback_loc is None:
                    fallback_loc = loc
                continue

            st_m = _PHP_STACK_LINE_RE.match(s)
            if st_m:
                loc = Location(file=st_m.group("file"), line=int(st_m.group("line")))
                if "vendor/" not in loc.file and "vendor\\" not in loc.file:
                    if location is None:
                        location = loc
                elif fallback_loc is None:
                    fallback_loc = loc
                continue

            if not message:
                ex_m = _PHP_EXCEPTION_RE.match(s)
                if ex_m:
                    error_type = ex_m.group("etype")
                    message = ex_m.group("msg").strip()
                else:
                    message = s

        if location is None:
            location = fallback_loc
        if not message:
            message = f"PHPUnit {default_etype.lower()} in {target}"

        non_empty = [ln for ln in block_lines if ln.strip()]
        context = fold_context(non_empty, max_lines=max_context)

        return FailureItem(
            framework="phpunit",
            target=target,
            message=message,
            location=location,
            error_type=error_type,
            step=step,
            context=context,
            raw_line_start=start_raw,
            raw_line_end=end_raw,
        )

    def _parse_rspec(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        seen_targets: set[str] = set()
        i = 0

        while i < n:
            text = lines[i].text.strip()
            if _RSPEC_FAILURES_HDR_RE.match(text):
                i += 1
                while i < n:
                    cur = lines[i].text
                    cur_s = cur.strip()
                    if (
                        _RSPEC_FINISHED_RE.match(cur_s)
                        or _RSPEC_FAILED_EXAMPLES_HDR_RE.match(cur_s)
                        or _RSPEC_SUMMARY_FAIL_RE.match(cur_s)
                        or _PHPUNIT_SECTION_RE.match(cur_s)
                    ):
                        break

                    num_m = _NUMBERED_ITEM_RE.match(cur)
                    if not num_m:
                        i += 1
                        continue

                    target = num_m.group(2).strip()
                    start_raw = lines[i].raw_line_no
                    step = lines[i].group
                    block_lines: list[str] = []
                    end_raw = start_raw
                    j = i + 1

                    while j < n:
                        nxt = lines[j].text
                        nxt_s = nxt.strip()
                        if (
                            _NUMBERED_ITEM_RE.match(nxt)
                            or _RSPEC_FINISHED_RE.match(nxt_s)
                            or _RSPEC_FAILED_EXAMPLES_HDR_RE.match(nxt_s)
                            or _RSPEC_SUMMARY_FAIL_RE.match(nxt_s)
                            or _PHPUNIT_SECTION_RE.match(nxt_s)
                        ):
                            break
                        block_lines.append(nxt)
                        end_raw = lines[j].raw_line_no
                        j += 1

                    item = self._build_rspec_item(
                        target=target,
                        block_lines=block_lines,
                        step=step,
                        start_raw=start_raw,
                        end_raw=end_raw,
                        max_context=max_context,
                    )
                    items.append(item)
                    seen_targets.add(target)
                    i = j
                continue

            # Fallback: capture any `rspec ./spec/...:58 # ...` lines not in Failures:
            ex_m = _RSPEC_FAILED_EX_RE.match(text)
            if ex_m:
                target = ex_m.group("target").strip()
                if target not in seen_targets:
                    seen_targets.add(target)
                    loc = Location(
                        file=ex_m.group("file"),
                        line=int(ex_m.group("line")),
                    )
                    items.append(
                        FailureItem(
                            framework="rspec",
                            target=target,
                            message=f"RSpec example failed: {target}",
                            location=loc,
                            error_type="RSpecFailure",
                            step=lines[i].group,
                            context=[text][:max_context] if max_context > 0 else [],
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=lines[i].raw_line_no,
                        )
                    )
            i += 1

        return items

    def _build_rspec_item(
        self,
        *,
        target: str,
        block_lines: list[str],
        step: str | None,
        start_raw: int,
        end_raw: int,
        max_context: int,
    ) -> FailureItem:
        location: Location | None = None
        fallback_loc: Location | None = None
        error_type = "RSpecFailure"
        failure_expr = ""
        message_parts: list[str] = []

        for raw in block_lines:
            s = raw.strip()
            if not s:
                continue

            fe_m = _RSPEC_FAILURE_ERROR_RE.match(raw)
            if fe_m:
                failure_expr = fe_m.group("expr").strip()
                continue

            tr_m = _RSPEC_TRACE_LOC_RE.match(raw)
            if tr_m:
                file_path = tr_m.group("file")
                func = tr_m.group("func")
                if func:
                    func = func.strip().strip("`'\"")
                loc = Location(
                    file=file_path,
                    line=int(tr_m.group("line")),
                    function=func or None,
                )
                is_gem = "/gems/" in file_path or "\\gems\\" in file_path
                if not is_gem and location is None:
                    location = loc
                elif fallback_loc is None:
                    fallback_loc = loc
                continue

            if s.startswith("#"):
                continue

            ex_m = _RSPEC_EXCEPTION_RE.match(raw)
            if ex_m:
                error_type = ex_m.group("etype")
                msg_rest = ex_m.group("msg").strip()
                if msg_rest:
                    message_parts.append(msg_rest)
                continue

            if len(message_parts) < 2 and not s.startswith(("Diff:", "@@")):
                message_parts.append(s)

        if location is None:
            location = fallback_loc

        if message_parts:
            message = " | ".join(message_parts)
        elif failure_expr:
            message = f"Failure/Error: {failure_expr}"
        else:
            message = f"RSpec example failed: {target}"

        non_empty = [ln for ln in block_lines if ln.strip()]
        context = fold_context(non_empty, max_lines=max_context)

        return FailureItem(
            framework="rspec",
            target=target,
            message=message,
            location=location,
            error_type=error_type,
            step=step,
            context=context,
            raw_line_start=start_raw,
            raw_line_end=end_raw,
        )
