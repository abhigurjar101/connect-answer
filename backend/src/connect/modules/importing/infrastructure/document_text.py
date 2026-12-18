"""Read the words out of an uploaded file, in any supported format, for summaries.

Unlike the import parsers this keeps the document as prose: paragraphs, headings, table rows in
reading order. Scans and pictures have no words to read here; they come back flagged so the
caller can send them to OCR. Nothing in this module logs document text.
"""

from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from typing import TYPE_CHECKING

from connect.modules.importing.infrastructure.parsers.archive import extract_safe_archive
from connect.modules.importing.infrastructure.parsers.tabular import (
    check_zip_bounds,
    decode_bytes,
    parse_ods,
    parse_xls,
    parse_xlsx,
)
from connect.platform.common.errors import ValidationError

if TYPE_CHECKING:
    from docx.document import Document

MAX_PDF_PAGES = 100
MAX_TEXT_CHARS = 120_000
_MAX_SHEET_ROWS = 200
_MAX_ARCHIVE_FILES = 8
_MAX_SCAN_SECTIONS = 8

_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".gif"})
_SPREADSHEET_EXTENSIONS = frozenset({".xlsx", ".xlsm", ".xls", ".ods"})
_MARKUP_EXTENSIONS = frozenset({".html", ".htm", ".xml"})

_RTF_GROUP = re.compile(
    r"\{\\\*[^{}]*\}|\{\\(?:fonttbl|colortbl|stylesheet|info)[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
)
_RTF_HEX = re.compile(r"\\'([0-9a-fA-F]{2})")
_RTF_CONTROL = re.compile(r"\\([a-zA-Z]+)-?\d* ?|\\[^a-zA-Z]|[{}]")
_BLANK_RUNS = re.compile(r"\n{3,}")


def scan_page_count(data: bytes) -> int | None:
    """Readers can stop at their page limit without reporting the missing tail."""
    from PIL import Image
    from pypdf import PdfReader

    try:
        if data.lstrip().startswith(b"%PDF-"):
            return len(PdfReader(io.BytesIO(data)).pages)
        with Image.open(io.BytesIO(data)) as image:
            return int(getattr(image, "n_frames", 1))
    except Exception:
        # A reader may understand a variant our page counter does not.
        return None


def fragmented_scan(text: str) -> bool:
    """Sideways scans can return isolated glyphs instead of an empty page."""
    return (
        text.isascii()
        and not re.search(r"[a-zA-Z0-9]{2}", text)
        and sum(c.isalnum() for c in text) >= 6
    )


@dataclass(frozen=True, slots=True)
class Scan:
    filename: str
    data: bytes
    # Offsets into native text, in the order of the pages sent to recognition.
    # A whole scanned file has one insertion point and no native page headings.
    offsets: tuple[int, ...] = (0,)
    # For mixed PDFs, lengths of native text immediately before each insertion.
    native_lengths: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ExtractedText:
    text: str
    source: str
    needs_ocr: bool = False
    truncated: bool = False
    warnings: tuple[str, ...] = ()
    scans: tuple[Scan, ...] = ()


