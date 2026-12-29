"""Self-contained, zero-dependency HTML5 report formatter for ci-triage."""

from __future__ import annotations

import html

from ci_triage.models import (
    AnalysisReport,
    DiffEntry,
    DiffReport,
    FailureItem,
    ThresholdSpec,
    UnmatchedTiming,
)

_CSS = (
    ":root{--bg:#f8fafc;--card:#fff;--fg:#0f172a;--muted:#475569;--bd:#e2e8f0;--code:#f1f5f9;"
    "--err:#dc2626;--err-bg:#fef2f2;--ok:#16a34a;--ok-bg:#f0fdf4;--warn:#d97706;--warn-bg:#fffbeb;"
    "--info:#2563eb;--info-bg:#eff6ff}"
    "@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#e5e7eb;--muted:#94a3b8;"
    "--bd:#1f2937;--code:#0f172a;--err:#f87171;--err-bg:#450a0a;--ok:#4ade80;--ok-bg:#052e16;"
    "--warn:#fbbf24;--warn-bg:#451a03;--info:#60a5fa;--info-bg:#172554}}"
    "*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);"
    "font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}"
    "main{max-width:1100px;margin:0 auto;padding:20px 16px 40px}"
    "header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;"
    "margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid var(--bd)}"
    "h1{margin:0;font-size:20px}h2{margin:22px 0 10px;font-size:15px}"
    ".sub{color:var(--muted);font-size:12px;margin-top:4px;word-break:break-all}"
    ".badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600}"
    ".b-err{background:var(--err-bg);color:var(--err)}.b-ok{background:var(--ok-bg);color:var(--ok)}"
    ".b-warn{background:var(--warn-bg);color:var(--warn)}.b-info{background:var(--info-bg);color:var(--info)}"
    ".stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:14px 0}"
    ".stat{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:10px 12px}"
    ".stat .k{font-size:11px;text-transform:uppercase;color:var(--muted);letter-spacing:.03em}"
    ".stat .v{font-size:18px;font-weight:700;margin-top:2px}"
    ".bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0}"
    ".bar input,.bar select,.bar button{background:var(--card);color:var(--fg);border:1px solid var(--bd);"
    "border-radius:6px;padding:6px 10px;font:inherit}.bar input{flex:1 1 240px}.bar button{cursor:pointer}"
    ".bar .cnt{color:var(--muted);font-size:12px}"
    ".card{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:12px 14px;margin-bottom:10px}"
    ".card-h{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;justify-content:space-between}"
    ".meta{color:var(--muted);font-size:12px;margin-top:4px;display:flex;flex-wrap:wrap;gap:10px}"
    ".msg{margin:8px 0 0;font-weight:500;word-break:break-word}"
    "code{background:var(--code);padding:1px 5px;border-radius:4px;font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}"
    "details{margin-top:8px}summary{cursor:pointer;color:var(--info);font-size:12px;font-weight:600}"
    "pre{margin:8px 0 0;padding:10px;background:var(--code);border:1px solid var(--bd);border-radius:6px;"
    "overflow-x:auto;font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}pre code{background:none;padding:0}"
    ".tbl-wrap{overflow-x:auto;background:var(--card);border:1px solid var(--bd);border-radius:8px}"
    "table{width:100%;border-collapse:collapse;font-size:13px}"
    "th,td{padding:8px 10px;border-bottom:1px solid var(--bd);text-align:left;vertical-align:middle}"
    "th{font-size:11px;text-transform:uppercase;color:var(--muted);background:var(--code)}"
    "td.num,th.num{text-align:right;white-space:nowrap}tr:last-child td{border-bottom:none}"
    ".track{width:120px;height:10px;background:var(--code);border-radius:999px;overflow:hidden;display:inline-block}"
    ".fill{display:block;height:100%;border-radius:999px}.fill-reg{background:var(--err)}.fill-imp{background:var(--ok)}"
    ".empty{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:18px;color:var(--muted);text-align:center}"
    "[hidden]{display:none!important}"
)

