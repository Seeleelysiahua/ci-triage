"""Zero-dependency shell completion script generator for ``ci-triage``."""

from __future__ import annotations

from ci_triage.parsers import create_default_registry

SUPPORTED_SHELLS: tuple[str, ...] = ("bash", "zsh", "fish")
ALL_FORMATS: tuple[str, ...] = ("text", "json", "markdown", "sarif", "html", "junit", "gha", "slack", "discord")
KIND_CHOICES: tuple[str, ...] = ("auto", "step", "test", "all")

_STD_FMTS = ("text", "json", "markdown", "html", "gha")
_DIFF_FMTS = ("text", "json", "markdown", "html", "gha", "slack")
_COMMON = ("--config", "--color", "--no-color", "--help")

TOP_COMMANDS: tuple[tuple[str, str], ...] = (
    ("analyze", "Extract failure root causes and folded context from a log"),
    ("diff", "Compare step and test-case durations between two logs"),
    ("trend", "Track multi-run duration trends across 2+ logs"),
    ("diff-failures", "Compare failure fingerprints between baseline and current logs"),
    ("flaky", "Detect flaky tests flipping between pass and fail across runs"),
    ("batch", "Analyze multiple logs and cluster identical failures"),
    ("record", "Analyze a log and persist run summary into local SQLite history"),
    ("history", "Query local SQLite run history and recurring failure fingerprints"),
    ("gha", "Fetch and triage live GitHub Actions runs via gh CLI"),
    ("parsers", "List available built-in framework parsers and aliases"),
    ("init", "Generate a starter .ci-triage.toml configuration file"),
    ("completion", "Print shell completion script for bash, zsh, or fish"),
)

GHA_SUBCOMMANDS: tuple[tuple[str, str], ...] = (
    ("analyze", "Fetch failed logs for a GitHub Actions run and analyze failures"),
    ("diff", "Fetch two GitHub Actions runs and compare step/test durations"),
    ("flaky", "Fetch recent GitHub Actions runs and detect flaky tests"),
)

SUBCOMMAND_FORMATS: dict[str, tuple[str, ...]] = {
    "analyze": ALL_FORMATS,
    "diff": _DIFF_FMTS,
    "trend": ("text", "json", "markdown", "html"),
    "diff-failures": _STD_FMTS,
    "flaky": _STD_FMTS,
    "batch": ("text", "json", "markdown", "html", "junit", "slack"),
    "record": ("text", "json"),
    "history": ("text", "json", "markdown", "html"),
    "gha-analyze": ALL_FORMATS,
    "gha-diff": _DIFF_FMTS,
    "gha-flaky": _STD_FMTS,
    "parsers": ("text", "json"),
}

SUBCOMMAND_FLAGS: dict[str, tuple[str, ...]] = {
    "analyze": ("--format", "--framework", "--max-failures", "--context", "--no-dedupe", "--hints", "--redact", "--codeowners", *_COMMON),
    "diff": ("--format", "--top", "--threshold", "--kind", "--fail-on-regression", *_COMMON),
    "trend": ("--format", "--top", "--threshold", "--kind", "--fail-on-regression", *_COMMON),
    "diff-failures": ("--format", "--framework", "--context", "--fail-on-new", *_COMMON),
    "flaky": ("--format", "--top", "--min-flips", "--include-always-failing", "--fail-on-flaky", *_COMMON),
    "batch": ("--format", "--framework", "--max-failures", "--context", *_COMMON),
    "record": ("--db", "--label", "--branch", "--commit", "--framework", "--context", "--format", "--config", "--help"),
    "history": ("--db", "--branch", "--limit", "--top", "--format", "--color", "--no-color", "--help"),
    "gha-analyze": ("-R", "--repo", "--full-log", "--format", "--framework", "--max-failures", "--context", "--no-dedupe", *_COMMON),
    "gha-diff": ("-R", "--repo", "--format", "--top", "--threshold", "--kind", "--fail-on-regression", *_COMMON),
    "gha-flaky": ("--workflow", "--branch", "--limit", "-R", "--repo", "--format", "--top", "--min-flips", "--include-always-failing", "--fail-on-flaky", *_COMMON),
    "parsers": ("--format", "--help"),
    "init": ("--force", "--config", "--help"),
    "completion": ("--help",),
}

