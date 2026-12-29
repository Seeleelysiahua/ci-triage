"""High-level orchestration for `ci-triage analyze`."""

from __future__ import annotations

import time

from ci_triage.cleaner import clean_log
from ci_triage.folding import deduplicate_failures
from ci_triage.models import AnalysisReport, AnalysisSummary, CleanedLog, FailureItem
from ci_triage.parsers import create_default_registry
from ci_triage.registry import ParserRegistry


def analyze_log(
    log: CleanedLog,
    *,
    framework: str = "auto",
    max_failures: int = 20,
    max_context: int = 8,
    dedupe: bool = True,
    registry: ParserRegistry | None = None,
    _start_time: float | None = None,
) -> AnalysisReport:
    """Run framework detection, failure parsing, and deduplication on a CleanedLog."""
    t0 = _start_time if _start_time is not None else time.perf_counter()
    reg = registry if registry is not None else create_default_registry()

    raw_failures: list[FailureItem] = []
    matched_frameworks: list[str] = []

    if framework != "auto":
        parser = reg.get(framework)
        if parser is None:
            available = ", ".join(reg.names())
            raise ValueError(f"Unknown framework '{framework}'. Available: {available}")
        items = parser.parse(log, max_context=max_context)
        raw_failures.extend(items)
        for it in items:
            if it.framework not in matched_frameworks:
                matched_frameworks.append(it.framework)
        if not matched_frameworks:
            matched_frameworks.append(parser.name)
    else:
        candidates = reg.detect_candidates(log)
        for parser, _score in candidates:
            items = parser.parse(log, max_context=max_context)
            if items:
                raw_failures.extend(items)
                for it in items:
                    if it.framework not in matched_frameworks:
                        matched_frameworks.append(it.framework)

        # If no specialized parser extracted failures, try fallback parser if registered
        if not raw_failures:
            fallback = reg.fallback_parser()
            if fallback is not None and fallback.detect(log) > 0.0:
                items = fallback.parse(log, max_context=max_context)
                if items:
                    raw_failures.extend(items)
                    matched_frameworks.append(fallback.name)

        # Record top detected framework even for passing logs (for visibility)
        if not matched_frameworks and candidates:
            matched_frameworks.append(candidates[0][0].name)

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
        _start_time=t0,
    )
