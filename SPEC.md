# `ci-triage` Technical Specification (`SPEC.md`)

> Purely deterministic, zero-LLM, zero-runtime-dependency CLI tool for CI/build log failure root-cause extraction and duration regression comparison.

---

## 1. Overview & Constraints

- **Runtime**: Python 3.11+ (Python standard library only; zero third-party runtime dependencies).
- **Determinism**: 100% deterministic parsing and diffing; no network calls, no LLM calls, no random behavior.
- **Performance Target**: End-to-end cleaning + analysis of a 10,000-line noisy log in **< 500 ms** (design target: < 150 ms).
- **Encoding Safety**: Tolerates malformed UTF-8 bytes (`errors="replace"`), mixed line endings (`\r\n`, `\r`, `\n`), NUL bytes, and truncated logs without crashing.
- **Entry Point**: `ci-triage` (console script installed via `pyproject.toml`) and `python -m ci_triage`.

---

## 2. CLI Interface

```text
ci-triage [--version] <command> [options]
```

### 2.1 Subcommand: `ci-triage analyze`

Extracts failure root causes, locations, and folded minimal context from a CI or local build log.

```text
ci-triage analyze [FILE] [OPTIONS]
```

**Arguments**:
- `FILE` *(optional)*: Path to a log file. If omitted or `-`, reads from standard input (`stdin`).

**Options**:
- `--format {text,json,markdown,sarif,html,junit,gha,slack,discord}` (default: `text`, or `format` from `.ci-triage.toml`): Output format.
  - `text`: Concise, single-screen human-readable terminal report with optional ANSI colors.
  - `json`: Deterministic JSON document with stable schema (`schema_version: "1.0"`).
  - `markdown`: GitHub PR comment-ready Markdown with collapsible `<details>` sections.
  - `sarif`: SARIF 2.1.0 JSON (`https://json.schemastore.org/sarif-2.1.0.json`) for GitHub Code Scanning (`github/codeql-action/upload-sarif`) and IDE diagnostics.
  - `html`: Zero-dependency, self-contained HTML5 report with responsive dark/light theme, client-side search/filter, collapsible folded contexts, and strict HTML escaping.
  - `junit`: XML 1.0–sanitized JUnit XML report for Jenkins, GitLab CI, Azure DevOps, and Buildkite.
  - `gha`: GitHub Actions native workflow command annotations (`::error`, `::warning`, `::notice`).
  - `slack` / `discord` (`v0.9.0`): Zero-network Slack Block Kit and Discord Embed webhook JSON payloads.
- `--framework NAME` (default: `auto`): Force one of the 21 built-in parsers (`pytest`, `tsc`, `junit`, `jest`, `go`, `cargo`, `linter`, `py-static`, `docker`, `lint-ext`, `dotnet`, `jvm`, `terraform`, `swift`, `e2e-web`, `cpp`, `php-ruby`, `bazel`, `elixir-dart`, `infra`, `generic`), `custom` (for `[[custom_rules]]`), or an alias (e.g. `vitest`, `gotest`, `golang`, `ruff`, `eslint`, `mypy`, `pyright`, `basedpyright`, `flake8`, `buildkit`, `shellcheck`, `biome`, `hadolint`, `msbuild`, `csharp`, `xunit`, `nunit`, `gradle`, `maven`, `mvn`, `tf`, `tofu`, `opentofu`, `xcodebuild`, `xctest`, `playwright`, `cypress`, `gcc`, `clang`, `msvc`, `cmake`, `ctest`, `ninja`, `phpunit`, `rspec`, `bazelisk`, `exunit`, `mix`, `dart`, `flutter`, `ansible`, `helm`, `kubectl`, `k8s`, `junit-xml`, `xunit-xml`), or `auto` to auto-detect.
- `--max-failures N` (default: `20`): Maximum number of unique failure root causes to display (`0` for unlimited).
- `--context N` (default: `8`): Maximum number of folded context lines to retain per failure.
- `--config PATH` (default: auto-discover `.ci-triage.toml` or `[tool.ci-triage]` in `pyproject.toml`): Explicit path to TOML configuration file.
- `--no-dedupe`: Disable grouping of identical root causes across multiple test targets.
- `--hints`: Append deterministic 12-category remediation hints in `text`/`markdown` output.
- `--redact`: Redact secrets, tokens, and credentials from extracted failure output before formatting.
- `--codeowners [PATH]`: Route failures to `CODEOWNERS` teams (optional file path; omit `PATH` for auto-discovery of `.github/CODEOWNERS`, `CODEOWNERS`, or `docs/CODEOWNERS`).
- `--color` / `--no-color`: Force or disable ANSI color styling in `text` output (honors `NO_COLOR`, `FORCE_COLOR`, and TTY).

