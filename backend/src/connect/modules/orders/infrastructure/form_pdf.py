"""Prints order forms as PDFs with Pillow, and adds a signature page with pypdf.

Each page is drawn as a picture at 200 dots per inch and saved as a PDF page, so nothing
beyond Pillow (HPND licence) and pypdf (BSD licence), both already used by the platform,
is needed: no new PDF library was added. A form is letter size; a barcode label is a
4 by 2 inch page. What is on the page comes from `domain/forms.py`; the barcode's bars
from `connect.platform.common.barcode`.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import date

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from connect.modules.orders.domain.forms import Sheet, SignaturePage
from connect.platform.common.barcode import code128
from connect.platform.common.errors import ValidationError

DPI = 200
WIDTH, HEIGHT = int(8.5 * DPI), 11 * DPI
MARGIN = 120
LABEL_WIDTH, LABEL_HEIGHT = 4 * DPI, 2 * DPI
MODULE = 3
"""Pixels per barcode module: 0.015 inch, wide enough for a scanner."""

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont

PURPOSE_WORD = {"delivery": "Delivery", "pickup": "Pickup", "exchange": "Exchange"}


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


def _date(value: str) -> str:
    if not value:
        return ""
    try:
        return date.fromisoformat(value).strftime("%m/%d/%Y")
    except ValueError:
        return value


def _money(cents: int | None) -> str:
    return "" if cents is None else f"${cents / 100:,.2f}"


def barcode_image(text: str, *, module: int = MODULE, height: int = 110) -> Image.Image:
    pattern = code128(text)
    image = Image.new("L", (len(pattern) * module, height), 255)
    draw = ImageDraw.Draw(image)
    for index, bit in enumerate(pattern):
        if bit == "1":
            draw.rectangle((index * module, 0, (index + 1) * module - 1, height - 1), fill=0)
    return image


class _Pages:
    """Letter pages drawn top to bottom; a new page starts when the next block does not
    fit."""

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

    @property
    def page(self) -> Image.Image:
        return self.pages[-1]

    def room(self, height: int) -> None:
        if self.y + height > HEIGHT - MARGIN - 60:
            self._new()

    def text(self, text: str, size: int = 28, *, gap: int = 8, indent: int = 0) -> None:
        font = _font(size)
        for line in _wrap(self.draw, text, font, WIDTH - 2 * MARGIN - indent):
            self.room(size + gap)
            self.draw.text((MARGIN + indent, self.y), line, font=font, fill=0)
            self.y += size + gap

    def rule(self, gap: int = 18) -> None:
        self.room(gap * 2)
        self.y += gap
        self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=0, width=2)
        self.y += gap

    def heading(self, text: str) -> None:
        self.room(80)
        self.y += 10
        self.text(text, 32, gap=10)

    def facts(self, rows: Sequence[tuple[str, str]]) -> None:
        font = _font(26)
        for label, value in rows:
            if not value:
                continue
            lines = _wrap(self.draw, value, font, WIDTH - 2 * MARGIN - 360)
            self.room(34 * len(lines))
            self.draw.text((MARGIN, self.y), label, font=font, fill=90)
            for line in lines:
                self.draw.text((MARGIN + 360, self.y), line, font=font, fill=0)
                self.y += 34

    def table(
        self, heads: Sequence[str], widths: Sequence[int], rows: Sequence[Sequence[str]]
    ) -> None:
        font = _font(24)
        lefts = [MARGIN]
        for width in widths[:-1]:
            lefts.append(lefts[-1] + width)

        def head() -> None:
            self.room(40)
            for left, word in zip(lefts, heads, strict=True):
                self.draw.text((left, self.y), word, font=font, fill=90)
            self.y += 34
            self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=0, width=1)
            self.y += 8

        head()
        for row in rows:
            if self.y + 40 > HEIGHT - MARGIN - 60:
                self._new()
                head()
            for left, width, cell in zip(lefts, widths, row, strict=True):
                shown = cell
                while shown and self.draw.textlength(shown, font=font) > width - 12:
                    shown = shown[:-1]
                self.draw.text((left, self.y), shown, font=font, fill=0)
            self.y += 36
            self.draw.line((MARGIN, self.y - 4, WIDTH - MARGIN, self.y - 4), fill=200, width=1)

    def signature_box(self) -> None:
        self.room(330)
        self.y += 30
        font = _font(24)
        half = (WIDTH - 2 * MARGIN - 60) // 2
        rows = (("Signature", "Date"), ("Printed name", "Relation to the patient"))
        for left_label, right_label in rows:
            self.y += 90
            for left, label in ((MARGIN, left_label), (MARGIN + half + 60, right_label)):
                self.draw.line((left, self.y, left + half, self.y), fill=0, width=2)
                self.draw.text((left, self.y + 8), label, font=font, fill=90)
            self.y += 40

    def finish(self) -> list[Image.Image]:
        font = _font(22)
        count = len(self.pages)
        for number, page in enumerate(self.pages, 1):
            draw = ImageDraw.Draw(page)
            draw.text(
                (MARGIN, HEIGHT - MARGIN),
                f"{self._footer} · Page {number} of {count}",
                font=font,
                fill=90,
            )
        return self.pages


def _save(pages: Sequence[Image.Image]) -> bytes:
    out = io.BytesIO()
    first, *rest = pages
    first.save(out, format="PDF", resolution=float(DPI), save_all=True, append_images=rest)
    return out.getvalue()


class PillowFormPrinter:
    """Implements `FormPrinter`."""

    def pdf(self, sheet: Sheet) -> bytes:
        if sheet.kind == "barcode_label":
            return _save([self.label(sheet)])
        return _save(self.pages(sheet))

    def label(self, sheet: Sheet) -> Image.Image:
        page = Image.new("L", (LABEL_WIDTH, LABEL_HEIGHT), 255)
        draw = ImageDraw.Draw(page)
        bars = barcode_image(sheet.order_number, module=2, height=120)
        if bars.width > LABEL_WIDTH - 40:
            bars = bars.resize((LABEL_WIDTH - 40, bars.height))
        page.paste(bars, ((LABEL_WIDTH - bars.width) // 2, 24))
        draw.text((24, 160), sheet.order_number, font=_font(34), fill=0)
        draw.text((24, 210), sheet.person.name, font=_font(28), fill=0)
        when = _date(sheet.order_date)
        draw.text((24, 254), f"Order date {when}" if when else "", font=_font(24), fill=0)
        draw.text((24, 296), sheet.organization.name, font=_font(22), fill=90)
        return page

    def pages(self, sheet: Sheet) -> list[Image.Image]:
        pages = _Pages(
            f"{sheet.title} · Order {sheet.order_number} · Printed {_date(sheet.printed_on)}"
        )
        draw = pages.draw
        # Heading: the organization on the left, the form and the order's barcode on the right.
        draw.text((MARGIN, pages.y), sheet.organization.name, font=_font(40), fill=0)
        line = pages.y + 52
        for text in (*sheet.organization.address, sheet.organization.phone):
            if text:
                draw.text((MARGIN, line), text, font=_font(24), fill=0)
                line += 32
        bars = barcode_image(sheet.order_number, height=90)
        right = WIDTH - MARGIN - bars.width
        pages.page.paste(bars, (right, pages.y))
        draw.text((right, pages.y + 100), f"Order {sheet.order_number}", font=_font(26), fill=0)
        pages.y = max(line, pages.y + 140) + 20
        pages.text(sheet.title, 44, gap=12)
        pages.rule()

        person = sheet.person
        pages.heading("Patient")
        pages.facts(
            [
                ("Name", person.name),
                ("Date of birth", _date(person.birth_date)),
                ("Phone", person.phone),
                ("Address", ", ".join(part for part in person.address if part)),
            ]
        )
        pages.heading("Order")
        pages.facts(
            [
                ("Order", sheet.order_number),
                ("What it does", PURPOSE_WORD.get(sheet.purpose, sheet.purpose)),
                ("Type", sheet.order_type),
                ("Order date", _date(sheet.order_date)),
                ("Date needed", _date(sheet.needed_date)),
                ("Ordered by", sheet.prescriber),
            ]
        )
        pages.heading("Insurance")
        if sheet.self_pay:
            pages.facts([("Billing", "Self pay")])
        elif sheet.policies:
            pages.facts(
                [
                    (policy.rank, " · ".join(part for part in (policy.payer, policy.plan) if part))
                    for policy in sheet.policies
                ]
            )
        else:
            pages.facts([("Billing", "No policy on the order")])

        pages.heading("Items")
        if sheet.kind in ("delivery_ticket", "pickup_ticket"):
            last = "Condition" if sheet.kind == "pickup_ticket" else "Serial number"
            pages.table(
                ("Code", "Quantity", "Rental or purchase", "Modifiers", last),
                (220, 180, 380, 260, 420),
                [
                    (line.code, str(line.quantity), line.price_type, ", ".join(line.modifiers), "")
                    for line in sheet.lines
                ],
            )
        else:
            label = "Estimated cost" if sheet.kind == "abn" else "Charge"
            pages.table(
                ("Code", "Quantity", "Rental or purchase", "Modifiers", label),
                (220, 180, 380, 260, 420),
                [
                    (
                        line.code,
                        str(line.quantity),
                        line.price_type,
                        ", ".join(line.modifiers),
                        _money(line.charge_cents),
                    )
                    for line in sheet.lines
                ],
            )
        if not sheet.lines:
            pages.text("No items on the order.", 24)
        if sheet.wording:
            pages.rule()
            pages.text(sheet.wording, 26, gap=10)
        if sheet.signature:
            pages.signature_box()
        return pages.finish()

    def signed(self, printed: bytes, page: SignaturePage) -> bytes:
        sheets = self.signature_pages(page)
        out = PdfWriter()
        try:
            out.append(PdfReader(io.BytesIO(printed)))
        except Exception as error:
            raise ValidationError("the printed form could not be opened") from error
        out.append(PdfReader(io.BytesIO(_save(sheets))))
        buffer = io.BytesIO()
        out.write(buffer)
        return buffer.getvalue()

    def signature_pages(self, page: SignaturePage) -> list[Image.Image]:
        pages = _Pages(f"Signature page · Order {page.order_number}")
        pages.text("Signature page", 44, gap=12)
        pages.rule()
        pages.facts(
            [
                ("Form", page.form_title),
                ("Order", page.order_number),
                ("Signed by", page.signer_name),
                ("Relation", page.signer_relation),
                ("Signed at", page.signed_at.strftime("%m/%d/%Y %H:%M UTC")),
                ("With", page.witness),
            ]
        )
        pages.heading("The form as printed")
        pages.text(f"SHA-256 {page.printed_sha256}", 22)
        pages.rule()
        pages.text(page.statement, 26)
        if page.drawing:
            try:
                drawn = Image.open(io.BytesIO(page.drawing))
                drawn.load()
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                raise ValidationError("the drawn signature could not be read") from error
            if drawn.width > 2000 or drawn.height > 1000:
                raise ValidationError("the drawn signature is too large")
            flat = Image.new("L", drawn.size, 255)
            if drawn.mode in ("RGBA", "LA"):
                flat.paste(drawn.convert("L"), mask=drawn.getchannel("A"))
            else:
                flat.paste(drawn.convert("L"))
            flat.thumbnail((900, 300))
            pages.room(flat.height + 40)
            pages.y += 20
            pages.page.paste(flat, (MARGIN, pages.y))
            pages.y += flat.height + 10
            pages.draw.line((MARGIN, pages.y, MARGIN + 900, pages.y), fill=0, width=2)
            pages.y += 12
            pages.text("Drawn signature", 22)
        else:
            pages.text("The name was typed; no signature was drawn.", 24)
        return pages.finish()
