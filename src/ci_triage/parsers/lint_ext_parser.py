"""ShellCheck, Hadolint and Biome static-analysis failure parser.

All regexes are anchored and use single, non-overlapping quantifiers (linear time);
integer captures are bounded to ``\\d{1,9}``.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

_PATH = r"(?:[A-Za-z]:)?[^\s:]+"
# ShellCheck TTY: "In scripts/deploy.sh line 42:" ... "^-- SC2086 (error): msg"
_SC_HDR_RE = re.compile(r"^In (?P<file>\S.*) line (?P<line>\d{1,9}):\s*$")
_SC_MSG_RE = re.compile(
    r"^\s*\^-{2,}\s(?P<code>SC\d{4})\s\((?P<sev>[a-z]{4,7})\):\s(?P<msg>.+)$"
)
# ShellCheck GCC: "scripts/deploy.sh:42:10: error: msg [SC2086]"
_SC_GCC_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:]+):(?P<line>\d{1,9}):(?P<col>\d{1,9}):\s"
    r"(?P<sev>error|warning|note|info|style):\s(?P<msg>.+)\s\[(?P<code>SC\d{4})\]\s*$"
)
# Hadolint: "Dockerfile:12 DL3008 error: msg" (file name checked in Python)
_HADO_RE = re.compile(
    rf"^(?P<file>{_PATH}):(?P<line>\d{{1,9}})\s(?P<code>(?:DL|SC)\d{{4}})\s"
    r"(?P<sev>error|warning|info|style):\s(?P<msg>.+)$"
)
# Biome: "src/index.ts:14:5 lint/correctness/noUnusedVariables ━━━"
_BIOME_RE = re.compile(
    rf"^(?P<file>{_PATH})(?::(?P<line>\d{{1,9}}):(?P<col>\d{{1,9}}))?\s"
    r"(?P<rule>(?:lint|parse|format|assist|organizeImports|check)(?:/[A-Za-z0-9_.-]{1,80}){0,4})"
    r"[^━─\n]*[━─]{3,}"
)
_BIOME_MSG_RE = re.compile(r"^\s*[×✖!]\s+(?P<msg>\S.*)$")
_BIOME_SUMMARY_RE = re.compile(r"^(?:Checked \d{1,9} files? in|Found \d{1,9} errors?)")
_TOOL_CMD_RE = re.compile(r"\b(?:shellcheck|hadolint|biome)\b")
_FAILING = ("error", "warning")
_MAX_SCAN = 12


def _is_dockerfile(path: str) -> bool:
    base = re.split(r"[\\/]", path)[-1].lower()
    return base.startswith(("dockerfile", "containerfile")) or base.endswith(".dockerfile")


def _is_header(text: str) -> bool:
    return bool(_SC_HDR_RE.match(text) or _BIOME_RE.match(text) or _SC_GCC_RE.match(text))


class LintExtParser(BaseParser):
    """Parser for ShellCheck, Hadolint and Biome diagnostics."""

    name = "lint-ext"
    aliases = ("shellcheck", "biome", "hadolint")
    priority = 80

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            t = ll.text
            if "^--" in t and "SC" in t and _SC_MSG_RE.match(t):
                return 0.95
            if "[SC" in t and _SC_GCC_RE.match(t):
                return 0.95
            if ("━━━" in t or "───" in t) and _BIOME_RE.match(t):
                return 0.95
            if ("DL" in t or "SC" in t) and ":" in t:
                m = _HADO_RE.match(t)
                if m and _is_dockerfile(m.group("file")):
                    return 0.95
            if t.startswith("Found ") and _BIOME_SUMMARY_RE.match(t):
                score = max(score, 0.7)
        if score == 0.0 and any(_TOOL_CMD_RE.search(cmd) for _ln, cmd, _grp in log.commands):
            score = 0.35
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []

        def add(fw, loc, code, msg, etype, start, end, ctx):
            items.append(
                FailureItem(
                    framework=fw,
                    target=loc.format(),
                    message=msg.strip(),
                    location=loc,
                    error_type=etype,
                    error_code=code,
                    step=log.step_for_line(start),
                    command=log.command_for_line(start),
                    context=fold_context(ctx, max_lines=max_context),
                    raw_line_start=start,
                    raw_line_end=end,
                )
            )

        i = 0
        while i < n:
            ll = lines[i]
            text = ll.text
            start = ll.raw_line_no

            m = _SC_GCC_RE.match(text)
            if m:
                if m.group("sev") in _FAILING:
                    loc = Location(m.group("file").strip(), int(m["line"]), int(m["col"]))
                    add("shellcheck", loc, m["code"], m["msg"], "ShellCheckError", start, start, [text])
                i += 1
                continue

            m = _HADO_RE.match(text)
            if m and _is_dockerfile(m.group("file")):
                if m.group("sev") in _FAILING:
                    loc = Location(m.group("file"), int(m["line"]))
                    add("hadolint", loc, m["code"], m["msg"], "HadolintError", start, start, [text])
                i += 1
                continue

            m = _SC_HDR_RE.match(text)
            if m:
                ctx = [text]
                j = i + 1
                while j < n and j - i <= _MAX_SCAN and not _is_header(lines[j].text):
                    ctx.append(lines[j].text)
                    mm = _SC_MSG_RE.match(lines[j].text)
                    if mm:
                        if mm.group("sev") in _FAILING:
                            loc = Location(m.group("file").strip(), int(m["line"]))
                            add("shellcheck", loc, mm["code"], mm["msg"], "ShellCheckError",
                                start, lines[j].raw_line_no, ctx)
                        break
                    j += 1
                i = max(j, i + 1)
                continue

            m = _BIOME_RE.match(text)
            if m:
                ctx = [text]
                msg = None
                j = i + 1
                while j < n and j - i <= 40:
                    t = lines[j].text
                    if _is_header(t) or _BIOME_SUMMARY_RE.match(t):
                        break
                    ctx.append(t)
                    mm = _BIOME_MSG_RE.match(t)
                    if mm and msg is None:
                        msg = mm.group("msg")
                    j += 1
                line = int(m["line"]) if m["line"] else None
                col = int(m["col"]) if m["col"] else None
                loc = Location(m.group("file"), line, col)
                add("biome", loc, m["rule"], msg or m["rule"], "BiomeDiagnostic",
                    start, lines[j - 1].raw_line_no, ctx)
                i = j
                continue

            i += 1
        return items
