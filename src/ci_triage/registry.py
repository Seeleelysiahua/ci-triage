"""Extensible parser registry for framework auto-detection and lookup."""

from __future__ import annotations

from ci_triage.models import CleanedLog
from ci_triage.parsers.base import BaseParser


class ParserRegistry:
    """Registry managing framework parsers ordered by priority."""

    def __init__(self) -> None:
        self._parsers: dict[str, BaseParser] = {}

    def register(self, parser: BaseParser) -> None:
        """Register (or replace) a parser instance by its unique name."""
        self._parsers[parser.name] = parser

    def get(self, name: str) -> BaseParser | None:
        """Return a registered parser by canonical name or alias (case-insensitive)."""
        key = name.lower()
        if key in self._parsers:
            return self._parsers[key]
        for parser in self._parsers.values():
            if key in parser.aliases:
                return parser
        return None

    def names(self) -> list[str]:
        """Return all registered parser names ordered by descending priority."""
        return [p.name for p in self.all_parsers()]

    def all_parsers(self) -> list[BaseParser]:
        """Return all registered parsers sorted by descending priority."""
        return sorted(
            self._parsers.values(),
            key=lambda p: (-p.priority, p.name),
        )

    def detect_candidates(
        self,
        log: CleanedLog,
        *,
        min_confidence: float = 0.25,
    ) -> list[tuple[BaseParser, float]]:
        """Score non-fallback parsers and return matches above ``min_confidence``."""
        scored: list[tuple[BaseParser, float]] = []
        for parser in self.all_parsers():
            if parser.is_fallback:
                continue
            score = parser.detect(log)
            if score >= min_confidence:
                scored.append((parser, score))
        scored.sort(key=lambda item: (-item[1], -item[0].priority, item[0].name))
        return scored

    def fallback_parser(self) -> BaseParser | None:
        """Return the registered fallback parser, if any."""
        for parser in self.all_parsers():
            if parser.is_fallback:
                return parser
        return None
