"""Tests for transparent compressed log and ZIP archive ingestion (`io_utils`)."""

from __future__ import annotations

import bz2
import gzip
import lzma
import zipfile
from pathlib import Path

import pytest

from ci_triage.io_utils import (
    DEFAULT_MAX_ARCHIVE_BYTES,
    DEFAULT_MAX_LOG_BYTES,
    extract_zip_logs,
    is_zip_path,
    read_log_bytes,
)

SAMPLE_LOG = b"FAILED tests/test_app.py::test_login - AssertionError: 200 != 401\n"


def test_default_limits() -> None:
    assert DEFAULT_MAX_LOG_BYTES == 50 * 1024 * 1024
    assert DEFAULT_MAX_ARCHIVE_BYTES == 100 * 1024 * 1024


def test_is_zip_path_suffix_and_magic(tmp_path: Path) -> None:
    assert is_zip_path(tmp_path / "missing.zip") is True
    assert is_zip_path(tmp_path / "UPPER.ZIP") is True
    assert is_zip_path(tmp_path / "missing.log") is False
    assert is_zip_path(tmp_path) is False

    plain = tmp_path / "build.log"
    plain.write_bytes(SAMPLE_LOG)
    assert is_zip_path(plain) is False

    magic_zip = tmp_path / "artifact_without_ext"
    with zipfile.ZipFile(magic_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("job.log", SAMPLE_LOG)
    assert is_zip_path(magic_zip) is True


def test_read_log_bytes_plain_and_compressed_extensions(tmp_path: Path) -> None:
    plain = tmp_path / "plain.log"
    plain.write_bytes(SAMPLE_LOG)
    assert read_log_bytes(plain) == SAMPLE_LOG

    gz_path = tmp_path / "run.log.gz"
    gz_path.write_bytes(gzip.compress(SAMPLE_LOG))
    assert read_log_bytes(gz_path) == SAMPLE_LOG

    bz2_path = tmp_path / "run.log.bz2"
    bz2_path.write_bytes(bz2.compress(SAMPLE_LOG))
    assert read_log_bytes(bz2_path) == SAMPLE_LOG

    xz_path = tmp_path / "run.log.xz"
    xz_path.write_bytes(lzma.compress(SAMPLE_LOG))
    assert read_log_bytes(xz_path) == SAMPLE_LOG


@pytest.mark.parametrize(
    ("name", "compressor"),
    [
        ("magic_gz_noext", gzip.compress),
        ("magic_bz2.log", bz2.compress),
        ("magic_xz.dat", lzma.compress),
    ],
)
def test_read_log_bytes_magic_detection_without_extension(
    tmp_path: Path,
    name: str,
    compressor,
) -> None:
    p = tmp_path / name
    p.write_bytes(compressor(SAMPLE_LOG))
    assert read_log_bytes(p) == SAMPLE_LOG


def test_read_log_bytes_rejects_zip_and_invalid_inputs(tmp_path: Path) -> None:
    zip_file = tmp_path / "logs.zip"
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.writestr("a.log", SAMPLE_LOG)

    with pytest.raises(ValueError, match="extract_zip_logs|batch"):
        read_log_bytes(zip_file)

    noext_zip = tmp_path / "archive_blob"
    noext_zip.write_bytes(zip_file.read_bytes())
    with pytest.raises(ValueError, match="extract_zip_logs|batch"):
        read_log_bytes(noext_zip)

    with pytest.raises(FileNotFoundError):
        read_log_bytes(tmp_path / "does_not_exist.log")
    with pytest.raises(IsADirectoryError):
        read_log_bytes(tmp_path)
    with pytest.raises(ValueError, match="non-negative"):
        read_log_bytes(zip_file, max_bytes=-1)


@pytest.mark.parametrize(
    ("ext", "compressor"),
    [
        (".log", lambda b: b),
        (".gz", gzip.compress),
        (".bz2", bz2.compress),
        (".xz", lzma.compress),
    ],
)
def test_read_log_bytes_decompression_bomb_guard(
    tmp_path: Path,
    ext: str,
    compressor,
) -> None:
    exact = tmp_path / f"exact{ext}"
    exact.write_bytes(compressor(b"A" * 1024))
    assert len(read_log_bytes(exact, max_bytes=1024)) == 1024

    bomb = tmp_path / f"bomb{ext}"
    bomb.write_bytes(compressor(b"0" * (256 * 1024)))
    with pytest.raises(ValueError, match="exceeds limit"):
        read_log_bytes(bomb, max_bytes=1024)


def test_extract_zip_logs_sorted_and_filtered(tmp_path: Path) -> None:
    archive = tmp_path / "ci-logs.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("z_job/step.xml", b"<testsuite failures='1'/>")
        zf.writestr("a_job/build.log", b"ERROR build failed\n")
        zf.writestr("m_job/output.TXT", b"FAIL test_x\n")
        zf.writestr("ignored/screenshot.png", b"\x89PNG\r\n")
        zf.writestr("ignored/meta.json", b"{}")
        zf.writestr("empty_dir/", b"")

    entries = extract_zip_logs(archive)
    assert entries == [
        (f"{archive}!a_job/build.log", b"ERROR build failed\n"),
        (f"{archive}!m_job/output.TXT", b"FAIL test_x\n"),
        (f"{archive}!z_job/step.xml", b"<testsuite failures='1'/>"),
    ]


def test_extract_zip_logs_skips_unsafe_traversal_and_macosx(tmp_path: Path) -> None:
    archive = tmp_path / "mixed.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../escape.log", b"evil1")
        zf.writestr("nested/../../escape2.txt", b"evil2")
        zf.writestr("/etc/passwd.log", b"evil3")
        zf.writestr("C:/Windows/win.log", b"evil4")
        zf.writestr("..\\win_escape.log", b"evil5")
        zf.writestr("__MACOSX/._safe.log", b"junk")
        zf.writestr("sub/__MACOSX/meta.txt", b"junk2")

        symlink_info = zipfile.ZipInfo("link.log")
        symlink_info.external_attr = (0o120777 << 16)
        zf.writestr(symlink_info, b"/etc/passwd")

        zf.writestr("jobs/safe.log", SAMPLE_LOG)

    entries = extract_zip_logs(archive)
    assert entries == [(f"{archive}!jobs/safe.log", SAMPLE_LOG)]


