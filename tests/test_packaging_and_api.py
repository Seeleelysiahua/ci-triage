"""Packaging (PEP 561 / PEP 639), public API and CLI ``--help`` contract tests."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from importlib import resources
from pathlib import Path

import pytest

import ci_triage
from ci_triage.cli import main

ROOT = Path(__file__).resolve().parent.parent

TOP_LEVEL_COMMANDS = [
    "analyze",
    "diff",
    "trend",
    "diff-failures",
    "flaky",
    "batch",
    "record",
    "history",
    "gha",
    "parsers",
    "init",
    "completion",
]
GHA_SUBCOMMANDS = ["analyze", "diff", "flaky"]

CORE_CALLABLES = [
    "analyze_text",
    "diff_texts",
    "trend_texts",
    "analyze_batch",
    "record_run",
    "query_history",
    "format_analysis_slack",
    "format_analysis_discord",
    "diff_failure_reports",
    "detect_flaky_texts",
]


@pytest.fixture(scope="module")
def pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


# --------------------------------------------------------------------- PEP 561


def test_py_typed_marker_in_source_tree():
    marker = ROOT / "src" / "ci_triage" / "py.typed"
    assert marker.is_file()


def test_py_typed_marker_accessible_via_importlib_resources():
    assert resources.files("ci_triage").joinpath("py.typed").is_file()


# ---------------------------------------------------------------- pyproject.toml


def test_pyproject_zero_dependencies(pyproject):
    assert pyproject["project"]["dependencies"] == []


def test_pyproject_requires_python_at_least_311(pyproject):
    spec = pyproject["project"]["requires-python"]
    assert spec.startswith(">=")
    major, minor = (int(p) for p in spec[2:].split(".")[:2])
    assert (major, minor) >= (3, 11)


def test_pyproject_version_matches_package(pyproject):
    assert pyproject["project"]["version"] == ci_triage.__version__


def test_pyproject_console_script_entry_point(pyproject):
    assert pyproject["project"]["scripts"]["ci-triage"] == "ci_triage.cli:main"


def test_pyproject_pep639_license_expression(pyproject):
    project = pyproject["project"]
    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]
    assert (ROOT / "LICENSE").is_file()


def test_pyproject_requires_modern_setuptools_for_pep639(pyproject):
    assert any(r.replace(" ", "").startswith("setuptools>=77") for r in pyproject["build-system"]["requires"])


# ------------------------------------------------------------------- public API


def test_all_entries_are_unique_strings():
    names = ci_triage.__all__
    assert all(isinstance(n, str) for n in names)
    assert len(names) == len(set(names)), "duplicate entries in __all__"


@pytest.mark.parametrize("name", ci_triage.__all__)
def test_all_symbols_exist_and_not_none(name):
    assert hasattr(ci_triage, name), f"{name} in __all__ but missing"
    assert getattr(ci_triage, name) is not None


@pytest.mark.parametrize("name", CORE_CALLABLES)
def test_core_functions_are_exported_and_callable(name):
    assert name in ci_triage.__all__
    assert callable(getattr(ci_triage, name))


def test_star_import_exposes_all_symbols():
    namespace: dict = {}
    exec("from ci_triage import *", namespace)  # noqa: S102 - contract test
    missing = [n for n in ci_triage.__all__ if n not in namespace]
    assert not missing


# --------------------------------------------------------------------- CLI help


def _run_help(argv: list[str], capsys) -> str:
    try:
        code = main(argv)
    except SystemExit as exc:  # argparse exits on --help
        code = exc.code
    assert code in (0, None), f"{argv} exited with {code!r}"
    out = capsys.readouterr().out
    assert out.strip(), f"{argv} produced no output"
    return out


def test_top_level_help_lists_every_command(capsys):
    out = _run_help(["--help"], capsys)
    assert "usage:" in out.lower()
    for cmd in TOP_LEVEL_COMMANDS:
        assert cmd in out, f"{cmd} missing from top-level --help"


@pytest.mark.parametrize("cmd", TOP_LEVEL_COMMANDS)
def test_command_help_smoke(cmd, capsys):
    out = _run_help([cmd, "--help"], capsys)
    assert "usage:" in out.lower()
    assert f"ci-triage {cmd}" in out


@pytest.mark.parametrize("sub", GHA_SUBCOMMANDS)
def test_gha_subcommand_help_smoke(sub, capsys):
    out = _run_help(["gha", sub, "--help"], capsys)
    assert "usage:" in out.lower()
    assert f"ci-triage gha {sub}" in out


# ------------------------------------------------------------ python -m ci_triage


def test_module_version_output_matches_package():
    proc = subprocess.run(
        [sys.executable, "-m", "ci_triage", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == f"ci-triage {ci_triage.__version__}"


def test_module_help_smoke():
    proc = subprocess.run(
        [sys.executable, "-m", "ci_triage", "--help"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage:" in proc.stdout.lower()
