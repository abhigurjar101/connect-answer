"""[PARSER ROUTER] Composite FileParserPort dispatching uploads safely in worker threads (D28)."""

from __future__ import annotations

import asyncio
import os

from connect.modules.importing.domain.analyzer import ParsedTable
from connect.modules.importing.infrastructure.document_text import extract_text, rtf_text
from connect.modules.importing.infrastructure.parsers.archive import extract_safe_archive
from connect.modules.importing.infrastructure.parsers.documents import (
    parse_docx,
    parse_pdf,
)
from connect.modules.importing.infrastructure.parsers.structured import (
    parse_html_or_text,
    parse_json_data,
    parse_vcards,
    parse_xml_data,
)
from connect.modules.importing.infrastructure.parsers.tabular import (
    decode_bytes,
    parse_delimited,
    parse_ods,
    parse_xls,
    parse_xlsx,
)
from connect.platform.common.errors import ValidationError

_IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".gif", ".heic"}
)


class CompositeFileParser:
    """Routes each file to deterministic parsers or signals OCR extraction when needed."""

    def extract_plain_text(self, *, filename: str, data: bytes) -> str:
        """Return readable document text when available (for clinical lead-import checks)."""
        try:
            return extract_text(filename, data).text
        except ValidationError:
            return ""

    async def parse(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str = "",
        max_rows: int = 100_000,
    ) -> list[tuple[str, bytes, list[ParsedTable]]]:
        del mime_type
        return await asyncio.to_thread(self._parse_sync, filename, data, max_rows)

    def _parse_sync(
        self, filename: str, data: bytes, max_rows: int
    ) -> list[tuple[str, bytes, list[ParsedTable]]]:
        lower = filename.strip().lower()
        _, ext = os.path.splitext(lower)

        if ext == ".zip":
            entries = extract_safe_archive(data)
            out: list[tuple[str, bytes, list[ParsedTable]]] = []
            for inner_name, inner_bytes in entries:
                out.extend(self._parse_sync(inner_name, inner_bytes, max_rows))
            return out

        if ext in _IMAGE_EXTENSIONS:
            # Image files have no deterministic table layer -> empty tables triggers OCR extractor.
            return [(filename, data, [])]

        if ext in (".xlsx", ".xlsm") or (not ext and data[:4] == b"PK\x03\x04"):
            return [(filename, data, parse_xlsx(data, max_rows=max_rows))]
        if ext == ".xls":
            return [(filename, data, parse_xls(data, max_rows=max_rows))]
        if ext == ".ods":
            return [(filename, data, parse_ods(data, max_rows=max_rows))]
        if ext == ".docx":
            return parse_docx(filename, data, max_rows=max_rows)
        if ext == ".pdf" or data.lstrip()[:5] == b"%PDF-":
            return parse_pdf(filename, data, max_rows=max_rows)
        if ext == ".vcf":
            return [(filename, data, parse_vcards(data, max_rows=max_rows))]
        if ext in (".json", ".jsonl", ".ndjson"):
            return [(filename, data, parse_json_data(data, max_rows=max_rows))]
        if ext == ".xml":
            return [(filename, data, parse_xml_data(data, max_rows=max_rows))]
        if ext in (".html", ".htm"):
            return [(filename, data, parse_html_or_text(data, is_html=True, max_rows=max_rows))]
        if ext in (".csv", ".tsv", ".tab"):
            return [(filename, data, parse_delimited(data, max_rows=max_rows))]
        if ext == ".rtf" or data[:5] == b"{\\rtf":
            plain = rtf_text(data)
            if not plain:
                raise ValidationError("this Rich Text file is empty")
            return [
                (
                    filename,
                    data,
                    parse_html_or_text(plain.encode("utf-8"), is_html=False, max_rows=max_rows),
                )
            ]
        if ext == ".md":
            return [(filename, data, parse_html_or_text(data, is_html=False, max_rows=max_rows))]

        # Plain .txt or extensionless fallback: inspect leading tokens.
        text, _ = decode_bytes(data)
        stripped = text.lstrip()
        if stripped.upper().startswith("BEGIN:VCARD"):
            return [(filename, data, parse_vcards(data, max_rows=max_rows))]
        if stripped[:1] in ("[", "{"):
            return [(filename, data, parse_json_data(data, max_rows=max_rows))]
        if stripped[:1] == "<":
            if stripped[:12].lower().startswith("<?xml"):
                return [(filename, data, parse_xml_data(data, max_rows=max_rows))]
            return [(filename, data, parse_html_or_text(data, is_html=True, max_rows=max_rows))]
        if stripped.lower().startswith(("email:", "e-mail:")):
            return [(filename, data, parse_html_or_text(data, is_html=False, max_rows=max_rows))]
        if any(mark in stripped[:2000] for mark in (",", "\t", ";", "|")):
            return [(filename, data, parse_delimited(data, max_rows=max_rows))]
        return [(filename, data, parse_html_or_text(data, is_html=False, max_rows=max_rows))]
