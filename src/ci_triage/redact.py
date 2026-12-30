"""Deterministic, linear-time (zero-ReDoS) secret and credential redactor."""

from __future__ import annotations

import re

from ci_triage.models import AnalysisReport

REDACTED_PLACEHOLDER = "[REDACTED]"

# PEM private key markers (paired in a single O(N) pass — zero ReDoS).
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----")
_PEM_END_RE = re.compile(r"-----END [A-Z ]{0,40}PRIVATE KEY-----")

# HTTP Authorization: Bearer / Basic headers.
_AUTH_HEADER_RE = re.compile(
    r"(\bAuthorization:[ \t]*(?:Bearer|Basic)[ \t]+)([A-Za-z0-9._~+/=-]+)",
    re.IGNORECASE,
)

# URLs with embedded credentials: scheme://user:pass@host -> scheme://user:[REDACTED]@host.
_URL_CREDS_RE = re.compile(
    r"(?<![A-Za-z0-9+.-])([a-zA-Z][a-zA-Z0-9+.-]{1,15}://[^:/?#\s@'\"]+:)"
    r"([^/?#\s@'\"]+)"
    r"(@(?=[A-Za-z0-9\[._-]))"
)

# Known structured token prefixes (strictly linear O(N)).
_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"),
    re.compile(r"(?<![A-Za-z0-9_])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9_])"),
    re.compile(r"(?<![A-Za-z0-9_])xox[baprs]-[0-9A-Za-z-]+"),
    re.compile(r"(?<![A-Za-z0-9_])pypi-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9_])npm_[A-Za-z0-9]{20,}"),
    re.compile(r"(?<![A-Za-z0-9_])(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
)

# KEY=VALUE env assignments (linear capture; key filtering done in Python).
_ENV_ASSIGN_RE = re.compile(
    r"""(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]{2,63})=(?!=)"""
    r"""("[^\s"]{12,}"|'[^\s']{12,}'|[^\s'",;)}\]]{12,})"""
)
_SENSITIVE_KEY_RE = re.compile(r"(?:SECRET|TOKEN|PASSWORD|API_KEY|PRIVATE_KEY)", re.IGNORECASE)
_NON_SECRET_SUFFIXES = ("_PATH", "_FILE", "_DIR", "_URL", "_URI", "_ENDPOINT", "_HOST", "_PORT")
_MASK_CHARS = frozenset("*xX•#")


def _is_placeholder(value: str) -> bool:
    """Return True if value is already redacted or an obvious non-secret placeholder."""
    upper = value.upper()
    if "REDACTED" in upper or "PLACEHOLDER" in upper or "CHANGEME" in upper or "CHANGE_ME" in upper:
        return True
    if upper.startswith(("YOUR_", "REPLACE_ME")) or value.startswith("$"):
        return True
    if value.startswith("<") and value.endswith(">"):
        return True
    return set(value) <= _MASK_CHARS


def _redact_pem_blocks(text: str) -> tuple[str, int]:
    """Redact PEM private key blocks in a single linear O(N) pass."""
    pos = 0
    out: list[str] = []
    count = 0
    while True:
        m_begin = _PEM_BEGIN_RE.search(text, pos)
        if m_begin is None:
            return (text, 0) if pos == 0 else ("".join((*out, text[pos:])), count)
        m_end = _PEM_END_RE.search(text, m_begin.end())
        if m_end is None:
            return (text, 0) if pos == 0 else ("".join((*out, text[pos:])), count)
        out.append(text[pos : m_begin.start()])
        out.append(REDACTED_PLACEHOLDER)
        count += 1
        pos = m_end.end()


def redact_text(text: str) -> tuple[str, int]:
    """Redact sensitive tokens and credentials from text, returning (redacted, count)."""
    if not text:
        return text, 0

    text, total = _redact_pem_blocks(text)

    text, n = _AUTH_HEADER_RE.subn(rf"\1{REDACTED_PLACEHOLDER}", text)
    total += n

    def _replace_url_creds(match: re.Match[str]) -> str:
        nonlocal total
        if match.group(2) == REDACTED_PLACEHOLDER:
            return match.group(0)
        total += 1
        return f"{match.group(1)}{REDACTED_PLACEHOLDER}{match.group(3)}"

    text = _URL_CREDS_RE.sub(_replace_url_creds, text)

    for pattern in _TOKEN_PATTERNS:
        text, n = pattern.subn(REDACTED_PLACEHOLDER, text)
        total += n

    def _replace_env_assign(match: re.Match[str]) -> str:
        nonlocal total
        key = match.group(1)
        upper_key = key.upper()
        if not _SENSITIVE_KEY_RE.search(upper_key) or upper_key.endswith(_NON_SECRET_SUFFIXES):
            return match.group(0)
        raw_val = match.group(2)
        if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ("'", '"'):
            quote, inner = raw_val[0], raw_val[1:-1]
        else:
            quote, inner = "", raw_val
        if len(inner) < 12 or _is_placeholder(inner):
            return match.group(0)
        total += 1
        return f"{key}={quote}{REDACTED_PLACEHOLDER}{quote}"

    text = _ENV_ASSIGN_RE.sub(_replace_env_assign, text)
    return text, total


def redact_report(report: AnalysisReport) -> int:
    """Redact secrets in-place on all FailureItems in report.failures; return total count."""
    total = 0
    for item in report.failures:
        item.message, n = redact_text(item.message)
        total += n
        item.target, n = redact_text(item.target)
        total += n
        if item.command is not None:
            item.command, n = redact_text(item.command)
            total += n
        if item.context:
            redacted_ctx, n = redact_text("\n".join(item.context))
            if n:
                item.context = redacted_ctx.split("\n")
                total += n
        if item.related_targets:
            redacted_targets: list[str] = []
            for rt in item.related_targets:
                redacted_rt, n = redact_text(rt)
                total += n
                redacted_targets.append(redacted_rt)
            item.related_targets = redacted_targets
    return total
