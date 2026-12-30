"""Tests for ci_triage.history (SQLite run history and recurring failures)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from ci_triage.history import (
    DEFAULT_HISTORY_DB,
    format_history_json,
    format_history_markdown,
    format_history_report,
    format_history_text,
    query_history,
    record_run,
)
from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem, Location


def _item(target: str = "tests/test_a.py::test_x", message: str = "AssertionError: boom",
          line: int = 10, occurrences: int = 1) -> FailureItem:
    return FailureItem(
        framework="pytest", target=target, message=message,
        location=Location(file="src/app.py", line=line), error_type="AssertionError",
        occurrences=occurrences,
    )


def _report(failures: list[FailureItem] | None = None, source: str = "ci.log") -> AnalysisReport:
    failures = failures or []
    total = sum(f.occurrences for f in failures)
    return AnalysisReport(
        source=source,
        status="failed" if failures else "passed",
        frameworks=["pytest"] if failures else [],
        summary=AnalysisSummary(
            raw_lines=10, cleaned_lines=8, noise_lines_removed=2,
            total_failures=total, unique_failures=len(failures), parse_time_ms=1.234,
        ),
        failures=failures,
    )


def test_default_db_path():
    assert DEFAULT_HISTORY_DB.parts == (".ci-triage", "history.db")


def test_record_passing_and_failing_runs(tmp_path):
    db = tmp_path / "nested" / "dir" / "h.db"  # parent dirs are auto-created
    r1 = record_run(_report(), db_path=db, branch="main", commit_sha="abc1234567")
    r2 = record_run(_report([_item(), _item(target="t2", line=20)]), db_path=db, branch="main")
    assert (r1, r2) == (1, 2)
    data = query_history(db_path=db)
    assert data["schema_version"] == "1.0"
    assert data["command"] == "history"
    assert data["db_path"] == str(db)
    assert data["summary"] == {
        "total_runs": 2, "passed_runs": 1, "failed_runs": 1, "pass_rate": 0.5,
    }
    newest, oldest = data["runs"]  # newest first
    assert (newest["id"], newest["status"], newest["unique_failures"]) == (2, "failed", 2)
    assert newest["frameworks"] == ["pytest"] and newest["commit_sha"] is None
    assert oldest["status"] == "passed" and oldest["commit_sha"] == "abc1234567"
    assert oldest["recorded_at"].endswith("+00:00")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM run_failures").fetchone()[0] == 2
        row = conn.execute("SELECT location, fingerprint FROM run_failures").fetchone()
        assert row[0] == "src/app.py:10" and len(row[1]) == 16


def test_record_run_is_atomic(tmp_path):
    db = tmp_path / "h.db"
    record_run(_report(), db_path=db)
    bad = _report([_item()])
    bad.failures[0].target = None  # violates NOT NULL on run_failures.target
    with pytest.raises(sqlite3.IntegrityError):
        record_run(bad, db_path=db)
    assert query_history(db_path=db)["summary"]["total_runs"] == 1  # run row rolled back


def test_branch_filter_and_limit(tmp_path):
    db = tmp_path / "h.db"
    for i in range(3):
        record_run(_report([_item()]), db_path=db, branch="main")
    record_run(_report(), db_path=db, branch="feature")
    assert query_history(db_path=db)["summary"]["total_runs"] == 4
    feat = query_history(db_path=db, branch="feature")
    assert feat["summary"] == {
        "total_runs": 1, "passed_runs": 1, "failed_runs": 0, "pass_rate": 1.0,
    }
    assert [r["branch"] for r in feat["runs"]] == ["feature"]
    assert feat["top_recurring_failures"] == []
    main = query_history(db_path=db, branch="main", limit=2)
    assert main["summary"]["total_runs"] == 3  # summary covers all matching runs
    assert [r["id"] for r in main["runs"]] == [3, 2]
    assert query_history(db_path=db, branch="nope")["runs"] == []


def test_top_recurring_aggregation(tmp_path):
    db = tmp_path / "h.db"
    flaky = _item(message="Timeout at 0x7f1234567890", occurrences=2)
    flaky2 = _item(message="Timeout at 0xdeadbeef01", occurrences=3)  # same fingerprint
    once = _item(target="only_once", message="unique", line=99)
    record_run(_report([flaky, once]), db_path=db, branch="main")
    record_run(_report([flaky2]), db_path=db, branch="dev")
    record_run(_report(), db_path=db, branch="main")
    data = query_history(db_path=db)
    top = data["top_recurring_failures"]
    assert len(top) == 1  # single-run failures are not "recurring"
    assert top[0]["seen_runs"] == 2 and top[0]["total_occurrences"] == 5
    assert top[0]["location"] == "src/app.py:10" and top[0]["framework"] == "pytest"
    assert set(top[0]) == {"fingerprint", "framework", "target", "location",
                           "message", "seen_runs", "total_occurrences"}
    assert query_history(db_path=db, branch="main")["top_recurring_failures"] == []


def test_top_recurring_ordering(tmp_path):
    db = tmp_path / "h.db"
    a, b = _item(target="a", message="A", line=1), _item(target="b", message="B", line=2)
    record_run(_report([a, b]), db_path=db)
    record_run(_report([a, b]), db_path=db)
    record_run(_report([a]), db_path=db)
    top = query_history(db_path=db)["top_recurring_failures"]
    assert [(t["message"], t["seen_runs"]) for t in top] == [("A", 3), ("B", 2)]


def test_missing_db_does_not_crash_or_create(tmp_path):
    db = tmp_path / "absent" / "h.db"
    data = query_history(db_path=db)
    assert data["summary"] == {
        "total_runs": 0, "passed_runs": 0, "failed_runs": 0, "pass_rate": 0.0,
    }
    assert data["runs"] == [] and data["top_recurring_failures"] == []
    assert not db.exists() and not db.parent.exists()
    assert "No runs recorded" in format_history_text(data)
    assert "No runs recorded" in format_history_markdown(data)


def test_empty_and_garbage_db(tmp_path):
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()  # valid file, no tables
    assert query_history(db_path=empty)["summary"]["total_runs"] == 0
    junk = tmp_path / "junk.db"
    junk.write_text("this is not sqlite" * 50)
    assert query_history(db_path=junk)["runs"] == []


@pytest.fixture
def populated(tmp_path):
    db = tmp_path / "h.db"
    f = _item(message="Pipe | and `tick` failure")
    record_run(_report([f]), db_path=db, branch="main", commit_sha="deadbeefcafe")
    record_run(_report([f]), db_path=db, branch="main", commit_sha="0123456789ab")
    record_run(_report(), db_path=db, branch="main")
    return query_history(db_path=db)


def test_format_text(populated):
    out = format_history_text(populated)
    assert "\x1b[" not in out
    assert "Runs: 3  passed: 1  failed: 2  pass rate: 33.3%" in out
    assert "PASS" in out and "FAIL" in out and "commit=deadbeef" in out
    assert "Top recurring failures:" in out and "seen in 2 runs" in out
    colored = format_history_text(populated, color=True)
    assert "\x1b[31mFAIL" in colored and "\x1b[32mPASS" in colored


def test_format_json(populated):
    out = format_history_json(populated)
    assert json.loads(out) == populated
    assert out.endswith("\n")


def test_format_markdown(populated):
    out = format_history_markdown(populated)
    assert out.startswith("# ci-triage run history")
    assert "**Pass rate:** 33.3%" in out
    assert "## Recent runs" in out and "## Top recurring failures" in out
    assert "`deadbeef`" in out
    assert "Pipe \\| and 'tick' failure" in out  # table-safe escaping


def test_format_report_dispatch(populated):
    assert format_history_report(populated) == format_history_text(populated)
    assert format_history_report(populated, fmt="json") == format_history_json(populated)
    assert format_history_report(populated, fmt="markdown") == format_history_markdown(populated)
    assert format_history_report(populated, fmt="text", color=True) == format_history_text(
        populated, color=True)
    with pytest.raises(ValueError):
        format_history_report(populated, fmt="xml")
