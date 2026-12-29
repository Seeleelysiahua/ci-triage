"""Unit tests for the Cargo/rustc parser (`ci_triage.parsers.cargo_parser`)."""

from __future__ import annotations

from pathlib import Path

from ci_triage.analyzer import analyze_text

FIXTURES = Path(__file__).parent / "fixtures" / "cargo"


def test_cargo_build_noisy_compiler_errors() -> None:
    raw = (FIXTURES / "cargo_build_noisy.log").read_bytes()
    report = analyze_text(raw, source="cargo_build_noisy.log")

    assert report.status == "failed"
    assert report.frameworks == ["cargo"]
    assert report.summary.raw_lines > 3000
    # Must extract 2 compiler errors and ignore the wrapper "could not compile" summary
    assert report.summary.unique_failures == 2

    e1, e2 = report.failures
    assert e1.error_code == "E0382"
    assert e1.location is not None
    assert e1.location.format() == "crates/engine/src/worker.rs:84:19"
    assert "borrow of moved value" in e1.message
    assert e1.step == "Cargo build workspace"

    assert e2.error_code == "E0308"
    assert e2.location is not None
    assert e2.location.format() == "crates/engine/src/scheduler.rs:142:28"
    assert "mismatched types" in e2.message


def test_cargo_test_modern_and_classic_panics() -> None:
    raw = (FIXTURES / "cargo_test_panics.log").read_bytes()
    report = analyze_text(raw, source="cargo_test_panics.log", max_context=12)

    assert report.status == "failed"
    assert report.frameworks == ["cargo"]
    assert report.summary.unique_failures == 2

    t1, t2 = report.failures
    assert t1.target == "engine::retry::tests::test_backoff_cap"
    assert t1.location is not None
    assert t1.location.format() == "crates/engine/src/retry.rs:51:9"
    assert "assertion `left == right` failed" in t1.message
    # /rustc/ frames should be folded
    assert any("library/runtime frames folded" in line for line in t1.context)

    assert t2.target == "storage::wal::tests::test_crc_mismatch"
    assert t2.location is not None
    assert t2.location.format() == "crates/storage/src/wal.rs:118:13"
    assert "CRC header verification failed" in t2.message
