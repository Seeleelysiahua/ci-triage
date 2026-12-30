"""Tests for deterministic, zero-ReDoS secret & PII log redaction."""

from __future__ import annotations

import time

import pytest

from ci_triage.models import AnalysisReport, AnalysisSummary, FailureItem
from ci_triage.redact import REDACTED_PLACEHOLDER, redact_report, redact_text


@pytest.mark.parametrize(
    "token",
    [
        "ghp" + "_1234567890abcdef1234567890abcdef1234",
        "gho" + "_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
        "ghu" + "_0123456789abcdef0123456789abcdef0123",
        "ghs" + "_ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210",
        "ghr" + "_9876543210fedcba9876543210fedcba9876",
        "github_" + "pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "ASIA" + "QNZGKIQQ56789012",
        "xoxb" + "-123456789012-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx",
        "xoxp" + "-111111111111-222222222222-333333333333-abcdef1234567890",
        "xoxa" + "-2-1234567890-abcdefghij",
        "xoxr" + "-1234567890-abcdef123456",
        "xoxs" + "-1234567890-abcdef123456",
        "pypi" + "-AgEIcHlwaS5vcmcCJGY4ZTg3YzM5LTIxNjYtNGY0ZC1iZDNm",
        "npm" + "_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789",
        "sk_" + "live_51H7abcDEF1234567890abcdef",
        "sk_" + "test_51H7abcDEF1234567890abcdef",
        "rk_" + "live_51H7abcDEF1234567890abcdef",
        "rk_" + "test_51H7abcDEF1234567890abcdef",
        "sk" + "-1234567890abcdefghijklmnop",
        "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWx_1234",
    ],
)
def test_redact_known_tokens(token: str) -> None:
    out, count = redact_text(f"auth failed with {token} in step")
    assert out == f"auth failed with {REDACTED_PLACEHOLDER} in step"
    assert count == 1


def test_redact_http_authorization_headers() -> None:
    text = (
        'curl -H "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig123" '
        "-H 'authorization: Basic dXNlcjpzZWNyZXQ=' https://api.example.com"
    )
    out, count = redact_text(text)
    assert out == (
        f'curl -H "Authorization: Bearer {REDACTED_PLACEHOLDER}" '
        f"-H 'authorization: Basic {REDACTED_PLACEHOLDER}' https://api.example.com"
    )
    assert count == 2


def test_redact_urls_with_embedded_credentials() -> None:
    text = (
        "clone https://alice:my_secret_pass@github.com/org/repo.git "
        "and git+https://x-access-token:ghs_1234567890abcdefghij@github.com/org/repo.git "
        "and postgres://dbuser:pg_p4ssw0rd@db.internal:5432/app "
        "and safe https://example.com:8080/path?email=dev@example.com"
    )
    out, count = redact_text(text)
    assert f"https://alice:{REDACTED_PLACEHOLDER}@github.com/org/repo.git" in out
    assert f"git+https://x-access-token:{REDACTED_PLACEHOLDER}@github.com/org/repo.git" in out
    assert f"postgres://dbuser:{REDACTED_PLACEHOLDER}@db.internal:5432/app" in out
    assert "https://example.com:8080/path?email=dev@example.com" in out
    assert count == 3


def test_redact_pem_private_key_blocks() -> None:
    pem = (
        "loading key:\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEpAIBAAKCAQEA0Z3VS5JJcds3xfn/ygWyF8PbnGy0AHB7M\n"
        "-----END RSA PRIVATE KEY-----\n"
        "and second:\n"
        "-----BEGIN PRIVATE KEY-----\n"
        "MC4CAQAwBQYDK2VwBCIEINTuctv5E1hK1bbY8fdp+K06\n"
        "-----END PRIVATE KEY-----\n"
        "done"
    )
    out, count = redact_text(pem)
    assert out == f"loading key:\n{REDACTED_PLACEHOLDER}\nand second:\n{REDACTED_PLACEHOLDER}\ndone"
    assert count == 2


