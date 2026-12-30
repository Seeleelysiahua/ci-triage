"""Security, ReDoS, fuzz, and zero-dependency audit tests for v0.9.0 modules."""

from __future__ import annotations

import ast
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from ci_triage.batch import BatchCluster, BatchReport, BatchSummary
from ci_triage.cleaner import clean_log
from ci_triage.formatters.chat_fmt import (
    DISCORD_DESC_LIMIT, DISCORD_FIELD_NAME_LIMIT, DISCORD_FIELD_VALUE_LIMIT,
    DISCORD_FOOTER_LIMIT, DISCORD_MAX_FIELDS, DISCORD_TITLE_LIMIT,
    SLACK_HEADER_LIMIT, SLACK_MAX_BLOCKS, SLACK_SECTION_LIMIT,
    format_analysis_discord, format_analysis_slack, format_batch_slack, format_diff_slack,
)
from ci_triage.history import query_history, record_run
from ci_triage.models import (
    AnalysisReport, AnalysisSummary, DiffEntry, DiffReport, DiffSummary,
    FailureItem, Location, ThresholdSpec,
)
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.junit_xml_parser import JUnitXmlParser
from ci_triage.parsers.lint_ext_parser import LintExtParser

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "ci_triage"
SQLI_PAYLOADS = ("'; DROP TABLE runs; --", "' OR 1=1 --", "a\x00b; DELETE FROM runs;--")


def _report(failures: list[FailureItem], *, source: str = "ci.log") -> AnalysisReport:
    st = "failed" if failures else "passed"
    return AnalysisReport(
        source=source, status=st, frameworks=["pytest"],
        summary=AnalysisSummary(100, 90, 10, sum(f.occurrences for f in failures), len(failures), 1.5),
        failures=failures,
    )


# --- 1. chat_fmt.py ---

def test_chat_fmt_long_inputs_control_chars_and_100_failures() -> None:
    ctrl = "bad\x00\x07\x1b[31m\r\n<script>&>"
    items = [
        FailureItem(
            framework="pytest", target=f"{ctrl}_{'t' * 10_000}_{i}",
            message=f"{ctrl}_{'m' * 10_000}_{i}", location=Location(f"{'d/' * 500}f.py", i + 1),
            context=[f"{'c' * 10_000}\n\x00"], occurrences=2,
        )
        for i in range(110)
    ]
    rep = _report(items, source=f"{ctrl}_{'s' * 10_000}")

    slack = json.loads(format_analysis_slack(rep, max_items=120))
    assert len(slack["blocks"]) <= SLACK_MAX_BLOCKS
    for blk in slack["blocks"]:
        if blk["type"] == "header":
            assert len(blk["text"]["text"]) <= SLACK_HEADER_LIMIT
        elif blk["type"] == "section":
            txt = blk["text"]["text"]
            assert len(txt) <= SLACK_SECTION_LIMIT and "<script>" not in txt and "&lt;script&gt;" in txt
        elif blk["type"] == "context":
            assert all(len(el["text"]) <= SLACK_SECTION_LIMIT for el in blk["elements"])

    discord = json.loads(format_analysis_discord(rep, max_items=120))
    assert 1 <= len(discord["embeds"]) <= 10
    emb = discord["embeds"][0]
    assert len(emb["title"]) <= DISCORD_TITLE_LIMIT and len(emb["description"]) <= DISCORD_DESC_LIMIT
    assert len(emb["footer"]["text"]) <= DISCORD_FOOTER_LIMIT and len(emb["fields"]) <= DISCORD_MAX_FIELDS
    for fld in emb["fields"]:
        assert len(fld["name"]) <= DISCORD_FIELD_NAME_LIMIT and len(fld["value"]) <= DISCORD_FIELD_VALUE_LIMIT


def test_chat_fmt_discord_total_embed_char_limit() -> None:
    items = [FailureItem("pytest", "t" * 500, "m" * 1000) for _ in range(10)]
    emb = json.loads(format_analysis_discord(_report(items, source="s" * 5000)))["embeds"][0]
    total = (
        len(emb["title"]) + len(emb["description"]) + len(emb["footer"]["text"])
        + sum(len(f["name"]) + len(f["value"]) for f in emb["fields"])
    )
    assert total <= 6000


