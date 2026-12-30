"""Self-contained, zero-dependency, XSS-safe HTML5 formatters for `trend` and `batch`.

Completes full `--format html` parity across all `ci-triage` report subcommands.
Strictly Python 3.11+ stdlib only; escapes all log/user text via `html.escape(..., quote=True)`.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING, Sequence

from ci_triage.models import TrendReport

if TYPE_CHECKING:
    from ci_triage.batch import BatchReport

_BASE_CSS = """
:root{--bg:#f8fafc;--card:#ffffff;--fg:#0f172a;--muted:#475569;--border:#e2e8f0;
--red:#dc2626;--red-bg:#fef2f2;--green:#16a34a;--green-bg:#f0fdf4;--amber:#d97706;
--amber-bg:#fffbeb;--accent:#2563eb;--code-bg:#f1f5f9;}
@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#f1f5f9;
--muted:#94a3b8;--border:#1f2937;--red:#f87171;--red-bg:#450a0a;--green:#4ade80;
--green-bg:#052e16;--amber:#fbbf24;--amber-bg:#451a03;--accent:#60a5fa;--code-bg:#1e293b;}}
*{box-sizing:border-box}body{margin:0;padding:24px;font:14px/1.55 system-ui,-apple-system,sans-serif;
background:var(--bg);color:var(--fg)}.wrap{max-width:1120px;margin:0 auto}
h1{margin:0 0 6px;font-size:20px}h2{margin:20px 0 10px;font-size:15px}
.sub{color:var(--muted);font-size:13px;margin-bottom:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:18px}
.kpi{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.kpi .lbl{font-size:12px;color:var(--muted)}.kpi .val{font-size:22px;font-weight:700;margin-top:2px}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600}
.b-fail{background:var(--red-bg);color:var(--red)}.b-pass{background:var(--green-bg);color:var(--green)}
.b-warn{background:var(--amber-bg);color:var(--amber)}.b-chip{background:var(--code-bg);color:var(--fg);font-family:ui-monospace,monospace}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.toolbar input{flex:1;min-width:220px;
padding:7px 10px;border:1px solid var(--border);border-radius:8px;background:var(--card);color:var(--fg)}
.toolbar button{padding:6px 12px;border:1px solid var(--border);border-radius:8px;background:var(--card);
color:var(--fg);cursor:pointer;font-size:12px}.toolbar button.active{border-color:var(--accent);color:var(--accent)}
.card{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:14px;margin-bottom:10px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--border);border-radius:10px;overflow:hidden}
th,td{padding:9px 10px;border-bottom:1px solid var(--border);text-align:left;vertical-align:middle}
th{font-size:12px;color:var(--muted);background:var(--code-bg)}.num{text-align:right;font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:8px;margin-bottom:16px}
.pill-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
code,pre{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:var(--code-bg);padding:10px;border-radius:8px;overflow:auto;font-size:12px;margin:8px 0 0}
details{margin-top:8px}summary{cursor:pointer;color:var(--accent);font-size:12px}
.empty{padding:24px;text-align:center;color:var(--muted);background:var(--card);border:1px solid var(--border);border-radius:10px}
"""

_FILTER_JS = """
(function(){
  var q=document.getElementById('search');
  var btns=document.querySelectorAll('[data-filter]');
  var active='all';
  function apply(){
    var term=(q&&q.value||'').toLowerCase();
    document.querySelectorAll('[data-item]').forEach(function(el){
      var status=el.dataset.status||'';
      var text=(el.dataset.search||el.textContent||'').toLowerCase();
      var ok=(active==='all'||status===active)&&(!term||text.indexOf(term)!==-1);
      el.style.display=ok?'':'none';
    });
  }
  if(q)q.addEventListener('input',apply);
  btns.forEach(function(b){
    b.addEventListener('click',function(){
      btns.forEach(function(x){x.classList.remove('active');});
      b.classList.add('active');
      active=b.dataset.filter||'all';
      apply();
    });
  });
})();
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _fmt_ms(ms: float) -> str:
    if abs(ms) >= 60_000:
        return f"{ms / 60_000:.2f}m"
    if abs(ms) >= 1_000:
        return f"{ms / 1_000:.2f}s"
    return f"{ms:.0f}ms"


def _svg_sparkline(series: Sequence[float | None], *, stroke: str = "#2563eb") -> str:
    """Render a deterministic inline pure-SVG sparkline from numeric series values."""
    pts_val = [(i, v) for i, v in enumerate(series) if v is not None]
    w, h, pad = 120.0, 26.0, 3.0
    if not pts_val:
        return f'<svg width="{int(w)}" height="{int(h)}" viewBox="0 0 {int(w)} {int(h)}" aria-hidden="true"></svg>'
    vals = [v for _, v in pts_val]
    lo, hi = min(vals), max(vals)
    span = hi - lo if hi > lo else 1.0
    n = max(1, len(series) - 1)
    coords: list[str] = []
    for idx, val in pts_val:
        x = pad + (idx / n) * (w - 2 * pad)
        y = h - pad - ((val - lo) / span) * (h - 2 * pad)
        coords.append(f"{x:.1f},{y:.1f}")
    poly = " ".join(coords)
    last_x, last_y = coords[-1].split(",")
    return (
        f'<svg width="{int(w)}" height="{int(h)}" viewBox="0 0 {int(w)} {int(h)}" '
        f'role="img" aria-label="duration sparkline">'
        f'<polyline fill="none" stroke="{_esc(stroke)}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" points="{poly}"/>'
        f'<circle cx="{last_x}" cy="{last_y}" r="2.6" fill="{_esc(stroke)}"/>'
        f"</svg>"
    )


