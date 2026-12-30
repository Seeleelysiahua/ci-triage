# `ci-triage` Parser Reference

`ci-triage` ships **21 built-in parsers** registered by `create_default_registry()` in [`src/ci_triage/parsers/__init__.py`](../src/ci_triage/parsers/__init__.py). Run `ci-triage parsers [--format text|json]` to list every registered parser, priority, alias, and any loaded `[[custom_rules]]`.

## 1. How Selection Works

1. Each non-fallback parser's `detect(log)` returns a confidence in `0.0..1.0`. Those at or above `0.25` are candidates.
2. Candidates run ordered by **confidence (desc), priority (desc), name**. Every parser that yields failures contributes, so multi-step logs can report several frameworks.
3. `generic` (priority `10`, `is_fallback = True`) runs only when no specialised parser found failures and either nothing matched or the log has an explicit global failure (`##[error]`, non-zero exit code).
4. `--framework <name-or-alias>` (default `auto`) bypasses detection. Lookup is case-insensitive over canonical names and aliases.

## 2. Built-in Parsers

Sorted by priority. The *Emitted frameworks* column is the value of `FailureItem.framework` in JSON, SARIF and fingerprints. It can differ from the parser name.

| Name | Aliases | Priority | Emitted frameworks | Key patterns |
| :--- | :--- | :---: | :--- | :--- |
| `pytest` | none | 100 | `pytest` | `test session starts`, `=== FAILURES ===`, `=== ERRORS ===`, `short test summary info`, `FAILED path::test` |
| `tsc` | none | 95 | `tsc` | `error TS\d{4}:`, `Found N errors in N files` |
| `junit` | `junit-xml`, `xunit-xml` | 92 | `junit` | Whole-document XML with `<testsuite>`/`<testcase>`; `<failure>` and `<error>` children. Confidence `0.98`. |
| `jest` | `vitest` | 90 | `jest`, `vitest` | `FAIL path`, `● Suite › test`, `expect(received)`, Vitest `FAIL` summaries |
| `go` | `gotest`, `golang` | 88 | `go` | `--- FAIL: TestX`, `FAIL<TAB>module/pkg`, `file.go:line:col:`, panics |
| `cargo` | none | 85 | `cargo` | `error[E0000]:`, `--> path:line:col`, `test ... FAILED`, `failures:` |
| `linter` | `ruff`, `eslint` | 82 | `ruff`, `eslint` | Ruff rule codes (`F401`, `E501`...), ESLint stylish `line:col error ... rule`, `✖ N problems` |
| `py-static` | `mypy`, `pyright`, `basedpyright`, `flake8` | 81 | `mypy`, `pyright`, `flake8` | `file.py:L:C: error: ... [code]`, Pyright `file.py:L:C - error: ... (rule)`, Flake8 `E501`. mypy `note:` lines kept as context. |
| `docker` | `buildkit`, `docker-build` | 80 | `docker` | `#N ERROR:`, `> [stage N/M] ...`, `process "/bin/sh -c ..." did not complete successfully` |
| `lint-ext` | `shellcheck`, `biome`, `hadolint` | 80 | `shellcheck`, `biome`, `hadolint` | ShellCheck `In x.sh line N:` plus `SC2086 (error)` or GCC `x.sh:N:C: error: ... [SC2086]`; Hadolint `Dockerfile:N DL3008 error:`; Biome `file:L:C lint/... ━━━` plus `×` message |
| `dotnet` | `msbuild`, `csharp`, `xunit`, `nunit` | 79 | `dotnet` | `file(line,col): error CS/MSB/NU....`, `Failed Namespace.Class.Test`, `[xUnit.net ...] [FAIL]` |
| `jvm` | `gradle`, `maven`, `mvn` | 78 | `gradle`, `maven` | `Execution failed for task`, `* What went wrong:`, `[ERROR] COMPILATION ERROR`, `Failed to execute goal`, Surefire/JUnit failures |
| `terraform` | `tf`, `tofu`, `opentofu` | 76 | `terraform` | Box-drawn `╷ │ Error: ... ╵` and classic `Error: ...` blocks, `on x.tf line N` |
| `swift` | `xcodebuild`, `xctest` | 75 | `swift` | `file.swift:L:C: error:`, XCTest `-[Suite test] :`, Swift Testing `✘ Test ... recorded an issue` |
| `e2e-web` | `playwright`, `cypress` | 49 | `playwright`, `cypress` | Playwright `1) [browser] › file:L:C › title`; Cypress failing spec with `at Context.eval (cypress/e2e/...)` |
| `cpp` | `gcc`, `clang`, `msvc`, `cmake`, `ctest`, `ninja` | 48 | `cpp` | `file:L:C: error:`, MSVC `file(L,C): error Cxxxx`/`LNKxxxx`, `CMake Error at`, `The following tests FAILED:`, `undefined reference` |
| `php-ruby` | `phpunit`, `rspec`, `php`, `ruby` | 47 | `phpunit`, `rspec` | `There were N failures:`, `FAILURES!`; RSpec `Failures:`, `Failure/Error:`, `Failed examples:` |
| `bazel` | `bazelisk`, `bzl` | 46 | `bazel` | `ERROR: file:L:C: ...`, `Target //pkg:t failed to build`, `FAIL: //pkg:t`, `Executed N out of M tests` |
| `elixir-dart` | `elixir`, `exunit`, `mix`, `dart`, `flutter` | 45 | `elixir`, `dart` | ExUnit `1) test ... (Mod)`, `== Compilation error in file ==`, Dart `MM:SS +N -M:`, `dart analyze` `error •` |
| `infra` | `ansible`, `helm`, `kubectl`, `k8s` | 44 | `ansible`, `helm`, `kubectl` | `fatal: [host]: FAILED!`, `UNREACHABLE!`, Helm `Error: template:` and `UPGRADE FAILED`, `Error from server (...)` |
| `generic` | none | 10 | `generic` | Fallback: `##[error]`, `exit code`, `ERROR:`, `FATAL:`, `Exception`, `make: ***` |

