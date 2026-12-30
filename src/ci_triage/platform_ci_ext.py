"""Extended CI platform marker and timestamp parsers (Jenkins Pipeline, TeamCity).

All parsers are strictly linear-time O(N) (zero ReDoS) and use Python 3.11+
stdlib only, matching ``ci_triage.platform_ci.PlatformMarker`` conventions.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from ci_triage.platform_ci import PlatformMarker

_ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]"
)

# Bracketed ISO-8601 Jenkins Timestamper prefix: `[2026-04-12T10:15:32.123Z] `
_JENKINS_ISO_TS_RE = re.compile(
    r"^\[(?P<base>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d{1,9}))?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?\]"
    r"(?: |(?=\r|$))"
)

# Time-only Jenkins Timestamper prefix: `10:15:32 ` or `10:15:32.123 `
_JENKINS_TIME_TS_RE = re.compile(
    r"^(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2})(?:\.\d{1,6})?(?: |(?=\r|$))"
)

# Standalone ISO-8601 timestamp (used for TeamCity `timestamp='...'` attributes)
_ISO_TS_RE = re.compile(
    r"^(?P<base>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d{1,9}))?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)

_TC_ESCAPES = {"'": "'", "n": "\n", "r": "\r", "[": "[", "]": "]", "|": "|"}
_TC_UNESCAPE_RE = re.compile(r"\|(['nr\[\]|])")
_TC_HEADER_RE = re.compile(r"^##teamcity\[(?P<type>[A-Za-z][A-Za-z0-9_]*)[ \t]+")
_TC_ATTR_KEY_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)='")
_TC_KIND_MAP = {
    "blockOpened": "group_start",
    "blockClosed": "group_end",
    "testSuiteStarted": "group_start",
    "testSuiteFinished": "group_end",
}
_JENKINS_PREFIX = "[Pipeline] "


def _parse_iso_components(
    base: str, frac: str | None, tz_str: str | None
) -> datetime | None:
    """Parse ISO-8601 components into a normalized UTC ``datetime``."""
    try:
        dt = datetime.fromisoformat(base.replace(" ", "T"))
    except ValueError:
        return None
    if frac:
        dt = dt.replace(microsecond=int(frac[:6].ljust(6, "0")))
    if tz_str is None or tz_str == "Z":
        return dt.replace(tzinfo=timezone.utc)
    sign = 1 if tz_str[0] == "+" else -1
    digits = tz_str[1:].replace(":", "")
    hours, minutes = int(digits[:2]), int(digits[2:4])
    if hours > 23 or minutes > 59:
        return None
    return dt.replace(tzinfo=timezone(timedelta(hours=sign * hours, minutes=sign * minutes))).astimezone(timezone.utc)


def unescape_teamcity(value: str) -> str:
    """Decode TeamCity service-message escapes (`|'`, `|n`, `|r`, `|[`, `|]`, `||`)."""
    if "|" not in value:
        return value
    return _TC_UNESCAPE_RE.sub(lambda m: _TC_ESCAPES[m.group(1)], value)


def clean_jenkins_timestamp(line: str) -> tuple[str, datetime | None]:
    """Strip `[ISO_TS] ` (returning UTC datetime) or `HH:MM:SS ` Jenkins prefixes."""
    if not line:
        return line, None
    ch = line[0]
    if ch == "[" and len(line) >= 21 and line[5] == "-" and line[8] == "-":
        if m := _JENKINS_ISO_TS_RE.match(line):
            ts = _parse_iso_components(m.group("base"), m.group("frac"), m.group("tz"))
            if ts is not None:
                return line[m.end() :], ts
    if ch in "012" and len(line) >= 8 and line[2] == ":" and line[5] == ":":
        if m := _JENKINS_TIME_TS_RE.match(line):
            if int(m.group("h")) <= 23 and int(m.group("m")) <= 59 and int(m.group("s")) <= 59:
                return line[m.end() :], None
    return line, None


def _parse_jenkins_marker(work: str, ts: datetime | None) -> PlatformMarker | None:
    """Parse Jenkins `[Pipeline] { (<stage>)` and `[Pipeline] }` markers."""
    body = work[len(_JENKINS_PREFIX) :].strip()
    if body == "}":
        return PlatformMarker(kind="group_end", platform="jenkins", name="", timestamp=ts)
    if body.startswith("{ (") and body.endswith(")"):
        if name := body[3:-1].strip():
            return PlatformMarker(kind="group_start", platform="jenkins", name=name, timestamp=ts)
    return None


def _parse_teamcity_marker(work: str, ts: datetime | None) -> PlatformMarker | None:
    """Parse TeamCity block/testSuite service messages in strictly O(N) time."""
    m = _TC_HEADER_RE.match(work)
    if m is None:
        return None
    kind = _TC_KIND_MAP.get(m.group("type"))
    if kind is None:
        return None

    attrs: dict[str, str] = {}
    pos = m.end()
    n = len(work)
    closed = False

    while pos < n:
        while pos < n and work[pos] in " \t":
            pos += 1
        if pos >= n:
            break
        if work[pos] == "]":
            closed = True
            pos += 1
            break
        km = _TC_ATTR_KEY_RE.match(work, pos)
        if km is None:
            return None
        i = km.end()
        while i < n:
            c = work[i]
            if c == "|":
                i += 2
                continue
            if c == "'":
                break
            i += 1
        else:
            return None
        attrs[km.group(1)] = work[km.end() : i]
        pos = i + 1

    if not closed or "name" not in attrs:
        return None
    name = unescape_teamcity(attrs["name"])
    if not name:
        return None

    tc_ts: datetime | None = None
    raw_ts = attrs.get("timestamp")
    if raw_ts:
        tm = _ISO_TS_RE.match(unescape_teamcity(raw_ts))
        if tm:
            tc_ts = _parse_iso_components(tm.group("base"), tm.group("frac"), tm.group("tz"))

    remainder = work[pos:].rstrip("\r").strip()
    return PlatformMarker(
        kind=kind,
        platform="teamcity",
        name=name,
        timestamp=tc_ts or ts,
        remainder=remainder,
    )


def parse_extended_platform_marker(line: str) -> PlatformMarker | None:
    """Parse Jenkins Pipeline or TeamCity service-message group markers.

    Supports optional leading ANSI escapes and Jenkins Timestamper prefixes.
    Returns ``PlatformMarker`` or ``None`` in strictly O(N) time.
    """
    if not line:
        return None

    work = _ANSI_RE.sub("", line) if ("\x1b" in line or "\x9b" in line) else line
    stripped, ts = clean_jenkins_timestamp(work)
    if stripped is not work:
        work = stripped.lstrip(" ")
    if not work:
        return None

    if work.startswith(_JENKINS_PREFIX):
        return _parse_jenkins_marker(work, ts)
    if work.startswith("##teamcity["):
        return _parse_teamcity_marker(work, ts)
    return None
