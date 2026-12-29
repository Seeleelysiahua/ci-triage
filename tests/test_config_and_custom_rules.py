"""Tests for `.ci-triage.toml` config, ignore patterns, CustomRulesParser, and `action.yml`."""

from __future__ import annotations

from pathlib import Path

import pytest

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.config import (
    CustomRule,
    TriageConfig,
    apply_ignore_patterns,
    load_config,
)
from ci_triage.models import FailureItem, Location
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.custom_parser import CustomRulesParser
from ci_triage.registry import ParserRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Config loading (.ci-triage.toml, pyproject.toml fallback, explicit path)
# ---------------------------------------------------------------------------


def test_load_config_discovers_dot_ci_triage_toml(tmp_path: Path) -> None:
    cfg_path = tmp_path / ".ci-triage.toml"
    cfg_path.write_text(
        """
format = "markdown"
max_failures = 12
context = 6
threshold = "20%,2s"
ignore_patterns = [
    "flaky timeout",
    "deprecated API",
]

[[custom_rules]]
name = "acme-cc"
pattern = '^(?P<file>[^:]+):(?P<line>\\d+):(?P<col>\\d+): ACME-(?P<code>\\d+): (?P<msg>.+)$'
error_type = "AcmeCompileError"
""".strip(),
        encoding="utf-8",
    )

    cfg = load_config(cwd=tmp_path)

    assert cfg.source_path == cfg_path
    assert cfg.format == "markdown"
    assert cfg.max_failures == 12
    assert cfg.context == 6
    assert cfg.threshold == "20%,2s"
    assert cfg.ignore_patterns == ["flaky timeout", "deprecated API"]
    assert len(cfg.custom_rules) == 1
    rule = cfg.custom_rules[0]
    assert rule.name == "acme-cc"
    assert rule.error_type == "AcmeCompileError"
    assert rule.file_group == "file"
    assert rule.line_group == "line"
    assert rule.col_group == "col"
    assert rule.message_group == "msg"
    assert rule.code_group == "code"


def test_load_config_falls_back_to_pyproject_tool_section(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[project]
name = "demo-service"
version = "1.0.0"

[tool.ci-triage]
format = "json"
max_failures = 5
context = 4
threshold = "15%"
ignore_patterns = ["Connection reset by peer"]

[[tool.ci-triage.custom_rules]]
name = "internal-lint"
pattern = '^LINT\\s+(?P<file>\\S+):(?P<line>\\d+)\\s+\\[(?P<code>[A-Z0-9]+)\\]\\s+(?P<msg>.+)$'
error_type = "InternalLintError"
""".strip(),
        encoding="utf-8",
    )

    cfg = load_config(cwd=tmp_path)

    assert cfg.source_path == pyproject
    assert cfg.format == "json"
    assert cfg.max_failures == 5
    assert cfg.context == 4
    assert cfg.threshold == "15%"
    assert cfg.ignore_patterns == ["Connection reset by peer"]
    assert len(cfg.custom_rules) == 1
    assert cfg.custom_rules[0].name == "internal-lint"
    assert cfg.custom_rules[0].error_type == "InternalLintError"


def test_dot_ci_triage_toml_takes_precedence_over_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.ci-triage]\nformat = "json"\nmax_failures = 3\n',
        encoding="utf-8",
    )
    dot_cfg = tmp_path / ".ci-triage.toml"
    dot_cfg.write_text(
        'format = "sarif"\nmax_failures = 25\n',
        encoding="utf-8",
    )

    cfg = load_config(cwd=tmp_path)
    assert cfg.source_path == dot_cfg
    assert cfg.format == "sarif"
    assert cfg.max_failures == 25


def test_load_config_returns_defaults_when_no_config_found(tmp_path: Path) -> None:
    # pyproject.toml without [tool.ci-triage] should also yield empty defaults.
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "no-triage-config"\n',
        encoding="utf-8",
    )
    cfg = load_config(cwd=tmp_path)
    assert cfg == TriageConfig()
    assert cfg.source_path is None


def test_load_config_explicit_path_and_missing_file(tmp_path: Path) -> None:
    custom_file = tmp_path / "ci" / "custom.toml"
    custom_file.parent.mkdir(parents=True)
    custom_file.write_text(
        'format = "html"\ncontext = 12\n',
        encoding="utf-8",
    )

    cfg = load_config(explicit_path=custom_file)
    assert cfg.source_path == custom_file
    assert cfg.format == "html"
    assert cfg.context == 12

    with pytest.raises(FileNotFoundError):
        load_config(explicit_path=tmp_path / "does-not-exist.toml")


def test_load_config_explicit_pyproject_and_kebab_case_keys(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[tool.ci-triage]
format = "markdown"
max-failures = 7
ignore-patterns = ["known flaky"]

[[tool.ci-triage.custom-rules]]
name = "kebab-tool"
pattern = '^ERR (?P<src>[^:]+):(?P<ln>\\d+): (?P<detail>.+)$'
error-type = "KebabError"
file-group = "src"
line-group = "ln"
message-group = "detail"
""".strip(),
        encoding="utf-8",
    )

    cfg = load_config(explicit_path=pyproject)
    assert cfg.source_path == pyproject
    assert cfg.max_failures == 7
    assert cfg.ignore_patterns == ["known flaky"]
    assert len(cfg.custom_rules) == 1
    rule = cfg.custom_rules[0]
    assert rule.error_type == "KebabError"
    assert rule.file_group == "src"
    assert rule.line_group == "ln"
    assert rule.message_group == "detail"

    parser = CustomRulesParser(cfg.custom_rules)
    cleaned = clean_log("ERR ops/deploy.sh:91: missing artifact\n", source="kebab.log")
    items = parser.parse(cleaned)
    assert len(items) == 1
    assert items[0].location == Location(file="ops/deploy.sh", line=91)
    assert items[0].message == "missing artifact"
    assert items[0].error_type == "KebabError"


