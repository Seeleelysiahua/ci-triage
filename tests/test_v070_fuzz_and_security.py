"""v0.7.0 adversarial ReDoS, dirty-input, 10k-line latency, and zero-dep AST audit."""

from __future__ import annotations

import ast
from pathlib import Path
import sys
import time

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.completions import generate_completion
from ci_triage.hints import classify_failure
from ci_triage.introspect import list_parsers_data
from ci_triage.models import FailureItem
from ci_triage.parsers import create_default_registry

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_PKG_DIR = _REPO_ROOT / "src" / "ci_triage"
_ALL_PARSERS = create_default_registry().all_parsers()

_UNIFORM_DIRTY_LINES: list[tuple[str, str]] = [
    ("spaces_5500", "ERROR: " + " " * 5_500 + "FAILED"),
    ("colons_5500", "ERROR: " + ":" * 5_500 + " fail"),
    ("brackets_5500", "[" * 2_750 + "]" * 2_750 + " ERROR: FAIL"),
    ("braces_5500", "{" * 2_750 + "}" * 2_750 + " ERROR: FAIL"),
    ("quotes_5500", "FAIL " + '"' * 2_750 + "'" * 2_750 + " ERROR"),
    ("parens_5500", "ERROR: " + "(" * 2_750 + ")" * 2_750 + ": error"),
    ("slashes_5500", "ERROR: " + "/" * 5_500 + ":1:1: fail"),
    ("dirty_ctrl_ansi", "\x00\x01\x02\x07\x08\x1b[31;1m\ufffd\r" * 400 + "ERROR: boom"),
]

_V070_PARSER_TORTURE: list[tuple[str, str, str]] = [
    ("py-static", "mypy_colons", "src/app.py:" + ":" * 5_500 + ": error: boom"),
    ("py-static", "mypy_brackets", "src/app.py:1: error: " + "[" * 2_750 + "]" * 2_750),
    ("py-static", "pyright_spaces", " " * 5_500 + "src/app.py:1:1 - error: x"),
    ("py-static", "pyright_quotes", "  src/app.py:1:1 - error: " + '"' * 2_750 + "'" * 2_750),
    ("py-static", "flake8_colons", "src/app.py:1:1: " + ":" * 5_500),
    ("infra", "ansible_spaces", "fatal: [web01]: FAILED! => " + " " * 5_500 + "x"),
    ("infra", "ansible_braces", "fatal: [web01]: FAILED! => " + "{" * 2_750 + "}" * 2_750),
    ("infra", "ansible_recap_colons", ":" * 5_500 + " ok=1 changed=0 unreachable=0 failed=1"),
    ("infra", "helm_colons", "Error: template: " + ":" * 5_500 + " bad"),
    ("infra", "kubectl_quotes", 'error: error validating "' + '"' * 5_500 + '": bad'),
]

_HINTS_TORTURE: list[tuple[str, str]] = [
    ("exit_status_spaces", "exited with status" + " " * 5_500 + "999"),
    ("status_spaces", "status" + " " * 5_500 + "999"),
    ("colons", "status" + ":" * 5_500 + "999"),
    ("brackets", "exit code " + "[" * 2_750 + "]" * 2_750),
    ("quotes", "error " + '"' * 2_750 + "'" * 2_750),
    ("braces", "status " + "{" * 2_750 + "}" * 2_750),
]


# --- 1. Targeted ReDoS Torture on v0.7.0 Parsers & Hints (< 100 ms) ---


@pytest.mark.parametrize(
    ("parser_name", "label", "payload"),
    _V070_PARSER_TORTURE,
    ids=[f"{p}_{lbl}" for p, lbl, _ in _V070_PARSER_TORTURE],
)
def test_v070_targeted_parser_redos_torture(parser_name: str, label: str, payload: str) -> None:
    parser = create_default_registry().get(parser_name)
    assert parser is not None
    cleaned = clean_log(payload + "\n", source=label, parse_timestamps=False)
    t0 = time.perf_counter()
    score = parser.detect(cleaned)
    items = parser.parse(cleaned)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert 0.0 <= score <= 1.0 and isinstance(items, list)
    assert elapsed_ms < 100.0, f"{parser_name} ReDoS on {label}: {elapsed_ms:.1f}ms (budget 100ms)"


@pytest.mark.parametrize(("label", "payload"), _HINTS_TORTURE, ids=[lbl for lbl, _ in _HINTS_TORTURE])
def test_v070_hints_redos_torture(label: str, payload: str) -> None:
    item = FailureItem(framework="generic", target="t", message=payload, context=[payload])
    t0 = time.perf_counter()
    classify_failure(item)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"classify_failure ReDoS on {label}: {elapsed_ms:.1f}ms (budget 100ms)"