**Examples**:
```bash
ci-triage analyze build.log
cat ci.log | ci-triage analyze --format markdown
ci-triage analyze test.log --format sarif > results.sarif
ci-triage analyze test.log --format html > report.html
ci-triage analyze test.log --config .ci-triage.toml
```

---

### 2.2 Subcommand: `ci-triage diff`

Compares step and test-case durations between a baseline log and a current log to highlight performance regressions.

```text
ci-triage diff <BASELINE_LOG> <CURRENT_LOG> [OPTIONS]
```

**Arguments**:
- `BASELINE_LOG`: Path to the baseline log file.
- `CURRENT_LOG`: Path to the current log file.

**Options**:
- `--format {text,json,markdown,html,gha,slack}` (default: `text`, or `format` from `.ci-triage.toml`): Output format.
- `--top N` (default: `10`): Maximum number of slowest regressions to show (`0` for unlimited).
- `--threshold SPEC` (default: `None`): Filter regressions by percentage and/or absolute duration delta.
  - Accepted syntax:
    - Percentage: `20%` (slowdown >= 20%)
    - Duration: `2s`, `500ms`, `1.5m` (slowdown >= duration)
    - Combined (OR semantics): `20%,2s` (show if slowdown >= 20% **OR** >= 2s)
- `--config PATH`: Explicit path to `.ci-triage.toml` or `pyproject.toml` (supplies default `format` / `threshold`).
- `--kind {auto,step,test,all}` (default: `auto`): Filter timing entries by granularity (`step` = CI groups/stages, `test` = individual test cases/suites).
- `--fail-on-regression`: Exit with code `1` if one or more regressions match the active threshold (or any positive regression if no threshold is given).
- `--color` / `--no-color`: Force or disable ANSI color styling in `text` output.

**Examples**:
```bash
ci-triage diff baseline.log current.log
ci-triage diff baseline.log current.log --threshold 20%,2s --top 15 --format markdown
ci-triage diff junit-base.xml junit-curr.xml --threshold 20% --fail-on-regression
```

*(Note: `diff` accepts plain CI logs as well as standard JUnit XML reports such as `pytest --junitxml`, `jest-junit`, Gradle, and Maven Surefire outputs. It reports both Top N regressions and Top improvements/speedups.)*

---

### 2.3 Subcommand: `ci-triage trend` (`v0.2.0`)

Tracks duration trends across 2 or more chronological CI logs or JUnit XML files to expose creeping slowdowns.

```text
ci-triage trend <LOG_1> <LOG_2> [LOG_3 ...] [OPTIONS]
```

**Options**:
- `--format {text,json,markdown,html}` (default: `text`)
- `--top N` (default: `10`): Maximum slowest-trending items to show (`0` for unlimited).
- `--threshold SPEC` (default: `None`): Filter trending slowdowns (`last` vs `first`) by percentage and/or delta.
- `--config PATH`: Explicit path to `.ci-triage.toml` or `pyproject.toml`.
- `--kind {auto,step,test,all}` (default: `auto`)
- `--fail-on-regression`: Exit with code `1` if one or more items match `--threshold`.
- `--color` / `--no-color`

---

