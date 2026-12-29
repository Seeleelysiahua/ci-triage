"""Regression tests for parser hardening: ReDoS, Windows paths, false positives, and performance."""

from __future__ import annotations

import time

from ci_triage.cleaner import clean_log
from ci_triage.models import CleanedLog, LogLine
from ci_triage.parsers.cargo_parser import CargoParser
from ci_triage.parsers.docker_parser import DockerParser
from ci_triage.parsers.generic_parser import GenericParser, _ANY_FILE_LINE_RE
from ci_triage.parsers.go_parser import GoParser
from ci_triage.parsers.jest_parser import JestParser, _JEST_FAIL_SUITE_RE
from ci_triage.parsers.jvm_parser import JvmBuildParser
from ci_triage.parsers.linter_parser import LinterParser, _ESLINT_FILE_RE
from ci_triage.parsers.pytest_parser import (
    PytestParser,
    _SUMMARY_FOOTER_RE,
    _parse_summary_footer,
)
from ci_triage.parsers.tsc_parser import TscParser


def _clean(text: str) -> CleanedLog:
    return clean_log(text.encode("utf-8"), source="test.log")


# ---------------------------------------------------------------------------
# 1. Adversarial ReDoS regression tests (< 10 ms each)
# ---------------------------------------------------------------------------


def test_redos_eslint_file_re_linear() -> None:
    payloads = [
        "../" * 28 + "x",
        "./" * 28 + "x",
        "dir/" * 500 + "x",
    ]
    for payload in payloads:
        t0 = time.perf_counter()
        assert _ESLINT_FILE_RE.match(payload) is None
        dt_ms = (time.perf_counter() - t0) * 1000
        assert dt_ms < 10.0, f"_ESLINT_FILE_RE took {dt_ms:.2f} ms on adversarial payload"

    # Also test end-to-end through LinterParser.parse
    log = _clean("\n".join(payloads))
    t0 = time.perf_counter()
    assert LinterParser().parse(log) == []
    assert (time.perf_counter() - t0) * 1000 < 10.0


def test_redos_generic_any_file_line_re_linear() -> None:
    payloads = [
        "a/" * 1500 + "b.c",
        "a\\" * 1500 + "b.c",
        "/" * 1500 + "b.c",
    ]
    for payload in payloads:
        t0 = time.perf_counter()
        assert _ANY_FILE_LINE_RE.search(payload) is None
        dt_ms = (time.perf_counter() - t0) * 1000
        assert dt_ms < 10.0, f"_ANY_FILE_LINE_RE took {dt_ms:.2f} ms"


def test_redos_jest_fail_suite_re_linear() -> None:
    payloads = [
        "FAIL " + "a.js." * 500 + " x",
        "FAIL " + "a.test.ts." * 500 + " x",
    ]
    for payload in payloads:
        t0 = time.perf_counter()
        assert _JEST_FAIL_SUITE_RE.match(payload) is None
        dt_ms = (time.perf_counter() - t0) * 1000
        assert dt_ms < 10.0, f"_JEST_FAIL_SUITE_RE took {dt_ms:.2f} ms"

    log = _clean("\n".join(payloads))
    t0 = time.perf_counter()
    assert JestParser().detect(log) == 0.0
    assert (time.perf_counter() - t0) * 1000 < 10.0


def test_redos_pytest_summary_footer_linear() -> None:
    payloads = [
        "===" * 100,
        "===" * 500,
        "=== " + "1 passed " * 500 + "===",
    ]
    for payload in payloads:
        t0 = time.perf_counter()
        assert _parse_summary_footer(payload) is None
        dt_ms = (time.perf_counter() - t0) * 1000
        assert dt_ms < 10.0, f"_parse_summary_footer took {dt_ms:.2f} ms"

    t0 = time.perf_counter()
    assert _SUMMARY_FOOTER_RE.match("===" * 100) is None
    assert (time.perf_counter() - t0) * 1000 < 10.0

    log = _clean("\n".join(payloads))
    t0 = time.perf_counter()
    assert PytestParser().detect(log) == 0.0
    assert (time.perf_counter() - t0) * 1000 < 10.0


