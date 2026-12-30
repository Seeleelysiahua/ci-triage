"""Multi-log batch triage aggregator (`ci-triage batch`) for CI matrix runs.

Resolves file paths, directories, and glob patterns deterministically, runs
`analyze_text` on every discovered log, and clusters identical failures across
matrix jobs using deterministic root-cause fingerprints.

Strictly Python 3.11+ standard library only (zero third-party dependencies).
"""

from __future__ import annotations

import glob
import html
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ci_triage.analyzer import analyze_text
from ci_triage.config import CustomRule
from ci_triage.failure_diff import failure_fingerprint
from ci_triage.io_utils import extract_zip_logs, is_zip_path, read_log_bytes
from ci_triage.models import FailureItem, Location

_SUPPORTED_DIR_EXTENSIONS: frozenset[str] = frozenset({".log", ".txt", ".gz", ".bz2", ".xz", ".zip"})
_IGNORED_WALK_DIRS: frozenset[str] = frozenset(
    {".git", ".hg", ".svn", ".venv", "venv", "__pycache__", "node_modules"}
)
_BACKTICK_RUN_RE = re.compile(r"`+")

# ANSI color codes (matching ci_triage.formatters.text / failure_diff)
_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"
_MAGENTA = "\x1b[35m"


@dataclass(slots=True)
class BatchLogResult:
    """Per-log analysis summary within a batch triage run."""

    source: str
    status: str  # "failed" | "passed"
    frameworks: list[str]
    total_failures: int
    unique_failures: int
    parse_time_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "status": self.status,
            "frameworks": list(self.frameworks),
            "total_failures": self.total_failures,
            "unique_failures": self.unique_failures,
            "parse_time_ms": round(self.parse_time_ms, 2),
        }


@dataclass
class BatchCluster:
    """A deduplicated failure root cause aggregated across one or more matrix logs."""

    fingerprint: str
    item: FailureItem
    affected_logs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "affected_logs": list(self.affected_logs),
            "affected_count": len(self.affected_logs),
            **self.item.to_dict(),
        }


@dataclass(slots=True)
class BatchSummary:
    """Aggregate statistics for a `ci-triage batch` run."""

    total_logs: int
    failed_logs: int
    passed_logs: int
    total_failures: int
    unique_clusters: int
    parse_time_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_logs": self.total_logs,
            "failed_logs": self.failed_logs,
            "passed_logs": self.passed_logs,
            "total_failures": self.total_failures,
            "unique_clusters": self.unique_clusters,
            "parse_time_ms": round(self.parse_time_ms, 2),
        }


@dataclass
class BatchReport:
    """Complete output model for `ci-triage batch`."""

    summary: BatchSummary
    logs: list[BatchLogResult]
    clusters: list[BatchCluster]
    schema_version: str = "1.0"

    @property
    def status(self) -> str:
        return "failed" if self.summary.failed_logs > 0 else "passed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command": "batch",
            "status": self.status,
            "summary": self.summary.to_dict(),
            "logs": [entry.to_dict() for entry in self.logs],
            "clusters": [cluster.to_dict() for cluster in self.clusters],
        }


def _scan_directory(directory: Path) -> list[Path]:
    """Recursively discover ``*.log`` and ``*.txt`` files under ``directory``."""
    found: list[Path] = []
    for root, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_WALK_DIRS)
        root_path = Path(root)
        for fname in sorted(filenames):
            _, ext = os.path.splitext(fname)
            if ext.lower() not in _SUPPORTED_DIR_EXTENSIONS:
                continue
            candidate = root_path / fname
            if candidate.is_file():
                found.append(candidate)
    return found


