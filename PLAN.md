# `ci-triage` Architecture & Implementation Plan (`PLAN.md`)

---

## 1. Architecture Overview

`ci-triage` uses a clean, pipeline-oriented architecture built strictly on the Python 3.11+ standard library:

```text
Raw Log (File / Stdin Bytes)
        │
        ▼
┌──────────────────────────────┐
│  1. Cleaning Engine          │  cleaner.py
│  - UTF-8 safe decode         │  Single-pass normalization:
│  - ANSI & \r strip           │  Produces CleanedLog(lines, groups,
│  - GHA timestamps & groups   │  commands, annotations, stats)
│  - Progress bar filtering    │
└──────────────┬───────────────┘
               │
       ┌───────┴────────────────────────┐
       ▼                                ▼
┌─────────────────────────┐    ┌──────────────────────────┐
│  2A. Analyze Pipeline   │    │  2B. Diff Pipeline       │
│  analyzer.py            │    │  timing.py + differ.py   │
│  - ParserRegistry       │    │  - Extract GHA group &   │
│    (confidence scoring) │    │    test-case durations   │
│  - Specialized Parsers  │    │  - Normalized alignment  │
│    (pytest, tsc, jest,  │    │  - Delta & % regression  │
│     go, cargo, ruff,    │    │  - Threshold filtering   │
│     eslint, docker,     │    │  - Added / Removed items │
│     dotnet, gradle,     │    └────────────┬─────────────┘
│     maven, terraform,   │                 │
│     swift, custom)      │                 │
│  - Generic Fallback     │                 │
│  - Config Ignore Filter │                 │
│    (.ci-triage.toml)    │                 │
│  - Stack Folding &      │                 │
│    Root-Cause Dedupe    │                 │
│    (folding.py)         │                 │
└───────────┬─────────────┘                 │
            └───────────────┬───────────────┘
                            ▼
             ┌──────────────────────────────┐
             │  3. Output Formatters        │  formatters/
             │  - text.py (ANSI / plain)    │
             │  - json_fmt.py (v1.0 schema) │
             │  - markdown.py (PR-ready)    │
             │  - sarif.py (SARIF 2.1.0)    │
             │  - html_fmt.py (HTML5)       │
             └──────────────────────────────┘
```

### Key Design Decisions

1. **Single-Pass Metadata-Preserving Cleaner (`cleaner.py`)**:
   - Strips visual noise (ANSI codes, progress bars, `\r` overwrites, GHA timestamps) while retaining structured metadata (`raw_line_no`, `timestamp`, `group`, `annotation`) on every kept `LogLine`.
   - Uses cheap character/substring guards (`"\x1b" in line`, `"\r" in line`, `"##[" in line`) before invoking pre-compiled regular expressions, ensuring 10,000-line logs process well under the 500 ms budget.

2. **Extensible Parser Registry (`registry.py`, `parsers/base.py`)**:
   - New framework parsers only need to subclass `BaseParser`, implement `detect(log) -> float` and `parse(log) -> list[FailureItem]`, and register via `ParserRegistry.register(...)`.
   - `analyze()` evaluates parsers in priority order, runs high-confidence specialized parsers (allowing multi-framework logs to surface all distinct failures), and falls back to `GenericParser` only when specialized parsers find nothing despite failure indicators.

3. **Deterministic Stack Folding & Deduplication (`folding.py`)**:
   - **Cycle Folding**: Detects repeated single frames and periodic frame cycles (length 1–4, e.g., recursion or middleware loops) and collapses them to `... (N repeated frames folded) ...`.
   - **Library Frame Collapsing**: Collapses runs of noisy third-party/runtime frames (`site-packages`, `node_modules`, `/usr/lib/python`, `internal/modules`) while preserving entry frames and user code frames.
   - **Root-Cause Deduplication**: Merges duplicate failures sharing the same `(framework, location, error_type, normalized_message)`, tracking `occurrences` and `related_targets` so parametrized test storms fit on one screen.

4. **Duration Extraction & Alignment (`timing.py`, `differ.py`)**:
   - Extracts step durations from GitHub Actions `##[group]` timestamp spans as well as framework-native timings (`pytest` durations, `jest`/`vitest` test timings, `cargo test`, `docker` BuildKit `DONE x.xs`).
   - Aligns baseline and current entries using normalized keys (handling step reordering and duplicate step names via occurrence indexing), computing absolute (`delta_ms`) and relative (`pct_change`) regressions plus `added` and `removed` entries.

---

## 2. Package Layout