def format_trend_html(report: TrendReport) -> str:
    """Render a TrendReport as a self-contained, XSS-safe HTML5 report with SVG sparklines."""
    runs = len(report.sources)
    first_tot = report.run_totals_ms[0] if report.run_totals_ms else 0.0
    last_tot = report.run_totals_ms[-1] if report.run_totals_ms else 0.0
    tot_delta = last_tot - first_tot
    tot_pct = ((tot_delta / first_tot) * 100.0) if first_tot > 0 else None
    delta_label = f"{'+' if tot_delta >= 0 else ''}{_fmt_ms(tot_delta)}"
    if tot_pct is not None:
        delta_label += f" ({'+' if tot_pct >= 0 else ''}{tot_pct:.1f}%)"

    status_badge = (
        f'<span class="badge b-fail">▲ {report.regressed_count} Slowing</span>'
        if report.regressed_count > 0
        else '<span class="badge b-pass">✔ Stable</span>'
    )

    tot_spark = _svg_sparkline(
        report.run_totals_ms,
        stroke="#dc2626" if tot_delta > 0 else "#16a34a",
    )

    rows_html: list[str] = []
    for idx, e in enumerate(report.entries, start=1):
        row_status = "monotonic" if e.monotonic_slowdown else "slowing"
        stroke = "#dc2626" if e.delta_ms > 0 else "#16a34a"
        svg = _svg_sparkline(e.series_ms, stroke=stroke)
        pct_s = f"{e.pct_change:+.1f}%" if e.pct_change is not None else "n/a"
        mono_badge = (
            ' <span class="badge b-warn">monotonic</span>' if e.monotonic_slowdown else ""
        )
        rows_html.append(
            f'<tr data-item="1" data-status="{row_status}" data-search="{_esc(e.name)} {_esc(e.kind)}">'
            f'<td class="num">{idx}</td>'
            f'<td><code>{_esc(e.name)}</code>{mono_badge}</td>'
            f'<td><span class="badge b-chip">{_esc(e.kind)}</span></td>'
            f'<td class="num">{_esc(_fmt_ms(e.first_ms))}</td>'
            f'<td class="num">{_esc(_fmt_ms(e.median_ms))}</td>'
            f'<td class="num">{_esc(_fmt_ms(e.last_ms))}</td>'
            f'<td class="num"><strong>+{_esc(_fmt_ms(e.delta_ms))}</strong> ({_esc(pct_s)})</td>'
            f"<td>{svg}</td>"
            f"</tr>"
        )

    body_section = (
        (
            "<table><thead><tr>"
            '<th class="num">#</th><th>Step / Test</th><th>Kind</th>'
            '<th class="num">First</th><th class="num">Median</th><th class="num">Latest</th>'
            '<th class="num">Delta</th><th>Trend</th>'
            "</tr></thead><tbody>"
            + "".join(rows_html)
            + "</tbody></table>"
        )
        if rows_html
        else '<div class="empty">No slowing duration trends matched the active threshold.</div>'
    )

    sources_pills = "".join(
        f'<span class="badge b-chip">{_esc(src)}</span>' for src in report.sources
    )

    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        "<title>ci-triage Duration Trend Report</title>\n"
        f"<style>{_BASE_CSS}</style>\n</head>\n<body><div class=\"wrap\">\n"
        f"<h1>ci-triage Duration Trend {status_badge}</h1>\n"
        f'<div class="sub">Chronological runs: {runs} · Overall: {delta_label} {tot_spark}</div>\n'
        '<div class="kpis">'
        f'<div class="kpi"><div class="lbl">Runs Analyzed</div><div class="val">{runs}</div></div>'
        f'<div class="kpi"><div class="lbl">Tracked Items</div><div class="val">{report.total_tracked}</div></div>'
        f'<div class="kpi"><div class="lbl">Slowing Trends</div><div class="val">{report.regressed_count}</div></div>'
        f'<div class="kpi"><div class="lbl">Overall Delta</div><div class="val">{_esc(delta_label)}</div></div>'
        "</div>\n"
        f'<div class="pill-row">{sources_pills}</div>\n'
        '<div class="toolbar">'
        '<input id="search" type="search" placeholder="Filter steps or tests...">'
        '<button type="button" class="active" data-filter="all">All</button>'
        '<button type="button" data-filter="monotonic">Monotonic Only</button>'
        "</div>\n"
        f"{body_section}\n"
        f"</div>\n<script>{_FILTER_JS}</script>\n</body>\n</html>"
    )


