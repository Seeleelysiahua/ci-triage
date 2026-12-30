"""Unit tests for the JUnit XML parser (`ci_triage.parsers.junit_xml_parser`)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.junit_xml_parser import JUnitXmlParser

FIXTURES = Path(__file__).parent / "fixtures" / "junit"
PARSER = JUnitXmlParser()


def _parse(text: str, **kw):
    return PARSER.parse(clean_log(text), **kw)


def test_metadata() -> None:
    assert PARSER.name == "junit"
    assert PARSER.aliases == ("junit-xml", "xunit-xml")
    assert PARSER.priority == 92


def test_multi_suite_fixture() -> None:
    log = clean_log((FIXTURES / "multi_suite_fail.xml").read_bytes())
    assert PARSER.detect(log) == 0.98
    items = PARSER.parse(log)

    # 3 failures + 1 error across nested suites, none double-counted; skipped/passing ignored
    assert [i.target for i in items] == [
        "tests.test_billing.TestInvoice::test_total_with_tax",
        "tests.test_billing.TestGateway::test_charge_timeout",
        "tests.test_auth::test_token_expiry",
        "Cart component::applies discount code",
    ]
    assert all(i.framework == "junit" for i in items)

    by_name = {i.target.split("::")[1]: i for i in items}
    inv = by_name["test_total_with_tax"]
    assert inv.error_type == "AssertionError"
    assert inv.message == "assert 107.0 == 108.0"
    assert inv.location is not None
    assert inv.location.file == "/app/src/billing/invoice.py" and inv.location.line == 77

    gw = by_name["test_charge_timeout"]
    assert gw.error_type == "TimeoutError"
    assert gw.location is not None and gw.location.line == 140

    tok = by_name["test_token_expiry"]
    assert tok.error_type == "KeyError"
    assert tok.message.startswith("Traceback")  # no message attr -> first body line

    js = by_name["applies discount code"]
    assert js.error_type == "Error"
    assert js.location is not None
    assert js.location.file == "/repo/web/src/Cart.test.tsx"
    assert (js.location.line, js.location.column) == (57, 31)  # node_modules frame skipped


def test_namespaced_root_testsuite() -> None:
    xml = (
        '<?xml version="1.0"?>\n'
        '<testsuite xmlns="http://example.org/junit" name="s">\n'
        '  <testcase classname="a.B" name="t1"><error>boom happened\nsecond</error></testcase>\n'
        '  <testcase name="t2"><failure/></testcase>\n'
        "</testsuite>\n"
    )
    log = clean_log(xml)
    assert PARSER.detect(log) == 0.98
    items = PARSER.parse(log)
    assert [i.target for i in items] == ["a.B::t1", "t2"]
    assert items[0].error_type == "Error" and items[0].message == "boom happened"
    assert items[1].error_type == "AssertionError" and items[1].message == "t2"
    assert items[1].location is None


def test_testcase_file_line_attributes_win() -> None:
    xml = (
        '<testsuite name="s"><testcase classname="c" name="n" file="tests/x_test.py" line="9">'
        '<failure message="bad">File "other.py", line 1</failure></testcase></testsuite>'
    )
    (item,) = _parse(xml)
    assert item.location is not None
    assert (item.location.file, item.location.line) == ("tests/x_test.py", 9)


def test_go_body_location_and_context_limit() -> None:
    body = "\n".join(f"line {i}" for i in range(40)) + "\n    calc_test.go:42: expected 3"
    xml = f'<testsuite><testcase name="TestCalc"><failure>{body}</failure></testcase></testsuite>'
    (item,) = _parse(xml, max_context=4)
    assert item.location is not None
    assert (item.location.file, item.location.line) == ("calc_test.go", 42)
    assert 0 < len(item.context) <= 6


def test_passing_and_skipped_returns_empty() -> None:
    xml = (
        '<testsuites><testsuite name="s">'
        '<testcase classname="c" name="ok"/>'
        '<testcase classname="c" name="skip"><skipped/></testcase>'
        "</testsuite></testsuites>"
    )
    log = clean_log(xml)
    assert PARSER.detect(log) == 0.98
    assert PARSER.parse(log) == []


def test_malformed_xml_does_not_crash() -> None:
    xml = '<testsuite><testcase name="a"><failure>oops</testcase>'
    log = clean_log(xml)
    assert PARSER.detect(log) == 0.98
    assert PARSER.parse(log) == []


def test_non_xml_logs_not_detected() -> None:
    for text in (
        "",
        "FAILED tests/test_a.py::test_x - assert 1 == 2\n",
        "Run tests\n<testsuite> mentioned in a plain log line\n",
        '<?xml version="1.0"?>\n<project><module/></project>\n',
        "<html><body>testcase</body></html>",
    ):
        assert PARSER.detect(clean_log(text)) == 0.0, text


def test_redos_guard() -> None:
    nasty = "a" * 200_000 + ".py:" + "9" * 50_000
    xml = (
        '<testsuite><testcase name="t"><failure message="m">'
        + nasty
        + "\n"
        + 'File "' + "x" * 100_000
        + "</failure></testcase></testsuite>"
    )
    log = clean_log(xml)
    start = time.perf_counter()
    PARSER.detect(log)
    PARSER.parse(log)
    assert time.perf_counter() - start < 0.05
