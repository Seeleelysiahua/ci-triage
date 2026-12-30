"""Tests for deterministic GitHub CODEOWNERS routing."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from ci_triage.codeowners import (
    CodeOwnerRule,
    CodeOwners,
    assign_failure_owners,
    format_owners_summary,
)
from ci_triage.models import FailureItem, Location


def _fail(target: str, file_path: str | None = None) -> FailureItem:
    loc = Location(file=file_path, line=10) if file_path is not None else None
    return FailureItem(framework="pytest", target=target, message="boom", location=loc)


def test_parse_comments_escapes_line_numbers_and_clear_ownership() -> None:
    text = (
        "\ufeff# Full-line comment\n"
        "   # Indented comment\n"
        "\n"
        "* @default @default # inline comment\n"
        r"path/with\ spaces/*.py @alice @org/team # trailing comment" + "\n"
        r"file\#1.txt ops@example.com" + "\n"
        "docs/generated/ # clears ownership\n"
    )
    co = CodeOwners.from_text(text)
    assert co.rules == (
        CodeOwnerRule(pattern="*", owners=("@default",), line_no=4),
        CodeOwnerRule(pattern="path/with spaces/*.py", owners=("@alice", "@org/team"), line_no=5),
        CodeOwnerRule(pattern="file#1.txt", owners=("ops@example.com",), line_no=6),
        CodeOwnerRule(pattern="docs/generated/", owners=(), line_no=7),
    )
    assert co.owners_for_path("path/with spaces/app.py") == ["@alice", "@org/team"]
    assert co.owners_for_path("sub/file#1.txt") == ["ops@example.com"]
    assert co.owners_for_path("docs/generated/api.md") == []
    assert co.owners_for_path("README.md") == ["@default"]


def test_last_match_wins_precedence() -> None:
    co = CodeOwners.from_text(
        """
        * @org/fallback
        *.py @org/python
        /src/core/ @org/core
        /src/core/special.py @lead
        /src/core/unowned.py
        """
    )
    assert co.owners_for_path("README.md") == ["@org/fallback"]
    assert co.owners_for_path("scripts/run.py") == ["@org/python"]
    assert co.owners_for_path("src/core/engine.py") == ["@org/core"]
    assert co.owners_for_path("src/core/sub/mod.py") == ["@org/core"]
    assert co.owners_for_path("src/core/special.py") == ["@lead"]
    assert co.owners_for_path("src/core/unowned.py") == []


def test_anchored_vs_unanchored_globs() -> None:
    co = CodeOwners.from_text(
        """
        *.py @py
        foo.txt @txt
        /foo/bar @anchored-pair
        /root.md @root-only
        docs/* @docs-direct
        test_?.rb @ruby-q
        """
    )
    assert co.owners_for_path("a.py") == ["@py"]
    assert co.owners_for_path("deep/nested/a.py") == ["@py"]
    assert co.owners_for_path("foo.txt") == ["@txt"]
    assert co.owners_for_path("a/b/foo.txt") == ["@txt"]
    assert co.owners_for_path("foo/bar") == ["@anchored-pair"]
    assert co.owners_for_path("sub/foo/bar") == []
    assert co.owners_for_path("foo/bar/baz") == []
    assert co.owners_for_path("root.md") == ["@root-only"]
    assert co.owners_for_path("sub/root.md") == []
    assert co.owners_for_path("docs/guide.md") == ["@docs-direct"]
    assert co.owners_for_path("docs/sub/guide.md") == []
    assert co.owners_for_path("x/docs/guide.md") == []
    assert co.owners_for_path("spec/test_1.rb") == ["@ruby-q"]
    assert co.owners_for_path("spec/test_10.rb") == []


def test_directory_trailing_slash_rules() -> None:
    co = CodeOwners.from_text(
        """
        docs/ @any-docs
        /rootdocs/ @root-docs
        build/logs/ @logs
        """
    )
    assert co.owners_for_path("docs/a.md") == ["@any-docs"]
    assert co.owners_for_path("docs/sub/b.md") == ["@any-docs"]
    assert co.owners_for_path("pkg/docs/c.md") == ["@any-docs"]
    assert co.owners_for_path("docs") == []
    assert co.owners_for_path("mydocs/a.md") == []
    assert co.owners_for_path("rootdocs/a.md") == ["@root-docs"]
    assert co.owners_for_path("rootdocs/nested/a.md") == ["@root-docs"]
    assert co.owners_for_path("pkg/rootdocs/a.md") == []
    assert co.owners_for_path("build/logs/ci.log") == ["@logs"]
    assert co.owners_for_path("build/logs/2026/ci.log") == ["@logs"]
    assert co.owners_for_path("x/build/logs/ci.log") == []


def test_double_star_recursive_globs() -> None:
    co = CodeOwners.from_text(
        """
        **/*.ts @ts
        src/**/test_*.py @src-tests
        docs/** @docs-tree
        a/**/b/**/c @multi-star
        **/logs/** @any-logs
        """
    )
    assert co.owners_for_path("index.ts") == ["@ts"]
    assert co.owners_for_path("web/src/index.ts") == ["@ts"]
    assert co.owners_for_path("src/test_one.py") == ["@src-tests"]
    assert co.owners_for_path("src/pkg/unit/test_two.py") == ["@src-tests"]
    assert co.owners_for_path("other/src/test_one.py") == []
    assert co.owners_for_path("docs/a.md") == ["@docs-tree"]
    assert co.owners_for_path("docs/sub/b.md") == ["@docs-tree"]
    assert co.owners_for_path("docs") == []
    assert co.owners_for_path("a/b/c") == ["@multi-star"]
    assert co.owners_for_path("a/x/b/y/z/c") == ["@multi-star"]
    assert co.owners_for_path("a/x/y/c") == []
    assert co.owners_for_path("logs/run.txt") == ["@any-logs"]
    assert co.owners_for_path("svc/logs/2026/run.txt") == ["@any-logs"]


def test_windows_paths_and_normalization() -> None:
    co = CodeOwners.from_text("/src/ci_triage/ @core\n*.py @py\n")
    assert co.owners_for_path(r"src\ci_triage\cli.py") == ["@py"]
    assert co.owners_for_path(r".\src\ci_triage\README.md") == ["@core"]
    assert co.owners_for_path("/src/ci_triage/README.md") == ["@core"]
    assert co.owners_for_path("././src//ci_triage/./README.md") == ["@core"]
    assert co.owners_for_path("") == []
    assert co.owners_for_path("./") == []


def test_discover_priority_order(tmp_path: Path) -> None:
    assert CodeOwners.discover(tmp_path) is None

    docs_co = tmp_path / "docs" / "CODEOWNERS"
    docs_co.parent.mkdir(parents=True)
    docs_co.write_text("* @docs-level\n", encoding="utf-8")
    discovered = CodeOwners.discover(tmp_path)
    assert discovered is not None and discovered.owners_for_path("a.py") == ["@docs-level"]

    root_co = tmp_path / "CODEOWNERS"
    root_co.write_text("* @root-level\n", encoding="utf-8")
    discovered = CodeOwners.discover(tmp_path)
    assert discovered is not None and discovered.owners_for_path("a.py") == ["@root-level"]

    gh_co = tmp_path / ".github" / "CODEOWNERS"
    gh_co.parent.mkdir(parents=True)
    gh_co.write_text("* @github-level\n", encoding="utf-8")
    discovered = CodeOwners.discover(tmp_path)
    assert discovered is not None and discovered.owners_for_path("a.py") == ["@github-level"]


def test_assign_failure_owners_and_format_summary() -> None:
    co = CodeOwners.from_text("src/api/** @backend @sec\nsrc/ui/** @frontend\n")
    items = [
        _fail("test_login", "src/api/auth.py"),
        _fail("test_token", "src/api/token.py"),
        _fail("test_button", "src/ui/Button.tsx"),
        _fail("test_misc", "scripts/build.sh"),
        _fail("test_no_loc", None),
    ]
    grouped = assign_failure_owners(items, co)
    assert [f.target for f in grouped["@backend"]] == ["test_login", "test_token"]
    assert [f.target for f in grouped["@sec"]] == ["test_login", "test_token"]
    assert [f.target for f in grouped["@frontend"]] == ["test_button"]
    assert [f.target for f in grouped["unowned"]] == ["test_misc", "test_no_loc"]
    assert assign_failure_owners([], co) == {}

    txt = format_owners_summary(items, co, fmt="text")
    assert "Code Ownership Summary" in txt
    assert "@backend" in txt and "test_login, test_token" in txt
    assert "unowned" in txt and "test_no_loc" in txt

    md = format_owners_summary(items, co, fmt="markdown")
    assert "| Owner | Failures | Targets |" in md
    assert "| `@backend` | 2 | `test_login`, `test_token` |" in md
    assert "| `unowned` | 2 | `test_misc`, `test_no_loc` |" in md

    assert format_owners_summary([], co) == "No failures to assign."
    with pytest.raises(ValueError, match="Unsupported format"):
        format_owners_summary(items, co, fmt="xml")


def test_redos_linear_time_under_50ms() -> None:
    adversarial = "\n".join(
        [
            "*" + "a*" * 35 + "b @seg-star",
            "*" + "a?*" * 20 + "b @seg-q",
            "/".join(["**", "*a*"] * 25) + "/z @deep-star",
            "/**/**/**/**/**/**/**/**/**/**/**/never.py @collapsed",
        ]
    )
    co = CodeOwners.from_text(adversarial)
    long_seg = "a" * 5000 + "c"
    deep_path = "/".join(["a" * 10] * 300) + "/y"

    t0 = time.perf_counter()
    assert co.owners_for_path(long_seg) == []
    assert co.owners_for_path(deep_path) == []
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"Matching took {elapsed_ms:.2f}ms (expected < 50ms)"