```text
ci-triage/
├── SPEC.md
├── PLAN.md
├── README.md
├── action.yml
├── pyproject.toml
├── .github/workflows/
│   ├── ci.yml
│   └── release.yml
├── src/ci_triage/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── config.py
│   ├── models.py
│   ├── cleaner.py
│   ├── folding.py
│   ├── registry.py
│   ├── analyzer.py
│   ├── timing.py
│   ├── differ.py
│   ├── trend.py
│   ├── gha.py
│   ├── parsers/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── pytest_parser.py
│   │   ├── tsc_parser.py
│   │   ├── custom_parser.py
│   │   ├── jest_parser.py
│   │   ├── go_parser.py
│   │   ├── cargo_parser.py
│   │   ├── linter_parser.py
│   │   ├── docker_parser.py
│   │   ├── dotnet_parser.py
│   │   ├── jvm_parser.py
│   │   ├── terraform_parser.py
│   │   ├── swift_parser.py
│   │   └── generic_parser.py
│   └── formatters/
│       ├── __init__.py
│       ├── text.py
│       ├── json_fmt.py
│       ├── markdown.py
│       ├── sarif.py
│       └── html_fmt.py
└── tests/
    ├── fixtures/
    │   ├── pytest/
    │   ├── tsc/
    │   ├── jest/
    │   ├── go/
    │   ├── cargo/
    │   ├── linter/
    │   ├── docker/
    │   ├── dotnet/
    │   ├── jvm/
    │   ├── terraform/
    │   ├── swift/
    │   ├── generic/
    │   └── diff/
    └── test_*.py
```

---

## 3. Three-Phase Execution Plan

### Phase 1: Project Skeleton, Cleaning Engine & First Parsers (`pytest` + `tsc`)
- [x] Author `SPEC.md` and `PLAN.md`
- [x] Scaffold `pyproject.toml` (`ci-triage` console script, zero runtime deps, `pytest` dev extra) and `src/ci_triage/` package structure
- [x] Implement core data models (`models.py`)
- [x] Implement high-speed log noise cleaning engine (`cleaner.py`)
- [x] Implement stack folding, frame collapsing, and failure deduplication (`folding.py`)
- [x] Implement extensible parser registry (`registry.py`, `parsers/base.py`) and `analyze` orchestration (`analyzer.py`)
- [x] Implement `pytest` parser (`parsers/pytest_parser.py`) supporting test failures, collection errors, short summary, and deep/recursive tracebacks
- [x] Implement `tsc` parser (`parsers/tsc_parser.py`) supporting both default `file(line,col)` and `--pretty` `file:line:col` formats, elaboration trees, and global config errors
- [x] Implement baseline `text`, `json`, and `markdown` formatters and `cli.py` (`analyze` subcommand + exit codes)
- [x] Build realistic dirty fixtures for `pytest` (2 logs, 3,000+ noise lines, ANSI, GHA timestamps, multi-error & recursive stack), `tsc` (2 logs, 3,000+ noise lines, ANSI, GHA timestamps, pretty & standard formats), plus a clean passing log
- [x] Write comprehensive unit & CLI tests for cleaner, folding, `pytest`, `tsc`, and `analyze` CLI; install editable package and verify `pytest` passes 100%

### Phase 2: Full Framework Coverage, `diff` Engine & Performance Benchmarks
- [x] Implement `jest` / `vitest` parser (`parsers/jest_parser.py`)
- [x] Implement `cargo` parser (`parsers/cargo_parser.py`) for `rustc` compiler errors and `cargo test` panics/failures
- [x] Implement `docker build` parser (`parsers/docker_parser.py`) for BuildKit stage failures
- [x] Implement `generic` fallback parser (`parsers/generic_parser.py`)
- [x] Implement duration extraction engine (`timing.py`) and regression diff engine (`differ.py`) with `--threshold`, Top N ranking, and added/removed step tracking
- [x] Wire `ci-triage diff` into `cli.py` and extend `text`, `json`, and `markdown` formatters for `diff` reports
- [x] Build remaining realistic dirty fixtures: `jest/vitest` (2+), `cargo` (2+), `docker` (2+), `generic` failure (1+), and paired `diff` fixtures (2+ pairs with step reordering, added/removed steps, bottlenecks, GHA timestamps)
- [x] Add 10,000-line noisy log performance benchmark test (< 500 ms assertion), malformed UTF-8 / truncated log robustness tests, and full exit-code verification tests; verify `pytest` passes 100%