def test_redact_env_assignments_and_skip_short_or_placeholders() -> None:
    preserved = [
        "SHORT_TOKEN=too_short",
        "ALREADY_TOKEN=[REDACTED]",
        "MASKED_SECRET=****************",
        "TEMPLATE_API_KEY=<YOUR_API_KEY_HERE>",
        "INTERP_PASSWORD=${DB_PASSWORD_SECRET}",
        "PLACEHOLDER_SECRET=my_placeholder_value",
        "PRIVATE_KEY_PATH=/home/runner/.ssh/id_ed25519",
        "assert api_token == '1234567890abcdef'",
    ]
    text = "\n".join(
        [
            "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            'DB_PASSWORD="super_secret_password_99"',
            "SERVICE_API_KEY='my_live_api_key_value_123'",
            "SSH_PRIVATE_KEY=not_a_real_key_but_long_enough",
            *preserved,
        ]
    )
    out, count = redact_text(text)
    assert f"AWS_SECRET_ACCESS_KEY={REDACTED_PLACEHOLDER}" in out
    assert f'DB_PASSWORD="{REDACTED_PLACEHOLDER}"' in out
    assert f"SERVICE_API_KEY='{REDACTED_PLACEHOLDER}'" in out
    assert f"SSH_PRIVATE_KEY={REDACTED_PLACEHOLDER}" in out
    assert all(line in out for line in preserved)
    assert count == 4


def test_preserves_paths_sha256_hashes_and_pytest_tracebacks() -> None:
    traceback = (
        "FAILED tests/test_auth_token.py::test_verify_digest - AssertionError: mismatch\n"
        "/home/runner/work/ci-triage/src/ci_triage/auth/token_validator.py:84: in verify\n"
        "    digest = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'\n"
        "    commit = '8f3b2e1a9c4d7f6e5b0a1c2d3e4f5a6b7c8d9e0f'\n"
        "E   AssertionError: assert expected_token == actual_token\n"
        "E   File '/Users/dev/project/secret_manager.py', line 19, in load_config\n"
    )
    out, count = redact_text(traceback)
    assert out == traceback
    assert count == 0


def test_redact_text_is_idempotent() -> None:
    sample = (
        "Authorization: Bearer tok_abc123def456 "
        "https://ci:mypassword123@git.example.com/repo.git "
        "ghp_1234567890abcdef1234567890abcdef1234 "
        "MY_SECRET=super_secret_value_1234"
    )
    once, count1 = redact_text(sample)
    twice, count2 = redact_text(once)
    assert count1 == 4 and count2 == 0 and twice == once


def test_redact_report_mutates_all_fields_and_counts() -> None:
    report = AnalysisReport(
        source="ci.log",
        status="failed",
        frameworks=["pytest"],
        summary=AnalysisSummary(100, 80, 20, 2, 2, 1.5),
        failures=[
            FailureItem(
                framework="pytest",
                target="tests/test_api.py::test_auth[ghp_1234567890abcdef1234567890abcdef1234]",
                message="401 with Authorization: Bearer secret_jwt_token_xyz",
                command="curl https://bot:topsecret99@api.example.com/v1",
                context=[
                    "export DB_PASSWORD=very_secret_db_pass",
                    "-----BEGIN EC PRIVATE KEY-----",
                    "MHcCAQEEIPe9abc1234567890",
                    "-----END EC PRIVATE KEY-----",
                ],
                related_targets=[
                    "tests/test_api.py::test_aws[AKIAIOSFODNN7EXAMPLE]",
                    "tests/test_api.py::test_clean",
                ],
            ),
            FailureItem(framework="pytest", target="tests/test_clean.py::test_ok", message="AssertionError: 1 == 2"),
        ],
    )
    assert redact_report(report) == 6
    f0 = report.failures[0]
    assert f0.target == f"tests/test_api.py::test_auth[{REDACTED_PLACEHOLDER}]"
    assert f0.message == f"401 with Authorization: Bearer {REDACTED_PLACEHOLDER}"
    assert f0.command == f"curl https://bot:{REDACTED_PLACEHOLDER}@api.example.com/v1"
    assert f0.context == [f"export DB_PASSWORD={REDACTED_PLACEHOLDER}", REDACTED_PLACEHOLDER]
    assert f0.related_targets == [f"tests/test_api.py::test_aws[{REDACTED_PLACEHOLDER}]", "tests/test_api.py::test_clean"]
    assert report.failures[1].message == "AssertionError: 1 == 2"


def test_redos_adversarial_inputs_under_50ms() -> None:
    adversarial = [
        "-----BEGIN PRIVATE KEY----- " * 400,
        "https://user:" * 800,
        "a" * 12000,
        "SECRET_" * 1500,
        "Authorization:" + " " * 10000,
        "sk-proj-short " * 800,
        'MY_API_KEY="' + "a" * 10000,
    ]
    for payload in adversarial:
        assert len(payload) >= 10000
        start = time.perf_counter()
        redact_text(payload)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert elapsed_ms < 50.0, f"ReDoS regression: {elapsed_ms:.2f}ms"
