"""A report's rows as an Excel workbook or a printable PDF.

The cells are the same as the CSV's (`csv_cell`): money in dollars, dates as dates, and
text a spreadsheet can never run as a formula. The PDF is written by hand (no library):
landscape Letter pages in Helvetica, a heading and the date on each page, long cells
shortened. Nothing here logs a cell.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font

from connect.modules.reporting.domain.reports import Column, Row, csv_cell

PAGE_W, PAGE_H = 792, 612
MARGIN = 36
LINE = 12
FONT = 8
MAX_ROWS_PDF = 5000


def xlsx_bytes(title: str, columns: Sequence[Column], rows: Sequence[Row]) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = title[:31] or "Report"
    sheet.append([c.label for c in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        values: list[object] = []
        for column in columns:
            text = csv_cell(row.get(column.name), column.type)
            if column.type in ("integer", "money") and text:
                try:
                    values.append(float(text) if column.type == "money" else int(text))
                    continue
                except ValueError:
                    pass
            values.append(text)
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _pdf_text(text: str) -> str:
    safe = text.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _fit(text: str, width: float) -> str:
    most = max(3, int(width / (FONT * 0.5)))
    return text if len(text) <= most else text[: most - 1] + "~"


def pdf_bytes(title: str, columns: Sequence[Column], rows: Sequence[Row]) -> bytes:
    usable = PAGE_W - 2 * MARGIN
    width = usable / max(1, len(columns))
    per_page = int((PAGE_H - 2 * MARGIN - 3 * LINE) / LINE)
    shown = list(rows[:MAX_ROWS_PDF])
    pages: list[list[Row]] = [shown[i : i + per_page] for i in range(0, len(shown), per_page)] or [
        []
    ]
    today = date.today().isoformat()
    streams: list[bytes] = []
    for number, page in enumerate(pages, start=1):
        ops: list[str] = [
            "BT",
            f"/F2 12 Tf {MARGIN} {PAGE_H - MARGIN} Td ({_pdf_text(_fit(title, usable))}) Tj",
            "ET",
        ]
        ops += [
            "BT",
            f"/F1 {FONT} Tf {MARGIN} {MARGIN - 14} Td "
            f"({_pdf_text(f'{today}   Page {number} of {len(pages)}   {len(rows)} rows')}) Tj",
            "ET",
        ]
        y = PAGE_H - MARGIN - 2 * LINE
        for index, column in enumerate(columns):
            ops.append(
                f"BT /F2 {FONT} Tf {MARGIN + index * width:.1f} {y} Td "
                f"({_pdf_text(_fit(column.label, width))}) Tj ET"
            )
        for row in page:
            y -= LINE
            for index, column in enumerate(columns):
                cell = csv_cell(row.get(column.name), column.type)
                ops.append(
                    f"BT /F1 {FONT} Tf {MARGIN + index * width:.1f} {y} Td "
                    f"({_pdf_text(_fit(cell, width))}) Tj ET"
                )
        streams.append("\n".join(ops).encode("latin-1"))

    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(streams))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )
    for pid, stream in zip(page_ids, streams, strict=True):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {pid + 1} 0 R >>".encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return out.getvalue()
