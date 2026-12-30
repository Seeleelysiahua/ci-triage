"""Deterministic, zero-LLM failure classification and actionable remediation hints.

Uses fast C-level substring lookups and strictly O(N) linear regular expressions
(zero ReDoS risk). Python 3.11+ stdlib only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from ci_triage.models import FailureItem

_TYPECHECK_FRAMEWORKS: frozenset[str] = frozenset({"mypy", "pyright", "basedpyright"})
_DOCKER_FRAMEWORKS: frozenset[str] = frozenset({"docker", "dockerfile", "buildx"})
_DOCKER_FW_TERMS: tuple[str, ...] = (
    "dockerfile", "image", "layer", "registry", "cache", "build step",
)
_TEST_FRAMEWORKS: frozenset[str] = frozenset({
    "pytest", "jest", "vitest", "mocha", "junit", "go", "gotest",
    "rspec", "phpunit", "exunit", "elixir", "dart", "flutter", "dotnet", "cargo",
})


@dataclass(slots=True)
class FailureHint:
    """Deterministic classification and remediation hint for a failure item."""

    category: str
    title: str
    suggestion: str
    confidence: str = "high"  # "high" | "medium"

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "title": self.title,
            "suggestion": self.suggestion,
            "confidence": self.confidence,
        }


@dataclass(frozen=True, slots=True)
class _HintRule:
    category: str
    title: str
    suggestion: str
    codes: frozenset[str] = frozenset()
    types: frozenset[str] = frozenset()
    substrings: tuple[str, ...] = ()
    pattern: re.Pattern[str] | None = None


# Strict priority order:
# Infra/resource (OOM -> disk -> timeout -> network -> auth/secrets -> docker -> permission)
# -> dependency -> syntax -> linker -> type -> assertion
_RULES: tuple[_HintRule, ...] = (
    _HintRule(
        category="oom_kill",
        title="Out of Memory (OOM Kill)",
        suggestion=(
            "Increase runner memory or runtime heap limits "
            "(e.g., NODE_OPTIONS=--max-old-space-size, JVM -Xmx) and reduce parallel workers."
        ),
        codes=frozenset({"137", "enomem", "oom", "oomkilled"}),
        types=frozenset({"outofmemoryerror", "memoryerror", "oomkilled", "outofmemoryexception"}),
        substrings=(
            "out of memory", "outofmemoryerror", "outofmemoryexception", "memoryerror",
            "javascript heap out of memory", "allocation failed - javascript heap",
            "cannot allocate memory", "memory limit exceeded", "oomkilled",
            "oom-killer", "std::bad_alloc", "bad_alloc",
        ),
        pattern=re.compile(
            r"\b(?:exit(?:ed)?(?:[ \t]+with)?[ \t_]+(?:code|status)(?:[ \t]*[:=][ \t]*|[ \t]+)137"
            r"|sigkill|enomem|oom[-_ ]?kill(?:er|ed)?)\b"
        ),
    ),
    _HintRule(
        category="disk_space",
        title="Disk Space Exhausted",
        suggestion=(
            "Free runner disk space before the step (prune Docker/build caches or unused "
            "toolchains) or switch to a larger runner."
        ),
        codes=frozenset({"enospc", "edquot"}),
        substrings=(
            "no space left on device", "disk quota exceeded", "out of disk space",
            "not enough space on the disk", "insufficient disk space",
        ),
        pattern=re.compile(r"\b(?:enospc|edquot)\b"),
    ),
    _HintRule(
        category="timeout",
        title="Execution Timeout",
        suggestion=(
            "Increase the step or test timeout, investigate deadlocks or hung subprocesses, "
            "or shard slow suites across parallel jobs."
        ),
        codes=frozenset({"124", "etimedout", "deadline_exceeded"}),
        types=frozenset({
            "timeouterror", "timeoutexpired", "readtimeout", "connecttimeout",
            "asynctimeouterror", "deadlineexceeded", "operationtimedout",
        }),
        substrings=(
            "timeouterror", "timeoutexpired", "readtimeout", "connecttimeout",
            "timed out", "timeout exceeded", "timeout expired", "deadline exceeded",
            "exceeded timeout", "execution timeout", "maximum execution time",
        ),
        pattern=re.compile(
            r"\b(?:exit(?:ed)?(?:[ \t]+with)?[ \t_]+(?:code|status)(?:[ \t]*[:=][ \t]*|[ \t]+)124"
            r"|etimedout|timeout[ \t]+(?:of|after)[ \t]+\d+)\b"
        ),
    ),
    _HintRule(
        category="network",
        title="Network / Connectivity Failure",
        suggestion=(
            "Verify external service availability, DNS/TLS proxy settings, and add retries "
            "or mocks for flaky network calls in CI."
        ),
        codes=frozenset({
            "econnrefused", "econnreset", "enotfound", "eai_again",
            "ehostunreach", "enetunreach", "502", "503", "504",
        }),
        types=frozenset({
            "connectionerror", "connectionrefusederror", "connectionreseterror",
            "gaierror", "sslerror", "urlerror",
        }),
        substrings=(
            "connection refused", "connection reset", "could not resolve host",
            "temporary failure in name resolution", "name or service not known",
            "getaddrinfo", "network is unreachable", "no route to host",
            "certificate verify failed", "certificate_verify_failed",
            "unable to verify the first certificate", "tls handshake", "ssl handshake",
            "bad gateway", "service unavailable", "gateway timeout", "socket hang up",
        ),
        pattern=re.compile(
            r"\b(?:econnrefused|econnreset|enotfound|eai_again|ehostunreach|enetunreach"
            r"|(?:http(?:/\d(?:\.\d)?)?[ \t]+|status(?:[ \t]+code)?(?:[ \t]*[:=][ \t]*|[ \t]+)"
            r"|error[ \t]+)50[234])\b"
        ),
    ),
    _HintRule(
        category="auth_secrets",
        title="Authentication / Missing Secret",
        suggestion=(
            "Check CI secrets, API tokens, and repository/registry permissions; rotate "
            "expired credentials and verify required environment variables."
        ),
        codes=frozenset({"401", "403", "unauthorized", "forbidden", "e401", "e403"}),
        types=frozenset({
            "unauthorized", "forbidden", "authenticationerror", "autherror", "credentialserror",
        }),
        substrings=(
            "401 unauthorized", "403 forbidden", "authentication failed",
            "invalid credentials", "bad credentials", "invalid token", "token expired",
            "expired token", "invalid api key", "missing api key",
            "permission denied (publickey)", "could not read username",
            "resource not accessible by integration", "denied: requested access",
            "requested access to the resource is denied", "error from server (forbidden)",
            "error from server (unauthorized)", "missing secret", "secret not found",
            "not authorized", "unauthorized access", "credentials not found",
        ),
        pattern=re.compile(
            r"\b(?:(?:http(?:/\d(?:\.\d)?)?[ \t]+|status(?:[ \t]+code)?(?:[ \t]*[:=][ \t]*|[ \t]+)"
            r"|error[ \t]+)40[13]"
            r"|(?:missing|unset)[ \t]+(?:required[ \t]+)?"
            r"(?:env(?:ironment)?[ \t]+var(?:iable)?|secret|api[-_ ]?key|token|credentials?)"
            r"|(?:env(?:ironment)?[ \t]+var(?:iable)?|secret|api[-_ ]?key)"
            r"[ \t]+[a-z0-9_.-]{1,64}[ \t]+(?:is[ \t]+)?(?:not[ \t]+set|missing|required|empty))\b"
        ),
    ),
    _HintRule(
        category="docker_cache",
        title="Docker / Registry / Cache Error",
        suggestion=(
            "Authenticate to your container registry to avoid pull rate limits, verify "
            "image tags/platforms, or clear and rebuild the Docker build cache."
        ),
        codes=frozenset({"toomanyrequests"}),
        substrings=(
            "cannot connect to the docker daemon", "docker daemon is not running",
            "is the docker daemon running", "toomanyrequests", "pull rate limit",
            "manifest unknown", "no matching manifest", "failed to pull",
            "error pulling image", "failed to solve", "error from daemon", "buildkit",
            "cache mount", "docker buildx", "layer already exists", "pull access denied",
            "failed to load cache", "failed to export cache",
        ),
    ),
    _HintRule(
        category="permission",
        title="File / OS Permission Denied",
        suggestion=(
            "Fix file/directory ownership and execute bits (e.g., chmod +x), or adjust "
            "container user/UID permissions for mounted paths."
        ),
        codes=frozenset({"126", "eacces", "eperm", "erofs"}),
        types=frozenset({"permissionerror"}),
        substrings=(
            "permissionerror", "permission denied", "operation not permitted",
            "access is denied", "read-only file system", "cannot execute binary file",
            "not executable",
        ),
        pattern=re.compile(
            r"\b(?:eacces|eperm|erofs|exit(?:ed)?(?:[ \t]+with)?[ \t_]+(?:code|status)(?:[ \t]*[:=][ \t]*|[ \t]+)126)\b"
        ),
    ),
    _HintRule(
        category="dependency",
        title="Missing Dependency / Package",
        suggestion=(
            "Add or pin the missing package in your manifest/lockfile, refresh the "
            "dependency cache, and verify package registry access in CI."
        ),
        codes=frozenset({
            "err_module_not_found", "eresolve", "e404", "e0432", "e0433", "import-not-found",
        }),
        types=frozenset({
            "modulenotfounderror", "importerror", "classnotfoundexception",
            "noclassdeffounderror", "loaderror",
        }),
        substrings=(
            "modulenotfounderror", "importerror", "no module named", "cannot find module",
            "err_module_not_found", "cannot find package", "no required module provides package",
            "missing go.sum entry", "could not find a version that satisfies",
            "no matching distribution found", "npm err! 404", "package not found",
            "unresolved import", "failed to resolve import", "no matching package named",
            "failed to select a version", "classnotfoundexception", "noclassdeffounderror",
            "cannot load such file", "could not resolve dependencies",
            "unable to resolve dependency", "missing dependency",
        ),
        pattern=re.compile(
            r"\b(?:eresolve|package[ \t]+[a-z0-9_.-]{1,80}[ \t]+does[ \t]+not[ \t]+exist)\b"
        ),
    ),
    _HintRule(
        category="syntax_error",
        title="Syntax / Parse Error",
        suggestion=(
            "Fix the syntax or formatting error at the reported file and line, and run "
            "your local parser or linter before pushing."
        ),
        codes=frozenset({"e999", "ts1005", "ts1109", "ts1128"}),
        types=frozenset({
            "syntaxerror", "indentationerror", "taberror", "parseerror",
            "jsondecodeerror", "yamlerror", "scannererror", "parsererror",
        }),
        substrings=(
            "syntaxerror", "indentationerror", "taberror", "parseerror", "jsondecodeerror",
            "invalid syntax", "syntax error", "parse error", "unexpected token",
            "unexpected eof", "unexpected end of", "unterminated string", "expected ';'",
            "expected token", "malformed json", "invalid yaml", "unclosed string",
        ),
    ),
    _HintRule(
        category="linker",
        title="Linker / Unresolved Symbol Error",
        suggestion=(
            "Ensure all required object files and native libraries (-l/-L) are linked "
            "with matching ABI and target architecture flags."
        ),
        codes=frozenset({"lnk2019", "lnk2001", "lnk1120", "lnk2005"}),
        types=frozenset({"linkererror", "linkerror"}),
        substrings=(
            "undefined reference to", "unresolved external symbol", "ld returned 1 exit status",
            "collect2: error: ld", "cannot find -l", "symbol(s) not found for architecture",
            "undefined symbols for architecture", "duplicate symbol", "multiple definition of",
            "ld: error:", "relocation r_x86_64",
        ),
        pattern=re.compile(r"\blnk(?:2019|2001|2005|1120)\b"),
    ),
    _HintRule(
        category="type_error",
        title="Type / Static Check Error",
        suggestion=(
            "Align the value or function signature with the expected type annotations "
            "and run your static type checker locally."
        ),
        codes=frozenset({
            "arg-type", "assignment", "return-value", "attr-defined", "union-attr",
            "index", "operator", "call-arg", "var-annotated", "type-arg", "override",
            "reportassignmenttype", "reportargumenttype", "reportreturntype",
            "reportattributeaccessissue", "reportgeneraltypeissues",
            "reportoptionalmemberaccess", "reportcallissue",
            "e0308", "e0277", "e0599", "cs0029", "cs1503",
        }),
        types=frozenset({"typeerror", "typemismatcherror"}),
        substrings=(
            "typeerror", "incompatible type", "incompatible types", "not assignable to type",
            "mismatched types", "type mismatch", "cannot convert", "is not a function",
            "cannot read properties of undefined", "cannot read property",
            "nullpointerexception", "has incompatible type",
        ),
        pattern=re.compile(r"\b(?:ts2[34567]\d\d|e0(?:308|277|599)|cs0029|cs1503)\b"),
    ),
    _HintRule(
        category="assertion",
        title="Test Assertion Failure",
        suggestion=(
            "Compare expected vs. actual values in the failing test, reproduce locally "
            "with the same inputs, and fix the regression or stale expectation."
        ),
        types=frozenset({
            "assertionerror", "assertionfailederror", "comparisonfailure",
            "expectationnotmeterror", "testfailure",
        }),
        substrings=(
            "assertionerror", "assertionfailederror", "comparisonfailure",
            "expectationnotmeterror", "assertion failed", "assertion failure",
            "expect(", "to equal", ".tobe(", ".toequal(", "expected:", "actual:",
            "received:", "got != want", "assert_eq!", "assert_ne!",
        ),
        pattern=re.compile(r"(?:^|\n)[ \t]*(?:e[ \t]+)?assert[ \t]+\S"),
    ),
)

_RULE_PRIORITY: dict[str, int] = {r.category: idx for idx, r in enumerate(_RULES)}
_RULES_BY_CATEGORY: dict[str, _HintRule] = {r.category: r for r in _RULES}


def _rule_matches_text(rule: _HintRule, text: str) -> bool:
    if any(needle in text for needle in rule.substrings):
        return True
    return rule.pattern is not None and rule.pattern.search(text) is not None


def _make_hint(rule: _HintRule, confidence: str) -> FailureHint:
    return FailureHint(
        category=rule.category,
        title=rule.title,
        suggestion=rule.suggestion,
        confidence=confidence,
    )


def classify_failure(item: FailureItem) -> FailureHint | None:
    """Deterministically classify a FailureItem into a FailureHint, or None."""
    code = (item.error_code or "").strip().lower()
    etype = (item.error_type or "").strip().lower()
    msg = (item.message or "").lower()
    fw = (item.framework or "").strip().lower()
    primary = f"{code}\n{etype}\n{msg}"

    # Pass 1: structured fields (error_code, error_type, message) in priority order
    for rule in _RULES:
        if (code and code in rule.codes) or (etype and etype in rule.types):
            return _make_hint(rule, "high")
        if _rule_matches_text(rule, primary):
            return _make_hint(rule, "high")

    # Framework-assisted primary hints (high-signal disambiguation without false positives)
    if fw in _DOCKER_FRAMEWORKS and any(term in msg for term in _DOCKER_FW_TERMS):
        return _make_hint(_RULES_BY_CATEGORY["docker_cache"], "high")
    if fw in _TYPECHECK_FRAMEWORKS and code:
        return _make_hint(_RULES_BY_CATEGORY["type_error"], "medium")
    if fw in _TEST_FRAMEWORKS and " != " in msg:
        return _make_hint(_RULES_BY_CATEGORY["assertion"], "medium")

    # Pass 2: fallback to context lines in priority order (medium confidence)
    if item.context:
        ctx = "\n".join(item.context).lower()
        for rule in _RULES:
            if _rule_matches_text(rule, ctx):
                return _make_hint(rule, "medium")

    return None


def summarize_hints(items: Sequence[FailureItem]) -> list[dict[str, Any]]:
    """Aggregate unique hints with occurrence counts, sorted by count desc then priority."""
    buckets: dict[str, dict[str, Any]] = {}
    for item in items:
        hint = classify_failure(item)
        if hint is None:
            continue
        inc = max(1, item.occurrences)
        existing = buckets.get(hint.category)
        if existing is None:
            buckets[hint.category] = {**hint.to_dict(), "count": inc}
        else:
            existing["count"] += inc
            if hint.confidence == "high":
                existing["confidence"] = "high"

    return sorted(
        buckets.values(),
        key=lambda d: (-d["count"], _RULE_PRIORITY.get(d["category"], 999)),
    )
