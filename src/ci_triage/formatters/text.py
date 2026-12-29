"""Concise single-screen terminal formatter with optional ANSI styling."""

from __future__ import annotations

from ci_triage.models import AnalysisReport, DiffReport, TrendReport

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"
_MAGENTA = "\x1b[35m"


def _style(text: str, *codes: str, enabled: bool) -> str:
    if not enabled or not codes:
        return text
    return f"{''.join(codes)}{text}{_RESET}"


def format_analysis_text(report: AnalysisReport, *, color: bool = False) -> str:
    """Render an AnalysisReport as a compact, human-readable terminal summary."""
    lines: list[str] = []
    s = report.summary
    frameworks_str = ", ".join(report.frameworks) if report.frameworks else "none"

    if report.status == "failed":
        badge = _style("✖ FAILED", _BOLD, _RED, enabled=color)
    else:
        badge = _style("✔ PASSED", _BOLD, _GREEN, enabled=color)

    header = (
        f"ci-triage {badge}  "
        f"{_style(f'[{frameworks_str}]', _CYAN, enabled=color)}  "
        f"{_style(report.source, _DIM, enabled=color)}"
    )
    lines.append(header)

    stats = (
        f"Lines: {s.raw_lines:,} -> {s.cleaned_lines:,} cleaned "
        f"({s.noise_lines_removed:,} noise removed) | "
        f"Failures: {s.unique_failures} unique ({s.total_failures} total) | "
        f"{s.parse_time_ms:.1f} ms"
    )
    lines.append(_style(stats, _DIM, enabled=color))

    if not report.failures:
        lines.append("")
        lines.append(_style("No failures detected.", _GREEN, enabled=color))
        return "\n".join(lines)

    lines.append(_style("─" * 72, _DIM, enabled=color))

    for idx, item in enumerate(report.failures, start=1):
        occ_tag = (
            f" {_style(f'(x{item.occurrences})', _YELLOW, enabled=color)}"
            if item.occurrences > 1
            else ""
        )
        fw_tag = _style(f"[{item.framework}]", _MAGENTA, enabled=color)
        title = f"{_style(f'#{idx}', _BOLD, enabled=color)} {fw_tag} {_style(item.target, _BOLD, enabled=color)}{occ_tag}"
        lines.append(title)

        meta_parts: list[str] = []
        if item.step:
            meta_parts.append(f"Step: {item.step}")
        if item.command:
            meta_parts.append(f"Cmd: {item.command}")
        if meta_parts:
            lines.append(f"   {_style(' | '.join(meta_parts), _DIM, enabled=color)}")

        if item.location:
            loc_str = item.location.format()
            if item.location.function:
                loc_str = f"{loc_str} (in {item.location.function})"
            lines.append(f"   Location: {_style(loc_str, _CYAN, enabled=color)}")

        err_label = item.error_code or item.error_type or "Error"
        err_prefix = _style(f"{err_label}:", _BOLD, _RED, enabled=color)
        lines.append(f"   {err_prefix} {item.message}")

        if item.related_targets:
            shown = ", ".join(item.related_targets[:3])
            extra = len(item.related_targets) - 3
            suffix = f" (+{extra} more)" if extra > 0 else ""
            lines.append(
                f"   {_style(f'Also affected: {shown}{suffix}', _DIM, enabled=color)}"
            )

        if item.context:
            gutter = _style("│", _DIM, enabled=color)
            lines.append(f"   {_style('Context:', _DIM, enabled=color)}")
            for ctx_line in item.context:
                if ctx_line.startswith("... (") and ctx_line.endswith(") ..."):
                    lines.append(f"   {gutter} {_style(ctx_line, _YELLOW, enabled=color)}")
                else:
                    lines.append(f"   {gutter} {ctx_line}")

        if idx < len(report.failures):
            lines.append("")

    if s.unique_failures > len(report.failures):
        hidden = s.unique_failures - len(report.failures)
        lines.append("")
        lines.append(
            _style(
                f"... {hidden} additional unique failure(s) hidden (use --max-failures 0 to show all)",
                _DIM,
                enabled=color,
            )
        )

    return "\n".join(lines)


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


def _fmt_delta_ms(ms: float) -> str:
    prefix = "+" if ms > 0 else ""
    return f"{prefix}{_fmt_ms(ms)}"


def _fmt_pct(pct: float | None) -> str:
    if pct is None:
        return "n/a"
    prefix = "+" if pct > 0 else ""
    return f"{prefix}{pct:.1f}%"