# ---------------------------------------------------------------------------
# 2. Windows `C:\...` path support across 7 parsers
# ---------------------------------------------------------------------------


def test_windows_paths_tsc() -> None:
    log = _clean(
        "C:\\repo\\src\\api\\client.ts:87:23 - error TS2345: Argument of type 'number' is not assignable.\n"
        "\n"
        "87   fetchUser(123)\n"
        "               ~~~\n"
        "\n"
        "  C:\\repo\\src\\types.ts:14:5\n"
        "    14 export function fetchUser(id: string) {}\n"
        "\n"
        "C:\\repo\\src\\App.tsx(42,15): error TS2322: Type 'null' is not assignable to type 'string'.\n"
    )
    parser = TscParser()
    assert parser.detect(log) == 1.0
    items = parser.parse(log)
    assert len(items) == 2

    assert items[0].location is not None
    assert items[0].location.file == "C:\\repo\\src\\api\\client.ts"
    assert items[0].location.line == 87
    assert items[0].location.column == 23
    assert any("C:\\repo\\src\\types.ts:14:5" in line for line in items[0].context)

    assert items[1].location is not None
    assert items[1].location.file == "C:\\repo\\src\\App.tsx"
    assert items[1].location.line == 42
    assert items[1].location.column == 15


def test_windows_paths_cargo() -> None:
    log = _clean(
        "error[E0382]: borrow of moved value: `payload`\n"
        "  --> C:\\repo\\src\\main.rs:84:19\n"
        "   |\n"
        "84 |     process(payload);\n"
        "\n"
        "error: expected `;`, found `}`\n"
        "  --> C:\\repo\\src\\lib.rs:12:5\n"
        "   |\n"
        "12 | }\n"
        "\n"
        "---- tests::test_new_panic stdout ----\n"
        "thread 'tests::test_new_panic' panicked at C:\\repo\\src\\engine.rs:51:9:\n"
        "assertion `left == right` failed\n"
        "\n"
        "---- tests::test_old_panic stdout ----\n"
        "thread 'tests::test_old_panic' panicked at 'index out of bounds', C:\\repo\\src\\util.rs:22:3\n"
        "\n"
        "test result: FAILED. 0 passed; 2 failed\n"
    )
    parser = CargoParser()
    assert parser.detect(log) == 1.0
    items = parser.parse(log)
    assert len(items) == 4

    # E-code error
    assert items[0].location is not None
    assert items[0].location.file == "C:\\repo\\src\\main.rs"
    assert items[0].location.line == 84
    assert items[0].location.column == 19

    # Non-E-code error must NOT be dropped on Windows
    assert items[1].error_code is None
    assert items[1].location is not None
    assert items[1].location.file == "C:\\repo\\src\\lib.rs"
    assert items[1].location.line == 12
    assert items[1].location.column == 5

    # Rust 1.73+ panic
    assert items[2].location is not None
    assert items[2].location.file == "C:\\repo\\src\\engine.rs"
    assert items[2].location.line == 51
    assert items[2].location.column == 9

    # Classic Rust panic
    assert items[3].location is not None
    assert items[3].location.file == "C:\\repo\\src\\util.rs"
    assert items[3].location.line == 22
    assert items[3].location.column == 3


