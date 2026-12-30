# Changelog

All notable changes to `ci-triage` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- Holding formal `v1.0.0` release for maintainer final sign-off (see [`docs/V1_CHECKLIST.md`](docs/V1_CHECKLIST.md)).

## [0.9.2] - 2026-12-30

### Performance

- **2.5×–3.6× End-to-End Throughput Optimization** (zero behavioral changes, all 1,108 tests passing):
  - **Noise Cleaning Engine (`cleaner.py`)**: Whole-document trigger pre-checks, literal-`\x1b` fast-skip ANSI stripping, GHA timestamp token caching, split O(1) progress-bar branch guards, and local-binding hoisting reduced 10k-line `clean_log()` latency from **36.4 ms → 10.0 ms** (3.6× faster).
  - **All 21 Built-in Parsers (`parsers/*.py`)**: Added C-level lead-character/substring pre-guards across all remaining 18 parsers' `detect()` loops (joining `cpp` & `lint-ext`), cutting combined 21-parser 10k-line detection from **113.0 ms → 21.8 ms** (5.2× faster) and pushing 10k-line `analyze` to **~28.6 ms (~350k lines/s, 17.5× under the 500 ms budget)**.
  - **Core Diff / Flaky / Folding / Batch Engines (`timing.py`, `differ.py`, `flaky.py`, `folding.py`, `batch.py`)**: Added early `--kind` gating in `extract_timings` (19.7× faster on `kind="step"`), single-pass `detect_flaky_texts` (-45%), and O(1) pre-checks in `fold_context` (-41%) & `batch` dedupe.

### Quality, Security & CI Polish

- **ReDoS Hardening**: Tightened 5 regexes in `linter_parser.py`, `jvm_parser.py`, and `docker_parser.py` to strictly O(N) (< 1 ms on 10k-char adversarial inputs).
- **CLI Error Hardening (`cli.py`)**: Caught `sqlite3.DatabaseError` and `OSError` in `record`/`history` and `CodeOwners.discover()` (clean exit code `2` instead of unhandled tracebacks) and enforced consistent negative-value validation.
- **Zero-Finding Static AST Hygiene**: Audited all 62 source files in `src/ci_triage/**/*.py` and removed the last remaining unused import (`dotnet_parser.py`) and unused constants (`folding.py`, `flaky.py`).
- **Docs & CI Workflow Sync**: Synchronized `README.md` and `SPEC.md` CLI tables/examples with all 21 parsers and 9 formats, upgraded `.github/workflows/release.yml` to `actions/upload-artifact@v7` & `actions/download-artifact@v8` (eliminating Node.js 20 deprecation warnings), and added `hints`/`redact`/`slack` dogfood checks in `.github/workflows/ci.yml`.

## [0.9.1] - 2026-12-30

### Added

- **100% JSON Schema v1 Coverage (`schemas/history.v1.json`, `schemas/parsers.v1.json`)**: Completed Draft 2020-12 JSON Schema contracts across all 8 JSON-emitting commands (`analyze`, `diff`, `trend`, `diff-failures`, `flaky`, `batch`, `history`, `parsers`) with 56 schema & negative mutation tests (`tests/test_schemas_v9.py`).
- **100% HTML5 Report Parity (`ci-triage history --format html`, `src/ci_triage/formatters/html_history.py`)**: Self-contained, XSS-safe HTML5 history dashboard with KPI cards, inline pure-SVG pass/fail run strip, and searchable recurring-failure table.
- **Composite GitHub Action v0.9 (`action.yml`)**: Added `hints`, `redact`, `codeowners`, `chat-format`, and `chat-output` inputs plus `chat-payload-file` output with strict env-var wiring (zero `${{ inputs.* }}` shell interpolation, zero network calls) and `tests/test_action_v9.py`.
- **PEP 561 Typing Marker (`src/ci_triage/py.typed`) & Public API Contract Suite (`tests/test_packaging_and_api.py`)**: Ships `py.typed` in package data and verifies `pyproject.toml`, `ci_triage.__all__`, and `--help` across all 12 top-level commands + 3 `gha` subcommands.

### Security & Bug Fixes

