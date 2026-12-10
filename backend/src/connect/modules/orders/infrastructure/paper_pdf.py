"""Prints a type's template PDF with a cover page, and a filled-in question set (a CMN, a
guide sheet, a prescription draft), with Pillow and pypdf (both already used; no new
library). Pages are letter size, drawn at 150 dots per inch."""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from connect.modules.orders.application.type_ports import PrintedQuestion, PrintHeader
from connect.platform.common.errors import ValidationError

DPI = 150
WIDTH, HEIGHT = int(8.5 * DPI), 11 * DPI
MARGIN = 90

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _font(size: int) -> Font:
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Font, width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            trial = f"{line} {word}".strip()
            if line and draw.textlength(trial, font=font) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return lines


class PageWriter:
    """Letter pages drawn top to bottom; a new page starts when the next line does not fit."""

    def __init__(self, footer: str) -> None:
        self.pages: list[Image.Image] = []
        self._footer = footer
        self.y = 0
        self.draw = self._new()

    def _new(self) -> ImageDraw.ImageDraw:
        page = Image.new("L", (WIDTH, HEIGHT), 255)
        self.pages.append(page)
        self.y = MARGIN
        self.draw = ImageDraw.Draw(page)
        return self.draw

    def room(self, height: int) -> None:
        if self.y + height > HEIGHT - MARGIN - 40:
            self._new()

    def text(self, text: str, size: int = 20, *, indent: int = 0, shade: int = 0) -> None:
        font = _font(size)
        for line in _wrap(self.draw, text, font, WIDTH - 2 * MARGIN - indent):
            self.room(size + 6)
            self.draw.text((MARGIN + indent, self.y), line, font=font, fill=shade)
            self.y += size + 6

    def gap(self, height: int = 10) -> None:
        self.y += height

    def rule(self) -> None:
        self.room(20)
        self.y += 8
        self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=0, width=2)
        self.y += 10

    def header(self, header: PrintHeader, title: str) -> None:
        self.text(header.organization or "Organization", 26)
        if header.organization_phone:
            self.text(header.organization_phone, 18, shade=80)
        self.rule()
        self.text(title, 28)
        self.gap()
        for label, value in (
            ("Order", header.order_number),
            ("For", header.contact_name),
            ("Date of birth", header.contact_birth_date),
            ("Printed", header.printed_on.strftime("%m/%d/%Y") if header.printed_on else ""),
        ):
            if value:
                self.facts([(label, value)])
        self.rule()

    def facts(self, rows: Sequence[tuple[str, str]]) -> None:
        font = _font(19)
        for label, value in rows:
            if not value:
                continue
            lines = _wrap(self.draw, value, font, WIDTH - 2 * MARGIN - 260)
            self.room(26 * len(lines))
            self.draw.text((MARGIN, self.y), label, font=font, fill=90)
            for line in lines:
                self.draw.text((MARGIN + 260, self.y), line, font=font, fill=0)
                self.y += 26

    def signature_block(self, who: str) -> None:
        self.room(200)
        self.gap(40)
        font = _font(18)
        half = (WIDTH - 2 * MARGIN - 40) // 2
        for left_label, right_label in ((f"{who} signature", "Date"), ("Printed name", "NPI")):
            self.y += 60
            for left, label in ((MARGIN, left_label), (MARGIN + half + 40, right_label)):
                self.draw.line((left, self.y, left + half, self.y), fill=0, width=2)
                self.draw.text((left, self.y + 6), label, font=font, fill=90)
            self.y += 30

    def finish(self) -> list[Image.Image]:
        font = _font(16)
        count = len(self.pages)
        for number, page in enumerate(self.pages, 1):
            ImageDraw.Draw(page).text(
                (MARGIN, HEIGHT - MARGIN + 10),
                f"{self._footer} · Page {number} of {count}",
                font=font,
                fill=90,
            )
        return self.pages


def _pdf(pages: Sequence[Image.Image]) -> bytes:
    out = io.BytesIO()
    first, *rest = pages
    first.save(out, format="PDF", resolution=float(DPI), save_all=True, append_images=rest)
    return out.getvalue()


class PillowPaperPrinter:
    """Implements `PaperPrinter`."""

    def with_cover(self, header: PrintHeader, title: str, template: bytes) -> bytes:
        writer = PageWriter(f"{title} · {header.order_number}".strip(" ·"))
        writer.header(header, title)
        writer.text("The pages that follow are this order type's template.", 18, shade=80)
        cover = _pdf(writer.finish())
        out = PdfWriter()
        try:
            for source in (cover, template):
                for page in PdfReader(io.BytesIO(source)).pages:
                    out.add_page(page)
        except Exception as error:  # pypdf raises several kinds for a damaged file
            raise ValidationError("the template PDF could not be read") from error
        buffer = io.BytesIO()
        out.write(buffer)
        return buffer.getvalue()

    def questions(
        self,
        header: PrintHeader,
        title: str,
        facts: Sequence[tuple[str, str]],
        answers: Sequence[PrintedQuestion],
    ) -> bytes:
        writer = PageWriter(f"{title} · {header.order_number}".strip(" ·"))
        writer.header(header, title)
        writer.facts(facts)
        section = None
        for item in answers:
            if item.section != section:
                section = item.section
                writer.gap(12)
                if section:
                    writer.text(section, 22)
            writer.text(item.text, 19)
            writer.text(
                item.answer or "Not answered", 19, indent=30, shade=0 if item.answer else 120
            )
            writer.gap(4)
        writer.signature_block("Prescriber")
        return _pdf(writer.finish())
