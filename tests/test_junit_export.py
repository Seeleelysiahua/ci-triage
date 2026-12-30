"""Tests for JUnit XML export (`junit_fmt.py`) and `schemas/batch.v1.json`."""

from __future__ import annotations

import copy
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.batch import (
    BatchCluster,
    BatchLogResult,
    BatchReport,
    BatchSummary,
    analyze_batch,
)
from ci_triage.formatters.junit_fmt import (
    format_analysis_junit,
    format_batch_junit,
    sanitize_xml,
)
from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem, Location

try:
    from tests.test_json_schemas import (
        DRAFT_2020_12,
        _collect_refs,
        _resolve_ref,
        validate_json_schema,
    )
except ModuleNotFoundError:
    from test_json_schemas import (  # type: ignore[no-redef]
        DRAFT_2020_12,
        _collect_refs,
        _resolve_ref,
        validate_json_schema,
    )

REPO_ROOT = Path(__file__).resolve().parent.parent
BATCH_SCHEMA_PATH = REPO_ROOT / "schemas" / "batch.v1.json"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

_PYTEST_FAIL_LOG = """\
=================================== FAILURES ===================================
_________________________________ test_divide __________________________________

    def test_divide():
>       assert 1 / 0 == 1
E       ZeroDivisionError: division by zero

tests/test_math.py:14: ZeroDivisionError
=========================== short test summary info ============================
FAILED tests/test_math.py::test_divide - ZeroDivisionError: division by zero
"""

_PYTEST_PASS_LOG = """\
========================= test session starts ==========================
collected 2 items
tests/test_ok.py ..                                              [100%]
========================== 2 passed in 0.05s ===========================
"""


def _make_summary(
    *,
    total_failures: int = 1,
    unique_failures: int = 1,
    parse_time_ms: float = 12.5,
) -> AnalysisSummary:
    return AnalysisSummary(
        raw_lines=40,
        cleaned_lines=30,
        noise_lines_removed=10,
        total_failures=total_failures,
        unique_failures=unique_failures,
        parse_time_ms=parse_time_ms,
    )


# ---------------------------------------------------------------------------
# 1. XML control-char & special-char sanitization
# ---------------------------------------------------------------------------


def test_sanitize_xml_strips_illegal_control_chars_and_keeps_valid_whitespace() -> None:
    illegal = "".join(
        chr(c)
        for c in list(range(0x00, 0x09))
        + [0x0B, 0x0C]
        + list(range(0x0E, 0x20))
        + [0x7F, 0xFFFE, 0xFFFF]
    )
    raw = f"before{illegal}\t\n\rafter <>&\"'"
    cleaned = sanitize_xml(raw)
    assert cleaned == "before\t\n\rafter <>&\"'"
    assert sanitize_xml("") == ""


def test_analysis_junit_special_and_control_chars_round_trip() -> None:
    item = FailureItem(
        framework="pytest\x00<fw>",
        target="tests/test_xml.py::test_edge<1>&\"'\x07",
        message="expected <ok> & \"yes\" 'no'\x00\x07\x0b\x1f",
        location=Location(file="src/<app>&\"'\x00.py", line=42, function="run\x07"),
        error_type="AssertionError\x00<>",
        step="Run <tests> & verify\x07",
        command="pytest -k \"a & b\" 'c'\x00",
        context=["line1: <tag attr=\"v\"> & 'x'\x00\x07", "line2\tindented"],
    )
    report = AnalysisReport(
        source="ci/<run>&\"'\x00\x07.log",
        status="failed",
        frameworks=["pytest"],
        summary=_make_summary(),
        failures=[item],
    )

    xml_str = format_analysis_junit(report)
    assert xml_str.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')

    # Strictly parseable by stdlib ET.fromstring (both str and UTF-8 bytes)
    root = ET.fromstring(xml_str)
    ET.fromstring(xml_str.encode("utf-8"))

    assert root.tag == "testsuites"
    assert root.attrib["name"] == "ci-triage"
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "1"

    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib["name"] == "ci/<run>&\"'.log"

    tc = suite.find("testcase")
    assert tc is not None
    assert tc.attrib["classname"] == "pytest<fw>"
    assert tc.attrib["name"] == "tests/test_xml.py::test_edge<1>&\"'"
    assert tc.attrib["file"] == "src/<app>&\"'.py"
    assert tc.attrib["line"] == "42"

    fail = tc.find("failure")
    assert fail is not None
    assert fail.attrib["type"] == "AssertionError<>"
    assert fail.attrib["message"] == "expected <ok> & \"yes\" 'no'"
    assert fail.text is not None
    assert "\x00" not in fail.text
    assert "\x07" not in fail.text
    assert 'line1: <tag attr="v"> & \'x\'' in fail.text
    assert "line2\tindented" in fail.text
    assert "Step: Run <tests> & verify" in fail.text
    assert "Command: pytest -k \"a & b\" 'c'" in fail.text


