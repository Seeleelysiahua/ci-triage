"""Slack Block Kit and Discord Embed JSON payload formatters (zero-network)."""

from __future__ import annotations

import json
from typing import Any

from ci_triage.batch import BatchReport
from ci_triage.models import AnalysisReport, DiffReport, FailureItem

SLACK_SECTION_LIMIT = 3000
SLACK_HEADER_LIMIT = 150
SLACK_MAX_BLOCKS = 50
DISCORD_TITLE_LIMIT = 256
DISCORD_DESC_LIMIT = 4096
DISCORD_FIELD_NAME_LIMIT = 256
DISCORD_FIELD_VALUE_LIMIT = 1024
DISCORD_MAX_FIELDS = 25
DISCORD_FOOTER_LIMIT = 2048
DISCORD_TOTAL_LIMIT = 6000
COLOR_FAILED = 15158332  # red
COLOR_PASSED = 3066993  # green


def _escape_slack_mrkdwn(text: str) -> str:
    """Escape the three control characters Slack mrkdwn requires."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, limit: int) -> str:
    """Truncate text to at most ``limit`` chars, ending with '...' when cut."""
    if len(text) <= limit:
        return text
    return "..."[: max(limit, 0)] if limit <= 3 else text[: limit - 3] + "..."


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _section(text: str) -> dict[str, Any]:
    return {
        "type": "section",
        "text": {"type": "mrkdwn", "text": _truncate(text, SLACK_SECTION_LIMIT)},
    }


def _header(text: str) -> dict[str, Any]:
    return {
        "type": "header",
        "text": {"type": "plain_text", "text": _truncate(text, SLACK_HEADER_LIMIT)},
    }


def _context(text: str) -> dict[str, Any]:
    return {
        "type": "context",
        "elements": [{"type": "mrkdwn", "text": _truncate(text, SLACK_SECTION_LIMIT)}],
    }


def _slack_payload(fallback: str, blocks: list[dict[str, Any]]) -> str:
    return _dumps({"text": fallback, "blocks": blocks[:SLACK_MAX_BLOCKS]})


def _failure_slack_text(idx: int, item: FailureItem) -> str:
    esc = _escape_slack_mrkdwn
    label = item.error_code or item.error_type or "Error"
    head = f"*{idx}. [{esc(item.framework)}]* `{esc(item.target)}`"
    if item.occurrences > 1:
        head += f" (x{item.occurrences})"
    loc = (item.location.format() if item.location else "")
    if loc and loc != item.target:
        head += f"\n_{esc(loc)}_"
    body = f"\n*{esc(label)}*: {esc(item.message)}"
    return head + body


def format_analysis_slack(report: AnalysisReport, *, max_items: int = 8) -> str:
    """Render an AnalysisReport as a Slack Incoming Webhook Block Kit payload."""
    s = report.summary
    failed = report.status == "failed" or bool(report.failures)
    icon = ":x:" if failed else ":white_check_mark:"
    title = f"CI Triage: {'FAILED' if failed else 'PASSED'}"
    fw = ", ".join(report.frameworks) or "unknown"
    fallback = f"{title} - {report.source} ({s.total_failures} failures)"
    blocks: list[dict[str, Any]] = [
        _header(f"{'❌' if failed else '✅'} {title}"),
        _context(
            f"{icon} *Source:* {_escape_slack_mrkdwn(report.source)} | "
            f"*Frameworks:* {_escape_slack_mrkdwn(fw)} | "
            f"*Failures:* {s.total_failures} ({s.unique_failures} unique)"
        ),
    ]
    if not report.failures:
        blocks.append(_section(":white_check_mark: All checks passed. No failures detected."))
        return _slack_payload(fallback, blocks)
    n = max(0, max_items)
    for idx, item in enumerate(report.failures[:n], start=1):
        blocks.append(_section(_failure_slack_text(idx, item)))
    hidden = len(report.failures) - n
    if hidden > 0:
        blocks.append(_context(f"...and {hidden} more failure(s) not shown."))
    return _slack_payload(fallback, blocks)


def format_analysis_discord(report: AnalysisReport, *, max_items: int = 8) -> str:
    """Render an AnalysisReport as a Discord Webhook embeds payload (<= 6,000 total chars)."""
    s = report.summary
    failed = report.status == "failed" or bool(report.failures)
    fw = ", ".join(report.frameworks) or "unknown"
    title = _truncate(f"CI Triage: {'FAILED' if failed else 'PASSED'}", DISCORD_TITLE_LIMIT)
    footer_reserve = 80  # reserve budget for footer ("ci-triage | N more failure(s) not shown")
    if failed:
        desc_raw = (
            f"**Source:** {report.source}\n**Frameworks:** {fw}\n"
            f"**Failures:** {s.total_failures} ({s.unique_failures} unique)"
        )
    else:
        desc_raw = f"**Source:** {report.source}\nAll checks passed. No failures detected."
    max_desc = min(DISCORD_DESC_LIMIT, max(0, DISCORD_TOTAL_LIMIT - len(title) - footer_reserve))
    desc = _truncate(desc_raw, max_desc)

    remaining = max(0, DISCORD_TOTAL_LIMIT - len(title) - len(desc) - footer_reserve)
    n = min(max(0, max_items), DISCORD_MAX_FIELDS)
    fields: list[dict[str, Any]] = []
    for idx, item in enumerate(report.failures[:n], start=1):
        label = item.error_code or item.error_type or "Error"
        loc = (item.location.format() if item.location else "")
        value_raw = f"`{item.target}`" + (f" ({loc})" if loc and loc != item.target else "")
        value_raw += f"\n**{label}**: {item.message}"
        fname = _truncate(f"{idx}. [{item.framework}]", DISCORD_FIELD_NAME_LIMIT)
        if remaining <= len(fname) + 4:
            break
        fval_budget = min(DISCORD_FIELD_VALUE_LIMIT, remaining - len(fname))
        fval = _truncate(value_raw, fval_budget)
        fields.append({"name": fname, "value": fval, "inline": False})
        remaining -= len(fname) + len(fval)

    hidden = len(report.failures) - len(fields)
    footer_raw = "ci-triage" + (f" | {hidden} more failure(s) not shown" if hidden > 0 else "")
    used = len(title) + len(desc) + sum(len(f["name"]) + len(f["value"]) for f in fields)
    footer = _truncate(footer_raw, min(DISCORD_FOOTER_LIMIT, max(0, DISCORD_TOTAL_LIMIT - used)))
    embed = {
        "title": title,
        "color": COLOR_FAILED if failed else COLOR_PASSED,
        "description": desc,
        "fields": fields,
        "footer": {"text": footer},
    }
    return _dumps({"embeds": [embed]})


def _fmt_ms(ms: float) -> str:
    return f"{ms / 1000.0:.2f}s" if abs(ms) >= 1000 else f"{ms:.0f}ms"


def format_diff_slack(report: DiffReport, *, max_items: int = 8) -> str:
    """Render a DiffReport as a Slack Block Kit summary of top regressions."""
    s = report.summary
    regressed = bool(report.regressions)
    pct = f" ({s.total_pct_change:+.1f}%)" if s.total_pct_change is not None else ""
    title = f"CI Timing Diff: {'REGRESSIONS' if regressed else 'NO REGRESSIONS'}"
    fallback = f"{title} - {report.current} vs {report.baseline}"
    blocks: list[dict[str, Any]] = [
        _header(f"{'🐢' if regressed else '✅'} {title}"),
        _context(
            f"*Baseline:* {_escape_slack_mrkdwn(report.baseline)} | "
            f"*Current:* {_escape_slack_mrkdwn(report.current)}"
        ),
        _section(
            f"*Total:* {_fmt_ms(s.baseline_total_ms)} -> {_fmt_ms(s.current_total_ms)} "
            f"({'+' if s.total_delta_ms >= 0 else '-'}{_fmt_ms(abs(s.total_delta_ms))}){pct}\n"
            f"*Regressed:* {s.regressed_count} | *Improved:* {s.improved_count} | "
            f"*Added:* {s.added_count} | *Removed:* {s.removed_count}"
        ),
    ]
    n = max(0, max_items)
    for idx, r in enumerate(report.regressions[:n], start=1):
        rp = f" ({r.pct_change:+.1f}%)" if r.pct_change is not None else ""
        blocks.append(
            _section(
                f"*{idx}.* `{_escape_slack_mrkdwn(r.name)}` [{_escape_slack_mrkdwn(r.kind)}]\n"
                f"{_fmt_ms(r.baseline_ms)} -> {_fmt_ms(r.current_ms)} "
                f"(+{_fmt_ms(r.delta_ms)}){rp}"
            )
        )
    hidden = len(report.regressions) - n
    if hidden > 0:
        blocks.append(_context(f"...and {hidden} more regression(s) not shown."))
    return _slack_payload(fallback, blocks)


def format_batch_slack(report: BatchReport, *, max_items: int = 8) -> str:
    """Render a BatchReport as a Slack Block Kit summary with top clusters."""
    s = report.summary
    failed = report.status == "failed"
    title = f"CI Batch Triage: {'FAILED' if failed else 'PASSED'}"
    fallback = f"{title} - {s.failed_logs}/{s.total_logs} logs failed"
    blocks: list[dict[str, Any]] = [
        _header(f"{'❌' if failed else '✅'} {title}"),
        _section(
            f"*Logs:* {s.total_logs} | *Failed:* {s.failed_logs} | *Passed:* {s.passed_logs}\n"
            f"*Failures:* {s.total_failures} | *Unique clusters:* {s.unique_clusters}"
        ),
    ]
    if not report.clusters:
        blocks.append(_section(":white_check_mark: All logs passed. No failures detected."))
        return _slack_payload(fallback, blocks)
    n = max(0, max_items)
    for idx, c in enumerate(report.clusters[:n], start=1):
        text = _truncate(_failure_slack_text(idx, c.item), SLACK_SECTION_LIMIT - 300)
        text += (
            f"\n`{_escape_slack_mrkdwn(c.fingerprint)}` - "
            f"affects {len(c.affected_logs)}/{s.total_logs} log(s)"
        )
        blocks.append(_section(text))
    hidden = len(report.clusters) - n
    if hidden > 0:
        blocks.append(_context(f"...and {hidden} more cluster(s) not shown."))
    return _slack_payload(fallback, blocks)


__all__ = [
    "format_analysis_discord",
    "format_analysis_slack",
    "format_batch_slack",
    "format_diff_slack",
]
