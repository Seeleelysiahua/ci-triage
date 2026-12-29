"""Base parser interface for framework-specific failure extractors."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ci_triage.models import CleanedLog, FailureItem


class BaseParser(ABC):
    """Abstract base class for all CI log framework parsers.

    Subclasses define ``name`` and ``priority`` and implement ``detect`` and
    ``parse``. Higher priority parsers are evaluated first during auto-detection.
    """

    name: str = "base"
    aliases: tuple[str, ...] = ()
    priority: int = 50
    is_fallback: bool = False

    @abstractmethod
    def detect(self, log: CleanedLog) -> float:
        """Return detection confidence in [0.0, 1.0] for this framework."""

    @abstractmethod
    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        """Extract failure items from a cleaned log."""