- Fixed 4 P1 bugs + 1 P2 hardening finding uncovered by `tests/test_v090_fuzz_and_security.py`:
  1. `junit_xml_parser._to_int`: guarded against 5000-digit integer DoS (`int_max_str_digits`) and Unicode superscript digits (`"²"`) using `isascii() and isdigit() and len <= 9`.
  2. `junit_xml_parser._location_from_body`: replaced backtracking `_FILE_LINE_RE` with an O(N) non-backtracking token scanner and rejected `<!DOCTYPE` / `<!ENTITY` up front to block XXE & billion-laughs DTD amplification.
  3. `chat_fmt.format_analysis_discord`: enforced Discord Webhook's hard 6,000-char total embed limit across title, description, fields, and footer.
  4. `history.query_history`: replaced raw `file:{db_path}?mode=ro` string interpolation with `db_path.resolve().as_uri()` to prevent SQLite URI query/fragment injection and support paths containing `?` or `#`.
- **Performance**: Added C-level substring fast-paths to `CppBuildParser.detect()` and `LintExtParser.detect()`, reducing 10k-line non-matching scan latency by ~15% end-to-end (~71 ms / 140k lines/s) and stabilizing shared-runner CI benchmarks.

## [0.9.0] - 2026-12-30

### Added

- **Slack Block Kit & Discord Embed Payload Formatters (`--format slack`, `--format discord`, `src/ci_triage/formatters/chat_fmt.py`)**: Zero-network, deterministic webhook-ready JSON payloads for `analyze` (Slack & Discord), `diff` (Slack), and `batch` (Slack), wired into `cli.py`, `gha analyze`/`diff`, and `.ci-triage.toml` `VALID_FORMATS`.
- **Local SQLite Run History & Recurring-Failure Analytics (`src/ci_triage/history.py`, `ci-triage record`, `ci-triage history`)**: Zero-dependency `sqlite3` persistence (`.ci-triage/history.db`) tracking runs, failure occurrences, and recurring fingerprint hotspots across `text`, `json`, and `markdown` outputs.
- **Native JUnit XML Failure Parser (`junit`, aliases `junit-xml`, `xunit-xml`, priority 92)**: Directly triages `<testsuite>` / `<testcase>` `<failure>` and `<error>` elements (including nested suites) via `ci-triage analyze` and `batch`.
- **ShellCheck, Hadolint & Biome Parser (`lint-ext`, aliases `shellcheck`, `biome`, `hadolint`, priority 80)**: Extracts ShellCheck (TTY & GCC), Hadolint (Dockerfile lint), and Biome diagnostics with strict sub-framework alias scoping, bringing the built-in registry to **21 parsers**.
- **Pre-1.0 Documentation Suite (`docs/ARCHITECTURE.md`, `docs/PARSERS.md`, `docs/V1_CHECKLIST.md`)**: Complete architecture overview, 21-parser reference & contributor guide, and maintainer `v1.0.0` sign-off checklist.

### Security & Quality

- Completed `v0.8.0` adversarial security, ReDoS, bomb/traversal, and redaction audit (`tests/test_v080_fuzz_and_security.py`, 41 tests): verified zero P0/P1 issues across `io_utils.py`, `codeowners.py`, `redact.py`, `e2e_web_parser.py`, and `platform_ci_ext.py`.

## [0.8.0] - 2026-12-30

### Added

- **Transparent Compressed & ZIP Archive Ingestion (`src/ci_triage/io_utils.py`)**: `analyze`, `diff`, `trend`, `diff-failures`, `flaky`, and `batch` transparently read `.gz`, `.bz2`, and `.xz` logs (magic-byte detected), and `batch` extracts `.zip` CI artifact bundles with streaming decompression-bomb limits and path-traversal protection.
- **Deterministic `CODEOWNERS` Routing (`src/ci_triage/codeowners.py`, `analyze --codeowners`)**: Routes failures to owning teams using GitHub `CODEOWNERS` last-match-wins semantics with non-backtracking linear globs.
- **Secret & PII Log Redaction (`src/ci_triage/redact.py`, `analyze --redact`)**: Redacts GitHub/AWS/Slack/PyPI/npm/Stripe/OpenAI tokens, HTTP `Authorization` headers, embedded URL credentials, PEM private keys, and sensitive `KEY=VALUE` assignments while keeping tracebacks and hashes intact.
- **Playwright & Cypress E2E Parser (`e2e-web`, aliases `playwright`, `cypress`)**: Extracts Playwright and Cypress test failures with strict sub-framework alias scoping and 3,200+ line realistic fixtures.
- **Extended Multi-CI Platforms (`src/ci_triage/platform_ci_ext.py`)**: Added native Jenkins Pipeline (`[Pipeline] { (...)`, `[ISO_TS]`/`HH:MM:SS`) and TeamCity (`##teamcity[blockOpened/blockClosed/testSuite*]`) marker & timestamp parsing in `cleaner.py`.