def test_chat_fmt_diff_and_batch_slack_edge_cases() -> None:
    empty_diff = DiffReport(
        "b" * 10_000, "c" * 10_000, ThresholdSpec(min_pct=10.0),
        DiffSummary(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, None), [], [], [],
    )
    p_empty = json.loads(format_diff_slack(empty_diff, max_items=0))
    assert "NO REGRESSIONS" in p_empty["text"] and len(p_empty["blocks"]) <= SLACK_MAX_BLOCKS

    regs = [DiffEntry(f"<step_{'x' * 5000}_{i}>", "step", 100.0, 500.0, 400.0, 400.0) for i in range(100)]
    big_diff = DiffReport(
        "base", "curr", ThresholdSpec(min_delta_ms=50.0),
        DiffSummary(100, 100, 0, 0, 0, 10000.0, 50000.0, 40000.0, 400.0), regs, [], [],
    )
    p_big = json.loads(format_diff_slack(big_diff, max_items=100))
    assert len(p_big["blocks"]) <= SLACK_MAX_BLOCKS
    assert all(len(b["text"]["text"]) <= SLACK_SECTION_LIMIT for b in p_big["blocks"] if b["type"] == "section")

    assert "PASSED" in json.loads(format_batch_slack(BatchReport(BatchSummary(2, 0, 2, 0, 0, 1.0), [], [])))["text"]
    clusters = [
        BatchCluster("f" * 5000, FailureItem("pytest", "t" * 5000, "m" * 5000), ["a.log", "b.log"])
        for _ in range(100)
    ]
    b_big = json.loads(format_batch_slack(BatchReport(BatchSummary(2, 2, 0, 100, 100, 5.0), [], clusters), max_items=100))
    assert len(b_big["blocks"]) <= SLACK_MAX_BLOCKS
    assert all(len(b["text"]["text"]) <= SLACK_SECTION_LIMIT for b in b_big["blocks"] if b["type"] == "section")


# --- 2. history.py ---

def test_history_sqli_nul_bytes_and_recurring_counts(tmp_path: Path) -> None:
    db = tmp_path / "history.db"
    for payload in SQLI_PAYLOADS:
        item = FailureItem("pytest", target=payload, message=payload, occurrences=2)
        assert record_run(_report([item], source=payload), db_path=db, branch=payload, commit_sha=payload) >= 1

    assert query_history(db_path=db, limit=20)["summary"]["total_runs"] == len(SQLI_PAYLOADS)
    or_hist = query_history(db_path=db, branch="' OR 1=1 --")
    assert or_hist["summary"]["total_runs"] == 1 and or_hist["runs"][0]["source"] == "' OR 1=1 --"

    rec = FailureItem("pytest", "tests/test_a.py::test_x", "boom", occurrences=3)
    for _ in range(3):
        record_run(_report([rec]), db_path=db, branch="main", commit_sha="deadbeef")
    top = query_history(db_path=db, branch="main")["top_recurring_failures"]
    assert len(top) == 1 and top[0]["seen_runs"] == 3 and top[0]["total_occurrences"] == 9


def test_history_empty_and_corrupt_db(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    assert query_history(db_path=missing)["summary"]["total_runs"] == 0 and not missing.exists()
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert query_history(db_path=empty)["summary"]["total_runs"] == 0
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"NOT A SQLITE DB \x00\xff\xfe" * 64)
    assert query_history(db_path=corrupt)["summary"]["total_runs"] == 0
    with pytest.raises(sqlite3.DatabaseError):
        record_run(_report([]), db_path=corrupt)


def test_history_db_path_with_uri_special_chars(tmp_path: Path) -> None:
    db = tmp_path / "ci?mode=rw#frag.db"
    record_run(_report([]), db_path=db, branch="main")
    assert query_history(db_path=db)["summary"]["total_runs"] == 1


# --- 3. junit_xml_parser.py ---

def test_junit_malformed_xxe_deep_nesting_huge_attrs_and_passing() -> None:
    p = JUnitXmlParser()
    for bad in ("", "<testsuite><testcase>", "<?xml version='1.0'?><testsuite><unclosed"):
        assert p.parse(clean_log(bad, source="bad.xml", parse_timestamps=False)) == []

    xxe = (
        '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<testsuite><testcase name="t"><failure>&xxe;</failure></testcase></testsuite>'
    )
    assert all("root:" not in i.message for i in p.parse(clean_log(xxe, source="x.xml", parse_timestamps=False)))

    deep = '<?xml version="1.0"?>' + "<testsuite>" * 350 + '<testcase name="leaf"><failure>x</failure></testcase>' + "</testsuite>" * 350
    deep_items = p.parse(clean_log(deep, source="deep.xml", parse_timestamps=False))
    assert len(deep_items) == 1 and deep_items[0].target == "leaf"

    huge = (
        f'<?xml version="1.0"?><testsuite><testcase classname="{"c" * 20_000}" name="{"n" * 20_000}" '
        f'file="{"f" * 20_000}.py" line="42"><failure message="{"m" * 20_000}">body</failure></testcase></testsuite>'
    )
    assert len(p.parse(clean_log(huge, source="huge.xml", parse_timestamps=False))) == 1

    ok = clean_log('<?xml version="1.0"?><testsuite tests="2"><testcase name="a"/><testcase name="b"/></testsuite>', source="ok.xml", parse_timestamps=False)
    assert p.detect(ok) > 0.9 and p.parse(ok) == []


