"""A staged batch as a load folder of one file, so `LoaderService` checks and loads it with
its own rules.

The manifest is made here from the batch: its kind, the file `<kind>.csv` made from the
mapped rows, their count and checksum. Rows are numbered by the loader as they come (the
first is 2); `line_of` turns that number back into the row's line in the staged file.
Document files are read beside the staged file in its bucket; a batch uploaded from a
computer has no files beside it, so its document rows are refused with that reason.
"""

from __future__ import annotations

import csv
import hashlib
import io
import posixpath
from collections.abc import Sequence
from typing import Any

from connect.integrations.ports import DocumentSource, OutsideSystemError
from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.format import BY_KIND, FORMAT
from connect.modules.loader.domain.staging import Batch, StagedRow, mapped_header, mapped_row

MAX_DOCUMENT = 25 * 1024 * 1024


class BatchFolder:
    def __init__(
        self,
        batch: Batch,
        rows: Sequence[StagedRow],
        *,
        documents: DocumentSource | None = None,
    ) -> None:
        self._batch = batch
        self._spec = BY_KIND[batch.kind]
        self._documents = documents
        self._lines = [row.line for row in rows]
        columns = mapped_header(batch.header, batch.mapping)
        self._header = columns
        self._rows = [mapped_row(batch.header, batch.mapping, row.cells) for row in rows]
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(columns)
        for row in self._rows:
            writer.writerow([row.get(c, "") for c in columns])
        self._sha = hashlib.sha256(out.getvalue().encode("utf-8")).hexdigest()

    @property
    def name(self) -> str:
        return f"staged batch {self._batch.id}"

    def line_of(self, number: int) -> int:
        """The staged line of the loader's row number; 0 for the file, 1 for the header."""
        if number < 2:
            return number
        index = number - 2
        return self._lines[index] if index < len(self._lines) else 0

    def manifest(self) -> tuple[str, Any]:
        source = "Amazon S3" if self._batch.source == "s3" else "staff upload"
        found = {
            "format": FORMAT,
            "source_system": source,
            "files": [
                {
                    "kind": self._spec.kind,
                    "file": self._spec.file,
                    "rows": len(self._rows),
                    "sha256": self._sha,
                }
            ],
        }
        return hashlib.sha256(repr(found).encode()).hexdigest(), found

    def read(self, file: str) -> tuple[str, list[str], list[dict[str, str]]]:
        if file != self._spec.file:
            raise FolderError(f"{file[:80]} is not in this batch")
        return self._sha, list(self._header), [dict(row) for row in self._rows]

    def file_bytes(self, path: str) -> bytes:
        if self._documents is None or not self._batch.source_key:
            raise FolderError(
                "document files are read from a bucket: stage this file from Amazon S3"
            )
        clean = path.replace("\\", "/")
        if (
            not clean
            or clean.startswith("/")
            or ":" in clean
            or any(part in ("..", "") for part in clean.split("/"))
        ):
            raise FolderError(f"{path[:80]} is not a path beside the staged file")
        base = posixpath.dirname(self._batch.source_key)
        key = f"{base}/{clean}" if base else clean
        try:
            data = self._documents.fetch(key)
        except OutsideSystemError:
            raise FolderError(f"{path[:80]} could not be read from the bucket") from None
        if len(data) > MAX_DOCUMENT:
            raise FolderError(f"{path[:80]} is too large")
        return data