class _VisibleText(HTMLParser):
    """Collects the readable text of HTML or XML without resolving entities or fetching anything."""

    _SKIP = frozenset({"script", "style", "head"})
    _BREAKS = frozenset(
        {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BREAKS:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and data.strip():
            self.parts.append(data.strip() + " ")


def _tidy(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.replace("\r", "\n").split("\n")]
    return _BLANK_RUNS.sub("\n\n", "\n".join(lines)).strip()


def _markup_text(data: bytes) -> str:
    decoded, _ = decode_bytes(data)
    parser = _VisibleText()
    parser.feed(decoded)
    parser.close()
    return _tidy("".join(parser.parts))


def rtf_text(data: bytes) -> str:
    decoded, _ = decode_bytes(data)
    text = _RTF_GROUP.sub("", decoded)
    text = _RTF_HEX.sub(lambda m: bytes.fromhex(m.group(1)).decode("cp1252", "replace"), text)
    text = re.sub(r"\\(?:par|line|row)\b ?", "\n", text)
    text = re.sub(r"\\(?:tab|cell)\b ?", " | ", text)
    return _tidy(_RTF_CONTROL.sub("", text))


def _pdf_text(data: bytes) -> ExtractedText:
    from pypdf import PdfReader, PdfWriter

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValidationError("this PDF is locked with a password")
        total_pages = len(reader.pages)
        pages: list[str] = []
        scanned: list[int] = []
        for index, page in enumerate(reader.pages[:MAX_PDF_PAGES]):
            text = (page.extract_text() or "").strip()
            # A selectable header, however long, cannot account for an embedded scan.
            if not text or page.images:
                scanned.append(index)
            pages.append(text)
        scans: tuple[Scan, ...] = ()
        if scanned and any(pages):
            # Keep native text available even when every page also contains an image.
            writer = PdfWriter()
            for index in scanned:
                writer.add_page(reader.pages[index])
            output = io.BytesIO()
            writer.write(output)
            # Keep each scan under its original heading, even if OCR misses a page.
            offsets: list[int] = []
            native_lengths: list[int] = []
            position = 0
            for index, native in enumerate(pages):
                native = _tidy(native)
                pages[index] = f"[Page {index + 1}]\n{native}".rstrip()
                position += len(pages[index])
                if index in scanned:
                    offsets.append(position)
                    native_lengths.append(len(native))
                position += 2  # page separator
            scans = (
                Scan("scanned-pages.pdf", output.getvalue(), tuple(offsets), tuple(native_lengths)),
            )
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("this PDF could not be read") from exc
    combined = "\n\n".join(pages)
    if not scans:
        combined = _tidy(combined)
    warnings = (
        (f"Only the first {MAX_PDF_PAGES} of {total_pages} pages were read.",)
        if total_pages > MAX_PDF_PAGES
        else ()
    )
    if not combined or (len(scanned) == len(pages) and not scans):
        return ExtractedText("", "scanned_pdf", needs_ocr=True)
    text, cut = _cap(combined)
    return ExtractedText(
        text,
        "pdf_text",
        truncated=cut or total_pages > MAX_PDF_PAGES,
        warnings=warnings,
        scans=scans,
    )


def open_word_document(data: bytes) -> Document:
    import docx

    check_zip_bounds(data)
    try:
        return docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ValidationError("this Word file could not be opened") from exc


def word_content(document: Document) -> ExtractedText:
    from docx.parts.hdrftr import FooterPart, HeaderPart
    from docx.parts.image import ImagePart
    from docx.text.paragraph import Paragraph

    lines: list[str] = []
    scans: list[Scan] = []
    drawing_query = ".//w:drawing | .//w:pict"
    pictures = len(document.element.body.xpath(drawing_query))
    for section in document.part.related_parts.values():
        if isinstance(section, (HeaderPart, FooterPart)):
            pictures += len(section.element.xpath(drawing_query))
    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = _tidy(block.text)
            if text:
                heading = (block.style.name or "") if block.style is not None else ""
                lines.append(f"# {text}" if heading.lower().startswith("heading") else text)
                continue
            if not pictures or len(scans) >= _MAX_SCAN_SECTIONS:
                continue
            # Only a standalone, uncropped inline picture has an unambiguous
            # position. Never fetch linked images or read a cropped-out region.
            drawings = [run.element for run in block.runs if run.element.xpath("./w:drawing")]
            if len(drawings) != 1:
                continue
            element = drawings[0]
            if element.xpath(".//a:srcRect | .//w:vanish | .//w:webHidden | .//a:blip/@r:link"):
                continue
            refs = element.xpath("./w:drawing/wp:inline//pic:pic/pic:blipFill/a:blip/@r:embed")
            if len(refs) != 1:
                continue
            part = document.part.related_parts.get(str(refs[0]))
            if not isinstance(part, ImagePart):
                continue
            suffix = os.path.splitext(str(part.partname))[1].lower()
            if suffix not in _IMAGE_EXTENSIONS:
                continue
            offset = sum(len(line) + 1 for line in lines)
            scans.append(Scan(f"picture{suffix}", part.blob, (offset,)))
            lines.append("")
        else:
            for row in block.rows:
                cells = [" ".join(cell.text.split()) for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
    text, cut = _cap("\n".join(lines))
    skipped = pictures - len(scans)
    warnings: tuple[str, ...] = ()
    if skipped:
        message = (
            f"Skipped {skipped} of {pictures} Word drawings due to layout or limits. "
            "Review the original or upload the images separately."
        )
        if not text.strip() and not scans:
            raise ValidationError(message)
        warnings = (message,)
    return ExtractedText(
        text, "word", truncated=cut or skipped > 0, warnings=warnings, scans=tuple(scans)
    )


def _spreadsheet_text(ext: str, data: bytes) -> ExtractedText:
    if ext == ".xls":
        tables = parse_xls(data, max_rows=_MAX_SHEET_ROWS + 1, preview=True)
    elif ext == ".ods":
        tables = parse_ods(data, max_rows=_MAX_SHEET_ROWS + 1, preview=True)
    else:
        tables = parse_xlsx(data, max_rows=_MAX_SHEET_ROWS + 1, preview=True)
    blocks: list[str] = []
    for table in tables:
        rows = table.rows[:_MAX_SHEET_ROWS]
        lines = [f"Sheet: {table.sheet_name}"]
        if not table.made_up_headers:
            lines.append(" | ".join(table.headers))
        lines.extend(" | ".join(row) for row in rows)
        if len(table.rows) > _MAX_SHEET_ROWS:
            lines.append(f"(first {_MAX_SHEET_ROWS} rows shown)")
        blocks.append("\n".join(lines))
    text, cut = _cap(_tidy("\n\n".join(blocks)))
    partial = any(len(table.rows) > _MAX_SHEET_ROWS for table in tables)
    warnings = (
        (f"Only the first {_MAX_SHEET_ROWS} rows per sheet are summarized.",) if partial else ()
    )
    return ExtractedText(text, "spreadsheet", truncated=cut or partial, warnings=warnings)


def _cap(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_TEXT_CHARS:
        return text, False
    return text[:MAX_TEXT_CHARS], True


def extract_text(filename: str, data: bytes, *, _depth: int = 0) -> ExtractedText:
    """The words in `data`. Raises `ValidationError` for a file that cannot be opened."""
    ext = os.path.splitext(filename.strip().lower())[1]

    if ext == ".zip":
        return _archive_text(data, _depth)
    if ext in _IMAGE_EXTENSIONS:
        return ExtractedText("", "image", needs_ocr=True)
    if ext == ".pdf" or data.lstrip()[:5] == b"%PDF-":
        return _pdf_text(data)

    if ext == ".docx":
        return word_content(open_word_document(data))
    if ext in _SPREADSHEET_EXTENSIONS or (not ext and data[:4] == b"PK\x03\x04"):
        return _spreadsheet_text(ext or ".xlsx", data)
    elif ext in _MARKUP_EXTENSIONS:
        text, source = _markup_text(data), "markup"
    elif ext == ".rtf" or data[:5] == b"{\\rtf":
        text, source = rtf_text(data), "rtf"
    else:
        decoded, _ = decode_bytes(data)
        text, source = _tidy(decoded), "text"

    text, cut = _cap(text)
    return ExtractedText(text, source, truncated=cut)


def _archive_text(data: bytes, depth: int) -> ExtractedText:
    if depth > 0:
        raise ValidationError("nested archives are not supported")
    parts: list[str] = []
    warnings: list[str] = []
    scans: list[Scan] = []
    entries = extract_safe_archive(data)
    partial = len(entries) > _MAX_ARCHIVE_FILES
    for name, content in entries[:_MAX_ARCHIVE_FILES]:
        try:
            inner = extract_text(name, content, _depth=depth + 1)
        except ValidationError:
            warnings.append("An archive member could not be read.")
            partial = True
            continue
        start = sum(len(part) + 2 for part in parts)
        if inner.needs_ocr:
            scans.append(Scan(name, content, (start,)))
            parts.append("")
        elif inner.text or inner.scans:
            header = f"=== {name} ===\n" if inner.text.strip() else ""
            parts.append(header + inner.text)
            for scan in inner.scans:
                offsets = tuple(start + len(header) + pos for pos in scan.offsets)
                scans.append(replace(scan, offsets=offsets))
        else:
            warnings.append("An empty archive member was skipped.")
            partial = True
        warnings.extend(inner.warnings)
        partial |= inner.truncated
    if len(entries) > _MAX_ARCHIVE_FILES:
        warnings.append(f"Only the first {_MAX_ARCHIVE_FILES} of {len(entries)} files were read.")
    if len(scans) > _MAX_SCAN_SECTIONS:
        warnings.append(f"Only the first {_MAX_SCAN_SECTIONS} scanned sections were included.")
        partial = True
        scans = scans[:_MAX_SCAN_SECTIONS]
    text, cut = _cap("\n\n".join(parts))
    return ExtractedText(
        text, "archive", truncated=cut or partial, warnings=tuple(warnings), scans=tuple(scans)
    )
