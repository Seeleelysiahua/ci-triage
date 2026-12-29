"""Unit tests for the Terraform / OpenTofu diagnostic parser."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.terraform_parser import TerraformParser

FIXTURES = Path(__file__).parent / "fixtures" / "terraform"


def test_terraform_registry_aliases_and_priority() -> None:
    reg = create_default_registry()
    parser = reg.get("terraform")
    assert isinstance(parser, TerraformParser)
    assert parser.priority == 76
    for alias in ("tf", "tofu", "opentofu"):
        assert reg.get(alias) is parser


def test_terraform_box_drawn_noisy_gha_plan_errors() -> None:
    raw = (FIXTURES / "terraform_plan_noisy_gha.log").read_bytes()
    report = analyze_text(raw, source="terraform_plan_noisy_gha.log")

    assert report.status == "failed"
    assert report.frameworks == ["terraform"]
    assert report.summary.raw_lines > 3000
    assert report.summary.noise_lines_removed >= 600
    # 3 Error blocks extracted; Warning block must be ignored
    assert report.summary.unique_failures == 3
    assert report.summary.total_failures == 3

    ref_err, cidr_err, lock_err = report.failures

    assert ref_err.error_type == "TerraformError"
    assert ref_err.location is not None
    assert ref_err.location.format() == "modules/vpc/main.tf:42"
    assert ref_err.location.function == 'resource "aws_subnet" "private"'
    assert "Reference to undeclared resource" in ref_err.message
    assert "aws_vpc" in ref_err.message
    assert ref_err.step == "Terraform Init and Plan"

    assert cidr_err.location is not None
    assert cidr_err.location.format() == "modules/vpc/main.tf:88"
    assert cidr_err.location.function == "module.vpc.aws_subnet.private[0]"
    assert "InvalidSubnet.Conflict" in cidr_err.message

    assert lock_err.location is None
    assert lock_err.target == "terraform"
    assert "Error acquiring the state lock" in lock_err.message
    assert "ConditionalCheckFailedException" in lock_err.message


def test_opentofu_classic_and_inline_error_formats() -> None:
    raw = (FIXTURES / "tofu_classic_and_inline_errors.log").read_bytes()
    report = analyze_text(raw, source="tofu_classic_and_inline_errors.log")

    assert report.status == "failed"
    assert report.frameworks == ["terraform"]
    assert report.summary.unique_failures == 2

    classic, inline = report.failures
    assert classic.location is not None
    assert classic.location.format() == "main.tf:42"
    assert classic.location.function == 'resource "aws_instance" "web"'
    assert "Unsupported argument" in classic.message
    assert "invalid_arg" in classic.message

    assert inline.location is not None
    assert inline.location.format() == "env/prod/variables.tf:19"
    assert "Invalid value for input variable" in inline.message
    assert "valid EC2 type" in inline.message


def test_terraform_truncated_box_and_non_terraform_isolation() -> None:
    # Box block missing leading `╷` and trailing `╵`
    truncated = (
        "│ Error: Missing required argument\n"
        "│\n"
        "│   on modules/db/main.tofu line 17, in resource \"aws_db_instance\" \"primary\":\n"
        "│   17: resource \"aws_db_instance\" \"primary\" {\n"
        "│\n"
        "│ The argument \"engine\" is required, but no definition was found.\n"
    )
    report = analyze_text(truncated, source="truncated_tofu.log")
    assert report.status == "failed"
    assert report.frameworks == ["terraform"]
    assert report.summary.unique_failures == 1
    assert report.failures[0].location is not None
    assert report.failures[0].location.format() == "modules/db/main.tofu:17"

    # Generic JS/Node `Error:` line must NOT trigger TerraformParser
    non_tf = clean_log("Error: Cannot find module './utils'\n    at Object.<anonymous> (index.js:4:1)\n")
    assert TerraformParser().detect(non_tf) == 0.0
    assert TerraformParser().parse(non_tf) == []

    # Passing terraform plan with only a Warning block
    passing = (
        "Terraform v1.8.5\n"
        "Initializing provider plugins...\n"
        "╷\n"
        "│ Warning: Deprecated attribute\n"
        "│   on main.tf line 5:\n"
        "╵\n"
        "Plan: 2 to add, 0 to change, 0 to destroy.\n"
    )
    pass_report = analyze_text(passing, source="tf_pass.log")
    assert pass_report.status == "passed"
    assert pass_report.frameworks == ["terraform"]
    assert pass_report.failures == []


def test_terraform_10k_lines_performance() -> None:
    lines = ["Terraform v1.8.5", "Initializing the backend..."]
    lines.extend(
        f"module.net.aws_subnet.priv[{i}]: Refreshing state... [id=subnet-{i:06x}]"
        for i in range(10_000)
    )
    lines.extend(
        [
            "╷",
            "│ Error: Invalid reference",
            "│   on modules/vpc/main.tf line 42, in resource \"aws_subnet\" \"private\":",
            "│   42:   vpc_id = aws_vpc.missing.id",
            "╵",
        ]
    )
    raw = ("\n".join(lines) + "\n").encode("utf-8")

    t0 = time.perf_counter()
    report = analyze_text(raw, source="tf_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.status == "failed"
    assert report.frameworks == ["terraform"]
    assert report.summary.unique_failures == 1
    assert elapsed_ms < 500.0, f"terraform 10k parse took {elapsed_ms:.1f}ms"