FLAG_DESCRIPTIONS: dict[str, str] = {
    "--format": "Output format", "--framework": "Force a framework parser or auto",
    "--max-failures": "Maximum unique failures to display", "--context": "Folded context lines per failure",
    "--config": "Path to .ci-triage.toml or pyproject.toml", "--no-dedupe": "Disable root-cause grouping",
    "--hints": "Attach deterministic remediation hints", "--redact": "Redact secrets and tokens from output",
    "--codeowners": "Route failures using CODEOWNERS file", "--db": "Path to SQLite history database",
    "--label": "Optional label for recorded run", "--commit": "Git commit SHA for recorded run",
    "--top": "Maximum items to display", "--threshold": "Regression filter e.g. 20%, 2s",
    "--kind": "Filter timing granularity", "--fail-on-regression": "Exit 1 on matching regressions",
    "--fail-on-new": "Exit 1 when new failures appear", "--fail-on-flaky": "Exit 1 when flaky tests appear",
    "--min-flips": "Minimum flips to classify as flaky", "--include-always-failing": "Include always-failing tests",
    "--repo": "Target repository OWNER/REPO", "--full-log": "Fetch full log instead of failed jobs only",
    "--workflow": "Workflow filename or name", "--branch": "Filter runs by git branch",
    "--limit": "Recent completed runs to analyze", "--force": "Overwrite existing config file",
    "--color": "Force ANSI color output", "--no-color": "Disable ANSI color output", "--help": "Show help message",
}

_VALUE_FLAGS: frozenset[str] = frozenset({
    "--format", "--framework", "--max-failures", "--context", "--config", "--top",
    "--threshold", "--kind", "--min-flips", "-R", "--repo", "--workflow", "--branch", "--limit",
    "--db", "--label", "--commit",
})


def get_framework_choices() -> list[str]:
    """Return ``'auto'`` followed by all registered parser names and aliases."""
    seen: set[str] = {"auto"}
    choices: list[str] = ["auto"]
    for parser in create_default_registry().all_parsers():
        for token in (parser.name, *parser.aliases):
            if token and token not in seen:
                seen.add(token)
                choices.append(token)
    return choices


def _generate_bash(frameworks: list[str]) -> str:
    cmds = " ".join(name for name, _ in TOP_COMMANDS)
    gha_cmds = " ".join(name for name, _ in GHA_SUBCOMMANDS)
    fw_str, all_fmt, kinds, shells = (
        " ".join(frameworks), " ".join(ALL_FORMATS), " ".join(KIND_CHOICES), " ".join(SUPPORTED_SHELLS)
    )
    fmt_cases = "\n".join(
        f'                {k}) COMPREPLY=( $(compgen -W "{" ".join(v)}" -- "$cur") ); return 0 ;;'
        for k, v in SUBCOMMAND_FORMATS.items()
    )
    flag_cases = "\n".join(
        f'        {k}) COMPREPLY=( $(compgen -W "{" ".join(v)}" -- "$cur") ); return 0 ;;'
        for k, v in SUBCOMMAND_FLAGS.items() if k != "completion"
    )
    return f"""# Bash completion for ci-triage (generated by `ci-triage completion bash`)
_ci_triage_completions() {{
    local cur prev cmd key
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    prev="${{COMP_WORDS[COMP_CWORD-1]}}"

    if [[ $COMP_CWORD -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "{cmds} --version --help" -- "$cur") ); return 0
    fi
    cmd="${{COMP_WORDS[1]}}"
    if [[ "$cmd" == "gha" ]]; then
        if [[ $COMP_CWORD -eq 2 ]]; then
            COMPREPLY=( $(compgen -W "{gha_cmds} --help" -- "$cur") ); return 0
        fi
        key="gha-${{COMP_WORDS[2]}}"
    else
        key="$cmd"
    fi

    case "$prev" in
        --format)
            case "$key" in
{fmt_cases}
                *) COMPREPLY=( $(compgen -W "{all_fmt}" -- "$cur") ); return 0 ;;
            esac ;;
        --framework) COMPREPLY=( $(compgen -W "{fw_str}" -- "$cur") ); return 0 ;;
        --kind) COMPREPLY=( $(compgen -W "{kinds}" -- "$cur") ); return 0 ;;
        --config) COMPREPLY=( $(compgen -f -- "$cur") ); return 0 ;;
    esac

    if [[ "$cmd" == "completion" ]]; then
        COMPREPLY=( $(compgen -W "{shells} --help" -- "$cur") ); return 0
    fi
    if [[ "$cur" == -* ]]; then
        case "$key" in
{flag_cases}
        esac
    fi
    COMPREPLY=( $(compgen -f -- "$cur") )
    return 0
}}

complete -F _ci_triage_completions -o default ci-triage
"""


