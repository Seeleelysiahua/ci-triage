"""Built-in framework parsers and default registry factory."""

from __future__ import annotations

from ci_triage.parsers.base import BaseParser
from ci_triage.parsers.bazel_parser import BazelParser
from ci_triage.parsers.cargo_parser import CargoParser
from ci_triage.parsers.cpp_parser import CppBuildParser
from ci_triage.parsers.docker_parser import DockerParser
from ci_triage.parsers.dotnet_parser import DotnetParser
from ci_triage.parsers.e2e_web_parser import E2EWebParser
from ci_triage.parsers.elixir_dart_parser import ElixirDartParser
from ci_triage.parsers.generic_parser import GenericParser
from ci_triage.parsers.go_parser import GoParser
from ci_triage.parsers.infra_parser import InfraParser
from ci_triage.parsers.jest_parser import JestParser
from ci_triage.parsers.junit_xml_parser import JUnitXmlParser
from ci_triage.parsers.jvm_parser import JvmBuildParser
from ci_triage.parsers.lint_ext_parser import LintExtParser
from ci_triage.parsers.linter_parser import LinterParser
from ci_triage.parsers.php_ruby_parser import PhpRubyParser
from ci_triage.parsers.py_static_parser import PyStaticParser
from ci_triage.parsers.pytest_parser import PytestParser
from ci_triage.parsers.swift_parser import SwiftParser
from ci_triage.parsers.terraform_parser import TerraformParser
from ci_triage.parsers.tsc_parser import TscParser
from ci_triage.registry import ParserRegistry


def create_default_registry() -> ParserRegistry:
    """Create a ParserRegistry populated with all built-in parsers."""
    registry = ParserRegistry()
    registry.register(PytestParser())
    registry.register(JUnitXmlParser())
    registry.register(TscParser())
    registry.register(JestParser())
    registry.register(GoParser())
    registry.register(CargoParser())
    registry.register(LinterParser())
    registry.register(LintExtParser())
    registry.register(PyStaticParser())
    registry.register(DockerParser())
    registry.register(DotnetParser())
    registry.register(JvmBuildParser())
    registry.register(TerraformParser())
    registry.register(SwiftParser())
    registry.register(PhpRubyParser())
    registry.register(E2EWebParser())
    registry.register(BazelParser())
    registry.register(CppBuildParser())
    registry.register(ElixirDartParser())
    registry.register(InfraParser())
    registry.register(GenericParser())
    return registry


__all__ = [
    "BaseParser",
    "BazelParser",
    "CargoParser",
    "CppBuildParser",
    "DockerParser",
    "DotnetParser",
    "E2EWebParser",
    "ElixirDartParser",
    "GenericParser",
    "GoParser",
    "InfraParser",
    "JUnitXmlParser",
    "JestParser",
    "JvmBuildParser",
    "LintExtParser",
    "LinterParser",
    "PhpRubyParser",
    "PyStaticParser",
    "PytestParser",
    "SwiftParser",
    "TerraformParser",
    "TscParser",
    "create_default_registry",
]