### 2.4 Subcommand: `ci-triage gha` (`v0.2.0` / `v0.4.0`)

Live GitHub Actions triage, diff, & flaky detector backed by the user's authenticated `gh` CLI (zero Python network dependencies).

```text
ci-triage gha analyze <RUN_ID> [-R owner/repo] [--full-log] [--format text|json|markdown|sarif|html|junit|gha|slack|discord] [analyze options...]
ci-triage gha diff <BASELINE_RUN_ID> <CURRENT_RUN_ID> [-R owner/repo] [--format text|json|markdown|html|gha|slack] [--threshold SPEC] [diff options...]
ci-triage gha flaky [--workflow ci.yml] [--branch main] [--limit 10] [-R owner/repo] [--format text|json|markdown|html|gha] [--fail-on-flaky]
```

- `gha analyze`: Fetches failed logs via `gh run view <RUN_ID> --log-failed` (falling back to `--log` if empty) and pipes directly into `analyze_text`.
- `gha diff`: Fetches logs for both runs via `gh run view <ID> --log` and compares them with `diff_texts`.
- `gha flaky`: Fetches recent completed workflow runs via `gh run list` + `gh run view --log` and runs flaky test detection.
- Exits with code `2` with actionable instructions if `gh` is missing or unauthenticated.

---

### 2.5 Subcommand: `ci-triage diff-failures` (`v0.4.0`)

Compares deterministic SHA-256 failure fingerprints between a baseline log and a current PR log to classify failures into **New**, **Pre-existing**, and **Fixed**.

```text
ci-triage diff-failures <BASELINE_LOG> <CURRENT_LOG> [--format text|json|markdown|html|gha] [--framework auto|...] [--context N] [--config PATH] [--fail-on-new] [--color|--no-color]
```

- Exits with code `1` when `--fail-on-new` is set and one or more new failures were introduced.

---

### 2.6 Subcommand: `ci-triage flaky` (`v0.4.0`)

Detects flaky tests flipping between pass and fail across 2+ chronological logs or JUnit XML files.

```text
ci-triage flaky <LOG_1> <LOG_2> [LOG_3 ...] [--format text|json|markdown|html|gha] [--top N] [--min-flips N] [--include-always-failing] [--fail-on-flaky] [--config PATH] [--color|--no-color]
```

- Exits with code `1` when `--fail-on-flaky` is set and one or more flaky tests are detected.

---

### 2.7 Subcommands: `ci-triage batch`, `parsers`, `init`, `completion`, `record` & `history`

#### `ci-triage batch` (`v0.6.0`)

Recursively discovers logs from file paths, directories (`*.log`/`*.txt`), and globs, clustering identical failures across matrix runs via SHA-256 fingerprints.

```text
ci-triage batch <TARGETS...> [--format text|json|markdown|html|junit|slack] [--framework auto|...] [--max-failures N] [--context N] [--config PATH] [--color|--no-color]
```

- Exits with code `1` if any target log failed, `0` if all passed, `2` on usage/path error.

#### `ci-triage parsers` (`v0.8.0`)

Lists all 21 registered built-in framework parsers, priorities, aliases, and loaded `[[custom_rules]]`.

```text
ci-triage parsers [--format text|json] [--config PATH] [--color|--no-color]
```

#### `ci-triage init` (`v0.8.0`)

Inspects the repository and generates a starter `.ci-triage.toml` configuration file.

```text
ci-triage init [--path PATH] [--force]
```

- `--path PATH` (default: `.ci-triage.toml`): Target output path.
- `--force`: Overwrite an existing configuration file.

#### `ci-triage completion` (`v0.8.0`)

Outputs a zero-dependency shell completion script for Bash, Zsh, or Fish.

```text
ci-triage completion {bash,zsh,fish}
```

#### `ci-triage record` & `ci-triage history` (`v0.9.0`)

Persists deterministic run summaries and failure fingerprints to a local stdlib `sqlite3` database (default: `.ci-triage/history.db`) and surfaces recurring failure hotspots across runs.

