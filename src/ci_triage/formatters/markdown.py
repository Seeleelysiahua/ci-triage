"""GitHub PR comment & Job Summary Markdown formatter."""

from __future__ import annotations

import html
import re

from ci_triage.models import AnalysisReport, DiffReport, TrendReport

_BACKTICK_RUN_RE = re.compile(r"`+")


def _code_fence(lines: list[str]) -> str:
    """Return a backtick fence strictly longer than any backtick run in ``lines``."""
    max_run = 0
    for line in lines:
        if "`" in line:
            for match in _BACKTICK_RUN_RE.finditer(line):
                run_len = match.end() - match.start()
                if run_len > max_run:
                    max_run = run_len
    return "`" * max(3, max_run + 1)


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
        safe_target = html.escape(item.target)
        safe_loc = html.escape(loc_str)
        loc_suffix = (
            f" — <code>{safe_loc}</code>"
            if loc_str and loc_str != item.target
            else ""
        )
        occ_suffix = f" (×{item.occurrences})" if item.occurrences > 1 else ""
        out.append("<details>")
        out.append(
            f"<summary><strong>#{idx} [{html.escape(item.framework)}]</strong> "
            f"<code>{safe_target}</code>{loc_suffix}{occ_suffix}</summary>"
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
            fence = _code_fence(item.context)
            out.append("")
            out.append(f"{fence}text")
            out.extend(item.context)
            out.append(fence)
        out.append("")
        out.append("</details>")
        out.append("")

    return "\n".join(out).rstrip()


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


def _fmt_pct(pct: float | None) -> str:
    if pct is None:
        return "n/a"
    prefix = "+" if pct > 0 else ""
    return f"{prefix}{pct:.1f}%"


def format_diff_markdown(report: DiffReport) -> str:
    """Render a DiffReport as GitHub PR comment-ready Markdown."""
    s = report.summary
    icon = "⚠️ Regressions Detected" if report.regressions else "✅ No Regressions"
    delta_prefix = "+" if s.total_delta_ms > 0 else ""

    out: list[str] = [
        f"### CI Duration Diff — {icon}",
        "",
        f"- **Baseline**: `{report.baseline}` → **Current**: `{report.current}`",
        (
            f"- **Total Duration**: {_fmt_ms(s.baseline_total_ms)} → {_fmt_ms(s.current_total_ms)} "
            f"(**{delta_prefix}{_fmt_ms(s.total_delta_ms)}**, {_fmt_pct(s.total_pct_change)})"
        ),
        (
            f"- **Summary**: {s.matched_count} matched · **{s.regressed_count}** regressed · "
            f"{s.improved_count} improved · +{s.added_count} added · -{s.removed_count} removed"
        ),
    ]

    if report.regressions:
        out.extend(
            [
                "",
                "| # | Kind | Step / Test | Baseline | Current | Delta | Change |",
                "| :-: | :--- | :--- | ---: | ---: | ---: | ---: |",
            ]
        )
        for idx, r in enumerate(report.regressions, start=1):
            d_pref = "+" if r.delta_ms > 0 else ""
            out.append(
                f"| {idx} | `{r.kind}` | `{_md_escape(r.name)}` | "
                f"{_fmt_ms(r.baseline_ms)} | {_fmt_ms(r.current_ms)} | "
                f"**{d_pref}{_fmt_ms(r.delta_ms)}** | **{_fmt_pct(r.pct_change)}** |"
            )
    else:
        out.append("")
        out.append("No duration regressions matching the active threshold.")

    if report.improvements:
        shown_imp = report.improvements[:5]
        out.append("")
        out.append("<details>")
        out.append(
            f"<summary><strong>Top Improvements ({len(shown_imp)} of {s.improved_count})</strong></summary>"
        )
        out.append("")
        out.append("| # | Kind | Step / Test | Baseline | Current | Delta | Change |")
        out.append("| :-: | :--- | :--- | ---: | ---: | ---: | ---: |")
        for idx, item in enumerate(shown_imp, start=1):
            out.append(
                f"| {idx} | `{item.kind}` | `{_md_escape(item.name)}` | "
                f"{_fmt_ms(item.baseline_ms)} | {_fmt_ms(item.current_ms)} | "
                f"**{_fmt_ms(item.delta_ms)}** | **{_fmt_pct(item.pct_change)}** |"
            )
        out.append("")
        out.append("</details>")

    if report.added:
        out.append("")
        out.append("<details>")
        out.append(f"<summary><strong>Added Steps / Tests ({len(report.added)})</strong></summary>")
        out.append("")
        for item in report.added:
            out.append(f"- `[{item.kind}]` `{item.name}` — {_fmt_ms(item.duration_ms)}")
        out.append("")
        out.append("</details>")

    if report.removed:
        out.append("")
        out.append("<details>")
        out.append(f"<summary><strong>Removed Steps / Tests ({len(report.removed)})</strong></summary>")
        out.append("")
        for item in report.removed:
            out.append(f"- `[{item.kind}]` `{item.name}` — was {_fmt_ms(item.duration_ms)}")
        out.append("")
        out.append("</details>")

    return "\n".join(out)


def format_trend_markdown(report: TrendReport) -> str:
    """Render a multi-run TrendReport as GitHub-flavored Markdown."""
    icon = "⚠️ Slowdown Trend Detected" if report.entries else "✅ Stable Trend"
    totals_str = " → ".join(_fmt_ms(t) for t in report.run_totals_ms)

    out: list[str] = [
        f"### CI Duration Trend ({len(report.sources)} Runs) — {icon}",
        "",
        f"- **Run Totals**: {totals_str}",
        f"- **Tracked**: {report.total_tracked} · **Slowing**: **{report.regressed_count}**",
    ]

    if not report.entries:
        out.append("")
        out.append("No slowing trends matching the active threshold.")
        return "\n".join(out)

    out.extend(
        [
            "",
            "| # | Step / Test | First | Median | Last | Delta | Change | Trend |",
            "| :-: | :--- | ---: | ---: | ---: | ---: | ---: | :---: |",
        ]
    )
    for idx, e in enumerate(report.entries, start=1):
        d_pref = "+" if e.delta_ms > 0 else ""
        mono = " ↑" if e.monotonic_slowdown else ""
        out.append(
            f"| {idx} | `{_md_escape(e.name)}` | {_fmt_ms(e.first_ms)} | "
            f"{_fmt_ms(e.median_ms)} | {_fmt_ms(e.last_ms)} | "
            f"**{d_pref}{_fmt_ms(e.delta_ms)}** | **{_fmt_pct(e.pct_change)}** | `{e.sparkline}`{mono} |"
        )

    return "\n".join(out)
