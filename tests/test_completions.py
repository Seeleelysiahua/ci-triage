"""Tests for zero-dependency shell completion script generation."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from ci_triage.completions import (
    ALL_FORMATS,
    SUPPORTED_SHELLS,
    generate_completion,
    get_framework_choices,
)
from ci_triage.parsers import create_default_registry

EXPECTED_SUBCOMMANDS = (
    "analyze",
    "diff",
    "trend",
    "diff-failures",
    "flaky",
    "batch",
    "gha",
    "parsers",
    "init",
    "completion",
)

EXPECTED_FLAGS = (
    "--format",
    "--framework",
    "--threshold",
    "--top",
    "--config",
    "--fail-on-regression",
    "--fail-on-new",
    "--fail-on-flaky",
    "--color",
    "--no-color",
    "--max-failures",
    "--context",
)


class TestCompletionGeneration:
    """Verify idiomatic completion output for bash, zsh, and fish."""

    @pytest.mark.parametrize(
        ("shell", "marker"),
        [
            ("bash", "complete -F"),
            ("zsh", "#compdef ci-triage"),
            ("fish", "complete -c ci-triage"),
        ],
    )
    def test_generates_non_empty_idiomatic_script(self, shell: str, marker: str) -> None:
        script = generate_completion(shell)
        assert script.strip()
        assert marker in script
        assert script.endswith("\n")

    def test_bash_passes_syntax_validation(self) -> None:
        script = generate_completion("bash")
        result = subprocess.run(
            ["bash", "-n"],
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, f"bash -n failed: {result.stderr}"

    def test_zsh_passes_syntax_validation_when_available(self) -> None:
        zsh_bin = shutil.which("zsh")
        if zsh_bin is None:
            pytest.skip("zsh binary not available")
        script = generate_completion("zsh")
        result = subprocess.run(
            [zsh_bin, "-n"],
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, f"zsh -n failed: {result.stderr}"

    @pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
    def test_all_subcommands_present(self, shell: str) -> None:
        script = generate_completion(shell)
        for cmd in EXPECTED_SUBCOMMANDS:
            assert cmd in script, f"Missing subcommand {cmd!r} in {shell} completion"
        # Nested gha subcommands
        for sub in ("analyze", "diff", "flaky"):
            assert sub in script

    @pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
    def test_all_registered_parsers_and_aliases_present(self, shell: str) -> None:
        script = generate_completion(shell)
        registry = create_default_registry()
        assert "auto" in script
        for parser in registry.all_parsers():
            assert parser.name in script, f"Missing parser {parser.name!r} in {shell}"
            for alias in parser.aliases:
                assert alias in script, f"Missing alias {alias!r} in {shell}"

    @pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
    def test_formats_and_major_flags_present(self, shell: str) -> None:
        script = generate_completion(shell)
        for fmt in ALL_FORMATS:
            assert fmt in script, f"Missing format {fmt!r} in {shell}"
        for flag in EXPECTED_FLAGS:
            if shell == "fish":
                # Fish declares long options via `-l <name>` without leading `--`.
                assert f"-l {flag.lstrip('-')}" in script, f"Missing {flag} in fish"
            else:
                assert flag in script, f"Missing flag {flag!r} in {shell}"

    @pytest.mark.parametrize("bad_shell", ["", "sh", "powershell", "tcsh", "ksh", "unknown"])
    def test_invalid_shell_raises_value_error(self, bad_shell: str) -> None:
        with pytest.raises(ValueError, match="Unsupported shell"):
            generate_completion(bad_shell)

    @pytest.mark.parametrize("variant", ["BASH", "  zsh ", "Fish"])
    def test_case_and_whitespace_normalized(self, variant: str) -> None:
        assert generate_completion(variant) == generate_completion(variant.strip().lower())


class TestFrameworkChoices:
    """Verify dynamic framework discovery from the default parser registry."""

    def test_framework_choices_include_auto_and_all_parsers_without_duplicates(self) -> None:
        choices = get_framework_choices()
        assert choices[0] == "auto"
        assert len(choices) == len(set(choices))

        registry = create_default_registry()
        for parser in registry.all_parsers():
            assert parser.name in choices
            for alias in parser.aliases:
                assert alias in choices

    def test_framework_choices_dynamic_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class _DummyParser:
            name = "custom-ci"
            aliases = ("cci",)

        class _DummyRegistry:
            def all_parsers(self) -> list[_DummyParser]:
                return [_DummyParser()]

        monkeypatch.setattr("ci_triage.completions.create_default_registry", _DummyRegistry)
        assert get_framework_choices() == ["auto", "custom-ci", "cci"]
        assert "custom-ci" in generate_completion("bash")
        assert "cci" in generate_completion("zsh")
        assert "custom-ci" in generate_completion("fish")
