# `ci-triage`

[![CI](https://github.com/Seeleelysiahua/ci-triage/actions/workflows/ci.yml/badge.svg)](https://github.com/Seeleelysiahua/ci-triage/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![Zero Dependencies](https://img.shields.io/badge/runtime%20deps-0%20(stdlib%20only)-brightgreen.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)

**Purely deterministic, zero-LLM, zero-dependency CLI for CI/build log failure root-cause extraction and duration regression comparison.**

Stop scrolling through thousands of lines of ANSI color codes, GitHub Actions timestamps, download progress bars, and repetitive stack traces. Pipe any CI or local build log into `ci-triage` to distill the exact failing command, `file:line`, error message, and folded minimal context onto a single screen in milliseconds — or diff two logs to pinpoint the exact CI steps and test cases that got slower.

---

## Key Features

- **Zero Runtime Dependencies**: Pure Python 3.11+ standard library only. Instant startup, deterministic output, zero external network/LLM calls.
- **High-Speed Multi-CI Noise Engine**: Strips ANSI/OSC/CSI escapes, resolves `\r` redraws, extracts step spans & timestamps from **GitHub Actions**, **GitLab CI** (`section_start`/`section_end`), **Buildkite** (`---`/`+++`/`_bk;t=`), **Azure Pipelines** (`##[section]`), **Jenkins Pipeline** (`[Pipeline] { (...)`), and **TeamCity** (`##teamcity[blockOpened/...]`), and filters download/spinner spam (~29 ms for 10,000 noisy lines). Transparently reads `.gz`, `.bz2`, `.xz`, and `.zip` CI artifact archives with streaming bomb guards.
- **Multi-Framework Root-Cause Extraction** (`ci-triage analyze`):
  - `pytest` (test failures, collection errors, deep recursive stack folding, parametrized root-cause deduplication)
  - `tsc` (standard `file(line,col)`, `--pretty` snippets, elaboration trees, global `tsconfig` errors)
  - `jest` / `vitest` (suite/test failures, compile errors, Node/Vitest stack traces)
  - `go` (`go test` failures/subtests, runtime panics, `go build` / `go vet` compiler errors)
  - `cargo` (`rustc error[E0xxx]` compiler diagnostics and modern/classic `cargo test` panics)
  - `ruff` / `eslint` / `mypy` / `pyright` / `flake8` (Ruff concise & full, ESLint stylish & compact, Mypy notes, Pyright/Basedpyright, Flake8 — warnings ignored)
  - `docker build` (BuildKit `#N ERROR:` stage failures, exit codes, and `Dockerfile:line` snippets)
  - `dotnet` (`dotnet build`/MSBuild Roslyn compiler errors and `dotnet test` xUnit/NUnit/MSTest failures)
  - `gradle` / `maven` (Kotlin/Java compiler errors, Gradle JUnit & Maven Surefire failures)
  - `terraform` / `opentofu` (box-drawn `╷`/`│ Error:`/`╵` and classic `.tf`/`.hcl` diagnostics)
  - `swift` / `xcodebuild` (`swift build`/`swiftc` compiler errors, XCTest & Swift Testing failures)
  - `bazel` (`bazel`/`bazelisk` Starlark/BUILD/compiler errors and failed test targets with `--test_output=errors`)
  - `cpp` (`gcc`, `clang`, `msvc`, `cmake`, `ctest`, `ninja` — compiler & linker diagnostics, CMake errors, CTest summaries)
  - `phpunit` / `rspec` (`php-ruby` multi-framework parser for PHPUnit failures/errors and RSpec example failures)
  - `elixir` / `dart` (`elixir-dart` multi-framework parser for ExUnit/`mix` and Dart/Flutter tests & analyzer)
  - `ansible` / `helm` / `kubectl` (`infra` cloud-native parser for Ansible tasks/YAML errors, Helm templates/upgrades, and Kubernetes server/validation errors)
  - `playwright` / `cypress` (`e2e-web` E2E browser test parser with strict sub-framework alias scoping)
  - `junit` (`junit-xml`, `xunit-xml` — native JUnit XML `<testsuite>`/`<testcase>` `<failure>` & `<error>` parser)
  - `lint-ext` (`shellcheck`, `biome`, `hadolint` — ShellCheck TTY/GCC, Hadolint Dockerfile lint, and Biome error diagnostics)
  - `custom` rules (`[[custom_rules]]` in `.ci-triage.toml` for proprietary/internal build tools)
  - `generic` fallback (CMake, GCC/Clang, Make, shell exit codes — with zero false positives on passing logs)
- **Zero-Dependency Configuration & Custom Rules** (`.ci-triage.toml` / `[tool.ci-triage]`):
  - Powered by Python 3.11+ stdlib `tomllib`. Set project defaults (`format`, `max_failures`, `context`, `threshold`), suppress known noisy/flaky failures via `ignore_patterns`, and define regex-based `[[custom_rules]]` without writing Python.
- **Duration Regression Diffing & Multi-Run Trends** (`ci-triage diff`, `ci-triage trend`):
  - Aligns GitHub Actions groups, `gh run view --log` steps, Docker BuildKit steps, `pytest --durations`, Jest/Vitest, Go, Cargo, and **JUnit XML** reports (`xml.etree.ElementTree`, zero dependencies) — resilient to step reordering.
  - Reports both **Top N Regressions** and **Top Improvements (speedups)**, highlights **Added** and **Removed** steps/tests, and tracks creeping multi-run slowdowns with Unicode sparklines (`▁▂▄█`).
- **Failure Fingerprinting, Matrix Batch Triage & Flaky Detection** (`ci-triage diff-failures`, `ci-triage batch`, `ci-triage flaky`, `ci-triage gha flaky`):
  - Computes deterministic SHA-256 failure fingerprints to classify PR build failures into **New**, **Pre-existing**, and **Fixed** (`--fail-on-new`).
  - Aggregates entire directories or globs of CI matrix logs (`ci-triage batch logs/`) into unified root-cause clusters ranked by affected jobs.
  - Detects flaky tests flipping between pass and fail across chronological logs or JUnit XML runs with flip rates and compact history strips (`✓✗✓✗`).
- **Live GitHub Actions Integration** (`ci-triage gha`) & **Reusable Composite Action** (`action.yml`):
  - `ci-triage gha analyze <RUN_ID>`, `ci-triage gha diff <BASE_ID> <CURR_ID>`, and `ci-triage gha flaky --workflow ci.yml` delegate seamlessly to your authenticated `gh` CLI without adding any Python network dependencies.
  - Drop `uses: Seeleelysiahua/ci-triage@v0.9.1` directly into any workflow to post collapsible job summaries, upsert **Sticky PR Comments** (`post-pr-comment: true`), emit native **GHA Annotations** (`emit-annotations: true`), append remediation hints (`hints: true`), redact secrets (`redact: true`), route via `codeowners`, generate Slack/Discord payloads (`chat-format`), export **JUnit XML** (`junit-output`), or upload **SARIF** to GitHub Code Scanning (`upload-sarif: true`).
- **Local SQLite Run History & Recurring-Failure Analytics** (`ci-triage record`, `ci-triage history`):
  - Zero-dependency `sqlite3` persistence (`.ci-triage/history.db`) tracks pass/fail runs and surfaces recurring failure fingerprints across branches and commits.
- **Developer Experience, Privacy & Routing**: Run `ci-triage analyze --hints` for deterministic 12-category root-cause hints, `--redact` to scrub leaked secrets/tokens/keys, `--codeowners [PATH]` to route failures to owning teams, `ci-triage parsers` to inspect all **21 built-in parsers**, `ci-triage init` for repo-aware `.ci-triage.toml` scaffolding, and `ci-triage completion bash|zsh|fish` for zero-dependency shell completions.
- **CI-Native Output Formats, Chat Webhooks & Formal JSON Schemas (`schemas/*.v1.json`)**: Concise terminal `text` (with `--color` / `--no-color` / `NO_COLOR`), deterministic `json` (`schema_version: "1.0"`, backed by Draft 2020-12 JSON Schemas), collapsible GitHub PR / `$GITHUB_STEP_SUMMARY` `markdown`, **GitHub Actions Annotations** (`--format gha`), **JUnit XML** (`--format junit`), **SARIF 2.1.0** (`--format sarif`), **Slack Block Kit** (`--format slack`), **Discord Embeds** (`--format discord`), and self-contained interactive **HTML5** (`--format html` across all 6 report commands).

---

## Documentation

- [Architecture Overview](docs/ARCHITECTURE.md) — end-to-end pipeline, fingerprinting, and security invariants
- [Parser Reference & Contributor Guide](docs/PARSERS.md) — all 21 built-in parsers, `[[custom_rules]]`, and adding a `BaseParser`
- [v1.0.0 Readiness Checklist](docs/V1_CHECKLIST.md) — pre-1.0 contract verification gate
- [Technical Specification](SPEC.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security Policy](SECURITY.md)

---

## Installation

```bash
git clone https://github.com/Seeleelysiahua/ci-triage.git
cd ci-triage
pip install -e .
```

For development and running the test suite:

```bash
pip install -e ".[dev]"
pytest -v
```

---

## Quickstart & Real Output Examples

### 1. Extract Failure Root Causes from a 3,792-Line Noisy Log (`stdin` pipe)

```bash
cat tests/fixtures/pytest/gha_multi_failure_noisy.log | ci-triage analyze
```

Actual output:

```text
ci-triage ✖ FAILED  [pytest]  <stdin>
Lines: 3,792 -> 1,986 cleaned (1,806 noise removed) | Failures: 3 unique (6 total) | 15.7 ms
────────────────────────────────────────────────────────────────────────
#1 [pytest] tests/test_billing.py::TestInvoice::test_tax_rounding
   Step: Run unit tests | Cmd: pytest -vv --tb=short
   Location: src/billing/tax.py:84 (in calculate_tax)
   AssertionError: assert Decimal('10.01') == Decimal('10.00')
   Context:
   │ tests/test_billing.py:42: in test_tax_rounding
   │     result = calculate_tax(Decimal('100.00'), Decimal('0.10005'))
   │ src/billing/tax.py:84: in calculate_tax
   │     assert rounded == Decimal('10.00')
   │ E   AssertionError: assert Decimal('10.01') == Decimal('10.00')
   │ E    +  where Decimal('10.01') = round_half_up(Decimal('10.005'))

#2 [pytest] tests/test_billing.py::test_currency_rate[usd] (x4)
   Step: Run unit tests | Cmd: pytest -vv --tb=short
   Location: src/billing/fx.py:39 (in fetch_fx_rate)
   KeyError: 'FX_API_KEY'
   Also affected: tests/test_billing.py::test_currency_rate[eur], tests/test_billing.py::test_currency_rate[jpy], tests/test_billing.py::test_currency_rate[gbp]
   Context:
   │ tests/test_billing.py:91: in test_currency_rate
   │     rate = fetch_fx_rate('usd')
   │ src/billing/fx.py:39: in fetch_fx_rate
   │     api_key = os.environ['FX_API_KEY']
   │ /usr/lib/python3.12/os.py:685: in __getitem__
   │     raise KeyError(key) from None
   │ E   KeyError: 'FX_API_KEY'

#3 [pytest] tests/test_auth.py::test_token_signature
   Step: Run unit tests | Cmd: pytest -vv --tb=short
   Location: src/auth/jwt.py:112 (in verify_jwt)
   ValueError: Invalid JWT audience
   Context:
   │ tests/test_auth.py:19: in test_token_signature
   │     verify_jwt(raw_token, audience='billing-api')
   │ .venv/lib/python3.12/site-packages/jwt/api_jwt.py:210: in decode
   │ ... (2 library/runtime frames folded) ...
   │ src/auth/jwt.py:112: in verify_jwt
   │     raise ValueError('Invalid JWT audience') from exc
   │ E   ValueError: Invalid JWT audience
```

### 2. Pinpoint Docker BuildKit Stage Failures

```bash
ci-triage analyze tests/fixtures/docker/docker_buildkit_noisy.log
```

Actual output:

```text
ci-triage ✖ FAILED  [docker]  tests/fixtures/docker/docker_buildkit_noisy.log
Lines: 3,231 -> 1,629 cleaned (1,602 noise removed) | Failures: 1 unique (1 total) | 8.1 ms
────────────────────────────────────────────────────────────────────────
#1 [docker] [builder 5/6] RUN pip wheel --no-cache-dir -r requirements.txt
   Step: Build production container image | Cmd: docker buildx build --progress=plain -t ghcr.io/acme/api:sha-9f1a .
   Location: Dockerfile:24
   exit_code=1: process "/bin/sh -c pip wheel --no-cache-dir -r requirements.txt" did not complete successfully: exit code: 1
   Context:
   │ Collecting psycopg2==2.9.9
   │ Building wheel for psycopg2 (setup.py): started
   │ Error: pg_config executable not found.
   │ pg_config is required to build psycopg2 from source.
   │ error: subprocess-exited-with-error
   │   24 | >>> RUN pip wheel --no-cache-dir -r requirements.txt
   │ #12 ERROR: process "/bin/sh -c pip wheel --no-cache-dir -r requirements.txt" did not complete successfully: exit code: 1
```

### 3. Detect CI Step & Test Duration Regressions (`ci-triage diff`)

```bash
ci-triage diff \
  tests/fixtures/diff/gha_ci_baseline.log \
  tests/fixtures/diff/gha_ci_current.log \
  --threshold 20%,2s
```

Actual output:

```text
ci-triage diff ▲ REGRESSIONS  tests/fixtures/diff/gha_ci_baseline.log -> tests/fixtures/diff/gha_ci_current.log
Total: 58.70s -> 1m18.9s +20.20s (+34.4%) | Matched: 7 | Regressed: 2 | Improved: 1 | Added: 1 | Removed: 1 | Threshold: >=20% or >=2.00s
────────────────────────────────────────────────────────────────────────────
Top Regressions (slowest first):
   #  Kind  Step / Test                Base      Curr      Delta    Change
   1  step  Run integration tests    12.00s    28.50s    +16.50s   +137.5%
   2  step  Build Docker image       18.00s    24.00s     +6.00s    +33.3%

Added (1):
  + [step] SBOM license check (3.50s)

Removed (1):
  - [step] Legacy security audit (was 3.20s)
```

### 4. Compare JUnit XML Reports (with Top Improvements) & Multi-Run Trends

```bash
ci-triage diff \
  tests/fixtures/diff/junit_baseline.xml \
  tests/fixtures/diff/junit_current.xml \
  --threshold 20%
```

Actual output:

```text
ci-triage diff ▲ REGRESSIONS  tests/fixtures/diff/junit_baseline.xml -> tests/fixtures/diff/junit_current.xml
Total: 5.20s -> 7.85s +2.65s (+51.0%) | Matched: 3 | Regressed: 2 | Improved: 1 | Added: 1 | Removed: 1 | Threshold: >=20%
────────────────────────────────────────────────────────────────────────────
Top Regressions (slowest first):
   #  Kind  Step / Test                                 Base      Curr      Delta    Change
   1  test  tests.test_search::test_fulltext_index     450ms     3.40s     +2.95s   +655.6%
   2  test  tests.test_export::test_csv_stream         1.20s     2.65s     +1.45s   +120.8%

Top Improvements (fastest speedups):
   1  test  tests.test_auth::test_bcrypt_hash     2.80s     1.15s     -1.65s    -58.9%

Added (1):
  + [test] tests.test_search::test_vector_search (650ms)

Removed (1):
  - [test] tests.test_legacy::test_xml_feed (was 750ms)
```

Track multi-run duration trends with sparklines:

```bash
ci-triage trend run1.xml run2.xml run3.xml run4.xml --threshold 20%
```

### 5. Live GitHub Actions Triage & Diff (`ci-triage gha`)

```bash
# Extract failure root causes directly from a live GitHub Actions run
ci-triage gha analyze 1234567890 -R owner/repo

# Compare step durations across two GitHub Actions runs
ci-triage gha diff 1234567800 1234567890 -R owner/repo --threshold 20%,2s
```

### 6. Reusable GitHub Action, SARIF Code Scanning & HTML Reports

Use the built-in Composite GitHub Action (`action.yml`) directly in your workflows:

```yaml
- name: Run tests and capture log
  run: |
    set -o pipefail
    pytest -vv 2>&1 | tee test.log
  continue-on-error: true

- name: Triage CI failures and post Job Summary
  if: always()
  id: triage
  uses: Seeleelysiahua/ci-triage@v0.9.1
  with:
    mode: analyze
    log-file: test.log
    format: sarif          # markdown | text | json | sarif | html | junit | gha | slack | discord
    hints: "true"          # append deterministic remediation hints
    redact: "true"         # scrub secrets, tokens, and credentials from output
    codeowners: "auto"     # auto-discover CODEOWNERS (or pass explicit path)
    chat-format: slack     # optional: also write Slack/Discord JSON to chat-payload-file
    post-summary: "true"   # appends Markdown summary to $GITHUB_STEP_SUMMARY
    fail-on-error: "false"

- name: Upload SARIF to GitHub Code Scanning
  if: always() && steps.triage.outputs.status == 'failed'
  uses: github/codeql-action/upload-sarif@v3
  with:
    sarif_file: ${{ steps.triage.outputs.report-file }}
```

Generate SARIF 2.1.0 or self-contained interactive HTML5 reports locally:

```bash
ci-triage analyze build.log --format sarif > ci-triage.sarif
ci-triage analyze build.log --format html > triage-report.html
ci-triage diff base.log curr.log --threshold 20%,2s --format html > diff-report.html
```

### 7. Configuration File (`.ci-triage.toml`) & Custom Rules

`ci-triage` auto-discovers `.ci-triage.toml` in the current directory (falling back to `[tool.ci-triage]` in `pyproject.toml`), or accepts `--config <path>`:

```toml
format = "markdown"
max_failures = 15
context = 8
threshold = "20%,2s"

# Suppress known flaky/noise failures (matched against target, message, or location)
ignore_patterns = [
  "FLAKY_NETWORK_TIMEOUT",
  "deprecated_legacy_test",
]

# Extract failures from proprietary/internal tools without writing Python
[[custom_rules]]
name = "acme-lint"
pattern = '^ACME_ERR (?P<code>E\d+) (?P<file>[^:]+):(?P<line>\d+): (?P<msg>.+)$'
error_type = "AcmeLintError"
```

---

## CLI Reference & Exit Codes

### `ci-triage analyze [FILE]`

| Option | Default | Description |
| :--- | :--- | :--- |
| `FILE` | `stdin` | Path to log file (plain or `.gz`/`.bz2`/`.xz`/`.zip`), or omit / pass `-` to read from `stdin`. |
| `--format {text,json,markdown,sarif,html,junit,gha,slack,discord}` | `text` | Output format (`markdown` = collapsible `<details>`, `sarif` = SARIF 2.1.0, `html` = self-contained HTML5, `junit` = JUnit XML, `gha` = GHA annotations, `slack`/`discord` = webhook JSON). |
| `--framework NAME` | `auto` | Force one of the 21 built-in parsers (`pytest`, `tsc`, `junit`, `jest`, `go`, `cargo`, `linter`, `py-static`, `docker`, `lint-ext`, `dotnet`, `jvm`, `terraform`, `swift`, `e2e-web`, `cpp`, `php-ruby`, `bazel`, `elixir-dart`, `infra`, `generic`), `custom`, or an alias (e.g. `vitest`, `ruff`, `eslint`, `mypy`, `pyright`, `flake8`, `shellcheck`, `biome`, `hadolint`, `msbuild`, `gradle`, `maven`, `tf`, `tofu`, `xcodebuild`, `playwright`, `cypress`, `gcc`, `clang`, `msvc`, `cmake`, `phpunit`, `rspec`, `bazelisk`, `exunit`, `dart`, `flutter`, `ansible`, `helm`, `kubectl`, `junit-xml`). Run `ci-triage parsers` for the full list. |
| `--max-failures N` | `20` | Max unique failures to display (`0` = unlimited). |
| `--context N` | `8` | Max folded context lines per failure. |
| `--config PATH` | auto | Path to `.ci-triage.toml` or `pyproject.toml`. |
| `--no-dedupe` | `false` | Disable grouping identical root causes across multiple test targets. |
| `--hints` | `false` | Append deterministic 12-category remediation hints in `text`/`markdown` output. |
| `--redact` | `false` | Scrub leaked secrets, tokens, and credentials from extracted failure output. |
| `--codeowners [PATH]` | `None` | Route failures to CODEOWNERS teams (omit `PATH` for auto-discovery, or pass an explicit file path). |
| `--color` / `--no-color` | auto | Force or disable ANSI colors (respects `NO_COLOR`, `FORCE_COLOR`, and TTY). |

### `ci-triage diff <BASELINE_LOG> <CURRENT_LOG>`

| Option | Default | Description |
| :--- | :--- | :--- |
| `--format {text,json,markdown,html,gha,slack}` | `text` | Output format (`html` includes visual duration regression bars; `gha` emits annotations; `slack` emits Block Kit JSON). |
| `--top N` | `10` | Show Top N worst regressions (`0` = unlimited). |
| `--threshold SPEC` | `None` | Filter regressions by percentage and/or delta (e.g. `20%`, `2s`, `500ms`, `20%,2s`). |
| `--config PATH` | auto | Path to `.ci-triage.toml` or `pyproject.toml`. |
| `--kind {auto,step,test,all}` | `auto` | Filter by CI steps, individual test cases, or both. |
| `--fail-on-regression` | `false` | Exit with code `1` when regressions match `--threshold`. |
| `--color` / `--no-color` | auto | Force or disable ANSI colors. |

### Additional Subcommands

| Command | Usage | Key Options |
| :--- | :--- | :--- |
| `diff-failures` | `ci-triage diff-failures <BASE> <CURR>` | Classify PR failures into **New**, **Pre-existing**, and **Fixed** via SHA-256 fingerprints. `--format {text,json,markdown,html,gha}`, `--framework`, `--context`, `--config`, `--fail-on-new`. |
| `flaky` | `ci-triage flaky <LOG_1> <LOG_2> [...]` | Detect tests flipping pass/fail across 2+ logs or JUnit XML files. `--format {text,json,markdown,html,gha}`, `--top`, `--min-flips`, `--include-always-failing`, `--fail-on-flaky`, `--config`. |
| `batch` | `ci-triage batch <TARGETS...>` | Cluster identical failures across matrix log files, directories, or globs. `--format {text,json,markdown,html,junit,slack}`, `--framework`, `--max-failures`, `--context`, `--config`. |
| `record` | `ci-triage record [FILE]` | Analyze a log (or stdin) and persist run summary & fingerprints to local SQLite history. `--db` (default `.ci-triage/history.db`), `--branch`, `--commit`, `--framework`, `--config`. |
| `history` | `ci-triage history` | Query local SQLite CI run history, pass rate, and recurring failure hotspots. `--db`, `--limit` (default `20`), `--branch`, `--format {text,json,markdown,html}`. |
| `parsers` | `ci-triage parsers` | List all 21 built-in parsers, priorities, aliases, and loaded `[[custom_rules]]`. `--format {text,json}`, `--config`. |
| `init` | `ci-triage init` | Inspect the repo and scaffold a starter `.ci-triage.toml`. `--path` (default `.ci-triage.toml`), `--force`. |
| `completion` | `ci-triage completion {bash,zsh,fish}` | Print zero-dependency shell completion script for Bash, Zsh, or Fish. |

Quick snippets:

```bash
# Failure fingerprinting delta (fail CI only on newly introduced failures)
ci-triage diff-failures main.log pr.log --fail-on-new --format markdown

# Multi-run flaky test detection across chronological logs or JUnit XMLs
ci-triage flaky run1.xml run2.xml run3.xml run4.xml --min-flips 1 --fail-on-flaky

# Matrix batch failure clustering across a directory of CI logs
ci-triage batch logs/ --format html > matrix-report.html

# Local SQLite run history & recurring-failure analytics
ci-triage record build.log --branch main --commit "$(git rev-parse --short HEAD)"
ci-triage history --branch main --limit 20 --format html > history.html

# Parser discovery, starter config scaffolding, and shell completions
ci-triage parsers --format json
ci-triage init --path .ci-triage.toml
ci-triage completion zsh > ~/.zsh/completions/_ci-triage
```

### Exit Codes

- `0`: `analyze` / `batch` found **no failures**; `diff` / `trend` / `diff-failures` / `flaky` completed cleanly (or found no matching regressions / new failures / flakes under `--fail-on-*`).
- `1`: `analyze` or `batch` detected **one or more failures**; `diff`/`trend --fail-on-regression`, `diff-failures --fail-on-new`, or `flaky --fail-on-flaky` triggered its failure gate.
- `2`: CLI usage error, invalid `--threshold` / `--framework`, missing/unreadable file, or unavailable/unauthenticated `gh` CLI.

---

## Performance Benchmarks

Measured on Apple Silicon / Python 3.12 via `python scripts/benchmark.py --quick` across all 21 registered parsers with realistic GitHub Actions noise (ISO timestamps, ANSI escapes, download progress bars, `\r` redraws):

| Workload | Lines | Median | Throughput | Budget |
| :--- | :---: | :---: | :---: | :---: |
| `analyze` (`pytest` noisy GHA log) | 3,792 | **11.9 ms** | 318k lines/s | < 300 ms |
| `analyze` (10k-line noisy failing log) | 10,000 | **28.6 ms** | 350k lines/s | < 500 ms |
| `diff` (paired 2 × 10k-line GHA logs) | 20,000 | **44.7 ms** | 447k lines/s | < 1,000 ms |
| `batch` (4 matrix logs) | 13,526 | **39.3 ms** | 344k lines/s | < 2,000 ms |

---

## Extending `ci-triage` with a New Framework Parser

`ci-triage` uses a priority-ordered `ParserRegistry` (`src/ci_triage/registry.py`). Adding support for a new tool (e.g. `go test`, `gradle`, `bazel`) takes three steps:

1. Create a subclass of `BaseParser` in `src/ci_triage/parsers/`:
   ```python
   from ci_triage.models import CleanedLog, FailureItem
   from ci_triage.parsers.base import BaseParser

   class GoTestParser(BaseParser):
       name = "gotest"
       aliases = ("go",)
       priority = 88

       def detect(self, log: CleanedLog) -> float:
           return 1.0 if any(l.text.startswith("--- FAIL: ") for l in log.lines) else 0.0

       def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
           ...
   ```
2. Register it in `create_default_registry()` inside `src/ci_triage/parsers/__init__.py`.
3. Add realistic noisy fixtures under `tests/fixtures/<framework>/` and unit tests under `tests/test_<framework>_parser.py`.

See [SPEC.md](SPEC.md) for the full JSON schema and formatting specification, and [PLAN.md](PLAN.md) for architecture details.

---

## License

MIT — see [LICENSE](LICENSE).
