"""Bazel / Bazelisk build, Starlark, and test failure parser (`BazelParser`).

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Detection & structural markers (strictly O(N))
_BAZEL_INFO_RE = re.compile(
    r"^(?:INFO:\s+(?:Analyzed|Found|Elapsed time:|Build completed)|Loading:\s+\d+\s+packages?\s+loaded)"
)
_BAZEL_BUILD_OK_RE = re.compile(r"^INFO:\s+Build completed successfully\b")
_BAZEL_ERROR_LOC_RE = re.compile(
    r"^ERROR:\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^:\s]+):(?P<line>\d+):(?P<col>\d+):\s*(?P<msg>.+)$"
)
_BAZEL_ERROR_LINE_RE = re.compile(r"^ERROR:\s+(?P<msg>.+)$")
_BAZEL_TARGET_FAIL_RE = re.compile(
    r"^Target\s+(?P<target>//[^\s]+)\s+failed to build\b"
)
_BAZEL_TEST_FAIL_RE = re.compile(
    r"^FAIL:\s+(?P<target>//[^\s]+)(?:\s+\(see\s+(?P<log>[^)]+)\))?"
)
_BAZEL_TEST_EXEC_FAIL_RE = re.compile(
    r"^//(?P<target>[^\s]+)\s+FAILED\s+in\s+(?P<dur>\d+(?:\.\d+)?s)"
)
_BAZEL_EXEC_SUMMARY_RE = re.compile(
    r"^Executed\s+\d+\s+out of\s+\d+\s+tests?:.*\bfail"
)
_BAZEL_TARGET_IN_MSG_RE = re.compile(
    r"(//[^\s:,'\")\]]+:[^\s,'\")\]]+|//[^\s,'\")\]]+)"
)
_BAZEL_SUB_LOC_RE = re.compile(
    r"^(?:File\s+\"(?P<pyfile>[^\"]+)\",\s+line\s+(?P<pyline>\d+)(?:,.*)?$"
    r"|(?P<cfile>(?:[A-Za-z]:[\\/]|/)?[A-Za-z0-9_./\\-]+\.(?:cc|cpp|cxx|c|h|hpp|java|kt|go|rs|py|ts|bzl|BUILD)):(?P<cline>\d+)(?::(?P<ccol>\d+))?:\s*(?:fatal\s+)?(?:error|ERROR):\s*(?P<cmsg>.+)$)"
)
_BAZEL_TEST_BLOCK_HDR_RE = re.compile(
    r"^={4,}\s+Test output for\s+(?P<target>//[^\s:]+(?::[^\s]+)?):"
)


_DETECT_LEAD_CHARS = frozenset("TF/EIL")


class BazelParser(BaseParser):
    """Parser for Bazel / Bazelisk build, action, Starlark, and test logs."""

    name = "bazel"
    aliases = ("bazelisk", "bzl")
    priority = 46

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        has_bazel_identity = False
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
                if c0 not in lead_chars:
                    continue
            else:
                text = raw.strip()
                if not text:
                    continue
                c0 = text[0]
                if c0 not in lead_chars:
                    continue

            if c0 == "T":
                if text.startswith("Target") and "//" in text and _BAZEL_TARGET_FAIL_RE.match(text):
                    return 0.95
            elif c0 == "F":
                if text.startswith("FAIL:") and "//" in text and _BAZEL_TEST_FAIL_RE.match(text):
                    return 0.95
            elif c0 == "/":
                if text.startswith("//") and "FAILED" in text and _BAZEL_TEST_EXEC_FAIL_RE.match(text):
                    return 0.95
            elif c0 == "E":
                if text.startswith("Executed") and "out of" in text and _BAZEL_EXEC_SUMMARY_RE.match(text):
                    if score < 0.90:
                        score = 0.90
                    has_bazel_identity = True
                elif (
                    text.startswith("ERROR:")
                    and ("BUILD" in text or ".bzl" in text or "failed:" in text or "//" in text)
                    and _BAZEL_ERROR_LOC_RE.match(text)
                ):
                    if score < 0.90:
                        score = 0.90
                    has_bazel_identity = True
            elif c0 == "I":
                if text.startswith("INFO:"):
                    if _BAZEL_INFO_RE.match(text):
                        if score < 0.45:
                            score = 0.45
                        has_bazel_identity = True
                    elif _BAZEL_BUILD_OK_RE.match(text):
                        if score < 0.40:
                            score = 0.40
                        has_bazel_identity = True
            else:
                if text.startswith("Loading:") and _BAZEL_INFO_RE.match(text):
                    if score < 0.45:
                        score = 0.45
                    has_bazel_identity = True

        return score if has_bazel_identity else 0.0

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []

        # Map inline `--test_output=errors` blocks to their target
        test_output_blocks: dict[str, tuple[list[str], Location | None, str | None]] = {}
        i = 0
        while i < n:
            hdr = _BAZEL_TEST_BLOCK_HDR_RE.match(lines[i].text.strip())
            if hdr:
                target = hdr.group("target")
                blk: list[str] = []
                sub_loc: Location | None = None
                sub_msg: str | None = None
                j = i + 1
                while j < n:
                    s = lines[j].text.strip()
                    if s.startswith("====" * 2) and (
                        "Test output for" in s or s.strip("=") == ""
                    ):
                        if blk and s.strip("=") == "":
                            j += 1
                            break
                        if "Test output for" in s:
                            break
                    if _BAZEL_TEST_FAIL_RE.match(s) or _BAZEL_EXEC_SUMMARY_RE.match(s):
                        break
                    if s:
                        blk.append(lines[j].text)
                        sm = _BAZEL_SUB_LOC_RE.match(s)
                        if sm and sub_loc is None:
                            if sm.group("pyfile"):
                                sub_loc = Location(
                                    file=sm.group("pyfile"),
                                    line=int(sm.group("pyline")),
                                )
                            elif sm.group("cfile"):
                                col = int(sm.group("ccol")) if sm.group("ccol") else None
                                sub_loc = Location(
                                    file=sm.group("cfile"),
                                    line=int(sm.group("cline")),
                                    column=col,
                                )
                                sub_msg = sm.group("cmsg").strip()
                        elif sub_msg is None and (
                            "AssertionError" in s
                            or "FAILED" in s
                            or "Error:" in s
                            or "expected" in s.lower()
                        ):
                            sub_msg = s
                    j += 1
                test_output_blocks[target] = (blk, sub_loc, sub_msg)
                i = j
                continue
            i += 1

        # Pass 1: Extract ERROR: build / action / Starlark failures
        seen_build_targets: set[str] = set()
        seen_test_targets: set[str] = set()
        i = 0
        while i < n:
            text = lines[i].text.strip()
            if not text:
                i += 1
                continue

            # Build/Starlark `ERROR: <file>:<line>:<col>: <msg>`
            em = _BAZEL_ERROR_LOC_RE.match(text)
            if em:
                file_path = em.group("file")
                line_no = int(em.group("line"))
                col_no = int(em.group("col"))
                msg = em.group("msg").strip()
                loc = Location(file=file_path, line=line_no, column=col_no)

                tm = _BAZEL_TARGET_IN_MSG_RE.search(msg)
                target = tm.group(1) if tm else f"{file_path}:{line_no}"
                error_type = (
                    "StarlarkError"
                    if file_path.endswith((".bzl", "BUILD", "BUILD.bazel", "WORKSPACE"))
                    else "BazelBuildError"
                )

                # Collect following indented / compiler error lines for context
                ctx_raw: list[str] = [lines[i].text]
                end_raw = lines[i].raw_line_no
                inner_loc: Location | None = None
                inner_msg: str | None = None
                j = i + 1
                while j < n and j <= i + 25:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        j += 1
                        continue
                    if (
                        _BAZEL_ERROR_LOC_RE.match(nxt_s)
                        or _BAZEL_ERROR_LINE_RE.match(nxt_s)
                        or _BAZEL_TARGET_FAIL_RE.match(nxt_s)
                        or _BAZEL_TEST_FAIL_RE.match(nxt_s)
                        or nxt_s.startswith(("INFO:", "FAILED:", "Use --verbose_failures"))
                    ):
                        break
                    ctx_raw.append(nxt)
                    end_raw = lines[j].raw_line_no
                    sm = _BAZEL_SUB_LOC_RE.match(nxt_s)
                    if sm and inner_loc is None:
                        if sm.group("cfile"):
                            col = int(sm.group("ccol")) if sm.group("ccol") else None
                            inner_loc = Location(
                                file=sm.group("cfile"),
                                line=int(sm.group("cline")),
                                column=col,
                            )
                            inner_msg = sm.group("cmsg").strip()
                        elif sm.group("pyfile"):
                            inner_loc = Location(
                                file=sm.group("pyfile"),
                                line=int(sm.group("pyline")),
                            )
                    j += 1

                final_loc = inner_loc or loc
                final_msg = f"{msg} — {inner_msg}" if inner_msg else msg
                seen_build_targets.add(target)
                items.append(
                    FailureItem(
                        framework="bazel",
                        target=target,
                        message=final_msg,
                        location=final_loc,
                        error_type=error_type,
                        step=lines[i].group,
                        context=fold_context(ctx_raw, max_lines=max_context),
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            # `Target //pkg:target failed to build` (if not already captured above)
            tf = _BAZEL_TARGET_FAIL_RE.match(text)
            if tf:
                target = tf.group("target")
                if target not in seen_build_targets:
                    seen_build_targets.add(target)
                    items.append(
                        FailureItem(
                            framework="bazel",
                            target=target,
                            message=text,
                            location=None,
                            error_type="BazelBuildError",
                            step=lines[i].group,
                            context=[lines[i].text][:max_context] if max_context > 0 else [],
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=lines[i].raw_line_no,
                        )
                    )
                i += 1
                continue

            # `FAIL: //pkg:target (see /.../test.log)`
            fail_m = _BAZEL_TEST_FAIL_RE.match(text)
            if fail_m:
                target = fail_m.group("target")
                if target not in seen_test_targets:
                    seen_test_targets.add(target)
                    log_path = fail_m.group("log")
                    blk, sub_loc, sub_msg = test_output_blocks.get(
                        target, ([], None, None)
                    )
                    ctx_src = blk if blk else [lines[i].text]
                    msg = sub_msg or (
                        f"Bazel test failed (see {log_path})"
                        if log_path
                        else f"Bazel test failed: {target}"
                    )
                    items.append(
                        FailureItem(
                            framework="bazel",
                            target=target,
                            message=msg,
                            location=sub_loc,
                            error_type="BazelTestFailure",
                            step=lines[i].group,
                            context=fold_context(ctx_src, max_lines=max_context),
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=lines[i].raw_line_no,
                        )
                    )
                i += 1
                continue

            # `//pkg:target FAILED in 2.4s` (summary fallback if no FAIL: line)
            exec_m = _BAZEL_TEST_EXEC_FAIL_RE.match(text)
            if exec_m:
                target = "//" + exec_m.group("target")
                if target not in seen_test_targets:
                    seen_test_targets.add(target)
                    blk, sub_loc, sub_msg = test_output_blocks.get(
                        target, ([], None, None)
                    )
                    ctx_src = blk if blk else [lines[i].text]
                    msg = sub_msg or f"Bazel test FAILED in {exec_m.group('dur')}"
                    items.append(
                        FailureItem(
                            framework="bazel",
                            target=target,
                            message=msg,
                            location=sub_loc,
                            error_type="BazelTestFailure",
                            step=lines[i].group,
                            context=fold_context(ctx_src, max_lines=max_context),
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=lines[i].raw_line_no,
                        )
                    )
                i += 1
                continue

            i += 1

        return items
