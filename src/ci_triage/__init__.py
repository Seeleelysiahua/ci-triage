"""ci-triage: Deterministic CI/build log failure root-cause extraction and duration diff tool."""

from __future__ import annotations

__version__ = "0.3.1"

from ci_triage.analyzer import analyze_log, analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.config import (
    CustomRule,
    TriageConfig,
    apply_ignore_patterns,
    load_config,
)
from ci_triage.differ import diff_logs, diff_texts, parse_threshold
from ci_triage.models import (
    AnalysisReport,
    AnalysisSummary,
    CleanedLog,
    DiffEntry,
    DiffReport,
    DiffSummary,
    FailureItem,
    Location,
    LogGroup,
    LogLine,
    ThresholdSpec,
    TimingItem,
    TrendEntry,
    TrendReport,
)
from ci_triage.trend import trend_logs, trend_texts

__all__ = [
    "__version__",
    "AnalysisReport",
    "AnalysisSummary",
    "CleanedLog",
    "CustomRule",
    "DiffEntry",
    "DiffReport",
    "DiffSummary",
    "FailureItem",
    "Location",
    "LogGroup",
    "LogLine",
    "ThresholdSpec",
    "TimingItem",
    "TrendEntry",
    "TrendReport",
    "TriageConfig",
    "analyze_log",
    "analyze_text",
    "apply_ignore_patterns",
    "clean_log",
    "diff_logs",
    "diff_texts",
    "load_config",
    "parse_threshold",
    "trend_logs",
    "trend_texts",
]
