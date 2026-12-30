"""Local SQLite run history and recurring-failure analytics (`ci-triage history`).

Python 3.11+ standard library only.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ci_triage.failure_diff import failure_fingerprint
from ci_triage.models import AnalysisReport

DEFAULT_HISTORY_DB = Path(".ci-triage") / "history.db"
TOP_RECURRING_LIMIT = 10

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL, source TEXT NOT NULL,
    branch TEXT, commit_sha TEXT, status TEXT NOT NULL, frameworks_json TEXT NOT NULL,
    total_failures INTEGER NOT NULL, unique_failures INTEGER NOT NULL, parse_time_ms REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS run_failures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL, framework TEXT NOT NULL, target TEXT NOT NULL,
    location TEXT, message TEXT NOT NULL, occurrences INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_failures_fp ON run_failures(fingerprint);
"""

_RESET, _BOLD, _DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
_RED, _GREEN, _CYAN = "\x1b[31m", "\x1b[32m", "\x1b[36m"


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    return conn


def record_run(
    report: AnalysisReport,
    *,
    db_path: Path = DEFAULT_HISTORY_DB,
    branch: str | None = None,
    commit_sha: str | None = None,
) -> int:
    """Persist ``report`` and its fingerprinted failures atomically; return the run id."""
    recorded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(_connect(db_path)) as conn:
        with conn:  # single transaction: commit on success, rollback on error
            cur = conn.execute(
                "INSERT INTO runs (recorded_at, source, branch, commit_sha, status, "
                "frameworks_json, total_failures, unique_failures, parse_time_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (recorded_at, report.source, branch, commit_sha, report.status,
                 json.dumps(list(report.frameworks)), report.summary.total_failures,
                 report.summary.unique_failures, float(report.summary.parse_time_ms)),
            )
            run_id = int(cur.lastrowid)
            conn.executemany(
                "INSERT INTO run_failures (run_id, fingerprint, framework, target, "
                "location, message, occurrences) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(run_id, failure_fingerprint(f), f.framework, f.target,
                  f.location.format() if f.location else None, f.message, f.occurrences)
                 for f in report.failures],
            )
    return run_id


def _summary(total: int, passed: int) -> dict[str, Any]:
    return {"total_runs": total, "passed_runs": passed, "failed_runs": total - passed,
            "pass_rate": round(passed / total, 4) if total else 0.0}


def query_history(
    *,
    db_path: Path = DEFAULT_HISTORY_DB,
    limit: int = 20,
    branch: str | None = None,
) -> dict[str, Any]:
    """Return recent runs, pass-rate summary and failures recurring across runs.

    A missing or empty database yields zero runs without creating any file.
    """
    db_path = Path(db_path)
    data: dict[str, Any] = {
        "schema_version": "1.0", "command": "history", "db_path": str(db_path),
        "summary": _summary(0, 0), "runs": [], "top_recurring_failures": [],
    }
    if not db_path.is_file():
        return data
    where, params = ("WHERE r.branch = ?", [branch]) if branch is not None else ("", [])
    try:
        db_uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(db_uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            totals = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(r.status = 'passed'), 0) AS p "
                f"FROM runs r {where}",
                params,
            ).fetchone()
            run_rows = conn.execute(
                f"SELECT * FROM runs r {where} ORDER BY r.id DESC LIMIT ?",
                [*params, max(0, int(limit))],
            ).fetchall()
            recurring = conn.execute(
                "SELECT f.fingerprint, f.framework, f.target, f.location, f.message, "
                "COUNT(DISTINCT f.run_id) AS seen_runs, SUM(f.occurrences) AS total_occ "
                f"FROM run_failures f JOIN runs r ON r.id = f.run_id {where} "
                "GROUP BY f.fingerprint HAVING seen_runs >= 2 "
                "ORDER BY seen_runs DESC, total_occ DESC, MAX(f.id) DESC LIMIT ?",
                [*params, TOP_RECURRING_LIMIT],
            ).fetchall()
    except sqlite3.DatabaseError:
        return data  # not a history database (or no tables yet): treat as empty

    data["summary"] = _summary(int(totals["n"]), int(totals["p"]))
    run_keys = ("id", "recorded_at", "source", "branch", "commit_sha", "status",
                "total_failures", "unique_failures")
    data["runs"] = [
        {**{k: r[k] for k in run_keys}, "frameworks": json.loads(r["frameworks_json"]),
         "parse_time_ms": round(r["parse_time_ms"], 2)}
        for r in run_rows
    ]
    fail_keys = ("fingerprint", "framework", "target", "location", "message", "seen_runs")
    data["top_recurring_failures"] = [
        {**{k: r[k] for k in fail_keys}, "total_occurrences": r["total_occ"]} for r in recurring
    ]
    return data


