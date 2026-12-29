"""Built-in framework parsers and default registry factory."""

from __future__ import annotations

from ci_triage.parsers.base import BaseParser
from ci_triage.parsers.pytest_parser import PytestParser
from ci_triage.parsers.tsc_parser import TscParser
from ci_triage.registry import ParserRegistry


def create_default_registry() -> ParserRegistry:
    """Create a ParserRegistry populated with all built-in parsers."""
    registry = ParserRegistry()
    registry.register(PytestParser())
    registry.register(TscParser())
    return registry


__all__ = [
    "BaseParser",
    "PytestParser",
    "TscParser",
    "create_default_registry",
]