def discover_log_files(targets: Sequence[str | Path]) -> list[Path]:
    """Resolve file paths, directories (``*.log``, ``*.txt``), and globs deterministically.

    Returns a sorted, deduplicated list of existing log file paths.
    Raises ``FileNotFoundError`` if an explicit non-glob path does not exist,
    and ``ValueError`` if ``targets`` is empty or resolves to zero log files.
    """
    if not targets:
        raise ValueError("No log files, directories, or glob patterns provided.")

    by_resolved: dict[Path, Path] = {}

    def _register(path: Path) -> None:
        resolved = path.resolve()
        if resolved not in by_resolved:
            by_resolved[resolved] = path

    for raw_target in targets:
        target_str = os.fspath(raw_target)
        if not target_str or not target_str.strip():
            raise ValueError("Empty log target path provided.")

        candidate = Path(target_str)
        if candidate.exists():
            if candidate.is_dir():
                for found in _scan_directory(candidate):
                    _register(found)
            elif candidate.is_file():
                _register(candidate)
            continue

        if glob.has_magic(target_str):
            for match in sorted(glob.glob(target_str, recursive=True)):
                matched_path = Path(match)
                if matched_path.is_file():
                    _register(matched_path)
                elif matched_path.is_dir():
                    for found in _scan_directory(matched_path):
                        _register(found)
            continue

        raise FileNotFoundError(f"Log path not found: {target_str}")

    if not by_resolved:
        joined = ", ".join(str(t) for t in targets)
        raise ValueError(
            f"No log files (*.log, *.txt) found for target(s): {joined}"
        )

    return [by_resolved[k] for k in sorted(by_resolved, key=lambda p: p.as_posix())]


def _clone_failure_item(item: FailureItem) -> FailureItem:
    """Create an independent copy of a FailureItem for cross-log aggregation."""
    loc_copy = (
        Location(
            file=item.location.file,
            line=item.location.line,
            column=item.location.column,
            function=item.location.function,
        )
        if item.location is not None
        else None
    )
    return FailureItem(
        framework=item.framework,
        target=item.target,
        message=item.message,
        location=loc_copy,
        error_type=item.error_type,
        error_code=item.error_code,
        step=item.step,
        command=item.command,
        context=list(item.context),
        occurrences=item.occurrences,
        related_targets=list(item.related_targets),
        raw_line_start=item.raw_line_start,
        raw_line_end=item.raw_line_end,
    )


def _merge_cluster_item(existing: FailureItem, incoming: FailureItem) -> None:
    """Merge occurrence counts and metadata from an identical fingerprinted failure."""
    existing.occurrences += incoming.occurrences

    if incoming.target != existing.target and incoming.target not in existing.related_targets:
        existing.related_targets.append(incoming.target)
    for rel in incoming.related_targets:
        if rel != existing.target and rel not in existing.related_targets:
            existing.related_targets.append(rel)

    if existing.location is None and incoming.location is not None:
        existing.location = Location(
            file=incoming.location.file,
            line=incoming.location.line,
            column=incoming.location.column,
            function=incoming.location.function,
        )
    if not existing.context and incoming.context:
        existing.context = list(incoming.context)
    if existing.step is None and incoming.step is not None:
        existing.step = incoming.step
    if existing.command is None and incoming.command is not None:
        existing.command = incoming.command


