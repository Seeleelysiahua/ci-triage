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