def test_extract_zip_logs_empty_or_all_unsafe_raises(tmp_path: Path) -> None:
    only_unsafe = tmp_path / "only_unsafe.zip"
    with zipfile.ZipFile(only_unsafe, "w") as zf:
        zf.writestr("../evil.log", b"nope")
        zf.writestr("__MACOSX/._a.log", b"junk")
        zf.writestr("notes.md", b"ignored")

    with pytest.raises(ValueError, match="no supported log files"):
        extract_zip_logs(only_unsafe)

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"PK\x03\x04not-a-valid-zip")
    with pytest.raises(ValueError, match="Invalid or corrupt ZIP"):
        extract_zip_logs(corrupt)


def test_extract_zip_logs_bomb_limits_per_file_and_total(tmp_path: Path) -> None:
    per_file_bomb = tmp_path / "per_file_bomb.zip"
    with zipfile.ZipFile(per_file_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.log", b"Z" * (128 * 1024))

    with pytest.raises(ValueError, match="per-file limit"):
        extract_zip_logs(per_file_bomb, max_bytes_per_file=1024, max_total_bytes=4096)

    total_bomb = tmp_path / "total_bomb.zip"
    with zipfile.ZipFile(total_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("01.log", b"A" * 500)
        zf.writestr("02.log", b"B" * 500)
        zf.writestr("03.log", b"C" * 500)

    with pytest.raises(ValueError, match="archive limit"):
        extract_zip_logs(total_bomb, max_bytes_per_file=1024, max_total_bytes=1024)

    # Exact total boundary succeeds
    entries = extract_zip_logs(total_bomb, max_bytes_per_file=500, max_total_bytes=1500)
    assert len(entries) == 3
    assert sum(len(raw) for _, raw in entries) == 1500
