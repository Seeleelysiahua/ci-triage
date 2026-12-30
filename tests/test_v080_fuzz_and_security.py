"""v0.8.0 adversarial ReDoS, security, 10k-line benchmark, and zero-dep AST audit."""

from __future__ import annotations

import ast
import gzip
import sys
import time
import zipfile
from pathlib import Path

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.codeowners import CodeOwners
from ci_triage.io_utils import extract_zip_logs, read_log_bytes
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.e2e_web_parser import E2EWebParser
from ci_triage.platform_ci_ext import parse_extended_platform_marker
from ci_triage.redact import redact_text

_SRC = Path(__file__).resolve().parent.parent / "src" / "ci_triage"
_ALL_PARSERS = create_default_registry().all_parsers()
_LIMIT = 0.1  # 100 ms

def _fast(fn, *args):
    t0 = time.perf_counter()
    out = fn(*args)
    elapsed = time.perf_counter() - t0
    assert elapsed < _LIMIT, f"{fn.__name__} took {elapsed * 1000:.0f} ms"
    return out

# ---------- 1. ReDoS torture ----------
def test_codeowners_redos() -> None:
    co = CodeOwners.from_text(
        "**/**/a/**/b/**/*.py @x\n" + "/" + "/".join(["**", "a"] * 200) + "/**/b/*.py @y\n"
        + "a*" * 400 + "z @z\n" + "*?" * 400 + " @w\n"
    )
    deep = "/".join(["a"] * 500) + "/c.txt"
    deep_py = "/".join(["a", "b"] * 250) + "/x.py"
    for path in (deep, deep_py, "a/" * 499 + "b/" + "a" * 5_000):
        _fast(co.owners_for_path, path)
    _fast(CodeOwners.from_text, ("*" * 2_500 + " " * 2_500 + "@o\n") * 2)
    assert _fast(co.owners_for_path, "a/b/c/d.py") == ["@x"]


_REDACT = {
    "bearer": "Authorization: Bearer " * 500,
    "bearer_spaces": "Authorization:" + " " * 10_000 + "Bearer",
    "pem": "-----BEGIN PRIVATE KEY-----" * 400 + "A" * 100,
    "url": "https://user:" * 800,
    "api_key": "API_KEY=" + " " * 10_000,
    "env_long": "SECRET_TOKEN=" + "a" * 10_000,
}

@pytest.mark.parametrize("label", list(_REDACT))
def test_redact_redos(label: str) -> None:
    out, _ = _fast(redact_text, _REDACT[label])
    assert isinstance(out, str)

def test_redact_still_redacts_synthetic_tokens() -> None:
    gh, slack, stripe = "ghp" + "_" + "A1" * 12, "xoxb" + "-1234-abcd", "sk" + "_live_" + "a1" * 12
    out, n = redact_text(f"{gh} {slack} {stripe}")
    assert n >= 3 and gh not in out and slack not in out and stripe not in out


_E2E = {
    "pw_arrows": "  1) " + "›" * 5_000,
    "pw_arrows_sp": "  1) [chromium] " + " › " * 1_700 + ".spec.ts:1:1",
    "pw_parens": "Running " + "(" * 2_500 + ")" * 2_500,
    "cy_failing": " " * 5_000 + "1 failing",
    "cy_frame": "      at " + "(" * 2_500 + ")" * 2_500 + " x.cy.ts:1:1",
    "pw_tail": "Running 3 tests using 2 workers\n  1) " + "› a " * 1_200 + "\n    Error: " + ":" * 5_000,
}

@pytest.mark.parametrize("label", list(_E2E))
def test_e2e_web_redos(label: str) -> None:
    parser = E2EWebParser()
    log = clean_log(_E2E[label] + "\n", source=label, parse_timestamps=False)
    _fast(parser.detect, log)
    assert isinstance(_fast(parser.parse, log), list)

def test_platform_ext_redos() -> None:
    payloads = [
        "##teamcity[testFailed name='" + "|'" * 10_000 + "'",
        "##teamcity[testFailed name='" + "|" * 10_001,
        "##teamcity[" + "a='|'" * 3_000,
        "[Pipeline] " + "{ (" * 3_300,
        "[Pipeline] " + " " * 10_000 + "}",
        "[" + "2024-01-01T00:00:00" * 600 + "] [Pipeline] }",
    ]
    for p in payloads:
        _fast(parse_extended_platform_marker, p)
    for _ in range(100):  # many [Pipeline] lines
        parse_extended_platform_marker("[Pipeline] { (Build)")
    big = "\n".join(["[Pipeline] { (Stage)", "##teamcity[blockOpened name='|'x|'']"] * 5_000)
    _fast(lambda t: clean_log(t, source="big.log"), big)

# ---------- 2. Uniform all-parser audit ----------
_DIRTY = [
    "ERROR: " + ":" * 5_500 + " fail",
    "[" * 2_750 + "]" * 2_750 + " ERROR: FAIL",
    "ERROR: " + "(" * 2_750 + ")" * 2_750 + ": error",
    "src/a.py:" + "1:" * 2_500 + " error: x",
    "##teamcity[testFailed name='" + "|'" * 2_500,
    "-----BEGIN PRIVATE KEY-----" + "A" * 5_000,
]