_JS = (
    '(function(){var q=document.getElementById("q"),f=document.getElementById("cat"),'
    'c=document.getElementById("cnt"),rows=[].slice.call(document.querySelectorAll("[data-row]"));'
    'function apply(){var t=(q?q.value:"").trim().toLowerCase(),cat=f?f.value:"",v=0;'
    'rows.forEach(function(el){var s=(el.dataset.search||el.textContent||"").toLowerCase();'
    'var ok=(!t||s.indexOf(t)!==-1)&&(!cat||el.dataset.cat===cat);el.hidden=!ok;if(ok)v++;});'
    'if(c)c.textContent="Showing "+v+" / "+rows.length;}'
    'if(q)q.addEventListener("input",apply);if(f)f.addEventListener("change",apply);'
    'var e=document.getElementById("exp"),k=document.getElementById("col");'
    'if(e)e.addEventListener("click",function(){document.querySelectorAll("details").forEach(function(d){d.open=true;});});'
    'if(k)k.addEventListener("click",function(){document.querySelectorAll("details").forEach(function(d){d.open=false;});});'
    'apply();})();'
)


def _e(value: str) -> str:
    """Strictly escape text for HTML content and quoted attributes."""
    return html.escape(value, quote=True)


def _fmt_ms(ms: float) -> str:
    abs_ms, sign = abs(ms), ("-" if ms < 0 else "")
    if abs_ms < 1000.0:
        return f"{sign}{abs_ms:.0f}ms"
    if abs_ms < 60_000.0:
        return f"{sign}{abs_ms / 1000.0:.2f}s"
    return f"{sign}{int(abs_ms // 60_000)}m{(abs_ms % 60_000) / 1000.0:04.1f}s"


def _fmt_pct(pct: float | None) -> str:
    return "n/a" if pct is None else f"{'+' if pct > 0 else ''}{pct:.1f}%"


def _fmt_threshold(spec: ThresholdSpec) -> str:
    parts = [p for p in (
        f"+{spec.min_pct:g}%" if spec.min_pct is not None else "",
        f"+{_fmt_ms(spec.min_delta_ms)}" if spec.min_delta_ms is not None else "",
    ) if p]
    return " or ".join(parts) if parts else "any slowdown"


def _wrap_doc(title: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{_e(title)}</title>\n<style>{_CSS}</style>\n</head>\n"
        f"<body>\n<main>\n{body}\n</main>\n<script>{_JS}</script>\n</body>\n</html>\n"
    )


def _stat(label: str, value_html: str) -> str:
    return f'<div class="stat"><div class="k">{_e(label)}</div><div class="v">{value_html}</div></div>'


def _render_failure_card(idx: int, item: FailureItem) -> str:
    loc = item.location.format() if item.location else ""
    err_label = item.error_code or item.error_type or "Error"
    occ = f' <span class="badge b-warn">&times;{item.occurrences}</span>' if item.occurrences > 1 else ""
    meta: list[str] = []
    if loc:
        meta.append(f"<span>Location: <code>{_e(loc)}</code></span>")
    if item.location and item.location.function:
        meta.append(f"<span>Function: <code>{_e(item.location.function)}</code></span>")
    if item.step:
        meta.append(f"<span>Step: <code>{_e(item.step)}</code></span>")
    if item.command:
        meta.append(f"<span>Command: <code>{_e(item.command)}</code></span>")
    if item.related_targets:
        rel = ", ".join(f"<code>{_e(t)}</code>" for t in item.related_targets[:5])
        extra = len(item.related_targets) - 5
        meta.append(f"<span>Also affected: {rel}{f' (+{extra} more)' if extra > 0 else ''}</span>")
    meta_html = f'<div class="meta">{"".join(meta)}</div>' if meta else ""
    ctx_html = (
        f"<details><summary>Folded context ({len(item.context)} lines)</summary>"
        f"<pre><code>{_e(chr(10).join(item.context))}</code></pre></details>"
        if item.context else ""
    )
    search_blob = " ".join(p for p in (item.framework, item.target, loc, err_label, item.message, item.step or "") if p)
    return (
        f'<article class="card" data-row="1" data-cat="{_e(item.framework)}" data-search="{_e(search_blob)}">'
        f'<div class="card-h"><div><strong>#{idx}</strong> <span class="badge b-info">{_e(item.framework)}</span> '
        f'<code>{_e(item.target)}</code>{occ}</div><span class="badge b-err">{_e(err_label)}</span></div>'
        f'{meta_html}<p class="msg">{_e(item.message)}</p>{ctx_html}</article>'
    )