def analyze_batch(
    paths: Sequence[str | Path],
    *,
    framework: str = "auto",
    max_failures: int = 20,
    max_context: int = 8,
    ignore_patterns: Sequence[str] | None = None,
    custom_rules: Sequence[CustomRule] | None = None,
) -> BatchReport:
    """Analyze multiple CI logs and cluster identical root causes across matrix jobs."""
    if max_failures < 0:
        raise ValueError("max_failures must be >= 0.")
    if max_context < 0:
        raise ValueError("max_context must be >= 0.")

    t0 = time.perf_counter()
    discovered = discover_log_files(paths)

    from ci_triage.parsers import create_default_registry

    shared_registry = create_default_registry()
    log_results: list[BatchLogResult] = []
    clusters_by_fp: dict[str, BatchCluster] = {}
    affected_sets: dict[str, set[str]] = {}

    for log_path in discovered:
        entries: list[tuple[str, bytes]] = (
            extract_zip_logs(log_path)
            if is_zip_path(log_path)
            else [(str(log_path), read_log_bytes(log_path))]
        )
        for source, raw_bytes in entries:
            report = analyze_text(
                raw_bytes,
                source=source,
                framework=framework,
                max_failures=0,
                max_context=max_context,
                registry=shared_registry,
                ignore_patterns=ignore_patterns,
                custom_rules=custom_rules,
            )

            log_results.append(
                BatchLogResult(
                    source=source,
                    status=report.status,
                    frameworks=list(report.frameworks),
                    total_failures=report.summary.total_failures,
                    unique_failures=report.summary.unique_failures,
                    parse_time_ms=report.summary.parse_time_ms,
                )
            )

            for item in report.failures:
                fp = failure_fingerprint(item)
                existing_cluster = clusters_by_fp.get(fp)
                if existing_cluster is None:
                    clusters_by_fp[fp] = BatchCluster(
                        fingerprint=fp,
                        item=_clone_failure_item(item),
                        affected_logs=[source],
                    )
                    affected_sets[fp] = {source}
                else:
                    _merge_cluster_item(existing_cluster.item, item)
                    seen_logs = affected_sets[fp]
                    if source not in seen_logs:
                        seen_logs.add(source)
                        existing_cluster.affected_logs.append(source)

    all_clusters = sorted(
        clusters_by_fp.values(),
        key=lambda c: (
            -len(c.affected_logs),
            -c.item.occurrences,
            c.item.framework,
            c.item.target,
            c.fingerprint,
        ),
    )
    displayed_clusters = (
        all_clusters[:max_failures] if max_failures > 0 else all_clusters
    )

    failed_logs = sum(1 for r in log_results if r.status == "failed")
    passed_logs = len(log_results) - failed_logs
    total_failures = sum(r.total_failures for r in log_results)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    summary = BatchSummary(
        total_logs=len(log_results),
        failed_logs=failed_logs,
        passed_logs=passed_logs,
        total_failures=total_failures,
        unique_clusters=len(all_clusters),
        parse_time_ms=elapsed_ms,
    )

    return BatchReport(
        summary=summary,
        logs=log_results,
        clusters=displayed_clusters,
    )


# ---------------------------------------------------------------------------
# Self-contained formatters (text, json, markdown)
# ---------------------------------------------------------------------------


def _style(text: str, *codes: str, enabled: bool) -> str:
    if not enabled or not codes:
        return text
    return f"{''.join(codes)}{text}{_RESET}"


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
    if "<" in cleaned or ">" in cleaned or "`" in cleaned or "&" in cleaned:
        return f"<code>{html.escape(cleaned)}</code>"
    return f"`{cleaned}`"