def test_load_config_raises_value_error_on_invalid_toml(tmp_path: Path) -> None:
    bad_toml = tmp_path / ".ci-triage.toml"
    bad_toml.write_text("format = [unclosed\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid TOML"):
        load_config(cwd=tmp_path)


def test_load_config_raises_value_error_on_invalid_ignore_regex(tmp_path: Path) -> None:
    bad_regex = tmp_path / ".ci-triage.toml"
    bad_regex.write_text(
        'ignore_patterns = ["valid.*", "[unterminated-group"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="invalid regex in ignore_patterns"):
        load_config(cwd=tmp_path)


def test_load_config_raises_value_error_on_invalid_custom_rule_regex(tmp_path: Path) -> None:
    bad_rule = tmp_path / ".ci-triage.toml"
    bad_rule.write_text(
        """
[[custom_rules]]
name = "broken"
pattern = "(?P<file>[a-z"
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Invalid regex in custom rule 'broken'"):
        load_config(cwd=tmp_path)


def test_load_config_validates_format_and_numeric_bounds(tmp_path: Path) -> None:
    bad_fmt = tmp_path / "bad_fmt.toml"
    bad_fmt.write_text('format = "xml"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="invalid format"):
        load_config(explicit_path=bad_fmt)

    bad_max = tmp_path / "bad_max.toml"
    bad_max.write_text("max_failures = -1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="max_failures"):
        load_config(explicit_path=bad_max)


# ---------------------------------------------------------------------------
# apply_ignore_patterns
# ---------------------------------------------------------------------------


def test_apply_ignore_patterns_filters_target_message_and_location() -> None:
    failures = [
        FailureItem(
            framework="pytest",
            target="tests/test_flaky_net.py::test_timeout",
            message="TimeoutError: upstream gateway timed out",
            location=Location(file="tests/test_flaky_net.py", line=18),
        ),
        FailureItem(
            framework="pytest",
            target="tests/test_billing.py::test_tax",
            message="DeprecationWarning: legacy currency helper",
            location=Location(file="src/billing/tax.py", line=42),
        ),
        FailureItem(
            framework="tsc",
            target="src/generated/proto.ts:100:5",
            message="TS2322: Type 'string' is not assignable to type 'number'",
            location=Location(file="src/generated/proto.ts", line=100, column=5),
        ),
        FailureItem(
            framework="pytest",
            target="tests/test_orders.py::test_checkout",
            message="AssertionError: expected 200, got 500",
            location=Location(file="tests/test_orders.py", line=77),
        ),
    ]

    filtered = apply_ignore_patterns(
        failures,
        ignore_patterns=[
            r"test_flaky_net\.py",  # matches target
            r"DeprecationWarning:",  # matches message
            r"^src/generated/.*:100:5$",  # matches location.format()
        ],
    )

    assert len(filtered) == 1
    assert filtered[0].target == "tests/test_orders.py::test_checkout"


def test_apply_ignore_patterns_empty_and_invalid_regex() -> None:
    item = FailureItem(framework="pytest", target="a::b", message="boom")
    assert apply_ignore_patterns([item], []) == [item]

    with pytest.raises(ValueError, match="invalid regex"):
        apply_ignore_patterns([item], ["(unclosed"])


# ---------------------------------------------------------------------------
# CustomRulesParser and ParserRegistry integration
# ---------------------------------------------------------------------------


def test_custom_rules_parser_extracts_proprietary_tool_failures() -> None:
    rules = [
        CustomRule(
            name="acme-build",
            pattern=(
                r"^\[ACME-ERR\]\s+(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+)"
                r"\s+\((?P<code>E\d+)\)\s+(?P<msg>.+)$"
            ),
            error_type="AcmeBuildError",
        ),
        CustomRule(
            name="policy-gate",
            pattern=r"^POLICY FAIL\s+(?P<code_id>POL-\d+):\s+(?P<detail>.+)$",
            error_type="PolicyViolation",
            code_group="code_id",
            message_group="detail",
        ),
    ]
    parser = CustomRulesParser(rules)
    assert parser.name == "custom"
    assert parser.priority == 92

    raw_log = "\n".join(
        [
            "2026-04-10T12:00:00.000Z ##[group]Run acme-build",
            "2026-04-10T12:00:00.100Z ##[command]acme-build --release",
            "2026-04-10T12:00:01.000Z Compiling module payments...",
            "2026-04-10T12:00:01.200Z [ACME-ERR] engine/payments.acm:84:12 (E402) Undefined symbol 'charge_card'",
            "2026-04-10T12:00:01.201Z     hint: did you mean 'charge_customer'?",
            "2026-04-10T12:00:01.500Z [ACME-ERR] engine/ledger.acm:19:3 (E118) Type mismatch in return slot",
            "2026-04-10T12:00:02.000Z POLICY FAIL POL-09: Signed SBOM missing for artifact payments.bin",
            "2026-04-10T12:00:02.100Z ##[endgroup]",
        ]
    )

    cleaned = clean_log(raw_log, source="acme.log")
    assert parser.detect(cleaned) >= 0.9

    items = parser.parse(cleaned)
    assert len(items) == 3

    first = items[0]
    assert first.framework == "custom:acme-build"
    assert first.target == "engine/payments.acm:84:12"
    assert first.location == Location(file="engine/payments.acm", line=84, column=12)
    assert first.error_type == "AcmeBuildError"
    assert first.error_code == "E402"
    assert first.message == "Undefined symbol 'charge_card'"
    assert first.step == "Run acme-build"
    assert first.command == "acme-build --release"
    assert any("did you mean 'charge_customer'" in line for line in first.context)

    second = items[1]
    assert second.location == Location(file="engine/ledger.acm", line=19, column=3)
    assert second.error_code == "E118"

    third = items[2]
    assert third.framework == "custom:policy-gate"
    assert third.location is None
    assert third.target == "policy-gate:POL-09"
    assert third.error_type == "PolicyViolation"
    assert third.error_code == "POL-09"
    assert third.message == "Signed SBOM missing for artifact payments.bin"


def test_custom_rules_parser_registers_into_parser_registry_and_runs_in_analyzer() -> None:
    rule = CustomRule(
        name="forge-idl",
        pattern=r"^FORGE_ERROR\s+(?P<file>[^:]+):(?P<line>\d+):\s+(?P<msg>.+)$",
        error_type="ForgeIdlError",
    )
    custom_parser = CustomRulesParser([rule])

    # Register alongside built-in parsers and verify priority ordering (92).
    registry: ParserRegistry = create_default_registry()
    registry.register(custom_parser)
    assert registry.get("custom") is custom_parser
    assert registry.get("custom-rules") is custom_parser
    names = registry.names()
    assert "custom" in names
    assert names.index("custom") < names.index("jest")
    priorities = [p.priority for p in registry.all_parsers()]
    assert priorities == sorted(priorities, reverse=True)

    log_text = (
        "Building IDL schemas...\n"
        "FORGE_ERROR schemas/order.idl:27: Duplicate field tag 4\n"
        "Build finished with 1 error.\n"
    )
    report = analyze_text(log_text, source="forge.log", registry=registry)
    assert report.status == "failed"
    assert "custom:forge-idl" in report.frameworks
    assert len(report.failures) == 1
    assert report.failures[0].location == Location(file="schemas/order.idl", line=27)
    assert report.failures[0].message == "Duplicate field tag 4"


def test_custom_rules_parser_no_match_returns_zero_confidence() -> None:
    parser = CustomRulesParser(
        [CustomRule(name="only-acme", pattern=r"^ACME_FATAL:\s+(?P<msg>.+)$")]
    )
    cleaned = clean_log("All checks passed.\n0 errors.\n", source="ok.log")
    assert parser.detect(cleaned) == 0.0
    assert parser.parse(cleaned) == []


# ---------------------------------------------------------------------------
# Structural validation of action.yml (stdlib only, no PyYAML dependency)
# ---------------------------------------------------------------------------


def _parse_action_yaml_structure(text: str) -> dict[str, dict[str, dict[str, str]]]:
    """Minimal indentation-aware parser for top-level keys, inputs, outputs, and runs."""
    top_keys: set[str] = set()
    sections: dict[str, dict[str, dict[str, str]]] = {
        "inputs": {},
        "outputs": {},
        "runs": {},
    }

    current_top: str | None = None
    current_sub: str | None = None
    in_block_scalar = False
    block_indent = 0

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        assert "\t" not in raw_line[:indent], f"Tab indentation forbidden in YAML: {raw_line!r}"

        if in_block_scalar:
            if indent > block_indent:
                continue
            in_block_scalar = False

        stripped = raw_line.strip()
        if indent == 0 and ":" in stripped:
            key = stripped.split(":", 1)[0].strip()
            top_keys.add(key)
            current_top = key
            current_sub = None
            continue

        if current_top in ("inputs", "outputs"):
            if indent == 2 and ":" in stripped:
                sub_key = stripped.split(":", 1)[0].strip()
                sections[current_top][sub_key] = {}
                current_sub = sub_key
            elif indent == 4 and current_sub is not None and ":" in stripped:
                attr, val = stripped.split(":", 1)
                sections[current_top][current_sub][attr.strip()] = val.strip().strip("\"'")
        elif current_top == "runs":
            if indent == 2 and ":" in stripped:
                key, val = stripped.split(":", 1)
                sections["runs"][key.strip()] = {"value": val.strip().strip("\"'")}
            elif stripped.endswith("|") or stripped.endswith(">"):
                in_block_scalar = True
                block_indent = indent

    sections["_meta"] = {"top_keys": {k: "1" for k in top_keys}}
    return sections


def test_action_yml_structure_inputs_outputs_and_runs() -> None:
    action_file = REPO_ROOT / "action.yml"
    assert action_file.is_file(), "action.yml must exist at repository root"

    content = action_file.read_text(encoding="utf-8")
    parsed = _parse_action_yaml_structure(content)

    top_keys = set(parsed["_meta"]["top_keys"].keys())
    for required_top in ("name", "description", "inputs", "outputs", "runs"):
        assert required_top in top_keys, f"Missing top-level key '{required_top}' in action.yml"

    expected_inputs = {
        "mode": "analyze",
        "log-file": "",
        "baseline-file": "",
        "current-file": "",
        "format": "markdown",
        "threshold": "",
        "max-failures": "",
        "config": "",
        "post-summary": "true",
        "fail-on-error": "false",
        "python-version": "3.12",
    }
    inputs = parsed["inputs"]
    for name, expected_default in expected_inputs.items():
        assert name in inputs, f"Missing input '{name}' in action.yml"
        assert inputs[name].get("description"), f"Input '{name}' should have a description"
        assert inputs[name].get("default") == expected_default, (
            f"Input '{name}' default mismatch: expected {expected_default!r}, "
            f"got {inputs[name].get('default')!r}"
        )

    outputs = parsed["outputs"]
    for out_name in ("status", "report-file"):
        assert out_name in outputs, f"Missing output '{out_name}' in action.yml"
        assert outputs[out_name].get("description"), f"Output '{out_name}' should have a description"
        assert "steps.triage.outputs." in outputs[out_name].get("value", "")

    assert parsed["runs"].get("using", {}).get("value") == "composite"
    assert "steps" in parsed["runs"]
    assert "actions/setup-python@v6" in content
    assert "GITHUB_STEP_SUMMARY" in content
    assert "GITHUB_OUTPUT" in content
    assert "ci-triage" in content
