"""Tests for multi-log batch triage aggregation (`ci_triage.batch`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ci_triage.batch import (
    BatchCluster,
    BatchLogResult,
    BatchReport,
    BatchSummary,
    analyze_batch,
    discover_log_files,
    format_batch_json,
    format_batch_markdown,
    format_batch_report,
    format_batch_text,
)
from ci_triage.config import CustomRule


def _make_pytest_fail_log(
    *,
    test_name: str = "test_token_refresh",
    file_path: str = "tests/test_auth.py",
    line_no: int = 42,
    message: str = "assert 401 == 200",
    addr: str = "0x7f1000000001",
    extra_failure: bool = False,
) -> str:
    blocks = [
        "============================= test session starts ==============================",
        "platform linux -- Python 3.12.2, pytest-8.2.0",
        "collected 5 items",
        "",
        f"{file_path}::{test_name} FAILED                                       [ 20%]",
        f"{file_path}::test_health PASSED                                       [ 40%]",
        "",
        "=================================== FAILURES ===================================",
        f"______________________________ {test_name} ______________________________",
        "",
        "    def test_token_refresh():",
        f"        client = AuthClient()  # <AuthClient at {addr}>",
        "        resp = client.refresh()",
        f">       assert resp.status == 200",
        f"E       AssertionError: {message} (obj at {addr})",
        "",
        f"{file_path}:{line_no}: AssertionError",
    ]
    if extra_failure:
        blocks.extend(
            [
                "______________________________ test_py313_only ______________________________",
                "",
                "    def test_py313_only():",
                ">       assert sys.version_info < (3, 13)",
                "E       AssertionError: unsupported python 3.13",
                "",
                "tests/test_compat.py:18: AssertionError",
            ]
        )
    failed_n = 2 if extra_failure else 1
    blocks.extend(
        [
            "=========================== short test summary info ============================",
            f"FAILED {file_path}::{test_name} - AssertionError: {message} (obj at {addr})",
        ]
    )
    if extra_failure:
        blocks.append(
            "FAILED tests/test_compat.py::test_py313_only - AssertionError: unsupported python 3.13"
        )
    blocks.append(f"========================= {failed_n} failed, 4 passed in 0.45s =========================")
    return "\n".join(blocks) + "\n"


def _make_pytest_pass_log() -> str:
    return "\n".join(
        [
            "============================= test session starts ==============================",
            "platform linux -- Python 3.12.2, pytest-8.2.0",
            "collected 5 items",
            "",
            "tests/test_auth.py::test_token_refresh PASSED                            [ 50%]",
            "tests/test_auth.py::test_health PASSED                                   [100%]",
            "",
            "============================== 5 passed in 0.21s ===============================",
        ]
    ) + "\n"


# ---------------------------------------------------------------------------
# Discovery tests
# ---------------------------------------------------------------------------


def test_discover_log_files_directory_glob_and_dedupe(tmp_path: Path) -> None:
    logs_dir = tmp_path / "matrix"
    nested = logs_dir / "ubuntu"
    ignored_git = logs_dir / ".git"
    nested.mkdir(parents=True)
    ignored_git.mkdir(parents=True)

    f1 = logs_dir / "python-3.11.log"
    f2 = logs_dir / "python-3.12.txt"
    f3 = nested / "python-3.13.log"
    ignored_ext = logs_dir / "notes.md"
    ignored_json = logs_dir / "summary.json"
    ignored_in_git = ignored_git / "internal.log"
    extra_out = tmp_path / "custom.out"

    for p in (f1, f2, f3, ignored_ext, ignored_json, ignored_in_git, extra_out):
        p.write_text("ok\n", encoding="utf-8")

    # Mix directory, overlapping explicit file, and overlapping glob in reversed order
    discovered = discover_log_files(
        [
            str(tmp_path / "*.out"),
            f2,
            logs_dir,
            str(logs_dir / "*.log"),
        ]
    )

    resolved = [p.resolve() for p in discovered]
    expected = sorted(
        [f1.resolve(), f2.resolve(), f3.resolve(), extra_out.resolve()],
        key=lambda p: p.as_posix(),
    )
    assert resolved == expected
    # Deterministic regardless of input order
    discovered_rev = discover_log_files([logs_dir, extra_out])
    assert [p.resolve() for p in discovered_rev] == expected


def test_discover_log_files_errors(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    # Non-log file inside directory should still count as empty for log discovery
    (empty_dir / "README.md").write_text("# nothing here\n", encoding="utf-8")

    with pytest.raises(ValueError, match="No log files"):
        discover_log_files([empty_dir])

    with pytest.raises(ValueError, match="No log files"):
        discover_log_files([])

    with pytest.raises(ValueError, match="No log files"):
        discover_log_files([str(tmp_path / "nomatch-*.log")])

    with pytest.raises(FileNotFoundError, match="Log path not found"):
        discover_log_files([tmp_path / "does-not-exist.log"])

    with pytest.raises(ValueError, match="Empty log target"):
        discover_log_files(["   "])


# ---------------------------------------------------------------------------
# Cross-job deduplication & mixed matrix tests
# ---------------------------------------------------------------------------


def test_analyze_batch_collapses_identical_matrix_failures(tmp_path: Path) -> None:
    matrix_dir = tmp_path / "matrix"
    matrix_dir.mkdir()

    # Same root cause across 3 Python versions, with different volatile hex addresses
    (matrix_dir / "python-3.11.log").write_text(
        _make_pytest_fail_log(addr="0x7f1111111111"), encoding="utf-8"
    )
    (matrix_dir / "python-3.12.log").write_text(
        _make_pytest_fail_log(addr="0x7f2222222222"), encoding="utf-8"
    )
    (matrix_dir / "python-3.13.log").write_text(
        _make_pytest_fail_log(addr="0x7f3333333333", extra_failure=True),
        encoding="utf-8",
    )

    report = analyze_batch([matrix_dir])

    assert isinstance(report, BatchReport)
    assert isinstance(report.summary, BatchSummary)
    assert report.status == "failed"
    assert report.summary.total_logs == 3
    assert report.summary.failed_logs == 3
    assert report.summary.passed_logs == 0
    assert report.summary.total_failures == 4
    assert report.summary.unique_clusters == 2
    assert len(report.logs) == 3
    assert all(isinstance(entry, BatchLogResult) for entry in report.logs)
    assert len(report.clusters) == 2
    assert all(isinstance(c, BatchCluster) for c in report.clusters)

    # First cluster must be the systemic 3/3 failure
    top_cluster = report.clusters[0]
    assert len(top_cluster.fingerprint) == 16
    assert len(top_cluster.affected_logs) == 3
    assert [Path(src).name for src in top_cluster.affected_logs] == [
        "python-3.11.log",
        "python-3.12.log",
        "python-3.13.log",
    ]
    assert top_cluster.item.occurrences == 3
    assert "test_token_refresh" in top_cluster.item.target

    # Second cluster is the 1/3 Python 3.13-only failure
    second_cluster = report.clusters[1]
    assert len(second_cluster.affected_logs) == 1
    assert Path(second_cluster.affected_logs[0]).name == "python-3.13.log"
    assert "test_py313_only" in second_cluster.item.target


def test_analyze_batch_mixed_passing_and_failing_logs(tmp_path: Path) -> None:
    (tmp_path / "linux-py311.log").write_text(_make_pytest_pass_log(), encoding="utf-8")
    (tmp_path / "linux-py312.log").write_text(_make_pytest_fail_log(), encoding="utf-8")
    (tmp_path / "macos-py312.txt").write_text(_make_pytest_pass_log(), encoding="utf-8")

    report = analyze_batch([tmp_path])

    assert report.status == "failed"
    assert report.summary.total_logs == 3
    assert report.summary.failed_logs == 1
    assert report.summary.passed_logs == 2
    assert report.summary.total_failures == 1
    assert report.summary.unique_clusters == 1

    statuses = {Path(r.source).name: r.status for r in report.logs}
    assert statuses == {
        "linux-py311.log": "passed",
        "linux-py312.log": "failed",
        "macos-py312.txt": "passed",
    }
    assert [Path(src).name for src in report.clusters[0].affected_logs] == [
        "linux-py312.log"
    ]


def test_analyze_batch_all_passing_logs(tmp_path: Path) -> None:
    (tmp_path / "job-a.log").write_text(_make_pytest_pass_log(), encoding="utf-8")
    (tmp_path / "job-b.log").write_text(_make_pytest_pass_log(), encoding="utf-8")

    report = analyze_batch([tmp_path])

    assert report.status == "passed"
    assert report.summary.total_logs == 2
    assert report.summary.failed_logs == 0
    assert report.summary.passed_logs == 2
    assert report.summary.total_failures == 0
    assert report.summary.unique_clusters == 0
    assert report.clusters == []

    text_out = format_batch_text(report)
    assert "PASSED (2/2 logs)" in text_out
    assert "All 2 log(s) passed" in text_out

    md_out = format_batch_markdown(report)
    assert "All 2 Logs Passed" in md_out
    assert "All logs passed" in md_out


def test_analyze_batch_options_max_failures_ignore_and_custom_rules(
    tmp_path: Path,
) -> None:
    log_a = tmp_path / "a.log"
    log_b = tmp_path / "b.log"
    log_a.write_text(_make_pytest_fail_log(extra_failure=True), encoding="utf-8")
    log_b.write_text("DEPLOY_ERR [svc/api.py:99]: database unreachable\n", encoding="utf-8")

    # Test max_failures truncation preserves summary.unique_clusters
    truncated = analyze_batch([log_a], max_failures=1)
    assert truncated.summary.unique_clusters == 2
    assert len(truncated.clusters) == 1

    # Test ignore_patterns filters out matching failures
    filtered = analyze_batch([log_a], ignore_patterns=["unsupported python 3.13"])
    assert filtered.summary.unique_clusters == 1
    assert "test_token_refresh" in filtered.clusters[0].item.target

    # Test custom_rules works across batch logs
    rule = CustomRule(
        name="deploy-err",
        pattern=r"DEPLOY_ERR \[(?P<file>[^:]+):(?P<line>\d+)\]: (?P<msg>.+)",
        error_type="DeployError",
    )
    custom_report = analyze_batch([log_b], custom_rules=[rule])
    assert custom_report.summary.failed_logs == 1
    assert custom_report.summary.unique_clusters == 1
    assert custom_report.clusters[0].item.error_type == "DeployError"
    assert custom_report.clusters[0].item.message == "database unreachable"
    assert custom_report.clusters[0].item.location is not None
    assert custom_report.clusters[0].item.location.file == "svc/api.py"
    assert custom_report.clusters[0].item.location.line == 99

    # Parameter validation
    with pytest.raises(ValueError, match="max_failures"):
        analyze_batch([log_a], max_failures=-1)
    with pytest.raises(ValueError, match="max_context"):
        analyze_batch([log_a], max_context=-1)


# ---------------------------------------------------------------------------
# Formatter tests (text, json, markdown, dispatcher)
# ---------------------------------------------------------------------------


def test_format_batch_text_json_and_markdown(tmp_path: Path) -> None:
    (tmp_path / "python-3.11.log").write_text(
        _make_pytest_fail_log(message="assert '<script>alert(1)</script>' == 'ok'"),
        encoding="utf-8",
    )
    (tmp_path / "python-3.12.log").write_text(
        _make_pytest_fail_log(message="assert '<script>alert(1)</script>' == 'ok'"),
        encoding="utf-8",
    )
    (tmp_path / "python-3.13.log").write_text(_make_pytest_pass_log(), encoding="utf-8")

    report = analyze_batch([str(tmp_path / "python-*.log")])

    # 1. Text format (plain + colored)
    text_plain = format_batch_report(report, fmt="text", color=False)
    assert "\x1b[" not in text_plain
    assert "ci-triage batch" in text_plain
    assert "FAILED (2/3 logs)" in text_plain
    assert "2 total -> 1 unique cluster(s)" in text_plain
    assert "[2/3 logs]" in text_plain
    assert "python-3.11.log" in text_plain
    assert "python-3.12.log" in text_plain
    assert "python-3.13.log" in text_plain

    text_color = format_batch_text(report, color=True)
    assert "\x1b[" in text_color

    # 2. JSON format
    json_str = format_batch_report(report, fmt="json")
    assert json_str == format_batch_json(report)
    payload = json.loads(json_str)
    assert payload["schema_version"] == "1.0"
    assert payload["command"] == "batch"
    assert payload["status"] == "failed"
    assert payload["summary"]["total_logs"] == 3
    assert payload["summary"]["failed_logs"] == 2
    assert payload["summary"]["passed_logs"] == 1
    assert payload["summary"]["total_failures"] == 2
    assert payload["summary"]["unique_clusters"] == 1
    assert len(payload["logs"]) == 3
    assert len(payload["clusters"]) == 1
    cluster_json = payload["clusters"][0]
    assert len(cluster_json["fingerprint"]) == 16
    assert cluster_json["affected_count"] == 2
    assert [Path(p).name for p in cluster_json["affected_logs"]] == [
        "python-3.11.log",
        "python-3.12.log",
    ]

    # 3. Markdown format
    md_out = format_batch_report(report, fmt="markdown")
    assert md_out == format_batch_markdown(report)
    assert "### CI Batch Triage — ❌ 2/3 Logs Failed" in md_out
    assert "#### Matrix Logs" in md_out
    assert "#### Root Cause Clusters (1)" in md_out
    assert "**2/3**" in md_out
    assert "<details>" in md_out
    assert "python-3.11.log" in md_out
    assert "python-3.12.log" in md_out
    # HTML tags in error message must be escaped outside code blocks
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in md_out

    # 4. Unsupported format raises ValueError
    with pytest.raises(ValueError, match="Unsupported format"):
        format_batch_report(report, fmt="xml")