### Phase 3: Polish, Stdin End-to-End Verification & Open-Source Release Readiness
- [x] Polish terminal `text` formatting (layout density, ANSI color hierarchy, `NO_COLOR`/TTY handling) and verify GitHub PR `markdown` + `json` outputs
- [x] End-to-end verification of `stdin` piping (`cat ... | ci-triage analyze`), file arguments, and `diff` CLI workflows
- [x] Write comprehensive `README.md` with real terminal output examples, Markdown PR comment preview, architecture guide, and extension instructions for adding new parsers
- [x] Configure GitHub Actions workflow `.github/workflows/ci.yml` (Python 3.11 / 3.12 / 3.13 matrix, `pytest`, CLI smoke checks)
- [x] Run full test suite & performance checks and update final `PLAN.md` checkboxes

### v0.2.0 Iteration: Extended Ecosystem Parsers, JUnit/Trend Diffing, Live GHA Triage & Release Automation
- [x] Build wheel/sdist and publish formal GitHub Release for `v0.1.0`
- [x] Update `SPEC.md` and `PLAN.md` with `v0.2.0` roadmap
- [x] Add `go` (`go test` + `go build`) parser, Go test duration extraction, noisy fixtures, and tests
- [x] Add `linter` (`ruff` + `eslint`) parser with noisy fixtures and tests
- [x] Add `jvm` (`gradle` + `maven`) parser with noisy fixtures and tests
- [x] Enhance `diff` engine: JUnit XML timing import (`xml.etree.ElementTree`) and Top Improvements reporting across `text`/`json`/`markdown`
- [x] Add `ci-triage trend <LOG_1> <LOG_2> [...]` multi-run duration trend subcommand with sparklines and formatters
- [x] Add `ci-triage gha` subcommand (`gha analyze` & `gha diff`) delegating to authenticated `gh` CLI with full offline unit tests
- [x] Add automated `.github/workflows/release.yml` workflow, bump version to `0.2.0`, modernize `pyproject.toml` keywords, update `README.md`, verify live CI, and release `v0.2.0`

### v0.3.0 Swarm Milestone: Enterprise Parsers, SARIF/HTML Reporting, Config & Custom Rules, Composite Action & Security Hardening
- [x] Add `dotnet` (`msbuild`, `csharp`, `xunit`, `nunit`), `terraform` (`tf`, `tofu`, `opentofu`), and `swift` (`xcodebuild`, `xctest`) parsers with realistic 3,000+ line noisy GHA fixtures and unit tests
- [x] Add SARIF 2.1.0 formatter (`--format sarif`) for GitHub Code Scanning (`upload-sarif`) and zero-dependency self-contained HTML5 formatter (`--format html`) for `analyze` and `diff`
- [x] Add zero-dependency TOML config loader (`src/ci_triage/config.py`, `tomllib`) supporting `.ci-triage.toml` & `[tool.ci-triage]`, `ignore_patterns`, `[[custom_rules]]` (`CustomRulesParser`), and `--config` CLI integration
- [x] Add reusable Composite GitHub Action (`action.yml`) for `uses: Seeleelysiahua/ci-triage@v0.3.0` supporting `analyze` and `diff` modes, `$GITHUB_STEP_SUMMARY`, and report outputs
- [x] Complete Pass 1 security/performance hardening across parsers and core engine (eliminate exponential/polynomial ReDoS risks, Windows `C:\...` path support, passing-log false-positive suppression, nested JUnit `<testsuite>` extraction, zero-baseline regression detection, dynamic Markdown code fences, `gh` CLI timeout & flag-injection guards)
- [x] Modernize `pyproject.toml` to PEP 639 (`license = "MIT"`, `license-files = ["LICENSE"]`, `setuptools>=77.0`), bump version to `0.3.0`, expand `tests/test_e2e_cli.py`, and update `SPEC.md`, `PLAN.md`, and `README.md`

### v0.3.1 & v0.4.0 Iteration: Multi-CI Platforms, Failure Fingerprinting, Flaky Detector & Sticky PR Comments
- [x] `v0.3.1`: Fix nested `##[group]` total double-counting, strict sub-framework alias scoping, dead regex cleanup, Actions v6 upgrade, and live `dogfood-action` CI Job
- [x] `v0.4.0`: Deterministic failure fingerprinting & `ci-triage diff-failures` (`new` / `existing` / `fixed`, `--fail-on-new`)
- [x] `v0.4.0`: Flaky test stability engine (`ci-triage flaky` & `ci-triage gha flaky`) across JUnit XML and pytest/go/cargo/jest logs
- [x] `v0.4.0`: Multi-CI platform support in `cleaner.py` & `platform_ci.py` (GitLab CI, Buildkite, Azure Pipelines)
- [x] `v0.4.0`: Sticky PR comment management (`pr_comment.py`) & `post-pr-comment` + `upload-sarif` support in `action.yml`
- [x] `v0.4.0`: Wire CLI, verify 334+ tests + AST zero-dependency scan, open PR #6, and publish `v0.4.0`

