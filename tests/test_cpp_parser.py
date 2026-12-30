"""Tests for native C/C++ (GCC/Clang/MSVC), Linker, CMake & CTest parser."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.cpp_parser import CppBuildParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "cpp"


def test_gcc_cmake_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "gcc_cmake_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="gcc_cmake_fail.log")
    parser = CppBuildParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 3

    cmake_it, gcc_it, ld_it = items
    assert cmake_it.error_type == "CMakeError"
    assert cmake_it.location is not None
    assert cmake_it.location.file == "CMakeLists.txt"
    assert cmake_it.location.line == 42
    assert "OpenSSL" in cmake_it.message

    assert gcc_it.error_type == "CompileError"
    assert gcc_it.location is not None
    assert gcc_it.location.file == "src/crypto/signer.cpp"
    assert gcc_it.location.line == 128
    assert gcc_it.location.column == 19
    assert "EVP_DigestSignInit_ex" in gcc_it.message

    assert ld_it.error_type == "LinkerError"
    assert ld_it.location is not None
    assert ld_it.location.file == "src/net/tls_client.cpp"
    assert ld_it.location.line == 74
    assert "SSL_CTX_set_min_proto_version" in ld_it.message


def test_msvc_ctest_windows_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "msvc_ctest_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="msvc_ctest_fail.log")
    parser = CppBuildParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 4

    c_err, lnk_err, ct1, ct2 = items
    assert c_err.error_code == "C2065"
    assert c_err.location is not None
    assert c_err.location.file == "C:\\repo\\engine\\src\\tensor.cpp"
    assert c_err.location.line == 91
    assert c_err.location.column == 12

    assert lnk_err.error_code == "LNK2019"
    assert lnk_err.error_type == "LinkerError"

    assert ct1.target == "auth_unit_test"
    assert "Failed" in ct1.message
    assert ct2.target == "parser_fuzz_test"
    assert "SEGFAULT" in ct2.message


def test_passing_cpp_ctest_produces_zero_failures() -> None:
    parser = CppBuildParser()
    log = clean_log(
        "[100%] Built target app\n"
        "100% tests passed, 0 tests failed out of 42\n",
        source="cpp_ok.log",
    )
    assert parser.parse(log) == []


def test_cpp_parser_redos_guard() -> None:
    parser = CppBuildParser()
    evil = "\n".join(
        [
            "a:" * 4000 + "error: boom",
            "x(" * 3000 + "): error C2065: boom",
            "CMake Error at " + "a:" * 3000,
        ]
    )
    log = clean_log(evil, source="evil_cpp.log")
    t0 = time.perf_counter()
    parser.detect(log)
    parser.parse(log)
    assert (time.perf_counter() - t0) * 1000.0 < 100.0
