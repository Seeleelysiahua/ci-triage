"""Deterministic GitHub CODEOWNERS failure ownership routing."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import TypeVar

from ci_triage.models import FailureItem

_T = TypeVar("_T")
_DISCOVER_CANDIDATES: tuple[str, ...] = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


@dataclass(slots=True)
class CodeOwnerRule:
    """A single parsed CODEOWNERS pattern-to-owners rule."""

    pattern: str
    owners: tuple[str, ...]
    line_no: int


@dataclass(slots=True)
class _CompiledRule:
    rule: CodeOwnerRule
    match_parts: tuple[str, ...]
    match_parents: bool
    match_basename: bool

    def matches(self, path_parts: tuple[str, ...]) -> bool:
        if not self.match_parts:
            return False
        if self.match_parents:
            return len(path_parts) >= 2 and _wildcard_match(self.match_parts, path_parts[:-1], "**", _match_segment)
        if self.match_basename:
            return _match_segment(self.match_parts[0], path_parts[-1])
        return self.match_parts == ("**",) or _wildcard_match(self.match_parts, path_parts, "**", _match_segment)


def _collapse_double_stars(parts: Sequence[str]) -> tuple[str, ...]:
    out: list[str] = []
    for seg in parts:
        if seg == "**":
            if not out or out[-1] != "**":
                out.append("**")
        else:
            out.append("".join("*" if c == "*" else "".join(g) for c, g in groupby(seg)) if "**" in seg else seg)
    return tuple(out)


def _wildcard_match(
    pat: Sequence[_T], seq: Sequence[_T], star: _T, eq: Callable[[_T, _T], bool]
) -> bool:
    """Linear-time / non-backtracking two-pointer wildcard matcher (zero ReDoS)."""
    pi = ti = star_ti = 0
    star_pi = -1
    plen, tlen = len(pat), len(seq)
    while ti < tlen:
        if pi < plen and pat[pi] == star:
            star_pi, star_ti, pi = pi, ti, pi + 1
        elif pi < plen and eq(pat[pi], seq[ti]):
            pi += 1
            ti += 1
        elif star_pi != -1:
            star_ti += 1
            pi, ti = star_pi + 1, star_ti
        else:
            return False
    while pi < plen and pat[pi] == star:
        pi += 1
    return pi == plen


def _match_segment(pat: str, text: str) -> bool:
    """Match a single path segment in linear time with zero ReDoS backtracking."""
    if pat == "*":
        return True
    if "*" not in pat and "?" not in pat:
        return pat == text
    if "?" not in pat:
        chunks = pat.split("*")
        first, last = chunks[0], chunks[-1]
        pos, end = len(first), len(text) - len(last)
        if (first and not text.startswith(first)) or (last and (end < pos or not text.endswith(last))):
            return False
        for chunk in chunks[1:-1]:
            if chunk:
                idx = text.find(chunk, pos, end)
                if idx == -1:
                    return False
                pos = idx + len(chunk)
        return True
    return _wildcard_match(pat, text, "*", lambda p, t: p == "?" or p == t)


def _normalize_path(path: str) -> tuple[str, ...]:
    return tuple(seg for seg in path.replace("\\", "/").split("/") if seg and seg != ".")


def _parse_line(raw_line: str) -> tuple[str, tuple[str, ...]] | None:
    s = raw_line.lstrip(" \t")
    if not s or s.startswith("#"):
        return None
    buf: list[str] = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n and s[i + 1] in (" ", "\t", "#"):
            buf.append(s[i + 1])
            i += 2
            continue
        if ch in (" ", "\t", "#"):
            break
        buf.append(ch)
        i += 1
    pattern = "".join(buf)
    if not pattern:
        return None
    return pattern, tuple(dict.fromkeys(s[i:].split("#", 1)[0].split()))


def _compile_rule(rule: CodeOwnerRule) -> _CompiledRule:
    raw = rule.pattern
    dir_only, body = raw.endswith("/"), raw.rstrip("/")
    anchored = body.startswith("/") or ("/" in body)
    parts = _collapse_double_stars([p for p in body.lstrip("/").split("/") if p and p != "."])
    if not parts:
        return _CompiledRule(rule, (), False, False)
    if dir_only:
        return _CompiledRule(rule, _collapse_double_stars((*parts, "**") if anchored else ("**", *parts, "**")), True, False)
    if not anchored and len(parts) == 1:
        return _CompiledRule(rule, parts, False, parts[0] != "**")
    return _CompiledRule(rule, parts, parts != ("**",) and parts[-1] == "**", False)


class CodeOwners:
    """Compiled GitHub CODEOWNERS rule table with last-match-wins lookup."""

    def __init__(self, rules: Sequence[CodeOwnerRule] = ()) -> None:
        self.rules: tuple[CodeOwnerRule, ...] = tuple(rules)
        self._compiled: tuple[_CompiledRule, ...] = tuple(_compile_rule(r) for r in self.rules)

    @classmethod
    def from_text(cls, text: str) -> CodeOwners:
        return cls([
            CodeOwnerRule(pattern=pat, owners=owners, line_no=line_no)
            for line_no, raw in enumerate(text.removeprefix("\ufeff").splitlines(), start=1)
            if (parsed := _parse_line(raw)) is not None
            for pat, owners in (parsed,)
        ])

    @classmethod
    def from_file(cls, path: Path | str) -> CodeOwners:
        return cls.from_text(Path(path).read_text(encoding="utf-8", errors="replace"))

    @classmethod
    def discover(cls, root: Path | None = None) -> CodeOwners | None:
        base = Path.cwd() if root is None else Path(root)
        for rel in _DISCOVER_CANDIDATES:
            if (candidate := base / rel).is_file():
                return cls.from_file(candidate)
        return None

    def owners_for_path(self, path: str) -> list[str]:
        parts = _normalize_path(path)
        if not parts:
            return []
        for compiled in reversed(self._compiled):
            if compiled.matches(parts):
                return list(compiled.rule.owners)
        return []


def assign_failure_owners(
    items: Sequence[FailureItem], codeowners: CodeOwners
) -> dict[str, list[FailureItem]]:
    """Group failures by CODEOWNERS handle (or 'unowned' if unmatched/no location)."""
    grouped: dict[str, list[FailureItem]] = {}
    for item in items:
        file_path = item.location.file if item.location and item.location.file else ""
        owners = codeowners.owners_for_path(file_path) if file_path else []
        for owner in owners or ("unowned",):
            grouped.setdefault(owner, []).append(item)
    return {k: grouped[k] for k in sorted(grouped, key=lambda k: (k == "unowned", -len(grouped[k]), k))}


def _summarize_targets(owner_items: Sequence[FailureItem]) -> list[str]:
    uniq = list(dict.fromkeys(it.target for it in owner_items))
    return uniq[:5] + ([f"(+{len(uniq) - 5} more)"] if len(uniq) > 5 else [])


def format_owners_summary(
    items: Sequence[FailureItem], codeowners: CodeOwners, *, fmt: str = "text"
) -> str:
    """Render an ownership summary table in 'text' or 'markdown' format."""
    if fmt not in ("text", "markdown"):
        raise ValueError(f"Unsupported format: {fmt!r} (expected 'text' or 'markdown')")
    grouped = assign_failure_owners(items, codeowners)
    if not grouped:
        return "No failures to assign."
    if fmt == "markdown":
        esc = str.maketrans({"|": r"\|", "\n": " "})
        rows = [
            f"| `{o.translate(esc).strip()}` | {len(its)} | {', '.join(f'`{t.translate(esc).strip()}`' for t in _summarize_targets(its))} |"
            for o, its in grouped.items()
        ]
        return "\n".join(["### Code Ownership Summary", "", "| Owner | Failures | Targets |", "| :--- | ---: | :--- |", *rows])
    rows = [(o, str(len(its)), ", ".join(_summarize_targets(its))) for o, its in grouped.items()]
    ow, cw = max(len("Owner"), *(len(r[0]) for r in rows)), max(len("Failures"), *(len(r[1]) for r in rows))
    return "\n".join([
        "Code Ownership Summary",
        f"{'Owner':<{ow}}  {'Failures':>{cw}}  Targets",
        f"{'-' * ow}  {'-' * cw}  {'-' * 7}",
        *(f"{o:<{ow}}  {c:>{cw}}  {t}" for o, c, t in rows),
    ])