### Security & Quality

- Fixed 3 P0/P1 issues uncovered by `tests/test_v070_fuzz_and_security.py`: O(N²) ReDoS in `hints.py` (5 rules), unbounded `\d+` 4300-digit integer DoS in `py_static_parser.py` & `infra_parser.py`, and uncaught `RecursionError` in `infra_parser._extract_ansible_msg`.

## [0.7.0] - 2026-12-30

### Added

- **Deterministic Remediation Hints (`src/ci_triage/hints.py`, `analyze --hints`)**: Zero-LLM classification across 12 failure categories (`oom_kill`, `disk_space`, `timeout`, `network`, `auth_secrets`, `docker_cache`, `permission`, `dependency`, `syntax_error`, `linker`, `type_error`, `assertion`) with actionable remediation suggestions.
- **Developer Experience Subcommands**:
  - `ci-triage parsers [--format text|json]` to inspect all 18 registered parsers, priorities, aliases, and loaded custom rules.
  - `ci-triage init [--path .ci-triage.toml] [--force]` repo-aware configuration scaffolder detecting 16 project ecosystems.
  - `ci-triage completion bash|zsh|fish` zero-dependency shell completion generator (`bash -n` and `zsh -n` verified).
- **Python Static & Cloud-Native Infra Parsers**:
  - **Python Static Analysis** (`py-static`, aliases `mypy`, `pyright`, `basedpyright`, `flake8`) with note capture and warning filtering.
  - **Cloud-Native Infra** (`infra`, aliases `ansible`, `helm`, `kubectl`, `k8s`) for Ansible task/unreachable/YAML errors, Helm template/parse/upgrade failures, and kubectl server/validation errors.

### Security & Quality

- Eliminated 5 P0/P1 ReDoS backtracking patterns in `elixir_dart_parser.py` and `cpp_parser.py` uncovered by adversarial fuzz auditing (`tests/test_v060_fuzz_and_security.py`), verified GHA workflow-command injection immunity across all 4 `--format gha` renderers, and verified JUnit XML control-char sanitization.

## [0.6.0] - 2026-12-30

### Added

- **GitHub Actions Native Workflow Annotations (`--format gha`)**: Emit spec-compliant `::error`, `::warning`, and `::notice` commands across `analyze`, `diff`, `diff-failures`, `flaky`, and `gha *` for zero-token inline PR diff annotations.
- **JUnit XML Export (`--format junit`) & `batch` JSON Schema**: Export `analyze` and `batch` reports as XML 1.0–sanitized JUnit XML (`schemas/batch.v1.json` added alongside `schemas/*.v1.json`) for native ingestion in Jenkins, GitLab CI, Azure DevOps, CircleCI, and Buildkite.
- **100% Interactive HTML5 Parity**: Added XSS-safe HTML5 reports (`--format html`) for `trend` (with inline pure-SVG sparklines) and `batch` (matrix job grid + searchable failure cluster cards).
- **New Systems & Backend/Mobile Parsers**:
  - **C/C++ / CMake / CTest** (`cpp`, aliases `gcc`, `clang`, `msvc`, `cmake`, `ctest`, `ninja`) for GCC/Clang/MSVC compiler & linker diagnostics, CMake errors, and CTest summaries.
  - **Elixir & Dart/Flutter** (`elixir-dart`, aliases `elixir`, `exunit`, `mix`, `dart`, `flutter`) with strict sub-framework alias scoping for ExUnit, `mix` compile errors, `dart analyze`, and `flutter test`.