```text
ci-triage record [FILE] [--db PATH] [--branch TEXT] [--commit SHA] [--framework auto|...] [--config PATH]
ci-triage history [--db PATH] [--limit N] [--branch TEXT] [--format text|json|markdown|html] [--color|--no-color]
```

---

## 3. Exit Codes

| Exit Code | `analyze` Meaning | `diff` Meaning |
| :---: | :--- | :--- |
| `0` | Log analyzed cleanly; **no failures detected** (passing build/test). | Comparison completed cleanly (and, if `--fail-on-regression` is set, no regressions exceeded threshold). |
| `1` | Log analyzed cleanly; **one or more failures detected**. | `--fail-on-regression` was set and **one or more regressions exceeded threshold**. |
| `2` | CLI usage error, invalid option/threshold syntax, missing/unreadable file, or empty stdin when no file was provided. | CLI usage error, invalid option/threshold syntax, or missing/unreadable file. |

---

## 4. Noise Cleaning Specification

The cleaning engine performs a single-pass deterministic normalization over raw log bytes:

1. **Encoding & Line Normalization**:
   - Decode bytes as UTF-8 with `errors="replace"`.
   - Normalize `\r\n` to `\n`.
   - Resolve in-line carriage-return (`\r`) overwrites by keeping the final overwritten segment (eliminates terminal progress redraws).
   - Strip NUL bytes (`\x00`).
2. **ANSI Escape Stripping**:
   - Remove CSI (`\x1b[...`), OSC (`\x1b]...\x07` / `\x1b]...\x1b\\`), and single-character escape sequences.
3. **Multi-CI Platform Metadata Extraction** (GitHub Actions, GitLab CI, Buildkite, Azure Pipelines, Jenkins Pipeline, TeamCity):
   - Strip ISO-8601 UTC timestamp prefixes (`YYYY-MM-DDTHH:MM:SS(.fffffff)?Z `), Jenkins Timestamper prefixes (`[YYYY-MM-DDTHH:MM:SS...] ` and `HH:MM:SS `), Buildkite `_bk;t=` timestamps, TeamCity `timestamp='...'` attributes, and `gh run view --log` `<job>\t<step>\t` prefixes while storing parsed UTC timestamp metadata on `LogLine` for duration calculation.
   - Recognize and track step spans across GitHub Actions (`##[group]`/`##[endgroup]`), GitLab CI (`section_start:<epoch>:<id>`/`section_end`), Buildkite (`---`/`+++`/`~~~`), Azure Pipelines (`##[section]Starting:`/`Finishing:`), Jenkins Pipeline (`[Pipeline] { (<stage>)`/`[Pipeline] }`), and TeamCity (`##teamcity[blockOpened|blockClosed|testSuiteStarted|testSuiteFinished ...]` with service-message unescaping for `|'`, `|n`, `|r`, `|[`, `|]`, `||`).
   - Recognize `##[command]<cmd>`, `##[error]<msg>`, `##[warning]<msg>`, `##[notice]<msg>` annotations, preserving semantic tags and command history.
4. **Progress Bar & Spinner Filtering**:
   - Drop noise-only lines matching terminal progress bars (e.g., `[=====>   ] 42%`, `━━━ 12.4/45.0 MB`, npm/pip/cargo/docker download/extracting progress spam, standalone spinner frames).
   - Collapse runs of 3+ consecutive blank lines into a single blank line.

---

## 5. Supported Frameworks & Detection Strategy

Each parser implements a `BaseParser` contract with `name`, `priority`, `detect(log) -> float` (confidence score `0.0..1.0`), and `parse(log) -> list[FailureItem]`.

