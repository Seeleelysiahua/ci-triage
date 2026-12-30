"""High-speed, single-pass CI log noise cleaning engine.

Strips ANSI escape sequences, resolves carriage-return progress redraws,
extracts GitHub Actions ISO timestamps, ##[group]/##[endgroup] spans, and
annotations (##[command], ##[error], ##[warning], ##[notice]), and filters
progress-bar / spinner spam while preserving exact source line numbers.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from ci_triage.models import CleanedLog, LogGroup, LogLine
from ci_triage.platform_ci import clean_platform_line_prefix, parse_platform_marker
from ci_triage.platform_ci_ext import (
    clean_jenkins_timestamp,
    parse_extended_platform_marker,
)

# Pre-compiled ANSI escape matcher (OSC, CSI 7-bit/8-bit, and 2-byte ESC)
_ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]"
)

# GitHub Actions ISO-8601 UTC timestamp prefix:
# e.g. "2026-04-12T10:15:32.1234567Z " or "2026-04-12T10:15:32Z "
_GHA_TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z(?:\s|$)"
)
# `gh run view --log` tab-delimited format: "<job>\t<step>\t2026-04-12T10:15:32.1234567Z <text>"
_GH_CLI_PREFIX_RE = re.compile(
    r"^(?P<job>[^\t]+)\t(?P<step>[^\t]+)\t(?=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})"
)

# GitHub Actions workflow commands / markers
_GHA_GROUP_PREFIX = "##[group]"
_GHA_ENDGROUP_PREFIX = "##[endgroup]"
_GHA_CMD_PREFIX = "##[command]"
_GHA_ERR_PREFIX = "##[error]"
_GHA_WARN_PREFIX = "##[warning]"
_GHA_NOTICE_PREFIX = "##[notice]"
_GHA_DEBUG_PREFIX = "##[debug]"

# Progress bar & download spam patterns (checked only after fast substring guards)
_BLOCK_BAR_RE = re.compile(r"[█▓▒░━╸╺■□]{4,}")
_PCT_OR_SPEED_RE = re.compile(
    r"(?:\d{1,3}(?:\.\d+)?%|\d+(?:\.\d+)?\s*(?:kB|KB|MB|GB|B)/s)"
)
_PROGRESS_BAR_RE = re.compile(
    r"(?:"
    r"\[[=#\-*>.\s]{5,}\]\s*\d{1,3}(?:\.\d+)?%"  # [=====>   ] 42%
    r"|^\s*(?:Downloading|Extracting|Unpacking|Fetching|Resolving|Receiving objects|Compressing objects|Counting objects|Writing objects)\b.*(?:\d{1,3}%|\d+(?:\.\d+)?\s*(?:kB|KB|MB|GB|B)(?:/s|\s*/\s*\d+))"
    r"|^[0-9a-f]{12}:\s*(?:Pulling fs layer|Waiting|Downloading|Extracting|Verifying Checksum|Download complete|Pull complete|Already exists)\b"
    r"|^\s*\d{1,3}%\s*\|[█▓▒░=#\-\s]{4,}\|"  # tqdm style: 42% |████    |
    r"|^\s*[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏|/\\\-]\s*(?:Installing|Downloading|Fetching|Building|Resolving|Compiling|Loading|Waiting|Preparing)?\.{0,3}\s*$"
    r")"
)

# Fast character sets for `_is_progress_noise` pre-guards (avoids O(N) hint loops)
_SPINNER_CHARS = frozenset("|/-\\⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
_DOWNLOAD_FIRST_CHARS = frozenset("DEUFRCW")
_SPINNER_LINE_RE = re.compile(
    r"^[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏|/\\\-]\s*(?:Installing|Downloading|Fetching|Building|Resolving|Compiling|Loading|Waiting|Preparing)?\.{0,3}$"
)
_DOCKER_LAYER_RE = re.compile(
    r"^[0-9a-f]{12}:\s*(?:Pulling fs layer|Waiting|Downloading|Extracting|Verifying Checksum|Download complete|Pull complete|Already exists)\b"
)


def _parse_iso_ts(base: str, frac: str | None) -> datetime | None:
    """Fast, Python 3.11-3.14 safe ISO-8601 UTC timestamp parser."""
    try:
        if frac:
            # Normalize arbitrary fractional precision (e.g. 7 digits from GHA) to microseconds
            us = int(frac[:6].ljust(6, "0"))
            dt = datetime.fromisoformat(base)
            return dt.replace(microsecond=us, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(base)
        return dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _resolve_carriage_returns(line: str) -> str:
    """Collapse terminal carriage-return overwrites to final visible text."""
    if line.endswith("\r"):
        line = line[:-1]
    if "\r" not in line:
        return line
    parts = line.split("\r")
    # Walk backwards to find the last non-empty overwritten segment
    for part in reversed(parts):
        if part.strip():
            return part
    return parts[-1]


def _is_progress_noise(text: str) -> bool:
    """Return True if line is purely terminal progress-bar or spinner spam."""
    stripped = text.strip()
    if not stripped:
        return False
    ch = stripped[0]
    # Spinner lines (both Braille and ASCII `| Installing...`, `/ Building...`, etc.)
    if ch in _SPINNER_CHARS:
        if len(stripped) == 1:
            return True
        if _SPINNER_LINE_RE.match(stripped):
            return True
    # Docker pull layer status lines (`<12-hex>: Pulling fs layer`)
    if len(stripped) > 13 and stripped[12] == ":":
        if _DOCKER_LAYER_RE.match(stripped):
            return True
    # Progress bars & download counters always contain `%`, `/s`, or `<size>B / <total>`
    if "%" in stripped or "/s" in stripped:
        if _BLOCK_BAR_RE.search(stripped) and _PCT_OR_SPEED_RE.search(stripped):
            return True
        return bool(_PROGRESS_BAR_RE.search(stripped))
    if ch in _DOWNLOAD_FIRST_CHARS and "B" in stripped and "/" in stripped:
        return bool(_PROGRESS_BAR_RE.search(stripped))
    return False


def strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences from a string."""
    if "\x1b" not in text and "\x9b" not in text:
        return text
    return _ANSI_RE.sub("", text)


