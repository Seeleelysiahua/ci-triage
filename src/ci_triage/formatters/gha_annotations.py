"""Native GitHub Actions workflow command annotations formatter (`--format gha`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ci_triage.failure_diff import FailureDiffReport
    from ci_triage.flaky import FlakyReport
    from ci_triage.models import AnalysisReport, DiffReport, FailureItem, Location


def _escape_data(value: str) -> str:
    """Escape GitHub Actions workflow command message data."""
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    """Escape GitHub Actions workflow command property values."""
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _normalize_path(raw: str) -> str:
    """Normalize Windows backslashes to POSIX forward slashes."""
    return raw.strip().replace("\\", "/")


def _positive_int(value: int | None) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _fmt_ms(ms: float) -> str:
    abs_ms = abs(ms)
    sign = "-" if ms < 0 else ""
    if abs_ms < 1000.0:
        return f"{sign}{abs_ms:.0f}ms"
    if abs_ms < 60_000.0:
        return f"{sign}{abs_ms / 1000.0:.2f}s"
    mins = int(abs_ms // 60_000)
    secs = (abs_ms % 60_000) / 1000.0
    return f"{sign}{mins}m{secs:04.1f}s"


def _location_props(
    location: Location | None,
) -> tuple[str | None, int | None, int | None]:
    if location is None:
        return None, None, None
    file_path = _normalize_path(location.file) if location.file else ""
    if not file_path:
        return None, None, None
    line = _positive_int(location.line)
    col = _positive_int(location.column) if line is not None else None
    return file_path, line, col


def _emit_command(
    level: str,
    message: str,
    *,
    file: str | None = None,
    line: int | None = None,
    col: int | None = None,
    title: str | None = None,
) -> str:
    props: list[str] = []
    if file:
        props.append(f"file={_escape_property(file)}")
    if line is not None:
        props.append(f"line={line}")
    if col is not None:
        props.append(f"col={col}")
    if title:
        props.append(f"title={_escape_property(title)}")
    data = _escape_data(message)
    if props:
        return f"::{level} {','.join(props)}::{data}"
    return f"::{level}::{data}"


def _failure_message(item: FailureItem) -> str:
    err_label = (item.error_code or item.error_type or "").strip()
    body = (item.message or "").strip()
    if err_label and body:
        msg = body if body.startswith(f"{err_label}:") else f"{err_label}: {body}"
    else:
        msg = body or err_label or item.target
    if item.occurrences > 1:
        msg = f"{msg} (x{item.occurrences})"
    return msg


def format_analysis_gha(report: AnalysisReport) -> str:
    """Render an AnalysisReport as GitHub Actions workflow command annotations."""
    if not report.failures:
        return _emit_command(
            "notice",
            f"No failures detected ({report.source})",
            title="ci-triage",
        )
    lines: list[str] = []
    for item in report.failures:
        file_path, line, col = _location_props(item.location)
        lines.append(
            _emit_command(
                "error",
                _failure_message(item),
                file=file_path,
                line=line,
                col=col,
                title=f"[{item.framework}] {item.target}",
            )
        )
    return "\n".join(lines)


def format_diff_gha(report: DiffReport) -> str:
    """Render a DiffReport as GitHub Actions workflow command annotations."""
    if not report.regressions:
        return _emit_command(
            "notice",
            "No duration regressions matched threshold",
            title="ci-triage diff",
        )
    lines: list[str] = []
    for entry in report.regressions:
        delta_prefix = "+" if entry.delta_ms >= 0 else ""
        delta_str = f"{delta_prefix}{_fmt_ms(entry.delta_ms)}"
        if entry.pct_change is None:
            pct_str = "n/a"
        else:
            pct_prefix = "+" if entry.pct_change >= 0 else ""
            pct_str = f"{pct_prefix}{entry.pct_change:.1f}%"
        msg = (
            f"{_fmt_ms(entry.baseline_ms)} -> {_fmt_ms(entry.current_ms)} "
            f"({delta_str}, {pct_str})"
        )
        lines.append(
            _emit_command(
                "warning",
                msg,
                title=f"CI Duration Regression: {entry.name}",
            )
        )
    return "\n".join(lines)


def format_failure_diff_gha(
    report: FailureDiffReport,
    include_existing: bool = False,
) -> str:
    """Render a FailureDiffReport as GitHub Actions workflow command annotations."""
    lines: list[str] = []
    for ff in report.new_failures:
        item = ff.item
        file_path, line, col = _location_props(item.location)
        lines.append(
            _emit_command(
                "error",
                _failure_message(item),
                file=file_path,
                line=line,
                col=col,
                title=f"[NEW] [{item.framework}] {item.target}",
            )
        )
    if include_existing:
        for ff in report.existing_failures:
            item = ff.item
            file_path, line, col = _location_props(item.location)
            lines.append(
                _emit_command(
                    "warning",
                    _failure_message(item),
                    file=file_path,
                    line=line,
                    col=col,
                    title=f"[EXISTING] [{item.framework}] {item.target}",
                )
            )
    if not report.new_failures:
        s = report.summary
        lines.append(
            _emit_command(
                "notice",
                f"No new failures ({s.existing_count} pre-existing, {s.fixed_count} fixed)",
                title="ci-triage diff-failures",
            )
        )
    return "\n".join(lines)


def format_flaky_gha(report: FlakyReport) -> str:
    """Render a FlakyReport as GitHub Actions workflow command annotations."""
    flaky_entries = [entry for entry in report.entries if entry.is_flaky]
    if not flaky_entries:
        return _emit_command(
            "notice",
            f"No flaky tests detected ({len(report.sources)} runs, {report.total_tests} tests)",
            title="ci-triage flaky",
        )
    lines: list[str] = []
    for entry in flaky_entries:
        flip_pct = f"{entry.flip_rate * 100:.0f}%"
        pass_pct = f"{entry.pass_rate * 100:.0f}%"
        msg = (
            f"{entry.flips} flips ({flip_pct}), "
            f"pass rate {pass_pct}, history {entry.history}"
        )
        lines.append(
            _emit_command(
                "warning",
                msg,
                title=f"Flaky Test: {entry.name}",
            )
        )
    return "\n".join(lines)


__all__ = [
    "_escape_data",
    "_escape_property",
    "format_analysis_gha",
    "format_diff_gha",
    "format_failure_diff_gha",
    "format_flaky_gha",
]
