"""Unit tests for the TypeScript compiler (`tsc`) parser (`ci_triage.parsers.tsc_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "tsc"


def test_tsc_pretty_noisy_gha_log() -> None:
    raw = (FIXTURES / "gha_pretty_noisy.log").read_bytes()
    report = analyze_text(raw, source="gha_pretty_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["tsc"]
    assert report.summary.raw_lines > 3000
    assert report.summary.noise_lines_removed > 1500
    # Must extract 3 errors and NOT double-count the GHA ##[error] echo or summary table
    assert report.summary.total_failures == 3
    assert report.summary.unique_failures == 3

    locs = [f.location.format() for f in report.failures if f.location]
    assert locs == [
        "src/api/client.ts:87:23",
        "src/components/UserCard.tsx:42:15",
        "src/store/session.ts:19:9",
    ]
    codes = [f.error_code for f in report.failures]
    assert codes == ["TS2345", "TS2322", "TS2304"]
    assert report.failures[0].step == "Typecheck"
    assert report.failures[0].command == "pnpm exec tsc --noEmit --pretty"
    # Pretty snippet should be preserved in context
    assert any("fetchUser(userId)" in line for line in report.failures[0].context)


def test_tsc_standard_monorepo_and_global_error() -> None:
    raw = (FIXTURES / "standard_monorepo_errors.log").read_bytes()
    report = analyze_text(raw, source="standard_monorepo_errors.log")

    assert report.status == "failed"
    assert report.frameworks == ["tsc"]
    assert report.summary.unique_failures == 3

    first, second, third = report.failures
    assert first.location is not None
    assert first.location.format() == "packages/shared/src/api.ts:45:7"
    assert first.error_code == "TS2339"

    assert second.location is not None
    assert second.location.format() == "packages/web/src/components/OrderTable.tsx:128:19"
    assert second.error_code == "TS2322"
    assert any("Property 'id' is optional" in line for line in second.context)

    assert third.location is None
    assert third.error_code == "TS6053"
    assert "tsconfig.base.json" in third.message
