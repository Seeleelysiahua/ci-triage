"""Validation, security, bash-syntax, and behavioral tests for v0.9.0 action.yml."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ACTION_YML = REPO_ROOT / "action.yml"

EXPECTED_V9_INPUTS: dict[str, str] = {
    "hints": "false",
    "redact": "false",
    "codeowners": "",
    "chat-format": "",
    "chat-output": "",
}

EXPECTED_V9_ENV_BINDINGS: tuple[str, ...] = (
    "INPUT_HINTS: ${{ inputs.hints }}",
    "INPUT_REDACT: ${{ inputs.redact }}",
    "INPUT_CODEOWNERS: ${{ inputs.codeowners }}",
    "INPUT_CHAT_FORMAT: ${{ inputs.chat-format }}",
    "INPUT_CHAT_OUTPUT: ${{ inputs.chat-output }}",
)

EXPECTED_FORMATS: tuple[str, ...] = (
    "markdown",
    "text",
    "json",
    "sarif",
    "html",
    "junit",
    "gha",
    "slack",
    "discord",
)


# ---------------------------------------------------------------------------
# Stdlib helpers for parsing action.yml without requiring PyYAML
# ---------------------------------------------------------------------------


def _extract_run_blocks(yaml_text: str) -> list[tuple[str, str]]:
    """Return `(step_name, script)` tuples for every `run: |` / `run: >` block."""
    blocks: list[tuple[str, str]] = []
    lines = yaml_text.splitlines()
    current_step = "<unnamed>"
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("- name:"):
            current_step = stripped.split(":", 1)[1].strip().strip("'\"")
        if stripped.startswith("run: |") or stripped.startswith("run: >"):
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
    """Extract 2-space-indented keys and their 4-space fields under a top-level section."""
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


def _get_triage_script() -> str:
    content = ACTION_YML.read_text(encoding="utf-8")
    for step_name, script in _extract_run_blocks(content):
        if step_name == "Run ci-triage":
            return script
    raise AssertionError("Could not locate 'Run ci-triage' run block in action.yml")


def _make_stub_ci_triage(bin_dir: Path, calls_log: Path) -> Path:
    """Create a stub `ci-triage` executable that records argv and emits valid outputs."""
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

if fmt == "slack":
    print(json.dumps({"blocks": [{"type": "header", "text": {"type": "plain_text", "text": f"stub {cmd} slack"}}]}))
elif fmt == "discord":
    print(json.dumps({"embeds": [{"title": f"stub {cmd} discord"}]}))
elif fmt == "markdown":
    print(f"### CI Triage ({cmd})\\n\\nStub markdown report.")
elif fmt == "junit":
    print('<?xml version="1.0" encoding="UTF-8"?><testsuites/>')
elif fmt == "gha":
    print(f"::error file=src/app.py,line=1,title={cmd}::stub")
else:
    print(f"stub {cmd} {fmt}")

rc_override = os.environ.get("STUB_RC", "")
if rc_override:
    sys.exit(int(rc_override))
if cmd in ("analyze", "batch"):
    sys.exit(1)
if cmd == "diff" and "--fail-on-regression" in args:
    sys.exit(1)
sys.exit(0)
""",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return stub


