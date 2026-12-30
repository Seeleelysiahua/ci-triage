"""ci-triage: Deterministic CI/build log failure root-cause extraction and duration diff tool."""

from __future__ import annotations

__version__ = "0.8.0"

from ci_triage.analyzer import analyze_log, analyze_text
from ci_triage.batch import (
    BatchCluster,
    BatchLogResult,
    BatchReport,
    BatchSummary,
    analyze_batch,
    discover_log_files,
)
from ci_triage.cleaner import clean_log
from ci_triage.codeowners import (
    CodeOwnerRule,
    CodeOwners,
    assign_failure_owners,
    format_owners_summary,
)
from ci_triage.completions import generate_completion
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
from ci_triage.hints import FailureHint, classify_failure, summarize_hints
from ci_triage.introspect import (
    detect_repo_ecosystems,
    list_parsers_data,
    render_starter_config,
    write_starter_config,
)
from ci_triage.io_utils import extract_zip_logs, is_zip_path, read_log_bytes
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
from ci_triage.redact import REDACTED_PLACEHOLDER, redact_report, redact_text
from ci_triage.trend import trend_logs, trend_texts

__all__ = [
    "__version__",
    "AnalysisReport",
    "AnalysisSummary",
    "BatchCluster",
    "BatchLogResult",
    "BatchReport",
    "BatchSummary",
    "CleanedLog",
    "CodeOwnerRule",
    "CodeOwners",
    "CustomRule",
    "DiffEntry",
    "DiffReport",
    "DiffSummary",
    "FailureDiffReport",
    "FailureDiffSummary",
    "FailureHint",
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
    "REDACTED_PLACEHOLDER",
    "analyze_batch",
    "analyze_log",
    "analyze_text",
    "apply_ignore_patterns",
    "assign_failure_owners",
    "clean_log",
    "classify_failure",
    "detect_flaky_texts",
    "detect_repo_ecosystems",
    "diff_failure_logs",
    "diff_failure_reports",
    "diff_logs",
    "diff_texts",
    "discover_log_files",
    "extract_test_outcomes",
    "extract_zip_logs",
    "failure_fingerprint",
    "format_owners_summary",
    "generate_completion",
    "is_zip_path",
    "list_parsers_data",
    "load_config",
    "make_sticky_marker",
    "parse_threshold",
    "read_log_bytes",
    "redact_report",
    "redact_text",
    "render_starter_config",
    "summarize_hints",
    "trend_logs",
    "trend_texts",
    "upsert_pr_comment",
    "wrap_sticky_body",
    "write_starter_config",
]