def _zsh_opt(flag: str, key: str, fw_str: str) -> str:
    desc = FLAG_DESCRIPTIONS.get(flag, flag.lstrip("-"))
    if flag == "-R":
        return "'-R[Target repository OWNER/REPO]:repo:'"
    if flag == "--format":
        return f"'--format[{desc}]:format:({' '.join(SUBCOMMAND_FORMATS.get(key, ALL_FORMATS))})'"
    if flag == "--framework":
        return f"'--framework[{desc}]:framework:({fw_str})'"
    if flag == "--kind":
        return f"'--kind[{desc}]:kind:({' '.join(KIND_CHOICES)})'"
    if flag == "--config":
        return f"'--config[{desc}]:file:_files'"
    return f"'{flag}[{desc}]:value:'" if flag in _VALUE_FLAGS else f"'{flag}[{desc}]'"


def _generate_zsh(frameworks: list[str]) -> str:
    fw_str = " ".join(frameworks)
    top_desc = "\n".join(f"        '{n}:{d}'" for n, d in TOP_COMMANDS)
    gha_desc = "\n".join(f"        '{n}:{d}'" for n, d in GHA_SUBCOMMANDS)

    def _args(key: str, indent: str) -> str:
        specs = [_zsh_opt(f, key, fw_str) for f in SUBCOMMAND_FLAGS[key]]
        if key not in ("parsers", "init", "completion", "history") and not key.startswith("gha-"):
            specs.append("'*:file:_files'")
        return f"{indent}_arguments \\\n{indent}    " + f" \\\n{indent}    ".join(specs)

    sub_cases = "\n".join(
        f"            {c})\n{_args(c, '                ')} ;;"
        for c in ("analyze", "diff", "trend", "diff-failures", "flaky", "batch", "record", "history", "parsers", "init")
    )
    gha_cases = "\n".join(
        f"                        {s})\n{_args(f'gha-{s}', '                            ')} ;;"
        for s, _ in GHA_SUBCOMMANDS
    )
    return f"""#compdef ci-triage
# Zsh completion for ci-triage (generated by `ci-triage completion zsh`)
_ci_triage() {{
    local context state state_descr line
    typeset -A opt_args
    local -a commands gha_commands
    commands=(
{top_desc}
    )
    gha_commands=(
{gha_desc}
    )
    _arguments -C '--version[Show version]' '--help[Show help]' '1: :->command' '*::arg:->args'
    case "$state" in
        command) _describe -t commands 'ci-triage command' commands ;;
        args)
            case "$words[1]" in
{sub_cases}
            completion) _arguments '--help[Show help]' '1:shell:({" ".join(SUPPORTED_SHELLS)})' ;;
            gha)
                _arguments -C '1: :->gha_cmd' '*::gha_arg:->gha_args'
                case "$state" in
                    gha_cmd) _describe -t commands 'gha subcommand' gha_commands ;;
                    gha_args)
                        case "$words[1]" in
{gha_cases}
                        esac ;;
                esac ;;
            esac ;;
    esac
}}
if [[ "$funcstack[1]" == "_ci_triage" ]]; then _ci_triage "$@"; else compdef _ci_triage ci-triage; fi
"""


