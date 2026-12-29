"""Core data structures for ci-triage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class LogLine:
    """A single cleaned log line with preserved source metadata."""

    raw_line_no: int
    text: str
    timestamp: datetime | None = None
    group: str | None = None
    annotation: str | None = None  # "error" | "warning" | "notice" | "command" | None


@dataclass(slots=True)
class LogGroup:
    """A logical CI step or GitHub Actions ##[group] span."""

    name: str
    start_line: int
    end_line: int
    start_time: datetime | None = None
    end_time: datetime | None = None
    command: str | None = None
    is_nested: bool = False

    @property
    def duration_ms(self) -> float | None:
        if self.start_time is None or self.end_time is None:
            return None
        delta = (self.end_time - self.start_time).total_seconds() * 1000.0
        return max(0.0, delta)


@dataclass
class CleanedLog:
    """Normalized representation of a raw CI/build log."""

    source: str
    raw_line_count: int
    noise_lines_removed: int
    lines: list[LogLine]
    groups: list[LogGroup] = field(default_factory=list)
    commands: list[tuple[int, str, str | None]] = field(default_factory=list)
    annotations: list[LogLine] = field(default_factory=list)
    has_timestamps: bool = False
    _joined_text: str | None = field(default=None, init=False, repr=False)

    @property
    def text(self) -> str:
        """Lazily joined cleaned text for parsers that benefit from full-text search."""
        if self._joined_text is None:
            self._joined_text = "\n".join(line.text for line in self.lines)
        return self._joined_text

    def step_for_line(self, raw_line_no: int | None) -> str | None:
        """Return the innermost group name covering raw_line_no, if any."""
        if raw_line_no is None or not self.groups:
            return None
        matched: LogGroup | None = None
        for grp in self.groups:
            if grp.start_line <= raw_line_no <= grp.end_line:
                if matched is None or (grp.end_line - grp.start_line) <= (
                    matched.end_line - matched.start_line
                ):
                    matched = grp
        return matched.name if matched else None

    def command_for_line(self, raw_line_no: int | None) -> str | None:
        """Return the most recent command executed at or before raw_line_no."""
        if raw_line_no is None or not self.commands:
            return None
        last_cmd: str | None = None
        for line_no, cmd, _grp in self.commands:
            if line_no <= raw_line_no:
                last_cmd = cmd
            else:
                break
        return last_cmd


@dataclass(slots=True)
class Location:
    """Source code file location associated with a failure."""

    file: str
    line: int | None = None
    column: int | None = None
    function: str | None = None

    def format(self) -> str:
        if self.line is not None and self.column is not None:
            return f"{self.file}:{self.line}:{self.column}"
        if self.line is not None:
            return f"{self.file}:{self.line}"
        return self.file

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "function": self.function,
        }


@dataclass
class FailureItem:
    """A single extracted (and possibly deduplicated) failure root cause."""

    framework: str
    target: str
    message: str
    location: Location | None = None
    error_type: str | None = None
    error_code: str | None = None
    step: str | None = None
    command: str | None = None
    context: list[str] = field(default_factory=list)
    occurrences: int = 1
    related_targets: list[str] = field(default_factory=list)
    raw_line_start: int | None = None
    raw_line_end: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "framework": self.framework,
            "step": self.step,
            "command": self.command,
            "target": self.target,
            "location": self.location.to_dict() if self.location else None,
            "error_type": self.error_type,
            "error_code": self.error_code,
            "message": self.message,
            "occurrences": self.occurrences,
            "related_targets": list(self.related_targets),
            "context": list(self.context),
            "raw_line_start": self.raw_line_start,
            "raw_line_end": self.raw_line_end,
        }


@dataclass(slots=True)
class AnalysisSummary:
    """Aggregate statistics for a log analysis run."""

    raw_lines: int
    cleaned_lines: int
    noise_lines_removed: int
    total_failures: int
    unique_failures: int
    parse_time_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_lines": self.raw_lines,
            "cleaned_lines": self.cleaned_lines,
            "noise_lines_removed": self.noise_lines_removed,
            "total_failures": self.total_failures,
            "unique_failures": self.unique_failures,
            "parse_time_ms": round(self.parse_time_ms, 2),
        }


@dataclass
class AnalysisReport:
    """Complete output model for `ci-triage analyze`."""

    source: str
    status: str  # "failed" | "passed"
    frameworks: list[str]
    summary: AnalysisSummary
    failures: list[FailureItem]
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "analyze",
            "status": self.status,
            "source": self.source,
            "frameworks": list(self.frameworks),
            "summary": self.summary.to_dict(),
            "failures": [item.to_dict() for item in self.failures],
        }


