"""Zero-dependency stdlib JSON Schema Draft 2020-12 contract tests for `ci-triage`."""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from ci_triage.cli import EXIT_FAILURES_FOUND, EXIT_OK, main

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = REPO_ROOT / "schemas"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"

SCHEMA_COMMANDS: dict[str, str] = {
    "analyze": "analyze.v1.json",
    "diff": "diff.v1.json",
    "trend": "trend.v1.json",
    "diff-failures": "diff-failures.v1.json",
    "flaky": "flaky.v1.json",
}


# ---------------------------------------------------------------------------
# Pure Python stdlib JSON Schema Draft 2020-12 structural validator
# ---------------------------------------------------------------------------


def _json_equal(a: Any, b: Any) -> bool:
    """Strict JSON value equality (prevents Python's True == 1 / False == 0 pitfall)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return False
        return all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise ValueError(f"Unsupported JSON Schema type: {expected!r}")


def _resolve_ref(ref: str, root: dict[str, Any]) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"Only local JSON Pointer $ref is supported, got: {ref!r}")
    target: Any = root
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, dict) or part not in target:
            raise KeyError(f"Unresolvable $ref pointer: {ref!r}")
        target = target[part]
    if not isinstance(target, dict):
        raise ValueError(f"$ref {ref!r} did not resolve to a schema object")
    return target


def validate_json_schema(
    instance: Any,
    schema: dict[str, Any],
    *,
    root: dict[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    """Validate a decoded JSON value against a Draft 2020-12 JSON Schema.

    Supports `$schema`, `$ref`, `type`, `required`, `properties`, `enum`, `const`,
    `items`, `additionalProperties`, `anyOf`, `oneOf`, `minimum`, `maximum`,
    `minLength`, `maxLength`, `minItems`, `maxItems`, and `pattern`.
    """
    root_schema = root if root is not None else schema
    errors: list[str] = []

    if root is None:
        if schema.get("$schema") != DRAFT_2020_12:
            errors.append(
                f"{path}: root schema $schema must be {DRAFT_2020_12!r}, "
                f"got {schema.get('$schema')!r}"
            )

    if "$ref" in schema:
        resolved = _resolve_ref(schema["$ref"], root_schema)
        errors.extend(validate_json_schema(instance, resolved, root=root_schema, path=path))

    if "anyOf" in schema:
        sub_results = [
            validate_json_schema(instance, sub, root=root_schema, path=path)
            for sub in schema["anyOf"]
        ]
        if not any(len(errs) == 0 for errs in sub_results):
            errors.append(f"{path}: value {instance!r} matched none of anyOf branches")

    if "oneOf" in schema:
        sub_results = [
            validate_json_schema(instance, sub, root=root_schema, path=path)
            for sub in schema["oneOf"]
        ]
        matched = sum(1 for errs in sub_results if len(errs) == 0)
        if matched != 1:
            errors.append(
                f"{path}: value {instance!r} matched {matched} of oneOf branches (expected 1)"
            )

    if "type" in schema:
        allowed = schema["type"]
        allowed_list = [allowed] if isinstance(allowed, str) else list(allowed)
        if not any(_matches_type(instance, t) for t in allowed_list):
            errors.append(
                f"{path}: expected type {allowed!r}, got {type(instance).__name__} ({instance!r})"
            )
            # Short-circuit type-specific checks on mismatched type
            return errors

    if "const" in schema:
        if not _json_equal(instance, schema["const"]):
            errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")

    if "enum" in schema:
        if not any(_json_equal(instance, cand) for cand in schema["enum"]):
            errors.append(
                f"{path}: value {instance!r} not in enum {schema['enum']!r}"
            )

    # Numeric constraints
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > maximum {schema['maximum']}")

    # String constraints
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(
                f"{path}: length {len(instance)} < minLength {schema['minLength']}"
            )
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(
                f"{path}: length {len(instance)} > maxLength {schema['maxLength']}"
            )
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(
                f"{path}: string {instance!r} does not match pattern {schema['pattern']!r}"
            )

    # Array constraints
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(
                f"{path}: array length {len(instance)} < minItems {schema['minItems']}"
            )
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(
                f"{path}: array length {len(instance)} > maxItems {schema['maxItems']}"
            )
        if "items" in schema and isinstance(schema["items"], dict):
            item_schema = schema["items"]
            for idx, item in enumerate(instance):
                errors.extend(
                    validate_json_schema(
                        item, item_schema, root=root_schema, path=f"{path}[{idx}]"
                    )
                )

    # Object constraints
    if isinstance(instance, dict):
        for req_key in schema.get("required", []):
            if req_key not in instance:
                errors.append(f"{path}: missing required property {req_key!r}")

        props: dict[str, Any] = schema.get("properties", {})
        addl = schema.get("additionalProperties", True)

        for key, val in instance.items():
            child_path = f"{path}.{key}"
            if key in props:
                errors.extend(
                    validate_json_schema(val, props[key], root=root_schema, path=child_path)
                )
            elif addl is False:
                errors.append(f"{path}: unexpected additional property {key!r}")
            elif isinstance(addl, dict):
                errors.extend(
                    validate_json_schema(val, addl, root=root_schema, path=child_path)
                )

    return errors


def _load_schema(command: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / SCHEMA_COMMANDS[command]
    assert path.is_file(), f"Missing schema file: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def _run_cli_json(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    *,
    expected_codes: tuple[int, ...] = (EXIT_OK,),
) -> dict[str, Any]:
    code = main(argv)
    out = capsys.readouterr()
    assert code in expected_codes, f"CLI {argv} exited {code}; stderr={out.err!r}"
    assert out.err == "", f"Unexpected stderr for {argv}: {out.err!r}"
    payload = json.loads(out.out)
    assert isinstance(payload, dict)
    return payload


def _collect_refs(node: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(node, dict):
        if "$ref" in node and isinstance(node["$ref"], str):
            refs.append(node["$ref"])
        for v in node.values():
            refs.extend(_collect_refs(v))
    elif isinstance(node, list):
        for item in node:
            refs.extend(_collect_refs(item))
    return refs


# ---------------------------------------------------------------------------
# 1. Schema file meta-integrity tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command,filename", list(SCHEMA_COMMANDS.items()))
def test_schema_files_are_valid_draft_2020_12(command: str, filename: str) -> None:
    schema = _load_schema(command)
    assert schema["$schema"] == DRAFT_2020_12
    assert schema["$id"].endswith(f"/{filename}")
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema_version"]["const"] == "1.0"
    assert schema["properties"]["command"]["const"] == command

    # Every $ref in the schema must resolve cleanly within $defs
    refs = _collect_refs(schema)
    assert refs, f"Expected $defs/$ref structure in {filename}"
    for ref in refs:
        resolved = _resolve_ref(ref, schema)
        assert isinstance(resolved, dict)
        assert resolved.get("additionalProperties") is False


# ---------------------------------------------------------------------------
# 2. Validator negative / contract-enforcement self-tests
# ---------------------------------------------------------------------------


def test_validator_rejects_contract_violations(capsys: pytest.CaptureFixture[str]) -> None:
    schema = _load_schema("analyze")
    valid = _run_cli_json(
        [
            "analyze",
            str(FIXTURES_DIR / "pytest" / "gha_multi_failure_noisy.log"),
            "--format",
            "json",
        ],
        capsys,
        expected_codes=(EXIT_FAILURES_FOUND,),
    )
    assert validate_json_schema(valid, schema) == []

    # Missing required key
    missing = copy.deepcopy(valid)
    del missing["summary"]
    assert any("missing required property 'summary'" in e for e in validate_json_schema(missing, schema))

    # Unexpected additional property
    extra = copy.deepcopy(valid)
    extra["unexpected_field"] = 123
    assert any("unexpected additional property 'unexpected_field'" in e for e in validate_json_schema(extra, schema))

    # Wrong const
    bad_ver = copy.deepcopy(valid)
    bad_ver["schema_version"] = "2.0"
    assert any("const" in e for e in validate_json_schema(bad_ver, schema))

    # Wrong enum
    bad_status = copy.deepcopy(valid)
    bad_status["status"] = "errored"
    assert any("enum" in e for e in validate_json_schema(bad_status, schema))

    # Bool must not pass as integer
    bool_int = copy.deepcopy(valid)
    bool_int["summary"]["raw_lines"] = True
    assert any("expected type 'integer'" in e for e in validate_json_schema(bool_int, schema))

    # Violated minimum on occurrences
    bad_occ = copy.deepcopy(valid)
    bad_occ["failures"][0]["occurrences"] = 0
    assert any("minimum" in e for e in validate_json_schema(bad_occ, schema))

    # Bad nested Location in anyOf
    bad_loc = copy.deepcopy(valid)
    bad_loc["failures"][0]["location"] = {"file": "a.py", "line": "nope", "column": None, "function": None}
    assert any("anyOf" in e for e in validate_json_schema(bad_loc, schema))


def test_validator_rejects_pattern_and_min_items_violations() -> None:
    flaky_schema = _load_schema("flaky")
    bad_flaky = {
        "schema_version": "1.0",
        "command": "flaky",
        "sources": ["only_one.log"],
        "summary": {"runs": 1, "total_tests": 1, "flaky_count": 1, "always_failing_count": 0},
        "entries": [
            {
                "name": "test_x",
                "runs": 2,
                "pass_count": 1,
                "fail_count": 1,
                "skip_count": 0,
                "flips": 1,
                "flip_rate": 1.5,
                "pass_rate": 0.5,
                "history": "PF",
                "is_flaky": True,
            }
        ],
    }
    errs = validate_json_schema(bad_flaky, flaky_schema)
    assert any("minItems" in e for e in errs)
    assert any("minimum" in e for e in errs)
    assert any("maximum" in e for e in errs)
    assert any("pattern" in e for e in errs)


# ---------------------------------------------------------------------------
# 3. Real CLI payload contract tests (all 5 commands, failed & passing/empty)
# ---------------------------------------------------------------------------


def test_analyze_schema_failed_and_passing_and_unlocated(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema = _load_schema("analyze")

    # 3a. Failed noisy pytest log (with located failures)
    failed_payload = _run_cli_json(
        [
            "analyze",
            str(FIXTURES_DIR / "pytest" / "gha_multi_failure_noisy.log"),
            "--format",
            "json",
        ],
        capsys,
        expected_codes=(EXIT_FAILURES_FOUND,),
    )
    assert failed_payload["status"] == "failed"
    assert len(failed_payload["failures"]) >= 1
    assert any(f["location"] is not None for f in failed_payload["failures"])
    assert validate_json_schema(failed_payload, schema) == []

    # 3b. Passing / empty-failures log
    pass_log = tmp_path / "passing.log"
    pass_log.write_text(
        "========================= test session starts ==========================\n"
        "collected 3 items\n"
        "tests/test_ok.py ...                                             [100%]\n"
        "========================== 3 passed in 0.12s ===========================\n",
        encoding="utf-8",
    )
    passed_payload = _run_cli_json(
        ["analyze", str(pass_log), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert passed_payload["status"] == "passed"
    assert passed_payload["failures"] == []
    assert validate_json_schema(passed_payload, schema) == []

    # 3c. Generic unlocated failure (`location: None` branch of anyOf)
    generic_log = tmp_path / "generic_fail.log"
    generic_log.write_text(
        "##[group]Deploy\n"
        "##[error]Process completed with exit code 1.\n"
        "##[endgroup]\n",
        encoding="utf-8",
    )
    generic_payload = _run_cli_json(
        ["analyze", str(generic_log), "--format", "json"],
        capsys,
        expected_codes=(EXIT_FAILURES_FOUND,),
    )
    assert generic_payload["status"] == "failed"
    assert any(f["location"] is None for f in generic_payload["failures"])
    assert validate_json_schema(generic_payload, schema) == []


def test_diff_schema_populated_and_empty(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema = _load_schema("diff")

    # 4a. Real GHA CI fixture logs with regressions + threshold
    gha_payload = _run_cli_json(
        [
            "diff",
            str(FIXTURES_DIR / "diff" / "gha_ci_baseline.log"),
            str(FIXTURES_DIR / "diff" / "gha_ci_current.log"),
            "--threshold",
            "10%,100ms",
            "--format",
            "json",
        ],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert gha_payload["threshold"]["min_pct"] == 10.0
    assert gha_payload["threshold"]["min_delta_ms"] == 100.0
    assert len(gha_payload["regressions"]) >= 1
    assert validate_json_schema(gha_payload, schema) == []

    # 4b. Populated diff exercising regressions + improvements + added + removed
    base_log = tmp_path / "base_pytest.log"
    curr_log = tmp_path / "curr_pytest.log"
    base_log.write_text(
        "1.00s call     tests/test_a.py::test_slow\n"
        "2.00s call     tests/test_a.py::test_faster\n"
        "0.50s call     tests/test_a.py::test_removed\n",
        encoding="utf-8",
    )
    curr_log.write_text(
        "2.50s call     tests/test_a.py::test_slow\n"
        "0.80s call     tests/test_a.py::test_faster\n"
        "0.30s call     tests/test_a.py::test_added\n",
        encoding="utf-8",
    )
    rich_payload = _run_cli_json(
        ["diff", str(base_log), str(curr_log), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert len(rich_payload["regressions"]) == 1
    assert len(rich_payload["improvements"]) == 1
    assert len(rich_payload["added"]) == 1
    assert len(rich_payload["removed"]) == 1
    assert validate_json_schema(rich_payload, schema) == []

    # 4c. Empty / no-timing logs (`total_pct_change: null`, empty lists)
    empty_a = tmp_path / "empty_a.log"
    empty_b = tmp_path / "empty_b.log"
    empty_a.write_text("hello world\n", encoding="utf-8")
    empty_b.write_text("hello world\n", encoding="utf-8")
    empty_payload = _run_cli_json(
        ["diff", str(empty_a), str(empty_b), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert empty_payload["summary"]["total_pct_change"] is None
    assert empty_payload["regressions"] == []
    assert empty_payload["improvements"] == []
    assert empty_payload["added"] == []
    assert empty_payload["removed"] == []
    assert validate_json_schema(empty_payload, schema) == []


def test_trend_schema_populated_and_empty(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema = _load_schema("trend")

    # 5a. Multi-run trend with monotonic slowdown + nullable gap in series_ms
    r1 = tmp_path / "run1.log"
    r2 = tmp_path / "run2.log"
    r3 = tmp_path / "run3.log"
    r1.write_text(
        "1.00s call     tests/test_api.py::test_query\n"
        "0.50s call     tests/test_api.py::test_sparse\n",
        encoding="utf-8",
    )
    r2.write_text(
        "1.80s call     tests/test_api.py::test_query\n",
        encoding="utf-8",
    )
    r3.write_text(
        "2.90s call     tests/test_api.py::test_query\n"
        "1.20s call     tests/test_api.py::test_sparse\n",
        encoding="utf-8",
    )
    populated_payload = _run_cli_json(
        ["trend", str(r1), str(r2), str(r3), "--threshold", "10%", "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert populated_payload["summary"]["runs"] == 3
    assert len(populated_payload["trends"]) == 2
    assert any(None in entry["series_ms"] for entry in populated_payload["trends"])
    assert any(entry["monotonic_slowdown"] is True for entry in populated_payload["trends"])
    assert validate_json_schema(populated_payload, schema) == []

    # 5b. Empty / no-regression trend
    same1 = tmp_path / "same1.log"
    same2 = tmp_path / "same2.log"
    same1.write_text("1.00s call     tests/test_api.py::test_stable\n", encoding="utf-8")
    same2.write_text("1.00s call     tests/test_api.py::test_stable\n", encoding="utf-8")
    empty_payload = _run_cli_json(
        ["trend", str(same1), str(same2), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert empty_payload["trends"] == []
    assert validate_json_schema(empty_payload, schema) == []


def test_diff_failures_schema_populated_and_clean(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema = _load_schema("diff-failures")

    # 6a. Populated diff-failures with new, existing, and fixed failures
    base_log = tmp_path / "base_fail.log"
    curr_log = tmp_path / "curr_fail.log"
    base_log.write_text(
        "=================================== FAILURES ===================================\n"
        "_________________________________ test_existing ________________________________\n"
        "\n"
        "    def test_existing():\n"
        ">       assert 1 == 2\n"
        "E       AssertionError: assert 1 == 2\n"
        "\n"
        "tests/test_core.py:10: AssertionError\n"
        "__________________________________ test_fixed __________________________________\n"
        "\n"
        "    def test_fixed():\n"
        ">       assert False\n"
        "E       AssertionError: assert False\n"
        "\n"
        "tests/test_core.py:20: AssertionError\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_core.py::test_existing - AssertionError: assert 1 == 2\n"
        "FAILED tests/test_core.py::test_fixed - AssertionError: assert False\n",
        encoding="utf-8",
    )
    curr_log.write_text(
        "=================================== FAILURES ===================================\n"
        "_________________________________ test_existing ________________________________\n"
        "\n"
        "    def test_existing():\n"
        ">       assert 1 == 2\n"
        "E       AssertionError: assert 1 == 2\n"
        "\n"
        "tests/test_core.py:10: AssertionError\n"
        "___________________________________ test_new ___________________________________\n"
        "\n"
        "    def test_new():\n"
        ">       raise ValueError('boom')\n"
        "E       ValueError: boom\n"
        "\n"
        "tests/test_core.py:30: ValueError\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_core.py::test_existing - AssertionError: assert 1 == 2\n"
        "FAILED tests/test_core.py::test_new - ValueError: boom\n",
        encoding="utf-8",
    )
    populated_payload = _run_cli_json(
        ["diff-failures", str(base_log), str(curr_log), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert populated_payload["summary"]["new_count"] == 1
    assert populated_payload["summary"]["existing_count"] == 1
    assert populated_payload["summary"]["fixed_count"] == 1
    assert validate_json_schema(populated_payload, schema) == []

    # 6b. Clean passing logs (0 failures in both)
    clean_a = tmp_path / "clean_a.log"
    clean_b = tmp_path / "clean_b.log"
    clean_a.write_text("tests/test_ok.py::test_a PASSED\n", encoding="utf-8")
    clean_b.write_text("tests/test_ok.py::test_a PASSED\n", encoding="utf-8")
    clean_payload = _run_cli_json(
        ["diff-failures", str(clean_a), str(clean_b), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert clean_payload["summary"]["baseline_count"] == 0
    assert clean_payload["summary"]["current_count"] == 0
    assert clean_payload["new_failures"] == []
    assert clean_payload["existing_failures"] == []
    assert clean_payload["fixed_failures"] == []
    assert validate_json_schema(clean_payload, schema) == []


def test_flaky_schema_populated_and_clean(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema = _load_schema("flaky")

    # 7a. Real JUnit XML fixtures with flaky + always-failing tests
    flaky_files = [
        str(FIXTURES_DIR / "flaky" / f"run{i}.xml") for i in (1, 2, 3, 4)
    ]
    populated_payload = _run_cli_json(
        ["flaky", *flaky_files, "--include-always-failing", "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert populated_payload["summary"]["runs"] == 4
    assert populated_payload["summary"]["flaky_count"] >= 1
    assert len(populated_payload["entries"]) >= 1
    assert validate_json_schema(populated_payload, schema) == []

    # 7b. Clean / non-flaky logs (all passing -> entries == [])
    p1 = tmp_path / "pass1.log"
    p2 = tmp_path / "pass2.log"
    p1.write_text("tests/test_ok.py::test_a PASSED [100%]\n", encoding="utf-8")
    p2.write_text("tests/test_ok.py::test_a PASSED [100%]\n", encoding="utf-8")
    clean_payload = _run_cli_json(
        ["flaky", str(p1), str(p2), "--format", "json"],
        capsys,
        expected_codes=(EXIT_OK,),
    )
    assert clean_payload["summary"]["flaky_count"] == 0
    assert clean_payload["entries"] == []
    assert validate_json_schema(clean_payload, schema) == []
