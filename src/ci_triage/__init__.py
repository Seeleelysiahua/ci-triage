"""ci-triage: Deterministic CI/build log failure root-cause extraction and duration diff tool."""

from __future__ import annotations

__version__ = "0.4.0"

from ci_triage.analyzer import analyze_log, analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.config import (
    CustomRule,
    TriageConfig,
    apply_ignore_patterns,
    load_config,
)
from ci_triage.differ import diff_logs, diff_texts, parse_threshold
from ci_triage.failure_diff import (
    FailureDiffReport,
    FailureDiffSummary,
    FingerprintedFailure,
    diff_failure_logs,
    diff_failure_reports,
    failure_fingerprint,
)
from ci_triage.flaky import (
    FlakyEntry,
    FlakyReport,
    detect_flaky_texts,
    extract_test_outcomes,
)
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
from ci_triage.pr_comment import make_sticky_marker, upsert_pr_comment, wrap_sticky_body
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
    "FailureDiffReport",
    "FailureDiffSummary",
    "FailureItem",
    "FingerprintedFailure",
    "FlakyEntry",
    "FlakyReport",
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
    "detect_flaky_texts",
    "diff_failure_logs",
    "diff_failure_reports",
    "diff_logs",
    "diff_texts",
    "extract_test_outcomes",
    "failure_fingerprint",
    "load_config",
    "make_sticky_marker",
    "parse_threshold",
    "trend_logs",
    "trend_texts",
    "upsert_pr_comment",
    "wrap_sticky_body",
]