def _generate_fish(frameworks: list[str]) -> str:
    fw_str = " ".join(frameworks)
    lines = [
        "# Fish completion for ci-triage (generated by `ci-triage completion fish`)",
        "complete -c ci-triage -f",
        "complete -c ci-triage -n '__fish_use_subcommand' -l version -d 'Show version'",
        "complete -c ci-triage -n '__fish_use_subcommand' -l help -d 'Show help'",
        *(f"complete -c ci-triage -n '__fish_use_subcommand' -a '{n}' -d '{d}'" for n, d in TOP_COMMANDS),
    ]
    gha_g = "'__fish_seen_subcommand_from gha; and not __fish_seen_subcommand_from analyze diff flaky'"
    lines.extend(f"complete -c ci-triage -n {gha_g} -a '{n}' -d '{d}'" for n, d in GHA_SUBCOMMANDS)
    cmp_g = "'__fish_seen_subcommand_from completion; and not __fish_seen_subcommand_from bash zsh fish'"
    lines.extend(f"complete -c ci-triage -n {cmp_g} -a '{s}' -d 'Generate {s} completions'" for s in SUPPORTED_SHELLS)

    for key, flags in SUBCOMMAND_FLAGS.items():
        if key.startswith("gha-"):
            cond = f"'__fish_seen_subcommand_from gha; and __fish_seen_subcommand_from {key.split('-', 1)[1]}'"
        elif key in ("analyze", "diff", "flaky"):
            cond = f"'__fish_seen_subcommand_from {key}; and not __fish_seen_subcommand_from gha'"
        else:
            cond = f"'__fish_seen_subcommand_from {key}'"
        for flag in flags:
            if flag == "-R":
                continue
            lname, desc = flag.lstrip("-"), FLAG_DESCRIPTIONS.get(flag, flag.lstrip("-"))
            short = " -s R" if flag == "--repo" else ""
            if flag == "--format":
                extra = f"-x -a '{' '.join(SUBCOMMAND_FORMATS.get(key, ALL_FORMATS))}'"
            elif flag == "--framework":
                extra = f"-x -a '{fw_str}'"
            elif flag == "--kind":
                extra = f"-x -a '{' '.join(KIND_CHOICES)}'"
            elif flag == "--config":
                extra = "-r -F"
            elif flag in _VALUE_FLAGS:
                extra = "-r"
            else:
                extra = ""
            opt_part = f" {extra}" if extra else ""
            lines.append(f"complete -c ci-triage -n {cond}{short} -l {lname}{opt_part} -d '{desc}'")
        if key in ("analyze", "diff", "trend", "diff-failures", "flaky", "batch", "record"):
            lines.append(f"complete -c ci-triage -n {cond} -F")
    return "\n".join(lines) + "\n"


def generate_completion(shell: str) -> str:
    """Generate a shell completion script for ``bash``, ``zsh``, or ``fish``."""
    normalized = shell.strip().lower()
    if normalized not in SUPPORTED_SHELLS:
        raise ValueError(f"Unsupported shell: {shell!r}. Expected one of: {', '.join(SUPPORTED_SHELLS)}.")
    frameworks = get_framework_choices()
    if normalized == "bash":
        return _generate_bash(frameworks)
    if normalized == "zsh":
        return _generate_zsh(frameworks)
    return _generate_fish(frameworks)


__all__ = [
    "ALL_FORMATS", "GHA_SUBCOMMANDS", "SUPPORTED_SHELLS",
    "TOP_COMMANDS", "generate_completion", "get_framework_choices",
]
