"""GitHub PR comment & Job Summary Markdown formatter."""

from __future__ import annotations

from ci_triage.models import AnalysisReport


def _md_escape(text: str) -> str:
    """Escape characters that would break Markdown table cells."""
    return text.replace("|", "\\|").replace("\n", " ").strip()


def format_analysis_markdown(report: AnalysisReport) -> str:
    """Render an AnalysisReport as collapsible GitHub-flavored Markdown."""
    s = report.summary
    frameworks_str = ", ".join(f"`{fw}`" for fw in report.frameworks) or "`none`"
    status_icon = "❌ Failed" if report.status == "failed" else "✅ Passed"

    out: list[str] = [
        f"### CI Triage Summary — {status_icon}",
        "",
        (
            f"- **Source**: `{report.source}` | **Frameworks**: {frameworks_str} | "
            f"**Noise Cleaned**: {s.raw_lines:,} → {s.cleaned_lines:,} lines "
            f"({s.parse_time_ms:.1f} ms)"
        ),
        f"- **Failures**: **{s.unique_failures}** unique ({s.total_failures} total)",
    ]

    if not report.failures:
        out.append("")
        out.append("No build or test failures detected.")
        return "\n".join(out)

    out.extend(
        [
            "",
            "| # | Framework | Target | Location | Error |",
            "| :-: | :--- | :--- | :--- | :--- |",
        ]
    )

    for idx, item in enumerate(report.failures, start=1):
        loc = f"`{_md_escape(item.location.format())}`" if item.location else "—"
        err_code = item.error_code or item.error_type or "Error"
        err_cell = _md_escape(f"{err_code}: {item.message}")
        if len(err_cell) > 100:
            err_cell = err_cell[:97] + "..."
        target_cell = f"`{_md_escape(item.target)}`"
        if item.occurrences > 1:
            target_cell += f" (×{item.occurrences})"
        out.append(
            f"| {idx} | `{item.framework}` | {target_cell} | {loc} | {err_cell} |"
        )

    out.append("")
    for idx, item in enumerate(report.failures, start=1):
        loc_str = item.location.format() if item.location else ""
        loc_suffix = (
            f" — <code>{loc_str}</code>"
            if loc_str and loc_str != item.target
            else ""
        )
        occ_suffix = f" (×{item.occurrences})" if item.occurrences > 1 else ""
        out.append("<details>")
        out.append(
            f"<summary><strong>#{idx} [{item.framework}]</strong> "
            f"<code>{item.target}</code>{loc_suffix}{occ_suffix}</summary>"
        )
        out.append("")
        if item.step or item.command:
            meta: list[str] = []
            if item.step:
                meta.append(f"**Step**: `{item.step}`")
            if item.command:
                meta.append(f"**Command**: `{item.command}`")
            out.append(" | ".join(meta))
            out.append("")
        err_label = item.error_code or item.error_type or "Error"
        out.append(f"**{err_label}**: {item.message}")
        if item.related_targets:
            shown = ", ".join(f"`{t}`" for t in item.related_targets[:5])
            extra = len(item.related_targets) - 5
            suffix = f" (+{extra} more)" if extra > 0 else ""
            out.append(f"\n**Also affected**: {shown}{suffix}")
        if item.context:
            out.append("")
            out.append("```text")
            out.extend(item.context)
            out.append("```")
        out.append("")
        out.append("</details>")
        out.append("")

    return "\n".join(out).rstrip()
