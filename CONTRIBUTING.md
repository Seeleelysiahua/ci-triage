# Contributing to `ci-triage`

Thank you for your interest in contributing to `ci-triage`! This guide keeps the workflow lightweight while preserving our core guarantees: **determinism**, **zero runtime dependencies**, and **sub-second performance on noisy CI logs**.

## Development Setup

Requirements: **Python 3.11+** (CI tests against 3.11, 3.12, and 3.13).

```bash
git clone https://github.com/Seeleelysiahua/ci-triage.git
cd ci-triage
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

## Core Rules

1. **Zero runtime dependencies**: `pyproject.toml` must keep `dependencies = []`. Every module under `src/ci_triage/` may import **only** Python 3.11+ standard library modules or `ci_triage.*`. Never add third-party packages, LLM clients, or network libraries to runtime code.
2. **Deterministic output**: Given the same log input and flags, `ci-triage` must emit identical output (modulo wall-clock `parse_time_ms`).
3. **Conventional Commits**: Format commit messages and Pull Request titles using [Conventional Commits](https://www.conventionalcommits.org/):
   - `feat(parsers): add bazel build and test parser`
   - `fix(cleaner): preserve Windows drive letters in paths`
   - `docs: update parser extension guide`
   - `test(perf): add 50k-line stress benchmark`
   - `ci: add opt-in PyPI OIDC publish job`

## Adding a New Framework Parser

`ci-triage` discovers parsers through a priority-ordered `ParserRegistry` (`src/ci_triage/registry.py`).

### 1. Implement `BaseParser`

Create `src/ci_triage/parsers/<framework>_parser.py` subclassing `BaseParser`:

```python
from ci_triage.models import CleanedLog, FailureItem
from ci_triage.parsers.base import BaseParser


class ExampleParser(BaseParser):
    name = "example"
    aliases = ("ex",)
    priority = 75  # Higher priorities run first; generic fallback is lowest

    def detect(self, log: CleanedLog) -> float:
        """Return detection confidence in [0.0, 1.0]."""
        ...

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        """Extract structured FailureItems with folded context."""
        ...
```

### 2. Register the Parser

- Register the parser in `create_default_registry()` inside `src/ci_triage/parsers/__init__.py`.
- Update CLI framework documentation/choices if needed and verify `--framework <name>` and any aliases work end-to-end.

### 3. Add Realistic Noisy Fixtures (3,000+ Lines)

Create `tests/fixtures/<framework>/` containing:

- At least one **3,000+ line realistic CI log** with real-world noise (GitHub Actions timestamps, `##[group]` markers, ANSI color codes, dependency download bars, passing tests, and 1+ distinct failures).
- A **passing log** (or focused edge-case fixture) to prove **zero false positives** when builds succeed.
- Scrub all secrets, tokens, emails, and proprietary hostnames before committing fixtures.

### 4. Write Unit & Regression Tests

Add `tests/test_<framework>_parser.py` verifying:

- `detect()` confidence on matching logs vs. `0.0` on passing/unrelated logs.
- Exact extracted `target`, `location` (`file:line`), `error_type`, `message`, and folded `context`.
- Integration via `analyze_text(...)` and `ci-triage analyze --framework auto`.

## ReDoS, Windows Path & Robustness Checklist

Before opening a PR (especially for parsers, log cleaning, or formatters), verify every item below:

- [ ] **Linear-time regexes (no ReDoS)**: Avoid nested quantifiers (e.g., `(a+)+`, `(.*a){2,}`), overlapping alternations, and unbounded greedy backtracking on untrusted lines. Test your regexes against adversarial long lines (e.g., 20,000 repeated characters) and assert they complete in **< 10 ms**.
- [ ] **Windows paths supported**: Ensure file-path extraction handles drive letters and backslashes (`C:\workspace\src\app.py:42:10` as well as POSIX `/workspace/src/app.py:42`) without confusing `C:` with a `:line` separator.
- [ ] **Dirty input resilience**: Handle CRLF (`\r\n`), lone `\r`, malformed UTF-8 bytes, truncated logs, and empty inputs without crashing.
- [ ] **Performance budget**: Keep full `clean_log` + `analyze_text` on a 10,000-line noisy log well under **500 ms**.
- [ ] **Output safety**: Escape all untrusted log text in HTML (`html.escape(..., quote=True)`) and balance code fences in Markdown.

## Submitting a Pull Request

1. Fork the repository and create a descriptive branch (`feat/...` or `fix/...`).
2. Run the full test suite (`pytest -v`) and confirm all tests and benchmarks pass.
3. Open a Pull Request against `main` using the PR template and a Conventional Commit title.