def test_junit_10k_lines_performance() -> None:
    p = JUnitXmlParser()
    cases = [f'<testcase classname="pkg.mod" name="test_{i}" time="0.001"/>' for i in range(9960)]
    fails = [f'<testcase classname="pkg.mod" name="fail_{i}" file="a.py" line="{i+1}"><failure message="e{i}">err</failure></testcase>' for i in range(40)]
    log = clean_log('<?xml version="1.0"?>\n<testsuite tests="10000">\n' + "\n".join(cases + fails) + "\n</testsuite>\n", source="10k.xml", parse_timestamps=False)
    t0 = time.perf_counter()
    assert p.detect(log) > 0.9 and len(p.parse(log)) == 40
    assert (time.perf_counter() - t0) * 1000 < 300.0


@pytest.mark.parametrize("bad_line", ["9" * 5000, "²"])
def test_junit_integer_dos_and_unicode_digit_line_attr(bad_line: str) -> None:
    xml = f'<?xml version="1.0"?><testsuite><testcase name="t" file="a.py" line="{bad_line}"><failure>x</failure></testcase></testsuite>'
    assert len(JUnitXmlParser().parse(clean_log(xml, source="int.xml", parse_timestamps=False))) == 1


def test_junit_file_line_regex_redos() -> None:
    xml = '<?xml version="1.0"?><testsuite><testcase name="t"><failure>' + "\n".join(["a." * 200] * 200) + "</failure></testcase></testsuite>"
    log = clean_log(xml, source="redos.xml", parse_timestamps=False)
    t0 = time.perf_counter()
    assert len(JUnitXmlParser().parse(log)) == 1 and (time.perf_counter() - t0) * 1000 < 100.0


def test_junit_rejects_billion_laughs_dtd_fast() -> None:
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz ['
        '<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
        '<testsuite><testcase name="b"><failure>&lol3;</failure></testcase></testsuite>'
    )
    t0 = time.perf_counter()
    assert JUnitXmlParser().parse(clean_log(bomb, source="bomb.xml", parse_timestamps=False)) == []
    assert (time.perf_counter() - t0) * 1000 < 50.0


# --- 4. lint_ext_parser.py ---

@pytest.mark.parametrize("payload", [
    "In " + "a line 1 " * 2000 + "line 123:x",
    " " * 5000 + "^" + "-" * 5000 + " SC2086 (error): " + "x" * 5000,
    "a:1:1: error: " + " [SC1234]" * 2000 + " trailing",
    "Dockerfile" + ":1" * 5000 + " DL3008 error: x",
    "src/a.ts:1:1 lint/a/b/c/d " + "z" * 10_000 + "━━",
    "In foo.sh line " + "9" * 5000 + ":\n^-- SC2086 (error): boom",
    "foo.sh:" + "9" * 5000 + ":" + "9" * 5000 + ": error: boom [SC2086]",
    "Dockerfile:" + "9" * 5000 + " DL3008 error: boom",
    "src/app.ts:" + "9" * 5000 + ":" + "9" * 5000 + " lint/a ━━━\n  × boom",
])
def test_lint_ext_redos_and_5000_digit_int_dos(payload: str) -> None:
    p = LintExtParser()
    log = clean_log(payload, source="torture.log", parse_timestamps=False)
    t0 = time.perf_counter()
    p.detect(log)
    p.parse(log)
    assert (time.perf_counter() - t0) * 1000 < 100.0


def test_lint_ext_windows_paths_and_passing_logs() -> None:
    p = LintExtParser()
    win = "\n".join([
        r"In C:\Users\dev\deploy.sh line 12:", r"echo $FOO", r"     ^-- SC2086 (error): Quote.",
        r"C:\Users\dev\build.sh:42:7: warning: Unused [SC2034]",
        r"C:\repo\docker\Dockerfile:10 DL3008 warning: Pin versions.",
        r"C:\repo\src\index.ts:14:5 lint/correctness/noUnusedVariables ━━━━━━━━━", r"  × Unused.",
    ])
    items = p.parse(clean_log(win, source="win.log", parse_timestamps=False))
    assert [(i.framework, i.location.file if i.location else "") for i in items] == [
        ("shellcheck", r"C:\Users\dev\deploy.sh"), ("shellcheck", r"C:\Users\dev\build.sh"),
        ("hadolint", r"C:\repo\docker\Dockerfile"), ("biome", r"C:\repo\src\index.ts"),
    ]
    ok = "$ shellcheck scripts/*.sh\n$ hadolint Dockerfile\n$ biome check src/\nChecked 42 files in 18ms.\n"
    assert p.parse(clean_log(ok, source="ok.log", parse_timestamps=False)) == []


# --- 5. AST zero-dependency audit & registry sanity ---

def test_ast_zero_third_party_dependencies_and_registry_sanity() -> None:
    violations: list[tuple[str, str]] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            mods = ([a.name.split(".")[0] for a in node.names] if isinstance(node, ast.Import)
                    else [node.module.split(".")[0]] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else [])
            for top in mods:
                if top != "ci_triage" and top not in sys.stdlib_module_names:
                    violations.append((str(path.relative_to(SRC_ROOT)), top))
    assert violations == [], f"Non-stdlib imports detected: {violations}"
    parsers = create_default_registry().all_parsers()
    assert len(parsers) >= 21 and {"junit", "lint-ext"}.issubset({p.name for p in parsers})