def format_batch_text(report: BatchReport, *, color: bool = False) -> str:
    """Render a BatchReport as a concise single-screen terminal summary."""
    s = report.summary
    lines: list[str] = []

    if s.failed_logs > 0:
        badge = _style(
            f"✖ FAILED ({s.failed_logs}/{s.total_logs} logs)",
            _BOLD,
            _RED,
            enabled=color,
        )
    else:
        badge = _style(
            f"✔ PASSED ({s.total_logs}/{s.total_logs} logs)",
            _BOLD,
            _GREEN,
            enabled=color,
        )

    lines.append(f"ci-triage batch {badge}")
    stats = (
        f"Logs: {s.total_logs} ({s.failed_logs} failed, {s.passed_logs} passed) | "
        f"Failures: {s.total_failures} total -> {s.unique_clusters} unique cluster(s) | "
        f"Time: {s.parse_time_ms:.1f}ms"
    )
    lines.append(_style(stats, _DIM, enabled=color))
    lines.append(_style("─" * 76, _DIM, enabled=color))

    lines.append(_style("MATRIX LOGS:", _BOLD, enabled=color))
    for entry in report.logs:
        if entry.status == "failed":
            mark = _style("✖", _BOLD, _RED, enabled=color)
            detail = _style(
                f"{entry.total_failures} failure(s), {entry.unique_failures} unique",
                _RED,
                enabled=color,
            )
        else:
            mark = _style("✔", _BOLD, _GREEN, enabled=color)
            detail = _style("passed", _GREEN, enabled=color)
        fw_str = (
            f" [{', '.join(entry.frameworks)}]" if entry.frameworks else ""
        )
        lines.append(f"  {mark} {entry.source}{_style(fw_str, _DIM, enabled=color)} — {detail}")

    if not report.clusters:
        lines.append("")
        lines.append(
            _style(
                f"All {s.total_logs} log(s) passed with no failures detected.",
                _GREEN,
                enabled=color,
            )
        )
        return "\n".join(lines)

    lines.append("")
    lines.append(
        _style(
            f"ROOT CAUSE CLUSTERS ({len(report.clusters)} of {s.unique_clusters}):",
            _BOLD,
            _RED,
            enabled=color,
        )
    )

    for idx, cluster in enumerate(report.clusters, start=1):
        item = cluster.item
        affected_n = len(cluster.affected_logs)
        fw_tag = _style(f"[{item.framework}]", _MAGENTA, enabled=color)
        fp_tag = _style(f"({cluster.fingerprint})", _DIM, enabled=color)
        impact_tag = _style(
            f"[{affected_n}/{s.total_logs} logs]",
            _BOLD,
            _YELLOW if affected_n > 1 else _DIM,
            enabled=color,
        )
        occ_tag = (
            f" {_style(f'(x{item.occurrences})', _YELLOW, enabled=color)}"
            if item.occurrences > 1
            else ""
        )
        lines.append(
            f"  {_style(f'#{idx}', _BOLD, enabled=color)} {fw_tag} "
            f"{_style(item.target, _BOLD, enabled=color)}{occ_tag} {impact_tag} {fp_tag}"
        )

        affected_joined = ", ".join(cluster.affected_logs)
        lines.append(
            f"      Affected logs: {_style(affected_joined, _CYAN, enabled=color)}"
        )

        if item.location:
            loc_str = item.location.format()
            if item.location.function:
                loc_str = f"{loc_str} (in {item.location.function})"
            lines.append(f"      Location: {_style(loc_str, _CYAN, enabled=color)}")

        err_label = item.error_code or item.error_type or "Error"
        err_prefix = _style(f"{err_label}:", _BOLD, _RED, enabled=color)
        lines.append(f"      {err_prefix} {item.message}")

        if item.context:
            gutter = _style("│", _DIM, enabled=color)
            lines.append(f"      {_style('Context:', _DIM, enabled=color)}")
            for ctx_line in item.context:
                if ctx_line.startswith("... (") and ctx_line.endswith(") ..."):
                    lines.append(
                        f"      {gutter} {_style(ctx_line, _YELLOW, enabled=color)}"
                    )
                else:
                    lines.append(f"      {gutter} {ctx_line}")

    return "\n".join(lines)


