"""Unit tests for the log noise cleaning engine (`ci_triage.cleaner`)."""

from __future__ import annotations

from datetime import timezone

from ci_triage.cleaner import clean_log, strip_ansi


def test_strip_ansi_removes_sgr_csi_and_osc() -> None:
    raw = "\x1b[31;1mERROR\x1b[0m: \x1b]8;;https://example.com\x07link\x1b]8;;\x07 done\x1b[K"
    assert strip_ansi(raw) == "ERROR: link done"


def test_clean_log_strips_gha_timestamps_groups_and_annotations() -> None:
    raw = (
        "2026-04-12T10:00:00.1234567Z ##[group]Install deps\n"
        "2026-04-12T10:00:00.2000000Z ##[command]pip install -e .\n"
        "2026-04-12T10:00:01.0000000Z ##[debug]internal debug noise\n"
        "2026-04-12T10:00:01.5000000Z   ━━━━━━━━━━━━━━━━━━━━ 50% 12.0 MB/s\n"
        "2026-04-12T10:00:02.0000000Z ##[warning]Deprecated option\n"
        "2026-04-12T10:00:03.2500000Z ##[error]Build failed\n"
        "2026-04-12T10:00:03.3000000Z ##[endgroup]\n"
    )
    cleaned = clean_log(raw, source="ci.log", parse_timestamps=True)

    assert cleaned.has_timestamps is True
    assert cleaned.raw_line_count == 7
    assert len(cleaned.groups) == 1
    grp = cleaned.groups[0]
    assert grp.name == "Install deps"
    assert grp.command == "pip install -e ."
    assert grp.start_time is not None and grp.start_time.tzinfo == timezone.utc
    assert grp.duration_ms is not None and 3100 <= grp.duration_ms <= 3300

    # Group markers, debug lines, and progress bar should be stripped
    texts = [line.text for line in cleaned.lines]
    assert texts == ["pip install -e .", "Deprecated option", "Build failed"]
    assert cleaned.lines[0].annotation == "command"
    assert cleaned.lines[1].annotation == "warning"
    assert cleaned.lines[2].annotation == "error"
    assert cleaned.lines[2].group == "Install deps"
    assert cleaned.lines[2].raw_line_no == 6
    assert cleaned.noise_lines_removed == 4


def test_clean_log_resolves_carriage_returns_and_collapses_blanks() -> None:
    raw = (
        "Downloading 10%\rDownloading 50%\rInstalled package ok\r\n"
        "\r\n"
        "\r\n"
        "\r\n"
        "⠋ Installing...\n"
        "Done\n"
    )
    cleaned = clean_log(raw)
    assert [line.text for line in cleaned.lines] == [
        "Installed package ok",
        "",
        "Done",
    ]
    assert cleaned.noise_lines_removed == 3


def test_clean_log_handles_malformed_utf8_and_nul_bytes() -> None:
    raw = b"\xef\xbb\xbfhello\x00world\n\xff\xfeinvalid-utf8\nok\n"
    cleaned = clean_log(raw, source="corrupt.log")
    assert cleaned.raw_line_count == 3
    assert cleaned.lines[0].text == "helloworld"
    assert "\ufffd" in cleaned.lines[1].text
    assert cleaned.lines[2].text == "ok"
