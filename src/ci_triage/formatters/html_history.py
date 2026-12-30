"""Self-contained, XSS-safe HTML5 report for `ci-triage history --format html`.

Accepts the dict returned by ``history.query_history`` (or any object exposing the
same names as attributes). Python 3.11+ stdlib only; no external resources.
"""

from __future__ import annotations

import html
from typing import Any

_CSS = """
:root{--bg:#f8fafc;--card:#fff;--fg:#0f172a;--muted:#475569;--border:#e2e8f0;--red:#dc2626;
--red-bg:#fef2f2;--green:#16a34a;--green-bg:#f0fdf4;--accent:#2563eb;--code-bg:#f1f5f9}
@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#f1f5f9;--muted:#94a3b8;
--border:#1f2937;--red:#f87171;--red-bg:#450a0a;--green:#4ade80;--green-bg:#052e16;--accent:#60a5fa;
--code-bg:#1e293b}}
*{box-sizing:border-box}body{margin:0;padding:24px;font:14px/1.55 system-ui,-apple-system,sans-serif;
background:var(--bg);color:var(--fg)}.wrap{max-width:1120px;margin:0 auto}
h1{margin:0 0 6px;font-size:20px}h2{margin:22px 0 10px;font-size:15px}
.sub{color:var(--muted);font-size:13px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:18px}
.kpi{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.kpi .lbl{font-size:12px;color:var(--muted)}.kpi .val{font-size:22px;font-weight:700;margin-top:2px}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600}
.b-fail{background:var(--red-bg);color:var(--red)}.b-pass{background:var(--green-bg);color:var(--green)}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--border)}th,td{padding:8px 10px;border-bottom:1px solid var(--border);text-align:left}
th{font-size:12px;color:var(--muted);background:var(--code-bg)}.num{text-align:right}
code{font-family:ui-monospace,Menlo,monospace;font-size:12px}
.toolbar input{width:100%;max-width:420px;padding:7px 10px;border:1px solid var(--border);
border-radius:8px;background:var(--card);color:var(--fg);margin-bottom:8px}
.strip{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px}
.strip svg{width:100%;height:auto;display:block}.pass{fill:var(--green)}.fail{fill:var(--red)}
.empty{padding:20px;text-align:center;color:var(--muted);background:var(--card);
border:1px solid var(--border);border-radius:10px}
"""

