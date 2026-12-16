"""Document parsers: Word (.docx) and native text-layer PDF (.pdf)."""

from __future__ import annotations

import io

from connect.modules.importing.domain.analyzer import ParsedTable, detect_header_and_clean
from connect.modules.importing.infrastructure.parsers.structured import parse_html_or_text
from connect.modules.importing.infrastructure.parsers.tabular import MAX_COLUMNS, check_zip_bounds
from connect.platform.common.errors import ValidationError

MAX_PDF_PAGES = 100


def parse_docx(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    import docx

    check_zip_bounds(data)
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ValidationError("this Word file could not be opened") from exc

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
    if tables:
        return tables

    paragraph_text = "\n".join(p.text for p in document.paragraphs if p.text.strip())
    if not paragraph_text:
        raise ValidationError("this Word document is empty")
    return parse_html_or_text(paragraph_text.encode("utf-8"), is_html=False, max_rows=max_rows)


def parse_pdf_text_layer(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    """Read native PDF text layer; returns empty list for scanned/image PDFs so OCR runs."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValidationError("this PDF is locked with a password")
        sample_pages = reader.pages[:MAX_PDF_PAGES]
        pages = [page.extract_text() or "" for page in sample_pages]
        has_images = any(bool(getattr(page, "images", ())) for page in sample_pages[:10])
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("this PDF could not be read") from exc

    combined = "\n".join(pages).strip()
    if len(combined) < 40:
        # Scanned PDF or image-only PDF: return empty so pipeline invokes OCR extractor.
        return []
    try:
        tables = parse_html_or_text(combined.encode("utf-8"), is_html=False, max_rows=max_rows)
    except ValidationError:
        if has_images:
            return []
        raise
    if has_images and not any(len(t.headers) >= 2 and len(t.rows) >= 1 for t in tables):
        return []
    return tables