def test_registry_has_at_least_19_parsers() -> None:
    assert len(_ALL_PARSERS) >= 19

@pytest.mark.parametrize("parser", _ALL_PARSERS, ids=lambda p: getattr(p, "name", type(p).__name__))
def test_all_parsers_uniform_redos(parser) -> None:
    for i, line in enumerate(_DIRTY):
        log = clean_log(line + "\n", source=f"d{i}", parse_timestamps=False)
        t0 = time.perf_counter()
        score, items = parser.detect(log), parser.parse(log)
        elapsed = time.perf_counter() - t0
        assert elapsed < _LIMIT, f"{parser.name} payload {i}: {elapsed * 1000:.0f} ms"
        assert 0.0 <= score <= 1.0 and isinstance(items, list)
    for raw in (b"", b"\x00" * 4_096, b"\xff\xfe" * 2_048, "\n".join(_DIRTY)):
        log = clean_log(raw, source="x", parse_timestamps=False)
        assert isinstance(parser.parse(log), list)

# ---------- 3. io_utils security ----------
def test_truncated_and_corrupt_compressed(tmp_path: Path) -> None:
    data = gzip.compress(b"hello world\n" * 1_000)
    (tmp_path / "t.gz").write_bytes(data[: len(data) // 2])
    with pytest.raises(ValueError):
        read_log_bytes(tmp_path / "t.gz")
    (tmp_path / "bad.zip").write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    with pytest.raises(ValueError):
        extract_zip_logs(tmp_path / "bad.zip")

def test_zip_traversal_and_null_byte(tmp_path: Path) -> None:
    zp = tmp_path / "evil.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        for name in ("..\\evil.log", "../evil.log", "/abs.log", "C:\\x.log", "a\\..\\b.log", "ok.log"):
            zf.writestr(name, "boom")
        zf.writestr("nul.log", "boom")
    raw = zp.read_bytes().replace(b"nul.log", b"n\x00l.log")
    zp.write_bytes(raw)
    try:
        names = [n.split("!", 1)[1] for n, _ in extract_zip_logs(zp)]
    except ValueError:
        names = []
    assert names in ([], ["ok.log"])
    assert not any(".." in n or "\x00" in n or n.startswith("/") for n in names)

def test_decompression_bombs(tmp_path: Path) -> None:
    (tmp_path / "b.gz").write_bytes(gzip.compress(b"\x00" * 1_000_000))
    with pytest.raises(ValueError, match="bomb"):
        read_log_bytes(tmp_path / "b.gz", max_bytes=512)
    zp = tmp_path / "b.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.log", b"A" * 1_000_000)
    with pytest.raises(ValueError, match="bomb"):
        extract_zip_logs(zp, max_bytes_per_file=512)
    with pytest.raises(ValueError, match="bomb"):
        extract_zip_logs(zp, max_total_bytes=512)

# ---------- 4. 10k-line benchmarks ----------
def _playwright_10k() -> str:
    head = ["Running 2000 tests using 4 workers"]
    blk = lambda i: [  # noqa: E731
        f"  {i}) [chromium] › tests/s{i}.spec.ts:{i}:5 › Suite › case {i}",
        "    Error: expect(received).toBe(expected)", "    Expected: 1", "    Received: 2",
        f"      at tests/s{i}.spec.ts:{i}:5", "", "  ✓  [chromium] › tests/ok.spec.ts:1:1 › passes (10ms)",
        "  noise line one", "  noise line two", "",
    ]
    return "\n".join(head + [ln for i in range(1, 1_001) for ln in blk(i)])

def _cypress_10k() -> str:
    head = ["  Running:  a.cy.ts (1 of 1)", "  1000 passing (1s)", "  1000 failing", ""]
    blk = lambda i: [  # noqa: E731
        f"  {i}) Suite {i}", f"       case {i}:",
        "     AssertionError: Timed out retrying after 4000ms: Expected visible",
        f"      at Context.eval (webpack://app/./cypress/e2e/a{i}.cy.ts:{i}:3)",
        *["      noise line with some more context"] * 5, "",
    ]
    return "\n".join(head + [ln for i in range(1, 1_001) for ln in blk(i)])

@pytest.mark.parametrize("make", [_playwright_10k, _cypress_10k], ids=["playwright", "cypress"])
def test_10k_line_benchmark(make) -> None:
    text = make()
    assert text.count("\n") >= 10_000
    t0 = time.perf_counter()
    report = analyze_text(text, source="bench.log")
    assert time.perf_counter() - t0 < 0.5 and report.failures

# ---------- 5. Zero third-party dependency AST audit ----------
def test_zero_third_party_imports() -> None:
    stdlib = set(sys.stdlib_module_names)
    bad: list[str] = []
    for f in sorted(_SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = (
                [a.name for a in node.names] if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0
                else []
            )
            bad += [f"{f.name}: {m}" for m in mods if m.split(".")[0] not in stdlib | {"ci_triage"}]
    assert not bad, bad
