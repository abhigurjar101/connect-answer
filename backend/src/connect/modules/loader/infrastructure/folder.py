"""A load folder on disk: the manifest, the CSV files and the files documents name.

Every path is taken relative to the folder and must stay inside it; a link or `..` that
leaves it is refused. CSV files are UTF-8 (a byte order mark is allowed) with a header row.
Error words name the file, never a value in it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.format import MANIFEST

MAX_FILE = 512 * 1024 * 1024
MAX_DOCUMENT = 25 * 1024 * 1024


class DiskFolder:
    def __init__(self, path: Path) -> None:
        self._root = path.resolve()
        if not self._root.is_dir():
            raise FolderError("the load folder is not a folder")

    @property
    def name(self) -> str:
        return self._root.name

    def _inside(self, relative: str, *, limit: int) -> Path:
        if not relative or relative.startswith(("/", "\\")) or ":" in relative:
            raise FolderError(f"{relative[:80]} is not a path inside the load folder")
        path = (self._root / relative).resolve()
        if not path.is_relative_to(self._root):
            raise FolderError(f"{relative[:80]} is not a path inside the load folder")
        if not path.is_file():
            raise FolderError(f"{relative[:80]} is not in the load folder")
        if path.stat().st_size > limit:
            raise FolderError(f"{relative[:80]} is too large")
        return path

    def manifest(self) -> tuple[str, Any]:
        data = self._inside(MANIFEST, limit=4 * 1024 * 1024).read_bytes()
        try:
            return hashlib.sha256(data).hexdigest(), json.loads(data.decode("utf-8-sig"))
        except UnicodeDecodeError, json.JSONDecodeError:
            raise FolderError("the manifest is not JSON in UTF-8") from None

    def read(self, file: str) -> tuple[str, list[str], list[dict[str, str]]]:
        data = self._inside(file, limit=MAX_FILE).read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise FolderError(f"{file} is not UTF-8") from None
        reader = csv.reader(io.StringIO(text, newline=""))
        try:
            rows = list(reader)
        except csv.Error:
            raise FolderError(f"{file} is not a CSV file") from None
        if not rows:
            raise FolderError(f"{file} has no header row")
        header = [h.strip() for h in rows[0]]
        found: list[dict[str, str]] = []
        for index, row in enumerate(rows[1:], start=2):
            if not any(cell.strip() for cell in row):
                continue
            if len(row) != len(header):
                raise FolderError(
                    f"{file} line {index} has {len(row)} cells, the header {len(header)}"
                )
            found.append(dict(zip(header, row, strict=True)))
        return hashlib.sha256(data).hexdigest(), header, found

    def file_bytes(self, path: str) -> bytes:
        return self._inside(path, limit=MAX_DOCUMENT).read_bytes()
