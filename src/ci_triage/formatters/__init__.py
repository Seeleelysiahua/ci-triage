"""Output formatters for `ci-triage` reports (text, json, markdown, sarif, html)."""

from __future__ import annotations

from ci_triage.formatters.chat_fmt import (
    format_analysis_discord,
    format_analysis_slack,
    format_batch_slack,
    format_diff_slack,
)
from ci_triage.formatters.gha_annotations import (
    format_analysis_gha,
    format_diff_gha,
    format_failure_diff_gha,
    format_flaky_gha,
)
from ci_triage.formatters.html_fmt import format_analysis_html, format_diff_html
from ci_triage.formatters.html_reports_v4 import (
    format_failure_diff_html,
    format_flaky_html,
)
from ci_triage.formatters.html_reports_v6 import (
    format_batch_html,
    format_trend_html,
)
from ci_triage.formatters.json_fmt import (
    format_analysis_json,
    format_diff_json,
    format_trend_json,
)
from ci_triage.formatters.junit_fmt import (
    format_analysis_junit,
    format_batch_junit,
)
from ci_triage.formatters.markdown import (
    format_analysis_markdown,
    format_diff_markdown,
    format_trend_markdown,
)
from ci_triage.formatters.sarif import format_analysis_sarif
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
    if fmt == "sarif":
        return format_analysis_sarif(report)
    if fmt == "html":
        return format_analysis_html(report)
    if fmt == "junit":
        return format_analysis_junit(report)
    if fmt == "gha":
        return format_analysis_gha(report)
    if fmt == "slack":
        return format_analysis_slack(report)
    if fmt == "discord":
        return format_analysis_discord(report)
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
    if fmt == "html":
        return format_diff_html(report)
    if fmt == "gha":
        return format_diff_gha(report)
    if fmt == "slack":
        return format_diff_slack(report)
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
    if fmt == "html":
        return format_trend_html(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "format_analysis_discord",
    "format_analysis_gha",
    "format_analysis_html",
    "format_analysis_json",
    "format_analysis_junit",
    "format_analysis_markdown",
    "format_analysis_report",
    "format_analysis_sarif",
    "format_analysis_slack",
    "format_analysis_text",
    "format_batch_html",
    "format_batch_junit",
    "format_batch_slack",
    "format_diff_gha",
    "format_diff_html",
    "format_diff_json",
    "format_diff_markdown",
    "format_diff_report",
    "format_diff_slack",
    "format_diff_text",
    "format_failure_diff_gha",
    "format_failure_diff_html",
    "format_flaky_gha",
    "format_flaky_html",
    "format_trend_html",
    "format_trend_json",
    "format_trend_markdown",
    "format_trend_report",
    "format_trend_text",
]
