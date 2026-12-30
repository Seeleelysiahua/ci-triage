"""High-level orchestration for `ci-triage analyze`."""

from __future__ import annotations

import re
import time
from typing import Sequence

from ci_triage.cleaner import clean_log
from ci_triage.config import CustomRule, apply_ignore_patterns
from ci_triage.folding import deduplicate_failures
from ci_triage.models import AnalysisReport, AnalysisSummary, CleanedLog, FailureItem
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.custom_parser import CustomRulesParser
from ci_triage.registry import ParserRegistry

_EXPLICIT_EXIT_FAIL_RE = re.compile(
    r"(?:Process completed with exit code|Command failed with exit code|exited with (?:code|status)|returned non-zero exit status)\s+[1-9]\d*",
    re.IGNORECASE,
)
_MULTI_FRAMEWORK_PARSERS = frozenset(
    {"linter", "lint-ext", "jvm", "jest", "php-ruby", "elixir-dart", "py-static", "infra", "e2e-web"}
)
_SUBFRAMEWORK_ALIASES: dict[str, str] = {
    "mvn": "maven",
    "php": "phpunit",
    "ruby": "rspec",
    "exunit": "elixir",
    "mix": "elixir",
    "flutter": "dart",
    "basedpyright": "pyright",
    "k8s": "kubectl",
}


def _has_explicit_global_failure(log: CleanedLog) -> bool:
    """Return True if the log contains a hard CI-level failure signal (##[error] or non-zero exit)."""
    for ann in log.annotations:
        if ann.annotation == "error":
            return True
    for ll in log.lines:
        if "exit" in ll.text.lower() and _EXPLICIT_EXIT_FAIL_RE.search(ll.text):
            return True
    return False


def analyze_log(
    log: CleanedLog,
    *,
    framework: str = "auto",
    max_failures: int = 20,
    max_context: int = 8,
    dedupe: bool = True,
    registry: ParserRegistry | None = None,
    ignore_patterns: Sequence[str] | None = None,
    custom_rules: Sequence[CustomRule] | None = None,
    _start_time: float | None = None,
) -> AnalysisReport:
    """Run framework detection, failure parsing, and deduplication on a CleanedLog."""
    t0 = _start_time if _start_time is not None else time.perf_counter()
    reg = registry if registry is not None else create_default_registry()

    if custom_rules:
        reg.register(CustomRulesParser(list(custom_rules)))

    raw_failures: list[FailureItem] = []
    matched_frameworks: list[str] = []

    if framework != "auto":
        parser = reg.get(framework)
        if parser is None:
            available = ", ".join(reg.names())
            raise ValueError(f"Unknown framework '{framework}'. Available: {available}")
        items = parser.parse(log, max_context=max_context)
        # Scope alias selection (e.g. `--framework ruff` should not emit `eslint` items)
        req_fw = framework.lower()
        target_fw = _SUBFRAMEWORK_ALIASES.get(req_fw, req_fw)
        if req_fw in parser.aliases:
            if parser.name in _MULTI_FRAMEWORK_PARSERS:
                items = [it for it in items if it.framework == target_fw]
            elif any(it.framework == target_fw for it in items):
                items = [it for it in items if it.framework == target_fw]
        raw_failures.extend(items)
        for it in items:
            if it.framework not in matched_frameworks:
                matched_frameworks.append(it.framework)
        if not matched_frameworks:
            matched_frameworks.append(target_fw if req_fw in parser.aliases else parser.name)
    else:
        candidates = reg.detect_candidates(log)
        for parser, _score in candidates:
            items = parser.parse(log, max_context=max_context)
            if items:
                raw_failures.extend(items)
                for it in items:
                    if it.framework not in matched_frameworks:
                        matched_frameworks.append(it.framework)

        # Invoke GenericParser fallback only when no specialized framework matched cleanly,
        # OR when an explicit CI-level failure (##[error] / non-zero exit code) occurred.
        if not raw_failures and (not candidates or _has_explicit_global_failure(log)):
            fallback = reg.fallback_parser()
            if fallback is not None and fallback.detect(log) > 0.0:
                items = fallback.parse(log, max_context=max_context)
                if items:
                    raw_failures.extend(items)
                    matched_frameworks.append(fallback.name)

        # Record top detected framework even for passing logs (for visibility)
        if not matched_frameworks and candidates:
            matched_frameworks.append(candidates[0][0].name)

    if ignore_patterns and raw_failures:
        raw_failures = apply_ignore_patterns(raw_failures, ignore_patterns)

    unique_failures, total_count = deduplicate_failures(
        raw_failures,
        group_same_root_cause=dedupe,
    )

    display_failures = (
        unique_failures[:max_failures] if max_failures > 0 else unique_failures
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    status = "failed" if total_count > 0 else "passed"

    summary = AnalysisSummary(
        raw_lines=log.raw_line_count,
        cleaned_lines=len(log.lines),
        noise_lines_removed=log.noise_lines_removed,
        total_failures=total_count,
        unique_failures=len(unique_failures),
        parse_time_ms=elapsed_ms,
    )

    return AnalysisReport(
        source=log.source,
        status=status,
        frameworks=matched_frameworks,
        summary=summary,
        failures=display_failures,
    )


def analyze_text(
    raw: bytes | str,
    *,
    source: str = "<stdin>",
    framework: str = "auto",
    max_failures: int = 20,
    max_context: int = 8,
    dedupe: bool = True,
    registry: ParserRegistry | None = None,
    ignore_patterns: Sequence[str] | None = None,
    custom_rules: Sequence[CustomRule] | None = None,
) -> AnalysisReport:
    """Clean and analyze raw log bytes or string in one call."""
    t0 = time.perf_counter()
    cleaned = clean_log(raw, source=source, parse_timestamps=False)
    return analyze_log(
        cleaned,
        framework=framework,
        max_failures=max_failures,
        max_context=max_context,
        dedupe=dedupe,
        registry=registry,
        ignore_patterns=ignore_patterns,
        custom_rules=custom_rules,
        _start_time=t0,
    )