def test_windows_paths_go() -> None:
    # Compile error
    compile_log = _clean(
        "# github.com/acme/pkg\n"
        "C:\\repo\\pkg\\api\\handler.go:53:12: undefined: ValidateToken\n"
        "FAIL\tgithub.com/acme/pkg [build failed]\n"
    )
    parser = GoParser()
    assert parser.detect(compile_log) >= 0.9
    c_items = parser.parse(compile_log)
    assert len(c_items) == 1
    assert c_items[0].location is not None
    assert c_items[0].location.file == "C:\\repo\\pkg\\api\\handler.go"
    assert c_items[0].location.line == 53
    assert c_items[0].location.column == 12

    # Test failure + panic stack frame
    test_log = _clean(
        "=== RUN   TestOrder\n"
        "    C:\\repo\\pkg\\order_test.go:84: expected 200, got 500\n"
        "--- FAIL: TestOrder (0.02s)\n"
        "=== RUN   TestCrash\n"
        "panic: runtime error: index out of range\n"
        "\tC:\\repo\\pkg\\engine\\slice.go:42 +0x1a\n"
        "--- FAIL: TestCrash (0.01s)\n"
        "FAIL\tgithub.com/acme/pkg\t0.05s\n"
    )
    t_items = parser.parse(test_log)
    assert len(t_items) == 2
    assert t_items[0].location is not None
    assert t_items[0].location.file == "C:\\repo\\pkg\\order_test.go"
    assert t_items[0].location.line == 84

    assert t_items[1].location is not None
    assert t_items[1].location.file == "C:\\repo\\pkg\\engine\\slice.go"
    assert t_items[1].location.line == 42


def test_windows_paths_linter() -> None:
    ruff_log = _clean(
        "F841 [*] Local variable `subtotal` is assigned to but never used\n"
        " --> C:\\repo\\src\\billing\\tax.py:42:9\n"
        "  |\n"
        "42 |     subtotal = 10\n"
        "  |\n"
        "Found 1 error.\n"
    )
    parser = LinterParser()
    assert parser.detect(ruff_log) == 0.95
    ruff_items = parser.parse(ruff_log)
    assert len(ruff_items) == 1
    assert ruff_items[0].location is not None
    assert ruff_items[0].location.file == "C:\\repo\\src\\billing\\tax.py"
    assert ruff_items[0].location.line == 42
    assert ruff_items[0].location.column == 9

    eslint_stylish_log = _clean(
        "C:\\repo\\src\\components\\Form.tsx\n"
        "  18:7  error  'x' is assigned a value but never used  no-unused-vars\n"
        "\n"
        "✖ 1 problem (1 error, 0 warnings)\n"
    )
    assert parser.detect(eslint_stylish_log) == 0.95
    es_items = parser.parse(eslint_stylish_log)
    assert len(es_items) == 1
    assert es_items[0].location is not None
    assert es_items[0].location.file == "C:\\repo\\src\\components\\Form.tsx"
    assert es_items[0].location.line == 18
    assert es_items[0].location.column == 7

    eslint_compact_log = _clean(
        "C:\\repo\\src\\App.tsx: line 42, col 15, Error - 'y' is unused (no-unused-vars)\n"
    )
    assert parser.detect(eslint_compact_log) == 0.95
    compact_items = parser.parse(eslint_compact_log)
    assert len(compact_items) == 1
    assert compact_items[0].location is not None
    assert compact_items[0].location.file == "C:\\repo\\src\\App.tsx"
    assert compact_items[0].location.line == 42
    assert compact_items[0].location.column == 15


def test_windows_paths_jvm() -> None:
    gradle_log = _clean(
        "> Task :compileKotlin FAILED\n"
        "e: file:///C:/workspace/src/Order.kt:64:21 Unresolved reference: Foo\n"
        "e: C:\\workspace\\src\\Cart.kt: (12, 5): Unresolved reference: Bar\n"
        "e: file:///workspace/src/Unix.kt:10:2 Unresolved reference: Baz\n"
        "C:\\workspace\\src\\main\\java\\Api.java:42: error: cannot find symbol\n"
    )
    parser = JvmBuildParser()
    assert parser.detect(gradle_log) == 0.95
    g_items = parser.parse(gradle_log)
    assert len(g_items) == 4

    assert g_items[0].location is not None
    assert g_items[0].location.file == "C:/workspace/src/Order.kt"
    assert g_items[0].location.line == 64
    assert g_items[0].location.column == 21

    assert g_items[1].location is not None
    assert g_items[1].location.file == "C:\\workspace\\src\\Cart.kt"
    assert g_items[1].location.line == 12
    assert g_items[1].location.column == 5

    # Unix file:/// must preserve leading slash
    assert g_items[2].location is not None
    assert g_items[2].location.file == "/workspace/src/Unix.kt"

    assert g_items[3].location is not None
    assert g_items[3].location.file == "C:\\workspace\\src\\main\\java\\Api.java"
    assert g_items[3].location.line == 42

    maven_log = _clean(
        "[INFO] BUILD FAILURE\n"
        "[ERROR] C:\\workspace\\src\\Auth.java:[42,18] cannot find symbol\n"
    )
    assert parser.detect(maven_log) == 0.95
    m_items = parser.parse(maven_log)
    assert len(m_items) == 1
    assert m_items[0].location is not None
    assert m_items[0].location.file == "C:\\workspace\\src\\Auth.java"
    assert m_items[0].location.line == 42
    assert m_items[0].location.column == 18


