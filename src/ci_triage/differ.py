"""Duration alignment and regression diff engine for `ci-triage diff`."""

from __future__ import annotations

import re

from ci_triage.cleaner import clean_log
from ci_triage.models import (
    CleanedLog,
    DiffEntry,
    DiffReport,
    DiffSummary,
    ThresholdSpec,
    TimingItem,
    UnmatchedTiming,
)
from ci_triage.timing import extract_timings

_PCT_TOKEN_RE = re.compile(r"^(\d+(?:\.\d+)?)%$")
_DUR_TOKEN_RE = re.compile(r"^(\d+(?:\.\d+)?)(ms|s|m)$", re.IGNORECASE)


def parse_threshold(spec: str | None) -> ThresholdSpec:
    """Parse a `--threshold` specification such as ``20%``, ``2s``, ``500ms``, or ``20%,2s``.

    Raises:
        ValueError: If any token in ``spec`` is malformed.
    """
    if spec is None or not spec.strip():
        return ThresholdSpec()

    min_pct: float | None = None
    min_delta_ms: float | None = None

    for raw_token in spec.split(","):
        token = raw_token.strip()
        if not token:
            continue

        pm = _PCT_TOKEN_RE.match(token)
        if pm:
            min_pct = float(pm.group(1))
            continue

        dm = _DUR_TOKEN_RE.match(token)
        if dm:
            val = float(dm.group(1))
            unit = dm.group(2).lower()
            if unit == "ms":
                min_delta_ms = val
            elif unit == "s":
                min_delta_ms = val * 1000.0
            elif unit == "m":
                min_delta_ms = val * 60_000.0
            continue

        raise ValueError(
            f"Invalid threshold token {token!r}. Expected percentage (e.g. '20%') "
            "or duration (e.g. '2s', '500ms', '1.5m'), optionally comma-separated."
        )

    if min_pct is None and min_delta_ms is None:
        raise ValueError(f"Invalid empty threshold specification: {spec!r}")

    return ThresholdSpec(min_pct=min_pct, min_delta_ms=min_delta_ms)


def _normalize_key(name: str) -> str:
    """Normalize a step or test name for resilient cross-run alignment."""
    s = name.strip()
    if (
        "  " not in s
        and "\t" not in s
        and "\n" not in s
        and "\r" not in s
        and "\x0b" not in s
        and "\x0c" not in s
        and s.isascii()
    ):
        return s
    return " ".join(s.split())


def _index_timings(items: list[TimingItem]) -> dict[tuple[str, str, int], TimingItem]:
    """Index timing items by `(kind, normalized_name, occurrence_idx)` to preserve duplicates."""
    counts: dict[tuple[str, str], int] = {}
    indexed: dict[tuple[str, str, int], TimingItem] = {}
    for item in items:
        norm = _normalize_key(item.name)
        first_key = (item.kind, norm, 0)
        if first_key not in indexed:
            indexed[first_key] = item
        else:
            base_key = (item.kind, norm)
            occ = counts.get(base_key, 1)
            counts[base_key] = occ + 1
            indexed[(item.kind, norm, occ)] = item
    return indexed


def _compute_total_ms(items: list[TimingItem], *, kind: str) -> float:
    """Compute total elapsed time without double-counting nested groups or tests inside steps."""
    if kind == "test":
        return sum(it.duration_ms for it in items)
    step_items = items if kind == "step" else [it for it in items if it.kind == "step"]
    if step_items:
        top_level = [it for it in step_items if not it.is_nested]
        return sum(it.duration_ms for it in (top_level or step_items))
    return sum(it.duration_ms for it in items)


def diff_logs(
    baseline_log: CleanedLog,
    current_log: CleanedLog,
    *,
    threshold: ThresholdSpec | None = None,
    top: int = 10,
    kind: str = "auto",
) -> DiffReport:
    """Compare durations between two cleaned logs and rank worst regressions."""
    thresh = threshold if threshold is not None else ThresholdSpec()

    base_items = extract_timings(baseline_log, kind=kind)
    curr_items = extract_timings(current_log, kind=kind)

    base_idx = _index_timings(base_items)
    curr_idx = _index_timings(curr_items)

    matched_entries: list[DiffEntry] = []
    added: list[UnmatchedTiming] = []
    removed: list[UnmatchedTiming] = []

    for key, curr_item in curr_idx.items():
        base_item = base_idx.get(key)
        if base_item is None:
            added.append(
                UnmatchedTiming(
                    name=curr_item.name,
                    kind=curr_item.kind,
                    duration_ms=curr_item.duration_ms,
                )
            )
            continue

        delta_ms = curr_item.duration_ms - base_item.duration_ms
        pct_change = (
            (delta_ms / base_item.duration_ms) * 100.0
            if base_item.duration_ms > 0
            else None
        )
        matched_entries.append(
            DiffEntry(
                name=curr_item.name,
                kind=curr_item.kind,
                baseline_ms=base_item.duration_ms,
                current_ms=curr_item.duration_ms,
                delta_ms=delta_ms,
                pct_change=pct_change,
            )
        )

    for key, base_item in base_idx.items():
        if key not in curr_idx:
            removed.append(
                UnmatchedTiming(
                    name=base_item.name,
                    kind=base_item.kind,
                    duration_ms=base_item.duration_ms,
                )
            )

    regressions_all = [
        entry
        for entry in matched_entries
        if thresh.matches(entry.delta_ms, entry.pct_change)
    ]
    regressions_all.sort(
        key=lambda e: (-e.delta_ms, -(e.pct_change if e.pct_change is not None else 0.0), e.name)
    )
    improvements_all = [entry for entry in matched_entries if entry.delta_ms < 0]
    improvements_all.sort(
        key=lambda e: (e.delta_ms, e.pct_change if e.pct_change is not None else 0.0, e.name)
    )
    improved_count = len(improvements_all)

    display_regressions = regressions_all[:top] if top > 0 else regressions_all
    display_improvements = improvements_all[:top] if top > 0 else improvements_all
    added.sort(key=lambda a: (-a.duration_ms, a.name))
    removed.sort(key=lambda r: (-r.duration_ms, r.name))

    base_total = _compute_total_ms(base_items, kind=kind)
    curr_total = _compute_total_ms(curr_items, kind=kind)
    total_delta = curr_total - base_total
    total_pct = (total_delta / base_total) * 100.0 if base_total > 0 else None

    summary = DiffSummary(
        matched_count=len(matched_entries),
        regressed_count=len(regressions_all),
        improved_count=improved_count,
        added_count=len(added),
        removed_count=len(removed),
        baseline_total_ms=base_total,
        current_total_ms=curr_total,
        total_delta_ms=total_delta,
        total_pct_change=total_pct,
    )

    return DiffReport(
        baseline=baseline_log.source,
        current=current_log.source,
        threshold=thresh,
        summary=summary,
        regressions=display_regressions,
        improvements=display_improvements,
        added=added,
        removed=removed,
    )


def diff_texts(
    baseline_raw: bytes | str,
    current_raw: bytes | str,
    *,
    baseline_source: str = "baseline.log",
    current_source: str = "current.log",
    threshold: ThresholdSpec | None = None,
    top: int = 10,
    kind: str = "auto",
) -> DiffReport:
    """Clean and compare two raw CI logs in one call."""
    base_clean = clean_log(baseline_raw, source=baseline_source, parse_timestamps=True)
    curr_clean = clean_log(current_raw, source=current_source, parse_timestamps=True)
    return diff_logs(
        base_clean,
        curr_clean,
        threshold=threshold,
        top=top,
        kind=kind,
    )