def _style(text: str, *codes: str, enabled: bool) -> str:
    return f"{''.join(codes)}{text}{_RESET}" if enabled and codes else text


def _one_line(text: str, width: int = 100) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= width else s[: width - 1] + "…"


def format_history_text(data: dict[str, Any], *, color: bool = False) -> str:
    s = data["summary"]
    out = [
        _style("ci-triage run history", _BOLD, enabled=color),
        f"DB: {data['db_path']}",
        f"Runs: {s['total_runs']}  passed: {s['passed_runs']}  failed: {s['failed_runs']}  "
        f"pass rate: {s['pass_rate'] * 100:.1f}%",
    ]
    if not data["runs"]:
        out.append("No runs recorded.")
        return "\n".join(out) + "\n"
    out += ["", "Recent runs:"]
    for r in data["runs"]:
        ok = r["status"] == "passed"
        mark = _style("PASS" if ok else "FAIL", _GREEN if ok else _RED, enabled=color)
        sha = (r["commit_sha"] or "-")[:8]
        out.append(
            f"  #{r['id']} {r['recorded_at']} {mark} branch={r['branch'] or '-'} "
            f"commit={sha} failures={r['unique_failures']}/{r['total_failures']} "
            f"source={r['source']}"
        )
    if data["top_recurring_failures"]:
        out += ["", _style("Top recurring failures:", _BOLD, enabled=color)]
        for f in data["top_recurring_failures"]:
            fp = _style(f["fingerprint"], _CYAN, enabled=color)
            where = f["location"] or f["target"]
            out.append(
                f"  {fp} seen in {f['seen_runs']} runs ({f['total_occurrences']}x) "
                f"[{f['framework']}] {where}"
            )
            out.append(_style(f"      {_one_line(f['message'])}", _DIM, enabled=color))
    return "\n".join(out) + "\n"


def format_history_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _md(text: Any) -> str:
    return _one_line(str(text), 120).replace("|", "\\|").replace("`", "'")


def format_history_markdown(data: dict[str, Any]) -> str:
    s = data["summary"]
    out = [
        "# ci-triage run history",
        "",
        f"- **Runs:** {s['total_runs']} (passed {s['passed_runs']}, failed {s['failed_runs']})",
        f"- **Pass rate:** {s['pass_rate'] * 100:.1f}%",
        "",
    ]
    if not data["runs"]:
        return "\n".join(out + ["_No runs recorded._"]) + "\n"
    out += ["## Recent runs", "",
            "| Run | Recorded (UTC) | Status | Branch | Commit | Failures (unique/total) | Source |",
            "|---|---|---|---|---|---|---|"]
    for r in data["runs"]:
        out.append(
            f"| {r['id']} | {r['recorded_at']} | {r['status']} | {_md(r['branch'] or '-')} | "
            f"`{(r['commit_sha'] or '-')[:8]}` | {r['unique_failures']}/{r['total_failures']} "
            f"| {_md(r['source'])} |"
        )
    if data["top_recurring_failures"]:
        out += ["", "## Top recurring failures", "",
                "| Fingerprint | Framework | Where | Runs | Occurrences | Message |",
                "|---|---|---|---|---|---|"]
        for f in data["top_recurring_failures"]:
            out.append(
                f"| `{f['fingerprint']}` | {_md(f['framework'])} | "
                f"{_md(f['location'] or f['target'])} | {f['seen_runs']} | "
                f"{f['total_occurrences']} | {_md(f['message'])} |"
            )
    return "\n".join(out) + "\n"


def format_history_report(data: dict[str, Any], *, fmt: str = "text", color: bool = False) -> str:
    if fmt == "json":
        return format_history_json(data)
    if fmt in ("markdown", "md"):
        return format_history_markdown(data)
    if fmt == "html":
        from ci_triage.formatters.html_history import format_history_html
        return format_history_html(data)
    if fmt == "text":
        return format_history_text(data, color=color)
    raise ValueError(f"unsupported history format: {fmt!r}")


__all__ = ["DEFAULT_HISTORY_DB", "format_history_json", "format_history_markdown",
           "format_history_report", "format_history_text", "query_history", "record_run"]