def test_windows_paths_docker() -> None:
    log = _clean(
        "#12 [builder 5/7] RUN npm run build\n"
        "#12 1.201 npm ERR! missing script: build\n"
        '#12 ERROR: process "/bin/sh -c npm run build" did not complete successfully: exit code: 1\n'
        "------\n"
        " > [builder 5/7] RUN npm run build:\n"
        "1.201 npm ERR! missing script: build\n"
        "------\n"
        "C:\\repo\\docker\\api.Dockerfile:18\n"
        "--------------------\n"
        "  18 | >>> RUN npm run build\n"
        "--------------------\n"
        "ERROR: failed to solve: process did not complete successfully: exit code: 1\n"
    )
    parser = DockerParser()
    assert parser.detect(log) == 1.0
    items = parser.parse(log)
    assert len(items) == 1
    assert items[0].location is not None
    assert items[0].location.file == "C:\\repo\\docker\\api.Dockerfile"
    assert items[0].location.line == 18


def test_windows_paths_generic() -> None:
    cmake_log = _clean(
        "CMake Error at C:\\repo\\CMakeLists.txt:42 (find_package):\n"
        "  Could not find package Boost\n"
    )
    parser = GenericParser()
    assert parser.detect(cmake_log) == 0.6
    cm_items = parser.parse(cmake_log)
    assert len(cm_items) == 1
    assert cm_items[0].location is not None
    assert cm_items[0].location.file == "C:\\repo\\CMakeLists.txt"
    assert cm_items[0].location.line == 42
    assert cm_items[0].location.function == "find_package"

    # Generic context enrichment via _ANY_FILE_LINE_RE
    ctx_log = _clean(
        "Building C:\\repo\\src\\core\\app.cpp:99:4\n"
        "ERROR: linker failure\n"
    )
    ctx_items = parser.parse(ctx_log)
    assert len(ctx_items) == 1
    assert ctx_items[0].location is not None
    assert ctx_items[0].location.file == "C:\\repo\\src\\core\\app.cpp"
    assert ctx_items[0].location.line == 99
    assert ctx_items[0].location.column == 4

    # Root-level Windows file path in _ANY_FILE_LINE_RE
    m = _ANY_FILE_LINE_RE.search("at C:\\app.cpp:12")
    assert m is not None
    assert m.group("file") == "C:\\app.cpp"
    assert m.group("line") == "12"


# ---------------------------------------------------------------------------
# 3. Passing-log false-positive suppression
# ---------------------------------------------------------------------------


