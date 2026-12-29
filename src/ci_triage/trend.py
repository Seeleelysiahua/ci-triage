"""Multi-run duration trend analysis (`ci-triage trend`) with Unicode sparklines."""

from __future__ import annotations

import statistics

from ci_triage.cleaner import clean_log
from ci_triage.differ import _compute_total_ms, _index_timings
from ci_triage.models import CleanedLog, ThresholdSpec, TrendEntry, TrendReport
from ci_triage.timing import extract_timings

_SPARK_CHARS = "▁▂▃▄▅▆▇█"


def render_sparkline(values: list[float | None]) -> str:
    """Render a compact Unicode sparkline for a duration series."""
    present = [v for v in values if v is not None]
    if not present:
        return ""
    lo = min(present)
    hi = max(present)
    span = hi - lo
    out: list[str] = []
    for v in values:
        if v is None:
            out.append("·")
        elif span <= 0.0:
            out.append(_SPARK_CHARS[3])
        else:
            idx = int(round(((v - lo) / span) * (len(_SPARK_CHARS) - 1)))
            out.append(_SPARK_CHARS[max(0, min(len(_SPARK_CHARS) - 1, idx))])
    return "".join(out)


def _is_monotonic_slowdown(present: list[float]) -> bool:
    if len(present) < 3 or present[-1] <= present[0]:
        return False
    return all(b >= a for a, b in zip(present, present[1:]))


def trend_logs(
    logs: list[CleanedLog],
    *,
    threshold: ThresholdSpec | None = None,
    top: int = 10,
    kind: str = "auto",
) -> TrendReport:
    """Analyze duration trends across 2+ chronological CleanedLogs."""
    if len(logs) < 2:
        raise ValueError("Trend analysis requires at least 2 logs.")

    thresh = threshold if threshold is not None else ThresholdSpec()
    per_run_indexed: list[dict[tuple[str, str, int], float]] = []
    display_names: dict[tuple[str, str, int], tuple[str, str]] = {}
    run_totals: list[float] = []

    for lg in logs:
        items = extract_timings(lg, kind=kind)
        run_totals.append(_compute_total_ms(items, kind=kind))
        indexed = _index_timings(items)
        per_run_indexed.append({k: v.duration_ms for k, v in indexed.items()})
        for k, v in indexed.items():
            display_names[k] = (v.name, v.kind)

    all_keys = list(display_names.keys())
    matched_entries: list[TrendEntry] = []

    for key in all_keys:
        series: list[float | None] = [run_map.get(key) for run_map in per_run_indexed]
        present = [v for v in series if v is not None]
        if len(present) < 2:
            continue

        first_ms = present[0]
        last_ms = present[-1]
        median_ms = float(statistics.median(present))
        delta_ms = last_ms - first_ms
        pct_change = (delta_ms / first_ms) * 100.0 if first_ms > 0 else None

        name, item_kind = display_names[key]
        matched_entries.append(
            TrendEntry(
                name=name,
                kind=item_kind,
                series_ms=series,
                first_ms=first_ms,
                median_ms=median_ms,
                last_ms=last_ms,
                delta_ms=delta_ms,
                pct_change=pct_change,
                sparkline=render_sparkline(series),
                monotonic_slowdown=_is_monotonic_slowdown(present),
            )
        )

    regressed = [
        e for e in matched_entries if thresh.matches(e.delta_ms, e.pct_change)
    ]
    regressed.sort(
        key=lambda e: (
            not e.monotonic_slowdown,
            -e.delta_ms,
            -(e.pct_change if e.pct_change is not None else 0.0),
            e.name,
        )
    )
    shown = regressed[:top] if top > 0 else regressed

    return TrendReport(
        sources=[lg.source for lg in logs],
        threshold=thresh,
        run_totals_ms=run_totals,
        entries=shown,
        total_tracked=len(matched_entries),
        regressed_count=len(regressed),
    )


def trend_texts(
    inputs: list[tuple[str, bytes | str]],
    *,
    threshold: ThresholdSpec | None = None,
    top: int = 10,
    kind: str = "auto",
) -> TrendReport:
    """Clean and trend-analyze 2+ raw logs or JUnit XML inputs."""
    cleaned = [
        clean_log(raw, source=src, parse_timestamps=True) for src, raw in inputs
    ]
    return trend_logs(cleaned, threshold=threshold, top=top, kind=kind)
