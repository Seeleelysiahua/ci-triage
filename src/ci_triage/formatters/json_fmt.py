"""Deterministic JSON output formatter."""

from __future__ import annotations

import json

from ci_triage.models import AnalysisReport


def format_analysis_json(report: AnalysisReport) -> str:
    """Serialize an AnalysisReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
