"""The loader with no database: the load format's columns and cleaning, the refusal of
social security numbers, references, the run statuses and the folder on disk. All names
and numbers are invented.

Parity list (from the notes on the existing product's migration tool, as tests):

- A file's columns are fixed per kind; a required value missing, a wrong type or a value
  too long refuses the row, with the row, field and reason and never the value.
- Social security numbers are not stored: a column named for one refuses the file, a value
  like one refuses its row.
- Loading again changes nothing that is the same; a changed row updates only a record the
  loader made and nobody changed since (database test).
- Rows name earlier kinds by `legacy_id`; one naming nothing known is refused.
- A run keeps counts per kind and a problem list, and validating writes nothing (database
  test).
- A path that leaves the load folder is refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from connect.modules.loader.application.ports import FolderError
from connect.modules.loader.domain.format import (
    BY_KIND,
    KINDS,
    RowProblem,
    canonical,
    check_header,
    clean_row,
    references,
)
from connect.modules.loader.domain.runs import check_run_move
from connect.modules.loader.infrastructure.folder import DiskFolder
from connect.platform.common.errors import ConflictError


def test_kinds_come_after_the_kinds_they_name() -> None:
    order = [spec.kind for spec in KINDS]
    for index, spec in enumerate(KINDS):
        for column in spec.columns:
            if column.type == "ref":
                assert order.index(column.ref) < index, (spec.kind, column.name)
    assert order.index("orders") < order.index("documents")


def test_a_header_is_checked_and_refuses_social_security_numbers() -> None:
    spec = BY_KIND["contacts"]
    assert check_header(spec, ["legacy_id", "first_name", "last_name"]) == []
    problems = check_header(spec, ["legacy_id", "first_name", "last_name", "SSN", "colour"])
    assert ("SSN", "social security numbers are not stored: remove this column") in problems
    assert any(field == "colour" for field, _ in problems)
    missing = check_header(spec, ["first_name"])
    assert {field for field, _ in missing} >= {"legacy_id", "last_name"}
    assert check_header(spec, ["legacy_id", "first_name", "last_name", "social_security_no"])


def test_rows_are_typed_and_problems_never_carry_the_value() -> None:
    spec = BY_KIND["orders"]
    row = clean_row(spec, {"legacy_id": "O-1", "contact": "C-1", "self_pay": "Yes"})
    assert row["self_pay"] is True and row["order_date"] is None
    assert references(spec, row) == [("contact", "contacts", "C-1")]
    with pytest.raises(RowProblem) as found:
        clean_row(spec, {"legacy_id": "O-2", "contact": "C-1", "order_date": "03/02/2026"})
    assert found.value.field == "order_date" and "03/02" not in found.value.reason
    with pytest.raises(RowProblem) as found:
        clean_row(
            BY_KIND["contacts"],
            {"legacy_id": "C-1", "first_name": "A", "last_name": "B", "zip": "123-45-6789"},
        )
    assert found.value.field == "zip" and "123" not in found.value.reason
    with pytest.raises(RowProblem, match="legacy_id"):
        clean_row(spec, {"legacy_id": "", "contact": "C-1"})
    with pytest.raises(RowProblem, match="required"):
        clean_row(spec, {"legacy_id": "O-3"})
    lines = clean_row(
        BY_KIND["fee_lines"],
        {
            "legacy_id": "FL",
            "schedule": "S",
            "code": "A",
            "charge_cents": "100",
            "modifiers": "RR|KX",
        },
    )
    assert lines["modifiers"] == ["RR", "KX"]
    assert canonical(BY_KIND["fee_lines"], lines) == canonical(BY_KIND["fee_lines"], dict(lines))


def test_a_document_row_names_its_owner_and_checksum() -> None:
    spec = BY_KIND["documents"]
    row = {
        "legacy_id": "D",
        "owner_kind": "order",
        "owner": "O-1",
        "kind": "OT",
        "file": "files/a.pdf",
        "content_type": "application/pdf",
        "sha256": "A" * 64,
    }
    cleaned = clean_row(spec, row)
    assert cleaned["sha256"] == "a" * 64
    assert references(spec, cleaned) == [("owner", "orders", "O-1")]
    with pytest.raises(RowProblem, match="contact or an order"):
        clean_row(spec, {**row, "owner_kind": "vendor"})


def test_run_statuses_follow_the_table() -> None:
    check_run_move("planned", "validating")
    check_run_move("validated", "loading")
    with pytest.raises(ConflictError):
        check_run_move("done", "loading")
    with pytest.raises(ConflictError):
        check_run_move("planned", "loading")


def test_the_folder_keeps_paths_inside_it(tmp_path: Path) -> None:
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "a.pdf").write_bytes(b"%PDF")
    (tmp_path / "vendors.csv").write_text("legacy_id,name\nV-1,Sample\n\n", encoding="utf-8")
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    folder = DiskFolder(tmp_path)
    assert folder.file_bytes("files/a.pdf") == b"%PDF"
    _sha, header, rows = folder.read("vendors.csv")
    assert header == ["legacy_id", "name"] and rows == [{"legacy_id": "V-1", "name": "Sample"}]
    for path in ("../outside.txt", "/etc/passwd", "C:/x", "files/none.pdf"):
        with pytest.raises(FolderError):
            folder.file_bytes(path)
    with pytest.raises(FolderError):
        folder.manifest()
