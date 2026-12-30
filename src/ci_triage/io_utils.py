"""Transparent compressed log and ZIP archive ingestion with bomb protection.

Supports plain files, gzip (`.gz`), bzip2 (`.bz2`), xz/lzma (`.xz`), and `.zip`
archives using Python 3.11+ standard library modules only. Compression format is
detected by magic bytes so files without standard extensions are still handled
transparently. All decompression uses bounded streaming reads to defend against
decompression bombs.
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import stat
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import BinaryIO

DEFAULT_MAX_LOG_BYTES: int = 50 * 1024 * 1024  # 50 MiB
DEFAULT_MAX_ARCHIVE_BYTES: int = 100 * 1024 * 1024  # 100 MiB
SUPPORTED_ARCHIVE_EXTENSIONS: frozenset[str] = frozenset({".log", ".txt", ".xml"})

_CHUNK_SIZE: int = 64 * 1024
_GZIP_MAGIC: bytes = b"\x1f\x8b"
_BZ2_MAGIC: bytes = b"BZh"
_XZ_MAGIC: bytes = b"\xfd7zXZ\x00"
_ZIP_MAGICS: tuple[bytes, ...] = (b"PK\x03\x04", b"PK\x05\x06")

__all__ = [
    "DEFAULT_MAX_ARCHIVE_BYTES",
    "DEFAULT_MAX_LOG_BYTES",
    "SUPPORTED_ARCHIVE_EXTENSIONS",
    "extract_zip_logs",
    "is_zip_path",
    "read_log_bytes",
]


def _read_magic(path: Path, size: int = 6) -> bytes:
    with path.open("rb") as fh:
        return fh.read(size)


def is_zip_path(path: Path) -> bool:
    """Return True if *path* has a `.zip` suffix or a ZIP magic header."""
    p = Path(path)
    if p.suffix.lower() == ".zip":
        return True
    if not p.is_file():
        return False
    try:
        head = _read_magic(p, 4)
    except OSError:
        return False
    return head in _ZIP_MAGICS


def _read_stream_bounded(stream: BinaryIO, max_bytes: int, *, label: str) -> bytes:
    """Read *stream* in chunks, raising `ValueError` if it exceeds *max_bytes*."""
    chunks: list[bytes] = []
    total = 0
    while True:
        to_read = min(_CHUNK_SIZE, max_bytes - total + 1)
        chunk = stream.read(to_read)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(
                f"Decompressed size of '{label}' exceeds limit of {max_bytes} bytes "
                "(possible decompression bomb)."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def read_log_bytes(path: Path, *, max_bytes: int = DEFAULT_MAX_LOG_BYTES) -> bytes:
    """Read a plain or compressed (`.gz`, `.bz2`, `.xz`) log file with size guard."""
    if max_bytes < 0:
        raise ValueError(f"max_bytes must be non-negative, got {max_bytes}.")

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Log file not found: {p}")
    if p.is_dir():
        raise IsADirectoryError(f"Expected a file but got a directory: {p}")
    if is_zip_path(p):
        raise ValueError(
            f"ZIP archive '{p}' cannot be read as a single log; "
            "use extract_zip_logs() or 'ci-triage batch' instead."
        )

    head = _read_magic(p, 6)
    opener = (
        gzip.open if head.startswith(_GZIP_MAGIC)
        else bz2.open if head.startswith(_BZ2_MAGIC)
        else lzma.open if head.startswith(_XZ_MAGIC)
        else None
    )
    try:
        cm = opener(p, "rb") if opener is not None else p.open("rb")
        with cm as stream:
            return _read_stream_bounded(stream, max_bytes, label=str(p))
    except (gzip.BadGzipFile, lzma.LZMAError, zlib.error, EOFError) as exc:
        raise ValueError(f"Failed to decompress log '{p}': {exc}") from exc


def _is_safe_archive_member(info: zipfile.ZipInfo) -> bool:
    """Return True if a ZIP member is a regular safe file (no traversal/junk)."""
    name = info.filename
    if not name or info.is_dir() or name.endswith(("/", "\\")) or "\x00" in name:
        return False

    # Reject Unix symlinks packed inside ZIP archives.
    mode = info.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        return False

    normalized = name.replace("\\", "/")
    if normalized.startswith("/"):
        return False
    if len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha():
        return False

    parts = PurePosixPath(normalized).parts
    if not parts or ".." in parts or "__MACOSX" in parts:
        return False

    return PurePosixPath(normalized).suffix.lower() in SUPPORTED_ARCHIVE_EXTENSIONS


def extract_zip_logs(
    zip_path: Path,
    *,
    max_bytes_per_file: int = DEFAULT_MAX_LOG_BYTES,
    max_total_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
) -> list[tuple[str, bytes]]:
    """Extract supported log files (`*.log`, `*.txt`, `*.xml`) from a ZIP archive.

    Members are returned in deterministic sorted order by archive member name as
    `(f"{zip_path}!{member_name}", raw_bytes)` tuples. Unsafe traversal paths
    (`..`, absolute paths, `__MACOSX/`, symlinks) are skipped. Both per-file and
    aggregate byte limits are enforced via streaming reads without trusting ZIP
    header metadata.
    """
    if max_bytes_per_file < 0 or max_total_bytes < 0:
        raise ValueError("max_bytes_per_file and max_total_bytes must be non-negative.")

    p = Path(zip_path)
    if not p.exists():
        raise FileNotFoundError(f"ZIP archive not found: {p}")
    if p.is_dir():
        raise IsADirectoryError(f"Expected a file but got a directory: {p}")

    extracted: list[tuple[str, bytes]] = []
    total_bytes = 0

    try:
        with zipfile.ZipFile(p, "r") as zf:
            members = sorted(zf.infolist(), key=lambda item: item.filename)
            for info in members:
                if not _is_safe_archive_member(info):
                    continue

                chunks: list[bytes] = []
                file_bytes = 0
                with zf.open(info, "r") as stream:
                    while True:
                        rem_file = max_bytes_per_file - file_bytes
                        rem_total = max_total_bytes - total_bytes
                        to_read = min(_CHUNK_SIZE, min(rem_file, rem_total) + 1)
                        chunk = stream.read(to_read)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if file_bytes > max_bytes_per_file:
                            raise ValueError(
                                f"Archive member '{info.filename}' in '{p}' exceeds "
                                f"per-file limit of {max_bytes_per_file} bytes "
                                "(possible decompression bomb)."
                            )
                        if total_bytes > max_total_bytes:
                            raise ValueError(
                                f"Total decompressed size of '{p}' exceeds archive "
                                f"limit of {max_total_bytes} bytes "
                                "(possible decompression bomb)."
                            )
                        chunks.append(chunk)

                extracted.append((f"{p}!{info.filename}", b"".join(chunks)))
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise ValueError(f"Invalid or corrupt ZIP archive '{p}': {exc}") from exc

    if not extracted:
        exts = ", ".join(sorted(SUPPORTED_ARCHIVE_EXTENSIONS))
        raise ValueError(
            f"ZIP archive '{p}' contains no supported log files ({exts})."
        )
    return extracted
