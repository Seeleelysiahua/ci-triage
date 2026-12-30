"""Parser registry introspection and repo-aware `.ci-triage.toml` scaffolder."""

from __future__ import annotations

import fnmatch
import inspect
import json
import os
from pathlib import Path
from typing import Any, Sequence

from ci_triage.config import TriageConfig
from ci_triage.parsers import create_default_registry
from ci_triage.registry import ParserRegistry

SCHEMA_VERSION = "1.0"
SUPPORTED_FORMATS: tuple[str, ...] = (
    "text",
    "json",
    "markdown",
    "sarif",
    "html",
    "junit",
    "gha",
)

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"
_MAGENTA = "\x1b[35m"

# Exact filenames -> ecosystem tag
_EXACT_MARKERS: dict[str, str] = {
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "package.json": "node",
    "tsconfig.json": "typescript",
    "Cargo.toml": "rust",
    "go.mod": "go",
    "BUILD.bazel": "bazel",
    "WORKSPACE": "bazel",
    "WORKSPACE.bazel": "bazel",
    "MODULE.bazel": "bazel",
    "CMakeLists.txt": "cpp",
    "pom.xml": "jvm",
    "Package.swift": "swift",
    "Dockerfile": "docker",
    "composer.json": "php",
    "Gemfile": "ruby",
    "mix.exs": "elixir",
    "pubspec.yaml": "dart",
}

# Glob patterns -> ecosystem tag
_GLOB_MARKERS: tuple[tuple[str, str], ...] = (
    ("*.csproj", "dotnet"),
    ("*.sln", "dotnet"),
    ("build.gradle*", "jvm"),
    ("*.tf", "terraform"),
    ("Dockerfile.*", "docker"),
)

# Ecosystem metadata for tailored `.ci-triage.toml` guidance
_ECOSYSTEM_META: dict[str, tuple[str, str]] = {
    "bazel": ("bazel", r"WARNING:.*deprecated"),
    "cpp": ("cpp (gcc/clang/msvc/cmake/ctest)", r"warning:.*unused"),
    "dart": ("elixir-dart (dart/flutter)", r"info\s+[•-]\s+.*unused_import"),
    "docker": ("docker (buildkit)", r"WARN:.*FromAsCasing"),
    "dotnet": ("dotnet (msbuild/xunit/nunit)", r"CS0168|warning CS"),
    "elixir": ("elixir-dart (exunit/mix)", r"warning: variable .* is unused"),
    "go": ("go (go test / go build)", r"go: downloading"),
    "jvm": ("jvm (gradle/maven)", r"Note:.*uses or overrides a deprecated API"),
    "node": ("jest (jest/vitest), linter (eslint)", r"ExperimentalWarning"),
    "php": ("php-ruby (phpunit)", r"PHP Deprecated:"),
    "python": ("pytest, linter (ruff)", r"DeprecationWarning|PytestCacheWarning"),
    "ruby": ("php-ruby (rspec)", r"warning:.*deprecated"),
    "rust": ("cargo (rustc/cargo test)", r"warning:.*dead_code"),
    "swift": ("swift (swift test/xcodebuild)", r"warning:.*never used"),
    "terraform": ("terraform (terraform/opentofu)", r"Warning:.*deprecated"),
    "typescript": ("tsc, jest, linter (eslint)", r"TS6133|ExperimentalWarning"),
}


def _style(text: str, *codes: str, enabled: bool) -> str:
    if not enabled or not codes:
        return text
    return f"{''.join(codes)}{text}{_RESET}"


def list_parsers_data(
    cfg: TriageConfig | None = None,
    *,
    registry: ParserRegistry | None = None,
) -> dict[str, Any]:
    """Return structured metadata for registered parsers, custom rules, and formats."""
    reg = registry if registry is not None else create_default_registry()
    parsers_data: list[dict[str, Any]] = []
    for parser in reg.all_parsers():
        doc = inspect.getdoc(parser) or ""
        description = doc.splitlines()[0].strip() if doc else ""
        parsers_data.append(
            {
                "name": parser.name,
                "priority": parser.priority,
                "aliases": list(parser.aliases),
                "is_fallback": bool(parser.is_fallback),
                "description": description,
            }
        )

    custom_rules = [
        {
            "name": rule.name,
            "error_type": rule.error_type,
            "pattern": rule.pattern,
        }
        for rule in (cfg.custom_rules if cfg is not None else ())
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "command": "parsers",
        "parsers": parsers_data,
        "custom_rules": custom_rules,
        "supported_formats": list(SUPPORTED_FORMATS),
    }


def format_parsers_json(data: dict[str, Any]) -> str:
    """Serialize parser registry introspection data to deterministic JSON."""
    return json.dumps(data, indent=2, ensure_ascii=False)