_JS = """
(function(){var q=document.getElementById('search');if(!q)return;
q.addEventListener('input',function(){var t=q.value.toLowerCase();
document.querySelectorAll('tr[data-item]').forEach(function(r){
r.style.display=(!t||(r.dataset.search||r.textContent).toLowerCase().indexOf(t)!==-1)?'':'none';});});})();
"""


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _g(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _first(obj: Any, *keys: str) -> Any:
    for k in keys:
        v = _g(obj, k)
        if v not in (None, ""):
            return v
    return None


def _timeline(runs: list[Any]) -> str:
    if not runs:
        return '<div class="empty">No runs recorded yet.</div>'
    bar, gap, h = 12, 3, 32
    width = len(runs) * (bar + gap)
    rects = []
    for i, r in enumerate(runs):  # chronological: oldest -> newest
        ok = _g(r, "status") == "passed"
        tip = f"#{_g(r, 'id', i + 1)} {_g(r, 'status')} {_first(r, 'recorded_at', 'timestamp') or ''}"
        rects.append(
            f'<rect class="{"pass" if ok else "fail"}" x="{i * (bar + gap)}" y="0" '
            f'width="{bar}" height="{h}" rx="2"><title>{_e(tip)}</title></rect>'
        )
    return (
        f'<div class="strip"><svg viewBox="0 0 {width} {h}" '
        f'preserveAspectRatio="xMinYMid meet" role="img" aria-label="Run pass/fail timeline">'
        f'{"".join(rects)}</svg></div>'
    )


def _failure_row(f: Any) -> str:
    count = _first(f, "seen_runs", "count")
    cells = [
        f'<td><code>{_e(_g(f, "fingerprint"))}</code></td>',
        f'<td>{_e(_g(f, "framework"))}</td>',
        f'<td class="num">{_e(count if count is not None else 0)}</td>',
        f'<td><code>{_e(_g(f, "target"))}</code></td>',
        f'<td>{_e(_g(f, "message"))}</td>',
        f'<td>{_e(_first(f, "first_seen") or "")}</td>',
        f'<td>{_e(_first(f, "last_seen") or "")}</td>',
    ]
    text = " ".join(
        str(_g(f, k) or "") for k in ("fingerprint", "framework", "target", "message", "first_seen", "last_seen")
    )
    return f'<tr data-item data-search="{_e(text)}">{"".join(cells)}</tr>'


def _run_row(r: Any) -> str:
    ok = _g(r, "status") == "passed"
    pill = f'<span class="badge {"b-pass" if ok else "b-fail"}">{_e(_g(r, "status"))}</span>'
    return (
        f'<tr data-run><td>{_e(_first(r, "recorded_at", "timestamp"))}</td><td>{pill}</td>'
        f'<td>{_e(_g(r, "branch"))}</td><td><code>{_e(_first(r, "commit_sha", "commit"))}</code></td>'
        f'<td>{_e(_g(r, "label"))}</td>'
        f'<td class="num">{_int(_g(r, "unique_failures"))} / {_int(_g(r, "total_failures"))}</td>'
        f'<td>{_e(_g(r, "source"))}</td></tr>'
    )


def _table(head: list[str], rows: list[str], empty: str, tid: str) -> str:
    if not rows:
        return f'<div class="empty">{_e(empty)}</div>'
    ths = "".join(f"<th>{_e(h)}</th>" for h in head)
    return (f'<div class="scroll"><table id="{tid}"><thead><tr>{ths}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def format_history_html(report: Any) -> str:
    """Render a history report (``query_history`` dict) as a standalone HTML5 page."""
    summary = _g(report, "summary") or {}
    runs = list(_g(report, "runs") or [])
    recurring = list(_first(report, "top_recurring_failures", "recurring_failures") or [])
    total = _int(_g(summary, "total_runs", len(runs)))
    failed = _int(_g(summary, "failed_runs", 0))
    try:
        rate = float(_g(summary, "pass_rate", 0.0) or 0.0)
    except (TypeError, ValueError):
        rate = 0.0
    kpis = [("Total Runs", total), ("Failed Runs", failed),
            ("Pass Rate", f"{rate * 100:.1f}%"), ("Recurring Fingerprints", len(recurring))]
    kpi_html = "".join(
        f'<div class="kpi"><div class="lbl">{_e(k)}</div><div class="val">{_e(v)}</div></div>'
        for k, v in kpis
    )
    fail_head = ["Fingerprint", "Framework", "Count", "Target", "Message", "First seen", "Last seen"]
    run_head = ["Timestamp", "Status", "Branch", "Commit", "Label", "Unique / Total", "Source"]
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>ci-triage history</title><style>{_CSS}</style></head><body><div class=\"wrap\">"
        "<h1>ci-triage history</h1>"
        f'<div class="sub">Source database: {_e(_g(report, "db_path") or "n/a")}</div>'
        f'<div class="kpis">{kpi_html}</div>'
        f"<h2>Run timeline (oldest → newest)</h2>{_timeline(list(reversed(runs)))}"
        "<h2>Recurring failures</h2>"
        '<div class="toolbar"><input id="search" type="search" '
        'placeholder="Filter recurring failures…" aria-label="Filter recurring failures"></div>'
        f'{_table(fail_head, [_failure_row(f) for f in recurring], "No recurring failures.", "recurring")}'
        "<h2>Recent runs</h2>"
        f'{_table(run_head, [_run_row(r) for r in runs], "No runs recorded.", "runs")}'
        f"</div><script>{_JS}</script></body></html>\n"
    )
