"""Playwright & Cypress E2E web test parser (`E2EWebParser`).

Python 3.11+ stdlib only, strictly O(N) linear parsing (zero ReDoS), full
Windows (`C:\\...`) and POSIX path support. Emits `framework="playwright"` or
`framework="cypress"`.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

_NUM_ITEM_RE = re.compile(r"^[ \t]{0,6}(\d+)\)[ \t]+(\S.*)$")
_PW_RUNNING_RE = re.compile(r"^Running[ \t]+\d+[ \t]+tests?[ \t]+using[ \t]+\d+[ \t]+workers?\b")
_PW_SUMMARY_RE = re.compile(r"^[ \t]{0,6}\d+[ \t]+(?:failed|passed|flaky|skipped)\b")
_PW_PASSED_RE = re.compile(r"^\d+[ \t]+passed[ \t]+\([^)]+\)$")
_CYP_FAILING_RE = re.compile(r"^[ \t]{0,6}[1-9]\d*[ \t]+failing\b")
_CYP_PASSING_RE = re.compile(r"^[ \t]{0,6}\d+[ \t]+passing[ \t]+\(")

_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte", ".feature")
_CYP_SECTIONS = ("(Results)", "(Run Finished)", "(Screenshots)", "(Video)")
_CYP_HINTS = (".cy.", "cypress/", "cypress\\", "webpack://", "__cypress/")


def _normalize_path(raw_file: str) -> str:
    p = raw_file.strip().split("?p=", 1)[-1]
    if p.startswith("webpack://"):
        rest = p[10:]
        if "/./" in rest:
            p = rest.split("/./", 1)[1]
        else:
            p = rest[1:] if rest.startswith("/") else (rest.split("/", 1)[1] if "/" in rest else rest)
    elif p.startswith("file:///"):
        rest = p[7:]
        p = rest[1:] if len(rest) >= 3 and rest[0] == "/" and rest[2] == ":" and rest[1].isalpha() else rest
    return p.strip()


def _split_loc(raw: str) -> tuple[str, int, int | None] | None:
    p2 = raw.rsplit(":", 2)
    if len(p2) == 3 and p2[1].isdigit() and p2[2].isdigit():
        return p2[0], int(p2[1]), int(p2[2])
    p1 = raw.rsplit(":", 1)
    if len(p1) == 2 and p1[1].isdigit():
        return p1[0], int(p1[1]), None
    return None


def _parse_error(s: str) -> tuple[str, str] | None:
    head, sep, tail = s.partition(":")
    if sep and head.isidentifier() and head.endswith(("Error", "Exception")):
        return head, tail.strip()
    return None


def _parse_frame(line: str) -> tuple[Location, bool] | None:
    s = line.strip()
    if not s.startswith("at "):
        return None
    body, func = s[3:].strip(), None
    if body.endswith(")") and (idx := body.rfind("(")) != -1:
        func, body = body[:idx].strip() or None, body[idx + 1 : -1].strip()
    if (split := _split_loc(body)) is None:
        return None
    raw_file, line_no, col_no = split
    internal = any(k in raw_file for k in ("__cypress/runner", "node_modules/", "node_modules\\")) or raw_file.startswith(("node:", "internal/"))
    clean = _normalize_path(raw_file)
    return (Location(file=clean, line=line_no, column=col_no, function=func), internal) if clean.lower().endswith(_EXTS) else None


def _parse_pw_header(line: str) -> tuple[str, Location] | None:
    if (m := _NUM_ITEM_RE.match(line)) is None:
        return None
    rest = m.group(2).rstrip("─━").rstrip()
    rest = rest.rstrip("-").rstrip() if rest.endswith("---") else rest
    sep = "›" if "›" in rest else (" > " if " > " in rest else None)
    if sep is None or len(parts := [p.strip() for p in rest.split(sep) if p.strip()]) < 2:
        return None
    has_proj = parts[0].startswith("[") and parts[0].endswith("]")
    project, loc_str, titles = (parts[0], parts[1], parts[2:]) if has_proj else (None, parts[0], parts[1:])
    if (split := _split_loc(loc_str)) is None:
        return None
    clean = _normalize_path(split[0])
    if not clean.lower().endswith(_EXTS):
        return None
    loc = Location(file=clean, line=split[1], column=split[2])
    title = " › ".join(titles) if titles else clean
    return (f"{project} {title}" if project else title), loc


def _has_cyp_hint(text: str) -> bool:
    return any(h in text for h in _CYP_HINTS)


def _is_cyp_stop(s: str) -> bool:
    return bool(s) and (
        s in _CYP_SECTIONS
        or s.startswith(("┌", "├", "└", "│", "Running:"))
        or bool(_CYP_PASSING_RE.match(s) or _CYP_FAILING_RE.match(s))
    )


_DETECT_LEAD_CHARS = frozenset("RE(a0123456789")


class E2EWebParser(BaseParser):
    """Multi-framework parser for Playwright and Cypress E2E test logs."""

    name = "e2e-web"
    aliases = ("playwright", "cypress")
    priority = 49

    def detect(self, log: CleanedLog) -> float:
        pw = cyp = 0.0
        cyp_seen = False
        lead_chars = _DETECT_LEAD_CHARS
        for ll in log.lines:
            raw = ll.text
            if not raw:
                continue
            if "y" in raw and ("CypressError:" in raw or "__cypress/runner" in raw):
                return 0.95
            matched_all_specs = False
            if "!" in raw and "All specs passed!" in raw:
                if cyp < 0.55:
                    cyp = 0.55
                cyp_seen = True
                matched_all_specs = True

            c0 = raw[0]
            if c0 in lead_chars:
                s = raw.rstrip()
            elif c0.isascii():
                if c0 not in " \t\r\n\v\f":
                    continue
                s = raw.strip()
                if not s:
                    continue
                c0 = s[0]
                if c0 not in lead_chars and (c0.isascii() or not c0.isdigit()):
                    continue
            else:
                s = raw.strip()
                if not s:
                    continue
                c0 = s[0]
                if c0 not in lead_chars and (c0.isascii() or not c0.isdigit()):
                    continue

            if c0 == "R":
                if s.startswith("Running"):
                    if "worker" in s and _PW_RUNNING_RE.match(s):
                        if pw < 0.55:
                            pw = 0.55
                    elif not matched_all_specs and s.startswith("Running:") and (".cy." in s or " of " in s):
                        if cyp < 0.55:
                            cyp = 0.55
                        cyp_seen = True
            elif c0 == "E":
                if s.startswith("Error: expect(locator)"):
                    if pw < 0.85:
                        pw = 0.85
            elif c0 == "(":
                if not matched_all_specs and s in _CYP_SECTIONS:
                    if cyp < 0.55:
                        cyp = 0.55
                    cyp_seen = True
            elif c0 == "a":
                if not matched_all_specs and s.startswith("at ") and _has_cyp_hint(s):
                    if cyp < 0.92:
                        cyp = 0.92
                    cyp_seen = True
            else:
                if ")" in raw and ("›" in raw or " > " in raw) and _parse_pw_header(raw) is not None:
                    return 0.95
                if not matched_all_specs and cyp_seen and "failing" in s and _CYP_FAILING_RE.match(s):
                    return 0.95
                if pw < 0.45 and "passed" in s and s.endswith(")") and _PW_PASSED_RE.match(s):
                    pw = 0.45
        return max(pw, cyp)

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines, n = log.lines, len(log.lines)
        has_cyp = any(
            "CypressError:" in ll.text or "All specs passed!" in ll.text
            or ll.text.strip() in _CYP_SECTIONS or _has_cyp_hint(ll.text)
            for ll in lines
        )
        items: list[FailureItem] = []
        i = 0
        while i < n:
            raw = lines[i].text
            pw_hdr = _parse_pw_header(raw)
            num_m = None if pw_hdr is not None else _NUM_ITEM_RE.match(raw)
            if pw_hdr is None and num_m is None:
                i += 1
                continue
            start_raw = lines[i].raw_line_no
            step = lines[i].group or log.step_for_line(start_raw)
            block: list[str] = []
            end_raw, j = start_raw, i + 1
            while j < n:
                nxt, nxt_s = lines[j].text, lines[j].text.strip()
                if _NUM_ITEM_RE.match(nxt) or _is_cyp_stop(nxt_s):
                    break
                if (pw_hdr is not None and _PW_SUMMARY_RE.match(nxt)) or (pw_hdr is None and _PW_RUNNING_RE.match(nxt_s)):
                    break
                block.append(nxt)
                end_raw, j = lines[j].raw_line_no, j + 1
            if pw_hdr is not None:
                items.append(self._build_pw(pw_hdr[0], pw_hdr[1], block, step, start_raw, end_raw, max_context))
            elif num_m is not None and (cyp := self._build_cyp(num_m.group(2).strip(), block, step, start_raw, end_raw, max_context, has_cyp)) is not None:
                items.append(cyp)
            i = j
        return items

    def _build_pw(
        self, target: str, loc: Location, block: list[str],
        step: str | None, start: int, end: int, max_ctx: int,
    ) -> FailureItem:
        etype, msg, timeout_msg = None, "", ""
        for raw in block:
            s = raw.strip()
            if not s or s.startswith(("at ", ">", "|")):
                continue
            if (err := _parse_error(s)) is not None:
                etype, msg = err
                break
            if not timeout_msg and s.startswith("Test timeout of "):
                timeout_msg = s
        if etype is None:
            etype = "TimeoutError" if timeout_msg else "PlaywrightFailure"
            msg = timeout_msg or next((ln.strip() for ln in block if ln.strip()), f"Playwright failure in {target}")
        return FailureItem(
            framework="playwright", target=target, message=msg, location=loc, error_type=etype,
            step=step, context=fold_context([ln for ln in block if ln.strip()], max_lines=max_ctx),
            raw_line_start=start, raw_line_end=end,
        )

    def _build_cyp(
        self, first_title: str, block: list[str], step: str | None,
        start: int, end: int, max_ctx: int, has_cyp: bool,
    ) -> FailureItem | None:
        titles, body_start = [first_title.rstrip(":")], 0
        if not first_title.endswith(":"):
            for idx, raw in enumerate(block):
                if not (s := raw.strip()):
                    continue
                if _parse_error(s) is not None or s.startswith("at "):
                    break
                titles.append(s.rstrip(":"))
                body_start = idx + 1
                if s.endswith(":"):
                    break
        body, etype, msg, loc, fallback, hint = block[body_start:], None, "", None, None, False
        for raw in body:
            if not (s := raw.strip()):
                continue
            hint = hint or _has_cyp_hint(s) or "CypressError:" in s
            if (frame := _parse_frame(s)) is not None:
                floc, internal = frame
                if not internal and loc is None:
                    loc = floc
                elif fallback is None:
                    fallback = floc
                continue
            if etype is None and (err := _parse_error(s)) is not None:
                etype, msg = err
        loc = loc or fallback
        if (etype is None and loc is None) or not (has_cyp or hint):
            return None
        target = " › ".join(p for p in titles if p)
        msg = msg or next((ln.strip() for ln in body if ln.strip() and not ln.strip().startswith("at ")), f"Cypress failure in {target}")
        return FailureItem(
            framework="cypress", target=target, message=msg, location=loc, error_type=etype or "CypressFailure",
            step=step, context=fold_context([ln for ln in body if ln.strip()], max_lines=max_ctx),
            raw_line_start=start, raw_line_end=end,
        )