def format_parsers_text(data: dict[str, Any], *, color: bool = False) -> str:
    """Render parser registry introspection data as a concise terminal table."""
    parsers = data.get("parsers", [])
    custom_rules = data.get("custom_rules", [])
    formats = data.get("supported_formats", [])

    counts_label = f"({len(parsers)} built-in, {len(custom_rules)} custom rules)"
    header = (
        f"{_style('ci-triage parsers', _BOLD, _CYAN, enabled=color)}  "
        f"{_style(counts_label, _DIM, enabled=color)}"
    )
    lines: list[str] = [header, _style("─" * 72, _DIM, enabled=color)]

    name_width = max((len(str(p.get("name", ""))) for p in parsers), default=8)
    for entry in parsers:
        name = str(entry.get("name", ""))
        prio = int(entry.get("priority", 0))
        aliases = entry.get("aliases") or []
        is_fallback = bool(entry.get("is_fallback", False))
        desc = str(entry.get("description", ""))

        name_col = _style(
            f"{name:<{name_width}}",
            _BOLD,
            _GREEN if not is_fallback else _YELLOW,
            enabled=color,
        )
        prio_col = _style(f"p={prio:>3d}", _DIM, enabled=color)
        fb_tag = f" {_style('[fallback]', _YELLOW, enabled=color)}" if is_fallback else ""
        if aliases:
            alias_text = "(aliases: " + ", ".join(str(a) for a in aliases) + ")"
            alias_str = f" {_style(alias_text, _MAGENTA, enabled=color)}"
        else:
            alias_str = ""
        lines.append(f"  {name_col}  {prio_col}{fb_tag}  {desc}{alias_str}")

    if custom_rules:
        lines.append("")
        lines.append(_style(f"Custom rules ({len(custom_rules)}):", _BOLD, enabled=color))
        for rule in custom_rules:
            rname = _style(str(rule.get("name", "")), _BOLD, _CYAN, enabled=color)
            err_type = rule.get("error_type", "CustomError")
            rtype = _style(f"[{err_type}]", _MAGENTA, enabled=color)
            rpat = _style(str(rule.get("pattern", "")), _DIM, enabled=color)
            lines.append(f"  {rname} {rtype}  {rpat}")

    lines.append("")
    fmt_label = _style("Supported formats:", _BOLD, enabled=color)
    lines.append(f"{fmt_label} {', '.join(str(f) for f in formats)}")
    return "\n".join(lines)


def detect_repo_ecosystems(root: Path) -> list[str]:
    """Scan ``root`` for standard ecosystem marker files and return sorted tags."""
    root_path = Path(root)
    if not root_path.is_dir():
        return []

    detected: set[str] = set()
    try:
        entries = list(os.scandir(root_path))
    except OSError:
        return []

    for entry in entries:
        if not entry.is_file():
            continue
        fname = entry.name
        exact = _EXACT_MARKERS.get(fname)
        if exact is not None:
            detected.add(exact)
            continue
        for pattern, tag in _GLOB_MARKERS:
            if fnmatch.fnmatchcase(fname, pattern):
                detected.add(tag)

    return sorted(detected)


def render_starter_config(ecosystems: Sequence[str]) -> str:
    """Render a valid, well-commented `.ci-triage.toml` tailored to ``ecosystems``."""
    tags = sorted(dict.fromkeys(str(e).strip().lower() for e in ecosystems if str(e).strip()))
    eco_summary = ", ".join(tags) if tags else "none detected (generic defaults)"

    lines: list[str] = [
        "# ci-triage configuration — generated by `ci-triage init`",
        f"# Detected ecosystems: {eco_summary}",
    ]

    active_parsers = [
        f"{tag}: {_ECOSYSTEM_META[tag][0]}" for tag in tags if tag in _ECOSYSTEM_META
    ]
    if active_parsers:
        lines.append("# Recommended built-in parsers (auto-detected by default):")
        for item in active_parsers:
            lines.append(f"#   - {item}")

    lines.extend(
        [
            "",
            '# Default output format: "text" | "json" | "markdown" | "sarif" | "html" | "junit" | "gha"',
            'format = "text"',
            "",
            "# Maximum unique failures displayed in analyze/batch reports (0 = unlimited)",
            "max_failures = 20",
            "",
            "# Maximum folded context lines shown per failure",
            "context = 8",
            "",
            '# Duration regression threshold for `diff` / `trend` (e.g. "20%", "2s", or "20%,2s")',
            'threshold = "20%,2s"',
            "",
            "# Regex patterns to ignore noisy/known warnings (matched against target, message, or location)",
            "ignore_patterns = [",
        ]
    )

    sample_ignores = [
        (tag, _ECOSYSTEM_META[tag][1]) for tag in tags if tag in _ECOSYSTEM_META
    ]
    if sample_ignores:
        for tag, pattern in sample_ignores:
            lines.append(f"  # '{pattern}',  # {tag}")
    else:
        lines.append("  # 'DeprecationWarning',")

    lines.extend(
        [
            "]",
            "",
            "# Optional custom regex rules for internal or proprietary build tools:",
            "# [[custom_rules]]",
            '# name = "internal-tool"',
            '# error_type = "BuildError"',
            r'# pattern = "^ERR (?P<file>[^:]+):(?P<line>\d+): (?P<msg>.+)$"',
            "",
        ]
    )
    return "\n".join(lines)


def write_starter_config(
    target: Path,
    *,
    root: Path | None = None,
    force: bool = False,
) -> tuple[Path, list[str]]:
    """Write a starter `.ci-triage.toml` to ``target`` and return ``(target, ecosystems)``.

    Raises:
        FileExistsError: If ``target`` already exists and ``force`` is ``False``.
    """
    target_path = Path(target)
    if target_path.exists() and not force:
        raise FileExistsError(
            f"Config file already exists: {target_path}. Pass force=True (--force) to overwrite."
        )

    scan_root = Path(root) if root is not None else target_path.parent
    ecosystems = detect_repo_ecosystems(scan_root)
    content = render_starter_config(ecosystems)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(content, encoding="utf-8")
    return target_path, ecosystems


__all__ = [
    "SCHEMA_VERSION",
    "SUPPORTED_FORMATS",
    "detect_repo_ecosystems",
    "format_parsers_json",
    "format_parsers_text",
    "list_parsers_data",
    "render_starter_config",
    "write_starter_config",
]