| Framework | Priority | Detection Signals | Extracted Root-Cause Fields |
| :--- | :---: | :--- | :--- |
| `pytest` | 100 | `test session starts`, `=== FAILURES ===`, `=== ERRORS ===`, `short test summary info`, `FAILED path::test` | Test node ID / collection file, `file:line`, exception type, assertion/error message, folded traceback |
| `tsc` | 95 | `error TS\d{4}:`, `Found \d+ errors? in \d+ files?` | File & `line:col`, `TSxxxx` code, primary message, elaboration/snippet context |
| `junit` (`junit-xml`, `xunit-xml`) | 92 | Whole-document JUnit XML `<testsuite>`/`<testcase>` with `<failure>` or `<error>` children | Suite & test target, `file:line`, failure/error type, message & folded stack |
| `custom` (`[[custom_rules]]`) | 92 | User-configured regex rules in `.ci-triage.toml` | Named regex groups (`file`, `line`, `col`, `msg`, `code`), custom `error_type`, indented detail context |
| `jest` / `vitest` | 90 | `FAIL ...`, `● Test Suite › test`, `expect(received)`, `❯ ...`, Vitest `FAIL` summary | Suite & test name, `file:line:col`, matcher/error message, expected/received diff & folded stack |
| `go` | 88 | `--- FAIL: Test...`, `FAIL\tmodule/pkg`, `\.go:\d+:\d+:` | Test/package name, `file:line(:col)`, assertion/compile/panic message, folded goroutine stack |
| `cargo` | 85 | `error[E\d{4}]:`, `--> path:line:col`, `test ... FAILED`, `failures:` | Crate/test name, `file:line:col`, Rust error code / panic message, compiler span / panic context |
| `ruff` / `eslint` | 82 | Ruff rule codes (`F\d{3}`, `E\d{3}`, `I\d{3}`, `B\d{3}`), ESLint stylish `line:col error ... rule`, `✖ N problems` | File & `line:col`, rule ID, lint error message, snippet context (warnings ignored) |
| `docker` | 80 | `#\d+ ERROR:`, `------\n > [stage ...]`, `process "/bin/sh -c ..." did not complete successfully` | BuildKit stage & command, Dockerfile line (if present), exit code, command stderr tail |
| `lint-ext` (`shellcheck`, `biome`, `hadolint`) | 80 | ShellCheck `In x.sh line N:` / GCC `[SC\d{4}]`, Hadolint `Dockerfile:N DL\d{4} error:`, Biome `file:L:C lint/... ━━━` | File & `line:col`, rule code, diagnostic error message & snippet context (strict alias scoping) |
| `dotnet` (`msbuild`, `csharp`, `xunit`, `nunit`) | 79 | `file(line,col): error CS/MSB/NU...`, `Failed Namespace.Class.Test [dur]`, `[xUnit.net ...] [FAIL]` | Project/test target, `file:line:col`, compiler error code or assertion message, stack trace context |
| `gradle` / `maven` | 78 | `Execution failed for task`, `* What went wrong:`, `> ... FAILED`, `[ERROR] COMPILATION ERROR`, `Failed to execute goal` | Task/test/file target, `file:line(:col)`, Java/Kotlin compile or JUnit/Surefire failure context |
| `terraform` (`tf`, `tofu`, `opentofu`) | 76 | Box-drawn `╷`/`│ Error:`/`╵` diagnostics, `on *.tf line N`, classic `Error: ... on *.tf line N` | Resource/block target, `.tf`/`.hcl` `file:line`, diagnostic summary & source snippet |
| `swift` (`xcodebuild`, `xctest`) | 75 | `file.swift:line:col: error:`, XCTest `file.swift:line: error: -[Suite test] : ...`, Swift Testing `✘ Test ... recorded an issue` | Test case or source target, `file:line(:col)`, compiler/XCTest assertion error & snippet context |
| `cpp` (`gcc`, `clang`, `msvc`, `cmake`, `ctest`, `ninja`) | 48 | GCC/Clang `file:line:col: error:`, MSVC `file(line,col): error Cxxxx:` / `LNKxxxx`, `CMake Error at ...`, CTest `The following tests FAILED:`, `undefined reference` | Compiler/linker/CMake/CTest target, POSIX/Windows `file:line(:col)`, error code & folded diagnostic context |
| `php-ruby` (`phpunit`, `rspec`, `php`, `ruby`) | 47 | `PHPUnit X.Y`, `There were N failures/errors:`, `FAILURES!`, RSpec `Failures:`, `Failure/Error:`, `Failed examples:` | PHPUnit class/method or RSpec example, `.php`/`.rb` `file:line` (skipping vendor/gem frames), exception/assertion & folded stack |
| `bazel` (`bazelisk`, `bzl`) | 46 | `ERROR: file:line:col: ...`, `Target //pkg:target failed to build`, `FAIL: //pkg:target`, `Executed N out of M tests: K fail` | Bazel label `//pkg:target`, underlying compiler/Starlark/test `file:line(:col)`, `--test_output=errors` folded context |
| `elixir-dart` (`elixir`, `exunit`, `mix`, `dart`, `flutter`) | 45 | ExUnit `1) test ... (Mod)`, `== Compilation error in file ... ==`, Dart/Flutter `MM:SS +N -M: ... [E]`, `dart analyze` `error • ...` | ExUnit module/test or Dart/Flutter test/file, `.ex`/`.exs`/`.dart` `file:line(:col)`, assertion/analyzer error & context |
| `py-static` (`mypy`, `pyright`, `basedpyright`, `flake8`) | 81 | `file.py:line:col: error: ... [code]`, Pyright `file.py:line:col - error: ... (rule)`, Flake8 `file.py:line:col: E501 ...` | Source file target, `file:line(:col)`, type/lint code & mypy `note:` context (warnings filtered) |
| `infra` (`ansible`, `helm`, `kubectl`, `k8s`) | 44 | Ansible `fatal: [host]: FAILED!/UNREACHABLE!`, `ERROR!` YAML syntax, Helm `Error: template:/UPGRADE FAILED:`, kubectl `Error from server (...):` | Host/task, Helm template or k8s manifest `file:line(:col)`, reason code & folded context |
| `e2e-web` (`playwright`, `cypress`) | 49 | Playwright `1) [browser] › file:line:col › ...`, Cypress failing spec + `at Context.eval (cypress/e2e/...:line:col)` | Spec/test title, `.spec.ts`/`.cy.ts` `file:line:col`, assertion/timeout message & folded context |
| `generic` | 10 | Fallback when no specialized parser matches (or finds 0 items despite error signals): `##[error]`, `exit code`, `ERROR:`, `FATAL:`, `Exception`, `make: ***` | Triggering step/command, best-effort `file:line`, error line, deduplicated surrounding context |

