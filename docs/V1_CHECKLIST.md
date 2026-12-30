# `v1.0.0` Maintainer Sign-Off Checklist

Status as of **v0.9.1** (pre-1.0 RC). Items checked below have repository evidence. Unchecked items need a maintainer decision or an action on GitHub or PyPI, and **an agent or contributor must not tick them on the maintainer's behalf**. The `[Unreleased]` entry in [`CHANGELOG.md`](../CHANGELOG.md) records that `v1.0.0` is held for final sign-off.

## 1. Engineering Gates

- [x] **Zero third-party runtime dependencies (AST-verified)**
  `pyproject.toml` has `dependencies = []`, `.github/workflows/ci.yml` asserts this on every run, and `tests/test_v040_fuzz_and_perf.py` AST-audits every `src/ci_triage/**/*.py` import.
- [x] **Draft 2020-12 JSON Schema v1 contracts (`schemas/*.v1.json`)**
  Eight schemas ship covering every JSON-emitting subcommand: `analyze`, `diff`, `diff-failures`, `flaky`, `trend`, `batch`, `history`, `parsers`. All declare `https://json-schema.org/draft/2020-12/schema` and are exercised by `tests/test_json_schemas.py` and `tests/test_schemas_v9.py`.
- [x] **Adversarial ReDoS, XSS, GHA injection, XML sanitization, SQLite URI & zip-bomb audits**
  Fuzz and security suites `tests/test_v040_*` through `tests/test_v090_*` cover linear-time regexes (<100 ms guards), escaped HTML5, `::command` injection, XML 1.0 / DTD rejection, SQLite URI escaping, Discord/Slack webhook caps, and bounded decompression and zip traversal. Audits found and fixed real P0/P1 issues in 0.4.0, 0.6.0, 0.7.0, 0.8.0 and 0.9.1 (see the changelog).
- [x] **PEP 561 typing & public API contract (`src/ci_triage/py.typed`)**
  Package ships `py.typed` in `[tool.setuptools.package-data]` and enforces `pyproject.toml`, `ci_triage.__all__`, and `--help` contracts via `tests/test_packaging_and_api.py`.
- [x] **Multi-version Python 3.11 / 3.12 / 3.13 + live Composite Action dogfood CI green**
  `ci.yml` runs the full `pytest` suite across the three versions and has a `dogfood-action` job that runs the local `action.yml` in `markdown`, `sarif` and `diff` modes.
- [x] **Open-source governance**
  `LICENSE`, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/` (`bug_report.yml`, `new_parser.yml`) and `.github/pull_request_template.md` are present.

## 2. Maintainer Actions Still Open

- [ ] **Maintainer final API / CLI freeze sign-off**
  Maintainer review and explicit approval that the following are stable under SemVer for all `1.x` releases (see §3).
- [ ] **Enable PyPI Trusted Publishing**
  `release.yml` already contains the opt-in `publish-pypi` job. It is gated on `vars.ENABLE_PYPI_PUBLISH == 'true'` and a `pypi` environment, and it uses OIDC (`id-token: write`) with no stored token. To enable it:
  1. Create a trusted publisher for `ci-triage` on PyPI, pointing at this repo, the `release.yml` workflow and the `pypi` environment.
  2. Create the `pypi` environment in the repository settings (add required reviewers if desired).
  3. Set the repository variable `ENABLE_PYPI_PUBLISH = true`.
- [ ] **Cut & publish formal `v1.0.0` tag (and update floating `v1` Action tag)**
  Pushing a `v*` tag triggers `release.yml` (tests, build, GitHub Release, then PyPI if enabled). After the release succeeds, move the floating `v1` tag to the same commit so `uses: Seeleelysiahua/ci-triage@v1` resolves. No `v1` tag exists yet.

## 3. Surface Proposed for the Freeze

The maintainer should confirm, amend or defer each item. Anything not frozen should be marked experimental in the docs.

| Surface | Proposed contract |
| :--- | :--- |
| **CLI subcommands** | `analyze`, `diff`, `trend`, `gha` (`analyze`/`diff`/`flaky`), `diff-failures`, `flaky`, `batch`, `record`, `history`, `parsers`, `init`, `completion`. |
| **Exit codes** | `0` clean, `1` failures or regressions, `2` usage or input error. |
| **JSON schemas** | `schemas/*.v1.json` are additive-only in `1.x`. A breaking change requires `*.v2.json` and a new `schema_version`. |
| **Formats** | `text`, `json`, `markdown`, `sarif` (2.1.0), `html`, `junit`, `gha`, `slack`, `discord`. The text layout is human-oriented and is **not** a stable contract. |
| **Config** | `.ci-triage.toml` and `[tool.ci-triage]` keys, `[[custom_rules]]` keys and defaults. |
| **Parser identity** | Parser `name`s, `aliases` and emitted `framework` strings. They feed fingerprints, so renaming one invalidates stored history. |
| **Fingerprints** | The 16-hex-character SHA-256 recipe in `failure_diff.failure_fingerprint`. |
| **Composite Action** | Input and output names in `action.yml`. |
| **Python API** | Only what `ci_triage/__init__.py` exports. Everything else is internal. Decide whether to publish a formal list. |

## 4. Known Limits to Disclose

- Parsers are regex heuristics, not tool integrations. Unusual tool versions or custom log formats may need a `[[custom_rules]]` entry or a parser contribution.
- `custom` rule patterns come from user config and are not ReDoS-screened by the tool.
- Log size is bounded (50 MiB per log and 100 MiB per archive by default), so larger inputs fail fast instead of being truncated.

## 5. Release Runbook (after all boxes are checked)

1. Confirm `main` CI is green on 3.11, 3.12 and 3.13 and the dogfood job passes.
2. Bump `version` in `pyproject.toml` and `__version__` in `src/ci_triage/__init__.py` to `1.0.0`. Move `[Unreleased]` in `CHANGELOG.md` under `## [1.0.0]`. Refresh README and SPEC examples that pin `@v0.x`.
3. Merge, then tag and push:
   ```bash
   git tag -a v1.0.0 -m "ci-triage v1.0.0" && git push origin v1.0.0
   ```
4. Watch `Release`, then verify the GitHub Release assets and `pip install ci-triage==1.0.0` in a clean venv.
5. Move the floating Action tag:
   ```bash
   git tag -fa v1 -m "v1" v1.0.0 && git push origin v1 --force
   ```
6. Smoke-test `uses: Seeleelysiahua/ci-triage@v1` in a scratch repository.

> [!IMPORTANT]
> Do not tag `v1.0.0` until the three unchecked boxes in §2 are signed off by a maintainer. After that, every change to a frozen surface in §3 requires a major version bump.