def clean_log(
    raw: bytes | str,
    *,
    source: str = "<stdin>",
    parse_timestamps: bool = True,
) -> CleanedLog:
    """Clean a raw CI/build log in a single pass.

    Args:
        raw: Raw log content as bytes or str. Malformed UTF-8 bytes are safely replaced.
        source: Display name for the log source (file path or ``<stdin>``).
        parse_timestamps: Whether to parse GHA ISO timestamps into ``datetime`` objects.

    Returns:
        A ``CleanedLog`` instance containing normalized lines and extracted metadata.
    """
    if isinstance(raw, (bytes, bytearray, memoryview)):
        decoded = bytes(raw).decode("utf-8", errors="replace")
    else:
        decoded = raw

    if not decoded:
        return CleanedLog(
            source=source,
            raw_line_count=0,
            noise_lines_removed=0,
            lines=[],
        )

    # Strip UTF-8 BOM if present on line 1
    if decoded.startswith("\ufeff"):
        decoded = decoded[1:]

    raw_lines = decoded.split("\n")
    # Ignore trailing empty split element after final newline
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    raw_line_count = len(raw_lines)
    cleaned_lines: list[LogLine] = []
    groups: list[LogGroup] = []
    group_stack: list[LogGroup] = []
    commands: list[tuple[int, str, str | None]] = []
    annotations: list[LogLine] = []

    noise_removed = 0
    has_timestamps = False
    prev_blank = False
    last_ts: datetime | None = None

    ansi_sub = _ANSI_RE.sub
    ts_match = _GHA_TS_RE.match
    gh_prefix_match = _GH_CLI_PREFIX_RE.match
    active_gh_step: LogGroup | None = None
    active_gh_key: tuple[str, str] | None = None

    for idx, line in enumerate(raw_lines, start=1):
        ts: datetime | None = None

        # 0. Pre-resolve GitLab CI section_start/section_end before \r overwrite collapses title
        if "section_start:" in line or "section_end:" in line:
            pm_raw = parse_platform_marker(line)
            if pm_raw is not None and pm_raw.platform == "gitlab":
                if pm_raw.timestamp is not None:
                    has_timestamps = True
                    if parse_timestamps:
                        ts = pm_raw.timestamp
                        last_ts = ts
                if pm_raw.kind == "group_start":
                    grp = LogGroup(
                        name=pm_raw.name,
                        start_line=idx,
                        end_line=idx,
                        start_time=ts or last_ts,
                        end_time=ts or last_ts,
                        is_nested=bool(group_stack) or active_gh_step is not None,
                    )
                    group_stack.append(grp)
                    groups.append(grp)
                elif pm_raw.kind == "group_end" and group_stack:
                    grp = group_stack.pop()
                    grp.end_line = idx
                    grp.end_time = ts or last_ts
                if not pm_raw.remainder:
                    noise_removed += 1
                    continue
                line = pm_raw.remainder

        # 0b. Extract Buildkite `_bk;t=` / bracketed ISO timestamps before ANSI strip
        if (
            "\x1b_bk;" in line
            or "\x1b]bk;" in line
            or "_bk;" in line
            or "bk;t=" in line
            or (len(line) >= 21 and line[0] == "[" and line[5] == "-")
        ):
            line, plat_ts = clean_platform_line_prefix(line)
            if plat_ts is not None:
                has_timestamps = True
                if parse_timestamps:
                    ts = plat_ts
                    last_ts = plat_ts

        # 1. Resolve \r\n and in-line \r terminal redraws
        if "\r" in line:
            line = _resolve_carriage_returns(line)

        # 2. Strip NUL bytes
        if "\x00" in line:
            line = line.replace("\x00", "")

        # 3. Strip ANSI escape codes (fast guard)
        if "\x1b" in line or "\x9b" in line:
            line = ansi_sub("", line)

        # 3b. Handle `gh run view --log` `<job>\t<step>\t<ISO_TS>` prefix
        gh_step_label: tuple[str, str] | None = None
        if "\t" in line:
            gm = gh_prefix_match(line)
            if gm:
                gh_step_label = (gm.group("job").strip(), gm.group("step").strip())
                line = line[gm.end() :]

        # 4. Extract GitHub Actions ISO timestamp prefix (fast char guard)
        if ts is None and len(line) >= 20 and line[4] == "-" and line[7] == "-" and line[10] == "T":
            m = ts_match(line)
            if m:
                has_timestamps = True
                if parse_timestamps:
                    ts = _parse_iso_ts(m.group(1), m.group(2))
                    if ts is not None:
                        last_ts = ts
                line = line[m.end() :]
                # Strip ANSI again if ANSI appeared right after timestamp
                if "\x1b" in line or "\x9b" in line:
                    line = ansi_sub("", line)

        # Track synthetic LogGroup spans from `gh run view --log` step transitions
        if gh_step_label is not None:
            if gh_step_label != active_gh_key:
                if active_gh_step is not None:
                    active_gh_step.end_line = idx - 1
                    if active_gh_step.end_time is None:
                        active_gh_step.end_time = ts or last_ts
                step_display = f"{gh_step_label[0]} / {gh_step_label[1]}"
                active_gh_step = LogGroup(
                    name=step_display,
                    start_line=idx,
                    end_line=idx,
                    start_time=ts or last_ts,
                    end_time=ts or last_ts,
                )
                groups.append(active_gh_step)
                active_gh_key = gh_step_label
            elif active_gh_step is not None:
                active_gh_step.end_line = idx
                if ts is not None:
                    active_gh_step.end_time = ts

        # 4b. Handle Buildkite (`---`/`+++`/`~~~`), Azure (`##[section]`), Jenkins (`[Pipeline]`), TeamCity (`##teamcity[`)
        if line.startswith(("##[section]", "--- ", "+++ ", "~~~ ", "[Pipeline]", "##teamcity[")):
            pm = (
                parse_extended_platform_marker(line)
                if line.startswith(("[Pipeline]", "##teamcity["))
                else parse_platform_marker(line)
            )
            if pm is not None:
                if pm.timestamp is not None:
                    has_timestamps = True
                    if parse_timestamps and ts is None:
                        ts = pm.timestamp
                        last_ts = ts
                if pm.kind == "group_start":
                    grp = LogGroup(
                        name=pm.name,
                        start_line=idx,
                        end_line=idx,
                        start_time=ts or last_ts,
                        end_time=ts or last_ts,
                        is_nested=bool(group_stack) or active_gh_step is not None,
                    )
                    group_stack.append(grp)
                    groups.append(grp)
                elif pm.kind == "group_end":
                    if group_stack:
                        grp = group_stack.pop()
                        grp.end_line = idx
                        grp.end_time = ts or last_ts
                elif pm.kind == "step_switch":
                    if group_stack:
                        prev_grp = group_stack.pop()
                        prev_grp.end_line = idx - 1
                        prev_grp.end_time = ts or last_ts
                    grp = LogGroup(
                        name=pm.name,
                        start_line=idx,
                        end_line=idx,
                        start_time=ts or last_ts,
                        end_time=ts or last_ts,
                        is_nested=active_gh_step is not None,
                    )
                    group_stack.append(grp)
                    groups.append(grp)
                noise_removed += 1
                continue
        elif ts is None and len(line) >= 10 and line[2] == ":" and line[5] == ":":
            line, j_ts = clean_jenkins_timestamp(line)
            if j_ts is not None:
                has_timestamps = True
                if parse_timestamps:
                    ts = j_ts
                    last_ts = j_ts

        # 5. Handle GitHub Actions workflow markers
        annotation: str | None = None
        if line.startswith("##["):
            if line.startswith(_GHA_GROUP_PREFIX):
                grp_name = line[len(_GHA_GROUP_PREFIX) :].strip()
                grp = LogGroup(
                    name=grp_name,
                    start_line=idx,
                    end_line=idx,
                    start_time=ts or last_ts,
                    end_time=ts or last_ts,
                    is_nested=bool(group_stack) or active_gh_step is not None,
                )
                group_stack.append(grp)
                groups.append(grp)
                noise_removed += 1
                continue
            if line.startswith(_GHA_ENDGROUP_PREFIX):
                if group_stack:
                    grp = group_stack.pop()
                    grp.end_line = idx
                    grp.end_time = ts or last_ts
                noise_removed += 1
                continue
            if line.startswith(_GHA_DEBUG_PREFIX):
                noise_removed += 1
                continue
            if line.startswith(_GHA_CMD_PREFIX):
                cmd_text = line[len(_GHA_CMD_PREFIX) :].strip()
                active_group_name = (
                    group_stack[-1].name
                    if group_stack
                    else (active_gh_step.name if active_gh_step is not None else None)
                )
                commands.append((idx, cmd_text, active_group_name))
                if group_stack:
                    if group_stack[-1].command is None:
                        group_stack[-1].command = cmd_text
                elif active_gh_step is not None and active_gh_step.command is None:
                    active_gh_step.command = cmd_text
                line = cmd_text
                annotation = "command"
            elif line.startswith(_GHA_ERR_PREFIX):
                line = line[len(_GHA_ERR_PREFIX) :].strip()
                annotation = "error"
            elif line.startswith(_GHA_WARN_PREFIX):
                line = line[len(_GHA_WARN_PREFIX) :].strip()
                annotation = "warning"
            elif line.startswith(_GHA_NOTICE_PREFIX):
                line = line[len(_GHA_NOTICE_PREFIX) :].strip()
                annotation = "notice"

        # Update end boundary of innermost open group in O(1); outer groups finalize on pop/EOF
        if group_stack:
            top_grp = group_stack[-1]
            top_grp.end_line = idx
            if ts is not None:
                top_grp.end_time = ts

        # 6. Drop progress-bar / spinner spam
        if annotation is None and _is_progress_noise(line):
            noise_removed += 1
            continue

        # 7. Collapse consecutive blank lines
        if not line or line.isspace():
            if prev_blank:
                noise_removed += 1
                continue
            prev_blank = True
            line = ""
        else:
            prev_blank = False
            line = line.rstrip()

        active_group = (
            group_stack[-1].name
            if group_stack
            else (active_gh_step.name if active_gh_step is not None else None)
        )
        log_line = LogLine(
            raw_line_no=idx,
            text=line,
            timestamp=ts,
            group=active_group,
            annotation=annotation,
        )
        cleaned_lines.append(log_line)
        if annotation in ("error", "warning"):
            annotations.append(log_line)

    # Close any unclosed groups cleanly at EOF
    for grp in group_stack:
        grp.end_line = raw_line_count
        if last_ts is not None:
            grp.end_time = last_ts

    return CleanedLog(
        source=source,
        raw_line_count=raw_line_count,
        noise_lines_removed=noise_removed,
        lines=cleaned_lines,
        groups=groups,
        commands=commands,
        annotations=annotations,
        has_timestamps=has_timestamps,
    )
