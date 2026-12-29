"""Output formatters for `ci-triage` reports (text, json, markdown)."""

from __future__ import annotations

from ci_triage.formatters.json_fmt import (
    format_analysis_json,
    format_diff_json,
    format_trend_json,
)
from ci_triage.formatters.markdown import (
    format_analysis_markdown,
    format_diff_markdown,
    format_trend_markdown,
)
from ci_triage.formatters.text import (
    format_analysis_text,
    format_diff_text,
    format_trend_text,
)
from ci_triage.models import AnalysisReport, DiffReport, TrendReport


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


def format_diff_report(
    report: DiffReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch a DiffReport to the requested output formatter."""
    if fmt == "text":
        return format_diff_text(report, color=color)
    if fmt == "json":
        return format_diff_json(report)
    if fmt == "markdown":
        return format_diff_markdown(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


def format_trend_report(
    report: TrendReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch a TrendReport to the requested output formatter."""
    if fmt == "text":
        return format_trend_text(report, color=color)
    if fmt == "json":
        return format_trend_json(report)
    if fmt == "markdown":
        return format_trend_markdown(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "format_analysis_json",
    "format_analysis_markdown",
    "format_analysis_report",
    "format_analysis_text",
    "format_diff_json",
    "format_diff_markdown",
    "format_diff_report",
    "format_diff_text",
    "format_trend_json",
    "format_trend_markdown",
    "format_trend_report",
    "format_trend_text",
]
