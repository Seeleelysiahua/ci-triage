"""Output formatters for `ci-triage` reports (text, json, markdown)."""

from __future__ import annotations

from ci_triage.formatters.json_fmt import format_analysis_json
from ci_triage.formatters.markdown import format_analysis_markdown
from ci_triage.formatters.text import format_analysis_text
from ci_triage.models import AnalysisReport


def format_analysis_report(
    report: AnalysisReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch an AnalysisReport to the requested output formatter."""
    if fmt == "text":
        return format_analysis_text(report, color=color)
    if fmt == "json":
        return format_analysis_json(report)
    if fmt == "markdown":
        return format_analysis_markdown(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "format_analysis_json",
    "format_analysis_markdown",
    "format_analysis_report",
    "format_analysis_text",
]
