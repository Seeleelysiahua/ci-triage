"""Rust compiler (`rustc`) and `cargo test` failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# rustc error header: "error[E0382]: borrow of moved value: `payload`" or "error: expected `;`"
_RUSTC_ERR_RE = re.compile(r"^error(?:\[(?P<code>E\d{4})\])?:\s+(?P<msg>.+)$")
# rustc location pointer: "  --> src/main.rs:84:19"
_RUSTC_LOC_RE = re.compile(
    r"^\s*-->\s+(?P<file>(?:[A-Za-z]:)?[^:\s][^:]*):(?P<line>\d+):(?P<col>\d+)\s*$"
)
# rustc diagnostic span continuation
_RUSTC_SPAN_RE = re.compile(r"^\s*(?:\d*\s*\||= note:|= help:|help:|note:|\.\.\.)")
# Non-root-cause cargo summary error lines to ignore when specific errors exist
_CARGO_WRAPPER_ERR_RE = re.compile(
    r"^(?:could not compile `|aborting due to \d+ previous error|test failed, to rerun pass|process didn't exit successfully)"
)

# cargo test failure stdout block header: "---- module::test_foo stdout ----"
_CARGO_TEST_HDR_RE = re.compile(r"^-{4}\s+(?P<test>\S+)\s+stdout\s+-{4}$")
# Rust 1.73+ panic format: "thread 'foo' panicked at src/lib.rs:51:9:"
_PANIC_NEW_RE = re.compile(
    r"^thread '[^']+' panicked at (?P<file>(?:[A-Za-z]:)?[^:\s][^:]*):(?P<line>\d+):(?P<col>\d+):?\s*(?P<msg>.*)$"
)
# Classic Rust panic format: "thread 'foo' panicked at 'msg', src/lib.rs:51:9"
_PANIC_OLD_RE = re.compile(
    r"^thread '[^']+' panicked at '(?P<msg>.*?)',\s*(?P<file>(?:[A-Za-z]:)?[^:\s][^:]*):(?P<line>\d+):(?P<col>\d+)\s*$"
)
# Cargo test summary line: "test engine::tests::test_x ... FAILED"
_CARGO_TEST_FAIL_LINE_RE = re.compile(r"^test\s+(?P<test>\S+)\s+\.\.\.\s+FAILED$")
_CARGO_TEST_RESULT_RE = re.compile(r"^test result:\s+(?:FAILED|ok)\.\s+\d+\s+passed")


class CargoParser(BaseParser):
    """Parser for `cargo build` / `rustc` compiler errors and `cargo test` panics."""

    name = "cargo"
    priority = 85

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        rustc_err_match = _RUSTC_ERR_RE.match
        test_hdr_match = _CARGO_TEST_HDR_RE.match
        test_fail_match = _CARGO_TEST_FAIL_LINE_RE.match
        test_result_match = _CARGO_TEST_RESULT_RE.match
        rustc_loc_match = _RUSTC_LOC_RE.match
        lead_chars = frozenset("e-t \t\r\n\v\f")
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            ch = text[0]
            if ch not in lead_chars and ch <= "\x7f":
                continue
            if ch == "e":
                if text.startswith("error[E") and rustc_err_match(text):
                    return 1.0
            elif ch == "-":
                if text.startswith("----") and test_hdr_match(text):
                    return 1.0
                if score < 0.85 and text.startswith("-->") and ".rs:" in text and rustc_loc_match(text):
                    score = 0.85
            elif ch == "t":
                if score < 0.9 and text.startswith("test"):
                    if "FAILED" in text and test_fail_match(text):
                        score = 0.9
                    elif score < 0.85 and text.startswith("test result:") and test_result_match(text):
                        score = 0.85
            else:
                if score < 0.85 and "-->" in text and ".rs:" in text and rustc_loc_match(text):
                    score = 0.85
                elif score < 0.6 and ch == " " and text.startswith(("   Compiling ", "    Checking ", "    Finished ")):
                    score = 0.6

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:cargo|rustc)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        failures: list[FailureItem] = []
        failures.extend(self._parse_rustc_errors(log, max_context=max_context))
        failures.extend(self._parse_cargo_tests(log, max_context=max_context))
        return failures

    def _parse_rustc_errors(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            m = _RUSTC_ERR_RE.match(ll.text)
            if not m:
                i += 1
                continue

            code = m.group("code")
            msg = m.group("msg").strip()
            if _CARGO_WRAPPER_ERR_RE.match(msg):
                i += 1
                continue

            start_line = ll.raw_line_no
            end_line = start_line
            ctx_lines: list[str] = [ll.text]
            loc: Location | None = None
            i += 1

            # Collect `--> file:line:col` and span/note/help lines
            while i < n:
                cur = lines[i]
                ctext = cur.text
                if _RUSTC_ERR_RE.match(ctext) or _CARGO_TEST_HDR_RE.match(ctext):
                    break
                if not ctext.strip():
                    # A blank line ends a rustc diagnostic unless followed by `= note:` / `help:`
                    if i + 1 < n and _RUSTC_SPAN_RE.match(lines[i + 1].text):
                        i += 1
                        continue
                    break

                lm = _RUSTC_LOC_RE.match(ctext)
                if lm:
                    if loc is None:
                        loc = Location(
                            file=lm.group("file").strip(),
                            line=int(lm.group("line")),
                            column=int(lm.group("col")),
                        )
                    ctx_lines.append(ctext)
                    end_line = cur.raw_line_no
                    i += 1
                    continue

                if _RUSTC_SPAN_RE.match(ctext) or ctext.startswith("   "):
                    ctx_lines.append(ctext)
                    end_line = cur.raw_line_no
                    i += 1
                    continue
                break

            # Require either an explicit E-code or a Rust `-->` location so random `error: ...` lines aren't misattributed
            if code is None and loc is None:
                continue

            target = loc.format() if loc else f"rustc ({code})"
            items.append(
                FailureItem(
                    framework=self.name,
                    target=target,
                    message=msg,
                    location=loc,
                    error_type="RustCompilerError",
                    error_code=code,
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        return items

    def _parse_cargo_tests(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        parsed_tests: set[str] = set()
        i = 0

        while i < n:
            hm = _CARGO_TEST_HDR_RE.match(lines[i].text)
            if not hm:
                i += 1
                continue

            test_name = hm.group("test").strip()
            parsed_tests.add(test_name)
            start_line = lines[i].raw_line_no
            end_line = start_line
            i += 1

            block: list[LogLine] = []
            while i < n:
                cur = lines[i]
                ctext = cur.text
                if (
                    _CARGO_TEST_HDR_RE.match(ctext)
                    or ctext.strip() == "failures:"
                    or _CARGO_TEST_RESULT_RE.match(ctext)
                ):
                    break
                block.append(cur)
                end_line = cur.raw_line_no
                i += 1

            loc: Location | None = None
            msg = "test panicked"
            for idx_b, bl in enumerate(block):
                bt = bl.text.strip()
                pm_old = _PANIC_OLD_RE.match(bt)
                if pm_old:
                    loc = Location(
                        file=pm_old.group("file").strip(),
                        line=int(pm_old.group("line")),
                        column=int(pm_old.group("col")),
                    )
                    msg = pm_old.group("msg").strip() or msg
                    break
                pm_new = _PANIC_NEW_RE.match(bt)
                if pm_new:
                    loc = Location(
                        file=pm_new.group("file").strip(),
                        line=int(pm_new.group("line")),
                        column=int(pm_new.group("col")),
                    )
                    inline_msg = pm_new.group("msg").strip()
                    if inline_msg:
                        msg = inline_msg
                    else:
                        # Rust 1.73+ prints the panic reason on the very next non-empty line
                        for nxt in block[idx_b + 1 :]:
                            nt = nxt.text.strip()
                            if nt and not nt.startswith("note: run with"):
                                msg = nt
                                break
                    break

            ctx_raw = [b.text for b in block if b.text.strip()]
            items.append(
                FailureItem(
                    framework=self.name,
                    target=test_name,
                    message=msg,
                    location=loc,
                    error_type="RustPanic",
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_raw, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        # Fallback: capture failed tests listed without stdout blocks
        for ll in lines:
            fm = _CARGO_TEST_FAIL_LINE_RE.match(ll.text)
            if fm:
                tname = fm.group("test").strip()
                if tname not in parsed_tests:
                    parsed_tests.add(tname)
                    items.append(
                        FailureItem(
                            framework=self.name,
                            target=tname,
                            message="cargo test failed",
                            error_type="RustTestFailure",
                            step=log.step_for_line(ll.raw_line_no),
                            command=log.command_for_line(ll.raw_line_no),
                            context=[ll.text],
                            raw_line_start=ll.raw_line_no,
                            raw_line_end=ll.raw_line_no,
                        )
                    )

        return items