**Multi-Framework CI Logs**: When a CI log contains failures from multiple steps/frameworks (e.g., `tsc` fails and `pytest` runs in another step), the analyzer selects the highest-confidence specialized parser(s) that yield failures; if no specialized parser finds failures yet global failure signals exist (e.g., `##[error]Process completed with exit code 1`), it invokes the `generic` fallback. If no failure signals exist anywhere, `status` is `"passed"` and exit code is `0`.

---

## 6. Output Format Specifications

### 6.1 `analyze` JSON Schema (`schema_version: "1.0"`)

```json
{
  "schema_version": "1.0",
  "command": "analyze",
  "status": "failed",
  "source": "build.log",
  "frameworks": ["pytest"],
  "summary": {
    "raw_lines": 3420,
    "cleaned_lines": 185,
    "noise_lines_removed": 3235,
    "total_failures": 3,
    "unique_failures": 2,
    "parse_time_ms": 18.4
  },
  "failures": [
    {
      "framework": "pytest",
      "step": "Run unit tests",
      "command": "pytest -v",
      "target": "tests/test_billing.py::TestInvoice::test_tax_rounding",
      "location": {
        "file": "src/billing/tax.py",
        "line": 84,
        "column": null,
        "function": "calculate_tax"
      },
      "error_type": "AssertionError",
      "error_code": null,
      "message": "assert Decimal('10.01') == Decimal('10.00')",
      "occurrences": 2,
      "related_targets": [
        "tests/test_billing.py::TestInvoice::test_tax_rounding[eur]"
      ],
      "context": [
        "src/billing/tax.py:84: in calculate_tax",
        "    return (amount * rate).quantize(Decimal('0.01'))",
        "... (18 repeated frames folded) ...",
        "E   AssertionError: assert Decimal('10.01') == Decimal('10.00')"
      ],
      "raw_line_start": 3102,
      "raw_line_end": 3168
    }
  ]
}
```