# --- 2. Uniform All-18-Parser ReDoS & Dirty-Input Audit ---


def test_default_registry_has_18_parsers_including_v070() -> None:
    names = {p.name for p in _ALL_PARSERS}
    assert len(_ALL_PARSERS) >= 18
    assert {"py-static", "infra"}.issubset(names)


@pytest.mark.parametrize("parser", _ALL_PARSERS, ids=[p.name for p in _ALL_PARSERS])
def test_all_18_parsers_uniform_redos_and_dirty_input(parser) -> None:
    for label, line in _UNIFORM_DIRTY_LINES:
        cleaned = clean_log(line + "\n", source=label, parse_timestamps=False)
        t0 = time.perf_counter()
        score, items = parser.detect(cleaned), parser.parse(cleaned)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert 0.0 <= score <= 1.0 and isinstance(items, list)
        assert elapsed_ms < 100.0, f"{parser.name} took {elapsed_ms:.1f}ms on {label} (budget 100ms)"


# --- 3. 10,000-Line Latency Benchmarks (< 500 ms) ---


def _build_10k_v070_log(kind: str) -> str:
    if kind == "mypy":
        lines = [f"LOG: checking module_{i % 50}.py ({i}/10000)" for i in range(9_997)] + [
            'src/app.py:42:12: error: Argument 1 has incompatible type "str"; expected "int"  [arg-type]',
            "src/app.py:42: note: See docs for details",
            "Found 1 error in 1 file (checked 500 source files)",
        ]
    elif kind == "pyright":
        lines = [f"  analyzing src/pkg_{i % 50}/mod_{i}.py" for i in range(9_997)] + [
            '  /repo/src/app.py:42:12 - error: Type "str" is not assignable to type "int" (reportAssignmentType)',
            '    "str" is not assignable to "int"',
            "1 error, 0 warnings, 0 informations",
        ]
    elif kind == "ansible":
        lines = [f"ok: [web-{i % 20:02d}] => (item=pkg-{i})" for i in range(9_997)] + [
            "TASK [Deploy application container] ********************************************",
            'fatal: [web-01]: FAILED! => {"changed": false, "msg": "Image pull failed"}',
            "web-01 : ok=12 changed=1 unreachable=0 failed=1",
        ]
    elif kind == "helm":
        lines = [f"install.go:214: [debug] processing template resource-{i}.yaml" for i in range(9_998)] + [
            'Error: template: mychart/templates/deployment.yaml:42:18: executing "deployment.yaml": nil pointer',
            "Error: UPGRADE FAILED: template: mychart/templates/deployment.yaml:42:18: nil pointer",
        ]
    else:
        lines = [f"deployment.apps/svc-{i % 50} configured (pass {i})" for i in range(9_998)] + [
            'Error from server (Forbidden): deployments.apps "api" is forbidden: User "ci" cannot patch',
            'error: error validating "k8s/deploy.yaml": error validating data: field not found',
        ]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("kind", ["mypy", "pyright", "ansible", "helm", "kubectl"])
def test_10k_line_v070_benchmarks(kind: str) -> None:
    log_text = _build_10k_v070_log(kind)
    assert log_text.count("\n") >= 10_000
    t0 = time.perf_counter()
    report = analyze_text(log_text, source=f"{kind}_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 500.0, f"{kind} 10k-line took {elapsed_ms:.1f}ms (budget 500ms)"
    assert report.status == "failed" and kind in report.frameworks and len(report.failures) >= 1


# --- 4. Zero-Third-Party-Dependency AST Check & v0.7.0 Surface Sanity ---


def test_zero_third_party_dependencies_ast() -> None:
    allowed = sys.stdlib_module_names | {"ci_triage"}
    py_files = sorted(_SRC_PKG_DIR.rglob("*.py"))
    assert len(py_files) >= 30
    offenders: list[tuple[str, str]] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed:
                        offenders.append((str(py_file.relative_to(_REPO_ROOT)), top))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if top not in allowed:
                    offenders.append((str(py_file.relative_to(_REPO_ROOT)), top))
    assert offenders == [], f"Non-stdlib imports detected in src/ci_triage: {offenders}"


def test_v070_introspect_and_completions_smoke() -> None:
    data = list_parsers_data()
    assert len(data["parsers"]) >= 18
    for shell in ("bash", "zsh", "fish"):
        t0 = time.perf_counter()
        script = generate_completion(shell)
        assert (time.perf_counter() - t0) * 1000.0 < 100.0
        assert "py-static" in script and "infra" in script
