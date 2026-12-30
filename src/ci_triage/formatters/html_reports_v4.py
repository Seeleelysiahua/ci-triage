"""Self-contained, zero-dependency, XSS-safe HTML5 report formatters for v0.5.0."""

from __future__ import annotations

import html
from typing import Sequence

from ci_triage.failure_diff import FailureDiffReport, FingerprintedFailure
from ci_triage.flaky import FlakyEntry, FlakyReport

_CSS = (
    ":root{--bg:#f8fafc;--card:#fff;--fg:#0f172a;--muted:#475569;--bd:#e2e8f0;--code:#f1f5f9;"
    "--err:#dc2626;--err-bg:#fef2f2;--ok:#16a34a;--ok-bg:#f0fdf4;--warn:#d97706;--warn-bg:#fffbeb;"
    "--info:#2563eb;--info-bg:#eff6ff;--dim:#94a3b8}"
    "@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#e5e7eb;--muted:#94a3b8;"
    "--bd:#1f2937;--code:#0f172a;--err:#f87171;--err-bg:#450a0a;--ok:#4ade80;--ok-bg:#052e16;"
    "--warn:#fbbf24;--warn-bg:#451a03;--info:#60a5fa;--info-bg:#172554;--dim:#64748b}}"
    "*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);"
    "font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}"
    "main{max-width:1140px;margin:0 auto;padding:20px 16px 40px}"
    "header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;"
    "margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid var(--bd)}"
    "h1{margin:0;font-size:20px}.sub{color:var(--muted);font-size:12px;margin-top:4px;word-break:break-all}"
    ".badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600}"
    ".b-err{background:var(--err-bg);color:var(--err)}.b-ok{background:var(--ok-bg);color:var(--ok)}"
    ".b-warn{background:var(--warn-bg);color:var(--warn)}.b-info{background:var(--info-bg);color:var(--info)}"
    ".stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:14px 0}"
    ".stat{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:10px 12px}"
    ".stat .k{font-size:11px;text-transform:uppercase;color:var(--muted);letter-spacing:.03em}"
    ".stat .v{font-size:20px;font-weight:700;margin-top:2px}"
    ".v-err{color:var(--err)}.v-warn{color:var(--warn)}.v-ok{color:var(--ok)}"
    ".bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0}"
    ".fgrp{display:inline-flex;flex-wrap:wrap;gap:4px}"
    ".bar input,.bar button{background:var(--card);color:var(--fg);border:1px solid var(--bd);"
    "border-radius:6px;padding:6px 10px;font:inherit}.bar input{flex:1 1 220px}.bar button{cursor:pointer}"
    ".fbtn.active{background:var(--info);border-color:var(--info);color:#fff;font-weight:600}"
    ".bar .cnt{color:var(--muted);font-size:12px;margin-left:auto}"
    ".card{background:var(--card);border:1px solid var(--bd);border-left:4px solid var(--bd);"
    "border-radius:8px;padding:12px 14px;margin-bottom:10px}"
    ".card-new{border-left-color:var(--err)}.card-existing{border-left-color:var(--warn)}"
    ".card-fixed{border-left-color:var(--ok)}"
    ".card-h{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between}"
    ".card-r{display:flex;flex-wrap:wrap;gap:6px;align-items:center}"
    ".fp{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;padding:2px 7px;"
    "border-radius:999px;background:var(--code);border:1px solid var(--bd);color:var(--muted)}"
    ".meta{color:var(--muted);font-size:12px;margin-top:5px;display:flex;flex-wrap:wrap;gap:10px}"
    ".msg{margin:8px 0 0;font-weight:500;word-break:break-word}"
    "code{background:var(--code);padding:1px 5px;border-radius:4px;font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}"
    "details{margin-top:8px}summary{cursor:pointer;color:var(--info);font-size:12px;font-weight:600}"
    "pre{margin:8px 0 0;padding:10px;background:var(--code);border:1px solid var(--bd);border-radius:6px;"
    "overflow-x:auto;font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}pre code{background:none;padding:0}"
    ".tbl-wrap{overflow-x:auto;background:var(--card);border:1px solid var(--bd);border-radius:8px}"
    "table{width:100%;border-collapse:collapse;font-size:13px}"
    "th,td{padding:8px 10px;border-bottom:1px solid var(--bd);text-align:left;vertical-align:middle}"
    "th{font-size:11px;text-transform:uppercase;color:var(--muted);background:var(--code);white-space:nowrap}"
    "td.num,th.num{text-align:right;white-space:nowrap}tr:last-child td{border-bottom:none}"
    ".rate{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}"
    ".track{width:76px;height:8px;background:var(--code);border-radius:999px;overflow:hidden;display:inline-block}"
    ".fill{display:block;height:100%;border-radius:999px}.fill-pass{background:var(--ok)}.fill-flip{background:var(--err)}"
    ".hist{display:inline-flex;flex-wrap:wrap;gap:2px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}"
    ".chip{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;"
    "border-radius:4px;font-size:12px;font-weight:700}"
    ".ch-p{background:var(--ok-bg);color:var(--ok)}.ch-f{background:var(--err-bg);color:var(--err)}"
    ".ch-s{background:var(--code);color:var(--muted)}.ch-m{background:transparent;color:var(--dim);border:1px dashed var(--bd)}"
    ".empty{background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:20px;color:var(--muted);text-align:center}"
    "[hidden]{display:none!important}"
)

