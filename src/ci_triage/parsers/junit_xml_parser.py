"""JUnit / xUnit XML report failure parser (``ci-triage analyze report.xml``)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

_XML_STARTS = ("<?xml", "<testsuites", "<testsuite")
_MAX_LINE = 400  # bound per-line regex work so matching stays strictly linear overall

# Python traceback frame: File "pkg/mod.py", line 42, in test_x
_PY_FRAME_RE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d{1,9})')
_CODE_EXTS = frozenset(
    {"py", "js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts", "go", "java", "kt", "scala", "rb", "php", "rs", "cs", "swift"}
)
_STRIP_CHARS = "()[]\"'`,;"


def _local(tag: object) -> str:
    """Strip an ``{namespace}`` prefix from an ElementTree tag."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _to_int(value: str | None) -> int | None:
    if not value:
        return None
    s = value.strip()
    return int(s) if s.isascii() and s.isdigit() and len(s) <= 9 else None


def _extract_file_line_token(text: str) -> Location | None:
    """O(N) non-backtracking scanner for ``path.ext:line[:col]`` tokens."""
    if ":" not in text:
        return None
    for raw_tok in text.split():
        tok = raw_tok.strip(_STRIP_CHARS).rstrip(":")
        if ":" not in tok or "node_modules" in tok:
            continue
        parts = tok.rsplit(":", 2)
        if len(parts) == 3 and _to_int(parts[1]) is not None and _to_int(parts[2]) is not None:
            path, line_s, col_s = parts[0], parts[1], parts[2]
        else:
            head, tail = tok.rsplit(":", 1)
            if _to_int(tail) is None:
                continue
            path, line_s, col_s = head, tail, None
        dot = path.rfind(".")
        if dot <= 0 or path[dot + 1 :].lower() not in _CODE_EXTS:
            continue
        return Location(file=path, line=_to_int(line_s), column=_to_int(col_s))
    return None


def _location_from_body(lines: list[str]) -> Location | None:
    """Best-effort ``file:line`` from a failure body (innermost Python frame wins)."""
    py_hit: Location | None = None
    other: Location | None = None
    for raw in lines:
        text = raw[:_MAX_LINE]
        if 'File "' in text:
            m = _PY_FRAME_RE.search(text)
            if m:
                py_hit = Location(file=m.group("file"), line=_to_int(m.group("line")))
                continue
        if other is None:
            other = _extract_file_line_token(text)
    return py_hit or other


class JUnitXmlParser(BaseParser):
    """Parser for JUnit-style XML reports (pytest, Surefire, Jest-junit, go-junit-report...)."""

    name = "junit"
    aliases = ("junit-xml", "xunit-xml")
    priority = 92

    def detect(self, log: CleanedLog) -> float:
        for ll in log.lines:
            head = ll.text.strip()
            if not head:
                continue
            if not head.startswith(_XML_STARTS):
                return 0.0
            text = log.text
            return 0.98 if ("<testsuite" in text or "<testcase" in text) else 0.0
        return 0.0

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        raw_xml = log.text.strip()
        # Reject XML DTD / entity declarations up front to block XXE & billion-laughs amplification.
        if not raw_xml or "<!DOCTYPE" in raw_xml or "<!ENTITY" in raw_xml:
            return []
        try:
            root = ET.fromstring(raw_xml)
        except ET.ParseError:
            return []

        items: list[FailureItem] = []
        # root.iter() yields each <testcase> exactly once, so nested suites never double-count.
        for tc in root.iter():
            if _local(tc.tag) != "testcase":
                continue
            fail = next((c for c in tc if _local(c.tag) in ("failure", "error")), None)
            if fail is None:
                continue
            items.append(self._item(tc, fail, max_context))
        return items

    @staticmethod
    def _item(tc: ET.Element, fail: ET.Element, max_context: int) -> FailureItem:
        name = (tc.attrib.get("name") or "").strip() or "<unnamed>"
        cls = (tc.attrib.get("classname") or "").strip()
        target = f"{cls}::{name}" if cls else name
        kind = _local(fail.tag)

        body_lines = [ln.rstrip() for ln in (fail.text or "").strip().splitlines()]
        first_line = next((ln.strip() for ln in body_lines if ln.strip()), "")
        message = (fail.attrib.get("message") or "").strip() or first_line or target
        error_type = fail.attrib.get("type") or ("Error" if kind == "error" else "AssertionError")

        location: Location | None = None
        tc_file = (tc.attrib.get("file") or "").strip()
        if tc_file:
            location = Location(file=tc_file, line=_to_int(tc.attrib.get("line")))
        else:
            location = _location_from_body(body_lines)

        return FailureItem(
            framework="junit",
            target=target,
            message=message,
            location=location,
            error_type=error_type,
            context=fold_context(body_lines, max_lines=max_context),
        )
