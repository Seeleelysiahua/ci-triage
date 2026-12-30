"""Contract tests for `schemas/history.v1.json` and `schemas/parsers.v1.json`."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_json_schemas import (  # tests/ is on sys.path (rootdir-less test modules)
    _collect_refs,
    _resolve_ref,
    validate_json_schema,
)

from ci_triage.cli import EXIT_OK, main
from ci_triage.config import CustomRule, TriageConfig
from ci_triage.history import format_history_json, query_history, record_run
from ci_triage.introspect import format_parsers_json, list_parsers_data
from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem, Location

SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"


def _schema(name: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / name
    assert path.is_file(), f"Missing schema file: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def _item(target: str = "tests/test_a.py::test_x", message: str = "AssertionError: boom",
          line: int = 10, occurrences: int = 1, located: bool = True) -> FailureItem:
    return FailureItem(
        framework="pytest", target=target, message=message,
        location=Location(file="src/app.py", line=line) if located else None,
        error_type="AssertionError", occurrences=occurrences,
    )


def _report(failures: list[FailureItem] | None = None) -> AnalysisReport:
    failures = failures or []
    return AnalysisReport(
        source="ci.log",
        status="failed" if failures else "passed",
        frameworks=["pytest"] if failures else [],
        summary=AnalysisSummary(
            raw_lines=10, cleaned_lines=8, noise_lines_removed=2,
            total_failures=sum(f.occurrences for f in failures),
            unique_failures=len(failures), parse_time_ms=1.234,
        ),
        failures=failures,
    )


def _history_payload(db: Path, **kwargs: Any) -> dict[str, Any]:
    return json.loads(format_history_json(query_history(db_path=db, **kwargs)))


@pytest.fixture(scope="module")
def history_schema() -> dict[str, Any]:
    return _schema("history.v1.json")


@pytest.fixture(scope="module")
def parsers_schema() -> dict[str, Any]:
    return _schema("parsers.v1.json")


@pytest.fixture
def populated_history(tmp_path: Path) -> dict[str, Any]:
    db = tmp_path / "h.db"
    record_run(_report(), db_path=db, branch="main", commit_sha="abc1234567")
    record_run(_report([_item(), _item(target="t2", line=20, located=False)]),
               db_path=db, branch="main")
    record_run(_report([_item(occurrences=3), _item(target="t2", line=20, located=False)]),
               db_path=db, branch="feature")
    return _history_payload(db)


@pytest.fixture
def parsers_payload() -> dict[str, Any]:
    return json.loads(format_parsers_json(list_parsers_data()))


# ---------------------------------------------------------------------------
# Meta-integrity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,command",
    [("history.v1.json", "history"), ("parsers.v1.json", "parsers")],
)
def test_schema_files_are_valid_draft_2020_12(filename: str, command: str) -> None:
    schema = _schema(filename)
    assert schema["$schema"] == DRAFT_2020_12
    assert schema["$id"].endswith(f"/{filename}")
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema_version"]["const"] == "1.0"
    assert schema["properties"]["command"]["const"] == command
    assert set(schema["required"]) == set(schema["properties"])
    refs = _collect_refs(schema)
    assert refs
    for ref in refs:
        assert _resolve_ref(ref, schema).get("additionalProperties") is False


# ---------------------------------------------------------------------------
# history
# ---------------------------------------------------------------------------


def test_history_empty_missing_db(tmp_path: Path, history_schema: dict[str, Any]) -> None:
    payload = _history_payload(tmp_path / "missing.db")
    assert payload["runs"] == [] and payload["top_recurring_failures"] == []
    assert payload["summary"]["total_runs"] == 0
    assert validate_json_schema(payload, history_schema) == []


def test_history_empty_initialised_db(tmp_path: Path, history_schema: dict[str, Any]) -> None:
    db = tmp_path / "empty.db"
    record_run(_report(), db_path=db, branch="main")
    payload = _history_payload(db, branch="nonexistent")
    assert payload["runs"] == []
    assert validate_json_schema(payload, history_schema) == []


def test_history_populated(populated_history: dict[str, Any],
                           history_schema: dict[str, Any]) -> None:
    assert len(populated_history["runs"]) == 3
    assert len(populated_history["top_recurring_failures"]) == 2
    assert any(r["commit_sha"] is None for r in populated_history["runs"])
    assert any(r["branch"] == "main" for r in populated_history["runs"])
    assert any(f["location"] is None for f in populated_history["top_recurring_failures"])
    assert any(f["location"] is not None for f in populated_history["top_recurring_failures"])
    assert validate_json_schema(populated_history, history_schema) == []


def test_history_cli_json_matches_schema(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    history_schema: dict[str, Any],
) -> None:
    db = tmp_path / "cli.db"
    record_run(_report([_item()]), db_path=db, branch="main", commit_sha="deadbeef")
    record_run(_report([_item()]), db_path=db, branch="main")
    assert main(["history", "--db", str(db), "--format", "json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert validate_json_schema(payload, history_schema) == []


def test_history_branch_filter_and_limit(tmp_path: Path, history_schema: dict[str, Any]) -> None:
    db = tmp_path / "h.db"
    for _ in range(3):
        record_run(_report([_item()]), db_path=db, branch="main")
    payload = _history_payload(db, limit=1, branch="main")
    assert len(payload["runs"]) == 1
    assert payload["summary"]["total_runs"] == 3
    assert validate_json_schema(payload, history_schema) == []


def _history_mutations() -> list[tuple[str, Any, str]]:
    def drop(path: tuple[Any, ...]) -> Any:
        def fn(d: dict[str, Any]) -> None:
            for p in path[:-1]:
                d = d[p]
            del d[path[-1]]
        return fn

    def setv(path: tuple[Any, ...], value: Any) -> Any:
        def fn(d: dict[str, Any]) -> None:
            for p in path[:-1]:
                d = d[p]
            d[path[-1]] = value
        return fn

    return [
        ("missing_summary", drop(("summary",)), "missing required property 'summary'"),
        ("missing_db_path", drop(("db_path",)), "missing required property 'db_path'"),
        ("extra_top", setv(("bogus",), 1), "unexpected additional property 'bogus'"),
        ("bad_version", setv(("schema_version",), "2.0"), "const"),
        ("bad_command", setv(("command",), "analyze"), "const"),
        ("pass_rate_gt1", setv(("summary", "pass_rate"), 1.5), "maximum"),
        ("negative_total", setv(("summary", "total_runs"), -1), "minimum"),
        ("bool_as_int", setv(("summary", "total_runs"), True), "expected type 'integer'"),
        ("run_id_zero", setv(("runs", 0, "id"), 0), "minimum"),
        ("run_bad_status", setv(("runs", 0, "status"), "errored"), "enum"),
        ("run_extra", setv(("runs", 0, "extra"), 1), "unexpected additional property 'extra'"),
        ("run_missing_frameworks", drop(("runs", 0, "frameworks")),
         "missing required property 'frameworks'"),
        ("run_frameworks_not_strings", setv(("runs", 0, "frameworks"), [1]),
         "expected type 'string'"),
        ("run_branch_int", setv(("runs", 0, "branch"), 5), "expected type"),
        ("run_parse_time_str", setv(("runs", 0, "parse_time_ms"), "fast"), "expected type"),
        ("recurring_seen_lt2", setv(("top_recurring_failures", 0, "seen_runs"), 1), "minimum"),
        ("recurring_missing_fp", drop(("top_recurring_failures", 0, "fingerprint")),
         "missing required property 'fingerprint'"),
        ("recurring_location_int", setv(("top_recurring_failures", 0, "location"), 3),
         "expected type"),
        ("runs_not_array", setv(("runs",), {}), "expected type 'array'"),
    ]


@pytest.mark.parametrize("name,mutate,expected", _history_mutations(),
                         ids=[m[0] for m in _history_mutations()])
def test_history_negative(name: str, mutate: Any, expected: str,
                          populated_history: dict[str, Any],
                          history_schema: dict[str, Any]) -> None:
    assert validate_json_schema(populated_history, history_schema) == []
    bad = copy.deepcopy(populated_history)
    mutate(bad)
    errors = validate_json_schema(bad, history_schema)
    assert errors, f"{name}: mutation unexpectedly validated"
    assert any(expected in e for e in errors), errors


# ---------------------------------------------------------------------------
# parsers
# ---------------------------------------------------------------------------


def test_parsers_default_registry(parsers_payload: dict[str, Any],
                                  parsers_schema: dict[str, Any]) -> None:
    assert len(parsers_payload["parsers"]) >= 1
    assert parsers_payload["custom_rules"] == []
    assert any(p["is_fallback"] for p in parsers_payload["parsers"])
    assert any(p["aliases"] for p in parsers_payload["parsers"])
    assert validate_json_schema(parsers_payload, parsers_schema) == []


def test_parsers_with_custom_rules(parsers_schema: dict[str, Any]) -> None:
    cfg = TriageConfig(
        custom_rules=[
            CustomRule(name="my-rule", pattern=r"^ERR: (?P<msg>.+)$"),
            CustomRule(name="other", pattern=r"FATAL (?P<msg>.+)", error_type="FatalError"),
        ]
    )
    payload = json.loads(format_parsers_json(list_parsers_data(cfg)))
    assert [r["name"] for r in payload["custom_rules"]] == ["my-rule", "other"]
    assert payload["custom_rules"][0]["error_type"] == "CustomError"
    assert validate_json_schema(payload, parsers_schema) == []


def test_parsers_cli_json_matches_schema(
    capsys: pytest.CaptureFixture[str],
    parsers_schema: dict[str, Any],
) -> None:
    assert main(["parsers", "--format", "json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert validate_json_schema(payload, parsers_schema) == []


def _parsers_mutations() -> list[tuple[str, Any, str]]:
    def with_rule(d: dict[str, Any]) -> None:
        d["custom_rules"] = [{"name": "r", "error_type": "E", "pattern": "x"}]

    def rule_extra(d: dict[str, Any]) -> None:
        with_rule(d)
        d["custom_rules"][0]["file_group"] = "file"

    def rule_missing(d: dict[str, Any]) -> None:
        with_rule(d)
        del d["custom_rules"][0]["pattern"]

    def rule_empty_name(d: dict[str, Any]) -> None:
        with_rule(d)
        d["custom_rules"][0]["name"] = ""

    def parser_prio_str(d: dict[str, Any]) -> None:
        d["parsers"][0]["priority"] = "high"

    def parser_fallback_int(d: dict[str, Any]) -> None:
        d["parsers"][0]["is_fallback"] = 1

    def parser_missing_desc(d: dict[str, Any]) -> None:
        del d["parsers"][0]["description"]

    def parser_extra(d: dict[str, Any]) -> None:
        d["parsers"][0]["extra"] = True

    def parser_alias_bad(d: dict[str, Any]) -> None:
        d["parsers"][0]["aliases"] = [1]

    def drop_top(key: str) -> Any:
        return lambda d: d.pop(key)

    def set_top(key: str, value: Any) -> Any:
        return lambda d: d.__setitem__(key, value)

    return [
        ("missing_parsers", drop_top("parsers"), "missing required property 'parsers'"),
        ("missing_formats", drop_top("supported_formats"),
         "missing required property 'supported_formats'"),
        ("extra_top", set_top("counts", {}), "unexpected additional property 'counts'"),
        ("bad_version", set_top("schema_version", "2.0"), "const"),
        ("bad_command", set_top("command", "history"), "const"),
        ("empty_formats", set_top("supported_formats", []), "minItems"),
        ("formats_non_string", set_top("supported_formats", [1]), "expected type 'string'"),
        ("parser_prio_str", parser_prio_str, "expected type 'integer'"),
        ("parser_fallback_int", parser_fallback_int, "expected type 'boolean'"),
        ("parser_missing_desc", parser_missing_desc, "missing required property 'description'"),
        ("parser_extra", parser_extra, "unexpected additional property 'extra'"),
        ("parser_alias_bad", parser_alias_bad, "expected type 'string'"),
        ("rule_extra", rule_extra, "unexpected additional property 'file_group'"),
        ("rule_missing", rule_missing, "missing required property 'pattern'"),
        ("rule_empty_name", rule_empty_name, "minLength"),
    ]


@pytest.mark.parametrize("name,mutate,expected", _parsers_mutations(),
                         ids=[m[0] for m in _parsers_mutations()])
def test_parsers_negative(name: str, mutate: Any, expected: str,
                          parsers_payload: dict[str, Any],
                          parsers_schema: dict[str, Any]) -> None:
    assert validate_json_schema(parsers_payload, parsers_schema) == []
    bad = copy.deepcopy(parsers_payload)
    mutate(bad)
    errors = validate_json_schema(bad, parsers_schema)
    assert errors, f"{name}: mutation unexpectedly validated"
    assert any(expected in e for e in errors), errors