_JS = (
    '(function(){var q=document.getElementById("q"),c=document.getElementById("cnt"),'
    'rows=[].slice.call(document.querySelectorAll("[data-row]")),'
    'btns=[].slice.call(document.querySelectorAll("[data-filter]")),active="";'
    'function apply(){var t=(q?q.value:"").trim().toLowerCase(),v=0;'
    'rows.forEach(function(el){var s=(el.dataset.search||el.textContent||"").toLowerCase();'
    'var ok=(!t||s.indexOf(t)!==-1)&&(!active||el.dataset.cat===active);el.hidden=!ok;if(ok)v++;});'
    'if(c)c.textContent="Showing "+v+" / "+rows.length;}'
    'btns.forEach(function(b){b.addEventListener("click",function(){active=b.dataset.filter||"";'
    'btns.forEach(function(x){var on=x===b;x.classList.toggle("active",on);x.setAttribute("aria-pressed",on?"true":"false");});'
    'apply();});});'
    'if(q)q.addEventListener("input",apply);'
    'var e=document.getElementById("exp"),k=document.getElementById("col");'
    'if(e)e.addEventListener("click",function(){document.querySelectorAll("details").forEach(function(d){d.open=true;});});'
    'if(k)k.addEventListener("click",function(){document.querySelectorAll("details").forEach(function(d){d.open=false;});});'
    'apply();})();'
)


def _e(value: str) -> str:
    """Strictly escape text for HTML content and quoted attributes."""
    return html.escape(value, quote=True)


def _wrap_doc(title: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{_e(title)}</title>\n<style>{_CSS}</style>\n</head>\n"
        f"<body>\n<main>\n{body}\n</main>\n<script>{_JS}</script>\n</body>\n</html>\n"
    )


def _kpi(label: str, value_html: str, cls: str = "") -> str:
    v_cls = f"v {cls}" if cls else "v"
    return f'<div class="stat"><div class="k">{_e(label)}</div><div class="{v_cls}">{value_html}</div></div>'


def _filter_btn(label: str, value: str, *, active: bool = False) -> str:
    cls = "fbtn active" if active else "fbtn"
    pressed = "true" if active else "false"
    return (
        f'<button type="button" class="{cls}" data-filter="{_e(value)}" '
        f'aria-pressed="{pressed}">{_e(label)}</button>'
    )


