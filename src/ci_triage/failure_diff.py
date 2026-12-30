"""Deterministic failure fingerprinting and cross-run failure delta comparison.

Implements `ci-triage diff-failures` using Python 3.11+ standard library only.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from typing import Any, Sequence

from ci_triage.analyzer import analyze_text
from ci_triage.config import CustomRule
from ci_triage.models import AnalysisReport, FailureItem

# Volatile memory addresses (e.g. 0x7f1234567890, 0x104a8c310, 0xdeadbeef)
_VOLATILE_ADDR_RE = re.compile(r"0[xX][0-9a-fA-F]{6,}")
_REDUNDANT_SLASH_RE = re.compile(r"(?<!:)/{2,}")
_BACKTICK_RUN_RE = re.compile(r"`+")

# ANSI color codes (matching ci_triage.formatters.text)
_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"
_MAGENTA = "\x1b[35m"


def _normalize_path(raw: str) -> str:
    """Normalize Windows/POSIX path separators, leading `./`, and whitespace."""
    s = " ".join(raw.strip().split())
    if not s:
        return ""
    s = s.replace("\\", "/")
    s = _REDUNDANT_SLASH_RE.sub("/", s)
    while "/./" in s:
        s = s.replace("/./", "/")
    while s.startswith("./"):
        s = s[2:]
    s = _VOLATILE_ADDR_RE.sub("0xADDR", s)
    return s


def _normalize_message(message: str) -> str:
    """Normalize volatile addresses, path separators, and whitespace in a message."""
    s = message.replace("\\", "/")
    s = _VOLATILE_ADDR_RE.sub("0xADDR", s)
    s = " ".join(s.strip().split())
    return s


def failure_fingerprint(item: FailureItem) -> str:
    """Compute a deterministic 16-char SHA-256 hex digest for a FailureItem.

    Normalizes volatile memory addresses (``0x...``), Windows backslashes, and
    whitespace across ``(framework, file:line or target, error_code/type, message)``
    so the same root cause across two runs produces the exact same fingerprint.
    """
    fw = item.framework.strip().lower()

    if item.location is not None and item.location.file.strip():
        norm_file = _normalize_path(item.location.file)
        if item.location.line is not None:
            loc_or_target = f"{norm_file}:{item.location.line}"
        else:
            loc_or_target = norm_file
    else:
        loc_or_target = _normalize_path(item.target)

    err_key = (item.error_code or item.error_type or "").strip()
    msg_key = _normalize_message(item.message)

    canonical = "\x1f".join((fw, loc_or_target, err_key, msg_key))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


@dataclass
class FingerprintedFailure:
    """A FailureItem paired with its deterministic 16-char root-cause fingerprint."""

    fingerprint: str
    item: FailureItem

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            **self.item.to_dict(),
        }


@dataclass(slots=True)
class FailureDiffSummary:
    """Aggregate statistics for a `ci-triage diff-failures` comparison."""

    baseline_count: int
    current_count: int
    new_count: int
    existing_count: int
    fixed_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_count": self.baseline_count,
            "current_count": self.current_count,
            "new_count": self.new_count,
            "existing_count": self.existing_count,
            "fixed_count": self.fixed_count,
        }


@dataclass
class FailureDiffReport:
    """Complete output model for `ci-triage diff-failures`."""

    baseline: str
    current: str
    summary: FailureDiffSummary
    new_failures: list[FingerprintedFailure]
    existing_failures: list[FingerprintedFailure]
    fixed_failures: list[FingerprintedFailure]
    schema_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "diff-failures",
            "baseline": self.baseline,
            "current": self.current,
            "summary": self.summary.to_dict(),
            "new_failures": [f.to_dict() for f in self.new_failures],
            "existing_failures": [f.to_dict() for f in self.existing_failures],
            "fixed_failures": [f.to_dict() for f in self.fixed_failures],
        }


def _index_failures(failures: Sequence[FailureItem]) -> dict[str, FingerprintedFailure]:
    """Index failures by deterministic fingerprint, preserving first-seen order."""
    indexed: dict[str, FingerprintedFailure] = {}
    for item in failures:
        fp = failure_fingerprint(item)
        if fp not in indexed:
            indexed[fp] = FingerprintedFailure(fingerprint=fp, item=item)
    return indexed


def diff_failure_reports(
    baseline_report: AnalysisReport,
    current_report: AnalysisReport,
) -> FailureDiffReport:
    """Compare failures between a baseline and current AnalysisReport."""
    baseline_by_fp = _index_failures(baseline_report.failures)
    current_by_fp = _index_failures(current_report.failures)

    new_failures: list[FingerprintedFailure] = []
    existing_failures: list[FingerprintedFailure] = []
    fixed_failures: list[FingerprintedFailure] = []

    for fp, ff in current_by_fp.items():
        if fp in baseline_by_fp:
            existing_failures.append(ff)
        else:
            new_failures.append(ff)

    for fp, ff in baseline_by_fp.items():
        if fp not in current_by_fp:
            fixed_failures.append(ff)

    summary = FailureDiffSummary(
        baseline_count=len(baseline_by_fp),
        current_count=len(current_by_fp),
        new_count=len(new_failures),
        existing_count=len(existing_failures),
        fixed_count=len(fixed_failures),
    )

    return FailureDiffReport(
        baseline=baseline_report.source,
        current=current_report.source,
        summary=summary,
        new_failures=new_failures,
        existing_failures=existing_failures,
        fixed_failures=fixed_failures,
    )


def diff_failure_logs(
    baseline_raw: bytes | str,
    current_raw: bytes | str,
    *,
    baseline_source: str = "baseline.log",
    current_source: str = "current.log",
    framework: str = "auto",
    max_context: int = 8,
    ignore_patterns: Sequence[str] | None = None,
    custom_rules: Sequence[CustomRule] | None = None,
) -> FailureDiffReport:
    """Analyze two raw CI logs and compute their failure delta."""
    baseline_report = analyze_text(
        baseline_raw,
        source=baseline_source,
        framework=framework,
        max_failures=0,
        max_context=max_context,
        ignore_patterns=ignore_patterns,
        custom_rules=custom_rules,
    )
    current_report = analyze_text(
        current_raw,
        source=current_source,
        framework=framework,
        max_failures=0,
        max_context=max_context,
        ignore_patterns=ignore_patterns,
        custom_rules=custom_rules,
    )
    return diff_failure_reports(baseline_report, current_report)


# ---------------------------------------------------------------------------
# Self-contained formatters (text, json, markdown)
# ---------------------------------------------------------------------------


def _style(text: str, *codes: str, enabled: bool) -> str:
    if not enabled or not codes:
        return text
    return f"{''.join(codes)}{text}{_RESET}"


def _format_failure_block_text(
    lines: list[str],
    entries: Sequence[FingerprintedFailure],
    *,
    marker: str,
    marker_color: str,
    color: bool,
    include_context: bool,
) -> None:
    for idx, ff in enumerate(entries, start=1):
        item = ff.item
        occ_tag = (
            f" {_style(f'(x{item.occurrences})', _YELLOW, enabled=color)}"
            if item.occurrences > 1
            else ""
        )
        prefix = _style(marker, _BOLD, marker_color, enabled=color)
        fw_tag = _style(f"[{item.framework}]", _MAGENTA, enabled=color)
        fp_tag = _style(f"({ff.fingerprint})", _DIM, enabled=color)
        lines.append(
            f"  {prefix} {_style(f'#{idx}', _BOLD, enabled=color)} "
            f"{fw_tag} {_style(item.target, _BOLD, enabled=color)}{occ_tag}  {fp_tag}"
        )

        if item.location:
            loc_str = item.location.format()
            if item.location.function:
                loc_str = f"{loc_str} (in {item.location.function})"
            lines.append(f"      Location: {_style(loc_str, _CYAN, enabled=color)}")

        err_label = item.error_code or item.error_type or "Error"
        err_prefix = _style(f"{err_label}:", _BOLD, marker_color, enabled=color)
        lines.append(f"      {err_prefix} {item.message}")

        if include_context and item.context:
            gutter = _style("│", _DIM, enabled=color)
            lines.append(f"      {_style('Context:', _DIM, enabled=color)}")
            for ctx_line in item.context:
                if ctx_line.startswith("... (") and ctx_line.endswith(") ..."):
                    lines.append(
                        f"      {gutter} {_style(ctx_line, _YELLOW, enabled=color)}"
                    )
                else:
                    lines.append(f"      {gutter} {ctx_line}")


def format_failure_diff_text(report: FailureDiffReport, *, color: bool = False) -> str:
    """Render a FailureDiffReport as a concise single-screen terminal summary."""
    s = report.summary
    lines: list[str] = []

    if s.new_count > 0:
        badge = _style("✖ NEW FAILURES", _BOLD, _RED, enabled=color)
    elif s.existing_count > 0:
        badge = _style("▲ PRE-EXISTING ONLY", _BOLD, _YELLOW, enabled=color)
    elif s.fixed_count > 0:
        badge = _style("✔ ALL FIXED", _BOLD, _GREEN, enabled=color)
    else:
        badge = _style("✔ NO FAILURES", _BOLD, _GREEN, enabled=color)

    lines.append(
        f"ci-triage diff-failures {badge}  "
        f"{_style(f'{report.baseline} -> {report.current}', _DIM, enabled=color)}"
    )

    stats = (
        f"Baseline: {s.baseline_count} | Current: {s.current_count} | "
        f"New: {s.new_count} | Pre-existing: {s.existing_count} | Fixed: {s.fixed_count}"
    )
    lines.append(_style(stats, _DIM, enabled=color))
    lines.append(_style("─" * 76, _DIM, enabled=color))

    if s.new_count == 0 and s.existing_count == 0 and s.fixed_count == 0:
        lines.append(
            _style("No failures detected in baseline or current run.", _GREEN, enabled=color)
        )
        return "\n".join(lines)

    has_section = False

    if report.new_failures:
        lines.append(
            _style(f"NEW FAILURES ({s.new_count}):", _BOLD, _RED, enabled=color)
        )
        _format_failure_block_text(
            lines,
            report.new_failures,
            marker="+",
            marker_color=_RED,
            color=color,
            include_context=True,
        )
        has_section = True
    else:
        lines.append(_style("No new failures introduced.", _GREEN, enabled=color))
        has_section = True

    if report.existing_failures:
        if has_section:
            lines.append("")
        lines.append(
            _style(f"PRE-EXISTING ({s.existing_count}):", _BOLD, _YELLOW, enabled=color)
        )
        _format_failure_block_text(
            lines,
            report.existing_failures,
            marker="=",
            marker_color=_YELLOW,
            color=color,
            include_context=False,
        )
        has_section = True

    if report.fixed_failures:
        if has_section:
            lines.append("")
        lines.append(
            _style(f"FIXED ({s.fixed_count}):", _BOLD, _GREEN, enabled=color)
        )
        _format_failure_block_text(
            lines,
            report.fixed_failures,
            marker="-",
            marker_color=_GREEN,
            color=color,
            include_context=False,
        )

    return "\n".join(lines)


def format_failure_diff_json(report: FailureDiffReport) -> str:
    """Serialize a FailureDiffReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)


