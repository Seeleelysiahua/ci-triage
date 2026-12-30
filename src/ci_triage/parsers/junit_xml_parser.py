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
_PY_FRAME_RE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)')
# JS/TS/Go/JVM-style "path.ext:42[:10]" (stack frame "at fn (path.ts:42:10)" or "path.go:42:")
_FILE_LINE_RE = re.compile(
    r"(?P<file>[\w./\\@-]+\.(?:py|[cm]?[jt]sx?|go|java|kt|scala|rb|php|rs|cs|swift)):"
    r"(?P<line>\d+)(?::(?P<col>\d+))?"
)


def _local(tag: object) -> str:
    """Strip an ``{namespace}`` prefix from an ElementTree tag."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _to_int(value: str | None) -> int | None:
    return int(value) if value and value.strip().isdigit() else None


def _location_from_body(lines: list[str]) -> Location | None:
    """Best-effort ``file:line`` from a failure body (innermost Python frame wins)."""
    py_hit: Location | None = None
    other: Location | None = None
    for raw in lines:
        text = raw[:_MAX_LINE]
        m = _PY_FRAME_RE.search(text)
        if m:
            py_hit = Location(file=m.group("file"), line=int(m.group("line")))
            continue
        if other is None:
            fm = _FILE_LINE_RE.search(text)
            if fm and "node_modules" not in fm.group("file"):
                other = Location(
                    file=fm.group("file"), line=int(fm.group("line")), column=_to_int(fm.group("col"))
                )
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
        try:
            root = ET.fromstring(log.text.strip())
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
