"""Unit tests for sticky PR comment management and enhanced action.yml."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ci_triage.pr_comment import (
    DEFAULT_MAX_COMMENT_CHARS,
    GITHUB_MAX_COMMENT_CHARS,
    PrCommentError,
    main as pr_comment_main,
    make_sticky_marker,
    upsert_pr_comment,
    wrap_sticky_body,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# make_sticky_marker
# ---------------------------------------------------------------------------


def test_make_sticky_marker_default_and_sanitization() -> None:
    assert make_sticky_marker() == "<!-- ci-triage-comment:ci-triage -->"
    assert make_sticky_marker("unit-tests") == "<!-- ci-triage-comment:unit-tests -->"
    assert make_sticky_marker("build / py3.12") == "<!-- ci-triage-comment:build-py3.12 -->"

    # Prevent HTML comment breakout (`-->`) and double dashes (`--`) inside tag
    broken = make_sticky_marker("evil-->injected--tag")
    assert broken == "<!-- ci-triage-comment:evil-injected-tag -->"
    inner = broken.removeprefix("<!-- ci-triage-comment:").removesuffix(" -->")
    assert "--" not in inner
    assert ">" not in inner

    # Blank or punctuation-only tags fall back to default
    assert make_sticky_marker("") == "<!-- ci-triage-comment:ci-triage -->"
    assert make_sticky_marker("   ---   ") == "<!-- ci-triage-comment:ci-triage -->"

    # Overlong tags are capped cleanly
    long_marker = make_sticky_marker("a" * 300)
    long_inner = long_marker.removeprefix("<!-- ci-triage-comment:").removesuffix(" -->")
    assert len(long_inner) == 128


# ---------------------------------------------------------------------------
# wrap_sticky_body
# ---------------------------------------------------------------------------


def test_wrap_sticky_body_prepends_marker_and_is_idempotent() -> None:
    md = "### CI Triage Summary\n\nAll checks passed.\n"
    wrapped = wrap_sticky_body(md, tag="lint")
    marker = make_sticky_marker("lint")

    assert wrapped.startswith(f"{marker}\n")
    assert "### CI Triage Summary" in wrapped

    # Wrapping again with the same tag should not duplicate the marker
    rewrapped = wrap_sticky_body(wrapped, tag="lint")
    assert rewrapped.count(marker) == 1
    assert rewrapped == wrapped


def test_wrap_sticky_body_truncates_oversized_markdown_below_github_limit() -> None:
    lines = [f"- failure #{i}: AssertionError in tests/test_mod_{i}.py:42" for i in range(2500)]
    oversized = "### CI Triage Summary\n\n" + "\n".join(lines) + "\n"
    assert len(oversized) > GITHUB_MAX_COMMENT_CHARS

    wrapped = wrap_sticky_body(oversized, tag="pytest")
    marker = make_sticky_marker("pytest")

    assert wrapped.startswith(f"{marker}\n")
    assert len(wrapped) <= DEFAULT_MAX_COMMENT_CHARS
    assert len(wrapped) < GITHUB_MAX_COMMENT_CHARS
    assert "truncated" in wrapped.lower()


def test_wrap_sticky_body_clamps_above_github_limit_and_closes_code_fence() -> None:
    fenced_body = "### Failures\n\n```text\n" + ("E   AssertionError: boom\n" * 4000) + "```\n"

    # Even if caller passes max_chars > 65536, result stays within GitHub's 65,536 limit
    clamped = wrap_sticky_body(fenced_body, max_chars=90_000)
    assert len(clamped) <= GITHUB_MAX_COMMENT_CHARS
    assert "truncated" in clamped.lower()

    # Smaller custom limit cutting right inside the fenced block closes the fence
    small = wrap_sticky_body(fenced_body, max_chars=400)
    assert len(small) <= 400
    assert small.count("```") % 2 == 0
    assert "truncated" in small.lower()


def test_wrap_sticky_body_rejects_non_positive_max_chars() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        wrap_sticky_body("hello", max_chars=0)
    with pytest.raises(ValueError, match="positive integer"):
        wrap_sticky_body("hello", max_chars=-10)
    with pytest.raises(ValueError, match="positive integer"):
        wrap_sticky_body("hello", max_chars=True)


# ---------------------------------------------------------------------------
# upsert_pr_comment: create, update, pagination, errors, security
# ---------------------------------------------------------------------------


def test_upsert_pr_comment_creates_new_comment_when_no_matching_tag(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/gh")
    calls: list[tuple[list[str], bytes | None, float | None]] = []

    def _fake_run(cmd, *, capture_output=True, check=False, timeout=None, input=None):
        calls.append((list(cmd), input, timeout))
        if "--paginate" in cmd:
            # Existing comment belongs to a different tag -> must NOT overwrite it
            existing = [
                {
                    "id": 101,
                    "body": f"{make_sticky_marker('other-job')}\nOld report",
                    "html_url": "https://github.com/acme/app/pull/42#issuecomment-101",
                }
            ]
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(existing).encode("utf-8"), stderr=b""
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {"id": 202, "html_url": "https://github.com/acme/app/pull/42#issuecomment-202"}
            ).encode("utf-8"),
            stderr=b"",
        )

    monkeypatch.setattr("subprocess.run", _fake_run)

    action, url = upsert_pr_comment(
        "acme/app",
        42,
        "### CI Triage Summary\n1 failure found.",
        tag="unit-tests",
        timeout=30.0,
    )

    assert action == "created"
    assert url == "https://github.com/acme/app/pull/42#issuecomment-202"
    assert len(calls) == 2

    list_cmd, list_in, list_timeout = calls[0]
    assert list_cmd == ["/usr/bin/gh", "api", "repos/acme/app/issues/42/comments", "--paginate"]
    assert list_in is None
    assert list_timeout == 30.0

    post_cmd, post_in, post_timeout = calls[1]
    assert post_cmd == [
        "/usr/bin/gh",
        "api",
        "--method",
        "POST",
        "repos/acme/app/issues/42/comments",
        "--input",
        "-",
    ]
    assert post_timeout == 30.0
    assert post_in is not None
    payload = json.loads(post_in.decode("utf-8"))
    assert payload["body"].startswith("<!-- ci-triage-comment:unit-tests -->\n")
    assert "1 failure found." in payload["body"]


def test_upsert_pr_comment_updates_in_place_across_paginated_comments(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/gh")
    calls: list[tuple[list[str], bytes | None]] = []

    def _fake_run(cmd, *, capture_output=True, check=False, timeout=None, input=None):
        calls.append((list(cmd), input))
        if "--paginate" in cmd:
            # Simulate multi-page concatenated arrays from `gh api --paginate`
            page1 = json.dumps([{"id": 11, "body": "Human review comment"}])
            page2 = json.dumps(
                [
                    {
                        "id": 9988,
                        "body": f"{make_sticky_marker('e2e')}\nStale triage output",
                    }
                ]
            )
            return subprocess.CompletedProcess(
                cmd, 0, stdout=(page1 + page2).encode("utf-8"), stderr=b""
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {"id": 9988, "html_url": "https://github.com/acme/app/pull/7#issuecomment-9988"}
            ).encode("utf-8"),
            stderr=b"",
        )

    monkeypatch.setattr("subprocess.run", _fake_run)

    action, url = upsert_pr_comment("acme/app", 7, "### CI Triage Summary\nUpdated!", tag="e2e")

    assert action == "updated"
    assert url == "https://github.com/acme/app/pull/7#issuecomment-9988"
    assert len(calls) == 2

    patch_cmd, patch_in = calls[1]
    assert patch_cmd == [
        "/usr/bin/gh",
        "api",
        "--method",
        "PATCH",
        "repos/acme/app/issues/comments/9988",
        "--input",
        "-",
    ]
    assert patch_in is not None
    payload = json.loads(patch_in.decode("utf-8"))
    assert payload["body"].startswith("<!-- ci-triage-comment:e2e -->\n")
    assert "Updated!" in payload["body"]


def test_upsert_pr_comment_missing_gh_binary(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(PrCommentError, match="not found on PATH"):
        upsert_pr_comment("acme/app", 12, "hello")


@pytest.mark.parametrize(
    "bad_repo",
    [
        "",
        "   ",
        "-R",
        "--method",
        "-acme/app",
        "acme/-app",
        "acme",
        "acme/app/extra",
        "acme/../secret",
        "acme/app?foo=bar",
        "acme/app#frag",
        "acme/app with space",
    ],
)
def test_upsert_pr_comment_rejects_flag_injection_and_invalid_repo(
    bad_repo: str, monkeypatch
) -> None:
    def _should_not_run(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("subprocess.run must not be called for invalid repo")

    monkeypatch.setattr("subprocess.run", _should_not_run)
    with pytest.raises(PrCommentError, match="Invalid GitHub repository"):
        upsert_pr_comment(bad_repo, 1, "body", gh_bin="/usr/bin/gh")


@pytest.mark.parametrize("bad_pr", [0, -1, -99, True, False, "42"])
def test_upsert_pr_comment_rejects_invalid_pr_number(bad_pr: Any, monkeypatch) -> None:
    def _should_not_run(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("subprocess.run must not be called for invalid pr_number")

    monkeypatch.setattr("subprocess.run", _should_not_run)
    with pytest.raises(PrCommentError, match="Invalid pull request number"):
        upsert_pr_comment("acme/app", bad_pr, "body", gh_bin="/usr/bin/gh")


def test_upsert_pr_comment_handles_timeout_and_api_errors(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/gh")

    def _timeout_run(cmd, **_kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5.0)

    monkeypatch.setattr("subprocess.run", _timeout_run)
    with pytest.raises(PrCommentError, match="timed out after 5s"):
        upsert_pr_comment("acme/app", 5, "body", timeout=5.0)

    def _error_run(cmd, **_kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"HTTP 403: Forbidden")

    monkeypatch.setattr("subprocess.run", _error_run)
    with pytest.raises(PrCommentError, match="HTTP 403: Forbidden"):
        upsert_pr_comment("acme/app", 5, "body")

    with pytest.raises(PrCommentError, match="Invalid timeout"):
        upsert_pr_comment("acme/app", 5, "body", timeout=0)


def test_pr_comment_cli_module_entrypoint(tmp_path: Path, monkeypatch, capsys) -> None:
    report = tmp_path / "summary.md"
    report.write_text("### CI Triage Summary\nAll good.\n", encoding="utf-8")

    def _fake_upsert(repo: str, pr: int, md: str, *, tag: str, timeout: float):
        assert repo == "acme/app"
        assert pr == 88
        assert "All good." in md
        assert tag == "job-a"
        assert timeout == 45.0
        return "created", "https://github.com/acme/app/pull/88#issuecomment-1"

    monkeypatch.setattr("ci_triage.pr_comment.upsert_pr_comment", _fake_upsert)

    rc = pr_comment_main(
        [
            "--repo",
            "acme/app",
            "--pr",
            "88",
            "--tag",
            "job-a",
            "--timeout",
            "45",
            "--body-file",
            str(report),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "created" in out
    assert "https://github.com/acme/app/pull/88#issuecomment-1" in out

    # Missing file returns exit code 1 with error on stderr
    rc_err = pr_comment_main(
        [
            "--repo",
            "acme/app",
            "--pr",
            "88",
            "--body-file",
            str(tmp_path / "does-not-exist.md"),
        ]
    )
    err = capsys.readouterr().err
    assert rc_err == 1
    assert "error:" in err


# ---------------------------------------------------------------------------
# Structural, security, and bash-syntax validation of enhanced action.yml
# ---------------------------------------------------------------------------


def _extract_run_blocks(yaml_text: str) -> list[str]:
    """Extract all `run: |` block scalar scripts from action.yml (stdlib only)."""
    blocks: list[str] = []
    lines = yaml_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped == "run: |":
            run_indent = len(line) - len(line.lstrip(" "))
            i += 1
            script_lines: list[str] = []
            block_indent: int | None = None
            while i < len(lines):
                cur = lines[i]
                if not cur.strip():
                    script_lines.append("")
                    i += 1
                    continue
                cur_indent = len(cur) - len(cur.lstrip(" "))
                if cur_indent <= run_indent:
                    break
                if block_indent is None:
                    block_indent = cur_indent
                script_lines.append(cur[block_indent:] if len(cur) >= block_indent else cur.lstrip())
                i += 1
            blocks.append("\n".join(script_lines))
        else:
            i += 1
    return blocks


def test_action_yml_new_inputs_steps_security_and_bash_syntax() -> None:
    action_path = REPO_ROOT / "action.yml"
    assert action_path.is_file()
    content = action_path.read_text(encoding="utf-8")

    # Verify new optional inputs and defaults are declared
    for snippet in (
        "post-pr-comment:",
        "comment-tag:",
        "github-token:",
        "default: ${{ github.token }}",
        "upload-sarif:",
        "actions/setup-python@v6",
        "github/codeql-action/upload-sarif@v3",
        "sarif_file: ${{ steps.triage.outputs.report-file }}",
        "GH_TOKEN: ${{ inputs.github-token }}",
        "github.event.pull_request.number",
        "python -m ci_triage.pr_comment",
    ):
        assert snippet in content, f"Expected {snippet!r} in action.yml"

    # Verify no tabs exist in YAML
    assert "\t" not in content

    # Extract every embedded bash script and verify:
    # 1. Zero direct `${{ ... }}` interpolation inside bash `run:` (security rule!)
    # 2. Valid bash syntax via `bash -n`
    run_blocks = _extract_run_blocks(content)
    assert len(run_blocks) >= 3, f"Expected >= 3 bash run blocks, found {len(run_blocks)}"

    for idx, script in enumerate(run_blocks):
        assert "${{" not in script, (
            f"Direct GitHub Actions expression interpolation found in run block #{idx}:\n{script}"
        )
        proc = subprocess.run(
            ["bash", "-n"],
            input=script.encode("utf-8"),
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"bash -n failed for action.yml run block #{idx}:\n"
            f"{proc.stderr.decode('utf-8', errors='replace')}"
        )