### 6.2 `diff` JSON Schema (`schema_version: "1.0"`)

```json
{
  "schema_version": "1.0",
  "command": "diff",
  "baseline": "baseline.log",
  "current": "current.log",
  "threshold": {
    "min_pct": 20.0,
    "min_delta_ms": 2000.0
  },
  "summary": {
    "matched_count": 12,
    "regressed_count": 2,
    "improved_count": 3,
    "added_count": 1,
    "removed_count": 1,
    "baseline_total_ms": 48200.0,
    "current_total_ms": 61900.0,
    "total_delta_ms": 13700.0,
    "total_pct_change": 28.42
  },
  "regressions": [
    {
      "name": "Run integration tests",
      "kind": "step",
      "baseline_ms": 12400.0,
      "current_ms": 24800.0,
      "delta_ms": 12400.0,
      "pct_change": 100.0
    }
  ],
  "added": [
    {
      "name": "Security scan",
      "kind": "step",
      "current_ms": 3100.0
    }
  ],
  "removed": [
    {
      "name": "Legacy lint",
      "kind": "step",
      "baseline_ms": 1800.0
    }
  ]
}
```

### 6.3 `text` Output Format

- Designed to fit cleanly within a single terminal screen (~25–40 lines for typical failures).
- Header banner showing status (`FAILED` / `PASSED`), detected framework(s), noise reduction stats (`3,420 -> 185 lines`), and parse latency.
- Numbered failure blocks showing: `[framework] target`, `Step / Command`, `Location: file:line`, `Error: Type: message`, and indented folded context.
- ANSI colors enabled only on TTY unless `--no-color` or `NO_COLOR` is set.

### 6.4 `markdown` Output Format

- Ready to paste directly into GitHub Pull Request comments or Job Summaries (`$GITHUB_STEP_SUMMARY`).
- Summary header + Markdown table of failures (Framework, Target, Location, Error).
- Collapsible `<details><summary>...</summary> ... </details>` blocks containing fenced code snippets for each failure's folded context.
- For `diff`: Markdown table of Top N regressions (`Step/Test | Baseline | Current | Delta | Change`) plus collapsible lists of Added and Removed items.

### 6.5 `sarif` Output Format (`v0.3.0`, `analyze` & `gha analyze`)

- Emits valid **SARIF 2.1.0** JSON (`$schema: "https://json.schemastore.org/sarif-2.1.0.json"`, `version: "2.1.0"`).
- Populates `runs[0].tool.driver` (`name: "ci-triage"`, `version`, deduplicated `rules`) and `runs[0].results` (`ruleId`, `ruleIndex`, `level: "error"`, `message.text`, `locations[].physicalLocation` with normalized URI + `startLine`/`startColumn`, deterministic `partialFingerprints.primaryLocationLineHash`, and `properties` carrying `step`, `command`, `occurrences`, and folded `context`).
- Directly uploadable via `github/codeql-action/upload-sarif`.

### 6.6 `html` Output Format (`v0.3.0`–`v0.9.x`, `analyze`, `diff`, `trend`, `diff-failures`, `flaky`, `batch`, `history`, `gha *`)

- Single-file, zero-dependency HTML5 document with embedded responsive CSS (`prefers-color-scheme: dark|light`) and vanilla JS search/category filter + expand/collapse controls.
- For `diff` and `trend`, renders visual regression and improvement duration bars alongside summary cards and added/removed lists.
- For `diff-failures`, `flaky`, `batch`, and `history`, renders KPI summary cards, fingerprint badges, interactive filter chips, pass/flip-rate visual bars, and color-coded history strips.
- Strictly escapes all log-derived text and attributes with `html.escape(..., quote=True)` to prevent XSS.

