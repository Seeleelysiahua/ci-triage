"""Unit tests for the Python static-analysis parser (`ci_triage.parsers.py_static_parser`)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.py_static_parser import PyStaticParser
from ci_triage.registry import ParserRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "py_static"
LINTER_FIXTURES = Path(__file__).parent / "fixtures" / "linter"


def test_parser_metadata_and_aliases() -> None:
    parser = PyStaticParser()
    assert parser.name == "py-static"
    assert parser.aliases == ("mypy", "pyright", "basedpyright", "flake8")
    assert parser.priority == 81

    reg = ParserRegistry()
    reg.register(parser)
    for key in ("py-static", "mypy", "pyright", "basedpyright", "flake8"):
        assert reg.get(key) is parser


def test_mypy_large_noisy_fixture() -> None:
    raw = (FIXTURES / "mypy_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3200

    log = clean_log(raw, source="mypy_fail.log")
    parser = PyStaticParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=8)
    assert len(items) == 3
    assert all(it.framework == "mypy" for it in items)
    assert all(it.error_type == "MypyError" for it in items)

    first, second, third = items
    # 1. With column, code, and 2 immediately following `note:` lines
    assert first.location is not None
    assert first.location.format() == "src/billing/invoice.py:42:12"
    assert first.error_code == "arg-type"
    assert 'Argument 1 to "compute_tax" has incompatible type "str"; expected "Decimal"' == first.message
    assert first.step == "Mypy static type check"
    assert first.command is not None and "mypy" in first.command
    assert len(first.context) == 3
    assert 'note: "compute_tax" defined here' in first.context[1]
    assert "note: See https://mypy.readthedocs.io" in first.context[2]
    assert first.raw_line_start is not None and first.raw_line_end is not None
    assert first.raw_line_end > first.raw_line_start

    # 2. Without column number
    assert second.location is not None
    assert second.location.file == "src/auth/tokens.py"
    assert second.location.line == 88
    assert second.location.column is None
    assert second.target == "src/auth/tokens.py:88"
    assert second.error_code == "return"
    assert second.message == "Missing return statement"

    # 3. `.pyi` stub file with note
    assert third.location is not None
    assert third.location.format() == "stubs/payments.pyi:15:5"
    assert third.error_code == "override"
    assert any("Superclass: def charge" in line for line in third.context)


def test_pyright_large_noisy_fixture_ignores_warnings_and_info() -> None:
    raw = (FIXTURES / "pyright_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3200

    log = clean_log(raw, source="pyright_fail.log")
    parser = PyStaticParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=8)
    # 3 errors extracted; warning and information lines must be ignored
    assert len(items) == 3
    assert all(it.framework == "pyright" for it in items)
    assert all(it.error_type == "PyrightError" for it in items)

    first, second, third = items
    assert first.location is not None
    assert first.location.format() == "/repo/src/orders/checkout.py:42:12"
    assert first.error_code == "reportAssignmentType"
    assert first.message == 'Type "str" is not assignable to type "int"'
    assert first.step == "Pyright type check"

    # Multi-line diagnostic with code on continuation line
    assert second.location is not None
    assert second.location.format() == "/repo/src/billing/ledger.py:118:20"
    assert second.error_code == "reportArgumentType"
    assert len(second.context) == 3
    assert any('"None" is not assignable to "Decimal"' in c for c in second.context)

    assert third.location is not None
    assert third.location.format() == "/repo/src/api/client.py:74:15"
    assert third.error_code == "reportAttributeAccessIssue"


def test_mypy_notes_edge_cases_and_no_false_code_split() -> None:
    raw = (
        'src/app.py:42:12: error: Argument 1 has incompatible type "str"; expected "int"  [arg-type]\n'
        'src/app.py:42:12: note: "foo" defined here\n'
        "note: By default untyped bodies are not checked\n"
        "src/app.py:55: error: Incompatible type list[str]\n"
        "src/app.py:70:4:70:12: error: Name \"bar\" is not defined  [name-defined]\n"
        "Found 3 errors in 1 file (checked 10 source files)\n"
    )
    log = clean_log(raw, source="mypy_edge.log")
    parser = PyStaticParser()
    assert parser.detect(log) == 0.95

    items = parser.parse(log, max_context=8)
    assert len(items) == 3

    assert items[0].error_code == "arg-type"
    assert len(items[0].context) == 3
    assert "note: By default untyped bodies" in items[0].context[2]

    # `list[str]` has no preceding whitespace before `[str]`, so must NOT be split as error_code
    assert items[1].error_code is None
    assert items[1].message == "Incompatible type list[str]"

    # `--show-error-end` format `file:line:col:end_line:end_col`
    assert items[2].location is not None
    assert items[2].location.format() == "src/app.py:70:4"
    assert items[2].error_code == "name-defined"


def test_pyright_ignores_warnings_info_and_hints_with_continuations() -> None:
    raw = (
        "/repo/src/app.py\n"
        '  /repo/src/app.py:10:5 - warning: Expression value is unused (reportUnusedExpression)\n'
        '    Sub-detail of warning that must also be skipped\n'
        '  /repo/src/app.py:15:1 - information: Type of "x" is "int"\n'
        '  /repo/src/app.py:20:1 - hint: Unnecessary cast (reportUnnecessaryCast)\n'
        '  /repo/src/app.py:42:12 - error: Type "str" is not assignable to type "int" (reportAssignmentType)\n'
        "1 error, 1 warning, 1 information\n"
    )
    log = clean_log(raw, source="pyright_warn.log")
    parser = PyStaticParser()
    items = parser.parse(log)
    assert len(items) == 1
    assert items[0].location is not None
    assert items[0].location.line == 42
    assert items[0].error_code == "reportAssignmentType"


def test_flake8_and_ruff_disambiguation() -> None:
    parser = PyStaticParser()

    # 1. Pure flake8 output (no ruff `Found N errors.` footer)
    flake8_raw = (
        "##[command]flake8 src/\n"
        "src/app.py:42:80: E501 line too long (95 > 79 characters)\n"
        "src/auth.py:3:1: F401 'os' imported but unused\n"
        "src/math_ops.py:19:13: W503 line break before binary operator\n"
        "src/parser.py:100:1: C901 'parse_all' is too complex (14)\n"
    )
    f8_log = clean_log(flake8_raw, source="flake8.log")
    assert parser.detect(f8_log) >= 0.9
    f8_items = parser.parse(f8_log)
    assert len(f8_items) == 4
    assert all(it.framework == "flake8" for it in f8_items)
    assert all(it.error_type == "Flake8Error" for it in f8_items)
    assert [it.error_code for it in f8_items] == ["E501", "F401", "W503", "C901"]
    assert f8_items[0].location is not None
    assert f8_items[0].location.format() == "src/app.py:42:80"
    assert f8_items[0].message == "line too long (95 > 79 characters)"

    # 2. Ruff concise log with `Found N errors.` footer must NOT auto-detect as flake8
    ruff_concise_raw = (
        "src/app.py:42:80: E501 Line too long (95 > 79)\n"
        "src/auth.py:3:1: F401 [*] `os` imported but unused\n"
        "Found 2 errors.\n"
        "[*] 1 fixable with the `--fix` option.\n"
    )
    ruff_log = clean_log(ruff_concise_raw, source="ruff_concise.log")
    assert parser.detect(ruff_log) == 0.0

    # Forced parse still extracts non-`[*]` flake8-style line and skips Ruff's `[*]` line
    forced_items = parser.parse(ruff_log)
    assert len(forced_items) == 1
    assert forced_items[0].error_code == "E501"

    # 3. Existing Ruff noisy GHA fixture must return detect == 0.0 and parse == []
    ruff_fixture = clean_log(
        (LINTER_FIXTURES / "ruff_noisy_gha.log").read_bytes(),
        source="ruff_noisy_gha.log",
    )
    assert parser.detect(ruff_fixture) == 0.0
    assert parser.parse(ruff_fixture) == []

    # 4. Mixed mypy + ruff log must NOT duplicate ruff lines as flake8
    mixed_mypy_ruff = clean_log(
        "##[command]ruff check src/\n"
        "src/app.py:42:80: E501 Line too long (95 > 79)\n"
        "Found 1 error.\n"
        "##[command]mypy src/\n"
        'src/app.py:10:5: error: Incompatible return value type (got "str", expected "int")  [return-value]\n'
        "Found 1 error in 1 file (checked 12 source files)\n",
        source="mixed_mypy_ruff.log",
    )
    mixed_items = parser.parse(mixed_mypy_ruff)
    assert len(mixed_items) == 1
    assert mixed_items[0].framework == "mypy"

    # 5. Mixed mypy + flake8 log extracts both without duplication
    mixed_mypy_f8 = clean_log(
        "##[command]flake8 src/\n"
        "src/app.py:42:80: E501 line too long (95 > 79 characters)\n"
        "##[command]mypy src/\n"
        'src/app.py:10:5: error: Incompatible return value type  [return-value]\n',
        source="mixed_mypy_f8.log",
    )
    both = parser.parse(mixed_mypy_f8)
    assert [it.framework for it in both] == ["flake8", "mypy"]


def test_windows_paths_all_subframeworks() -> None:
    parser = PyStaticParser()
    raw = (
        'C:\\repo\\src\\app.py:42:12: error: Argument 1 has incompatible type "str"; expected "int"  [arg-type]\n'
        'C:\\repo\\src\\app.py:10:1: note: "fn" defined here\n'
        '  D:\\work\\proj\\src\\types.pyi:18:4 - error: Type "None" is not assignable to type "str" (reportAssignmentType)\n'
        "C:\\repo\\src\\utils.py:7:80: E501 line too long (102 > 79 characters)\n"
    )
    log = clean_log(raw, source="win_py_static.log")
    assert parser.detect(log) == 0.95

    items = parser.parse(log)
    assert len(items) == 3
    assert [it.framework for it in items] == ["mypy", "pyright", "flake8"]

    assert items[0].location is not None
    assert items[0].location.file == "C:\\repo\\src\\app.py"
    assert items[0].location.line == 42
    assert items[0].location.column == 12
    assert len(items[0].context) == 2

    assert items[1].location is not None
    assert items[1].location.file == "D:\\work\\proj\\src\\types.pyi"
    assert items[1].location.line == 18
    assert items[1].location.column == 4
    assert items[1].error_code == "reportAssignmentType"

    assert items[2].location is not None
    assert items[2].location.file == "C:\\repo\\src\\utils.py"
    assert items[2].location.line == 7
    assert items[2].location.column == 80
    assert items[2].error_code == "E501"


def test_passing_logs_produce_zero_failures() -> None:
    parser = PyStaticParser()

    mypy_ok = clean_log(
        "##[command]mypy src/\nSuccess: no issues found in 84 source files\n",
        source="mypy_ok.log",
    )
    assert parser.detect(mypy_ok) == 0.35
    assert parser.parse(mypy_ok) == []

    pyright_ok = clean_log(
        "##[command]basedpyright src/\n0 errors, 0 warnings, 0 notes\n",
        source="pyright_ok.log",
    )
    assert parser.detect(pyright_ok) == 0.35
    assert parser.parse(pyright_ok) == []

    pyright_ok_short = clean_log("0 errors, 0 warnings\n", source="pyright_ok2.log")
    assert parser.detect(pyright_ok_short) == 0.35
    assert parser.parse(pyright_ok_short) == []

    pyright_warn_only = clean_log(
        '  /repo/src/app.py:5:1 - warning: Import "sys" is not accessed (reportUnusedImport)\n'
        "0 errors, 1 warning, 0 informations\n",
        source="pyright_warn_only.log",
    )
    assert parser.detect(pyright_warn_only) == 0.35
    assert parser.parse(pyright_warn_only) == []

    flake8_ok = clean_log("##[command]flake8 src/\n", source="flake8_ok.log")
    assert parser.detect(flake8_ok) == 0.35
    assert parser.parse(flake8_ok) == []


def test_redos_guard_under_100ms() -> None:
    parser = PyStaticParser()
    evil_lines = [
        "a.py" * 2000 + ":1:1: error: " + "x " * 2000 + "   " * 500,
        "  " + "b.py" * 2000 + ":1:1 - error: " + "y " * 2000 + " (" + "a" * 2000,
        "c/" * 2000 + "mod.py:1:1: E501 " + "z " * 2000,
        "src/app.py:1:1: error: " + "[[" * 2000 + "bad" + "]]" * 2000,
        "  /repo/app.py:1:1 - error: " + "((" * 2000 + "reportX" + "))" * 2000,
        "Found " + "9" * 5000 + " errors in 1 file",
    ]
    evil_log = clean_log("\n".join(evil_lines), source="evil_py_static.log")

    t0 = time.perf_counter()
    parser.detect(evil_log)
    parser.parse(evil_log)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"Parser took {elapsed_ms:.2f}ms (ReDoS guard threshold: 100ms)"