def _run_triage_step(
    tmp_path: Path,
    extra_env: dict[str, str],
) -> tuple[subprocess.CompletedProcess[str], list[list[str]], dict[str, str]]:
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
        "INPUT_POST_SUMMARY": "false",
        "INPUT_POST_PR_COMMENT": "false",
        "INPUT_HINTS": "false",
        "INPUT_REDACT": "false",
        "INPUT_CODEOWNERS": "",
        "INPUT_CHAT_FORMAT": "",
        "INPUT_CHAT_OUTPUT": "",
    }
    env.update(extra_env)

    proc = subprocess.run(
        ["bash", "-c", _get_triage_script()],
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
    return proc, calls, outputs


# ---------------------------------------------------------------------------
# Structure, Inputs/Outputs, Security, and Bash Syntax Tests
# ---------------------------------------------------------------------------


def test_action_yml_v9_structure_inputs_outputs_and_format_docs() -> None:
    assert ACTION_YML.is_file(), f"Missing {ACTION_YML}"
    content = ACTION_YML.read_text(encoding="utf-8")
    assert "\t" not in content, "action.yml must not contain tab characters"

    inputs = _extract_section_keys(content, "inputs")
    outputs = _extract_section_keys(content, "outputs")
    assert inputs, "Failed to parse inputs section"
    assert outputs, "Failed to parse outputs section"

    # Format description must list all supported formats including slack & discord
    format_desc = inputs["format"]["description"]
    for fmt in EXPECTED_FORMATS:
        assert fmt in format_desc, f"Format {fmt!r} missing from format input description"

    # All v0.9 inputs must exist with expected defaults & descriptions
    for name, expected_default in EXPECTED_V9_INPUTS.items():
        assert name in inputs, f"Missing v0.9 input {name!r} in action.yml"
        assert inputs[name].get("description"), f"Input {name!r} missing description"
        assert inputs[name].get("default") == expected_default, (
            f"Input {name!r} default mismatch: expected {expected_default!r}, "
            f"got {inputs[name].get('default')!r}"
        )

    # New chat-payload-file output must be wired to steps.triage
    assert "chat-payload-file" in outputs, "Missing 'chat-payload-file' output"
    assert outputs["chat-payload-file"].get("value") == "${{ steps.triage.outputs.chat-payload-file }}"
    assert outputs["chat-payload-file"].get("description")

    # All v0.9 inputs must be passed via env:
    for binding in EXPECTED_V9_ENV_BINDINGS:
        assert binding in content, f"Missing env binding {binding!r} in action.yml"

    # Optional PyYAML check when installed (never required)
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


def test_action_yml_v9_security_no_interpolation_no_network_and_bash_syntax() -> None:
    content = ACTION_YML.read_text(encoding="utf-8")
    run_blocks = _extract_run_blocks(content)
    assert len(run_blocks) >= 4, f"Expected >= 4 run blocks, found {len(run_blocks)}"

    # Reject single-line inline `run: ... ${{ ... }}`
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

    # Zero network calls in the triage step script
    triage_script = _get_triage_script()
    for forbidden in ("curl ", "wget ", "http://", "https://"):
        assert forbidden not in triage_script, (
            f"Unexpected network call token {forbidden!r} in Run ci-triage step"
        )


# ---------------------------------------------------------------------------
# Behavioral Tests for v0.9 Inputs & Chat Payload Output
# ---------------------------------------------------------------------------


def test_analyze_hints_redact_and_codeowners_auto(tmp_path: Path) -> None:
    proc, calls, outputs = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_HINTS": "true",
            "INPUT_REDACT": "true",
            "INPUT_CODEOWNERS": "auto",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert outputs["status"] == "failed"
    assert outputs["chat-payload-file"] == ""
    assert calls == [
        [
            "analyze",
            "ci.log",
            "--hints",
            "--redact",
            "--codeowners",
            "--format",
            "markdown",
        ]
    ]


def test_analyze_codeowners_explicit_path_and_default_flags_omitted(tmp_path: Path) -> None:
    proc, calls, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_HINTS": "false",
            "INPUT_REDACT": "false",
            "INPUT_CODEOWNERS": ".github/CODEOWNERS",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert calls == [
        [
            "analyze",
            "ci.log",
            "--codeowners",
            ".github/CODEOWNERS",
            "--format",
            "markdown",
        ]
    ]


def test_analyze_chat_format_slack_default_output_and_discord_custom_output(tmp_path: Path) -> None:
    proc, calls, outputs = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_CHAT_FORMAT": "slack",
        },
    )
    assert proc.returncode == 0, proc.stderr
    expected_default_chat = tmp_path / "ci-triage-chat.json"
    assert outputs["chat-payload-file"] == str(expected_default_chat)
    assert expected_default_chat.is_file()
    payload = json.loads(expected_default_chat.read_text(encoding="utf-8"))
    assert "blocks" in payload
    assert calls == [
        ["analyze", "ci.log", "--format", "markdown"],
        ["analyze", "ci.log", "--format", "slack"],
    ]

    custom_discord = tmp_path / "nested" / "discord-payload.json"
    proc_d, calls_d, outputs_d = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_HINTS": "true",
            "INPUT_CHAT_FORMAT": "discord",
            "INPUT_CHAT_OUTPUT": str(custom_discord),
        },
    )
    assert proc_d.returncode == 0, proc_d.stderr
    assert outputs_d["chat-payload-file"] == str(custom_discord)
    assert custom_discord.is_file()
    discord_payload = json.loads(custom_discord.read_text(encoding="utf-8"))
    assert "embeds" in discord_payload
    assert calls_d == [
        ["analyze", "ci.log", "--hints", "--format", "markdown"],
        ["analyze", "ci.log", "--hints", "--format", "discord"],
    ]


def test_primary_format_slack_and_discord_reuse_report_file(tmp_path: Path) -> None:
    # format=slack with no chat-format exposes report-file as chat-payload-file
    proc, calls, outputs = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_FORMAT": "slack",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert outputs["report-file"].endswith(".json")
    assert outputs["chat-payload-file"] == outputs["report-file"]
    assert calls == [["analyze", "ci.log", "--format", "slack"]]

    # format=discord + chat-format=discord copies report without calling ci-triage twice
    custom_out = tmp_path / "out" / "chat.json"
    proc_d, calls_d, outputs_d = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_FORMAT": "discord",
            "INPUT_CHAT_FORMAT": "discord",
            "INPUT_CHAT_OUTPUT": str(custom_out),
        },
    )
    assert proc_d.returncode == 0, proc_d.stderr
    assert outputs_d["chat-payload-file"] == str(custom_out)
    assert custom_out.is_file()
    assert calls_d == [["analyze", "ci.log", "--format", "discord"]]