### v0.5.0 Pre-1.0 Mega-Swarm Milestone: Formal JSON Schemas, Batch Matrix Triage, Bazel & PHP/Ruby Parsers, HTML5 v0.4 Reports, OSS Community & Fuzz Hardening
- [x] Publish formal Draft 2020-12 JSON Schema contracts (`schemas/{analyze,diff,trend,diff-failures,flaky}.v1.json`) with zero-dependency stdlib validator tests (`tests/test_json_schemas.py`)
- [x] Add multi-log matrix aggregator (`ci-triage batch <TARGETS...>`, `src/ci_triage/batch.py`) collapsing identical cross-job failures via deterministic SHA-256 fingerprints
- [x] Add `BazelParser` (`bazel`/`bazelisk`/`bzl`) and `PhpRubyParser` (`phpunit`/`rspec`/`php`/`ruby`) with strict alias scoping, Windows path support, and 3,200+ line realistic fixtures
- [x] Add interactive XSS-safe HTML5 reports (`--format html`) for `diff-failures`, `flaky`, and `gha flaky` (`src/ci_triage/formatters/html_reports_v4.py`)
- [x] Add open-source community health files (`CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, GitHub Issue Forms, PR template) and opt-in PyPI OIDC Trusted Publishing in `release.yml`
- [x] Complete adversarial fuzzing & ReDoS audit (`tests/test_v040_fuzz_and_perf.py`): patched 5 P0 ReDoS patterns in `cleaner.py`/`flaky.py` + 3 P1 fixes in `cleaner.py`/`pr_comment.py`, verified 50k-line scaling & AST zero-dependency enforcement across all `src/ci_triage/**/*.py`

### v0.6.0 Pre-1.0 Mega-Swarm Milestone: GHA Annotations, JUnit Export, 100% HTML5 Parity, C++/CMake & Elixir/Dart Parsers, Action v0.6 & Benchmarks
- [x] Add GitHub Actions workflow command annotations formatter (`--format gha`, `src/ci_triage/formatters/gha_annotations.py`) across `analyze`, `diff`, `diff-failures`, `flaky`, and `gha *`
- [x] Add XML 1.0–sanitized JUnit XML export (`--format junit`, `src/ci_triage/formatters/junit_fmt.py`) for `analyze` & `batch` plus Draft 2020-12 `schemas/batch.v1.json`
- [x] Complete 100% `--format html` parity with XSS-safe HTML5 reports for `trend` (inline pure-SVG sparklines) and `batch` (`src/ci_triage/formatters/html_reports_v6.py`)
- [x] Add native `CppBuildParser` (GCC/Clang/MSVC/Linker/CMake/CTest) and `ElixirDartParser` (ExUnit/`mix`/Dart/Flutter) with 3,200+ line realistic fixtures & strict alias scoping
- [x] Upgrade `action.yml` with `emit-annotations`, `junit-output`, `targets`, and `batch`/`diff-failures`/`flaky` modes with bash syntax & injection tests (`tests/test_action_v6.py`)
- [x] Add reproducible zero-dependency benchmark runner (`scripts/benchmark.py`) and all-parser ReDoS torture + passing-log false-positive audit (`tests/test_v050_fuzz_and_bench.py`)

### v0.7.0 Pre-1.0 Mega-Swarm Milestone: Remediation Hints, DX Subcommands (`parsers`/`init`/`completion`), Mypy/Pyright & Infra Parsers, Security Hardening
- [x] Add deterministic zero-LLM failure classification & remediation hints (`src/ci_triage/hints.py`, `analyze --hints`) across 12 root-cause categories
- [x] Add `ci-triage parsers`, repo-aware `ci-triage init`, and `ci-triage completion bash|zsh|fish` (`src/ci_triage/introspect.py`, `src/ci_triage/completions.py`)
- [x] Add `PyStaticParser` (`mypy`/`pyright`/`basedpyright`/`flake8`) and `InfraParser` (`ansible`/`helm`/`kubectl`/`k8s`) with 3,200+ line realistic fixtures & strict sub-framework alias scoping
- [x] Complete `v0.6.0` adversarial security & ReDoS audit (`tests/test_v060_fuzz_and_security.py`): eliminated 5 P0/P1 ReDoS regexes in `elixir_dart_parser.py` & `cpp_parser.py`, verified GHA workflow-command injection immunity and JUnit XML sanitization

### v0.8.0 Pre-1.0 Mega-Swarm Milestone: Compressed/ZIP Archives, CODEOWNERS Routing, Secret Redaction, Playwright/Cypress, Jenkins/TeamCity & Security Fixes
- [x] Add transparent `.gz`/`.bz2`/`.xz`/`.zip` log ingestion with decompression-bomb and path-traversal guards (`src/ci_triage/io_utils.py`, wired into `cli.py` and `batch.py`)
- [x] Add deterministic GitHub `CODEOWNERS` failure ownership routing (`src/ci_triage/codeowners.py`, `analyze --codeowners`)
- [x] Add zero-ReDoS secret & PII log redactor (`src/ci_triage/redact.py`, `analyze --redact`)
- [x] Add `E2EWebParser` (`playwright`/`cypress`) with 3,200+ line realistic fixtures & strict sub-framework alias scoping
- [x] Add Jenkins Pipeline & TeamCity service-message marker/timestamp support (`src/ci_triage/platform_ci_ext.py`, wired into `cleaner.py`)
- [x] Complete `v0.7.0` adversarial ReDoS & security audit (`tests/test_v070_fuzz_and_security.py`): fixed O(N²) ReDoS in `hints.py`, bounded `\d{1,9}` int-DoS in `py_static_parser.py` & `infra_parser.py`, and caught `RecursionError` in `infra_parser._extract_ansible_msg`

### v0.9.0 Pre-1.0 Release-Candidate Swarm Milestone: Chat Webhooks, SQLite History, JUnit/Lint-Ext Parsers, Docs Suite & Security Audit
- [x] Add zero-network Slack Block Kit & Discord Embed webhook payload formatters (`--format slack|discord`, `src/ci_triage/formatters/chat_fmt.py`) across `analyze`, `diff`, `batch`, and `gha`
- [x] Add local stdlib `sqlite3` run history & recurring-failure analytics (`src/ci_triage/history.py`, `ci-triage record` & `ci-triage history`)
- [x] Add native JUnit XML failure parser (`junit`, aliases `junit-xml`/`xunit-xml`) and extended linter parser (`lint-ext`, aliases `shellcheck`/`biome`/`hadolint`) bringing built-in coverage to 21 parsers
- [x] Add pre-1.0 documentation suite (`docs/ARCHITECTURE.md`, `docs/PARSERS.md`, `docs/V1_CHECKLIST.md`)
- [x] Complete `v0.8.0` adversarial fuzzing & security audit (`tests/test_v080_fuzz_and_security.py`, 41 tests, zero P0/P1 findings)

### v0.9.1 Pre-1.0 Release-Candidate Polish & Hardening Swarm Milestone
- [x] Complete `v0.9.0` adversarial security & ReDoS audit (`tests/test_v090_fuzz_and_security.py`): fixed 4 P1 issues (`junit_xml_parser` int-DoS/Unicode-digit crash, O(N) non-backtracking scanner + DTD rejection, `chat_fmt` Discord 6,000-char total embed cap, `history.query_history` SQLite `as_uri()` injection fix)
- [x] Complete 100% Draft 2020-12 JSON Schema coverage (`schemas/history.v1.json`, `schemas/parsers.v1.json`, 8 schemas total)
- [x] Complete 100% HTML5 report parity (`src/ci_triage/formatters/html_history.py`, `ci-triage history --format html`)
- [x] Upgrade Composite GitHub Action (`action.yml`) for `hints`/`redact`/`codeowners`/`chat-format`/`chat-output` with zero shell interpolation (`tests/test_action_v9.py`)
- [x] Add PEP 561 `src/ci_triage/py.typed` marker + public API & packaging contract suite (`tests/test_packaging_and_api.py`)

### v0.9.2 Pre-1.0 Pure Optimization & Polish Swarm Milestone (No New Features)
- [x] Optimize `cleaner.py` single-pass hot loop (10k-line `clean_log()` **36.4 ms → 10.0 ms**, 3.6× faster)
- [x] Optimize `detect()` hot loops across all 21 built-in parsers (combined 21-parser 10k-line detection **113.0 ms → 21.8 ms**, 10k-line `analyze` **~28.6 ms / 350k lines/s**) and harden 5 regexes to strictly O(N)
- [x] Optimize `timing.py`, `differ.py`, `flaky.py`, `folding.py`, `batch.py` hot paths and clear all AST static hygiene findings across all 62 source files
- [x] Harden `cli.py` SQLite/OSError/negative-value handling and sync `README.md`, `SPEC.md`, `ci.yml`, and `release.yml` (`upload-artifact@v7` / `download-artifact@v8`)
- [ ] Formal `v1.0.0` release (intentionally held pending maintainer final sign-off — see `docs/V1_CHECKLIST.md`)
