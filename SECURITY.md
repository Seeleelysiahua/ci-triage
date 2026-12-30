# Security Policy

## Supported Versions

Because `ci-triage` is pre-1.0, security fixes are applied to `main` and released in the latest minor/patch version.

| Version | Supported |
| :--- | :---: |
| `0.4.x` (latest) | :white_check_mark: |
| `< 0.4.0` | :x: |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub Issues or Pull Requests.**

Instead, report vulnerabilities privately using GitHub Security Advisories:

- Open a private advisory at **[https://github.com/Seeleelysiahua/ci-triage/security/advisories/new](https://github.com/Seeleelysiahua/ci-triage/security/advisories/new)**.

Please include:

1. A clear description of the vulnerability and affected component (parser, formatter, CLI, `gha` integration, or `action.yml`).
2. Minimal reproduction steps or a proof-of-concept log/input (redacting any private secrets).
3. Potential impact (e.g., ReDoS, HTML/XSS injection, command/argument injection) and any suggested mitigation.

### Response Timeline

- **Acknowledgment**: Within 48 hours of receipt.
- **Initial triage & severity assessment**: Within 7 days.
- **Fix & coordinated disclosure**: Patches are prioritized ahead of feature work and released with credit (unless you prefer anonymity).

## Security Guarantees & Threat Model

`ci-triage` frequently processes **untrusted CI build logs, pull request branches, test names, and JUnit XML artifacts**. The codebase enforces the following defensive guarantees:

### 1. Zero Third-Party Runtime Dependencies

`ci-triage` uses **Python 3.11+ standard library modules only** (`dependencies = []` in `pyproject.toml`). This eliminates third-party transitive supply-chain risk at runtime and makes every code path auditable.

### 2. ReDoS (Regular Expression Denial of Service) Resistance

- All cleaner, multi-CI platform, and framework parser patterns are written as linear-time regular expressions without catastrophic backtracking.
- Adversarial ReDoS regression tests verify that pathological inputs execute in milliseconds and that large logs scale linearly.
- User-supplied `[[custom_rules]]` and `ignore_patterns` in `.ci-triage.toml` should still be treated as trusted repository configuration; avoid untrusted regex patterns from unreviewed forks.

### 3. XSS & Markup Injection Prevention

- **HTML5 reports (`--format html`)**: Every dynamic string and HTML attribute is escaped via `html.escape(..., quote=True)`. Embedded JavaScript is strictly static, never interpolates untrusted log data, and interacts with the DOM exclusively via `dataset` and `textContent`.
- **Markdown reports & sticky PR comments**: Code blocks use dynamically lengthened fences to prevent fence breakouts, and sticky comment markers (`<!-- ci-triage-comment:<tag> -->`) sanitize tags to `[A-Za-z0-9._-]` while enforcing GitHub's 65,536-character comment limit.

### 4. Shell & Argument Injection Prevention

- **`ci-triage gha` & sticky PR comments**: External calls to `gh` use `subprocess.run([...])` with explicit argument lists (`shell=False`) and finite timeouts. Identifiers (`run_id`, `repo`, `workflow`, `branch`) are validated to reject leading `-` flag injection and malformed repository slugs.
- **Composite GitHub Action (`action.yml`)**: All action inputs are passed via `env:` variables and quoted Bash arrays rather than inline `${{ inputs.* }}` shell interpolation.

### 5. Safe Structured Parsing

- JUnit XML ingestion uses Python's stdlib `xml.etree.ElementTree`, which does not expand external DTDs/entities (immune to classic XXE).
- Configuration parsing uses Python 3.11+ stdlib `tomllib`, which parses static data without executing code.