def format_batch_html(report: BatchReport) -> str:
    """Render a BatchReport as a self-contained, XSS-safe interactive HTML5 matrix report."""
    s = report.summary
    badge = (
        f'<span class="badge b-fail">✖ {s.failed_logs}/{s.total_logs} FAILED</span>'
        if s.failed_logs > 0
        else f'<span class="badge b-pass">✔ ALL {s.total_logs} PASSED</span>'
    )

    grid_cards: list[str] = []
    for lr in report.logs:
        cls = "b-fail" if lr.status == "failed" else "b-pass"
        lbl = "FAILED" if lr.status == "failed" else "PASSED"
        fws = ", ".join(lr.frameworks) if lr.frameworks else "none"
        grid_cards.append(
            '<div class="card">'
            f'<div><span class="badge {cls}">{lbl}</span> '
            f'<span class="badge b-chip">{_esc(fws)}</span></div>'
            f'<div style="margin-top:6px;word-break:break-all"><code>{_esc(lr.source)}</code></div>'
            f'<div class="sub" style="margin:4px 0 0">{lr.unique_failures} unique ({lr.total_failures} total) · {lr.parse_time_ms:.1f} ms</div>'
            "</div>"
        )

    cluster_cards: list[str] = []
    for idx, cl in enumerate(report.clusters, start=1):
        item = cl.item
        loc_str = item.location.format() if item.location else ""
        err_lbl = item.error_code or item.error_type or "Error"
        log_pills = "".join(
            f'<span class="badge b-chip">{_esc(src)}</span>' for src in cl.affected_logs
        )
        ctx_html = (
            "<details><summary>Folded context</summary>"
            f"<pre>{_esc(chr(10).join(item.context))}</pre></details>"
            if item.context
            else ""
        )
        loc_html = (
            f'<div class="sub" style="margin:4px 0">Location: <code>{_esc(loc_str)}</code></div>'
            if loc_str
            else ""
        )
        search_key = f"{item.framework} {item.target} {item.message} {cl.fingerprint} {' '.join(cl.affected_logs)}"
        cluster_cards.append(
            f'<div class="card" data-item="1" data-status="{_esc(item.framework)}" data-search="{_esc(search_key)}">'
            f'<div><strong>#{idx}</strong> <span class="badge b-fail">{len(cl.affected_logs)} logs</span> '
            f'<span class="badge b-chip">{_esc(item.framework)}</span> '
            f'<span class="badge b-chip">{_esc(cl.fingerprint)}</span> '
            f'<code>{_esc(item.target)}</code></div>'
            f"{loc_html}"
            f'<div style="margin-top:6px"><strong>{_esc(err_lbl)}:</strong> {_esc(item.message)}</div>'
            f'<div class="pill-row">{log_pills}</div>'
            f"{ctx_html}"
            "</div>"
        )

    clusters_section = (
        "".join(cluster_cards)
        if cluster_cards
        else '<div class="empty">No failures detected across any matrix log.</div>'
    )

    fws_seen: list[str] = []
    for cl in report.clusters:
        if cl.item.framework not in fws_seen:
            fws_seen.append(cl.item.framework)
    fw_buttons = "".join(
        f'<button type="button" data-filter="{_esc(fw)}">{_esc(fw)}</button>'
        for fw in fws_seen
    )

    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        "<title>ci-triage Matrix Batch Report</title>\n"
        f"<style>{_BASE_CSS}</style>\n</head>\n<body><div class=\"wrap\">\n"
        f"<h1>ci-triage Batch Triage {badge}</h1>\n"
        f'<div class="sub">{s.total_logs} matrix logs · {s.unique_clusters} unique failure clusters · {s.parse_time_ms:.1f} ms</div>\n'
        '<div class="kpis">'
        f'<div class="kpi"><div class="lbl">Total Logs</div><div class="val">{s.total_logs}</div></div>'
        f'<div class="kpi"><div class="lbl">Failed Logs</div><div class="val">{s.failed_logs}</div></div>'
        f'<div class="kpi"><div class="lbl">Passed Logs</div><div class="val">{s.passed_logs}</div></div>'
        f'<div class="kpi"><div class="lbl">Unique Clusters</div><div class="val">{s.unique_clusters}</div></div>'
        f'<div class="kpi"><div class="lbl">Total Failures</div><div class="val">{s.total_failures}</div></div>'
        "</div>\n"
        "<h2>Matrix Jobs</h2>\n"
        f'<div class="grid">{"".join(grid_cards)}</div>\n'
        "<h2>Failure Clusters</h2>\n"
        '<div class="toolbar">'
        '<input id="search" type="search" placeholder="Search cluster, fingerprint, target, log...">'
        '<button type="button" class="active" data-filter="all">All</button>'
        f"{fw_buttons}"
        "</div>\n"
        f"{clusters_section}\n"
        f"</div>\n<script>{_FILTER_JS}</script>\n</body>\n</html>"
    )


__all__ = ["format_batch_html", "format_trend_html"]