def format_analysis_html(report: AnalysisReport) -> str:
    """Render an AnalysisReport as a self-contained interactive HTML5 document."""
    s = report.summary
    badge_cls = "b-err" if report.status == "failed" else "b-ok"
    fw_text = ", ".join(report.frameworks) if report.frameworks else "none"
    parts = [
        "<header><div><h1>CI Triage Analysis Report</h1>"
        f'<div class="sub">Source: <code>{_e(report.source)}</code> &middot; Frameworks: <code>{_e(fw_text)}</code></div></div>'
        f'<span class="badge {badge_cls}">{_e(report.status.upper())}</span></header>',
        '<section class="stats">'
        + _stat("Unique Failures", str(s.unique_failures))
        + _stat("Total Failures", str(s.total_failures))
        + _stat("Lines Cleaned", f"{s.raw_lines:,} &rarr; {s.cleaned_lines:,}")
        + _stat("Parse Time", f"{s.parse_time_ms:.1f} ms")
        + "</section>",
    ]
    if not report.failures:
        parts.append('<div class="empty">No build or test failures detected.</div>')
        return _wrap_doc(f"CI Triage — {report.source}", "\n".join(parts))

    opts = '<option value="">All frameworks</option>' + "".join(
        f'<option value="{_e(fw)}">{_e(fw)}</option>' for fw in sorted({i.framework for i in report.failures})
    )
    parts.append(
        '<div class="bar"><input id="q" type="search" placeholder="Filter failures by target, file, error, or step..." '
        f'aria-label="Filter failures"><select id="cat" aria-label="Framework filter">{opts}</select>'
        '<button id="exp" type="button">Expand all</button><button id="col" type="button">Collapse all</button>'
        '<span id="cnt" class="cnt"></span></div>'
    )
    parts.append("<section>" + "\n".join(_render_failure_card(i, f) for i, f in enumerate(report.failures, 1)) + "</section>")
    return _wrap_doc(f"CI Triage — {report.source}", "\n".join(parts))