- **Composite GitHub Action v0.6 (`action.yml`)**: Added `emit-annotations`, `junit-output` (`junit-file` output), `targets`, and full support for `batch`, `diff-failures`, and `flaky` modes with zero shell-interpolation security tests.
- **Reproducible Benchmark CLI (`scripts/benchmark.py`)**: Zero-dependency benchmark suite across 17 real and synthetic workloads (10k/50k logs, diff, diff-failures, flaky, matrix batch) outputting Markdown/JSON/text tables.

### Quality & Performance

- Added all-14-parser uniform ReDoS torture, dirty-input fuzzing, and 15-ecosystem passing-log false-positive audit (`tests/test_v050_fuzz_and_bench.py`) and shared `ParserRegistry` reuse in `analyze_batch`.

## [0.5.0] - 2026-12-30

### Added

- **Formal JSON Schema Draft 2020-12 contracts (`schemas/*.v1.json`)**: Published machine-readable schemas for `analyze`, `diff`, `trend`, `diff-failures`, and `flaky` JSON outputs, verified by a zero-dependency stdlib schema validator test suite.
- **Multi-log batch triage (`ci-triage batch`)**: Discover log files across directories and globs and collapse identical failures occurring across matrix jobs into unified clusters via deterministic SHA-256 fingerprinting.
- **New enterprise framework parsers**:
  - **Bazel** (`bazel`, aliases `bazelisk`, `bzl`) for Starlark/BUILD/compile errors and failed test targets (`--test_output=errors`).
  - **PHPUnit & RSpec** (`php-ruby`, aliases `phpunit`, `rspec`, `php`, `ruby`) for PHPUnit failures/errors and RSpec failure/example blocks with strict sub-framework alias scoping.
- **Interactive HTML5 reports for `diff-failures` and `flaky`**: Self-contained, dark/light, XSS-safe `--format html` output for `diff-failures`, `flaky`, and `gha flaky` with KPI cards, search/filter controls, fingerprint chips, and pass/flip-rate history bars.
- **Open-source community health files**: Added `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, structured GitHub Issue forms (`bug_report.yml`, `new_parser.yml`), and a Pull Request template.
- **Opt-in PyPI Trusted Publishing (OIDC)**: Added an opt-in `publish-pypi` job to `.github/workflows/release.yml` gated by repository variable `ENABLE_PYPI_PUBLISH == 'true'`.

### Security & Quality

- Eliminated 5 ReDoS quadratic/cubic backtracking vulnerabilities uncovered by adversarial fuzzing (`cleaner.py` progress-bar blocks, `flaky.py` pytest/cargo/JS outcome matchers), reduced nested group end-line tracking from $O(D \times L)$ to $O(1)$, widened Buildkite/bracketed timestamp pre-guards, and hardened `pr_comment.wrap_sticky_body` against duplicate leading markers.
- Added comprehensive fuzzing & stress suite (`tests/test_v040_fuzz_and_perf.py`): ReDoS latency guards (<100 ms), UTF-16 BOM / NUL / corrupt XML fuzzing, 50,000-line linear scaling benchmarks, and AST zero-third-party-runtime-dependency enforcement across all `src/ci_triage/**/*.py`.

## [0.4.0] - 2026-12-30

### Added

- **Failure fingerprinting & PR failure diff (`ci-triage diff-failures`)**: Compute deterministic SHA-256 failure fingerprints to classify build failures into **New**, **Pre-existing**, and **Fixed**, with `--fail-on-new` gating.
- **Flaky test stability detector (`ci-triage flaky`, `ci-triage gha flaky`)**: Detect tests oscillating between pass and fail across chronological logs or JUnit XML runs with flip rates and compact history strips (`✓✗✓✗`).
- **Multi-CI platform support**: Native log section, group, and timestamp extraction for **GitLab CI** (`section_start`/`section_end`), **Buildkite** (`---`/`+++`/`_bk;t=`), and **Azure Pipelines** (`##[section]`).
- **Reusable GitHub Action enhancements (`action.yml`)**: Added sticky Pull Request comment upsert (`post-pr-comment`, `comment-tag`, `github-token`) and direct GitHub Code Scanning SARIF upload (`upload-sarif`).