### 6.7 Formal JSON Schema Contracts (`v0.5.0`–`v0.6.0`, `schemas/*.v1.json`), `--format gha`, `--format junit` & `ci-triage batch`

- Machine-readable JSON Schema Draft 2020-12 contracts are published under `schemas/` for `analyze`, `diff`, `trend`, `diff-failures`, `flaky`, and `batch` (`schema_version: "1.0"`).
- `--format gha` emits GitHub Actions workflow commands (`::error`, `::warning`, `::notice`) with spec-compliant escaping for inline PR diff annotations (`analyze`, `diff`, `diff-failures`, `flaky`, `gha *`).
- `--format junit` exports XML 1.0–sanitized JUnit XML (`analyze`, `gha analyze`, `batch`) for native Test Results tabs in Jenkins, GitLab CI, Azure DevOps, CircleCI, and Buildkite.
- `ci-triage batch <TARGETS...> [--format text|json|markdown|html|junit|slack] [--framework auto|...] [--max-failures N] [--context N] [--config PATH]` recursively discovers logs from explicit paths, directories (`*.log`/`*.txt`), and globs, collapsing identical failures across matrix jobs into ranked clusters via deterministic SHA-256 `failure_fingerprint`. Exits `1` if any log failed, `0` if all logs passed, `2` on usage/path error.

---

## 7. Configuration (`.ci-triage.toml`) & Reusable GitHub Action (`v0.3.0`–`v0.9.x`)

### 7.1 Zero-Dependency TOML Configuration (`tomllib`)

Discovery order when `--config` is not passed:
1. `./.ci-triage.toml`
2. `[tool.ci-triage]` in `./pyproject.toml`
3. Built-in defaults

Supported keys:
- `format` (`text` | `json` | `markdown` | `sarif` | `html` | `junit` | `gha` | `slack` | `discord`), `max_failures` (int >= 0), `context` (int >= 0), `threshold` (string). CLI flags always override config values.
- `ignore_patterns`: list of regex strings; any `FailureItem` whose `target`, `message`, or formatted `location` matches any pattern is filtered out before deduplication and exit-code evaluation.
- `[[custom_rules]]`: array of tables (`name`, `pattern`, optional `error_type`, `file_group`, `line_group`, `col_group`, `message_group`, `code_group`) executed by `CustomRulesParser` (`priority=92`) for proprietary or internal build tools.

### 7.2 Reusable Composite GitHub Action (`action.yml`)

Published at repository root for `uses: Seeleelysiahua/ci-triage@v0.9.1`:
- **Inputs**: `mode` (`analyze` | `diff` | `diff-failures` | `flaky` | `batch`, default `analyze`), `log-file`, `baseline-file`, `current-file`, `targets`, `format` (`markdown` | `text` | `json` | `sarif` | `html` | `junit` | `gha` | `slack` | `discord`, default `markdown`), `framework` (default `auto`), `threshold`, `top`, `max-failures`, `config`, `emit-annotations` (default `false`), `junit-output`, `post-summary` (default `true`, appends Markdown to `$GITHUB_STEP_SUMMARY`), `post-pr-comment` (default `false`), `comment-tag` (default `ci-triage`), `github-token`, `upload-sarif` (default `false`), `fail-on-error` (default `false`), `python-version` (default `3.12`), `hints` (default `false`), `redact` (default `false`), `codeowners` (`auto` or path, default `""`), `chat-format` (`slack` | `discord`, default `""`), `chat-output`.
- **Outputs**: `status` (`passed` | `failed` | `regressed` | `flaky`), `report-file` (path to generated report file in `$RUNNER_TEMP`), `junit-file` (path to exported JUnit XML when enabled), `chat-payload-file` (path to generated Slack/Discord JSON payload when enabled).