def _render_diff_table(title: str, entries: list[DiffEntry], cat: str, fill_cls: str, bar_col: str, max_d: float) -> str:
    rows: list[str] = []
    for item in entries:
        w = min(100.0, max(4.0, (abs(item.delta_ms) / max_d) * 100.0)) if max_d > 0 else 0.0
        delta_txt = ("+" if item.delta_ms > 0 else "") + _fmt_ms(item.delta_ms)
        rows.append(
            f'<tr data-row="1" data-cat="{_e(cat)}" data-search="{_e(f"{cat} {item.kind} {item.name}")}">'
            f'<td><span class="badge b-info">{_e(item.kind)}</span></td><td><code>{_e(item.name)}</code></td>'
            f'<td class="num">{_e(_fmt_ms(item.baseline_ms))}</td><td class="num">{_e(_fmt_ms(item.current_ms))}</td>'
            f'<td class="num"><strong>{_e(delta_txt)}</strong></td><td class="num">{_e(_fmt_pct(item.pct_change))}</td>'
            f'<td><span class="track"><span class="fill {fill_cls}" style="width:{w:.1f}%"></span></span></td></tr>'
        )
    return (
        f"<h2>{_e(title)} ({len(entries)})</h2><div class=\"tbl-wrap\"><table><thead><tr><th>Kind</th>"
        '<th>Step / Test</th><th class="num">Baseline</th><th class="num">Current</th><th class="num">Delta</th>'
        f'<th class="num">Change</th><th>{_e(bar_col)}</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def _render_unmatched(title: str, items: list[UnmatchedTiming], cat: str, badge_cls: str) -> str:
    if not items:
        return ""
    rows = "".join(
        f'<tr data-row="1" data-cat="{_e(cat)}" data-search="{_e(f"{cat} {u.kind} {u.name}")}">'
        f'<td><span class="badge {badge_cls}">{_e(u.kind)}</span></td>'
        f'<td><code>{_e(u.name)}</code></td><td class="num">{_e(_fmt_ms(u.duration_ms))}</td></tr>'
        for u in items
    )
    return (
        f'<details open><summary>{_e(title)} ({len(items)})</summary><div class="tbl-wrap" style="margin-top:8px">'
        f'<table><thead><tr><th>Kind</th><th>Step / Test</th><th class="num">Duration</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></details>"
    )


def format_diff_html(report: DiffReport) -> str:
    """Render a DiffReport as a self-contained HTML5 document with visual duration bars."""
    s = report.summary
    badge_cls = "b-err" if report.regressions else "b-ok"
    badge_txt = f"{len(report.regressions)} REGRESSION(S)" if report.regressions else "NO REGRESSIONS"
    delta_txt = ("+" if s.total_delta_ms > 0 else "") + _fmt_ms(s.total_delta_ms)
    parts = [
        "<header><div><h1>CI Duration Diff Report</h1>"
        f'<div class="sub">Baseline: <code>{_e(report.baseline)}</code> &rarr; Current: <code>{_e(report.current)}</code>'
        f' &middot; Threshold: <code>{_e(_fmt_threshold(report.threshold))}</code></div></div>'
        f'<span class="badge {badge_cls}">{_e(badge_txt)}</span></header>',
        '<section class="stats">'
        + _stat("Total Duration", f"{_e(_fmt_ms(s.baseline_total_ms))} &rarr; {_e(_fmt_ms(s.current_total_ms))}")
        + _stat("Total Delta", f"{_e(delta_txt)} ({_e(_fmt_pct(s.total_pct_change))})")
        + _stat("Regressed / Improved", f"{s.regressed_count} / {s.improved_count}")
        + _stat("Added / Removed", f"+{s.added_count} / -{s.removed_count}")
        + "</section>",
        '<div class="bar"><input id="q" type="search" placeholder="Filter steps or tests..." aria-label="Filter timings">'
        '<select id="cat" aria-label="Category filter"><option value="">All categories</option>'
        '<option value="regression">Regressions</option><option value="improvement">Improvements</option>'
        '<option value="added">Added</option><option value="removed">Removed</option></select>'
        '<span id="cnt" class="cnt"></span></div>',
    ]
    max_d = max((abs(e.delta_ms) for e in (*report.regressions, *report.improvements)), default=1.0) or 1.0
    if report.regressions:
        parts.append(_render_diff_table("Regressions", report.regressions, "regression", "fill-reg", "Impact", max_d))
    else:
        parts.append('<div class="empty">No duration regressions matching the active threshold.</div>')
    if report.improvements:
        parts.append(_render_diff_table("Improvements", report.improvements, "improvement", "fill-imp", "Gain", max_d))
    parts.append(_render_unmatched("Added Steps / Tests", report.added, "added", "b-warn"))
    parts.append(_render_unmatched("Removed Steps / Tests", report.removed, "removed", "b-info"))
    return _wrap_doc(f"CI Duration Diff — {report.current}", "\n".join(p for p in parts if p))


__all__ = ["format_analysis_html", "format_diff_html"]
