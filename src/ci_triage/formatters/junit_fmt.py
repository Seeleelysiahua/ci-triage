"""JUnit XML formatter for `ci-triage analyze` and `ci-triage batch` reports.

Generates strictly well-formed XML 1.0 JUnit reports compatible with Jenkins,
GitLab CI, Azure Pipelines, and CircleCI JUnit test report parsers.

Strictly Python 3.11+ standard library only (zero third-party dependencies).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

from ci_triage.models import AnalysisReport, FailureItem

if TYPE_CHECKING:
    from ci_triage.batch import BatchCluster, BatchReport

# XML 1.0 forbids U+0000..U+0008, U+000B, U+000C, U+000E..U+001F, U+007F,
# as well as non-characters U+FFFE and U+FFFF.
_ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")

_XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'


def sanitize_xml(text: str) -> str:
    """Strip characters that are illegal in XML 1.0 documents."""
    if not text:
        return ""
    return _ILLEGAL_XML_CHARS_RE.sub("", text)


def _format_seconds(duration_ms: float) -> str:
    """Convert milliseconds to a non-negative JUnit seconds attribute string."""
    return f"{max(0.0, duration_ms) / 1000.0:.3f}"


def _build_failure_body(
    item: FailureItem,
    *,
    fingerprint: str | None = None,
    affected_logs: list[str] | None = None,
    total_logs: int | None = None,
) -> str:
    """Build the human-readable failure body with metadata and folded context."""
    lines: list[str] = []

    if fingerprint:
        lines.append(f"Fingerprint: {fingerprint}")
    if affected_logs:
        if total_logs is not None:
            lines.append(
                f"Affected logs ({len(affected_logs)}/{total_logs}): "
                + ", ".join(affected_logs)
            )
        else:
            lines.append("Affected logs: " + ", ".join(affected_logs))

    if item.location is not None:
        loc_str = item.location.format()
        if item.location.function:
            loc_str = f"{loc_str} (in {item.location.function})"
        lines.append(f"Location: {loc_str}")
    if item.step:
        lines.append(f"Step: {item.step}")
    if item.command:
        lines.append(f"Command: {item.command}")
    if item.error_code and item.error_code != item.error_type:
        lines.append(f"Error code: {item.error_code}")
    if item.occurrences > 1:
        lines.append(f"Occurrences: {item.occurrences}")
    if item.related_targets:
        lines.append("Related targets: " + ", ".join(item.related_targets))

    if item.context:
        if lines:
            lines.append("")
        lines.extend(item.context)
    elif not lines:
        lines.append(item.message)

    return sanitize_xml("\n".join(lines))


def _append_failure_testcase(
    suite: ET.Element,
    item: FailureItem,
    *,
    fingerprint: str | None = None,
    affected_logs: list[str] | None = None,
    total_logs: int | None = None,
) -> None:
    """Append a failing `<testcase>` element with a `<failure>` child to `suite`."""
    attrs: dict[str, str] = {
        "classname": sanitize_xml(item.framework or "ci-triage"),
        "name": sanitize_xml(item.target or "failure"),
    }
    if item.location is not None and item.location.file:
        attrs["file"] = sanitize_xml(item.location.file)
        if item.location.line is not None:
            attrs["line"] = str(item.location.line)

    testcase = ET.SubElement(suite, "testcase", attrs)
    failure_type = sanitize_xml(item.error_type or item.error_code or "Failure")
    failure_msg = sanitize_xml(item.message)
    failure_el = ET.SubElement(
        testcase,
        "failure",
        {
            "type": failure_type,
            "message": failure_msg,
        },
    )
    failure_el.text = _build_failure_body(
        item,
        fingerprint=fingerprint,
        affected_logs=affected_logs,
        total_logs=total_logs,
    )


def _serialize_xml(root: ET.Element) -> str:
    """Indent and serialize an ElementTree root with an XML 1.0 UTF-8 header."""
    ET.indent(root, space="  ")
    return _XML_DECLARATION + ET.tostring(root, encoding="unicode") + "\n"


def format_analysis_junit(report: AnalysisReport) -> str:
    """Render an `AnalysisReport` as a JUnit XML document."""
    time_str = _format_seconds(report.summary.parse_time_ms)
    source_name = sanitize_xml(report.source or "stdin")

    if report.failures:
        total_tests = len(report.failures)
        total_failures = len(report.failures)
    else:
        total_tests = 1
        total_failures = 0

    root = ET.Element(
        "testsuites",
        {
            "name": "ci-triage",
            "tests": str(total_tests),
            "failures": str(total_failures),
            "time": time_str,
        },
    )
    suite = ET.SubElement(
        root,
        "testsuite",
        {
            "name": source_name,
            "tests": str(total_tests),
            "failures": str(total_failures),
            "time": time_str,
        },
    )

    if report.failures:
        for item in report.failures:
            _append_failure_testcase(suite, item)
    else:
        ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "ci-triage",
                "name": source_name,
            },
        )

    return _serialize_xml(root)


def format_batch_junit(report: BatchReport) -> str:
    """Render a `BatchReport` as a JUnit XML document."""
    time_str = _format_seconds(report.summary.parse_time_ms)
    passed_logs = [entry for entry in report.logs if entry.status == "passed"]
    clusters: list[BatchCluster] = list(report.clusters)

    total_failures = len(clusters)
    total_tests = len(clusters) + len(passed_logs)
    if total_tests == 0:
        total_tests = 1

    root = ET.Element(
        "testsuites",
        {
            "name": "ci-triage-batch",
            "tests": str(total_tests),
            "failures": str(total_failures),
            "time": time_str,
        },
    )
    suite = ET.SubElement(
        root,
        "testsuite",
        {
            "name": "ci-triage-batch",
            "tests": str(total_tests),
            "failures": str(total_failures),
            "time": time_str,
        },
    )

    for cluster in clusters:
        _append_failure_testcase(
            suite,
            cluster.item,
            fingerprint=cluster.fingerprint,
            affected_logs=cluster.affected_logs,
            total_logs=report.summary.total_logs,
        )

    for entry in passed_logs:
        ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "ci-triage-batch",
                "name": sanitize_xml(entry.source or "log"),
                "time": _format_seconds(entry.parse_time_ms),
            },
        )

    if not clusters and not passed_logs:
        ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "ci-triage-batch",
                "name": "batch",
            },
        )

    return _serialize_xml(root)


__all__ = [
    "format_analysis_junit",
    "format_batch_junit",
    "sanitize_xml",
]
