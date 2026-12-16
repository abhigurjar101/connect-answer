"""Hardened ZIP archive extraction protecting against zip bombs and path traversal."""

from __future__ import annotations

import io
import os
import posixpath
import zipfile

from connect.modules.importing.domain.security import ALLOWED_EXTENSIONS, BLOCKED_EXTENSIONS
from connect.platform.common.errors import ValidationError

MAX_ARCHIVE_ENTRIES = 100
MAX_UNPACKED_BYTES = 100_000_000
MAX_COMPRESSION_RATIO = 100


def extract_safe_archive(
    data: bytes,
    *,
    depth: int = 0,
    max_depth: int = 2,
) -> list[tuple[str, bytes]]:
    if depth > max_depth:
        raise ValidationError("nested compressed archives exceed maximum depth")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValidationError("this compressed archive could not be opened") from exc

    extracted: list[tuple[str, bytes]] = []
    total_unpacked = 0
    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ValidationError(
                f"archive contains too many files (maximum {MAX_ARCHIVE_ENTRIES})"
            )
        for info in infos:
            norm_path = posixpath.normpath(info.filename.replace("\\", "/"))
            if norm_path.startswith(("/", "../")) or "/../" in norm_path:
                raise ValidationError("archive contains an unsafe file path")
            basename = os.path.basename(norm_path)
            if not basename or basename.startswith("."):
                continue
            _, ext = os.path.splitext(basename.lower())
            if ext in BLOCKED_EXTENSIONS:
                raise ValidationError(f"archive contains blocked executable file: {basename}")
            if ext not in ALLOWED_EXTENSIONS:
                continue

            ratio = info.file_size / info.compress_size if info.compress_size > 0 else 0
            if ratio > MAX_COMPRESSION_RATIO:
                raise ValidationError("archive compression ratio exceeds safety limit")
            total_unpacked += info.file_size
            if total_unpacked > MAX_UNPACKED_BYTES:
                raise ValidationError("archive uncompressed size exceeds safety limit")

            content = archive.read(info.filename)
            if len(content) > MAX_UNPACKED_BYTES:
                raise ValidationError("archive entry exceeds safety size limit")
            if ext == ".zip":
                nested = extract_safe_archive(content, depth=depth + 1, max_depth=max_depth)
                extracted.extend(nested)
            else:
                extracted.append((basename[:255], content))

    if not extracted:
        raise ValidationError("no supported files found inside this archive")
    return extracted
