# `ci-triage` Architecture

`ci-triage` turns noisy CI logs into a short, deterministic list of root-cause failures. The same input always yields the same output (and the same fingerprints), with no network access, no LLM, and no third-party runtime dependency.

> [!NOTE]
> This document describes the **v0.9.0** pre-1.0 release candidate line. See [`CHANGELOG.md`](../CHANGELOG.md) for shipped releases and [`V1_CHECKLIST.md`](V1_CHECKLIST.md) for the `v1.0.0` maintainer sign-off gate.

## 1. End-to-End Pipeline

```mermaid
flowchart LR
    A["Raw / .gz / .zip / gh CLI"] --> B["Single-Pass Cleaner + Multi-CI Platforms"]
    B --> C["Priority Parser Registry"]
    C --> D["Stack Folding + SHA-256 Fingerprinting + Hints + Redaction + CODEOWNERS"]
    D --> E["Formatters: text / json / markdown / sarif / html / junit / gha / slack / discord"]
    D --> F[("SQLite History")]
```

| Stage | Module(s) | What it does |
| :--- | :--- | :--- |
| **Ingest** | `io_utils.py`, `gha.py` | Reads files or stdin. `.gz`, `.bz2`, `.xz` are detected by magic bytes; `batch` also expands `.zip` CI artifact bundles. `gha *` subcommands fetch logs through the `gh` CLI (with argument validation). |
| **Clean** | `cleaner.py`, `platform_ci.py`, `platform_ci_ext.py`, `timing.py` | One pass strips ANSI, carriage-return progress bars and timestamps, and recovers log groups and step durations from GitHub Actions, GitLab CI, Buildkite, Azure Pipelines, Jenkins Pipeline and TeamCity markers. |
| **Detect & parse** | `registry.py`, `parsers/` | Every non-fallback parser scores the cleaned log (`detect() -> 0.0..1.0`). Parsers at or above `min_confidence` (default `0.25`) run in descending confidence, then priority, then name, and every parser that yields failures contributes. `generic` runs only when no specialised parser found failures and either nothing matched or the log carries an explicit global failure (for example `##[error]` or a non-zero exit code). See [`PARSERS.md`](PARSERS.md). |
| **Enrich** | `folding.py`, `failure_diff.py`, `hints.py`, `redact.py`, `codeowners.py` | Folds stack traces, computes SHA-256 failure fingerprints, attaches remediation hints, redacts secrets and routes failures to `CODEOWNERS` teams. |
| **Render** | `formatters/`, `pr_comment.py` | Emits the selected `--format`: `text`, `json`, `markdown`, `sarif`, `html`, `junit`, `gha`, plus `slack` (Block Kit) and `discord` (Embed) JSON webhook payloads (`formatters/chat_fmt.py`, zero network calls). |
| **Persist** | `history.py` | Local SQLite run history and recurring-failure analytics (`ci-triage record` and `ci-triage history`), stored by default in `.ci-triage/history.db` and keyed by the deterministic failure fingerprint. |

Beyond `analyze`, the CLI (`cli.py`) exposes `diff`, `trend`, `gha` (`analyze`/`diff`/`flaky`), `diff-failures`, `flaky`, `batch`, `record`, `history`, `parsers`, `init` and `completion`. All of them reuse the same ingest, clean, parse and render stages.

## 2. Core Concepts

- **`CleanedLog`** (`models.py`) is the parser input: ordered `LogLine`s plus `LogGroup`s with step timing.
- **`FailureItem`** is the parser output: `framework`, `target`, `message`, `location` (`file:line:col`), `error_type` and folded context.
- **Priority** is the tie-break for evaluation order and `ci-triage parsers` listings; **confidence** (`detect()`) decides which parsers run first. A higher-priority parser does not beat a more confident one.
- **Config** (`config.py`) is discovered from `./.ci-triage.toml`, then `[tool.ci-triage]` in `./pyproject.toml`, then built-in defaults. CLI flags always override config.
- **Custom rules** from `[[custom_rules]]` are wrapped in `CustomRulesParser` (`priority = 92`). `analyzer.py` registers it per run, only when rules exist.

## 3. Fingerprints & Diffing

`failure_diff.py` hashes the normalised tuple `(framework, file:line or target, error code/type, message)` with SHA-256 and keeps the first 16 hex characters. Volatile memory addresses (`0x...`), Windows backslashes and whitespace are normalised, so the same root cause fingerprints identically across runs. `diff-failures` uses it to classify failures as **New**, **Pre-existing** or **Fixed**, and `--fail-on-new` gates a pull request on the New set. `flaky` applies the same identity to chronological runs to compute flip rates.

## 4. Design Invariants

| Invariant | How it is enforced |
| :--- | :--- |
| **Python 3.11+, stdlib-only runtime** | An AST audit in `tests/test_v040_fuzz_and_perf.py` fails on any non-stdlib import in `src/ci_triage/**/*.py`. Config uses stdlib `tomllib`; JUnit uses `xml.etree.ElementTree`. |
| **Zero LLM and zero network calls** | All classification is regex and rule based (`hints.py` covers 12 categories). The only subprocess is the optional, argument-validated `gh` CLI used by `gha *`. |
| **O(N) linear regexes (ReDoS-safe)** | No nested or overlapping quantifiers, and integer captures are bounded (for example `\d{1,9}`). Fuzz suites (`tests/test_v0*_fuzz_*.py`) assert adversarial inputs finish in under 100 ms and that 50,000-line logs scale linearly. |
| **Decompression-bomb protection** | `io_utils.py` streams `.gz`/`.bz2`/`.xz` and `.zip` members with hard byte limits (50 MiB per log, 100 MiB per archive by default), and skips archive members with `..`, absolute paths, `__MACOSX/`, symlinks or null bytes in their names. |
| **XSS-safe HTML5** | `--format html` is self-contained, with all dynamic text escaped and no remote assets. The `trend` and `batch` reports draw their charts as inline pure SVG. |
| **GHA workflow-command injection immunity** | `--format gha` escapes `%`, `\r` and `\n` in messages (plus `:` and `,` in properties) so log content cannot forge `::error`, `::set-output` or other commands. This is tested across all four `gha` renderers. |
| **XML sanitisation** | `--format junit` strips characters illegal in XML 1.0 before writing. |
| **Schema contracts** | JSON output validates against Draft 2020-12 schemas in `schemas/*.v1.json`: `analyze`, `diff`, `diff-failures`, `flaky`, `trend`, `batch`. |

## 5. Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Analysis completed and no failures were found (or no regression over threshold). |
| `1` | One or more failures were detected (or `--fail-on-regression` was exceeded). |
| `2` | Usage error, invalid threshold, or a missing or unreadable input. |

## 6. Extension Points

| To add... | Touch |
| :--- | :--- |
| A new framework parser | `parsers/<name>_parser.py` and a `register()` call in `create_default_registry()`. See [`PARSERS.md`](PARSERS.md). |
| A proprietary-tool rule without code | `[[custom_rules]]` in `.ci-triage.toml`. |
| A new output format | `formatters/` plus the `--format` choices in `cli.py`. |
| A new CI platform | Marker and timestamp handling in `platform_ci*.py`, called from `cleaner.py`. |