Alias scoping is strict. `--framework mypy` selects `py-static` but only emits mypy items, and likewise for `playwright`, `cypress`, `elixir`, `dart`, and so on.

> [!NOTE]
> `custom` (alias `custom-rules`, priority `92`) is **not** one of the 21. `analyzer.py` registers `CustomRulesParser` per run, only when `[[custom_rules]]` are configured. It emits `framework = "custom:<rule name>"`. On a priority tie, the registry sorts by name, so `custom` precedes `junit`.

## 3. Custom Rules (`[[custom_rules]]`)

Use custom rules for proprietary or internal tools. No Python is required. Rules go in `./.ci-triage.toml` or under `[tool.ci-triage]` in `pyproject.toml`, or in a file passed with `--config`.

```toml
[[custom_rules]]
name = "acme-build"
pattern = '^ACME-BUILD (?P<code>E\d{4}) (?P<file>[^:\s]+):(?P<line>\d{1,9}):(?P<col>\d{1,9}) (?P<msg>.+)$'
error_type = "AcmeBuildError"
```

| Key | Required | Default | Meaning |
| :--- | :---: | :--- | :--- |
| `name` | yes | none | Non-empty string. Becomes `framework = "custom:<name>"`. |
| `pattern` | yes | none | Python regex, validated at load time. An invalid regex is a config error (exit `2`). |
| `error_type` | no | `CustomError` | Value of `FailureItem.error_type`. |
| `file_group`, `line_group`, `col_group`, `message_group`, `code_group` | no | `file`, `line`, `col`, `msg`, `code` | Named capture groups to read. Line and column must be digits. If `msg` is missing, the whole line is used. |

Behaviour:

- Keys accept `snake_case` or `kebab-case`, and `custom-rules` is accepted as the table name.
- The first matching rule per line wins. Indented continuation lines become folded context.
- Detection confidence is `0.95` on any match, so custom rules run alongside built-ins.
- Write O(N) patterns: avoid nested quantifiers, and bound integer captures with `\d{1,9}`. Config regexes run on untrusted logs, so a pathological pattern is the author's responsibility.
- `ignore_patterns` (a list of regexes) is separate. It drops any failure whose target, message or location matches, before deduplication and exit-code evaluation.

`ci-triage init` scaffolds a starter `.ci-triage.toml` for the ecosystems it detects in your repo.

## 4. Contributing a New `BaseParser`

See also [`CONTRIBUTING.md`](../CONTRIBUTING.md) and the `new_parser.yml` issue template.

1. **Create** `src/ci_triage/parsers/<framework>_parser.py` with a `BaseParser` subclass:

   ```python
   class MyToolParser(BaseParser):
       name = "mytool"
       aliases = ("mt",)        # lowercase; used by --framework
       priority = 60            # see the ranges below
       # is_fallback = False    # only GenericParser sets this

       def detect(self, log: CleanedLog) -> float: ...   # 0.0..1.0, cheap pre-guards first
       def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]: ...
   ```

2. **Register** it in `create_default_registry()` and export it in `__all__` in `parsers/__init__.py`.
3. **Choose a priority.** Use `75`–`100` for unambiguous, high-signal formats, `44`–`49` for broad or noisy ones, and `10` only for the fallback. Avoid collisions: ties sort by name.
4. **Write safe regexes.** Stdlib only, strictly linear time, no nested or overlapping quantifiers, bounded integer captures (`\d{1,9}`), and support for both POSIX and Windows (`C:\...`) paths.
5. **Emit `FailureItem`s** with `framework`, `target`, `message`, `location` and `error_type`/`error_code` where available. Use `fold_context()` for stack traces and fill `raw_line_start`/`raw_line_end`. These fields feed the fingerprint, SARIF locations and JSON schemas.
6. **Never flag passing logs.** Require a failure signal, not just a tool banner.
7. **Test** with a realistic fixture under `tests/fixtures/<framework>/` (directory names use underscores, for example `e2e_web`, `py_static`; the existing suites use 3,200+ line logs) and `tests/test_<framework>_parser.py`. Cover a passing log, Windows paths, and a ReDoS guard (adversarial input under 100 ms). The AST audit and the all-parsers fuzz suites pick up the new module automatically.
8. **Document** the parser in this table, in `SPEC.md` §5 and in `CHANGELOG.md`.
