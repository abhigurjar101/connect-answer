"""Page images and page edits for scanned documents: PDF, TIFF, PNG and JPEG.

PDF pages are drawn with pypdfium2 (PDFium, BSD and Apache licensed) and edited with pypdf
(BSD licensed). Pictures are opened, drawn on and turned into PDF pages with Pillow (the
HPND licence). Nothing here calls a service, so it works in every environment.

Every edit returns a new PDF. The file it was made from is never changed. A redacted page
is stored as a picture with the areas painted black, so no words survive under them.
"""

from __future__ import annotations

import io
import math
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image, ImageDraw, ImageSequence
from pypdf import PageObject, PdfReader, PdfWriter

from connect.integrations.ports import (
    PAGE_FILE_TYPES,
    DocumentReadError,
    EditedDocument,
    PageBox,
)

PDF = "application/pdf"
MAX_WIDTH = 2400
# A redacted page is kept as a picture at this resolution: sharp enough to read again.
REDACT_DPI = 200
# PDFium is not safe to call from two threads at once.
_PDFIUM = threading.Lock()
_ROTATIONS = frozenset({90, 180, 270})


def _kind(content_type: str) -> str:
    kind = content_type.split(";")[0].strip().lower()
    if kind not in PAGE_FILE_TYPES:
        raise DocumentReadError("Page tools work on PDF, TIFF, PNG and JPEG files only.")
    return kind


@contextmanager
def _pdfium(data: bytes) -> Generator[pdfium.PdfDocument]:
    with _PDFIUM:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as error:
            raise DocumentReadError("The PDF could not be opened.") from error
        try:
            yield document
        finally:
            document.close()


def _square(image: Image.Image) -> Image.Image:
    """A fax often has more dots across than down. Stretch it so it looks as printed."""
    dpi = image.info.get("dpi")
    if isinstance(dpi, tuple) and len(dpi) == 2:  # pyright: ignore[reportUnknownArgumentType]
        across, down = float(dpi[0] or 0), float(dpi[1] or 0)  # pyright: ignore[reportUnknownArgumentType]
        if across > 0 and down > 0 and abs(across - down) > 1:
            height = max(1, round(image.height * across / down))
            return image.resize((image.width, height))
    return image


def _frames(data: bytes) -> list[Image.Image]:
    """Every page of a picture file, upright, in greyscale or colour."""
    try:
        with Image.open(io.BytesIO(data)) as opened:
            frames: list[Image.Image] = []
            for frame in ImageSequence.Iterator(opened):
                copy = frame.copy()
                copy.info = dict(opened.info) | dict(frame.info)
                mode = "L" if copy.mode in ("1", "L", "LA", "I;16") else "RGB"
                converted = copy.convert(mode)
                converted.info = copy.info
                frames.append(_square(converted))
            return frames
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise DocumentReadError("The picture could not be opened.") from error


def _check(page: int, count: int) -> None:
    if not 1 <= page <= count:
        raise DocumentReadError(f"The file has no page {page}.")


def _width(width: int) -> int:
    return max(16, min(MAX_WIDTH, width))