# ---------------------------------------------------------------------------
# 2. AnalysisReport JUnit XML export (failing, passing, real fixture)
# ---------------------------------------------------------------------------


def test_analysis_junit_failing_report_structure_and_metadata() -> None:
    located = FailureItem(
        framework="pytest",
        target="tests/test_api.py::test_create",
        message="AssertionError: expected 201, got 500",
        location=Location(file="tests/test_api.py", line=88, column=9, function="test_create"),
        error_type="AssertionError",
        error_code="E500",
        step="Run unit tests",
        command="pytest tests/test_api.py",
        context=["> assert resp.status_code == 201", "E AssertionError: 500 != 201"],
        occurrences=3,
        related_targets=["tests/test_api.py::test_update"],
    )
    unlocated = FailureItem(
        framework="generic",
        target="Deploy step",
        message="Process completed with exit code 1",
        location=None,
        error_type=None,
        error_code=None,
    )
    report = AnalysisReport(
        source="ci-run.log",
        status="failed",
        frameworks=["pytest", "generic"],
        summary=_make_summary(total_failures=4, unique_failures=2, parse_time_ms=250.0),
        failures=[located, unlocated],
    )

    xml_str = format_analysis_junit(report)
    root = ET.fromstring(xml_str)

    assert root.attrib == {
        "name": "ci-triage",
        "tests": "2",
        "failures": "2",
        "time": "0.250",
    }

    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib == {
        "name": "ci-run.log",
        "tests": "2",
        "failures": "2",
        "time": "0.250",
    }

    cases = suite.findall("testcase")
    assert len(cases) == 2

    tc0 = cases[0]
    assert tc0.attrib == {
        "classname": "pytest",
        "name": "tests/test_api.py::test_create",
        "file": "tests/test_api.py",
        "line": "88",
    }
    f0 = tc0.find("failure")
    assert f0 is not None
    assert f0.attrib["type"] == "AssertionError"
    assert f0.attrib["message"] == "AssertionError: expected 201, got 500"
    assert f0.text is not None
    assert "Location: tests/test_api.py:88:9 (in test_create)" in f0.text
    assert "Step: Run unit tests" in f0.text
    assert "Command: pytest tests/test_api.py" in f0.text
    assert "Error code: E500" in f0.text
    assert "Occurrences: 3" in f0.text
    assert "Related targets: tests/test_api.py::test_update" in f0.text
    assert "> assert resp.status_code == 201" in f0.text

    tc1 = cases[1]
    assert tc1.attrib == {"classname": "generic", "name": "Deploy step"}
    assert "file" not in tc1.attrib
    assert "line" not in tc1.attrib
    f1 = tc1.find("failure")
    assert f1 is not None
    assert f1.attrib["type"] == "Failure"
    assert f1.attrib["message"] == "Process completed with exit code 1"
    assert f1.text == "Process completed with exit code 1"


def test_analysis_junit_passing_report() -> None:
    report = analyze_text(_PYTEST_PASS_LOG, source="passing.log")
    assert report.status == "passed"
    assert report.failures == []

    xml_str = format_analysis_junit(report)
    assert xml_str.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
    root = ET.fromstring(xml_str)

    assert root.attrib["name"] == "ci-triage"
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "0"

    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib["name"] == "passing.log"
    assert suite.attrib["tests"] == "1"
    assert suite.attrib["failures"] == "0"

    cases = suite.findall("testcase")
    assert len(cases) == 1
    assert cases[0].attrib == {"classname": "ci-triage", "name": "passing.log"}
    assert cases[0].find("failure") is None


