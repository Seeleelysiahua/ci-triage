"""Sticky GitHub Pull Request comment management via the `gh` CLI.

Strictly Python 3.11+ stdlib only — delegates all HTTP and auth to `gh api`
(using `GH_TOKEN` / `GITHUB_TOKEN` or existing `gh auth` credentials).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_COMMENT_TAG = "ci-triage"
DEFAULT_MAX_COMMENT_CHARS = 60_000
GITHUB_MAX_COMMENT_CHARS = 65_536

_MARKER_PREFIX = "<!-- ci-triage-comment:"
_MARKER_SUFFIX = " -->"
_TRUNCATION_NOTE = "\n\n> _Output truncated to stay within GitHub's PR comment size limit._"
_FENCE_LINE_RE = re.compile(r"(?m)^[ \t]*```")
_TAG_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_DASH_RE = re.compile(r"-{2,}")
_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9._-]+$")
_MAX_TAG_LEN = 128

_REAL_SUBPROCESS_RUN = subprocess.run


class PrCommentError(RuntimeError):
    """Raised when sticky PR comment validation, execution, or API calls fail."""


def _sanitize_tag(tag: str) -> str:
    """Sanitize a sticky comment tag so it cannot break HTML comment syntax."""
    if not isinstance(tag, str):
        return DEFAULT_COMMENT_TAG
    cleaned = _TAG_UNSAFE_RE.sub("-", tag.strip())
    cleaned = _MULTI_DASH_RE.sub("-", cleaned).strip("-")
    if len(cleaned) > _MAX_TAG_LEN:
        cleaned = cleaned[:_MAX_TAG_LEN].rstrip("-")
    return cleaned or DEFAULT_COMMENT_TAG


def make_sticky_marker(tag: str = DEFAULT_COMMENT_TAG) -> str:
    """Return the hidden HTML marker identifying a sticky ci-triage PR comment."""
    return f"{_MARKER_PREFIX}{_sanitize_tag(tag)}{_MARKER_SUFFIX}"


def wrap_sticky_body(
    markdown: str,
    *,
    tag: str = DEFAULT_COMMENT_TAG,
    max_chars: int = DEFAULT_MAX_COMMENT_CHARS,
) -> str:
    """Prepend the sticky marker and cleanly truncate oversized comment bodies.

    Enforces both ``max_chars`` and GitHub's hard 65,536-character comment limit.
    """
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError(f"max_chars must be a positive integer, got {max_chars!r}")

    limit = min(max_chars, GITHUB_MAX_COMMENT_CHARS)
    marker = make_sticky_marker(tag)
    prefix = f"{marker}\n"

    rest = markdown
    while True:
        stripped_leading = rest.lstrip()
        if not stripped_leading.startswith(marker):
            break
        rest = stripped_leading[len(marker) :]
        if rest.startswith("\r\n"):
            rest = rest[2:]
        elif rest.startswith("\n"):
            rest = rest[1:]

    full = f"{prefix}{rest}"
    if len(full) <= limit:
        return full

    if limit <= len(marker):
        return marker[:limit]

    note = _TRUNCATION_NOTE
    if len(prefix) + len(note) > limit:
        available = max(0, limit - len(prefix))
        return f"{prefix}{rest[:available]}"

    max_content_len = limit - len(prefix) - len(note)
    snippet = rest[:max_content_len]

    nl = snippet.rfind("\n")
    if nl >= int(max_content_len * 0.8):
        snippet = snippet[:nl]

    snippet_clean = snippet.rstrip()

    fence_close = "\n```"
    if len(_FENCE_LINE_RE.findall(snippet_clean)) % 2 == 1:
        if len(snippet_clean) + len(fence_close) > max_content_len:
            trim_budget = max(0, max_content_len - len(fence_close))
            trimmed = snippet_clean[:trim_budget]
            trim_nl = trimmed.rfind("\n")
            if trim_nl >= int(trim_budget * 0.8):
                trimmed = trimmed[:trim_nl]
            snippet_clean = trimmed.rstrip()
        if (
            len(_FENCE_LINE_RE.findall(snippet_clean)) % 2 == 1
            and len(snippet_clean) + len(fence_close) <= max_content_len
        ):
            snippet_clean = f"{snippet_clean}{fence_close}"

    result = f"{prefix}{snippet_clean}{note}"
    if len(result) > limit:
        overflow = len(result) - limit
        snippet_clean = snippet_clean[: max(0, len(snippet_clean) - overflow)]
        result = f"{prefix}{snippet_clean}{note}"
    return result


def _validate_repo(repo: str) -> str:
    """Validate GitHub repository slug (`owner/repo`) against flag/path injection."""
    if not isinstance(repo, str):
        raise PrCommentError(f"Invalid GitHub repository {repo!r}: expected 'owner/repo'.")
    repo_str = repo.strip()
    if not repo_str or repo_str.startswith("-"):
        raise PrCommentError(
            f"Invalid GitHub repository {repo!r}: must be 'owner/repo' and must not start with '-'."
        )
    if ".." in repo_str or not _REPO_RE.fullmatch(repo_str):
        raise PrCommentError(
            f"Invalid GitHub repository {repo!r}: must match 'owner/repo'."
        )
    _owner, repo_name = repo_str.split("/", 1)
    if repo_name in {".", ".."} or repo_name.startswith("-"):
        raise PrCommentError(
            f"Invalid GitHub repository {repo!r}: invalid repository name segment."
        )
    return repo_str


def _validate_pr_number(pr_number: int) -> int:
    """Validate that pr_number is a strictly positive integer."""
    if isinstance(pr_number, bool) or not isinstance(pr_number, int) or pr_number <= 0:
        raise PrCommentError(
            f"Invalid pull request number {pr_number!r}: must be a positive integer."
        )
    return pr_number


def _parse_paginated_comments(raw_output: str) -> list[dict[str, Any]]:
    """Parse JSON array output from `gh api --paginate` (single or multi-page)."""
    text = raw_output.strip()
    if not text:
        return []

    decoder = json.JSONDecoder()
    idx = 0
    length = len(text)
    comments: list[dict[str, Any]] = []

    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        try:
            page, next_idx = decoder.raw_decode(text, idx)
        except json.JSONDecodeError as exc:
            raise PrCommentError(
                f"Failed to parse JSON response from gh api when listing PR comments: {exc}"
            ) from exc
        if not isinstance(page, list):
            raise PrCommentError(
                f"Expected JSON list of PR comments from gh api, got {type(page).__name__}."
            )
        for item in page:
            if isinstance(item, dict):
                comments.append(item)
        idx = next_idx

    return comments


def _run_gh(
    cmd: list[str],
    *,
    input_bytes: bytes | None,
    timeout: float,
    action_desc: str,
) -> subprocess.CompletedProcess[bytes]:
    """Execute a `gh` command with timeout and error normalization."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "check": False,
        "timeout": timeout,
    }
    if input_bytes is not None:
        kwargs["input"] = input_bytes

    try:
        return subprocess.run(cmd, **kwargs)
    except TypeError as exc:
        if "timeout" in str(exc) and subprocess.run is not _REAL_SUBPROCESS_RUN:
            kwargs.pop("timeout", None)
            return subprocess.run(cmd, **kwargs)
        raise
    except subprocess.TimeoutExpired as exc:
        raise PrCommentError(
            f"gh api timed out after {timeout:g}s while {action_desc}."
        ) from exc
    except OSError as exc:
        raise PrCommentError(
            f"Failed to invoke GitHub CLI ('{cmd[0]}') while {action_desc}: {exc}"
        ) from exc


