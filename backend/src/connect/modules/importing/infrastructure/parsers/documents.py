"""Document parsers: Word (.docx) and native text-layer PDF (.pdf)."""

from __future__ import annotations

import io

from connect.modules.importing.domain.analyzer import ParsedTable, detect_header_and_clean
from connect.modules.importing.infrastructure.document_text import (
    MAX_PDF_PAGES,
    open_word_document,
    word_content,
)
from connect.modules.importing.infrastructure.parsers.structured import parse_html_or_text
from connect.modules.importing.infrastructure.parsers.tabular import MAX_COLUMNS
from connect.platform.common.errors import ValidationError

type DocumentEntry = tuple[str, bytes, list[ParsedTable]]


def parse_docx(filename: str, data: bytes, *, max_rows: int) -> list[DocumentEntry]:
    document = open_word_document(data)
    content = word_content(document)
    if content.warnings:
        raise ValidationError(content.warnings[0])
    tables: list[ParsedTable] = []
    for idx, table in enumerate(document.tables, start=1):
        rows = [
            [cell.text.strip()[:2000] for cell in row.cells[:MAX_COLUMNS]] for row in table.rows
        ]
        if any(any(c for c in r) for r in rows):
            tables.append(
                detect_header_and_clean(
                    rows,
                    sheet_name=f"Table {idx}",
                    detected_encoding="docx",
                    max_rows=max_rows,
                    max_columns=MAX_COLUMNS,
                )
            )
    paragraph_text = "\n".join(p.text for p in document.paragraphs if p.text.strip())
    if paragraph_text:
        tables.extend(parse_html_or_text(paragraph_text.encode(), is_html=False, max_rows=max_rows))
    entries: list[DocumentEntry] = [(filename, data, tables)] if tables else []
    for index, scan in enumerate(content.scans, 1):
        entries.append((f"{index}-{scan.filename}", scan.data, []))
    if not entries:
        raise ValidationError("This Word document contains no readable contacts or inline scans.")
    return entries


def parse_pdf(filename: str, data: bytes, *, max_rows: int) -> list[DocumentEntry]:
    """Send only pages containing images to OCR, even when native rows were found."""
    from pypdf import PdfReader, PdfWriter

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValidationError("this PDF is locked with a password")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValidationError(f"Split this PDF into files of at most {MAX_PDF_PAGES} pages.")
        pages: list[str] = []
        scans: list[int] = []
        for index, page in enumerate(reader.pages):
            pages.append(page.extract_text() or "")
            if page.images:
                scans.append(index)
        scan_data = data
        if scans and len(scans) != len(pages):
            writer = PdfWriter()
            for index in scans:
                writer.add_page(reader.pages[index])
            out = io.BytesIO()
            writer.write(out)
            scan_data = out.getvalue()
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("this PDF could not be read") from exc

    combined = "\n\n".join(pages).strip()
    tables = (
        parse_html_or_text(combined.encode(), is_html=False, max_rows=max_rows) if combined else []
    )
    entries: list[DocumentEntry] = [(filename, data, tables)] if tables else []
    if scans or not tables:
        entries.append((filename, scan_data, []))
    return entries