def test_analysis_junit_real_fixture_round_trip() -> None:
    fixture = FIXTURES_DIR / "pytest" / "gha_multi_failure_noisy.log"
    report = analyze_text(fixture.read_bytes(), source=str(fixture))
    assert len(report.failures) >= 1

    xml_str = format_analysis_junit(report)
    root = ET.fromstring(xml_str)
    suite = root.find("testsuite")
    assert suite is not None
    assert int(root.attrib["tests"]) == len(report.failures)
    assert int(root.attrib["failures"]) == len(report.failures)
    assert len(suite.findall("testcase")) == len(report.failures)
    assert len(suite.findall("testcase/failure")) == len(report.failures)


# ---------------------------------------------------------------------------
# 3. BatchReport JUnit XML export
# ---------------------------------------------------------------------------


def test_batch_junit_mixed_clusters_and_passing_logs(tmp_path: Path) -> None:
    log_a = tmp_path / "py311.log"
    log_b = tmp_path / "py312.log"
    log_ok = tmp_path / "py313.log"
    log_a.write_text(_PYTEST_FAIL_LOG, encoding="utf-8")
    log_b.write_text(_PYTEST_FAIL_LOG, encoding="utf-8")
    log_ok.write_text(_PYTEST_PASS_LOG, encoding="utf-8")

    batch = analyze_batch([log_a, log_b, log_ok])
    assert batch.status == "failed"
    assert len(batch.clusters) == 1

    xml_str = format_batch_junit(batch)
    assert xml_str.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
    root = ET.fromstring(xml_str)

    assert root.tag == "testsuites"
    assert root.attrib["name"] == "ci-triage-batch"
    assert root.attrib["tests"] == "2"  # 1 failing cluster + 1 passing log
    assert root.attrib["failures"] == "1"

    suite = root.find("testsuite")
    assert suite is not None
    cases = suite.findall("testcase")
    assert len(cases) == 2

    failing_cases = [tc for tc in cases if tc.find("failure") is not None]
    passing_cases = [tc for tc in cases if tc.find("failure") is None]
    assert len(failing_cases) == 1
    assert len(passing_cases) == 1

    cluster = batch.clusters[0]
    fail_el = failing_cases[0].find("failure")
    assert fail_el is not None and fail_el.text is not None
    assert f"Fingerprint: {cluster.fingerprint}" in fail_el.text
    assert str(log_a) in fail_el.text
    assert str(log_b) in fail_el.text
    assert "Affected logs (2/3):" in fail_el.text

    assert passing_cases[0].attrib["classname"] == "ci-triage-batch"
    assert passing_cases[0].attrib["name"] == str(log_ok)


def test_batch_junit_all_passing_and_control_chars(tmp_path: Path) -> None:
    p1 = tmp_path / "ok1.log"
    p2 = tmp_path / "ok2.log"
    p1.write_text(_PYTEST_PASS_LOG, encoding="utf-8")
    p2.write_text(_PYTEST_PASS_LOG, encoding="utf-8")

    batch = analyze_batch([p1, p2])
    assert batch.status == "passed"

    xml_str = format_batch_junit(batch)
    root = ET.fromstring(xml_str)
    assert root.attrib["name"] == "ci-triage-batch"
    assert root.attrib["tests"] == "2"
    assert root.attrib["failures"] == "0"
    assert root.findall(".//failure") == []

    # Synthetic batch containing control chars and XML specials
    dirty_batch = BatchReport(
        summary=BatchSummary(
            total_logs=1,
            failed_logs=1,
            passed_logs=0,
            total_failures=1,
            unique_clusters=1,
            parse_time_ms=5.0,
        ),
        logs=[
            BatchLogResult(
                source="job<1>&\x00\x07.log",
                status="failed",
                frameworks=["pytest"],
                total_failures=1,
                unique_failures=1,
                parse_time_ms=5.0,
            )
        ],
        clusters=[
            BatchCluster(
                fingerprint="abcdef0123456789",
                item=FailureItem(
                    framework="pytest",
                    target="test_<x>&\x00",
                    message="boom <>&\"'\x07",
                ),
                affected_logs=["job<1>&\x00\x07.log"],
            )
        ],
    )
    dirty_xml = format_batch_junit(dirty_batch)
    dirty_root = ET.fromstring(dirty_xml)
    fail_node = dirty_root.find(".//failure")
    assert fail_node is not None and fail_node.text is not None
    assert "Fingerprint: abcdef0123456789" in fail_node.text
    assert "job<1>&.log" in fail_node.text
    assert "\x00" not in dirty_xml
    assert "\x07" not in dirty_xml