def format_diff_text(report: DiffReport, *, color: bool = False) -> str:
    """Render a DiffReport as a concise single-screen terminal comparison."""
    s = report.summary
    lines: list[str] = []

    if report.regressions:
        badge = _style("▲ REGRESSIONS", _BOLD, _RED, enabled=color)
    else:
        badge = _style("✔ NO REGRESSIONS", _BOLD, _GREEN, enabled=color)

    lines.append(
        f"ci-triage diff {badge}  "
        f"{_style(f'{report.baseline} -> {report.current}', _DIM, enabled=color)}"
    )

    total_change = f"{_fmt_delta_ms(s.total_delta_ms)} ({_fmt_pct(s.total_pct_change)})"
    total_style = _RED if s.total_delta_ms > 0 else _GREEN
    thresh_parts: list[str] = []
    if report.threshold.min_pct is not None:
        thresh_parts.append(f">={report.threshold.min_pct:g}%")
    if report.threshold.min_delta_ms is not None:
        thresh_parts.append(f">={_fmt_ms(report.threshold.min_delta_ms)}")
    thresh_str = f" | Threshold: {' or '.join(thresh_parts)}" if thresh_parts else ""

    lines.append(
        f"Total: {_fmt_ms(s.baseline_total_ms)} -> {_fmt_ms(s.current_total_ms)} "
        f"{_style(total_change, _BOLD, total_style, enabled=color)} | "
        f"Matched: {s.matched_count} | Regressed: {s.regressed_count} | "
        f"Improved: {s.improved_count} | Added: {s.added_count} | Removed: {s.removed_count}"
        f"{thresh_str}"
    )
    lines.append(_style("─" * 76, _DIM, enabled=color))

    if report.regressions:
        lines.append(_style("Top Regressions (slowest first):", _BOLD, enabled=color))
        name_w = min(44, max(16, max(len(r.name) for r in report.regressions)))
        hdr = f"  {'#':>2}  {'Kind':<4}  {'Step / Test':<{name_w}}  {'Base':>8}  {'Curr':>8}  {'Delta':>9}  {'Change':>8}"
        lines.append(_style(hdr, _DIM, enabled=color))
        for idx, r in enumerate(report.regressions, start=1):
            label = r.name if len(r.name) <= name_w else r.name[: name_w - 1] + "…"
            delta_s = _style(f"{_fmt_delta_ms(r.delta_ms):>9}", _RED, enabled=color)
            pct_s = _style(f"{_fmt_pct(r.pct_change):>8}", _BOLD, _RED, enabled=color)
            lines.append(
                f"  {idx:>2}  {r.kind:<4}  {label:<{name_w}}  "
                f"{_fmt_ms(r.baseline_ms):>8}  {_fmt_ms(r.current_ms):>8}  {delta_s}  {pct_s}"
            )
    else:
        lines.append(_style("No regressions matching the active threshold.", _GREEN, enabled=color))

    if report.improvements:
        shown_imp = report.improvements[:5]
        lines.append("")
        lines.append(_style("Top Improvements (fastest speedups):", _BOLD, _GREEN, enabled=color))
        name_w = min(44, max(16, max(len(i.name) for i in shown_imp)))
        for idx, item in enumerate(shown_imp, start=1):
            label = item.name if len(item.name) <= name_w else item.name[: name_w - 1] + "…"
            delta_s = _style(f"{_fmt_delta_ms(item.delta_ms):>9}", _GREEN, enabled=color)
            pct_s = _style(f"{_fmt_pct(item.pct_change):>8}", _BOLD, _GREEN, enabled=color)
            lines.append(
                f"  {idx:>2}  {item.kind:<4}  {label:<{name_w}}  "
                f"{_fmt_ms(item.baseline_ms):>8}  {_fmt_ms(item.current_ms):>8}  {delta_s}  {pct_s}"
            )

    if report.added:
        lines.append("")
        lines.append(_style(f"Added ({len(report.added)}):", _BOLD, _CYAN, enabled=color))
        for item in report.added:
            lines.append(f"  + [{item.kind}] {item.name} ({_fmt_ms(item.duration_ms)})")

    if report.removed:
        lines.append("")
        lines.append(_style(f"Removed ({len(report.removed)}):", _BOLD, _YELLOW, enabled=color))
        for item in report.removed:
            lines.append(f"  - [{item.kind}] {item.name} (was {_fmt_ms(item.duration_ms)})")

    return "\n".join(lines)


def format_trend_text(report: TrendReport, *, color: bool = False) -> str:
    """Render a multi-run TrendReport with Unicode sparklines."""
    lines: list[str] = []
    badge = (
        _style("▲ SLOWDOWN TREND", _BOLD, _RED, enabled=color)
        if report.entries
        else _style("✔ STABLE", _BOLD, _GREEN, enabled=color)
    )
    lines.append(
        f"ci-triage trend {badge}  "
        f"{_style(f'({len(report.sources)} runs)', _DIM, enabled=color)}"
    )
    totals_str = " -> ".join(_fmt_ms(t) for t in report.run_totals_ms)
    lines.append(
        f"Run Totals: {totals_str} | Tracked: {report.total_tracked} | "
        f"Slowing: {report.regressed_count}"
    )
    lines.append(_style("─" * 80, _DIM, enabled=color))

    if not report.entries:
        lines.append(_style("No slowing trends matching the active threshold.", _GREEN, enabled=color))
        return "\n".join(lines)

    name_w = min(38, max(16, max(len(e.name) for e in report.entries)))
    hdr = (
        f"  {'#':>2}  {'Step / Test':<{name_w}}  {'First':>8}  {'Median':>8}  "
        f"{'Last':>8}  {'Delta':>9}  {'Change':>8}  Trend"
    )
    lines.append(_style(hdr, _DIM, enabled=color))
    for idx, e in enumerate(report.entries, start=1):
        label = e.name if len(e.name) <= name_w else e.name[: name_w - 1] + "…"
        mono_tag = _style(" [↑]", _YELLOW, enabled=color) if e.monotonic_slowdown else ""
        delta_s = _style(f"{_fmt_delta_ms(e.delta_ms):>9}", _RED, enabled=color)
        pct_s = _style(f"{_fmt_pct(e.pct_change):>8}", _BOLD, _RED, enabled=color)
        lines.append(
            f"  {idx:>2}  {label:<{name_w}}  {_fmt_ms(e.first_ms):>8}  "
            f"{_fmt_ms(e.median_ms):>8}  {_fmt_ms(e.last_ms):>8}  "
            f"{delta_s}  {pct_s}  {e.sparkline}{mono_tag}"
        )

    return "\n".join(lines)
