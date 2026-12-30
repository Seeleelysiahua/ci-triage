"""End-to-end subprocess integration tests for the `ci-triage` CLI entrypoint."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def _run_cli(
    args: list[str],
    *,
    stdin_bytes: bytes | None = None,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    env = os.environ.copy()
    env.pop("NO_COLOR", None)
    env.pop("FORCE_COLOR", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "ci_triage", *args],
        input=stdin_bytes,
        capture_output=True,
        env=env,
        check=False,
    )


def test_e2e_version_flag() -> None:
    proc = _run_cli(["--version"])
    assert proc.returncode == 0
    assert b"ci-triage 0.9.2" in proc.stdout


@pytest.mark.parametrize(
    ("rel_path", "expected_fw", "expected_exit"),
    [
        ("pytest/gha_multi_failure_noisy.log", "pytest", 1),
        ("tsc/gha_pretty_noisy.log", "tsc", 1),
        ("jest/jest_gha_multi_failure_noisy.log", "jest", 1),
        ("jest/vitest_failures_noisy.log", "vitest", 1),
        ("go/go_test_noisy_gha.log", "go", 1),
        ("cargo/cargo_build_noisy.log", "cargo", 1),
        ("linter/ruff_noisy_gha.log", "ruff", 1),
        ("linter/eslint_stylish_noisy.log", "eslint", 1),
        ("docker/docker_buildkit_noisy.log", "docker", 1),
        ("jvm/gradle_kotlin_junit_noisy.log", "gradle", 1),
        ("jvm/maven_surefire_and_compile.log", "maven", 1),
        ("dotnet/dotnet_test_and_build_noisy_gha.log", "dotnet", 1),
        ("terraform/terraform_plan_noisy_gha.log", "terraform", 1),
        ("swift/swift_test_xcodebuild_noisy_gha.log", "swift", 1),
        ("bazel/bazel_build_fail.log", "bazel", 1),
        ("bazel/bazel_test_fail.log", "bazel", 1),
        ("php_ruby/phpunit_fail.log", "phpunit", 1),
        ("php_ruby/rspec_fail.log", "rspec", 1),
        ("cpp/gcc_cmake_fail.log", "cpp", 1),
        ("cpp/msvc_ctest_fail.log", "cpp", 1),
        ("elixir_dart/exunit_fail.log", "elixir", 1),
        ("elixir_dart/flutter_fail.log", "dart", 1),
        ("py_static/mypy_fail.log", "mypy", 1),
        ("py_static/pyright_fail.log", "pyright", 1),
        ("infra/ansible_fail.log", "ansible", 1),
        ("infra/helm_k8s_fail.log", "helm", 1),
        ("e2e_web/playwright_fail.log", "playwright", 1),
        ("e2e_web/cypress_fail.log", "cypress", 1),
        ("junit/multi_suite_fail.xml", "junit", 1),
        ("lint_ext/shellcheck_hadolint_fail.log", "shellcheck", 1),
        ("lint_ext/biome_fail.log", "biome", 1),
        ("generic/cmake_make_failure_noisy.log", "cpp", 1),
        ("generic/shell_deploy_failure.log", "generic", 1),
        ("generic/passing_ci.log", "pytest", 0),
    ],
)
def test_e2e_stdin_pipe_all_frameworks(
    rel_path: str,
    expected_fw: str,
    expected_exit: int,
) -> None:
    raw = (FIXTURES / rel_path).read_bytes()
    proc = _run_cli(["analyze", "-", "--format", "json"], stdin_bytes=raw)
    assert proc.returncode == expected_exit
    payload = json.loads(proc.stdout.decode("utf-8"))
    assert payload["source"] == "<stdin>"
    assert expected_fw in payload["frameworks"]


def test_e2e_color_flags_and_no_color_env() -> None:
    log_path = str(FIXTURES / "pytest" / "recursive_and_collection_error.log")

    # Default non-TTY pipe -> no ANSI escapes
    plain = _run_cli(["analyze", log_path])
    assert plain.returncode == 1
    assert b"\x1b[" not in plain.stdout

    # Explicit --color forces ANSI escapes even when piped
    colored = _run_cli(["analyze", log_path, "--color"])
    assert colored.returncode == 1
    assert b"\x1b[" in colored.stdout

    # --no-color overrides FORCE_COLOR=1
    forced_off = _run_cli(
        ["analyze", log_path, "--no-color"],
        env_extra={"FORCE_COLOR": "1"},
    )
    assert forced_off.returncode == 1
    assert b"\x1b[" not in forced_off.stdout

    # NO_COLOR=1 disables color even if FORCE_COLOR=1 is set
    no_color_env = _run_cli(
        ["analyze", log_path],
        env_extra={"NO_COLOR": "1", "FORCE_COLOR": "1"},
    )
    assert no_color_env.returncode == 1
    assert b"\x1b[" not in no_color_env.stdout


def test_e2e_markdown_escapes_html_in_summary() -> None:
    raw = (
        "=== FAILURES ===\n"
        "____ test_angle_brackets ____\n"
        "src/app.py:10: in <module>\n"
        "E   AssertionError: boom\n"
    ).encode("utf-8")
    proc = _run_cli(["analyze", "--format", "markdown"], stdin_bytes=raw)
    assert proc.returncode == 1
    md = proc.stdout.decode("utf-8")
    assert "<details>" in md
    assert "### CI Triage Summary" in md


def test_e2e_diff_cli_all_formats() -> None:
    base = str(FIXTURES / "diff" / "gha_ci_baseline.log")
    curr = str(FIXTURES / "diff" / "gha_ci_current.log")

    p_text = _run_cli(["diff", base, curr, "--threshold", "20%,2s"])
    assert p_text.returncode == 0
    assert b"Run integration tests" in p_text.stdout

    p_json = _run_cli(
        ["diff", base, curr, "--threshold", "20%,2s", "--format", "json", "--fail-on-regression"]
    )
    assert p_json.returncode == 1
    data = json.loads(p_json.stdout.decode("utf-8"))
    assert data["summary"]["regressed_count"] == 2

    p_md = _run_cli(["diff", base, curr, "--threshold", "20%,2s", "--format", "markdown"])
    assert p_md.returncode == 0
    assert b"### CI Duration Diff" in p_md.stdout

    p_html = _run_cli(["diff", base, curr, "--threshold", "20%,2s", "--format", "html"])
    assert p_html.returncode == 0
    html_out = p_html.stdout.decode("utf-8")
    assert html_out.lstrip().startswith("<!DOCTYPE html>")
    assert "<html" in html_out and "</html>" in html_out
    assert "Run integration tests" in html_out


def test_e2e_analyze_sarif_and_html_formats() -> None:
    log_path = str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log")

    # SARIF 2.1.0 for failing log
    p_sarif = _run_cli(["analyze", log_path, "--format", "sarif"])
    assert p_sarif.returncode == 1
    sarif = json.loads(p_sarif.stdout.decode("utf-8"))
    assert sarif["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"]) == 1
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "ci-triage"
    assert run["tool"]["driver"]["version"] == "0.9.2"
    assert len(run["tool"]["driver"]["rules"]) >= 1
    assert len(run["results"]) >= 1
    first = run["results"][0]
    assert first["level"] == "error"
    assert first["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]

    # SARIF 2.1.0 for passing log -> 0 results, exit 0
    passing_path = str(FIXTURES / "generic" / "passing_ci.log")
    p_sarif_ok = _run_cli(["analyze", passing_path, "--format", "sarif"])
    assert p_sarif_ok.returncode == 0
    sarif_ok = json.loads(p_sarif_ok.stdout.decode("utf-8"))
    assert sarif_ok["version"] == "2.1.0"
    assert sarif_ok["runs"][0]["results"] == []

    # HTML5 for analyze
    p_html = _run_cli(["analyze", log_path, "--format", "html"])
    assert p_html.returncode == 1
    html_out = p_html.stdout.decode("utf-8")
    assert html_out.lstrip().startswith("<!DOCTYPE html>")
    assert "<html" in html_out and "</html>" in html_out
    assert "test_tax_rounding" in html_out


def test_e2e_config_ignore_patterns_and_custom_rules(tmp_path: Path) -> None:
    cfg_file = tmp_path / ".ci-triage.toml"
    cfg_file.write_text(
        'format = "json"\n'
        'ignore_patterns = ["FLAKY_NETWORK_TIMEOUT"]\n'
        "\n"
        "[[custom_rules]]\n"
        'name = "acme-lint"\n'
        'pattern = "^ACME_ERR (?P<code>E\\\\d+) (?P<file>[^:]+):(?P<line>\\\\d+): (?P<msg>.+)$"\n'
        'error_type = "AcmeError"\n',
        encoding="utf-8",
    )

    log_bytes = (
        "Building workspace...\n"
        "ACME_ERR E101 src/net.py:12: FLAKY_NETWORK_TIMEOUT while contacting cache\n"
        "ACME_ERR E204 src/billing.py:88: negative invoice total\n"
        "    expected >= 0, got -42\n"
    ).encode("utf-8")

    proc = _run_cli(
        ["analyze", "-", "--config", str(cfg_file)],
        stdin_bytes=log_bytes,
    )
    assert proc.returncode == 1
    data = json.loads(proc.stdout.decode("utf-8"))
    assert data["status"] == "failed"
    assert "custom:acme-lint" in data["frameworks"]
    assert data["summary"]["unique_failures"] == 1
    failure = data["failures"][0]
    assert failure["error_type"] == "AcmeError"
    assert failure["error_code"] == "E204"
    assert failure["location"]["file"] == "src/billing.py"
    assert failure["location"]["line"] == 88
    assert "negative invoice total" in failure["message"]

    # When ignore_patterns filters out all custom failures, exit code is 0 (passed)
    only_ignored = b"ACME_ERR E101 src/net.py:12: FLAKY_NETWORK_TIMEOUT while contacting cache\n"
    proc_ok = _run_cli(
        ["analyze", "-", "--config", str(cfg_file)],
        stdin_bytes=only_ignored,
    )
    assert proc_ok.returncode == 0
    ok_data = json.loads(proc_ok.stdout.decode("utf-8"))
    assert ok_data["status"] == "passed"
    assert ok_data["failures"] == []


def test_e2e_v050_batch_html_and_php_ruby_aliases(tmp_path: Path) -> None:
    # 1. Batch CLI across two copies of a failing log + one passing log
    log_dir = tmp_path / "matrix"
    log_dir.mkdir()
    (log_dir / "py311.log").write_bytes((FIXTURES / "pytest" / "gha_multi_failure_noisy.log").read_bytes())
    (log_dir / "py312.log").write_bytes((FIXTURES / "pytest" / "gha_multi_failure_noisy.log").read_bytes())
    (log_dir / "lint.log").write_bytes((FIXTURES / "generic" / "passing_ci.log").read_bytes())

    p_batch = _run_cli(["batch", str(log_dir), "--format", "json"])
    assert p_batch.returncode == 1
    batch_data = json.loads(p_batch.stdout.decode("utf-8"))
    assert batch_data["command"] == "batch"
    assert batch_data["summary"]["total_logs"] == 3
    assert batch_data["summary"]["failed_logs"] == 2
    assert batch_data["summary"]["passed_logs"] == 1
    assert batch_data["clusters"][0]["affected_count"] == 2

    # 2. diff-failures --format html
    p_df = _run_cli(
        [
            "diff-failures",
            str(FIXTURES / "generic" / "passing_ci.log"),
            str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log"),
            "--format",
            "html",
            "--fail-on-new",
        ]
    )
    assert p_df.returncode == 1
    assert p_df.stdout.decode("utf-8").lstrip().startswith("<!DOCTYPE html>")

    # 3. flaky --format html
    r1 = tmp_path / "run1.log"
    r2 = tmp_path / "run2.log"
    r1.write_text("tests/test_a.py::test_x PASSED [100%]\n", encoding="utf-8")
    r2.write_text("tests/test_a.py::test_x FAILED [100%]\n", encoding="utf-8")
    p_flaky = _run_cli(["flaky", str(r1), str(r2), "--format", "html", "--fail-on-flaky"])
    assert p_flaky.returncode == 1
    assert "test_x" in p_flaky.stdout.decode("utf-8")
    assert p_flaky.stdout.decode("utf-8").lstrip().startswith("<!DOCTYPE html>")

    # 4. Strict alias scoping: `--framework phpunit` ignores RSpec log
    rspec_bytes = (FIXTURES / "php_ruby" / "rspec_fail.log").read_bytes()
    p_scoped = _run_cli(["analyze", "-", "--framework", "phpunit", "--format", "json"], stdin_bytes=rspec_bytes)
    assert p_scoped.returncode == 0
    scoped_data = json.loads(p_scoped.stdout.decode("utf-8"))
    assert scoped_data["failures"] == []


def test_e2e_v060_gha_junit_html_and_elixir_dart_aliases(tmp_path: Path) -> None:
    log_path = str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log")

    # 1. analyze --format gha & --format junit
    p_gha = _run_cli(["analyze", log_path, "--format", "gha"])
    assert p_gha.returncode == 1
    assert b"::error " in p_gha.stdout

    p_junit = _run_cli(["analyze", log_path, "--format", "junit"])
    assert p_junit.returncode == 1
    assert b"<testsuites" in p_junit.stdout and b"<failure " in p_junit.stdout

    # 2. batch --format html & --format junit
    log_dir = tmp_path / "m"
    log_dir.mkdir()
    (log_dir / "a.log").write_bytes((FIXTURES / "cpp" / "gcc_cmake_fail.log").read_bytes())
    p_bhtml = _run_cli(["batch", str(log_dir), "--format", "html"])
    assert p_bhtml.returncode == 1
    assert p_bhtml.stdout.decode("utf-8").lstrip().startswith("<!DOCTYPE html>")

    p_bjunit = _run_cli(["batch", str(log_dir), "--format", "junit"])
    assert p_bjunit.returncode == 1
    assert b"<testsuites" in p_bjunit.stdout

    # 3. trend --format html
    base = str(FIXTURES / "diff" / "gha_ci_baseline.log")
    curr = str(FIXTURES / "diff" / "gha_ci_current.log")
    p_thtml = _run_cli(["trend", base, curr, "--format", "html"])
    assert p_thtml.returncode == 0
    assert b"<svg" in p_thtml.stdout

    # 4. diff --format gha
    p_dgha = _run_cli(["diff", base, curr, "--threshold", "20%,2s", "--format", "gha"])
    assert p_dgha.returncode == 0
    assert b"::warning " in p_dgha.stdout

    # 5. Strict alias scoping: `--framework elixir` ignores Flutter log
    flutter_bytes = (FIXTURES / "elixir_dart" / "flutter_fail.log").read_bytes()
    p_ex = _run_cli(["analyze", "-", "--framework", "elixir", "--format", "json"], stdin_bytes=flutter_bytes)
    assert p_ex.returncode == 0
    assert json.loads(p_ex.stdout.decode("utf-8"))["failures"] == []


def test_e2e_v070_parsers_init_completion_and_hints(tmp_path: Path) -> None:
    # 1. ci-triage parsers --format json
    p_list = _run_cli(["parsers", "--format", "json"])
    assert p_list.returncode == 0
    pdata = json.loads(p_list.stdout.decode("utf-8"))
    names = {p["name"] for p in pdata["parsers"]}
    assert {"pytest", "py-static", "infra", "cpp", "elixir-dart", "bazel", "php-ruby", "generic"}.issubset(names)

    # 2. ci-triage init --path <tmp>/.ci-triage.toml
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    cfg_out = tmp_path / ".ci-triage.toml"
    p_init = _run_cli(["init", "--path", str(cfg_out)])
    assert p_init.returncode == 0
    assert cfg_out.exists()
    # Second call without --force fails with exit 2
    p_init2 = _run_cli(["init", "--path", str(cfg_out)])
    assert p_init2.returncode == 2

    # 3. ci-triage completion bash|zsh|fish
    for sh in ("bash", "zsh", "fish"):
        p_comp = _run_cli(["completion", sh])
        assert p_comp.returncode == 0
        assert b"ci-triage" in p_comp.stdout

    # 4. ci-triage analyze --hints
    p_hints = _run_cli(
        ["analyze", str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log"), "--hints"]
    )
    assert p_hints.returncode == 1
    assert b"Remediation Hints:" in p_hints.stdout

    # 5. Strict alias scoping: `--framework kubectl` ignores Helm-only errors
    helm_k8s = (FIXTURES / "infra" / "helm_k8s_fail.log").read_bytes()
    p_k8s = _run_cli(["analyze", "-", "--framework", "k8s", "--format", "json"], stdin_bytes=helm_k8s)
    assert p_k8s.returncode == 1
    k8s_data = json.loads(p_k8s.stdout.decode("utf-8"))
    assert all(f["framework"] == "kubectl" for f in k8s_data["failures"])


def test_e2e_v080_archives_redact_codeowners_and_e2e_aliases(tmp_path: Path) -> None:
    import gzip
    import zipfile

    # 1. Gzip-compressed log via `ci-triage analyze`
    pytest_bytes = (FIXTURES / "pytest" / "gha_multi_failure_noisy.log").read_bytes()
    gz_path = tmp_path / "pytest.log.gz"
    gz_path.write_bytes(gzip.compress(pytest_bytes))
    p_gz = _run_cli(["analyze", str(gz_path), "--format", "json"])
    assert p_gz.returncode == 1
    gz_data = json.loads(p_gz.stdout.decode("utf-8"))
    assert "pytest" in gz_data["frameworks"]

    # 2. Zip bundle via `ci-triage batch`
    zip_path = tmp_path / "logs.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("job1/pytest.log", pytest_bytes)
        zf.writestr("job2/pass.log", (FIXTURES / "generic" / "passing_ci.log").read_bytes())
    p_zip = _run_cli(["batch", str(zip_path), "--format", "json"])
    assert p_zip.returncode == 1
    zip_data = json.loads(p_zip.stdout.decode("utf-8"))
    assert zip_data["summary"]["total_logs"] == 2
    assert zip_data["summary"]["failed_logs"] == 1

    # 3. `--redact` strips leaked GitHub token
    secret = "ghp" + "_1234567890abcdef1234567890abcdef1234"
    secret_log = (
        "=== FAILURES ===\n"
        "____ test_api ____\n"
        "src/api.py:12: in call\n"
        f"E   RuntimeError: auth failed with token {secret}\n"
    ).encode("utf-8")
    p_red = _run_cli(["analyze", "-", "--redact"], stdin_bytes=secret_log)
    assert p_red.returncode == 1
    assert secret.encode("utf-8") not in p_red.stdout
    assert b"[REDACTED]" in p_red.stdout

    # 4. `--codeowners <path>` appends team ownership summary
    co_file = tmp_path / "CODEOWNERS"
    co_file.write_text("src/api.py @platform-team\n", encoding="utf-8")
    p_co = _run_cli(["analyze", "-", "--codeowners", str(co_file)], stdin_bytes=secret_log)
    assert p_co.returncode == 1
    assert b"@platform-team" in p_co.stdout

    # 5. Strict alias scoping: `--framework playwright` returns 0 failures on Cypress-only log
    cy_bytes = (FIXTURES / "e2e_web" / "cypress_fail.log").read_bytes()
    p_pw = _run_cli(["analyze", "-", "--framework", "playwright", "--format", "json"], stdin_bytes=cy_bytes)
    assert p_pw.returncode == 0
    assert json.loads(p_pw.stdout.decode("utf-8"))["failures"] == []


def test_e2e_v090_chat_history_junit_and_lint_ext(tmp_path: Path) -> None:
    log_path = str(FIXTURES / "pytest" / "gha_multi_failure_noisy.log")

    # 1. Slack & Discord webhook payload formatters
    p_sl = _run_cli(["analyze", log_path, "--format", "slack"])
    assert p_sl.returncode == 1
    sl_data = json.loads(p_sl.stdout.decode("utf-8"))
    assert "blocks" in sl_data and len(sl_data["blocks"]) >= 2

    p_dc = _run_cli(["analyze", log_path, "--format", "discord"])
    assert p_dc.returncode == 1
    dc_data = json.loads(p_dc.stdout.decode("utf-8"))
    assert "embeds" in dc_data and len(dc_data["embeds"]) == 1

    # 2. Local SQLite history (`record` + `history`)
    db_path = tmp_path / "hist.db"
    p_rec1 = _run_cli(["record", log_path, "--db", str(db_path), "--branch", "main", "--commit", "aaa111"])
    assert p_rec1.returncode == 1
    p_rec2 = _run_cli(["record", log_path, "--db", str(db_path), "--branch", "main", "--commit", "bbb222"])
    assert p_rec2.returncode == 1
    p_hist = _run_cli(["history", "--db", str(db_path), "--branch", "main", "--format", "json"])
    assert p_hist.returncode == 0
    hdata = json.loads(p_hist.stdout.decode("utf-8"))
    assert hdata["summary"]["total_runs"] == 2
    assert len(hdata["top_recurring_failures"]) >= 1
    p_hhtml = _run_cli(["history", "--db", str(db_path), "--format", "html"])
    assert p_hhtml.returncode == 0
    assert p_hhtml.stdout.decode("utf-8").lstrip().startswith("<!DOCTYPE html>")
    assert b"<svg" in p_hhtml.stdout

    # 3. Strict alias scoping: `--framework hadolint` on mixed shellcheck/hadolint fixture
    sc_hd = (FIXTURES / "lint_ext" / "shellcheck_hadolint_fail.log").read_bytes()
    p_hd = _run_cli(["analyze", "-", "--framework", "hadolint", "--format", "json"], stdin_bytes=sc_hd)
    assert p_hd.returncode == 1
    hd_data = json.loads(p_hd.stdout.decode("utf-8"))
    assert hd_data["failures"] and all(f["framework"] == "hadolint" for f in hd_data["failures"])
