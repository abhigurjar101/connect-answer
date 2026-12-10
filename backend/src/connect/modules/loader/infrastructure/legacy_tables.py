"""A folder of the existing product's table exports, read as a load folder.

The folder holds `<table>.csv` files (see `domain/legacy_tables.py` for which tables and
what each gives). They are translated in memory into the neutral `order_types` and
`order_type_ai_configs` files; the manifest is made here from them. Nothing is written to
disk and no value is printed: the loader checks and keeps the rows as drafts as it does a
load folder's.
"""

from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path
from typing import Any

from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.format import BY_KIND, FORMAT
from connect.modules.loader.domain.legacy_tables import LEGACY_TABLES, translate
from connect.modules.loader.infrastructure.folder import DiskFolder

SOURCE_SYSTEM = "existing product tables"


class LegacyTablesFolder:
    def __init__(self, path: Path) -> None:
        disk = DiskFolder(path)
        self._name = disk.name
        tables: dict[str, list[dict[str, str]]] = {}
        for table in LEGACY_TABLES:
            if (path / f"{table}.csv").is_file():
                _sha, _header, rows = disk.read(f"{table}.csv")
                tables[table] = rows
        if "order_type_ref" not in tables:
            raise FolderError("the folder has no order_type_ref.csv")
        translation = translate(tables)
        self.notes = list(translation.notes)
        self._files: dict[str, tuple[str, list[str], list[dict[str, str]]]] = {}
        for kind, rows in translation.rows.items():
            spec = BY_KIND[kind]
            header = ["legacy_id", *(c.name for c in spec.columns)]
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(header)
            for row in rows:
                writer.writerow([row.get(c, "") for c in header])
            sha = hashlib.sha256(out.getvalue().encode("utf-8")).hexdigest()
            self._files[spec.file] = (
                sha,
                header,
                [{c: r.get(c, "") for c in header} for r in rows],
            )
        self._kinds = {BY_KIND[k].file: k for k in translation.rows}

    @property
    def name(self) -> str:
        return f"{self._name} (existing product tables)"

    def manifest(self) -> tuple[str, Any]:
        found = {
            "format": FORMAT,
            "source_system": SOURCE_SYSTEM,
            "files": [
                {"kind": self._kinds[file], "file": file, "rows": len(rows), "sha256": sha}
                for file, (sha, _header, rows) in self._files.items()
            ],
        }
        return hashlib.sha256(repr(found).encode()).hexdigest(), found

    def read(self, file: str) -> tuple[str, list[str], list[dict[str, str]]]:
        if file not in self._files:
            raise FolderError(f"{file[:80]} is not made from the existing product's tables")
        sha, header, rows = self._files[file]
        return sha, list(header), [dict(r) for r in rows]

    def file_bytes(self, path: str) -> bytes:
        raise FolderError("the existing product's tables carry no document files")