def upsert_pr_comment(
    repo: str,
    pr_number: int,
    markdown: str,
    *,
    tag: str = DEFAULT_COMMENT_TAG,
    gh_bin: str | None = None,
    timeout: float = 60.0,
) -> tuple[str, str]:
    """Create or update a sticky pull request comment via `gh api`.

    Returns ``(action, html_url)`` where ``action`` is ``"created"`` or ``"updated"``.
    Raises :class:`PrCommentError` on validation failure, missing ``gh``, timeout,
    or API errors.
    """
    repo_str = _validate_repo(repo)
    pr_num = _validate_pr_number(pr_number)

    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise PrCommentError(
            f"Invalid timeout {timeout!r}: must be a positive number of seconds."
        )

    exe = gh_bin or shutil.which("gh")
    if not exe:
        raise PrCommentError(
            "GitHub CLI ('gh') was not found on PATH. "
            "Install it from https://cli.github.com/ and authenticate via GH_TOKEN or 'gh auth login'."
        )

    marker = make_sticky_marker(tag)
    body = wrap_sticky_body(markdown, tag=tag)

    list_cmd = [
        exe,
        "api",
        f"repos/{repo_str}/issues/{pr_num}/comments",
        "--paginate",
    ]
    list_proc = _run_gh(
        list_cmd,
        input_bytes=None,
        timeout=float(timeout),
        action_desc=f"listing comments for {repo_str}#{pr_num}",
    )
    if list_proc.returncode != 0:
        err_msg = list_proc.stderr.decode("utf-8", errors="replace").strip()
        raise PrCommentError(
            f"gh api failed to list comments for {repo_str}#{pr_num}: {err_msg or 'unknown error'}"
        )

    existing_comments = _parse_paginated_comments(
        list_proc.stdout.decode("utf-8", errors="replace")
    )

    existing_id: int | None = None
    for comment in existing_comments:
        comment_body = comment.get("body")
        comment_id = comment.get("id")
        if (
            isinstance(comment_body, str)
            and marker in comment_body
            and isinstance(comment_id, int)
            and not isinstance(comment_id, bool)
            and comment_id > 0
        ):
            existing_id = comment_id
            break

    payload = json.dumps({"body": body}).encode("utf-8")

    if existing_id is not None:
        action = "updated"
        write_cmd = [
            exe,
            "api",
            "--method",
            "PATCH",
            f"repos/{repo_str}/issues/comments/{existing_id}",
            "--input",
            "-",
        ]
        action_desc = f"updating comment {existing_id} on {repo_str}#{pr_num}"
    else:
        action = "created"
        write_cmd = [
            exe,
            "api",
            "--method",
            "POST",
            f"repos/{repo_str}/issues/{pr_num}/comments",
            "--input",
            "-",
        ]
        action_desc = f"creating comment on {repo_str}#{pr_num}"

    write_proc = _run_gh(
        write_cmd,
        input_bytes=payload,
        timeout=float(timeout),
        action_desc=action_desc,
    )
    if write_proc.returncode != 0:
        err_msg = write_proc.stderr.decode("utf-8", errors="replace").strip()
        raise PrCommentError(
            f"gh api failed while {action_desc}: {err_msg or 'unknown error'}"
        )

    raw_resp = write_proc.stdout.decode("utf-8", errors="replace").strip()
    html_url = ""
    if raw_resp:
        try:
            resp_data = json.loads(raw_resp)
        except json.JSONDecodeError as exc:
            raise PrCommentError(
                f"Failed to parse JSON response from gh api while {action_desc}: {exc}"
            ) from exc
        if isinstance(resp_data, dict):
            url_val = resp_data.get("html_url")
            if isinstance(url_val, str):
                html_url = url_val

    return action, html_url


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `python -m ci_triage.pr_comment`."""
    parser = argparse.ArgumentParser(
        prog="python -m ci_triage.pr_comment",
        description="Create or update a sticky pull request comment via `gh api`.",
    )
    parser.add_argument("--repo", required=True, help="GitHub repository slug (owner/repo).")
    parser.add_argument("--pr", required=True, type=int, help="Pull request number.")
    parser.add_argument(
        "--body-file",
        required=True,
        help="Path to Markdown report file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--tag",
        default=DEFAULT_COMMENT_TAG,
        help=f"Sticky comment tag (default: {DEFAULT_COMMENT_TAG}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Per-command timeout in seconds (default: 60).",
    )
    args = parser.parse_args(argv)

    try:
        if args.body_file == "-":
            markdown = sys.stdin.read()
        else:
            markdown = Path(args.body_file).read_text(encoding="utf-8")
        action, html_url = upsert_pr_comment(
            args.repo,
            args.pr,
            markdown,
            tag=args.tag,
            timeout=args.timeout,
        )
    except (OSError, PrCommentError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if html_url:
        print(f"Sticky PR comment {action}: {html_url}")
    else:
        print(f"Sticky PR comment {action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
