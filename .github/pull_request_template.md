## Summary

<!-- Briefly describe what this PR changes and why. -->

Closes #

## Type of Change

- [ ] `feat`: New feature or framework parser
- [ ] `fix`: Bug fix or parser accuracy improvement
- [ ] `perf`: Performance optimization
- [ ] `docs`: Documentation or community health files
- [ ] `test`: Tests, fixtures, or fuzz/stress benchmarks
- [ ] `refactor` / `ci` / `chore`: Internal refactor, workflow, or tooling change

## Pre-Merge Checklist

- [ ] **Conventional Commit title**: PR title follows `<type>(<optional-scope>): <description>`.
- [ ] **Zero runtime dependencies**: `pyproject.toml` keeps `dependencies = []` and all imports under `src/ci_triage/` use Python 3.11+ stdlib only.
- [ ] **Tests pass**: Ran `pytest -v` locally with all existing and new tests passing.
- [ ] **ReDoS & Windows path check**: All new/modified regexes are linear-time (no catastrophic backtracking) and handle Windows paths (`C:\...`) and CRLF line endings cleanly.
- [ ] **Parser fixture check** *(if adding/modifying a parser)*: Includes realistic noisy fixture (3,000+ lines for new parsers) and passing-log zero-false-positive coverage.
- [ ] **Security & output safety** *(if modifying HTML/Markdown/CLI/Action)*: Verified HTML escaping (`html.escape(..., quote=True)`), Markdown fence safety, and CLI exit codes (`0`/`1`/`2`).