def _code_fence(lines: Sequence[str]) -> str:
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


def _md_code(text: str) -> str:
    """Render an inline code span safely, escaping HTML/backtick edge cases."""
    cleaned = _md_escape(text)
    if any(ch in cleaned for ch in ("<", ">", "`", "&")):
        return f"<code>{html.escape(cleaned)}</code>"
    return f"`{cleaned}`"


def _append_failure_table(
    out: list[str],
    entries: Sequence[FingerprintedFailure],
) -> None:
    out.extend(
        [
            "| # | Fingerprint | Framework | Target | Location | Error |",
            "| :-: | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for idx, ff in enumerate(entries, start=1):
        item = ff.item
        loc = _md_code(item.location.format()) if item.location else "—"
        err_code = item.error_code or item.error_type or "Error"
        err_cell = _md_escape(html.escape(f"{err_code}: {item.message}", quote=False))
        if len(err_cell) > 100:
            err_cell = err_cell[:97] + "..."
        target_cell = _md_code(item.target)
        if item.occurrences > 1:
            target_cell += f" (×{item.occurrences})"
        out.append(
            f"| {idx} | `{ff.fingerprint}` | {_md_code(item.framework)} | "
            f"{target_cell} | {loc} | {err_cell} |"
        )


def format_failure_diff_markdown(report: FailureDiffReport) -> str:
    """Render a FailureDiffReport as PR-ready GitHub-flavored Markdown."""
    s = report.summary
    if s.new_count > 0:
        status_label = f"❌ {s.new_count} New Failure(s)"
    elif s.existing_count > 0:
        status_label = f"⚠️ {s.existing_count} Pre-existing Failure(s) (0 New)"
    elif s.fixed_count > 0:
        status_label = f"✅ All {s.fixed_count} Failure(s) Fixed"
    else:
        status_label = "✅ No Failures"

    out: list[str] = [
        f"### CI Failure Diff — {status_label}",
        "",
        f"- **Baseline**: {_md_code(report.baseline)} → **Current**: {_md_code(report.current)}",
        (
            f"- **Summary**: **{s.new_count}** new · {s.existing_count} pre-existing · "
            f"{s.fixed_count} fixed ({s.baseline_count} baseline → {s.current_count} current)"
        ),
    ]

    if s.new_count == 0 and s.existing_count == 0 and s.fixed_count == 0:
        out.append("")
        out.append("No failures detected in baseline or current run.")
        return "\n".join(out)

    if report.new_failures:
        out.extend(["", f"#### New Failures ({s.new_count})", ""])
        _append_failure_table(out, report.new_failures)
        out.append("")
        for idx, ff in enumerate(report.new_failures, start=1):
            item = ff.item
            loc_str = item.location.format() if item.location else ""
            safe_fw = html.escape(item.framework)
            safe_target = html.escape(item.target)
            safe_loc = html.escape(loc_str)
            safe_fp = html.escape(ff.fingerprint)
            loc_suffix = (
                f" — <code>{safe_loc}</code>"
                if loc_str and loc_str != item.target
                else ""
            )
            occ_suffix = f" (×{item.occurrences})" if item.occurrences > 1 else ""
            out.append("<details>")
            out.append(
                f"<summary><strong>#{idx} [{safe_fw}]</strong> "
                f"<code>{safe_target}</code>{loc_suffix}{occ_suffix} "
                f"(<code>{safe_fp}</code>)</summary>"
            )
            out.append("")
            if item.step or item.command:
                meta: list[str] = []
                if item.step:
                    meta.append(f"**Step**: {_md_code(item.step)}")
                if item.command:
                    meta.append(f"**Command**: {_md_code(item.command)}")
                out.append(" | ".join(meta))
                out.append("")
            err_label = html.escape(item.error_code or item.error_type or "Error", quote=False)
            safe_msg = html.escape(item.message, quote=False)
            out.append(f"**{err_label}**: {safe_msg}")
            if item.related_targets:
                shown = ", ".join(_md_code(t) for t in item.related_targets[:5])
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
    else:
        out.append("")
        out.append("No new failures introduced.")

    if report.existing_failures:
        out.append("")
        out.append("<details>")
        out.append(
            f"<summary><strong>Pre-existing Failures ({s.existing_count})</strong></summary>"
        )
        out.append("")
        _append_failure_table(out, report.existing_failures)
        out.append("")
        out.append("</details>")

    if report.fixed_failures:
        out.append("")
        out.append("<details>")
        out.append(
            f"<summary><strong>Fixed Failures ({s.fixed_count})</strong></summary>"
        )
        out.append("")
        _append_failure_table(out, report.fixed_failures)
        out.append("")
        out.append("</details>")

    return "\n".join(out).rstrip()


def format_failure_diff_report(
    report: FailureDiffReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch a FailureDiffReport to the requested output formatter."""
    if fmt == "text":
        return format_failure_diff_text(report, color=color)
    if fmt == "json":
        return format_failure_diff_json(report)
    if fmt == "markdown":
        return format_failure_diff_markdown(report)
    if fmt == "html":
        from ci_triage.formatters.html_reports_v4 import format_failure_diff_html

        return format_failure_diff_html(report)
    if fmt == "gha":
        from ci_triage.formatters.gha_annotations import format_failure_diff_gha

        return format_failure_diff_gha(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "FailureDiffReport",
    "FailureDiffSummary",
    "FingerprintedFailure",
    "diff_failure_logs",
    "diff_failure_reports",
    "failure_fingerprint",
    "format_failure_diff_json",
    "format_failure_diff_markdown",
    "format_failure_diff_report",
    "format_failure_diff_text",
]
