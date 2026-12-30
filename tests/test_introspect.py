"""Tests for parser registry introspection and repo-aware `.ci-triage.toml` scaffolding."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from ci_triage.config import CustomRule, TriageConfig, load_config
from ci_triage.differ import parse_threshold
from ci_triage.introspect import (
    SCHEMA_VERSION,
    SUPPORTED_FORMATS,
    detect_repo_ecosystems,
    format_parsers_json,
    format_parsers_text,
    list_parsers_data,
    render_starter_config,
    write_starter_config,
)
from ci_triage.parsers import create_default_registry


class TestListParsersData:
    def test_default_structure_and_ordering(self) -> None:
        data = list_parsers_data()
        assert data["schema_version"] == SCHEMA_VERSION == "1.0"
        assert data["command"] == "parsers"
        assert data["custom_rules"] == []
        assert data["supported_formats"] == [
            "text",
            "json",
            "markdown",
            "sarif",
            "html",
            "junit",
            "gha",
        ]
        assert tuple(data["supported_formats"]) == SUPPORTED_FORMATS

        reg = create_default_registry()
        parsers = data["parsers"]
        assert [p["name"] for p in parsers] == reg.names()
        assert len(parsers) >= 16

        priorities = [p["priority"] for p in parsers]
        assert priorities == sorted(priorities, reverse=True)

        required_keys = {"name", "priority", "aliases", "is_fallback", "description"}
        for entry in parsers:
            assert set(entry.keys()) == required_keys
            assert isinstance(entry["aliases"], list)
            assert isinstance(entry["is_fallback"], bool)
            assert isinstance(entry["description"], str) and entry["description"]

        fallbacks = [p["name"] for p in parsers if p["is_fallback"]]
        assert fallbacks == ["generic"]

    def test_includes_custom_rules_from_config(self) -> None:
        cfg = TriageConfig(
            custom_rules=[
                CustomRule(
                    name="acme-build",
                    pattern=r"^ACME_ERR (?P<file>[^:]+):(?P<line>\d+): (?P<msg>.+)$",
                    error_type="AcmeError",
                ),
            ]
        )
        data = list_parsers_data(cfg)
        assert data["custom_rules"] == [
            {
                "name": "acme-build",
                "error_type": "AcmeError",
                "pattern": r"^ACME_ERR (?P<file>[^:]+):(?P<line>\d+): (?P<msg>.+)$",
            }
        ]


class TestFormatParsers:
    def test_format_parsers_json_roundtrip(self) -> None:
        cfg = TriageConfig(
            custom_rules=[CustomRule(name="my-rule", pattern=r"^ERR: (?P<msg>.+)$")]
        )
        data = list_parsers_data(cfg)
        rendered = format_parsers_json(data)
        parsed = json.loads(rendered)
        assert parsed == data

    def test_format_parsers_text_plain_and_color(self) -> None:
        cfg = TriageConfig(
            custom_rules=[
                CustomRule(
                    name="custom-lint",
                    pattern=r"^LINT (?P<msg>.+)$",
                    error_type="LintError",
                )
            ]
        )
        data = list_parsers_data(cfg)

        plain = format_parsers_text(data, color=False)
        assert "\x1b[" not in plain
        assert "ci-triage parsers" in plain
        assert "pytest" in plain
        assert "generic" in plain
        assert "[fallback]" in plain
        assert "vitest" in plain
        assert "Custom rules (1):" in plain
        assert "custom-lint" in plain
        assert "[LintError]" in plain
        assert "Supported formats: text, json, markdown, sarif, html, junit, gha" in plain

        colored = format_parsers_text(data, color=True)
        assert "\x1b[" in colored
        assert "pytest" in colored
        assert "custom-lint" in colored


class TestDetectRepoEcosystems:
    def test_empty_and_nonexistent_dir(self, tmp_path: Path) -> None:
        assert detect_repo_ecosystems(tmp_path) == []
        assert detect_repo_ecosystems(tmp_path / "does-not-exist") == []
        marker_file = tmp_path / "plain.txt"
        marker_file.write_text("hello", encoding="utf-8")
        assert detect_repo_ecosystems(marker_file) == []

    @pytest.mark.parametrize(
        ("filename", "expected_tag"),
        [
            ("pyproject.toml", "python"),
            ("requirements.txt", "python"),
            ("package.json", "node"),
            ("tsconfig.json", "typescript"),
            ("Cargo.toml", "rust"),
            ("go.mod", "go"),
            ("BUILD.bazel", "bazel"),
            ("WORKSPACE", "bazel"),
            ("CMakeLists.txt", "cpp"),
            ("MyApp.csproj", "dotnet"),
            ("MyApp.sln", "dotnet"),
            ("pom.xml", "jvm"),
            ("build.gradle", "jvm"),
            ("build.gradle.kts", "jvm"),
            ("main.tf", "terraform"),
            ("Package.swift", "swift"),
            ("Dockerfile", "docker"),
            ("Dockerfile.ci", "docker"),
            ("composer.json", "php"),
            ("Gemfile", "ruby"),
            ("mix.exs", "elixir"),
            ("pubspec.yaml", "dart"),
        ],
    )
    def test_single_marker_detection(
        self, tmp_path: Path, filename: str, expected_tag: str
    ) -> None:
        (tmp_path / filename).write_text("", encoding="utf-8")
        assert detect_repo_ecosystems(tmp_path) == [expected_tag]

    def test_polyglot_repo_sorted_and_deduplicated(self, tmp_path: Path) -> None:
        for name in (
            "pyproject.toml",
            "requirements.txt",
            "tsconfig.json",
            "package.json",
            "Cargo.toml",
            "main.tf",
            "variables.tf",
            "Dockerfile",
            "go.mod",
        ):
            (tmp_path / name).write_text("", encoding="utf-8")
        # Directories sharing marker names must be ignored
        (tmp_path / "Gemfile").mkdir()

        detected = detect_repo_ecosystems(tmp_path)
        assert detected == ["docker", "go", "node", "python", "rust", "terraform", "typescript"]


class TestStarterConfig:
    @pytest.mark.parametrize(
        "ecosystems",
        [
            [],
            ["python"],
            ["python", "typescript", "docker", "terraform"],
            ["rust", "go", "dotnet", "jvm", "cpp", "bazel", "swift", "php", "ruby", "elixir", "dart"],
        ],
    )
    def test_render_roundtrips_tomllib_and_load_config(
        self, tmp_path: Path, ecosystems: list[str]
    ) -> None:
        rendered = render_starter_config(ecosystems)
        assert rendered.endswith("\n")

        parsed = tomllib.loads(rendered)
        assert parsed["format"] == "text"
        assert parsed["max_failures"] == 20
        assert parsed["context"] == 8
        assert parsed["threshold"] == "20%,2s"
        assert parsed["ignore_patterns"] == []

        cfg_path = tmp_path / ".ci-triage.toml"
        cfg_path.write_text(rendered, encoding="utf-8")
        cfg = load_config(cfg_path)
        assert cfg.format == "text"
        assert cfg.max_failures == 20
        assert cfg.context == 8
        assert cfg.threshold == "20%,2s"
        assert cfg.ignore_patterns == []
        assert cfg.custom_rules == []
        assert cfg.source_path == cfg_path
        # Verify threshold string parses cleanly with differ.parse_threshold
        thresh = parse_threshold(cfg.threshold)
        assert thresh.min_pct == pytest.approx(20.0)
        assert thresh.min_delta_ms == pytest.approx(2000.0)

        for tag in ecosystems:
            assert tag in rendered

    def test_write_starter_config_and_force_behavior(self, tmp_path: Path) -> None:
        (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
        (tmp_path / "Dockerfile").write_text("FROM python:3.11\n", encoding="utf-8")

        target = tmp_path / ".ci-triage.toml"
        written_path, ecosystems = write_starter_config(target)
        assert written_path == target
        assert ecosystems == ["docker", "python"]
        assert target.is_file()

        cfg = load_config(target)
        assert cfg.format == "text"
        assert "docker, python" in target.read_text(encoding="utf-8")

        # Existing file without force raises FileExistsError and leaves file untouched
        target.write_text('format = "json"\n', encoding="utf-8")
        with pytest.raises(FileExistsError):
            write_starter_config(target, force=False)
        assert target.read_text(encoding="utf-8") == 'format = "json"\n'

        # With force=True it overwrites cleanly
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'demo'\n", encoding="utf-8")
        written_path, ecosystems = write_starter_config(target, force=True)
        assert written_path == target
        assert ecosystems == ["docker", "python", "rust"]
        assert load_config(target).format == "text"
        assert "rust" in target.read_text(encoding="utf-8")

    def test_write_starter_config_explicit_root_and_nested_target(
        self, tmp_path: Path
    ) -> None:
        repo_root = tmp_path / "repo"
        repo_root.mkdir()
        (repo_root / "go.mod").write_text("module example.com/demo\n", encoding="utf-8")

        target = tmp_path / "out" / "nested" / ".ci-triage.toml"
        written_path, ecosystems = write_starter_config(target, root=repo_root)
        assert written_path == target
        assert ecosystems == ["go"]
        assert tomllib.loads(target.read_text(encoding="utf-8"))["format"] == "text"