def test_batch_junit_empty_report_fallback() -> None:
    empty_batch = BatchReport(
        summary=BatchSummary(
            total_logs=0,
            failed_logs=0,
            passed_logs=0,
            total_failures=0,
            unique_clusters=0,
            parse_time_ms=0.0,
        ),
        logs=[],
        clusters=[],
    )
    root = ET.fromstring(format_batch_junit(empty_batch))
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "0"
    assert len(root.findall(".//testcase")) == 1
    assert root.findall(".//failure") == []


# ---------------------------------------------------------------------------
# 4. schemas/batch.v1.json Draft 2020-12 contract tests
# ---------------------------------------------------------------------------


def test_batch_schema_meta_integrity() -> None:
    assert BATCH_SCHEMA_PATH.is_file()
    schema = json.loads(BATCH_SCHEMA_PATH.read_text(encoding="utf-8"))

    assert schema["$schema"] == DRAFT_2020_12
    assert schema["$id"].endswith("/batch.v1.json")
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema_version"]["const"] == "1.0"
    assert schema["properties"]["command"]["const"] == "batch"

    refs = _collect_refs(schema)
    assert refs
    for ref in refs:
        resolved = _resolve_ref(ref, schema)
        assert isinstance(resolved, dict)
        assert resolved.get("additionalProperties") is False


def test_batch_report_to_dict_validates_against_batch_schema(tmp_path: Path) -> None:
    schema = json.loads(BATCH_SCHEMA_PATH.read_text(encoding="utf-8"))

    # Failed batch with located failure + unlocated failure + passing log
    fail_located = tmp_path / "fail_located.log"
    fail_unlocated = tmp_path / "fail_unlocated.log"
    pass_log = tmp_path / "pass.log"
    fail_located.write_text(_PYTEST_FAIL_LOG, encoding="utf-8")
    fail_unlocated.write_text(
        "##[group]Deploy\n##[error]Process completed with exit code 1.\n##[endgroup]\n",
        encoding="utf-8",
    )
    pass_log.write_text(_PYTEST_PASS_LOG, encoding="utf-8")

    failed_batch = analyze_batch([fail_located, fail_unlocated, pass_log])
    failed_payload = failed_batch.to_dict()
    assert failed_payload["status"] == "failed"
    assert any(c["location"] is not None for c in failed_payload["clusters"])
    assert any(c["location"] is None for c in failed_payload["clusters"])
    assert validate_json_schema(failed_payload, schema) == []

    # Passing batch (0 clusters)
    passed_batch = analyze_batch([pass_log])
    passed_payload = passed_batch.to_dict()
    assert passed_payload["status"] == "passed"
    assert passed_payload["clusters"] == []
    assert validate_json_schema(passed_payload, schema) == []

    # Negative checks: schema rejects contract violations
    bad_cmd = copy.deepcopy(failed_payload)
    bad_cmd["command"] = "analyze"
    assert any("const" in e for e in validate_json_schema(bad_cmd, schema))

    bad_fp = copy.deepcopy(failed_payload)
    bad_fp["clusters"][0]["fingerprint"] = "NOT-HEX"
    assert any("pattern" in e for e in validate_json_schema(bad_fp, schema))

    extra_prop = copy.deepcopy(failed_payload)
    extra_prop["extra"] = True
    assert any("unexpected additional property" in e for e in validate_json_schema(extra_prop, schema))

    bad_affected = copy.deepcopy(failed_payload)
    bad_affected["clusters"][0]["affected_logs"] = []
    bad_affected["clusters"][0]["affected_count"] = 0
    errs = validate_json_schema(bad_affected, schema)
    assert any("minItems" in e for e in errs)
    assert any("minimum" in e for e in errs)