@dataclass(slots=True)
class TimingItem:
    """A single measured CI step or test-case duration extracted from a log."""

    name: str
    kind: str  # "step" | "test"
    duration_ms: float
    source_line: int | None = None
    is_nested: bool = False


@dataclass(slots=True)
class ThresholdSpec:
    """Regression filtering threshold (OR semantics when both fields are set)."""

    min_pct: float | None = None
    min_delta_ms: float | None = None

    def matches(self, delta_ms: float, pct_change: float | None) -> bool:
        if delta_ms <= 0:
            return False
        if self.min_pct is None and self.min_delta_ms is None:
            return True
        pct_hit = self.min_pct is not None and (
            pct_change is None or pct_change >= self.min_pct
        )
        delta_hit = self.min_delta_ms is not None and delta_ms >= self.min_delta_ms
        return pct_hit or delta_hit

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_pct": self.min_pct,
            "min_delta_ms": self.min_delta_ms,
        }


@dataclass(slots=True)
class DiffEntry:
    """Duration comparison between baseline and current for a matched step/test."""

    name: str
    kind: str
    baseline_ms: float
    current_ms: float
    delta_ms: float
    pct_change: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "baseline_ms": round(self.baseline_ms, 2),
            "current_ms": round(self.current_ms, 2),
            "delta_ms": round(self.delta_ms, 2),
            "pct_change": round(self.pct_change, 2) if self.pct_change is not None else None,
        }


@dataclass(slots=True)
class UnmatchedTiming:
    """A step or test that only appeared in baseline (removed) or current (added)."""

    name: str
    kind: str
    duration_ms: float

    def to_dict(self, field_name: str) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            field_name: round(self.duration_ms, 2),
        }


@dataclass(slots=True)
class DiffSummary:
    """Aggregate summary statistics for a `ci-triage diff` comparison."""

    matched_count: int
    regressed_count: int
    improved_count: int
    added_count: int
    removed_count: int
    baseline_total_ms: float
    current_total_ms: float
    total_delta_ms: float
    total_pct_change: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched_count": self.matched_count,
            "regressed_count": self.regressed_count,
            "improved_count": self.improved_count,
            "added_count": self.added_count,
            "removed_count": self.removed_count,
            "baseline_total_ms": round(self.baseline_total_ms, 2),
            "current_total_ms": round(self.current_total_ms, 2),
            "total_delta_ms": round(self.total_delta_ms, 2),
            "total_pct_change": (
                round(self.total_pct_change, 2)
                if self.total_pct_change is not None
                else None
            ),
        }


@dataclass
class DiffReport:
    """Complete output model for `ci-triage diff`."""

    baseline: str
    current: str
    threshold: ThresholdSpec
    summary: DiffSummary
    regressions: list[DiffEntry]
    added: list[UnmatchedTiming]
    removed: list[UnmatchedTiming]
    improvements: list[DiffEntry] = field(default_factory=list)
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "diff",
            "baseline": self.baseline,
            "current": self.current,
            "threshold": self.threshold.to_dict(),
            "summary": self.summary.to_dict(),
            "regressions": [r.to_dict() for r in self.regressions],
            "improvements": [i.to_dict() for i in self.improvements],
            "added": [a.to_dict("current_ms") for a in self.added],
            "removed": [r.to_dict("baseline_ms") for r in self.removed],
        }


@dataclass(slots=True)
class TrendEntry:
    """Multi-run duration trend for a single step or test across N runs."""

    name: str
    kind: str
    series_ms: list[float | None]
    first_ms: float
    median_ms: float
    last_ms: float
    delta_ms: float
    pct_change: float | None
    sparkline: str
    monotonic_slowdown: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "series_ms": [round(v, 2) if v is not None else None for v in self.series_ms],
            "first_ms": round(self.first_ms, 2),
            "median_ms": round(self.median_ms, 2),
            "last_ms": round(self.last_ms, 2),
            "delta_ms": round(self.delta_ms, 2),
            "pct_change": round(self.pct_change, 2) if self.pct_change is not None else None,
            "sparkline": self.sparkline,
            "monotonic_slowdown": self.monotonic_slowdown,
        }


@dataclass
class TrendReport:
    """Complete output model for `ci-triage trend`."""

    sources: list[str]
    threshold: ThresholdSpec
    run_totals_ms: list[float]
    entries: list[TrendEntry]
    total_tracked: int
    regressed_count: int
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "trend",
            "sources": list(self.sources),
            "threshold": self.threshold.to_dict(),
            "summary": {
                "runs": len(self.sources),
                "total_tracked": self.total_tracked,
                "regressed_count": self.regressed_count,
                "run_totals_ms": [round(v, 2) for v in self.run_totals_ms],
            },
            "trends": [e.to_dict() for e in self.entries],
        }
