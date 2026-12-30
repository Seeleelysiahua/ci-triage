"""Unit tests for the ShellCheck/Hadolint/Biome parser (`ci_triage.parsers.lint_ext_parser`)."""

from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.lint_ext_parser import LintExtParser

FIXTURES = Path(__file__).parent / "fixtures" / "lint_ext"
P = LintExtParser()


def run(text: str | bytes):
    log = clean_log(text, source="t.log", parse_timestamps=False)
    return P.detect(log), P.parse(log)


def test_metadata() -> None:
    assert P.name == "lint-ext"
    assert P.aliases == ("shellcheck", "biome", "hadolint")
    assert P.priority == 80


def test_shellcheck_hadolint_fixture() -> None:
    raw = (FIXTURES / "shellcheck_hadolint_fail.log").read_bytes()
    assert raw.count(b"\n") > 3200
    score, items = run(raw)
    assert score >= 0.9
    counts = Counter(i.framework for i in items)
    # 300 TTY errors + 300 GCC warnings + 1 GCC error; 300 + 1 hadolint; style/info ignored
    assert counts == {"shellcheck": 601, "hadolint": 301}
    first = items[0]
    assert first.error_code == "SC2086"
    assert first.location is not None and first.location.format() == "scripts/deploy_0.sh:10"
    assert "Double quote" in first.message
    assert any("rm -rf" in c for c in first.context)
    assert not any(i.error_code in ("SC2006", "DL3059") for i in items)
    win = [i for i in items if i.location and i.location.file.startswith("C:")]
    assert {(w.framework, w.error_code) for w in win} == {("shellcheck", "SC1073"), ("hadolint", "DL3002")}


def test_biome_fixture() -> None:
    raw = (FIXTURES / "biome_fail.log").read_bytes()
    assert raw.count(b"\n") > 3200
    score, items = run(raw)
    assert score >= 0.9
    assert len(items) == 751
    assert {i.framework for i in items} == {"biome"}
    first = items[0]
    assert first.error_code == "lint/correctness/noUnusedVariables"
    assert first.location is not None and first.location.format() == "src/mod_0.ts:14:5"
    assert first.message == "This variable v0 is unused."
    fmt = next(i for i in items if i.error_code == "format")
    assert fmt.location is not None and fmt.location.line is None
    assert any(i.error_code == "lint/style/useConst" and "never reassigned" in i.message for i in items)
    assert items[-1].location is not None and items[-1].location.file == "C:\\repo\\src\\win.ts"


def test_shellcheck_tty_and_gcc() -> None:
    tty = (
        "In scripts/deploy.sh line 42:\n"
        "rm -rf $DIR/*\n"
        "       ^-- SC2086 (warning): Double quote to prevent globbing.\n"
    )
    _, items = run(tty)
    assert len(items) == 1 and items[0].location.format() == "scripts/deploy.sh:42"
    assert items[0].error_code == "SC2086"
    _, items = run("scripts/deploy.sh:42:10: error: Double quote [SC2086]\n")
    assert items[0].location.format() == "scripts/deploy.sh:42:10"
    _, items = run("scripts/a.sh:1:1: note: Tip [SC2148]\n")
    assert items == []


def test_hadolint() -> None:
    _, items = run("Dockerfile:12 DL3008 error: Pin versions in apt get install.\n")
    assert items[0].framework == "hadolint" and items[0].location.format() == "Dockerfile:12"
    _, items = run("build/app.dockerfile:3 SC2086 warning: Double quote.\n")
    assert len(items) == 1
    _, items = run("README.md:3 DL3008 error: not a dockerfile\n")
    assert items == []


def test_passing_logs() -> None:
    for text in (
        "Checked 42 files in 12ms. No fixes applied.\n",
        "shellcheck scripts/*.sh\nAll good\n",
        "In the end all passed line 3:\nok\n",
    ):
        _, items = run(text)
        assert items == []
    assert run("Checked 42 files in 12ms. No fixes applied.\n")[0] == 0.0


def test_redos_guard() -> None:
    evil = [
        "In " + "a line " * 20000 + ":",
        "a:1:1: error: " + "x [SC1234] " * 20000,
        "Dockerfile" * 20000 + ":1 DL3008 error: m",
        "a.ts:1:1 lint/" + "a/" * 20000 + " ━",
        "a:" + "9" * 20000 + ":1: error: m [SC1234]",
        "x:" + "1" * 5000 + " DL3008 error: m",
    ]
    t0 = time.perf_counter()
    run("\n".join(evil) + "\n")
    assert time.perf_counter() - t0 < 0.1 * 5  # generous CI bound; each line is linear
    t0 = time.perf_counter()
    run(evil[0] + "\n" + evil[3] + "\n")
    assert time.perf_counter() - t0 < 0.1
