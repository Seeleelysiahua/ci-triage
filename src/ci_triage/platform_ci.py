"""Multi-CI platform log marker and prefix parsers (GitLab CI, Buildkite, Azure Pipelines).

All parsers are strictly linear-time (ReDoS-free) and use Python 3.11+ stdlib only,
designed to be invoked directly from ``ci_triage.cleaner.clean_log`` in its
single-pass loop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# Valid Unix epoch bounds (1970-01-01 .. 2500-01-01 UTC) to guard against overflow.
_MIN_EPOCH_SEC = 0.0
_MAX_EPOCH_SEC = 16_725_225_600.0

# Pre-compiled ANSI escape matcher (identical grammar to cleaner._ANSI_RE; O(N))
_ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]"
)

# Leading ANSI sequence matcher for O(N) prefix skipping without nested quantifiers
_LEADING_ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]"
)

# GitLab CI collapsible section markers:
#   section_start:<unix_epoch>:<section_id>([options])?\r?\x1b[0K<title>
#   section_end:<unix_epoch>:<section_id>\r?\x1b[0K
_GITLAB_SECTION_RE = re.compile(
    r"^section_(?P<action>start|end):"
    r"(?P<epoch>\d{1,12}(?:\.\d{1,9})?):"
    r"(?P<id>[A-Za-z0-9_.-]+)"
    r"(?:\[(?P<opts>[^\]\r\n]*)\])?"
)

# Buildkite timestamp prefixes:
#   \x1b_bk;t=1710000000123\x07<rest>
#   \x1b_bk;t=1710000000123\x1b\\<rest>
#   \x1b]bk;t=1710000000123\x07<rest>
#   _bk;t=1710000000123\x07<rest>
#   _bk;t=1710000000123 <rest>
#   bk;t=1710000000123\x07<rest>  (if a naive ANSI stripper removed leading ESC _)
_BK_TS_RE = re.compile(
    r"^(?:(?:\x1b[_\]])|_)?bk;"
    r"(?:[^;\x07\x1b\r\n\s]{1,64};){0,4}"
    r"t=(?P<val>\d{10,16})"
    r"(?:;[^;\x07\x1b\r\n\s]{1,64}){0,4}"
    r"(?:(?P<term>\x07|\x1b\\)|(?P<sp> )|(?=\r|$))"
)

# Bracketed ISO-8601 timestamps (Azure Pipelines / Buildkite / generic CI):
#   [2026-04-12T10:15:32.1234567Z] <rest>
#   [2026-04-12 10:15:32+02:00] <rest>
_BRACKET_ISO_TS_RE = re.compile(
    r"^\[(?P<base>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d{1,12}))?"
    r"(?P<tz>Z|[+-]\d{2}:\d{2})?\]"
    r"(?: |(?=\r|$))"
)

# Unbracketed ISO-8601 UTC timestamps (Azure Pipelines / GitHub Actions):
#   2026-04-12T10:15:32.1234567Z <rest>
_UNBRACKETED_ISO_TS_RE = re.compile(
    r"^(?P<base>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d{1,12}))?Z(?: |(?=\r|$))"
)

# Azure Pipelines section command prefix
_AZURE_SECTION_PREFIX = "##[section]"

# Buildkite group prefixes (exact 3-char header + single space at column 0)
_BUILDKITE_PREFIXES = ("--- ", "+++ ", "~~~ ")

# Non-Buildkite prefixes that also begin with `--- ` or `+++ `
_PYTEST_CAPTURED_PREFIXES = (
    "Captured stdout",
    "Captured stderr",
    "Captured log",
    "Captured teardown",
    "Live log ",
)
_GO_TEST_STATUS_PREFIXES = (
    "PASS:",
    "FAIL:",
    "SKIP:",
    "BENCH:",
    "CONT:",
)
_DIFF_PATH_PREFIXES = (
    "a/",
    "b/",
    "/",
    "./",
    "../",
    "a\\",
    "b\\",
    "\\",
    ".\\",
    "..\\",
)
_DIFF_LABELS = frozenset(("(original)", "(refactored)", "(expected)", "(actual)"))
_DIVIDER_PUNCT = "-+~=_*# \t"


@dataclass(slots=True)
class PlatformMarker:
    """Normalized CI platform group/step marker extracted from a log line."""

    kind: str  # "group_start" | "group_end" | "step_switch"
    platform: str  # "gitlab" | "buildkite" | "azure"
    name: str
    timestamp: datetime | None = None
    remainder: str = ""


def _strip_ansi(text: str) -> str:
    """Strip ANSI escape sequences in O(N) time with fast guard."""
    if "\x1b" not in text and "\x9b" not in text:
        return text
    return _ANSI_RE.sub("", text)


def _skip_leading_ansi(text: str, pos: int = 0) -> int:
    """Advance ``pos`` past any contiguous ANSI escape sequences in O(N) time."""
    n = len(text)
    while pos < n and text[pos] in ("\x1b", "\x9b"):
        m = _LEADING_ANSI_RE.match(text, pos)
        if m is None or m.end() <= pos:
            break
        pos = m.end()
    return pos


def _epoch_to_utc(raw_value: str, *, allow_subsec_int: bool = False) -> datetime | None:
    """Convert a Unix epoch string into a UTC ``datetime`` safely.

    When ``allow_subsec_int`` is True (e.g. Buildkite ``_bk;t=``), 11-14 digit
    integers are interpreted as milliseconds and 15-16 digit integers as
    microseconds.
    """
    try:
        if "." in raw_value:
            sec = float(raw_value)
        else:
            digits = len(raw_value)
            ival = int(raw_value)
            if allow_subsec_int and 11 <= digits <= 14:
                sec = ival / 1_000.0
            elif allow_subsec_int and 15 <= digits <= 16:
                sec = ival / 1_000_000.0
            else:
                sec = float(ival)
    except ValueError:
        return None

    if not (_MIN_EPOCH_SEC <= sec <= _MAX_EPOCH_SEC):
        return None
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _parse_iso_components(
    base: str,
    frac: str | None,
    tz_str: str | None,
) -> datetime | None:
    """Parse ISO-8601 components into a normalized UTC ``datetime``."""
    try:
        dt = datetime.fromisoformat(base.replace(" ", "T"))
    except ValueError:
        return None

    if frac:
        us = int(frac[:6].ljust(6, "0"))
        dt = dt.replace(microsecond=us)

    if tz_str is None or tz_str == "Z":
        return dt.replace(tzinfo=timezone.utc)

    # Offset like "+02:00" or "-05:30"
    try:
        sign = 1 if tz_str[0] == "+" else -1
        hours = int(tz_str[1:3])
        minutes = int(tz_str[4:6])
        if hours > 23 or minutes > 59:
            return None
        tz = timezone(timedelta(hours=sign * hours, minutes=sign * minutes))
        return dt.replace(tzinfo=tz).astimezone(timezone.utc)
    except ValueError:
        return None


def clean_platform_line_prefix(line: str) -> tuple[str, datetime | None]:
    """Strip Buildkite ``_bk;t=...`` or bracketed ISO timestamp prefixes from ``line``.

    Returns ``(remaining_line, utc_timestamp)``. If no recognized platform
    prefix is present, returns ``(line, None)`` in O(1) time.
    """
    if not line:
        return line, None

    ch = line[0]

    # 1. Buildkite OSC/APC/bare timestamp prefixes: `\x1b_bk;t=...`, `_bk;t=...`, `bk;t=...`
    if (
        (ch == "\x1b" and len(line) > 5 and line[1] in ("_", "]") and line[2:5] == "bk;")
        or (ch == "_" and line.startswith("_bk;"))
        or (ch == "b" and line.startswith("bk;"))
    ):
        m = _BK_TS_RE.match(line)
        if m:
            ts = _epoch_to_utc(m.group("val"), allow_subsec_int=True)
            return line[m.end() :], ts

    # 2. Bracketed ISO-8601 timestamp prefixes: `[2026-04-12T10:15:32.123Z] ...`
    if ch == "[" and len(line) >= 21 and line[5] == "-" and line[8] == "-":
        m = _BRACKET_ISO_TS_RE.match(line)
        if m:
            ts = _parse_iso_components(m.group("base"), m.group("frac"), m.group("tz"))
            if ts is not None:
                return line[m.end() :], ts

    return line, None


def _parse_gitlab_marker(
    work: str,
    fallback_ts: datetime | None,
) -> PlatformMarker | None:
    """Parse GitLab CI ``section_start`` / ``section_end`` markers (raw or cleaned)."""
    pos = _skip_leading_ansi(work, 0)
    if not work.startswith("section_", pos):
        return None

    sub = work[pos:] if pos else work
    m = _GITLAB_SECTION_RE.match(sub)
    if m is None:
        return None

    end = m.end()
    has_opts = m.group("opts") is not None
    if not has_opts and end < len(sub) and sub[end] not in ("\r", "\x1b", "\x9b", " ", "\t"):
        return None

    action = m.group("action")
    section_id = m.group("id")
    ts = _epoch_to_utc(m.group("epoch"), allow_subsec_int=False) or fallback_ts

    # Advance past GitLab's `\r\x1b[0K` separator (or spaces if pre-stripped)
    tail_pos = end
    n_sub = len(sub)
    while tail_pos < n_sub and sub[tail_pos] == "\r":
        tail_pos += 1
    tail_pos = _skip_leading_ansi(sub, tail_pos)

    if action == "start":
        title = _strip_ansi(sub[tail_pos:]).strip()
        name = title if title else section_id
        return PlatformMarker(
            kind="group_start",
            platform="gitlab",
            name=name,
            timestamp=ts,
            remainder="",
        )

    # `section_end`: preserve any meaningful trailing payload on the same line
    raw_rem = sub[tail_pos:].rstrip("\r")
    if not raw_rem or not _strip_ansi(raw_rem).strip():
        remainder = ""
    else:
        remainder = raw_rem.lstrip(" \t")

    return PlatformMarker(
        kind="group_end",
        platform="gitlab",
        name=section_id,
        timestamp=ts,
        remainder=remainder,
    )


def _parse_azure_marker(
    work: str,
    ts: datetime | None,
) -> PlatformMarker | None:
    """Parse Azure Pipelines ``##[section]Starting:`` / ``Finishing:`` markers."""
    if not work.startswith(_AZURE_SECTION_PREFIX):
        return None

    body = _strip_ansi(work[len(_AZURE_SECTION_PREFIX) :]).strip()
    if body.startswith("Starting:"):
        name = body[len("Starting:") :].strip()
        if not name:
            return None
        return PlatformMarker(
            kind="group_start",
            platform="azure",
            name=name,
            timestamp=ts,
            remainder="",
        )
    if body.startswith("Finishing:"):
        name = body[len("Finishing:") :].strip()
        return PlatformMarker(
            kind="group_end",
            platform="azure",
            name=name,
            timestamp=ts,
            remainder="",
        )
    if body.startswith("Async Command Start:"):
        name = body[len("Async Command Start:") :].strip()
        if not name:
            return None
        return PlatformMarker(
            kind="group_start",
            platform="azure",
            name=name,
            timestamp=ts,
            remainder="",
        )
    if body.startswith("Async Command End:"):
        name = body[len("Async Command End:") :].strip()
        return PlatformMarker(
            kind="group_end",
            platform="azure",
            name=name,
            timestamp=ts,
            remainder="",
        )
    return None


