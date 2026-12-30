"""Ruff and ESLint linter failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Ruff concise: "src/billing/tax.py:42:9: F841 [*] Local variable `subtotal` is assigned to..."
_RUFF_CONCISE_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.pyi?):(?P<line>\d+):(?P<col>\d+):\s+(?P<code>[A-Z]{1,6}\d{3,4})\s+(?:\[\*\]\s+)?(?P<msg>.+)$"
)
# Ruff full/pretty header: "F841 [*] Local variable `subtotal` is assigned to..."
_RUFF_FULL_HDR_RE = re.compile(
    r"^(?P<code>(?:[A-Z]{1,6}\d{3,4}))\s+(?:\[\*\]\s+)?(?P<msg>.+)$"
)
_RUFF_LOC_RE = re.compile(
    r"^\s*-->\s+(?P<file>(?:[A-Za-z]:)?[^\s:]+\.pyi?):(?P<line>\d+):(?P<col>\d+)\s*$"
)
_RUFF_FOUND_RE = re.compile(r"^Found\s+\d+\s+errors?\.")

# ESLint stylish file header: "/workspace/src/App.tsx" or "C:\repo\src\App.tsx"
_ESLINT_FILE_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s]+\.(?:[cm]?[jt]sx?|vue|svelte))\s*$"
)
# ESLint stylish diagnostic line: "  42:15  error  'x' is unused  @typescript-eslint/no-unused-vars"
_ESLINT_DIAG_RE = re.compile(
    r"^\s++(?P<line>\d+):(?P<col>\d+)\s++(?P<sev>error|warning)\s++(?P<msg>\S(?:.*\S)?)\s{2,}+(?P<rule>[@a-z0-9_/-]+)\s*+$"
)
# ESLint compact format: "src/App.tsx: line 42, col 15, Error - 'x' is unused (no-unused-vars)"
_ESLINT_COMPACT_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*): line (?P<line>\d+), col (?P<col>\d+), Error - \s*+(?P<msg>\S(?:.*?\S)?)(?:\s++\((?P<rule>[^()]+)\))?\s*$"
)
_ESLINT_SUMMARY_RE = re.compile(r"^[✖×]\s+\d+\s+problems?\s+\(\d+\s+errors?,\s+\d+\s+warnings?\)")


class LinterParser(BaseParser):
    """Parser for Ruff (Python) and ESLint (JS/TS) lint failures."""

    name = "linter"
    aliases = ("ruff", "eslint")
    priority = 82

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            if ".py" in text:
                if (".py:" in text or ".pyi:" in text) and _RUFF_CONCISE_RE.match(text):
                    return 0.95
                if "-->" in text and _RUFF_LOC_RE.match(text):
                    return 0.95
            c = text[0]
            if (c <= " " or c > "~") and c.isspace():
                if (
                    ":" in text
                    and ("error" in text or "warning" in text)
                    and _ESLINT_DIAG_RE.match(text)
                ):
                    return 0.95
            elif c == "✖" or c == "×":
                if _ESLINT_SUMMARY_RE.match(text):
                    return 0.95
            elif c == "F":
                if text.startswith("Found") and _RUFF_FOUND_RE.match(text):
                    score = max(score, 0.7)
            if ", Error - " in text and ": line " in text and _ESLINT_COMPACT_RE.match(text):
                return 0.95

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:ruff|eslint)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        failures: list[FailureItem] = []
        failures.extend(self._parse_ruff(log, max_context=max_context))
        failures.extend(self._parse_eslint(log, max_context=max_context))
        return failures

    def _parse_ruff(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text

            # Style 1: Concise format `path.py:line:col: CODE msg`
            cm = _RUFF_CONCISE_RE.match(text)
            if cm:
                loc = Location(
                    file=cm.group("file").strip(),
                    line=int(cm.group("line")),
                    column=int(cm.group("col")),
                )
                code = cm.group("code")
                msg = cm.group("msg").strip()
                items.append(
                    FailureItem(
                        framework="ruff",
                        target=loc.format(),
                        message=msg,
                        location=loc,
                        error_type="RuffLintError",
                        error_code=code,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                i += 1
                continue

            # Style 2: Full format `CODE msg` followed by `--> path.py:line:col`
            fm = _RUFF_FULL_HDR_RE.match(text)
            if fm and i + 1 < n:
                lm = _RUFF_LOC_RE.match(lines[i + 1].text)
                if lm:
                    code = fm.group("code")
                    msg = fm.group("msg").strip()
                    loc = Location(
                        file=lm.group("file").strip(),
                        line=int(lm.group("line")),
                        column=int(lm.group("col")),
                    )
                    start_line = ll.raw_line_no
                    end_line = lines[i + 1].raw_line_no
                    ctx_lines = [text, lines[i + 1].text]
                    i += 2
                    while i < n:
                        ct = lines[i].text
                        if not ct.strip() or _RUFF_FOUND_RE.match(ct):
                            break
                        if _RUFF_CONCISE_RE.match(ct) or (
                            _RUFF_FULL_HDR_RE.match(ct)
                            and i + 1 < n
                            and _RUFF_LOC_RE.match(lines[i + 1].text)
                        ):
                            break
                        if ct.lstrip().startswith(("|", "=", "help:")) or re.match(r"^\s*\d+\s*\|", ct):
                            ctx_lines.append(ct)
                            end_line = lines[i].raw_line_no
                            i += 1
                            continue
                        break

                    items.append(
                        FailureItem(
                            framework="ruff",
                            target=loc.format(),
                            message=msg,
                            location=loc,
                            error_type="RuffLintError",
                            error_code=code,
                            step=log.step_for_line(start_line),
                            command=log.command_for_line(start_line),
                            context=fold_context(ctx_lines, max_lines=max_context),
                            raw_line_start=start_line,
                            raw_line_end=end_line,
                        )
                    )
                    continue

            i += 1

        return items

    def _parse_eslint(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        items: list[FailureItem] = []
        current_file: str | None = None

        for ll in log.lines:
            text = ll.text
            if not text.strip():
                continue

            # Compact style
            cm = _ESLINT_COMPACT_RE.match(text)
            if cm:
                loc = Location(
                    file=cm.group("file").strip(),
                    line=int(cm.group("line")),
                    column=int(cm.group("col")),
                )
                rule = cm.group("rule")
                items.append(
                    FailureItem(
                        framework="eslint",
                        target=loc.format(),
                        message=cm.group("msg").strip(),
                        location=loc,
                        error_type="ESLintError",
                        error_code=rule,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            # Stylish file path header
            fm = _ESLINT_FILE_RE.match(text)
            if fm and not text.startswith((" ", "\t")):
                current_file = fm.group("file").strip()
                continue

            # Stylish diagnostic line (only collect `error`, ignore `warning`)
            dm = _ESLINT_DIAG_RE.match(text)
            if dm and current_file is not None:
                if dm.group("sev") != "error":
                    continue
                loc = Location(
                    file=current_file,
                    line=int(dm.group("line")),
                    column=int(dm.group("col")),
                )
                rule = dm.group("rule").strip()
                msg = dm.group("msg").strip()
                items.append(
                    FailureItem(
                        framework="eslint",
                        target=loc.format(),
                        message=msg,
                        location=loc,
                        error_type="ESLintError",
                        error_code=rule,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([current_file, text.strip()], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            if _ESLINT_SUMMARY_RE.match(text):
                current_file = None

        return items