def test_diff_and_batch_chat_format_slack_and_discord_skip(tmp_path: Path) -> None:
    diff_chat = tmp_path / "diff-slack.json"
    proc_diff, calls_diff, out_diff = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "diff",
            "INPUT_BASELINE_FILE": "base.log",
            "INPUT_CURRENT_FILE": "curr.log",
            "INPUT_CHAT_FORMAT": "slack",
            "INPUT_CHAT_OUTPUT": str(diff_chat),
        },
    )
    assert proc_diff.returncode == 0, proc_diff.stderr
    assert out_diff["status"] == "regressed"
    assert out_diff["chat-payload-file"] == str(diff_chat)
    assert diff_chat.is_file()
    assert calls_diff == [
        ["diff", "base.log", "curr.log", "--format", "markdown", "--fail-on-regression"],
        ["diff", "base.log", "curr.log", "--format", "slack"],
    ]

    batch_chat = tmp_path / "batch-slack.json"
    proc_batch, calls_batch, out_batch = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "batch",
            "INPUT_TARGETS": "logs/a.log logs/b.log",
            "INPUT_CHAT_FORMAT": "slack",
            "INPUT_CHAT_OUTPUT": str(batch_chat),
        },
    )
    assert proc_batch.returncode == 0, proc_batch.stderr
    assert out_batch["status"] == "failed"
    assert out_batch["chat-payload-file"] == str(batch_chat)
    assert batch_chat.is_file()
    assert calls_batch == [
        ["batch", "logs/a.log", "logs/b.log", "--format", "markdown"],
        ["batch", "logs/a.log", "logs/b.log", "--format", "slack"],
    ]

    # discord in diff/batch should warn and skip without error
    proc_skip, calls_skip, out_skip = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "batch",
            "INPUT_TARGETS": "logs/a.log",
            "INPUT_CHAT_FORMAT": "discord",
        },
    )
    assert proc_skip.returncode == 0, proc_skip.stderr
    assert "::warning::" in proc_skip.stdout
    assert out_skip["chat-payload-file"] == ""
    assert calls_skip == [["batch", "logs/a.log", "--format", "markdown"]]


def test_invalid_chat_format_rejected_and_no_injection(tmp_path: Path) -> None:
    proc_bad, _, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_CHAT_FORMAT": "teams",
        },
    )
    assert proc_bad.returncode == 2
    assert "Unsupported chat-format" in proc_bad.stdout

    pwned = tmp_path / "pwned"
    proc_inj, calls_inj, _ = _run_triage_step(
        tmp_path,
        {
            "INPUT_MODE": "analyze",
            "INPUT_LOG_FILE": "ci.log",
            "INPUT_CODEOWNERS": f"$(touch {pwned})",
        },
    )
    assert proc_inj.returncode == 0, proc_inj.stderr
    assert not pwned.exists(), "Shell command substitution executed from INPUT_CODEOWNERS!"
    assert calls_inj[0] == [
        "analyze",
        "ci.log",
        "--codeowners",
        f"$(touch {pwned})",
        "--format",
        "markdown",
    ]


def test_real_ci_triage_e2e_v9_action_analyze_with_slack_payload(tmp_path: Path) -> None:
    """Smoke-test the Run ci-triage bash script against the real ci-triage CLI."""
    fixture = REPO_ROOT / "tests" / "fixtures" / "pytest" / "gha_multi_failure_noisy.log"
    if not fixture.is_file():
        pytest.skip("Fixture log not available")

    venv_bin = Path(sys.executable).parent
    if not (venv_bin / "ci-triage").is_file():
        pytest.skip("ci-triage console script not installed in current Python bin")

    gh_output = tmp_path / "github_output.txt"
    gh_summary = tmp_path / "github_summary.md"
    gh_output.write_text("", encoding="utf-8")
    gh_summary.write_text("", encoding="utf-8")

    env = {
        "PATH": f"{venv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(gh_output),
        "GITHUB_STEP_SUMMARY": str(gh_summary),
        "INPUT_MODE": "analyze",
        "INPUT_LOG_FILE": str(fixture),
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
        "INPUT_HINTS": "true",
        "INPUT_REDACT": "true",
        "INPUT_CODEOWNERS": "auto",
        "INPUT_CHAT_FORMAT": "slack",
        "INPUT_CHAT_OUTPUT": "",
    }
    proc = subprocess.run(
        ["bash", "-c", _get_triage_script()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    outputs = _parse_github_output(gh_output)
    assert outputs["status"] == "failed"
    chat_file = Path(outputs["chat-payload-file"])
    assert chat_file == tmp_path / "ci-triage-chat.json"
    assert chat_file.is_file()
    payload = json.loads(chat_file.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert "blocks" in payload
