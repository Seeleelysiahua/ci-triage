"""Unit tests for the Dotnet (`msbuild`, `dotnet build`, `dotnet test`) parser."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.analyzer import analyze_text
from ci_triage.cleaner import clean_log
from ci_triage.parsers import create_default_registry
from ci_triage.parsers.dotnet_parser import DotnetParser

FIXTURES = Path(__file__).parent / "fixtures" / "dotnet"


def test_dotnet_registry_aliases_and_priority() -> None:
    reg = create_default_registry()
    parser = reg.get("dotnet")
    assert isinstance(parser, DotnetParser)
    assert parser.priority == 79
    for alias in ("msbuild", "csharp", "xunit", "nunit"):
        assert reg.get(alias) is parser


def test_dotnet_noisy_gha_build_and_test_failures() -> None:
    raw = (FIXTURES / "dotnet_test_and_build_noisy_gha.log").read_bytes()
    report = analyze_text(raw, source="dotnet_test_and_build_noisy_gha.log")

    assert report.status == "failed"
    assert report.frameworks == ["dotnet"]
    assert report.summary.raw_lines > 3000
    assert report.summary.noise_lines_removed >= 600
    # 1 Roslyn compiler error (summary repeat skipped) + 2 dotnet test failures; CS0168 warning ignored
    assert report.summary.unique_failures == 3
    assert report.summary.total_failures == 3

    comp, xunit_fail, exc_fail = report.failures

    assert comp.error_code == "CS0246"
    assert comp.error_type == "DotnetCompileError"
    assert comp.location is not None
    assert comp.location.format() == "src/Api/Order.cs:42:15"
    assert "DiscountPolicy" in comp.message
    assert comp.step == "Build and Test .NET Solution"

    assert xunit_fail.target == "Acme.Billing.Tests.OrderServiceTests.CalculatesDiscount"
    assert xunit_fail.error_type == "AssertionFailure"
    assert xunit_fail.location is not None
    assert xunit_fail.location.format() == "/workspace/tests/Acme.Billing.Tests/OrderServiceTests.cs:68"
    assert "Expected: 85.00" in xunit_fail.message
    assert "Actual: 100.00" in xunit_fail.message

    assert exc_fail.target == "Acme.Billing.Tests.PaymentGatewayTests.ChargesExpiredCard"
    assert exc_fail.error_type == "InvalidOperationException"
    assert exc_fail.location is not None
    assert exc_fail.location.format() == "/workspace/src/Acme.Billing/PaymentGateway.cs:114"
    assert "Card token expired" in exc_fail.message


def test_msbuild_compiler_and_nuget_errors_deduplicate_gha_and_summary() -> None:
    raw = (FIXTURES / "msbuild_compiler_errors.log").read_bytes()
    report = analyze_text(raw, source="msbuild_compiler_errors.log")

    assert report.status == "failed"
    assert report.frameworks == ["dotnet"]
    # NU1101 + CS0246 (GHA ##[error] echo + Build FAILED summary echo skipped) + CS1002
    assert report.summary.unique_failures == 3
    assert report.summary.total_failures == 3

    nu, cs1, cs2 = report.failures
    assert nu.error_code == "NU1101"
    assert nu.error_type == "MsBuildError"
    assert nu.location is not None and nu.location.file == "src/Api/Api.csproj"
    assert "Acme.NonExistent" in nu.message

    assert cs1.error_code == "CS0246"
    assert cs1.location is not None and cs1.location.format() == "src/Api/Order.cs:42:15"

    assert cs2.error_code == "CS1002"
    assert cs2.location is not None and cs2.location.format() == "src/Api/Checkout.cs:88:9"


def test_dotnet_xunit_runner_and_windows_stack_paths() -> None:
    log = (
        "[xUnit.net 00:00:01.14]     Acme.Tests.TaxTests.RoundsHalfUp [FAIL]\n"
        "[xUnit.net 00:00:01.14]       Assert.Equal() Failure\n"
        "[xUnit.net 00:00:01.14]       Expected: 10.05\n"
        "[xUnit.net 00:00:01.14]       Actual:   10.04\n"
        "[xUnit.net 00:00:01.14]       Stack Trace:\n"
        "[xUnit.net 00:00:01.14]         at Acme.Tests.TaxTests.RoundsHalfUp() in C:\\repo\\tests\\TaxTests.cs:line 31\n"
    )
    report = analyze_text(log, source="xunit_win.log")
    assert report.status == "failed"
    assert report.frameworks == ["dotnet"]
    assert report.summary.unique_failures == 1
    f = report.failures[0]
    assert f.target == "Acme.Tests.TaxTests.RoundsHalfUp"
    assert f.location is not None
    assert f.location.file == "C:\\repo\\tests\\TaxTests.cs"
    assert f.location.line == 31

    win_proj = "C:\\repo\\src\\Api.csproj : error NU1101: Missing package [C:\\repo\\App.sln]\n"
    win_report = analyze_text(win_proj, source="win_proj.log")
    assert win_report.status == "failed"
    assert win_report.frameworks == ["dotnet"]
    assert win_report.failures[0].location is not None
    assert win_report.failures[0].location.file == "C:\\repo\\src\\Api.csproj"
    assert win_report.failures[0].error_code == "NU1101"


def test_dotnet_does_not_misclassify_tsc_errors_and_handles_passing_log() -> None:
    tsc_log = clean_log("src/App.tsx(42,15): error TS2322: Type 'number' is not assignable to type 'string'.\n")
    assert DotnetParser().detect(tsc_log) == 0.0
    assert DotnetParser().parse(tsc_log) == []

    passing_log = (
        "MSBuild version 17.10.4+10fbfbf2e for .NET\n"
        "  Passed Acme.Tests.OkTest [4 ms]\n"
        "Passed!  - Failed:     0, Passed:     1, Skipped:     0, Total:     1, Duration: 10 ms - Acme.Tests.dll\n"
    )
    report = analyze_text(passing_log, source="passing_dotnet.log")
    assert report.status == "passed"
    assert report.frameworks == ["dotnet"]
    assert report.failures == []


def test_dotnet_10k_lines_performance() -> None:
    lines = ["MSBuild version 17.10.4 for .NET"]
    lines.extend(f"  Passed Acme.Tests.Suite.Case_{i:05d} [1 ms]" for i in range(10_000))
    lines.append("  src/Api/Order.cs(42,15): error CS0246: Missing type [/workspace/Api.csproj]")
    raw = ("\n".join(lines) + "\n").encode("utf-8")

    t0 = time.perf_counter()
    report = analyze_text(raw, source="dotnet_10k.log")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.status == "failed"
    assert report.frameworks == ["dotnet"]
    assert report.summary.unique_failures == 1
    assert elapsed_ms < 500.0, f"dotnet 10k parse took {elapsed_ms:.1f}ms"