## [0.3.1] - 2026-12-30

### Fixed

- Prevented double-counting nested GitHub Actions log groups in total step duration calculations.
- Enforced strict framework alias scoping in parser registry lookups and removed an unused dead regular expression.

### Changed

- Added CI dogfooding of the local composite `action.yml` (`markdown`, `sarif`, and `diff` modes) and upgraded GitHub Actions workflow steps to `actions/checkout@v6` and `actions/setup-python@v6`.

## [0.3.0] - 2026-12-30

### Added

- **New framework parsers**:
  - `.NET` / MSBuild (`dotnet`, alias `msbuild`) for Roslyn compiler diagnostics and xUnit/NUnit/MSTest failures.
  - `Terraform` / `OpenTofu` (`terraform`, aliases `tf`, `tofu`) for box-drawn and classic HCL diagnostics.
  - `Swift` / `xcodebuild` (`swift`, alias `xcodebuild`) for `swiftc` errors, XCTest, and Swift Testing failures.
- **SARIF 2.1.0 & interactive HTML5 formatters**: Added `--format sarif` for GitHub Code Scanning integration and self-contained `--format html` reports for `analyze` and `diff`.
- **Configuration & custom rules**: Added zero-dependency `.ci-triage.toml` and `[tool.ci-triage]` discovery (via stdlib `tomllib`), `ignore_patterns` suppression, and regex-based `[[custom_rules]]`.
- **Reusable Composite GitHub Action (`action.yml`)**: Drop-in GitHub Action supporting `analyze` and `diff` modes with `$GITHUB_STEP_SUMMARY` integration.

### Fixed

- Hardened parsers against ReDoS backtracking, Windows `C:\...` file paths, passing-log false positives, and parser auto-detection hot paths.
- Hardened log cleaner, JUnit XML parser, zero-baseline duration diffs, Markdown code fence escaping, and `gh` CLI argument validation.
- Adopted PEP 639 license metadata in `pyproject.toml`.

## [0.2.0] - 2026-12-29

### Added

- **New framework parsers**:
  - **Go** (`go`, alias `gotest`) for `go test` failures/subtests, panics, `go build`, and `go vet` errors plus Go test timings.
  - **Linters** (`ruff`, `eslint`) for Ruff concise/full diagnostics and ESLint stylish/compact errors.
  - **JVM** (`gradle`, `maven`) for Kotlin/Java compiler errors, Gradle JUnit, and Maven Surefire failures.
- **JUnit XML timing diff & Top Improvements**: Added zero-dependency JUnit XML duration ingestion (`xml.etree.ElementTree`) and fastest speedup reporting to `ci-triage diff`.
- **Multi-run duration trends (`ci-triage trend`)**: Track creeping step/test duration slowdowns across multiple runs with Unicode sparklines (`▁▂▄█`).
- **Live GitHub Actions integration (`ci-triage gha`)**: Added `ci-triage gha analyze` and `ci-triage gha diff` delegating authentication and log retrieval to the local `gh` CLI.
- **Automated release workflow**: Added `.github/workflows/release.yml` for tag-triggered builds and GitHub Releases.

## [0.1.0] - 2026-12-29

### Added

- Initial release of `ci-triage`: deterministic, zero-dependency CLI (Python 3.11+ standard library only).
- Single-pass CI log noise cleaning engine stripping ANSI/OSC/CSI escapes, resolving `\r` progress redraws, parsing GitHub Actions timestamps/groups, and filtering download/spinner spam.
- Built-in root-cause parsers for `pytest`, `tsc`, `jest`/`vitest`, `cargo`/`rustc`, `docker` BuildKit, and `generic` fallback, with periodic stack folding and root-cause deduplication.
- `ci-triage analyze` and `ci-triage diff` subcommands supporting `text`, `json` (`schema_version: "1.0"`), and `markdown` outputs, deterministic exit codes (`0`/`1`/`2`), and 10,000-line latency benchmarks (< 500 ms).

[Unreleased]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Seeleelysiahua/ci-triage/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Seeleelysiahua/ci-triage/releases/tag/v0.1.0
