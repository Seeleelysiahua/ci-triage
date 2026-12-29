"""GitHub Actions live log fetcher via the user's authenticated `gh` CLI."""

from __future__ import annotations

import json
import shutil
import subprocess

_REAL_SUBPROCESS_RUN = subprocess.run


class GhCliError(RuntimeError):
    """Raised when `gh` is missing, unauthenticated, or fails to fetch run logs."""


def fetch_gha_run_log(
    run_id: str,
    *,
    repo: str | None = None,
    failed_only: bool = True,
    gh_bin: str | None = None,
    timeout: float = 120.0,
) -> tuple[bytes, str]:
    """Fetch GitHub Actions logs for a workflow run via `gh run view`.

    Delegates all authentication and network I/O to the user's local `gh` CLI,
    keeping `ci-triage` strictly zero-dependency.
    """
    run_id_str = str(run_id).strip()
    if not run_id_str or run_id_str.startswith("-"):
        raise GhCliError(
            f"Invalid GitHub Actions run ID {run_id!r}: must be non-empty and must not start with '-'."
        )

    repo_str: str | None = None
    if repo is not None:
        repo_str = repo.strip()
        if repo_str.startswith("-"):
            raise GhCliError(
                f"Invalid GitHub repository {repo!r}: must not start with '-'."
            )
        if not repo_str:
            repo_str = None

    if timeout <= 0:
        raise GhCliError(f"Invalid timeout {timeout!r}: must be a positive number of seconds.")

    exe = gh_bin or shutil.which("gh")
    if not exe:
        raise GhCliError(
            "GitHub CLI ('gh') was not found on PATH. "
            "Install it from https://cli.github.com/ and run 'gh auth login'."
        )

    def _invoke(flag: str) -> subprocess.CompletedProcess[bytes]:
        cmd = [exe, "run", "view", run_id_str, flag]
        if repo_str:
            cmd.extend(["-R", repo_str])
        try:
            return subprocess.run(
                cmd, capture_output=True, check=False, timeout=timeout
            )
        except TypeError as exc:
            if "timeout" in str(exc) and subprocess.run is not _REAL_SUBPROCESS_RUN:
                return subprocess.run(cmd, capture_output=True, check=False)
            raise
        except subprocess.TimeoutExpired as exc:
            raise GhCliError(
                f"gh run view timed out after {timeout:g}s for run {run_id_str}."
            ) from exc

    flag = "--log-failed" if failed_only else "--log"
    proc = _invoke(flag)

    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GhCliError(f"gh run view failed for run {run_id_str}: {err_msg or 'unknown error'}")

    raw = proc.stdout
    # If --log-failed returned empty (e.g. a passing run), fall back to full --log
    if failed_only and not raw.strip():
        proc_full = _invoke("--log")
        if proc_full.returncode == 0 and proc_full.stdout.strip():
            raw = proc_full.stdout

    if not raw.strip():
        raise GhCliError(f"No log output returned for GitHub Actions run {run_id_str}.")

    repo_prefix = f"{repo_str}#" if repo_str else "gha://"
    source = f"{repo_prefix}run/{run_id_str}"
    return raw, source


def list_gha_run_ids(
    *,
    workflow: str | None = None,
    branch: str | None = None,
    repo: str | None = None,
    limit: int = 10,
    gh_bin: str | None = None,
    timeout: float = 60.0,
) -> list[str]:
    """List recent completed GitHub Actions workflow run IDs (oldest to newest)."""
    if limit < 2:
        raise GhCliError("limit must be >= 2 for flaky test detection.")
    if timeout <= 0:
        raise GhCliError(f"Invalid timeout {timeout!r}: must be a positive number of seconds.")
    for label, val in (("workflow", workflow), ("branch", branch), ("repo", repo)):
        if val is not None and val.strip().startswith("-"):
            raise GhCliError(f"Invalid {label} {val!r}: must not start with '-'.")

    exe = gh_bin or shutil.which("gh")
    if not exe:
        raise GhCliError(
            "GitHub CLI ('gh') was not found on PATH. "
            "Install it from https://cli.github.com/ and run 'gh auth login'."
        )

    cmd = [
        exe,
        "run",
        "list",
        "--status",
        "completed",
        "--limit",
        str(limit),
        "--json",
        "databaseId",
    ]
    if workflow and workflow.strip():
        cmd.extend(["--workflow", workflow.strip()])
    if branch and branch.strip():
        cmd.extend(["--branch", branch.strip()])
    if repo and repo.strip():
        cmd.extend(["-R", repo.strip()])

    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=timeout)
    except TypeError as exc:
        if "timeout" in str(exc) and subprocess.run is not _REAL_SUBPROCESS_RUN:
            proc = subprocess.run(cmd, capture_output=True, check=False)
        else:
            raise
    except subprocess.TimeoutExpired as exc:
        raise GhCliError(f"gh run list timed out after {timeout:g}s.") from exc

    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GhCliError(f"gh run list failed: {err_msg or 'unknown error'}")

    try:
        rows = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise GhCliError(f"Failed to parse gh run list JSON: {exc}") from exc

    if not isinstance(rows, list):
        raise GhCliError("Unexpected JSON format returned by gh run list.")

    return [
        str(row["databaseId"])
        for row in reversed(rows)
        if isinstance(row, dict) and "databaseId" in row
    ]