def _is_buildkite_false_positive(prefix: str, raw_title: str, title: str) -> bool:
    """Return True if a ``--- `` / ``+++ `` / ``~~~ `` line is NOT a Buildkite header."""
    # Reject punctuation-only divider lines (e.g. `--- ---`, `+++ ===`)
    if not title.strip(_DIVIDER_PUNCT):
        return True

    marker_char = prefix[0]

    # Reject symmetric framed headers like `--- Captured stdout call ---` or `--- FAILURES ---`
    last_space = title.rfind(" ")
    if last_space != -1:
        last_tok = title[last_space + 1 :]
        if len(last_tok) >= 3 and set(last_tok) == {marker_char}:
            return True

    if prefix == "--- ":
        if title.startswith(_PYTEST_CAPTURED_PREFIXES):
            return True
        if title.startswith(_GO_TEST_STATUS_PREFIXES):
            return True

    if prefix in ("--- ", "+++ "):
        # Unified diff headers: `--- a/foo.py`, `+++ b/foo.py`, `--- /dev/null`, `--- foo\t2026-...`
        if "\t" in raw_title:
            return True
        if title.startswith(_DIFF_PATH_PREFIXES):
            return True
        if title in _DIFF_LABELS:
            return True
        # Docker/BuildKit-style arrow continuations (`--- > [stage 1/2]`)
        if title.startswith("> "):
            return True

    return False


