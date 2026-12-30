"""Stack trace folding, third-party frame collapsing, and failure deduplication."""

from __future__ import annotations

import re

from ci_triage.models import FailureItem

# Patterns identifying noisy third-party / runtime stack frames
_LIBRARY_FRAME_RE = re.compile(
    r"(?:"
    r"site-packages[/\\]"
    r"|dist-packages[/\\]"
    r"|node_modules[/\\]"
    r"|/usr/lib/python"
    r"|/usr/local/lib/python"
    r"|lib/python3\.\d+/"
    r"|_pytest[/\\]"
    r"|pluggy[/\\]"
    r"|node:internal/"
    r"|\(internal/"
    r"|/rustc/[0-9a-f]+/"
    r"|\.cargo/registry/"
    r")"
)

# Normalize volatile memory addresses when comparing frames/messages
_VOLATILE_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{6,}")


def _normalize_frame_key(line: str) -> str:
    """Create a comparison key for detecting repeated stack frames/cycles."""
    s = line.strip()
    if "0x" in s:
        s = _VOLATILE_ADDR_RE.sub("0xADDR", s)
    return s


def _normalize_message_key(message: str) -> str:
    """Normalize a failure message for root-cause deduplication."""
    s = " ".join(message.strip().split())
    if "0x" in s:
        s = _VOLATILE_ADDR_RE.sub("0xADDR", s)
    return s


def fold_repeated_lines(lines: list[str], *, min_repeats: int = 3) -> list[str]:
    """Fold consecutive repeated lines or short repeating cycles (period 1..4).

    For example, a recursive traceback repeating a 2-line frame pair 25 times
    is collapsed to one occurrence followed by
    ``... (24 repeated cycles / 48 lines folded) ...``.
    """
    n = len(lines)
    if n < min_repeats:
        return list(lines)

    keys = [_normalize_frame_key(line) for line in lines]
    result: list[str] = []
    i = 0

    while i < n:
        # Never fold empty lines via cycle logic
        if not keys[i]:
            result.append(lines[i])
            i += 1
            continue

        matched_period = 0
        matched_count = 0

        # Check repeating block lengths 1..4
        for period in range(1, 5):
            if i + period * min_repeats > n:
                break
            if min_repeats >= 2 and keys[i] != keys[i + period]:
                continue
            block = keys[i : i + period]
            # Avoid matching all-blank blocks
            if not any(block):
                continue
            count = 1
            pos = i + period
            while pos + period <= n and keys[pos : pos + period] == block:
                count += 1
                pos += period
            if count >= min_repeats:
                matched_period = period
                matched_count = count
                break

        if matched_period > 0:
            # Keep the first occurrence of the block, fold the remaining (count - 1) copies
            result.extend(lines[i : i + matched_period])
            folded_copies = matched_count - 1
            folded_lines = folded_copies * matched_period
            if matched_period == 1:
                result.append(f"... ({folded_lines} repeated lines folded) ...")
            else:
                result.append(
                    f"... ({folded_copies} repeated cycles / {folded_lines} lines folded) ..."
                )
            i += matched_count * matched_period
        else:
            result.append(lines[i])
            i += 1

    return result


def fold_library_frames(lines: list[str], *, min_run: int = 3) -> list[str]:
    """Collapse runs of third-party / stdlib / runtime frames inside stack traces."""
    if len(lines) < min_run:
        return list(lines)

    result: list[str] = []
    lib_run: list[str] = []
    lib_frame_count = 0
    in_lib_frame = False

    def _flush() -> None:
        nonlocal lib_run, lib_frame_count, in_lib_frame
        if lib_frame_count >= min_run:
            result.append(lib_run[0])
            result.append(
                f"... ({lib_frame_count - 1} library/runtime frames folded) ..."
            )
        else:
            result.extend(lib_run)
        lib_run = []
        lib_frame_count = 0
        in_lib_frame = False

    for line in lines:
        stripped = line.lstrip()
        is_error_line = stripped.startswith(("E   ", "Error:", "error"))
        if not is_error_line and ("/" in line or "\\" in line) and _LIBRARY_FRAME_RE.search(line):
            lib_run.append(line)
            lib_frame_count += 1
            in_lib_frame = True
        elif in_lib_frame and (line.startswith(("    ", "\t")) and not is_error_line):
            # Indented source snippet belonging to the preceding library frame
            lib_run.append(line)
        else:
            if lib_run:
                _flush()
            result.append(line)

    if lib_run:
        _flush()
    return result


def fold_context(lines: list[str], *, max_lines: int = 8) -> list[str]:
    """Apply cycle folding, library frame collapsing, and window trimming to context lines."""
    if not lines:
        return []

    # Strip leading/trailing empty lines
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    trimmed = lines[start:end]
    if not trimmed:
        return []

    folded = fold_repeated_lines(trimmed, min_repeats=3)
    folded = fold_library_frames(folded, min_run=3)

    if max_lines <= 0 or len(folded) <= max_lines:
        return folded

    # Preserve both the leading anchor (source/entry) and the trailing root error lines
    if max_lines <= 3:
        return folded[-max_lines:]

    head_count = max(2, max_lines // 3)
    tail_count = max_lines - head_count - 1
    omitted = len(folded) - head_count - tail_count
    return [
        *folded[:head_count],
        f"... ({omitted} lines omitted) ...",
        *folded[-tail_count:],
    ]


def deduplicate_failures(
    failures: list[FailureItem],
    *,
    group_same_root_cause: bool = True,
    max_related_targets: int = 10,
) -> tuple[list[FailureItem], int]:
    """Deduplicate identical or same-root-cause failures.

    Returns:
        Tuple of ``(unique_failures, total_failure_count)``.
    """
    if not failures:
        return [], 0

    total = sum(f.occurrences for f in failures)
    deduped: list[FailureItem] = []
    index_by_key: dict[tuple[str, str, str, str, str], FailureItem] = {}

    for item in failures:
        loc_key = item.location.format() if item.location else ""
        err_key = item.error_code or item.error_type or ""
        msg_key = _normalize_message_key(item.message)

        if group_same_root_cause and loc_key:
            # Group failures pointing to the exact same file:line + error + message
            key = (item.framework, loc_key, err_key, msg_key, "")
        else:
            # Without a concrete location (or with dedupe disabled), require target match too
            key = (item.framework, loc_key, err_key, msg_key, item.target)

        existing = index_by_key.get(key)
        if existing is None:
            index_by_key[key] = item
            deduped.append(item)
        else:
            existing.occurrences += item.occurrences
            if (
                item.target
                and item.target != existing.target
                and item.target not in existing.related_targets
                and len(existing.related_targets) < max_related_targets
            ):
                existing.related_targets.append(item.target)
            # Prefer richer context if the first occurrence had none
            if not existing.context and item.context:
                existing.context = item.context

    return deduped, total
