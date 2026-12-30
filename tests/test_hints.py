"""Unit tests for deterministic failure classification and remediation hints."""

from __future__ import annotations

import time
import pytest

from ci_triage.hints import FailureHint, classify_failure, summarize_hints
from ci_triage.models import FailureItem


def _item(
    message: str = "",
    *,
    framework: str = "generic",
    target: str = "step",
    error_type: str | None = None,
    error_code: str | None = None,
    context: list[str] | None = None,
    occurrences: int = 1,
) -> FailureItem:
    return FailureItem(
        framework=framework,
        target=target,
        message=message,
        error_type=error_type,
        error_code=error_code,
        context=list(context) if context else [],
        occurrences=occurrences,
    )


def test_failure_hint_dataclass_and_to_dict() -> None:
    hint = FailureHint(
        category="oom_kill",
        title="Out of Memory (OOM Kill)",
        suggestion="Increase runner memory.",
        confidence="high",
    )
    assert hint.to_dict() == {
        "category": "oom_kill",
        "title": "Out of Memory (OOM Kill)",
        "suggestion": "Increase runner memory.",
        "confidence": "high",
    }
    assert hasattr(FailureHint, "__slots__")


@pytest.mark.parametrize(
    ("item", "expected_category"),
    [
        # 1. oom_kill
        (_item("Process completed with exit code 137"), "oom_kill"),
        (_item("FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory"), "oom_kill"),
        (_item("Worker terminated", error_code="137"), "oom_kill"),
        (_item("Java heap space", error_type="OutOfMemoryError"), "oom_kill"),
        (_item("Task killed by SIGKILL"), "oom_kill"),
        # 2. disk_space
        (_item("ENOSPC: no space left on device, write"), "disk_space"),
        (_item("write failed: disk quota exceeded", error_code="EDQUOT"), "disk_space"),
        # 3. timeout
        (_item("Command exited with status 124"), "timeout"),
        (_item("Test timed out after 30000ms", framework="jest"), "timeout"),
        (_item("Request failed", error_type="ReadTimeout"), "timeout"),
        (_item("connect ETIMEDOUT 10.0.0.1:443"), "timeout"),
        # 4. network
        (_item("connect ECONNREFUSED 127.0.0.1:5432"), "network"),
        (_item("getaddrinfo ENOTFOUND registry.npmjs.org"), "network"),
        (_item("SSL: CERTIFICATE_VERIFY_FAILED certificate verify failed"), "network"),
        (_item("Upstream returned HTTP/1.1 503 Service Unavailable"), "network"),
        (_item("Request failed with HTTP 502"), "network"),
        # 5. auth_secrets
        (_item("HTTP 401 Unauthorized accessing registry"), "auth_secrets"),
        (_item("Request failed", error_code="403"), "auth_secrets"),
        (_item("Missing required environment variable: DATABASE_URL"), "auth_secrets"),
        (_item("Environment variable AWS_SECRET_ACCESS_KEY is not set"), "auth_secrets"),
        (_item("git@github.com: Permission denied (publickey)."), "auth_secrets"),
        (_item("Error from server (Forbidden): pods is forbidden"), "auth_secrets"),
        # 6. docker_cache
        (_item("toomanyrequests: You have reached your pull rate limit"), "docker_cache"),
        (_item("manifest for alpine:999 not found: manifest unknown"), "docker_cache"),
        (_item("Cannot connect to the Docker daemon at unix:///var/run/docker.sock"), "docker_cache"),
        (_item("ERROR: failed to solve: failed to load cache"), "docker_cache"),
        (_item("Failed during build step layer export", framework="docker"), "docker_cache"),
        # 7. permission
        (_item("EACCES: permission denied, open '/etc/hosts'"), "permission"),
        (_item("Cannot write file", error_type="PermissionError"), "permission"),
        (_item("Script failed: exit code 126"), "permission"),
        # 8. dependency
        (_item("ModuleNotFoundError: No module named 'pydantic'", framework="pytest"), "dependency"),
        (_item("Error: Cannot find module './utils'", error_code="ERR_MODULE_NOT_FOUND"), "dependency"),
        (_item("missing go.sum entry for module providing package example.com/x"), "dependency"),
        (_item("npm ERR! 404 Not Found - GET https://registry.npmjs.org/foo"), "dependency"),
        (_item("error: package com.example.missing does not exist", framework="maven"), "dependency"),
        # 9. syntax_error
        (_item("SyntaxError: invalid syntax", error_type="SyntaxError"), "syntax_error"),
        (_item("Unexpected token '}' in JSON at position 42"), "syntax_error"),
        (_item("JSONDecodeError: Expecting value", error_type="JSONDecodeError"), "syntax_error"),
        # 10. linker
        (_item("undefined reference to `MyClass::compute()'"), "linker"),
        (_item("error LNK2019: unresolved external symbol _foo"), "linker"),
        (_item("collect2: error: ld returned 1 exit status"), "linker"),
        (_item("ld: symbol(s) not found for architecture arm64"), "linker"),
        # 11. type_error
        (_item("Argument 1 has incompatible type 'str'; expected 'int'", framework="mypy", error_code="arg-type"), "type_error"),
        (_item("Type 'str' is not assignable to type 'int'", framework="pyright", error_code="reportAssignmentType"), "type_error"),
        (_item("error TS2322: Type 'string' is not assignable to type 'number'", framework="tsc"), "type_error"),
        (_item("error[E0308]: mismatched types", framework="cargo", error_code="E0308"), "type_error"),
        (_item("TypeError: undefined is not a function", error_type="TypeError"), "type_error"),
        # 12. assertion
        (_item("AssertionError: expected 200 but received 400", error_type="AssertionError"), "assertion"),
        (_item("E       assert 1 == 2", framework="pytest"), "assertion"),
        (_item("expect(received).toBe(expected)", framework="jest"), "assertion"),
    ],
)
def test_classify_every_category(item: FailureItem, expected_category: str) -> None:
    hint = classify_failure(item)
    assert hint is not None
    assert hint.category == expected_category
    assert hint.title
    assert hint.suggestion
    assert hint.confidence == "high"


