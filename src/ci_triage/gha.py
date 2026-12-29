"""GitHub Actions live log fetcher via the user's authenticated `gh` CLI."""

from __future__ import annotations

import shutil
import subprocess


class GhCliError(RuntimeError):
    """Raised when `gh` is missing, unauthenticated, or fails to fetch run logs."""


def fetch_gha_run_log(
    run_id: str,
    *,
    repo: str | None = None,
    failed_only: bool = True,
    gh_bin: str | None = None,
) -> tuple[bytes, str]:
    """Fetch GitHub Actions logs for a workflow run via `gh run view`.

    Delegates all authentication and network I/O to the user's local `gh` CLI,
    keeping `ci-triage` strictly zero-dependency.
    """
    exe = gh_bin or shutil.which("gh")
    if not exe:
        raise GhCliError(
            "GitHub CLI ('gh') was not found on PATH. "
            "Install it from https://cli.github.com/ and run 'gh auth login'."
        )

    def _invoke(flag: str) -> subprocess.CompletedProcess[bytes]:
        cmd = [exe, "run", "view", str(run_id), flag]
        if repo:
            cmd.extend(["-R", repo])
        return subprocess.run(cmd, capture_output=True, check=False)

    flag = "--log-failed" if failed_only else "--log"
    proc = _invoke(flag)

    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GhCliError(f"gh run view failed for run {run_id}: {err_msg or 'unknown error'}")

    raw = proc.stdout
    # If --log-failed returned empty (e.g. a passing run), fall back to full --log
    if failed_only and not raw.strip():
        proc_full = _invoke("--log")
        if proc_full.returncode == 0 and proc_full.stdout.strip():
            raw = proc_full.stdout

    if not raw.strip():
        raise GhCliError(f"No log output returned for GitHub Actions run {run_id}.")

    repo_prefix = f"{repo}#" if repo else "gha://"
    source = f"{repo_prefix}run/{run_id}"
    return raw, source
