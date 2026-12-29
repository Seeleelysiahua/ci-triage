"""Unit tests for the SARIF 2.1.0 output formatter."""

from __future__ import annotations

import json

import ci_triage
from ci_triage.formatters.sarif import (
    SARIF_SCHEMA,
    SARIF_VERSION,
    TOOL_INFO_URI,
    TOOL_NAME,
    format_analysis_sarif,
)
from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem, Location


def _make_report(
    failures: list[FailureItem],
    *,
    source: str = "ci.log",
    frameworks: list[str] | None = None,
) -> AnalysisReport:
    fws = frameworks if frameworks is not None else sorted({f.framework for f in failures})
    total = sum(f.occurrences for f in failures)
    summary = AnalysisSummary(
        raw_lines=200,
        cleaned_lines=120,
        noise_lines_removed=80,
        total_failures=total,
        unique_failures=len(failures),
        parse_time_ms=4.2,
    )
    return AnalysisReport(
        source=source,
        status="failed" if failures else "passed",
        frameworks=fws,
        summary=summary,
        failures=failures,
    )


def test_sarif_schema_metadata_and_properties() -> None:
    item = FailureItem(
        framework="tsc",
        target="src/index.ts",
        message="Type 'string' is not assignable to type 'number'.",
        location=Location(file="src/index.ts", line=14, column=5, function="parsePort"),
        error_code="TS2322",
        step="Typecheck",
        command="npx tsc --noEmit",
        context=["14 | const port: number = '8080';"],
        occurrences=3,
        related_targets=["src/config.ts"],
    )
    report = _make_report([item], source="gha://run/999")
    raw1 = format_analysis_sarif(report)
    raw2 = format_analysis_sarif(report)
    assert raw1 == raw2  # deterministic output and fingerprints

    doc = json.loads(raw1)
    assert doc["$schema"] == SARIF_SCHEMA
    assert doc["version"] == SARIF_VERSION
    assert len(doc["runs"]) == 1

    run = doc["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == TOOL_NAME
    assert driver["informationUri"] == TOOL_INFO_URI
    assert driver["version"] == ci_triage.__version__
    assert len(driver["rules"]) == 1
    assert driver["rules"][0]["id"] == "tsc/TS2322"

    res = run["results"][0]
    assert res["ruleId"] == "tsc/TS2322"
    assert res["ruleIndex"] == 0
    assert res["level"] == "error"
    assert "TS2322" in res["message"]["text"]
    assert res["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "src/index.ts"},
        "region": {"startLine": 14, "startColumn": 5},
    }
    assert res["locations"][0]["logicalLocations"] == [
        {"name": "parsePort", "kind": "function"}
    ]
    assert len(res["partialFingerprints"]["primaryLocationLineHash"]) == 64
    assert res["properties"] == {
        "framework": "tsc",
        "target": "src/index.ts",
        "step": "Typecheck",
        "command": "npx tsc --noEmit",
        "occurrences": 3,
        "context": ["14 | const port: number = '8080';"],
        "relatedTargets": ["src/config.ts"],
    }


def test_sarif_rule_deduplication_and_rule_index() -> None:
    failures = [
        FailureItem(
            framework="tsc",
            target="a.ts",
            message="Bad type A",
            location=Location(file="a.ts", line=10),
            error_code="TS2322",
        ),
        FailureItem(
            framework="pytest",
            target="tests/test_a.py::test_one",
            message="assert 1 == 2",
            location=Location(file="tests/test_a.py", line=7),
            error_type="AssertionError",
        ),
        FailureItem(
            framework="tsc",
            target="b.ts",
            message="Bad type B",
            location=Location(file="b.ts", line=20),
            error_code="TS2322",
        ),
        FailureItem(
            framework="generic",
            target="build",
            message="Command exited with code 1",
        ),
    ]
    doc = json.loads(format_analysis_sarif(_make_report(failures)))
    run = doc["runs"][0]
    rules = run["tool"]["driver"]["rules"]
    results = run["results"]

    assert [r["id"] for r in rules] == [
        "tsc/TS2322",
        "pytest/AssertionError",
        "generic/failure",
    ]
    assert [(r["ruleId"], r["ruleIndex"]) for r in results] == [
        ("tsc/TS2322", 0),
        ("pytest/AssertionError", 1),
        ("tsc/TS2322", 0),
        ("generic/failure", 2),
    ]
    for res in results:
        assert rules[res["ruleIndex"]]["id"] == res["ruleId"]


def test_sarif_locations_regions_windows_paths_and_fallbacks() -> None:
    failures = [
        FailureItem(
            framework="dotnet",
            target="Program.cs",
            message="Missing symbol",
            location=Location(file=r"C:\Users\ci\repo\src\Program.cs", line=12, column=0),
            error_code="CS0103",
        ),
        FailureItem(
            framework="eslint",
            target="App.tsx",
            message="Unused var",
            location=Location(file=r".\src\components\App.tsx", line=None, column=9),
            error_code="no-unused-vars",
        ),
        FailureItem(
            framework="cargo",
            target="main.rs",
            message="Borrow error",
            location=Location(file=r"\\?\C:\repo\src\main.rs", line=0, column=4),
            error_code="E0502",
        ),
        FailureItem(
            framework="terraform",
            target="aws_s3_bucket.logs",
            message="Invalid bucket name",
            location=None,
            raw_line_start=88,
        ),
        FailureItem(
            framework="generic",
            target="step",
            message="Empty file path fallback",
            location=Location(file="   ", line=5, column=2),
        ),
    ]
    doc = json.loads(format_analysis_sarif(_make_report(failures, source=r"logs\build.log")))
    locs = [r["locations"][0]["physicalLocation"] for r in doc["runs"][0]["results"]]

    # Positive line, zero column -> startLine only, Windows drive path normalized
    assert locs[0] == {
        "artifactLocation": {"uri": "C:/Users/ci/repo/src/Program.cs"},
        "region": {"startLine": 12},
    }
    # Missing startLine with column -> region omitted, leading .\ stripped
    assert locs[1] == {"artifactLocation": {"uri": "src/components/App.tsx"}}
    # Non-positive startLine=0 with column -> region omitted, \\?\ stripped
    assert locs[2] == {"artifactLocation": {"uri": "C:/repo/src/main.rs"}}
    # Missing location -> falls back to normalized report.source + raw_line_start
    assert locs[3] == {
        "artifactLocation": {"uri": "logs/build.log"},
        "region": {"startLine": 88},
    }
    # Blank location.file -> falls back to normalized report.source without invalid region
    assert locs[4] == {"artifactLocation": {"uri": "logs/build.log"}}
    for loc in locs:
        assert "\\" not in loc["artifactLocation"]["uri"]

    # Stdin pseudo-source falls back cleanly to "ci.log"
    stdin_doc = json.loads(
        format_analysis_sarif(_make_report([failures[4]], source="<stdin>"))
    )
    assert (
        stdin_doc["runs"][0]["results"][0]["locations"][0]["physicalLocation"]
        == {"artifactLocation": {"uri": "ci.log"}}
    )


def test_sarif_passing_log_and_multiple_frameworks() -> None:
    passing_doc = json.loads(
        format_analysis_sarif(_make_report([], source="pass.log", frameworks=["pytest"]))
    )
    assert passing_doc["$schema"] == SARIF_SCHEMA
    assert passing_doc["version"] == SARIF_VERSION
    assert passing_doc["runs"][0]["tool"]["driver"]["rules"] == []
    assert passing_doc["runs"][0]["results"] == []
    assert passing_doc["runs"][0]["properties"]["status"] == "passed"

    multi_failures = [
        FailureItem(
            framework="pytest",
            target="tests/test_api.py::test_auth",
            message="AssertionError: 401 != 200",
            location=Location(file="tests/test_api.py", line=31),
            error_type="AssertionError",
        ),
        FailureItem(
            framework="swift",
            target="Sources/App/Router.swift",
            message="cannot find 'Route' in scope",
            location=Location(file="Sources/App/Router.swift", line=9, column=15),
            error_type="CompileError",
        ),
        FailureItem(
            framework="terraform",
            target="main.tf",
            message="Missing required argument",
            location=Location(file="infra/main.tf", line=22),
            error_type="Error",
        ),
    ]
    multi_doc = json.loads(
        format_analysis_sarif(
            _make_report(multi_failures, frameworks=["pytest", "swift", "terraform"])
        )
    )
    run = multi_doc["runs"][0]
    assert run["properties"]["frameworks"] == ["pytest", "swift", "terraform"]
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == [
        "pytest/AssertionError",
        "swift/CompileError",
        "terraform/Error",
    ]
    assert len(run["results"]) == 3
    assert [r["properties"]["framework"] for r in run["results"]] == [
        "pytest",
        "swift",
        "terraform",
    ]
