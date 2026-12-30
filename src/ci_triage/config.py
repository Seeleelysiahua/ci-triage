"""Zero-dependency TOML configuration loader and failure ignore filtering."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ci_triage.models import FailureItem

DEFAULT_CONFIG_FILENAME = ".ci-triage.toml"
PYPROJECT_FILENAME = "pyproject.toml"
VALID_FORMATS = frozenset(
    {"text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord"}
)


@dataclass(slots=True)
class CustomRule:
    """User-defined regex rule for extracting failures from custom/proprietary tools."""

    name: str
    pattern: str
    error_type: str = "CustomError"
    file_group: str = "file"
    line_group: str = "line"
    col_group: str = "col"
    message_group: str = "msg"
    code_group: str = "code"
    compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Custom rule 'name' must be a non-empty string.")
        if not isinstance(self.pattern, str) or not self.pattern:
            raise ValueError(
                f"Custom rule '{self.name}' must specify a non-empty regex 'pattern'."
            )
        for attr in (
            "error_type",
            "file_group",
            "line_group",
            "col_group",
            "message_group",
            "code_group",
        ):
            val = getattr(self, attr)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(
                    f"Custom rule '{self.name}' field '{attr}' must be a non-empty string."
                )
        try:
            self.compiled = re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(
                f"Invalid regex in custom rule '{self.name}': {exc}"
            ) from exc


@dataclass
class TriageConfig:
    """Configuration loaded from `.ci-triage.toml` or `[tool.ci-triage]`."""

    format: str | None = None
    max_failures: int | None = None
    context: int | None = None
    threshold: str | None = None
    ignore_patterns: list[str] = field(default_factory=list)
    custom_rules: list[CustomRule] = field(default_factory=list)
    source_path: Path | None = None


def _get_field(data: dict[str, Any], *keys: str) -> Any:
    """Return the first matching key's value from a TOML mapping, or None."""
    for key in keys:
        if key in data:
            return data[key]
    return None


def _parse_optional_non_negative_int(
    value: Any,
    field_name: str,
    source: Path,
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            f"Config '{source}': '{field_name}' must be a non-negative integer, got {value!r}."
        )
    return value


def _compile_ignore_patterns(
    ignore_patterns: Sequence[str],
    *,
    source: Path | None = None,
) -> list[re.Pattern[str]]:
    compiled: list[re.Pattern[str]] = []
    prefix = f"Config '{source}': " if source is not None else ""
    for idx, pattern in enumerate(ignore_patterns):
        if not isinstance(pattern, str) or not pattern:
            raise ValueError(
                f"{prefix}ignore_patterns[{idx}] must be a non-empty regex string."
            )
        try:
            compiled.append(re.compile(pattern))
        except re.error as exc:
            raise ValueError(
                f"{prefix}invalid regex in ignore_patterns[{idx}] ({pattern!r}): {exc}"
            ) from exc
    return compiled


def _parse_custom_rules(raw_rules: Any, source: Path) -> list[CustomRule]:
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, list):
        raise ValueError(
            f"Config '{source}': 'custom_rules' must be an array of tables ([[custom_rules]])."
        )

    rules: list[CustomRule] = []
    for idx, entry in enumerate(raw_rules):
        if not isinstance(entry, dict):
            raise ValueError(
                f"Config '{source}': custom_rules[{idx}] must be a TOML table."
            )
        name = _get_field(entry, "name")
        pattern = _get_field(entry, "pattern")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"Config '{source}': custom_rules[{idx}] requires a non-empty string 'name'."
            )
        if not isinstance(pattern, str) or not pattern:
            raise ValueError(
                f"Config '{source}': custom rule '{name}' requires a non-empty regex 'pattern'."
            )

        kwargs: dict[str, Any] = {
            "name": name.strip(),
            "pattern": pattern,
        }
        optional_map = (
            ("error_type", ("error_type", "error-type")),
            ("file_group", ("file_group", "file-group")),
            ("line_group", ("line_group", "line-group")),
            ("col_group", ("col_group", "col-group")),
            ("message_group", ("message_group", "message-group")),
            ("code_group", ("code_group", "code-group")),
        )
        for attr, aliases in optional_map:
            val = _get_field(entry, *aliases)
            if val is not None:
                kwargs[attr] = val

        try:
            rules.append(CustomRule(**kwargs))
        except ValueError as exc:
            raise ValueError(f"Config '{source}': {exc}") from exc

    return rules