def _render_diff_card(idx: int, ff: FingerprintedFailure, cat: str, badge_label: str, badge_cls: str) -> str:
    item = ff.item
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
    search_blob = " ".join(
        p for p in (cat, badge_label, ff.fingerprint, item.framework, item.target, loc, err_label, item.message, item.step or "")
        if p
    )
    return (
        f'<article class="card card-{_e(cat)}" data-row="1" data-cat="{_e(cat)}" data-search="{_e(search_blob)}">'
        f'<div class="card-h"><div><strong>#{idx}</strong> '
        f'<span class="badge {badge_cls}">{_e(badge_label)}</span> '
        f'<span class="badge b-info">{_e(item.framework)}</span> '
        f'<code>{_e(item.target)}</code>{occ}</div>'
        f'<div class="card-r"><span class="fp" title="Fingerprint">{_e(ff.fingerprint)}</span>'
        f'<span class="badge b-err">{_e(err_label)}</span></div></div>'
        f'{meta_html}<p class="msg">{_e(item.message)}</p>{ctx_html}</article>'
    )


def format_failure_diff_html(report: FailureDiffReport) -> str:
    """Render a FailureDiffReport as a self-contained interactive HTML5 document."""
    s = report.summary
    if s.new_count > 0:
        badge_cls, badge_txt = "b-err", f"{s.new_count} NEW FAILURE(S)"
    elif s.existing_count > 0:
        badge_cls, badge_txt = "b-warn", "PRE-EXISTING ONLY"
    elif s.fixed_count > 0:
        badge_cls, badge_txt = "b-ok", "ALL FIXED"
    else:
        badge_cls, badge_txt = "b-ok", "NO FAILURES"

    parts = [
        "<header><div><h1>CI Failure Diff Report</h1>"
        f'<div class="sub">Baseline: <code>{_e(report.baseline)}</code> &rarr; '
        f'Current: <code>{_e(report.current)}</code></div></div>'
        f'<span class="badge {badge_cls}">{_e(badge_txt)}</span></header>',
        '<section class="stats">'
        + _kpi("New", str(s.new_count), "v-err" if s.new_count else "")
        + _kpi("Pre-existing", str(s.existing_count), "v-warn" if s.existing_count else "")
        + _kpi("Fixed", str(s.fixed_count), "v-ok" if s.fixed_count else "")
        + _kpi("Baseline / Current", f"{s.baseline_count} &rarr; {s.current_count}")
        + "</section>",
    ]

    groups: Sequence[tuple[str, str, str, list[FingerprintedFailure]]] = (
        ("new", "New", "b-err", report.new_failures),
        ("existing", "Pre-existing", "b-warn", report.existing_failures),
        ("fixed", "Fixed", "b-ok", report.fixed_failures),
    )
    total_cards = sum(len(entries) for _, _, _, entries in groups)
    if total_cards == 0:
        parts.append('<div class="empty">No failures detected in baseline or current run.</div>')
        return _wrap_doc(f"CI Failure Diff — {report.current}", "\n".join(parts))

    btns = "".join((
        _filter_btn(f"All ({total_cards})", "", active=True),
        _filter_btn(f"New ({s.new_count})", "new"),
        _filter_btn(f"Pre-existing ({s.existing_count})", "existing"),
        _filter_btn(f"Fixed ({s.fixed_count})", "fixed"),
    ))
    parts.append(
        f'<div class="bar"><div class="fgrp" role="group" aria-label="Filter by status">{btns}</div>'
        '<input id="q" type="search" placeholder="Search target, file, fingerprint, error, or step..." '
        'aria-label="Filter failures"><button id="exp" type="button">Expand all</button>'
        '<button id="col" type="button">Collapse all</button><span id="cnt" class="cnt"></span></div>'
    )
    cards: list[str] = []
    idx = 0
    for cat, label, b_cls, entries in groups:
        for ff in entries:
            idx += 1
            cards.append(_render_diff_card(idx, ff, cat, label, b_cls))
    parts.append("<section>" + "\n".join(cards) + "</section>")
    return _wrap_doc(f"CI Failure Diff — {report.current}", "\n".join(parts))


def _render_history_chips(history: str) -> str:
    chips: list[str] = []
    for ch in history:
        if ch == "✓":
            chips.append('<span class="chip ch-p" title="Passed">✓</span>')
        elif ch == "✗":
            chips.append('<span class="chip ch-f" title="Failed">✗</span>')
        elif ch == "s":
            chips.append('<span class="chip ch-s" title="Skipped">s</span>')
        elif ch == "·":
            chips.append('<span class="chip ch-m" title="Not run">·</span>')
        else:
            chips.append(f'<span class="chip ch-m">{_e(ch)}</span>')
    return f'<span class="hist" aria-label="Run history: {_e(history)}">{"".join(chips)}</span>'