def _parse_buildkite_marker(
    work: str,
    ts: datetime | None,
) -> PlatformMarker | None:
    """Parse Buildkite ``--- `` / ``+++ `` / ``~~~ `` group headers safely."""
    if len(work) < 5:
        return None
    prefix = work[:4]
    if prefix not in _BUILDKITE_PREFIXES:
        return None

    raw_title = work[4:].rstrip("\r")
    title = _strip_ansi(raw_title).strip()
    if not title:
        return None

    if _is_buildkite_false_positive(prefix, raw_title, title):
        return None

    return PlatformMarker(
        kind="step_switch",
        platform="buildkite",
        name=title,
        timestamp=ts,
        remainder="",
    )


def parse_platform_marker(line: str) -> PlatformMarker | None:
    """Parse a GitLab CI, Buildkite, or Azure Pipelines group/step marker.

    Accepts both raw pre-ANSI-stripped lines (including Buildkite ``_bk;t=``
    timestamps, bracketed/unbracketed ISO timestamps, and GitLab ``\\r\\x1b[0K``
    sequences) and already-cleaned lines.

    Returns a ``PlatformMarker`` when ``line`` is a recognized platform marker,
    or ``None`` otherwise. Runs in strictly linear time with fast O(1) rejection
    for ordinary log lines.
    """
    if not line:
        return None

    work = line
    ts: datetime | None = None

    ch = work[0]
    # Fast-path optional platform prefix extraction (Buildkite / bracketed ISO)
    if ch in ("\x1b", "_", "b", "["):
        work, ts = clean_platform_line_prefix(work)
        if not work:
            return None
        ch = work[0]

    # Also accept unbracketed Azure/GHA ISO timestamps when called directly on raw lines
    if (
        ts is None
        and ch in ("1", "2")
        and len(work) >= 20
        and work[4] == "-"
        and work[7] == "-"
        and work[10] == "T"
    ):
        m_iso = _UNBRACKETED_ISO_TS_RE.match(work)
        if m_iso:
            ts = _parse_iso_components(m_iso.group("base"), m_iso.group("frac"), "Z")
            work = work[m_iso.end() :]
            if not work:
                return None
            ch = work[0]

    # 1. Azure Pipelines: `##[section]Starting:` / `##[section]Finishing:`
    if ch == "#":
        return _parse_azure_marker(work, ts)

    # 2. GitLab CI: `section_start:` / `section_end:` (with optional leading ANSI)
    if ch == "s":
        return _parse_gitlab_marker(work, ts)
    if ch in ("\x1b", "\x9b") and "section_" in work[:64]:
        return _parse_gitlab_marker(work, ts)

    # 3. Buildkite: `--- <title>`, `+++ <title>`, `~~~ <title>`
    if ch in ("-", "+", "~"):
        return _parse_buildkite_marker(work, ts)

    return None
