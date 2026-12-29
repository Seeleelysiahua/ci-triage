"""Concise single-screen terminal formatter with optional ANSI styling."""

from __future__ import annotations

from ci_triage.models import AnalysisReport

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
        badge = _style("FAILED", _BOLD, _RED, enabled=color)
    else:
        badge = _style("PASSED", _BOLD, _GREEN, enabled=color)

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
            lines.append(f"   {_style('Context:', _DIM, enabled=color)}")
            for ctx_line in item.context:
                if ctx_line.startswith("... (") and ctx_line.endswith(") ..."):
                    lines.append(f"     {_style(ctx_line, _YELLOW, enabled=color)}")
                else:
                    lines.append(f"     {ctx_line}")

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
