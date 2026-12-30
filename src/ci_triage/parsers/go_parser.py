"""Go (`go test`, `go build`, `go vet`) failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# `=== RUN   TestOrderCheckout`
_GO_RUN_RE = re.compile(r"^=== RUN\s+(?P<test>\S+)\s*$")
# `--- FAIL: TestOrderCheckout (0.14s)` (possibly indented for subtests)
_GO_FAIL_RE = re.compile(r"^\s*---\s+FAIL:\s+(?P<test>\S+)\s+\((?P<dur>[^)]+)\)\s*$")
_GO_PASS_RE = re.compile(r"^\s*---\s+(?:PASS|SKIP):\s+(?P<test>\S+)\s+\((?P<dur>[^)]+)\)\s*$")
# `FAIL\tgithub.com/acme/pkg\t0.412s` or `FAIL\tgithub.com/acme/pkg [build failed]`
_GO_PKG_FAIL_RE = re.compile(r"^FAIL\t(?P<pkg>\S+)(?:\t|\s+\[)")
_GO_PKG_HDR_RE = re.compile(r"^#\s+\S+")
_GO_OK_RE = re.compile(r"^ok\s*\t\S+")
# Test assertion line: `    order_test.go:84: expected 200, got 500`
_GO_TEST_LOC_RE = re.compile(
    r"^\s*(?P<file>(?:[A-Za-z]:)?[^\s:]+\.go):(?P<line>\d+):\s*(?P<msg>.+)$"
)
# Go compiler / vet error: `pkg/api/handler.go:53:12: undefined: ValidateToken`
_GO_COMPILE_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:|\./)?[^\s:]+\.go):(?P<line>\d+):(?P<col>\d+):\s*(?P<msg>.+)$"
)
# Panic header & goroutine frame
_GO_PANIC_RE = re.compile(r"^panic:\s*(?P<msg>.+)$")
_GO_STACK_FRAME_RE = re.compile(
    r"^\s*(?P<file>(?:[A-Za-z]:)?[^\s:]+\.go):(?P<line>\d+)(?:\s+\+0x[0-9a-f]+)?\s*$"
)
_GO_RUNTIME_HINTS = (
    "/usr/local/go/src/",
    "runtime/panic.go",
    "runtime\\panic.go",
    "testing/testing.go",
    "testing\\testing.go",
)


def _is_go_runtime(path: str) -> bool:
    return any(h in path for h in _GO_RUNTIME_HINTS)


_GO_LEAD_CHARS = frozenset("F=op")


class GoParser(BaseParser):
    """Parser for Go compiler errors, `go test` failures, and runtime panics."""

    name = "go"
    aliases = ("gotest", "golang")
    priority = 88

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            if "---" in text:
                if "FAIL:" in text and _GO_FAIL_RE.match(text):
                    return 1.0
                if ("PASS:" in text or "SKIP:" in text) and _GO_PASS_RE.match(text):
                    score = max(score, 0.75)
                    continue
            c = text[0]
            if c in _GO_LEAD_CHARS:
                if c == "F":
                    if text.startswith("FAIL\t") and _GO_PKG_FAIL_RE.match(text):
                        return 0.95
                elif c == "=":
                    if text.startswith("=== RUN") and _GO_RUN_RE.match(text):
                        score = max(score, 0.75)
                        continue
                elif c == "o":
                    if text.startswith("ok") and "\t" in text and _GO_OK_RE.match(text):
                        score = max(score, 0.65)
                        continue
                elif c == "p":
                    if text.startswith("panic:") and _GO_PANIC_RE.match(text):
                        score = max(score, 0.5)
                        continue
            if ".go:" in text and _GO_COMPILE_ERR_RE.match(text):
                score = max(score, 0.9)

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\bgo\s+(?:test|build|vet|run)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        failures: list[FailureItem] = []
        failures.extend(self._parse_compile_errors(log, max_context=max_context))
        failures.extend(self._parse_test_failures(log, max_context=max_context))
        if not failures:
            failures.extend(self._parse_panics(log, max_context=max_context))
        return failures

    def _parse_compile_errors(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        # Suppress false positives from normal log lines like `main.go:42:10: starting server`
        # inside passing `go test` runs (no `# pkg` header, `[build failed]`, or `--- FAIL:`).
        has_test_pass = False
        has_build_or_fail_signal = False
        passing_span_indices: set[int] = set()
        active_test: str | None = None
        run_line_indices: dict[str, list[int]] = {}

        for idx, ll in enumerate(lines):
            t = ll.text
            if (
                _GO_PKG_HDR_RE.match(t)
                or "[build failed]" in t
                or "[setup failed]" in t
                or _GO_PKG_FAIL_RE.match(t)
                or t.strip() == "FAIL"
            ):
                has_build_or_fail_signal = True

            rm = _GO_RUN_RE.match(t)
            if rm:
                active_test = rm.group("test")
                run_line_indices[active_test] = []
                continue

            fm = _GO_FAIL_RE.match(t)
            if fm:
                has_build_or_fail_signal = True
                if active_test == fm.group("test"):
                    active_test = None
                continue

            pm = _GO_PASS_RE.match(t)
            if pm:
                has_test_pass = True
                tname = pm.group("test")
                passing_span_indices.update(run_line_indices.pop(tname, ()))
                if active_test == tname:
                    active_test = None
                continue

            if t.strip() == "PASS" or _GO_OK_RE.match(t):
                has_test_pass = True
                active_test = None
                continue

            if active_test is not None:
                run_line_indices[active_test].append(idx)

        if has_test_pass and not has_build_or_fail_signal:
            return []

        items: list[FailureItem] = []
        i = 0

        while i < n:
            if i in passing_span_indices:
                i += 1
                continue
            ll = lines[i]
            m = _GO_COMPILE_ERR_RE.match(ll.text)
            if not m:
                i += 1
                continue

            fpath = m.group("file").removeprefix("./")
            lineno = int(m.group("line"))
            col = int(m.group("col"))
            msg = m.group("msg").strip()
            start_line = ll.raw_line_no
            end_line = start_line
            ctx_lines: list[str] = [ll.text]
            i += 1

            while i < n and lines[i].text.startswith(("\t", "    ")):
                ctx_lines.append(lines[i].text)
                end_line = lines[i].raw_line_no
                i += 1

            loc = Location(file=fpath, line=lineno, column=col)
            items.append(
                FailureItem(
                    framework=self.name,
                    target=loc.format(),
                    message=msg,
                    location=loc,
                    error_type="GoCompileError",
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )
        return items

    def _parse_test_failures(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        # Map `=== RUN <test>` output lines preceding `--- FAIL: <test>` (verbose mode)
        active_test: str | None = None
        run_buffers: dict[str, list[LogLine]] = {}
        fail_indices: list[tuple[int, str]] = []

        for idx, ll in enumerate(lines):
            text = ll.text
            rm = _GO_RUN_RE.match(text)
            if rm:
                active_test = rm.group("test")
                run_buffers[active_test] = []
                continue

            fm = _GO_FAIL_RE.match(text)
            if fm:
                tname = fm.group("test")
                fail_indices.append((idx, tname))
                if active_test == tname:
                    active_test = None
                continue

            pm = _GO_PASS_RE.match(text)
            if pm:
                if active_test == pm.group("test"):
                    active_test = None
                continue

            if text.startswith(("FAIL", "PASS", "ok\t")):
                active_test = None
                continue

            if active_test is not None:
                run_buffers[active_test].append(ll)

        # Prefer leaf subtests when a parent test only failed because its subtest failed
        failed_names = {name for _idx, name in fail_indices}
        items: list[FailureItem] = []

        for idx, tname in fail_indices:
            # Skip parent wrapper test if a direct child subtest failed AND parent has no own errors
            has_failed_child = any(other.startswith(f"{tname}/") for other in failed_names)
            pre_lines = run_buffers.get(tname, [])

            # Also collect indented lines immediately following `--- FAIL:` (non-verbose mode)
            post_lines: list[LogLine] = []
            j = idx + 1
            while j < n:
                ntext = lines[j].text
                if (
                    _GO_FAIL_RE.match(ntext)
                    or _GO_PASS_RE.match(ntext)
                    or _GO_RUN_RE.match(ntext)
                    or ntext.startswith(("FAIL", "PASS", "ok\t"))
                ):
                    break
                if ntext.startswith((" ", "\t")) or _GO_PANIC_RE.match(ntext):
                    post_lines.append(lines[j])
                    j += 1
                    continue
                break

            body = post_lines if post_lines else pre_lines
            if has_failed_child and not any(_GO_TEST_LOC_RE.match(b.text) for b in body):
                continue

            loc: Location | None = None
            msg = "go test failed"
            err_type = "GoTestFailure"

            for bl in body:
                pm_panic = _GO_PANIC_RE.match(bl.text.strip())
                if pm_panic:
                    err_type = "GoPanic"
                    msg = pm_panic.group("msg").strip()
                    continue
                lm = _GO_TEST_LOC_RE.match(bl.text)
                if lm:
                    loc = Location(file=lm.group("file").strip(), line=int(lm.group("line")))
                    if err_type != "GoPanic":
                        msg = lm.group("msg").strip()
                    break
                sm = _GO_STACK_FRAME_RE.match(bl.text)
                if sm and loc is None and not _is_go_runtime(sm.group("file")):
                    loc = Location(file=sm.group("file").strip(), line=int(sm.group("line")))

            start_line = body[0].raw_line_no if body else lines[idx].raw_line_no
            end_line = lines[idx].raw_line_no
            ctx_raw = [b.text for b in body if b.text.strip()]
            ctx_raw.append(lines[idx].text.strip())

            items.append(
                FailureItem(
                    framework=self.name,
                    target=tname,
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

        return items

    def _parse_panics(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0
        while i < n:
            pm = _GO_PANIC_RE.match(lines[i].text.strip())
            if not pm:
                i += 1
                continue
            start_line = lines[i].raw_line_no
            msg = pm.group("msg").strip()
            ctx_lines = [lines[i].text]
            loc: Location | None = None
            end_line = start_line
            i += 1
            while i < n and len(ctx_lines) < 40:
                t = lines[i].text
                if t.startswith(("FAIL\t", "exit status")):
                    break
                if t.strip():
                    ctx_lines.append(t)
                    end_line = lines[i].raw_line_no
                    sm = _GO_STACK_FRAME_RE.match(t)
                    if sm and loc is None and not _is_go_runtime(sm.group("file")):
                        loc = Location(file=sm.group("file").strip(), line=int(sm.group("line")))
                i += 1
            items.append(
                FailureItem(
                    framework=self.name,
                    target=loc.format() if loc else "go panic",
                    message=msg,
                    location=loc,
                    error_type="GoPanic",
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )
        return items