def _parse_config_table(table: dict[str, Any], source: Path) -> TriageConfig:
    if not isinstance(table, dict):
        raise ValueError(f"Config '{source}': expected a TOML table.")

    fmt = _get_field(table, "format")
    if fmt is not None:
        if not isinstance(fmt, str) or fmt not in VALID_FORMATS:
            allowed = ", ".join(sorted(VALID_FORMATS))
            raise ValueError(
                f"Config '{source}': invalid format {fmt!r}. Allowed: {allowed}."
            )

    max_failures = _parse_optional_non_negative_int(
        _get_field(table, "max_failures", "max-failures"),
        "max_failures",
        source,
    )
    context = _parse_optional_non_negative_int(
        _get_field(table, "context"),
        "context",
        source,
    )

    threshold = _get_field(table, "threshold")
    if threshold is not None:
        if not isinstance(threshold, str) or not threshold.strip():
            raise ValueError(
                f"Config '{source}': 'threshold' must be a non-empty string."
            )
        threshold = threshold.strip()

    raw_ignores = _get_field(table, "ignore_patterns", "ignore-patterns")
    ignore_patterns: list[str] = []
    if raw_ignores is not None:
        if not isinstance(raw_ignores, list):
            raise ValueError(
                f"Config '{source}': 'ignore_patterns' must be a list of regex strings."
            )
        _compile_ignore_patterns(raw_ignores, source=source)
        ignore_patterns = list(raw_ignores)

    raw_rules = _get_field(table, "custom_rules", "custom-rules")
    custom_rules = _parse_custom_rules(raw_rules, source)

    return TriageConfig(
        format=fmt,
        max_failures=max_failures,
        context=context,
        threshold=threshold,
        ignore_patterns=ignore_patterns,
        custom_rules=custom_rules,
        source_path=source,
    )


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        raw_bytes = path.read_bytes()
    except OSError:
        raise
    try:
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError(f"Config '{path}' is not valid UTF-8: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid TOML in '{path}': {exc}") from exc
    return data


def _extract_pyproject_section(data: dict[str, Any]) -> dict[str, Any] | None:
    tool = data.get("tool")
    if not isinstance(tool, dict):
        return None
    section = tool.get("ci-triage")
    if section is None:
        section = tool.get("ci_triage")
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ValueError("[tool.ci-triage] in pyproject.toml must be a TOML table.")
    return section


def load_config(
    explicit_path: str | Path | None = None,
    cwd: Path | None = None,
) -> TriageConfig:
    """Load `ci-triage` configuration from an explicit path or auto-discovered files.

    Discovery order when ``explicit_path`` is omitted:
    1. ``<cwd>/.ci-triage.toml``
    2. ``[tool.ci-triage]`` in ``<cwd>/pyproject.toml``
    3. Empty default ``TriageConfig()`` if neither is present.

    Raises:
        FileNotFoundError: If ``explicit_path`` does not exist.
        ValueError: If the TOML syntax, option types, or regex patterns are invalid.
    """
    if explicit_path is not None:
        path = Path(explicit_path)
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        if path.is_dir():
            raise IsADirectoryError(f"Expected a config file but got a directory: {path}")
        data = _read_toml(path)
        if path.name == PYPROJECT_FILENAME:
            section = _extract_pyproject_section(data)
            if section is None:
                return TriageConfig(source_path=path)
            return _parse_config_table(section, path)
        return _parse_config_table(data, path)

    base_dir = Path(cwd) if cwd is not None else Path.cwd()

    dot_config = base_dir / DEFAULT_CONFIG_FILENAME
    if dot_config.is_file():
        data = _read_toml(dot_config)
        return _parse_config_table(data, dot_config)

    pyproject = base_dir / PYPROJECT_FILENAME
    if pyproject.is_file():
        data = _read_toml(pyproject)
        section = _extract_pyproject_section(data)
        if section is not None:
            return _parse_config_table(section, pyproject)

    return TriageConfig()


def apply_ignore_patterns(
    failures: list[FailureItem],
    ignore_patterns: list[str],
) -> list[FailureItem]:
    """Filter out failures matching any compiled ignore regex.

    A failure is excluded if any pattern matches (via ``re.Pattern.search``)
    its ``target``, ``message``, or formatted ``location``.
    """
    if not ignore_patterns:
        return list(failures)

    compiled = _compile_ignore_patterns(ignore_patterns)
    if not failures:
        return []

    kept: list[FailureItem] = []
    for item in failures:
        candidates = [item.target, item.message]
        if item.location is not None:
            candidates.append(item.location.format())

        if any(
            pat.search(text)
            for text in candidates
            if text
            for pat in compiled
        ):
            continue
        kept.append(item)

    return kept


__all__ = [
    "CustomRule",
    "DEFAULT_CONFIG_FILENAME",
    "PYPROJECT_FILENAME",
    "TriageConfig",
    "VALID_FORMATS",
    "apply_ignore_patterns",
    "load_config",
]