def _render_rate_bar(rate: float, fill_cls: str) -> str:
    pct = max(0.0, min(100.0, rate * 100.0))
    return (
        f'<span class="rate"><span>{pct:.0f}%</span>'
        f'<span class="track"><span class="fill {fill_cls}" style="width:{pct:.1f}%"></span></span></span>'
    )


def _render_flaky_row(idx: int, e: FlakyEntry) -> str:
    cat = "flaky" if e.is_flaky else "always-failing"
    st_badge = (
        '<span class="badge b-err">Flaky</span>'
        if e.is_flaky else '<span class="badge b-warn">Always failing</span>'
    )
    search_blob = f"{e.name} {cat} {e.history}"
    return (
        f'<tr data-row="1" data-cat="{_e(cat)}" data-search="{_e(search_blob)}">'
        f'<td class="num">{idx}</td><td><code>{_e(e.name)}</code></td><td>{st_badge}</td>'
        f'<td class="num">{e.runs}</td><td class="num">{e.pass_count}/{e.fail_count}/{e.skip_count}</td>'
        f'<td class="num">{e.flips}</td><td>{_render_rate_bar(e.flip_rate, "fill-flip")}</td>'
        f'<td>{_render_rate_bar(e.pass_rate, "fill-pass")}</td>'
        f'<td>{_render_history_chips(e.history)}</td></tr>'
    )


def format_flaky_html(report: FlakyReport) -> str:
    """Render a FlakyReport as a self-contained interactive HTML5 document."""
    if report.flaky_count > 0:
        badge_cls, badge_txt = "b-err", f"{report.flaky_count} FLAKY TEST(S)"
    elif report.entries:
        badge_cls, badge_txt = "b-warn", "ALWAYS FAILING"
    else:
        badge_cls, badge_txt = "b-ok", "NO FLAKY TESTS"

    src_html = ", ".join(f"<code>{_e(s)}</code>" for s in report.sources) if report.sources else "none"
    parts = [
        "<header><div><h1>CI Flaky Test Report</h1>"
        f'<div class="sub">Runs ({len(report.sources)}): {src_html}</div></div>'
        f'<span class="badge {badge_cls}">{_e(badge_txt)}</span></header>',
        '<section class="stats">'
        + _kpi("Total", str(report.total_tests))
        + _kpi("Flaky", str(report.flaky_count), "v-err" if report.flaky_count else "")
        + _kpi("Always Failing", str(report.always_failing_count), "v-warn" if report.always_failing_count else "")
        + _kpi("Runs", str(len(report.sources)))
        + "</section>",
    ]

    if not report.entries:
        parts.append('<div class="empty">No flaky tests detected.</div>')
        return _wrap_doc("CI Flaky Tests", "\n".join(parts))

    flaky_shown = sum(1 for e in report.entries if e.is_flaky)
    always_shown = len(report.entries) - flaky_shown
    btns = "".join((
        _filter_btn(f"All ({len(report.entries)})", "", active=True),
        _filter_btn(f"Flaky ({flaky_shown})", "flaky"),
        _filter_btn(f"Always Failing ({always_shown})", "always-failing"),
    ))
    parts.append(
        f'<div class="bar"><div class="fgrp" role="group" aria-label="Filter by status">{btns}</div>'
        '<input id="q" type="search" placeholder="Search flaky tests by name..." aria-label="Filter tests">'
        '<span id="cnt" class="cnt"></span></div>'
    )
    rows = "".join(_render_flaky_row(i, e) for i, e in enumerate(report.entries, 1))
    parts.append(
        '<div class="tbl-wrap"><table><thead><tr><th class="num">#</th><th>Test</th><th>Status</th>'
        '<th class="num">Runs</th><th class="num">P/F/S</th><th class="num">Flips</th>'
        '<th>Flip Rate</th><th>Pass Rate</th><th>History</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )
    return _wrap_doc("CI Flaky Tests", "\n".join(parts))


__all__ = ["format_failure_diff_html", "format_flaky_html"]
