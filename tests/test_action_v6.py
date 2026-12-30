"""Validation, security, bash-syntax, and behavioral tests for v0.6.0 action.yml."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ACTION_YML = REPO_ROOT / "action.yml"

EXPECTED_INPUTS: dict[str, str | None] = {
    "mode": "analyze",
    "log-file": "",
    "baseline-file": "",
    "current-file": "",
    "targets": "",
    "format": "markdown",
    "framework": "auto",
    "threshold": "",
    "top": "",
    "max-failures": "",
    "config": "",
    "emit-annotations": "false",
    "junit-output": "",
    "post-summary": "true",
    "post-pr-comment": "false",
    "comment-tag": "ci-triage",
    "github-token": "${{ github.token }}",
    "upload-sarif": "false",
    "fail-on-error": "false",
    "python-version": "3.12",
}

EXPECTED_OUTPUTS: dict[str, str] = {
    "status": "${{ steps.triage.outputs.status }}",
    "report-file": "${{ steps.triage.outputs.report-file }}",
    "junit-file": "${{ steps.triage.outputs.junit-file }}",
}


# ---------------------------------------------------------------------------
# Stdlib helpers for parsing action.yml without requiring PyYAML
# ---------------------------------------------------------------------------


def _extract_run_blocks(yaml_text: str) -> list[tuple[str, str]]:
    """Return `(step_name, script)` tuples for every `run: |` block in action.yml."""
    blocks: list[tuple[str, str]] = []
    lines = yaml_text.splitlines()
    current_step = "<unnamed>"
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("- name:"):
            current_step = stripped.split(":", 1)[1].strip().strip("'\"")
        if stripped == "run: |" or stripped.startswith("run: |") or stripped.startswith("run: >"):
            run_indent = len(line) - len(line.lstrip(" "))
            i += 1
            script_lines: list[str] = []
            block_indent: int | None = None
            while i < len(lines):
                cur = lines[i]
                if not cur.strip():
                    script_lines.append("")
                    i += 1
                    continue
                cur_indent = len(cur) - len(cur.lstrip(" "))
                if cur_indent <= run_indent:
                    break
                if block_indent is None:
                    block_indent = cur_indent
                script_lines.append(
                    cur[block_indent:] if len(cur) >= block_indent else cur.lstrip()
                )
                i += 1
            blocks.append((current_step, "\n".join(script_lines)))
        else:
            i += 1
    return blocks


def _extract_section_keys(yaml_text: str, section: str) -> dict[str, dict[str, str]]:
    """Extract 2-space-indented keys and their 4-space child fields under a top-level section."""
    result: dict[str, dict[str, str]] = {}
    lines = yaml_text.splitlines()
    in_section = False
    current_key: str | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_section = line.strip() == f"{section}:"
            current_key = None
            continue
        if not in_section:
            continue
        if indent == 2 and line.strip().endswith(":"):
            current_key = line.strip()[:-1]
            result[current_key] = {}
        elif indent == 4 and current_key is not None and ":" in line:
            k, v = line.strip().split(":", 1)
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            result[current_key][k.strip()] = val
    return result


def _parse_github_output(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _make_stub_ci_triage(bin_dir: Path, calls_log: Path) -> Path:
    """Create a stub `ci-triage` executable that records argv and emits canned outputs."""
    stub = bin_dir / "ci-triage"
    stub.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
calls_log = Path(os.environ["STUB_CALLS_LOG"])
with calls_log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")

cmd = args[0] if args else ""
fmt = "text"
if "--format" in args:
    fmt = args[args.index("--format") + 1]

if fmt == "gha":
    print(f"::error file=src/app.py,line=42,title={cmd}::stub annotation for {cmd}")
elif fmt == "junit":
    print('<?xml version="1.0" encoding="UTF-8"?><testsuites><testsuite name="ci-triage"/></testsuites>')
elif fmt == "markdown":
    print(f"### CI Triage ({cmd})\\n\\nStub markdown report.")
else:
    print(f"stub {cmd} {fmt}")

rc_override = os.environ.get("STUB_RC", "")
if rc_override:
    sys.exit(int(rc_override))
if cmd in ("analyze", "batch"):
    sys.exit(1)
if cmd == "diff" and "--fail-on-regression" in args:
    sys.exit(1)
if cmd == "diff-failures" and "--fail-on-new" in args:
    sys.exit(1)
if cmd == "flaky" and "--fail-on-flaky" in args:
    sys.exit(1)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return stub


def _get_triage_script() -> str:
    content = ACTION_YML.read_text(encoding="utf-8")
    for step_name, script in _extract_run_blocks(content):
        if step_name == "Run ci-triage":
            return script
    raise AssertionError("Could not locate 'Run ci-triage' run block in action.yml")


# ---------------------------------------------------------------------------
# Structure, Inputs/Outputs, Security, and Bash Syntax Tests
# ---------------------------------------------------------------------------


def test_action_yml_structure_and_yaml_parse() -> None:
    assert ACTION_YML.is_file(), f"Missing {ACTION_YML}"
    content = ACTION_YML.read_text(encoding="utf-8")
    assert "\t" not in content, "action.yml must not contain tab characters"

    # Always validate with stdlib section extractor
    inputs = _extract_section_keys(content, "inputs")
    outputs = _extract_section_keys(content, "outputs")
    assert inputs, "Failed to extract inputs from action.yml"
    assert outputs, "Failed to extract outputs from action.yml"

    # Also validate with PyYAML if installed in the environment
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        yaml = None

    if yaml is not None:
        parsed = yaml.safe_load(content)
        assert isinstance(parsed, dict)
        assert parsed["runs"]["using"] == "composite"
        assert set(parsed["inputs"].keys()) == set(inputs.keys())
        assert set(parsed["outputs"].keys()) == set(outputs.keys())
        for step in parsed["runs"]["steps"]:
            if "run" in step:
                assert "${{ inputs." not in step["run"]
                assert "${{" not in step["run"]


def test_action_yml_preserves_existing_and_declares_v060_inputs_and_outputs() -> None:
    content = ACTION_YML.read_text(encoding="utf-8")
    inputs = _extract_section_keys(content, "inputs")
    outputs = _extract_section_keys(content, "outputs")

    for name, expected_default in EXPECTED_INPUTS.items():
        assert name in inputs, f"Missing expected input {name!r} in action.yml"
        assert "description" in inputs[name], f"Input {name!r} missing description"
        if expected_default is not None:
            assert inputs[name].get("default") == expected_default, (
                f"Input {name!r} default mismatch: expected {expected_default!r}, "
                f"got {inputs[name].get('default')!r}"
            )

    for name, expected_value in EXPECTED_OUTPUTS.items():
        assert name in outputs, f"Missing expected output {name!r} in action.yml"
        assert outputs[name].get("value") == expected_value, (
            f"Output {name!r} value mismatch: expected {expected_value!r}, "
            f"got {outputs[name].get('value')!r}"
        )

    # Mode description must document all five supported modes
    mode_desc = inputs["mode"]["description"]
    for mode_name in ("analyze", "diff", "diff-failures", "flaky", "batch"):
        assert mode_name in mode_desc, f"Mode {mode_name!r} missing from mode description"

    # All new inputs must be wired via env: (INPUT_*) rather than raw interpolation
    for env_binding in (
        "INPUT_MODE: ${{ inputs.mode }}",
        "INPUT_TARGETS: ${{ inputs.targets }}",
        "INPUT_FRAMEWORK: ${{ inputs.framework }}",
        "INPUT_TOP: ${{ inputs.top }}",
        "INPUT_EMIT_ANNOTATIONS: ${{ inputs.emit-annotations }}",
        "INPUT_JUNIT_OUTPUT: ${{ inputs.junit-output }}",
    ):
        assert env_binding in content, f"Missing env binding {env_binding!r} in action.yml"


def test_action_yml_security_no_raw_interpolation_and_valid_bash_syntax() -> None:
    content = ACTION_YML.read_text(encoding="utf-8")
    run_blocks = _extract_run_blocks(content)
    assert len(run_blocks) >= 4, f"Expected >= 4 run blocks, found {len(run_blocks)}"

    # Ensure there are no inline single-line `run: ... ${{ inputs.` either
    for lineno, line in enumerate(content.splitlines(), start=1):
        if re.match(r"^\s*run:\s+\S", line) and "${{" in line:
            pytest.fail(f"Inline GitHub expression in run: on line {lineno}: {line}")

    for step_name, script in run_blocks:
        assert "${{ inputs." not in script, (
            f"Security violation: raw `${{{{ inputs.* }}}}` interpolation in step {step_name!r}"
        )
        assert "${{" not in script, (
            f"Security violation: raw `${{{{ ... }}}}` interpolation in step {step_name!r}"
        )
        proc = subprocess.run(
            ["bash", "-n"],
            input=script.encode("utf-8"),
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"bash -n syntax check failed for step {step_name!r}:\n"
            f"{proc.stderr.decode('utf-8', errors='replace')}"
        )


# ---------------------------------------------------------------------------
# Behavioral Execution Tests for v0.6.0 Modes, Annotations & JUnit Export
# ---------------------------------------------------------------------------


def _run_triage_step(
    tmp_path: Path,
    extra_env: dict[str, str],
) -> tuple[subprocess.CompletedProcess[str], list[list[str]], dict[str, str], Path]:
    import json

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    calls_log = tmp_path / "calls.jsonl"
    if calls_log.exists():
        calls_log.unlink()
    _make_stub_ci_triage(bin_dir, calls_log)

    gh_output = tmp_path / "github_output.txt"
    gh_summary = tmp_path / "github_summary.md"
    gh_output.write_text("", encoding="utf-8")
    gh_summary.write_text("", encoding="utf-8")

    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(gh_output),
        "GITHUB_STEP_SUMMARY": str(gh_summary),
        "STUB_CALLS_LOG": str(calls_log),
        "INPUT_MODE": "analyze",
        "INPUT_LOG_FILE": "",
        "INPUT_BASELINE_FILE": "",
        "INPUT_CURRENT_FILE": "",
        "INPUT_TARGETS": "",
        "INPUT_FORMAT": "markdown",
        "INPUT_FRAMEWORK": "auto",
        "INPUT_THRESHOLD": "",
        "INPUT_TOP": "",
        "INPUT_MAX_FAILURES": "",
        "INPUT_CONFIG": "",
        "INPUT_EMIT_ANNOTATIONS": "false",
        "INPUT_JUNIT_OUTPUT": "",
        "INPUT_POST_SUMMARY": "true",
        "INPUT_POST_PR_COMMENT": "false",
    }
    env.update(extra_env)

    script = _get_triage_script()
    proc = subprocess.run(
        ["bash", "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls: list[list[str]] = []
    if calls_log.exists():
        calls = [
            json.loads(line)
            for line in calls_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    outputs = _parse_github_output(gh_output)
    return proc, calls, outputs, gh_summary


def test_triage_script_analyze_with_annotations_and_junit(tmp_path: Path) -> None:
    junit_dest = tmp_path / "nested" / "results.xml"
    proc, calls, outputs, gh_summary = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_FORMAT": "markdown",
            "INPUT_FRAMEWORK": "pytest",
            "INPUT_MAX_FAILURES": "10",
            "INPUT_EMIT_ANNOTATIONS": "true",
            "INPUT_JUNIT_OUTPUT": str(junit_dest),
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert "::error file=src/app.py,line=42,title=analyze::" in proc.stdout
    assert outputs["status"] == "failed"
    assert outputs["junit-file"] == str(junit_dest)
    assert junit_dest.is_file()
    assert "<testsuites>" in junit_dest.read_text(encoding="utf-8")
    assert "### CI Triage (analyze)" in gh_summary.read_text(encoding="utf-8")
    assert calls == [
        ["analyze", "ci.log", "--framework", "pytest", "--max-failures", "10", "--format", "markdown"],
        ["analyze", "ci.log", "--framework", "pytest", "--max-failures", "10", "--format", "gha"],
        ["analyze", "ci.log", "--framework", "pytest", "--max-failures", "10", "--format", "junit"],
    ]


def test_triage_script_diff_and_diff_failures_with_annotations(tmp_path: Path) -> None:
    proc, calls, outputs, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "diff",
            "INPUT_BASELINE_FILE": "base.log",
            "INPUT_CURRENT_FILE": "curr.log",
            "INPUT_THRESHOLD": "20%,2s",
            "INPUT_TOP": "5",
            "INPUT_EMIT_ANNOTATIONS": "true",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert outputs["status"] == "regressed"
    assert "::error file=src/app.py,line=42,title=diff::" in proc.stdout
    assert calls == [
        ["diff", "base.log", "curr.log", "--threshold", "20%,2s", "--top", "5", "--format", "markdown", "--fail-on-regression"],
        ["diff", "base.log", "curr.log", "--threshold", "20%,2s", "--top", "5", "--format", "gha"],
    ]

    proc_df, calls_df, outputs_df, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "diff-failures",
            "INPUT_BASELINE_FILE": "base.log",
            "INPUT_CURRENT_FILE": "curr.log",
            "INPUT_FRAMEWORK": "tsc",
            "INPUT_EMIT_ANNOTATIONS": "true",
        },
    )
    assert proc_df.returncode == 0, proc_df.stderr
    assert outputs_df["status"] == "failed"
    assert "::error file=src/app.py,line=42,title=diff-failures::" in proc_df.stdout
    assert calls_df == [
        ["diff-failures", "base.log", "curr.log", "--framework", "tsc", "--format", "markdown", "--fail-on-new"],
        ["diff-failures", "base.log", "curr.log", "--framework", "tsc", "--format", "gha"],
    ]


def test_triage_script_flaky_with_glob_targets_and_annotations(tmp_path: Path) -> None:
    logs_dir = tmp_path / "runs"
    logs_dir.mkdir()
    r1 = logs_dir / "run-1.log"
    r2 = logs_dir / "run-2.log"
    r3 = logs_dir / "run-3.log"
    for p in (r1, r2, r3):
        p.write_text("ok\n", encoding="utf-8")

    proc, calls, outputs, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "flaky",
            "INPUT_TARGETS": f"{logs_dir}/run-*.log\n",
            "INPUT_TOP": "15",
            "INPUT_EMIT_ANNOTATIONS": "true",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert outputs["status"] == "flaky"
    assert "::error file=src/app.py,line=42,title=flaky::" in proc.stdout
    assert calls == [
        ["flaky", str(r1), str(r2), str(r3), "--top", "15", "--format", "markdown", "--fail-on-flaky"],
        ["flaky", str(r1), str(r2), str(r3), "--top", "15", "--format", "gha"],
    ]


def test_triage_script_batch_with_multiline_targets_and_junit(tmp_path: Path) -> None:
    junit_dest = tmp_path / "batch-junit.xml"
    proc, calls, outputs, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "batch",
            "INPUT_TARGETS": "logs/py311.log logs/py312.log\nlogs/py313/*.log\n",
            "INPUT_MAX_FAILURES": "25",
            "INPUT_EMIT_ANNOTATIONS": "true",
            "INPUT_JUNIT_OUTPUT": str(junit_dest),
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert outputs["status"] == "failed"
    assert outputs["junit-file"] == str(junit_dest)
    assert junit_dest.is_file()
    # Batch must NOT invoke `--format gha` (unsupported for batch), and must pass globs literally
    assert calls == [
        ["batch", "logs/py311.log", "logs/py312.log", "logs/py313/*.log", "--max-failures", "25", "--format", "markdown"],
        ["batch", "logs/py311.log", "logs/py312.log", "logs/py313/*.log", "--max-failures", "25", "--format", "junit"],
    ]


def test_triage_script_rejects_invalid_mode_and_prevents_command_injection(tmp_path: Path) -> None:
    pwned = tmp_path / "pwned"
    proc, calls, _, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": f"$(touch {pwned})",
            "INPUT_POST_SUMMARY": "false",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert not pwned.exists(), "Shell command substitution was executed from INPUT_LOG_FILE!"
    assert calls[0][1] == f"$(touch {pwned})"

    proc_bad, _, _, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "unknown-mode",
        },
    )
    assert proc_bad.returncode == 2
    assert "Unsupported mode" in proc_bad.stdout
