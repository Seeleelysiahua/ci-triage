"""Deterministic JSON output formatter."""

from __future__ import annotations

import json

from ci_triage.models import AnalysisReport, DiffReport, TrendReport


def format_analysis_json(report: AnalysisReport) -> str:
    """Serialize an AnalysisReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)


def format_diff_json(report: DiffReport) -> str:
    """Serialize a DiffReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)


def format_trend_json(report: TrendReport) -> str:
    """Serialize a TrendReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