def _png(image: Image.Image, width: int) -> bytes:
    height = max(1, round(image.height * width / image.width))
    out = io.BytesIO()
    image.resize((width, height), Image.Resampling.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


def _picture_page(image: Image.Image, dpi: float) -> PageObject:
    """A picture as one PDF page of the size it would print at."""
    out = io.BytesIO()
    mode = "L" if image.mode == "L" else "RGB"
    image.convert(mode).save(out, "PDF", resolution=dpi)
    return PdfReader(io.BytesIO(out.getvalue())).pages[0]


def _picture_dpi(image: Image.Image) -> float:
    dpi = image.info.get("dpi")
    if isinstance(dpi, tuple) and len(dpi) == 2 and dpi[0]:  # pyright: ignore[reportUnknownArgumentType]
        return float(dpi[0])  # pyright: ignore[reportUnknownArgumentType]
    return float(REDACT_DPI)


def _pages(data: bytes, content_type: str) -> list[PageObject]:
    """The pages of any accepted file, as PDF pages."""
    kind = _kind(content_type)
    if kind == PDF:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise DocumentReadError("A PDF with a password cannot be changed.")
            return list(reader.pages)
        except DocumentReadError:
            raise
        except Exception as error:  # pypdf raises many kinds for a damaged file.
            raise DocumentReadError("The PDF could not be opened.") from error
    return [_picture_page(frame, _picture_dpi(frame)) for frame in _frames(data)]


def _written(pages: Sequence[PageObject]) -> EditedDocument:
    if not pages:
        raise DocumentReadError("A file needs at least one page.")
    writer = PdfWriter()
    for page in pages:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return EditedDocument(out.getvalue(), PDF, len(pages))


def _numbers(pages: Sequence[int], count: int) -> set[int]:
    for page in pages:
        _check(page, count)
    return set(pages)


class DocumentPages:
    """Implements `PageImages` and `PageEditor`."""

    # ---- page images --------------------------------------------------------------

    def count(self, data: bytes, content_type: str) -> int:
        if _kind(content_type) == PDF:
            with _pdfium(data) as document:
                return len(document)
        return len(_frames(data))

    def _picture(self, data: bytes, content_type: str, page: int, scale: float) -> Image.Image:
        """One page as a picture, upright. `scale` is pixels per point for a PDF."""
        if _kind(content_type) == PDF:
            with _pdfium(data) as document:
                _check(page, len(document))
                # The library's hint says int; any positive number is accepted.
                bitmap = document[page - 1].render(scale=scale)  # pyright: ignore[reportArgumentType]
                return bitmap.to_pil().convert("RGB")
        frames = _frames(data)
        _check(page, len(frames))
        return frames[page - 1]

    def render(self, data: bytes, content_type: str, page: int, *, width: int) -> bytes:
        wanted = _width(width)
        if _kind(content_type) == PDF:
            with _pdfium(data) as document:
                _check(page, len(document))
                points = document[page - 1].get_width() or 612.0
            # Draw at the size asked for, so a small picture costs little.
            return _png(self._picture(data, content_type, page, wanted / points), wanted)
        return _png(self._picture(data, content_type, page, 1.0), wanted)

    # ---- page edits ---------------------------------------------------------------

    def rotate(self, data: bytes, content_type: str, *, page: int, degrees: int) -> EditedDocument:
        turn = degrees % 360
        if turn not in _ROTATIONS:
            raise DocumentReadError("A page turns by 90, 180 or 270 degrees.")
        pages = _pages(data, content_type)
        _check(page, len(pages))
        pages[page - 1].rotate(turn)
        return _written(pages)

    def remove(self, data: bytes, content_type: str, *, pages: Sequence[int]) -> EditedDocument:
        found = _pages(data, content_type)
        gone = _numbers(pages, len(found))
        return _written([page for number, page in enumerate(found, 1) if number not in gone])

    def keep(self, data: bytes, content_type: str, *, pages: Sequence[int]) -> EditedDocument:
        found = _pages(data, content_type)
        kept = _numbers(pages, len(found))
        return _written([page for number, page in enumerate(found, 1) if number in kept])

    def append(
        self, data: bytes, content_type: str, *, other: bytes, other_type: str
    ) -> EditedDocument:
        return _written([*_pages(data, content_type), *_pages(other, other_type)])

    def redact(
        self, data: bytes, content_type: str, *, page: int, boxes: Sequence[PageBox]
    ) -> EditedDocument:
        if not boxes:
            raise DocumentReadError("Choose an area to redact.")
        pages = _pages(data, content_type)
        _check(page, len(pages))
        if _kind(content_type) == PDF:
            picture = self._picture(data, content_type, page, REDACT_DPI / 72)
            dpi = float(REDACT_DPI)
        else:
            picture = self._picture(data, content_type, page, 1.0).copy()
            dpi = _picture_dpi(picture)
        draw = ImageDraw.Draw(picture)
        for box in boxes:
            left, right = sorted((box.left, box.right))
            top, bottom = sorted((box.top, box.bottom))
            draw.rectangle(
                (
                    max(0, int(left * picture.width)),
                    max(0, int(top * picture.height)),
                    min(picture.width, math.ceil(right * picture.width)),
                    min(picture.height, math.ceil(bottom * picture.height)),
                ),
                fill="black",
            )
        # The page was drawn upright, so the picture replaces it unturned.
        pages[page - 1] = _picture_page(picture, dpi)
        return _written(pages)

    def crop(self, data: bytes, content_type: str, *, page: int, box: PageBox) -> EditedDocument:
        left, right = sorted((box.left, box.right))
        top, bottom = sorted((box.top, box.bottom))
        if right - left < 0.02 or bottom - top < 0.02:
            raise DocumentReadError("Choose a larger area to keep.")
        pages = _pages(data, content_type)
        _check(page, len(pages))
        if _kind(content_type) == PDF:
            picture = self._picture(data, content_type, page, REDACT_DPI / 72)
            dpi = float(REDACT_DPI)
        else:
            picture = self._picture(data, content_type, page, 1.0)
            dpi = _picture_dpi(picture)
        area = picture.crop(
            (
                max(0, int(left * picture.width)),
                max(0, int(top * picture.height)),
                min(picture.width, math.ceil(right * picture.width)),
                min(picture.height, math.ceil(bottom * picture.height)),
            )
        )
        # Drawn upright, so the picture of the area replaces the page unturned.
        pages[page - 1] = _picture_page(area, dpi)
        return _written(pages)