def format_batch_json(report: BatchReport) -> str:
    """Serialize a BatchReport to formatted, deterministic JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False)


def format_batch_markdown(report: BatchReport) -> str:
    """Render a BatchReport as PR-ready GitHub-flavored Markdown."""
    s = report.summary
    if s.failed_logs > 0:
        header_status = f"❌ {s.failed_logs}/{s.total_logs} Logs Failed"
    else:
        header_status = f"✅ All {s.total_logs} Logs Passed"

    out: list[str] = [
        f"### CI Batch Triage — {header_status}",
        "",
        (
            f"- **Logs**: {s.total_logs} total · **{s.failed_logs}** failed · "
            f"{s.passed_logs} passed"
        ),
        (
            f"- **Failures**: {s.total_failures} total → "
            f"**{s.unique_clusters}** unique root-cause cluster(s) "
            f"({s.parse_time_ms:.1f} ms)"
        ),
        "",
        "#### Matrix Logs",
        "",
        "| Log | Status | Frameworks | Failures |",
        "| :--- | :---: | :--- | ---: |",
    ]

    for entry in report.logs:
        status_cell = "❌ Failed" if entry.status == "failed" else "✅ Passed"
        fw_cell = (
            ", ".join(_md_code(fw) for fw in entry.frameworks)
            if entry.frameworks
            else "—"
        )
        out.append(
            f"| {_md_code(entry.source)} | {status_cell} | "
            f"{fw_cell} | {entry.total_failures} |"
        )

    if not report.clusters:
        out.extend(["", "All logs passed with no failures detected."])
        return "\n".join(out)

    out.extend(
        [
            "",
            f"#### Root Cause Clusters ({s.unique_clusters})",
            "",
            "| # | Fingerprint | Framework | Target | Affected Logs | Error |",
            "| :-: | :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    for idx, cluster in enumerate(report.clusters, start=1):
        item = cluster.item
        err_code = item.error_code or item.error_type or "Error"
        err_cell = _md_escape(html.escape(f"{err_code}: {item.message}", quote=False))
        if len(err_cell) > 100:
            err_cell = err_cell[:97] + "..."
        target_cell = _md_code(item.target)
        if item.occurrences > 1:
            target_cell += f" (×{item.occurrences})"
        affected_cell = (
            f"**{len(cluster.affected_logs)}/{s.total_logs}**: "
            + ", ".join(_md_code(src) for src in cluster.affected_logs)
        )
        out.append(
            f"| {idx} | `{cluster.fingerprint}` | {_md_code(item.framework)} | "
            f"{target_cell} | {affected_cell} | {err_cell} |"
        )

    out.append("")
    for idx, cluster in enumerate(report.clusters, start=1):
        item = cluster.item
        loc_str = item.location.format() if item.location else ""
        safe_fw = html.escape(item.framework)
        safe_target = html.escape(item.target)
        safe_loc = html.escape(loc_str)
        safe_fp = html.escape(cluster.fingerprint)
        loc_suffix = (
            f" — <code>{safe_loc}</code>"
            if loc_str and loc_str != item.target
            else ""
        )
        affected_badge = f"{len(cluster.affected_logs)}/{s.total_logs} logs"
        out.append("<details>")
        out.append(
            f"<summary><strong>#{idx} [{safe_fw}]</strong> "
            f"<code>{safe_target}</code>{loc_suffix} "
            f"({affected_badge}, <code>{safe_fp}</code>)</summary>"
        )
        out.append("")
        affected_md = ", ".join(_md_code(src) for src in cluster.affected_logs)
        out.append(f"**Affected logs**: {affected_md}")
        if item.step or item.command:
            meta: list[str] = []
            if item.step:
                meta.append(f"**Step**: {_md_code(item.step)}")
            if item.command:
                meta.append(f"**Command**: {_md_code(item.command)}")
            out.append("")
            out.append(" | ".join(meta))
        err_label = html.escape(item.error_code or item.error_type or "Error", quote=False)
        safe_msg = html.escape(item.message, quote=False)
        out.append("")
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

    return "\n".join(out).rstrip()


def format_batch_report(
    report: BatchReport,
    *,
    fmt: str = "text",
    color: bool = False,
) -> str:
    """Dispatch a BatchReport to the requested output formatter."""
    if fmt == "text":
        return format_batch_text(report, color=color)
    if fmt == "json":
        return format_batch_json(report)
    if fmt == "markdown":
        return format_batch_markdown(report)
    if fmt == "html":
        from ci_triage.formatters.html_reports_v6 import format_batch_html

        return format_batch_html(report)
    if fmt == "junit":
        from ci_triage.formatters.junit_fmt import format_batch_junit

        return format_batch_junit(report)
    if fmt == "slack":
        from ci_triage.formatters.chat_fmt import format_batch_slack

        return format_batch_slack(report)
    raise ValueError(f"Unsupported format: {fmt!r}")


__all__ = [
    "BatchCluster",
    "BatchLogResult",
    "BatchReport",
    "BatchSummary",
    "analyze_batch",
    "discover_log_files",
    "format_batch_json",
    "format_batch_markdown",
    "format_batch_report",
    "format_batch_text",
]