def test_go_passing_test_run_suppresses_log_line_false_positives() -> None:
    parser = GoParser()

    # Verbose passing run with `file.go:line:col: msg` application log output
    verbose_passing = _clean(
        "=== RUN   TestServer\n"
        "main.go:42:10: starting server on :8080\n"
        "--- PASS: TestServer (0.01s)\n"
        "PASS\n"
        "ok  \tgithub.com/acme/app\t0.015s\n"
    )
    assert parser.detect(verbose_passing) > 0.0
    assert parser.parse(verbose_passing) == []

    # Non-verbose passing run with `file.go:line:col: msg` log output
    quiet_passing = _clean(
        "main.go:42:10: starting server on :8080\n"
        "PASS\n"
        "ok\tgithub.com/acme/app\t0.015s\n"
    )
    assert parser.parse(quiet_passing) == []

    # Mixed pass + fail run: log line inside passing TestA must not be flagged as compile error
    mixed_run = _clean(
        "=== RUN   TestA\n"
        "main.go:42:10: starting server\n"
        "--- PASS: TestA (0.01s)\n"
        "=== RUN   TestB\n"
        "    b_test.go:12: expected 1, got 2\n"
        "--- FAIL: TestB (0.02s)\n"
        "FAIL\n"
        "FAIL\tgithub.com/acme/app\t0.045s\n"
    )
    items = parser.parse(mixed_run)
    assert len(items) == 1
    assert items[0].target == "TestB"
    assert items[0].error_type == "GoTestFailure"

    # Multi-package run where pkg1 passes and pkg2 fails to compile: MUST still report compile error
    mixed_pkg_compile = _clean(
        "ok  \tgithub.com/acme/pkg1\t0.012s\n"
        "# github.com/acme/pkg2\n"
        "pkg2/foo.go:10:5: undefined: MissingSymbol\n"
        "FAIL\tgithub.com/acme/pkg2 [build failed]\n"
    )
    c_items = parser.parse(mixed_pkg_compile)
    assert len(c_items) == 1
    assert c_items[0].error_type == "GoCompileError"
    assert c_items[0].location is not None
    assert c_items[0].location.format() == "pkg2/foo.go:10:5"


def test_pytest_passing_summary_suppresses_tb_line_false_positives() -> None:
    parser = PytestParser()

    passing_log = _clean(
        "============================= test session starts ==============================\n"
        "collected 5 items\n"
        "\n"
        "tests/test_ok.py::test_one PASSED\n"
        "tests/test_ok.py:42: ValueError: logged error from app stdout\n"
        "tests/test_ok.py::test_two PASSED\n"
        "\n"
        "============================== 5 passed in 0.12s ===============================\n"
    )
    assert parser.detect(passing_log) >= 0.7
    assert parser.parse(passing_log) == []

    # Real --tb=line failure with failing summary footer MUST still be extracted
    failing_tb_line = _clean(
        "============================= test session starts ==============================\n"
        "tests/test_bad.py:42: ValueError: bad input\n"
        "========================= 1 failed, 4 passed in 0.12s ==========================\n"
    )
    f_items = parser.parse(failing_tb_line)
    assert len(f_items) == 1
    assert f_items[0].error_type == "ValueError"
    assert f_items[0].location is not None
    assert f_items[0].location.format() == "tests/test_bad.py:42"

    # Truncated --tb=line log without summary footer MUST still be extracted
    truncated_tb_line = _clean(
        "============================= test session starts ==============================\n"
        "tests/test_trunc.py:19: RuntimeError: connection reset\n"
    )
    t_items = parser.parse(truncated_tb_line)
    assert len(t_items) == 1
    assert t_items[0].error_type == "RuntimeError"


# ---------------------------------------------------------------------------
# 4. GenericParser.detect() performance on 25k passing lines (< 15 ms)
# ---------------------------------------------------------------------------


def test_generic_parser_detect_25k_passing_lines_fast() -> None:
    lines = [
        LogLine(
            raw_line_no=i + 1,
            text=f"2026-12-29T12:00:00Z INFO [worker-{i % 8}] processed src/pkg/mod_{i % 50}.py in 1.{i % 10}ms ok",
        )
        for i in range(25_000)
    ]
    log = CleanedLog(
        source="perf.log",
        lines=lines,
        raw_line_count=25_000,
        noise_lines_removed=0,
    )
    parser = GenericParser()

    samples_ms: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        score = parser.detect(log)
        samples_ms.append((time.perf_counter() - t0) * 1000)
        assert score == 0.0

    median_ms = sorted(samples_ms)[2]
    assert median_ms < 15.0, f"GenericParser.detect() median on 25k lines was {median_ms:.2f} ms (expected < 15 ms)"
