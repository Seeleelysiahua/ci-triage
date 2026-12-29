"""Command-line interface for `ci-triage`."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from ci_triage import __version__
from ci_triage.analyzer import analyze_text
from ci_triage.formatters import format_analysis_report

EXIT_OK = 0
EXIT_FAILURES_FOUND = 1
EXIT_CLI_ERROR = 2


def _should_use_color(no_color_flag: bool) -> bool:
    if no_color_flag:
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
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
    return path.read_bytes(), str(path)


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
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format (default: text).",
    )
    analyze_p.add_argument(
        "--framework",
        default="auto",
        help="Force a specific parser (e.g. pytest, tsc) or 'auto' (default: auto).",
    )
    analyze_p.add_argument(
        "--max-failures",
        type=int,
        default=20,
        help="Maximum unique failures to display; 0 for unlimited (default: 20).",
    )
    analyze_p.add_argument(
        "--context",
        type=int,
        default=8,
        help="Maximum folded context lines per failure (default: 8).",
    )
    analyze_p.add_argument(
        "--no-dedupe",
        action="store_true",
        help="Disable root-cause grouping across multiple targets.",
    )
    analyze_p.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output in text mode.",
    )

    return parser


def _run_analyze(args: argparse.Namespace) -> int:
    if args.max_failures < 0:
        print("ci-triage: error: --max-failures must be >= 0", file=sys.stderr)
        return EXIT_CLI_ERROR
    if args.context < 0:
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
            max_failures=args.max_failures,
            max_context=args.context,
            dedupe=not args.no_dedupe,
        )
    except ValueError as exc:
        print(f"ci-triage: error: {exc}", file=sys.stderr)
        return EXIT_CLI_ERROR

    use_color = _should_use_color(args.no_color)
    rendered = format_analysis_report(report, fmt=args.format, color=use_color)
    print(rendered)

    return EXIT_FAILURES_FOUND if report.status == "failed" else EXIT_OK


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

    parser.print_help(sys.stderr)
    return EXIT_CLI_ERROR


if __name__ == "__main__":
    sys.exit(main())
