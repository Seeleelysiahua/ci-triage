"""Command-line interface for `ci-triage`."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from ci_triage import __version__
from ci_triage.analyzer import analyze_text
from ci_triage.batch import analyze_batch, format_batch_report
from ci_triage.codeowners import CodeOwners, format_owners_summary
from ci_triage.completions import generate_completion
from ci_triage.config import TriageConfig, load_config
from ci_triage.differ import diff_texts, parse_threshold
from ci_triage.failure_diff import diff_failure_logs, format_failure_diff_report
from ci_triage.flaky import detect_flaky_texts, format_flaky_report
from ci_triage.formatters import (
    format_analysis_report,
    format_diff_report,
    format_trend_report,
)
from ci_triage.gha import GhCliError, fetch_gha_run_log, list_gha_run_ids
from ci_triage.hints import summarize_hints
from ci_triage.history import (
    DEFAULT_HISTORY_DB,
    format_history_report,
    query_history,
    record_run,
)
from ci_triage.introspect import (
    format_parsers_json,
    format_parsers_text,
    list_parsers_data,
    write_starter_config,
)
from ci_triage.io_utils import read_log_bytes
from ci_triage.redact import redact_report
from ci_triage.trend import trend_texts

EXIT_OK = 0
EXIT_FAILURES_FOUND = 1
EXIT_CLI_ERROR = 2


def _should_use_color(no_color_flag: bool, force_color_flag: bool = False) -> bool:
    if no_color_flag:
        return False
    if force_color_flag:
        return True
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("FORCE_COLOR") not in (None, "", "0"):
        return True
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def _read_input(file_arg: str | None) -> tuple[bytes, str]:
    """Read raw log bytes from a file path or stdin."""
    if file_arg is None or file_arg == "-":
        if sys.stdin is None or sys.stdin.isatty():
            raise ValueError(
                "No input file provided and stdin is interactive. "
                "Pass a FILE path or pipe a log via stdin."
            )
        raw = sys.stdin.buffer.read()
        if not raw:
            raise ValueError("Empty input received from stdin.")
        return raw, "<stdin>"

    path = Path(file_arg)
    if not path.exists():
        raise FileNotFoundError(f"Log file not found: {file_arg}")
    if path.is_dir():
        raise IsADirectoryError(f"Expected a file but got a directory: {file_arg}")
    return read_log_bytes(path), str(path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ci-triage",
        description=(
            "Deterministic, zero-dependency CI/build log failure root-cause "
            "extractor and duration regression comparator."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="subcommand", metavar="<command>")

    # Subcommand 1: analyze
    analyze_p = subparsers.add_parser(
        "analyze",
        help="Extract failure root causes, locations, and folded context from a log.",
    )
    analyze_p.add_argument(
        "file",
        nargs="?",
        default=None,
        help="Path to log file (omit or pass '-' to read from stdin).",
    )
    analyze_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord"),
        default=None,
        help="Output format (default: text or config default).",
    )
    analyze_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser or alias (see 'ci-triage parsers') or 'auto' (default: auto).",
    )
    analyze_p.add_argument(
        "--max-failures",
        type=int,
        default=None,
        help="Maximum unique failures to display; 0 for unlimited (default: 20).",
    )
    analyze_p.add_argument(
        "--context",
        type=int,
        default=None,
        help="Maximum folded context lines per failure (default: 8).",
    )
    analyze_p.add_argument(
        "--config",
        default=None,
        help="Path to .ci-triage.toml or pyproject.toml configuration file.",
    )
    analyze_p.add_argument(
        "--no-dedupe",
        action="store_true",
        help="Disable root-cause grouping across multiple targets.",
    )
    analyze_p.add_argument(
        "--hints",
        action="store_true",
        help="Append deterministic remediation hints in text/markdown output.",
    )
    analyze_p.add_argument(
        "--redact",
        action="store_true",
        help="Redact secrets, tokens, and credentials from extracted failure output.",
    )
    analyze_p.add_argument(
        "--codeowners",
        nargs="?",
        const="auto",
        default=None,
        help="Route failures to CODEOWNERS teams (optional path; defaults to auto-discovery).",
    )
    analyze_p.add_argument(
        "--color",
        action="store_true",
        help="Force ANSI color output in text mode even when piped.",
    )
    analyze_p.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output in text mode.",
    )

    # Subcommand 2: diff
    diff_p = subparsers.add_parser(
        "diff",
        help="Compare step and test-case durations between baseline and current logs.",
    )
    diff_p.add_argument(
        "baseline",
        help="Path to the baseline log file.",
    )
    diff_p.add_argument(
        "current",
        help="Path to the current log file.",
    )
    diff_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "gha", "slack"),
        default=None,
        help="Output format (default: text or config default).",
    )
    diff_p.add_argument(
        "--top",
        type=int,
        default=10,
        help="Maximum slowest regressions to show; 0 for unlimited (default: 10).",
    )
    diff_p.add_argument(
        "--threshold",
        default=None,
        help="Filter regressions by pct and/or duration, e.g. '20%%', '2s', or '20%%,2s'.",
    )
    diff_p.add_argument(
        "--config",
        default=None,
        help="Path to .ci-triage.toml or pyproject.toml configuration file.",
    )
    diff_p.add_argument(
        "--kind",
        choices=("auto", "step", "test", "all"),
        default="auto",
        help="Filter timing granularity (default: auto).",
    )
    diff_p.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Exit with code 1 if one or more regressions match the active threshold.",
    )
    diff_p.add_argument(
        "--color",
        action="store_true",
        help="Force ANSI color output in text mode even when piped.",
    )
    diff_p.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output in text mode.",
    )

    # Subcommand 3: trend
    trend_p = subparsers.add_parser(
        "trend",
        help="Track multi-run duration trends across 2+ chronological logs or JUnit XML files.",
    )
    trend_p.add_argument(
        "files",
        nargs="+",
        help="Two or more chronological log or JUnit XML paths (oldest to newest).",
    )
    trend_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html"),
        default=None,
        help="Output format (default: text or config default).",
    )
    trend_p.add_argument(
        "--top",
        type=int,
        default=10,
        help="Maximum slowest-trending items to show; 0 for unlimited (default: 10).",
    )
    trend_p.add_argument(
        "--threshold",
        default=None,
        help="Filter trending slowdowns by pct and/or duration, e.g. '20%%', '2s', or '20%%,2s'.",
    )
    trend_p.add_argument(
        "--config",
        default=None,
        help="Path to .ci-triage.toml or pyproject.toml configuration file.",
    )
    trend_p.add_argument(
        "--kind",
        choices=("auto", "step", "test", "all"),
        default="auto",
        help="Filter timing granularity (default: auto).",
    )
    trend_p.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Exit with code 1 if one or more slowing trends match the active threshold.",
    )
    trend_p.add_argument(
        "--color",
        action="store_true",
        help="Force ANSI color output in text mode even when piped.",
    )
    trend_p.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output in text mode.",
    )

    # Subcommand 4: gha (live GitHub Actions wrapper via `gh` CLI)
    gha_p = subparsers.add_parser(
        "gha",
        help="Fetch and triage/diff live GitHub Actions runs using your authenticated `gh` CLI.",
    )
    gha_sub = gha_p.add_subparsers(dest="gha_action", metavar="<action>")

    gha_analyze_p = gha_sub.add_parser(
        "analyze",
        help="Fetch failed logs for a GitHub Actions run ID and extract failure root causes.",
    )
    gha_analyze_p.add_argument("run_id", help="GitHub Actions workflow run ID.")
    gha_analyze_p.add_argument(
        "-R",
        "--repo",
        default=None,
        help="Target GitHub repository in OWNER/REPO format (defaults to current git repo).",
    )
    gha_analyze_p.add_argument(
        "--full-log",
        action="store_true",
        help="Fetch the full run log instead of only failed jobs (--log instead of --log-failed).",
    )
    gha_analyze_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord"),
        default=None,
        help="Output format (default: text or config default).",
    )
    gha_analyze_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser or alias (see 'ci-triage parsers') or 'auto' (default: auto).",
    )
    gha_analyze_p.add_argument(
        "--max-failures",
        type=int,
        default=None,
        help="Maximum unique failures to display; 0 for unlimited (default: 20).",
    )
    gha_analyze_p.add_argument(
        "--context",
        type=int,
        default=None,
        help="Maximum folded context lines per failure (default: 8).",
    )
    gha_analyze_p.add_argument("--config", default=None)
    gha_analyze_p.add_argument(
        "--no-dedupe",
        action="store_true",
        help="Disable root-cause grouping across multiple targets.",
    )
    gha_analyze_p.add_argument("--color", action="store_true")
    gha_analyze_p.add_argument("--no-color", action="store_true")

    gha_diff_p = gha_sub.add_parser(
        "diff",
        help="Fetch logs for two GitHub Actions run IDs and compare step/test durations.",
    )
    gha_diff_p.add_argument("baseline_run_id", help="Baseline GitHub Actions run ID.")
    gha_diff_p.add_argument("current_run_id", help="Current GitHub Actions run ID.")
    gha_diff_p.add_argument(
        "-R",
        "--repo",
        default=None,
        help="Target GitHub repository in OWNER/REPO format (defaults to current git repo).",
    )
    gha_diff_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "gha", "slack"),
        default=None,
        help="Output format (default: text or config default).",
    )
    gha_diff_p.add_argument("--top", type=int, default=10)
    gha_diff_p.add_argument("--threshold", default=None)
    gha_diff_p.add_argument("--config", default=None)
    gha_diff_p.add_argument(
        "--kind",
        choices=("auto", "step", "test", "all"),
        default="auto",
    )
    gha_diff_p.add_argument("--fail-on-regression", action="store_true")
    gha_diff_p.add_argument("--color", action="store_true")
    gha_diff_p.add_argument("--no-color", action="store_true")

    gha_flaky_p = gha_sub.add_parser(
        "flaky",
        help="Fetch recent GitHub Actions workflow runs and detect flaky tests.",
    )
    gha_flaky_p.add_argument(
        "--workflow",
        default=None,
        help="Workflow filename or name (e.g. ci.yml).",
    )
    gha_flaky_p.add_argument("--branch", default=None, help="Filter runs by git branch.")
    gha_flaky_p.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Number of recent completed runs to analyze (default: 10, min: 2).",
    )
    gha_flaky_p.add_argument("-R", "--repo", default=None)
    gha_flaky_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "gha"),
        default=None,
        help="Output format (default: text or config default).",
    )
    gha_flaky_p.add_argument(
        "--top",
        type=int,
        default=20,
        help="Maximum flaky tests to show; 0 for unlimited (default: 20).",
    )
    gha_flaky_p.add_argument(
        "--min-flips",
        type=int,
        default=1,
        help="Minimum pass/fail transitions to classify as flaky (default: 1).",
    )
    gha_flaky_p.add_argument("--include-always-failing", action="store_true")
    gha_flaky_p.add_argument("--fail-on-flaky", action="store_true")
    gha_flaky_p.add_argument("--config", default=None)
    gha_flaky_p.add_argument("--color", action="store_true")
    gha_flaky_p.add_argument("--no-color", action="store_true")

    # Subcommand 5: diff-failures (failure fingerprinting delta)
    df_p = subparsers.add_parser(
        "diff-failures",
        help="Compare failure fingerprints between baseline and current logs (new, existing, fixed).",
    )
    df_p.add_argument("baseline", help="Path to the baseline log file.")
    df_p.add_argument("current", help="Path to the current log file.")
    df_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "gha"),
        default=None,
        help="Output format (default: text or config default).",
    )
    df_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser or alias (see 'ci-triage parsers') or 'auto' (default: auto).",
    )
    df_p.add_argument(
        "--context",
        type=int,
        default=None,
        help="Maximum folded context lines per failure (default: 8).",
    )
    df_p.add_argument("--config", default=None)
    df_p.add_argument(
        "--fail-on-new",
        action="store_true",
        help="Exit with code 1 if one or more NEW failures were introduced.",
    )
    df_p.add_argument("--color", action="store_true")
    df_p.add_argument("--no-color", action="store_true")

    # Subcommand 6: flaky (multi-run flaky test stability detector)
    flaky_p = subparsers.add_parser(
        "flaky",
        help="Detect flaky tests flipping between pass and fail across 2+ logs or JUnit XML files.",
    )
    flaky_p.add_argument(
        "files",
        nargs="+",
        help="Two or more chronological log or JUnit XML paths (oldest to newest).",
    )
    flaky_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "gha"),
        default=None,
        help="Output format (default: text or config default).",
    )
    flaky_p.add_argument(
        "--top",
        type=int,
        default=20,
        help="Maximum flaky tests to show; 0 for unlimited (default: 20).",
    )
    flaky_p.add_argument(
        "--min-flips",
        type=int,
        default=1,
        help="Minimum pass/fail transitions to classify as flaky (default: 1).",
    )
    flaky_p.add_argument("--include-always-failing", action="store_true")
    flaky_p.add_argument("--fail-on-flaky", action="store_true")
    flaky_p.add_argument("--config", default=None)
    flaky_p.add_argument("--color", action="store_true")
    flaky_p.add_argument("--no-color", action="store_true")

    # Subcommand 7: batch (multi-log matrix failure clustering)
    batch_p = subparsers.add_parser(
        "batch",
        help="Analyze multiple logs, directories, or globs and cluster identical failures across matrix runs.",
    )
    batch_p.add_argument(
        "targets",
        nargs="+",
        help="One or more log file paths, directories (*.log/*.txt), .gz/.zip archives, or glob patterns.",
    )
    batch_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html", "junit", "slack"),
        default=None,
        help="Output format (default: text or config default).",
    )
    batch_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser or alias (see 'ci-triage parsers') or 'auto' (default: auto).",
    )
    batch_p.add_argument(
        "--max-failures",
        type=int,
        default=None,
        help="Maximum unique failure clusters to display; 0 for unlimited (default: 20).",
    )
    batch_p.add_argument(
        "--context",
        type=int,
        default=None,
        help="Maximum folded context lines per cluster (default: 8).",
    )
    batch_p.add_argument("--config", default=None)
    batch_p.add_argument("--color", action="store_true")
    batch_p.add_argument("--no-color", action="store_true")

    # Subcommand 8: parsers (registry & config introspection)
    parsers_p = subparsers.add_parser(
        "parsers",
        help="List all registered framework parsers, priorities, aliases, and loaded custom rules.",
    )
    parsers_p.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    parsers_p.add_argument("--config", default=None)
    parsers_p.add_argument("--color", action="store_true")
    parsers_p.add_argument("--no-color", action="store_true")

    # Subcommand 9: init (repo-aware starter .ci-triage.toml scaffolder)
    init_p = subparsers.add_parser(
        "init",
        help="Inspect the repository and generate a starter .ci-triage.toml configuration file.",
    )
    init_p.add_argument(
        "--path",
        default=".ci-triage.toml",
        help="Target path for generated configuration (default: .ci-triage.toml).",
    )
    init_p.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing configuration file.",
    )

    # Subcommand 10: completion (zero-dependency shell completions)
    comp_p = subparsers.add_parser(
        "completion",
        help="Generate shell completion script for bash, zsh, or fish.",
    )
    comp_p.add_argument(
        "shell",
        choices=("bash", "zsh", "fish"),
        help="Target shell.",
    )

    # Subcommand 11: record (persist run to local SQLite history)
    rec_p = subparsers.add_parser(
        "record",
        help="Analyze a log and persist run summary & failure fingerprints to local SQLite history.",
    )
    rec_p.add_argument("file", nargs="?", default=None, help="Path to log file or '-' for stdin.")
    rec_p.add_argument("--db", default=str(DEFAULT_HISTORY_DB), help="SQLite history DB path.")
    rec_p.add_argument("--branch", default=None, help="Git branch name to tag this run with.")
    rec_p.add_argument("--commit", default=None, help="Git commit SHA to tag this run with.")
    rec_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser or alias (see 'ci-triage parsers') or 'auto' (default: auto).",
    )
    rec_p.add_argument(
        "--config",
        default=None,
        help="Path to .ci-triage.toml or pyproject.toml configuration file.",
    )

    # Subcommand 12: history (query local SQLite run & recurring failure history)
    hist_p = subparsers.add_parser(
        "history",
        help="Query local SQLite CI run history, pass rate, and top recurring failure fingerprints.",
    )
    hist_p.add_argument("--db", default=str(DEFAULT_HISTORY_DB), help="SQLite history DB path.")
    hist_p.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum recent runs to display (default: 20).",
    )
    hist_p.add_argument("--branch", default=None, help="Filter history by git branch.")
    hist_p.add_argument(
        "--format",
        choices=("text", "json", "markdown", "html"),
        default="text",
        help="Output format (default: text).",
    )
    hist_p.add_argument("--color", action="store_true")
    hist_p.add_argument("--no-color", action="store_true")

    return parser


def _resolve_format(
    cli_fmt: str | None,
    cfg: TriageConfig,
    allowed: tuple[str, ...],
) -> str:
    if cli_fmt is not None:
        return cli_fmt
    if cfg.format is not None and cfg.format in allowed:
        return cfg.format
    return "text"


def _run_analyze(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    max_failures = args.max_failures if args.max_failures is not None else (
        cfg.max_failures if cfg.max_failures is not None else 20
    )
    context = args.context if args.context is not None else (
        cfg.context if cfg.context is not None else 8
    )
    fmt = _resolve_format(
        args.format,
        cfg,
        ("text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord"),
    )

    if max_failures < 0:
        print("ci-triage: error: --max-failures must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR
    if context < 0:
        print("ci-triage: error: --context must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    try:
        raw_bytes, source = _read_input(args.file)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    try:
        report = analyze_text(
            raw_bytes,
            source=source,
            framework=args.framework,
            max_failures=max_failures,
            max_context=context,
            dedupe=not args.no_dedupe,
            ignore_patterns=cfg.ignore_patterns,
            custom_rules=cfg.custom_rules,
        )
    except ValueError as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    if args.redact:
        redact_report(report)

    use_color = _should_use_color(args.no_color, args.color)
    rendered = format_analysis_report(report, fmt=fmt, color=use_color)
    if args.hints and report.failures and fmt in ("text", "markdown"):
        hint_rows = summarize_hints(report.failures)
        if hint_rows:
            if fmt == "markdown":
                hint_lines = ["", "#### Remediation Hints", ""]
                for h in hint_rows:
                    hint_lines.append(
                        f"- **{h['title']}** (`{h['category']}`, ×{h['count']}): {h['suggestion']}"
                    )
                rendered = rendered + "\n" + "\n".join(hint_lines)
            else:
                hint_lines = ["", "Remediation Hints:"]
                for h in hint_rows:
                    hint_lines.append(
                        f"  • [{h['category']}] {h['title']} (x{h['count']}): {h['suggestion']}"
                    )
                rendered = rendered + "\n" + "\n".join(hint_lines)
    if args.codeowners is not None and report.failures and fmt in ("text", "markdown"):
        try:
            co = (
                CodeOwners.discover()
                if args.codeowners == "auto"
                else CodeOwners.from_file(Path(args.codeowners))
            )
        except (OSError, ValueError) as exc:
            print(f"ci-triage: error: {exc}", file=sys.stderr)
            return EXIT_CLI_ERROR
        if co is not None:
            rendered = rendered + "\n\n" + format_owners_summary(report.failures, co, fmt=fmt)
    print(rendered)

    return EXIT_FAILURES_FOUND if report.status == "failed" else EXIT_OK


def _run_diff(args: argparse.Namespace) -> int:
    if args.top < 0:
        print("ci-triage: error: --top must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    try:
        cfg = load_config(args.config)
        thresh_spec = args.threshold if args.threshold is not None else cfg.threshold
        threshold = parse_threshold(thresh_spec)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html", "gha", "slack"))

    try:
        base_bytes, base_src = _read_input(args.baseline)
        curr_bytes, curr_src = _read_input(args.current)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    report = diff_texts(
        base_bytes,
        curr_bytes,
        baseline_source=base_src,
        current_source=curr_src,
        threshold=threshold,
        top=args.top,
        kind=args.kind,
    )
    use_color = _should_use_color(args.no_color, args.color)
    print(format_diff_report(report, fmt=fmt, color=use_color))

    if args.fail_on_regression and report.regressions:
        return EXIT_FAILURES_FOUND
    return EXIT_OK


def _run_trend(args: argparse.Namespace) -> int:
    if len(args.files) < 2:
        print("ci-triage: error: trend requires at least 2 log files.", file=sys.stderr)
        return EXIT_CLI_ERROR
    if args.top < 0:
        print("ci-triage: error: --top must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    try:
        cfg = load_config(args.config)
        thresh_spec = args.threshold if args.threshold is not None else cfg.threshold
        threshold = parse_threshold(thresh_spec)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html"))

    inputs: list[tuple[str, bytes]] = []
    try:
        for fpath in args.files:
            raw_bytes, src = _read_input(fpath)
            inputs.append((src, raw_bytes))
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    report = trend_texts(
        inputs,
        threshold=threshold,
        top=args.top,
        kind=args.kind,
    )
    use_color = _should_use_color(args.no_color, args.color)
    print(format_trend_report(report, fmt=fmt, color=use_color))

    if args.fail_on_regression and report.entries:
        return EXIT_FAILURES_FOUND
    return EXIT_OK


def _run_gha(args: argparse.Namespace) -> int:
    if args.gha_action == "analyze":
        try:
            cfg = load_config(args.config)
        except (OSError, ValueError) as exc:
            print(f"ci-triage: error: {exc}", file=sys.stderr)
            return EXIT_CLI_ERROR

        max_failures = args.max_failures if args.max_failures is not None else (
            cfg.max_failures if cfg.max_failures is not None else 20
        )
        context = args.context if args.context is not None else (
            cfg.context if cfg.context is not None else 8
        )
        fmt = _resolve_format(
            args.format,
            cfg,
            ("text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord"),
        )

        if max_failures < 0 or context < 0:
            print("ci-triage: error: --max-failures and --context must be >= 0", file=sys.stderr)
            return EXIT_CLI_ERROR
        try:
            raw_bytes, source = fetch_gha_run_log(
                args.run_id,
                repo=args.repo,
                failed_only=not args.full_log,
            )
            report = analyze_text(
                raw_bytes,
                source=source,
                framework=args.framework,
                max_failures=max_failures,
                max_context=context,
                dedupe=not args.no_dedupe,
                ignore_patterns=cfg.ignore_patterns,
                custom_rules=cfg.custom_rules,
            )
        except (GhCliError, OSError, ValueError) as exc:
            print(f"ci-triage: error: {exc}", file=sys.stderr)
            return EXIT_CLI_ERROR

        use_color = _should_use_color(args.no_color, args.color)
        print(format_analysis_report(report, fmt=fmt, color=use_color))
        return EXIT_FAILURES_FOUND if report.status == "failed" else EXIT_OK

    if args.gha_action == "diff":
        if args.top < 0:
            print("ci-triage: error: --top must be >= 0", file=sys.stderr)
            return EXIT_CLI_ERROR
        try:
            cfg = load_config(args.config)
            thresh_spec = args.threshold if args.threshold is not None else cfg.threshold
            threshold = parse_threshold(thresh_spec)
            base_bytes, base_src = fetch_gha_run_log(
                args.baseline_run_id,
                repo=args.repo,
                failed_only=False,
            )
            curr_bytes, curr_src = fetch_gha_run_log(
                args.current_run_id,
                repo=args.repo,
                failed_only=False,
            )
        except (GhCliError, OSError, ValueError) as exc:
            print(f"ci-triage: error: {exc}", file=sys.stderr)
            return EXIT_CLI_ERROR

        fmt = _resolve_format(
            args.format, cfg, ("text", "json", "markdown", "html", "gha", "slack")
        )
        report = diff_texts(
            base_bytes,
            curr_bytes,
            baseline_source=base_src,
            current_source=curr_src,
            threshold=threshold,
            top=args.top,
            kind=args.kind,
        )
        use_color = _should_use_color(args.no_color, args.color)
        print(format_diff_report(report, fmt=fmt, color=use_color))
        if args.fail_on_regression and report.regressions:
            return EXIT_FAILURES_FOUND
        return EXIT_OK

    if args.gha_action == "flaky":
        if args.top < 0 or args.min_flips < 0 or args.limit < 2:
            print(
                "ci-triage: error: --limit must be >= 2 and --top/--min-flips must be >= 0",
                file=sys.stderr,
            )
            return EXIT_CLI_ERROR
        try:
            cfg = load_config(args.config)
            run_ids = list_gha_run_ids(
                workflow=args.workflow,
                branch=args.branch,
                repo=args.repo,
                limit=args.limit,
            )
            if len(run_ids) < 2:
                raise GhCliError(
                    f"Need at least 2 completed runs for flaky analysis, found {len(run_ids)}."
                )
            inputs = [
                (src, raw)
                for raw, src in (
                    fetch_gha_run_log(rid, repo=args.repo, failed_only=False)
                    for rid in run_ids
                )
            ]
        except (GhCliError, OSError, ValueError) as exc:
            print(f"ci-triage: error: {exc}", file=sys.stderr)
            return EXIT_CLI_ERROR

        fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html", "gha"))
        report = detect_flaky_texts(
            inputs,
            top=args.top,
            min_flips=args.min_flips,
            include_always_failing=args.include_always_failing,
        )
        use_color = _should_use_color(args.no_color, args.color)
        print(format_flaky_report(report, fmt=fmt, color=use_color))
        if args.fail_on_flaky and report.flaky_count > 0:
            return EXIT_FAILURES_FOUND
        return EXIT_OK

    print(
        "ci-triage: error: expected 'gha analyze', 'gha diff', or 'gha flaky'.",
        file=sys.stderr,
    )
    return EXIT_CLI_ERROR


def _run_diff_failures(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    context = args.context if args.context is not None else (
        cfg.context if cfg.context is not None else 8
    )
    if context < 0:
        print("ci-triage: error: --context must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html", "gha"))
    try:
        base_bytes, base_src = _read_input(args.baseline)
        curr_bytes, curr_src = _read_input(args.current)
        report = diff_failure_logs(
            base_bytes,
            curr_bytes,
            baseline_source=base_src,
            current_source=curr_src,
            framework=args.framework,
            max_context=context,
            ignore_patterns=cfg.ignore_patterns,
            custom_rules=cfg.custom_rules,
        )
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    use_color = _should_use_color(args.no_color, args.color)
    print(format_failure_diff_report(report, fmt=fmt, color=use_color))
    if args.fail_on_new and report.new_failures:
        return EXIT_FAILURES_FOUND
    return EXIT_OK


def _run_flaky(args: argparse.Namespace) -> int:
    if len(args.files) < 2:
        print("ci-triage: error: flaky requires at least 2 log files.", file=sys.stderr)
        return EXIT_CLI_ERROR
    if args.top < 0 or args.min_flips < 0:
        print("ci-triage: error: --top and --min-flips must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    try:
        cfg = load_config(args.config)
        inputs: list[tuple[str, bytes]] = []
        for fpath in args.files:
            raw_bytes, src = _read_input(fpath)
            inputs.append((src, raw_bytes))
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html", "gha"))
    report = detect_flaky_texts(
        inputs,
        top=args.top,
        min_flips=args.min_flips,
        include_always_failing=args.include_always_failing,
    )
    use_color = _should_use_color(args.no_color, args.color)
    print(format_flaky_report(report, fmt=fmt, color=use_color))
    if args.fail_on_flaky and report.flaky_count > 0:
        return EXIT_FAILURES_FOUND
    return EXIT_OK


def _run_batch(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    max_failures = args.max_failures if args.max_failures is not None else (
        cfg.max_failures if cfg.max_failures is not None else 20
    )
    context = args.context if args.context is not None else (
        cfg.context if cfg.context is not None else 8
    )
    if max_failures < 0 or context < 0:
        print("ci-triage: error: --max-failures and --context must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR

    fmt = _resolve_format(args.format, cfg, ("text", "json", "markdown", "html", "junit", "slack"))
    try:
        report = analyze_batch(
            args.targets,
            framework=args.framework,
            max_failures=max_failures,
            max_context=context,
            ignore_patterns=cfg.ignore_patterns,
            custom_rules=cfg.custom_rules,
        )
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    use_color = _should_use_color(args.no_color, args.color)
    print(format_batch_report(report, fmt=fmt, color=use_color))
    return EXIT_FAILURES_FOUND if report.status == "failed" else EXIT_OK


def _run_parsers(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    data = list_parsers_data(cfg)
    if args.format == "json":
        print(format_parsers_json(data))
    else:
        use_color = _should_use_color(args.no_color, args.color)
        print(format_parsers_text(data, color=use_color))
    return EXIT_OK


def _run_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    try:
        written, ecosystems = write_starter_config(
            target,
            root=target.parent if target.parent != Path("") else Path.cwd(),
            force=args.force,
        )
    except (OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    eco_str = ", ".join(ecosystems) if ecosystems else "generic"
    print(f"Created {written} (detected ecosystems: {eco_str})")
    return EXIT_OK


def _run_completion(args: argparse.Namespace) -> int:
    try:
        script = generate_completion(args.shell)
    except ValueError as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    print(script)
    return EXIT_OK


def _run_record(args: argparse.Namespace) -> int:
    try:
        cfg = load_config(args.config)
        raw_bytes, source = _read_input(args.file)
        report = analyze_text(
            raw_bytes,
            source=source,
            framework=args.framework,
            ignore_patterns=cfg.ignore_patterns,
            custom_rules=cfg.custom_rules,
        )
        run_id = record_run(
            report,
            db_path=Path(args.db),
            branch=args.branch,
            commit_sha=args.commit,
        )
    except (sqlite3.DatabaseError, OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    print(
        f"Recorded run #{run_id} ({report.status}, {report.summary.unique_failures} unique failures) -> {args.db}"
    )
    return EXIT_FAILURES_FOUND if report.status == "failed" else EXIT_OK


def _run_history(args: argparse.Namespace) -> int:
    if args.limit < 0:
        print("ci-triage: error: --limit must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR
    try:
        data = query_history(
            db_path=Path(args.db),
            limit=args.limit,
            branch=args.branch,
        )
    except (sqlite3.DatabaseError, OSError, ValueError) as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR
    use_color = _should_use_color(args.no_color, args.color)
    print(format_history_report(data, fmt=args.format, color=use_color))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning POSIX exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_CLI_ERROR
        return code

    if args.subcommand is None:
        parser.print_help(sys.stderr)
        return EXIT_CLI_ERROR

    if args.subcommand == "analyze":
        return _run_analyze(args)
    if args.subcommand == "diff":
        return _run_diff(args)
    if args.subcommand == "trend":
        return _run_trend(args)
    if args.subcommand == "gha":
        return _run_gha(args)
    if args.subcommand == "diff-failures":
        return _run_diff_failures(args)
    if args.subcommand == "flaky":
        return _run_flaky(args)
    if args.subcommand == "batch":
        return _run_batch(args)
    if args.subcommand == "parsers":
        return _run_parsers(args)
    if args.subcommand == "init":
        return _run_init(args)
    if args.subcommand == "completion":
        return _run_completion(args)
    if args.subcommand == "record":
        return _run_record(args)
    if args.subcommand == "history":
        return _run_history(args)

    parser.print_help(sys.stderr)
    return EXIT_CLI_ERROR


if __name__ == "__main__":
    sys.exit(main())