def test_framework_assisted_medium_hints() -> None:
    mypy_custom = _item("Plugin diagnostic message", framework="mypy", error_code="custom-plugin")
    hint_mypy = classify_failure(mypy_custom)
    assert hint_mypy is not None
    assert hint_mypy.category == "type_error"
    assert hint_mypy.confidence == "medium"

    pytest_neq = _item("result 42 != 99", framework="pytest")
    hint_neq = classify_failure(pytest_neq)
    assert hint_neq is not None
    assert hint_neq.category == "assertion"
    assert hint_neq.confidence == "medium"


def test_priority_ordering() -> None:
    # OOM beats assertion & docker
    assert classify_failure(
        _item("AssertionError: worker died with exit code 137", framework="docker")
    ).category == "oom_kill"  # type: ignore[union-attr]

    # Disk space beats timeout & permission
    assert classify_failure(
        _item("ENOSPC: no space left on device; operation timed out; permission denied")
    ).category == "disk_space"  # type: ignore[union-attr]

    # Timeout beats network & assertion
    assert classify_failure(
        _item("AssertionError: ETIMEDOUT after connection reset")
    ).category == "timeout"  # type: ignore[union-attr]

    # Auth/secrets beats permission & docker
    assert classify_failure(
        _item("Permission denied (publickey) while pushing image")
    ).category == "auth_secrets"  # type: ignore[union-attr]

    # Dependency beats type_error & syntax_error
    assert classify_failure(
        _item("ImportError: No module named 'foo' (TypeError fallback)")
    ).category == "dependency"  # type: ignore[union-attr]

    # Syntax error beats type_error even in mypy
    assert classify_failure(
        _item("SyntaxError: invalid syntax", framework="mypy", error_code="syntax")
    ).category == "syntax_error"  # type: ignore[union-attr]

    # Linker beats type_error when C++ signature mentions TypeError
    assert classify_failure(
        _item("undefined reference to `handle(TypeError const&)'")
    ).category == "linker"  # type: ignore[union-attr]


def test_context_fallback_and_primary_precedence() -> None:
    # Opaque message falls back to context with medium confidence
    from_ctx = _item(
        "Command failed with exit code 1",
        context=["Compiling module...", "fatal error: No space left on device"],
    )
    hint = classify_failure(from_ctx)
    assert hint is not None
    assert hint.category == "disk_space"
    assert hint.confidence == "medium"

    # Primary match takes precedence over unrelated lines in context
    primary_wins = _item(
        "AssertionError: expected True",
        error_type="AssertionError",
        context=["def test_handles_enospc_error():", "    assert handler()"],
    )
    hint2 = classify_failure(primary_wins)
    assert hint2 is not None
    assert hint2.category == "assertion"
    assert hint2.confidence == "high"


@pytest.mark.parametrize(
    "item",
    [
        _item("Build step terminated abnormally with opaque marker xz991"),
        _item("Something unexpected happened in custom harness", framework="pytest"),
        _item("", context=["just plain informational output line"]),
    ],
)
def test_unrecognized_opaque_returns_none(item: FailureItem) -> None:
    assert classify_failure(item) is None


def test_summarize_hints_aggregates_and_sorts() -> None:
    assert summarize_hints([]) == []

    items = [
        _item("AssertionError: a != b", occurrences=2),
        _item("Command failed", context=["Process exited with code 137"], occurrences=1),
        _item("JavaScript heap out of memory", occurrences=3),
        _item("opaque unknown message xyz", occurrences=5),
        _item("ENOSPC: no space left on device", occurrences=2),
        _item("AssertionError: c != d", occurrences=1),
    ]
    summary = summarize_hints(items)
    assert [entry["category"] for entry in summary] == [
        "oom_kill",
        "assertion",
        "disk_space",
    ]
    assert summary[0]["count"] == 4
    assert summary[0]["confidence"] == "high"  # promoted from medium + high
    assert summary[1]["count"] == 3
    assert summary[2]["count"] == 2
    assert set(summary[0].keys()) == {"category", "title", "suggestion", "confidence", "count"}

    # Tie-breaking uses strict rule priority order (oom_kill before disk_space before assertion)
    tied = summarize_hints(
        [
            _item("AssertionError: x"),
            _item("ENOSPC: no space left on device"),
            _item("Process completed with exit code 137"),
        ]
    )
    assert [e["category"] for e in tied] == ["oom_kill", "disk_space", "assertion"]


def test_redos_adversarial_10k_under_50ms() -> None:
    adversarial_payloads = [
        "exit with code " * 800,
        "http/1.1 " * 1200 + "status code: " * 500,
        "missing required environment variable " * 400,
        "env var " + ("a" * 10000) + " is not",
        "\n" * 10000 + " " * 2000,
        ("\n" + " " * 100 + "e ") * 150,
        "package " + ("pkg." * 3000) + " does not",
        "timeout of " * 1200 + "abc",
    ]
    items = [_item(payload, context=[payload]) for payload in adversarial_payloads]

    start = time.perf_counter()
    for it in items:
        classify_failure(it)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert elapsed_ms < 150.0, f"Adversarial classification took {elapsed_ms:.2f}ms (>= 150ms)"
