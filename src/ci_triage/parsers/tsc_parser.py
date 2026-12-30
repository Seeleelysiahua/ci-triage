"""TypeScript compiler (tsc) error parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Standard non-pretty format:
# src/components/UserCard.tsx(42,15): error TS2322: Type 'string | undefined' is not assignable...
_TSC_STANDARD_RE = re.compile(
    r"^(?P<file>[^\s(][^()]*?)\((?P<line>\d+),(?P<col>\d+)\):\s+error\s+(?P<code>TS\d+):\s+(?P<msg>.+)$"
)

# Pretty format (`tsc --pretty`):
# src/api/client.ts:87:23 - error TS2345: Argument of type 'number' is not assignable...
_TSC_PRETTY_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*?):(?P<line>\d+):(?P<col>\d+)\s+-\s+error\s+(?P<code>TS\d+):\s+(?P<msg>.+)$"
)

# Global / tsconfig error without file location:
# error TS6053: File 'tsconfig.base.json' not found.
_TSC_GLOBAL_RE = re.compile(r"^error\s+(?P<code>TS\d+):\s+(?P<msg>.+)$")

# Pretty-mode summary footer: "Found 5 errors in 3 files." or "Found 1 error in src/a.ts:12"
_TSC_FOUND_RE = re.compile(r"^Found\s+\d+\s+errors?\s+in\s+")

# Pretty-mode numbered source snippet or squiggle underline
_PRETTY_CODE_LINE_RE = re.compile(r"^\s*\d+\s+.*$")
_PRETTY_UNDERLINE_RE = re.compile(r"^\s*~+\s*$")
_PRETTY_RELATED_LOC_RE = re.compile(r"^\s+(?:[A-Za-z]:)?[^\s:]+:\d+:\d+\s*$")

# Lines that clearly terminate a tsc error continuation block
_STOP_PREFIXES = (
    "npm ERR!",
    "npm error",
    "pnpm:",
    "ELIFECYCLE",
    "error Command failed",
    "Process completed with exit code",
    "Errors  Files",
)


def _match_tsc_header(text: str) -> tuple[str | None, int | None, int | None, str, str, str] | None:
    """Match any tsc error header line.

    Returns ``(file, line, col, code, msg, style)`` or ``None``.
    """
    if "error TS" not in text:
        return None

    m = _TSC_STANDARD_RE.match(text)
    if m:
        return (
            m.group("file").strip(),
            int(m.group("line")),
            int(m.group("col")),
            m.group("code"),
            m.group("msg").strip(),
            "standard",
        )

    m = _TSC_PRETTY_RE.match(text)
    if m:
        return (
            m.group("file").strip(),
            int(m.group("line")),
            int(m.group("col")),
            m.group("code"),
            m.group("msg").strip(),
            "pretty",
        )

    m = _TSC_GLOBAL_RE.match(text)
    if m:
        return (None, None, None, m.group("code"), m.group("msg").strip(), "global")

    return None


class TscParser(BaseParser):
    """Parser for TypeScript compiler (`tsc` / `vue-tsc`) diagnostics."""

    name = "tsc"
    priority = 95

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        found_match = _TSC_FOUND_RE.match
        for ll in log.lines:
            text = ll.text
            if "error TS" in text and _match_tsc_header(text) is not None:
                return 1.0
            if score < 0.85 and text and text[0] == "F" and text.startswith("Found") and found_match(text):
                score = 0.85
        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:tsc|vue-tsc|typecheck)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        # Track non-annotated error keys so duplicated GHA ##[error] matcher echoes
        # do not inflate occurrence counts.
        seen_non_annotated: set[tuple[str | None, int | None, int | None, str]] = set()
        for ll in lines:
            if ll.annotation == "error":
                continue
            parsed = _match_tsc_header(ll.text)
            if parsed is not None:
                fpath, lineno, col, code, _msg, _style = parsed
                seen_non_annotated.add((fpath, lineno, col, code))

        failures: list[FailureItem] = []
        i = 0
        while i < n:
            ll = lines[i]
            parsed = _match_tsc_header(ll.text)
            if parsed is None:
                i += 1
                continue

            fpath, lineno, col, code, msg, style = parsed

            # Skip GHA problem-matcher echo if we already have the primary tsc line
            if ll.annotation == "error" and (fpath, lineno, col, code) in seen_non_annotated:
                i += 1
                continue

            start_line = ll.raw_line_no
            end_line = start_line
            ctx_lines: list[str] = [ll.text]
            i += 1

            # Collect elaboration tree / pretty source snippet lines
            blank_seen = 0
            while i < n:
                nxt = lines[i]
                ntext = nxt.text

                if _match_tsc_header(ntext) is not None:
                    break
                if _TSC_FOUND_RE.match(ntext) or ntext.startswith(_STOP_PREFIXES):
                    break

                if not ntext.strip():
                    blank_seen += 1
                    # Pretty mode inserts at most one blank line before code snippet or related info
                    if style == "pretty" and blank_seen <= 2 and i + 1 < n:
                        peek = lines[i + 1].text
                        if (
                            _PRETTY_CODE_LINE_RE.match(peek)
                            or _PRETTY_UNDERLINE_RE.match(peek)
                            or _PRETTY_RELATED_LOC_RE.match(peek)
                            or peek.startswith("  ")
                        ):
                            i += 1
                            continue
                    break

                if style == "standard":
                    if ntext.startswith(("  ", "\t")):
                        ctx_lines.append(ntext)
                        end_line = nxt.raw_line_no
                        i += 1
                        continue
                    break

                if style == "pretty":
                    if (
                        _PRETTY_CODE_LINE_RE.match(ntext)
                        or _PRETTY_UNDERLINE_RE.match(ntext)
                        or _PRETTY_RELATED_LOC_RE.match(ntext)
                        or ntext.startswith(("  ", "\t"))
                    ):
                        ctx_lines.append(ntext)
                        end_line = nxt.raw_line_no
                        i += 1
                        continue
                    break

                # Global error style: capture indented continuations only
                if ntext.startswith(("  ", "\t")):
                    ctx_lines.append(ntext)
                    end_line = nxt.raw_line_no
                    i += 1
                    continue
                break

            location = (
                Location(file=fpath, line=lineno, column=col)
                if fpath is not None
                else None
            )
            target = location.format() if location is not None else f"tsconfig ({code})"

            failures.append(
                FailureItem(
                    framework=self.name,
                    target=target,
                    message=msg,
                    location=location,
                    error_type="TypeScriptError",
                    error_code=code,
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        return failures
