"""Prints the order status form as a one-page PDF with Pillow.

The page is drawn as a picture at fax resolution and saved as a PDF, so nothing beyond
Pillow is needed. What is on the page comes from `domain/forms.py`; the bars of the
barcode come from `domain/barcode.py`.
"""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont

from connect.modules.intake.domain.authorization import PacketCover
from connect.modules.intake.domain.barcode import code128
from connect.modules.intake.domain.contact_hours import zone
from connect.modules.intake.domain.forms import (
    CmnPage,
    CoverSheet,
    OrderLine,
    OrderStatusForm,
    WrittenOrder,
)
from connect.modules.intake.domain.paperwork import PAPER_TITLE, Signature

DPI = 200
WIDTH, HEIGHT = int(8.5 * DPI), 11 * DPI
MARGIN = 130
MODULE = 3
"""Pixels per barcode module: 0.015 inch, wide enough for a fax and its reader."""
BAR_HEIGHT = 130

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _font(size: int) -> Font:
    return ImageFont.load_default(size=size)


def _width(draw: ImageDraw.ImageDraw, text: str, font: Font) -> float:
    return draw.textlength(text, font=font)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Font, width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            trial = f"{line} {word}".strip()
            if line and _width(draw, trial, font) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
    return lines


def barcode_image(text: str, *, module: int = MODULE, height: int = BAR_HEIGHT) -> Image.Image:
    """The barcode for `text`, black bars on white, `module` pixels per module."""
    pattern = code128(text)
    image = Image.new("L", (len(pattern) * module, height), 255)
    draw = ImageDraw.Draw(image)
    for index, bit in enumerate(pattern):
        if bit == "1":
            draw.rectangle(
                (index * module, 0, (index + 1) * module - 1, height - 1),
                fill=0,
            )
    return image


def _picture_page(data: bytes | None, number: int) -> Image.Image:
    """One page of a document as a page of the packet: the picture scaled to fit, or, when
    it could not be drawn, a page that says so, so the page count stays right."""
    page = Image.new("L", (WIDTH, HEIGHT), 255)
    picture: Image.Image | None = None
    if data:
        try:
            picture = Image.open(io.BytesIO(data)).convert("L")
        except OSError:
            picture = None
    if picture is None:
        draw = ImageDraw.Draw(page)
        draw.text(
            (MARGIN, MARGIN),
            f"Page {number}: this page could not be added. Attach it by hand.",
            font=_font(30),
            fill=0,
        )
        return page
    picture.thumbnail((WIDTH, HEIGHT))
    page.paste(picture, ((WIDTH - picture.width) // 2, (HEIGHT - picture.height) // 2))
    return page


LETTER_SIZE = 28
LETTER_LINE = 40
"""Pixels from one line of the appeal letter to the next."""


def _letter_lines(letter: str) -> list[list[str]]:
    """The appeal letter's lines, page by page. Always at least one page."""
    draw = ImageDraw.Draw(Image.new("L", (1, 1), 255))
    per_page = (HEIGHT - 2 * MARGIN) // LETTER_LINE
    lines = _wrap(draw, letter, _font(LETTER_SIZE), WIDTH - 2 * MARGIN)
    return [lines[at : at + per_page] for at in range(0, len(lines), per_page)] or [[]]


class PillowFormPrinter:
    """Implements `FormPrinter`."""

    def pdf(self, form: OrderStatusForm) -> bytes:
        """The form as a PDF: its cover sheet, the form, then the written order and the CMN
        page when it has them. A form without them is one page, as before."""
        pages = self.form_pages(form)
        out = io.BytesIO()
        pages[0].save(
            out, format="PDF", resolution=float(DPI), save_all=True, append_images=pages[1:]
        )
        return out.getvalue()

    def form_pages(self, form: OrderStatusForm) -> list[Image.Image]:
        """Every page in order. Each page but the form itself gets the barcode, the
        reference and its page number at its foot: the form has its own."""
        pages: list[Image.Image] = []
        own: list[bool] = []
        if form.cover is not None:
            pages.append(self.cover_sheet(form.cover))
            own.append(False)
        pages.append(self.page(form))
        own.append(True)
        if form.written is not None:
            pages.append(self.written_order_page(form.written, form.client_name))
            own.append(False)
        if form.cmn is not None:
            pages.append(self.cmn_page(form.cmn, form.client_name))
            own.append(False)
        if len(pages) > 1:
            for number, (page, has_own) in enumerate(zip(pages, own, strict=True), start=1):
                if not has_own:
                    self._foot(page, form.reference, number, len(pages))
        return pages

    def pngs(self, form: OrderStatusForm, *, width: int = 850) -> list[bytes]:
        """Each page as a PNG, scaled to `width` pixels across, for the preview on screen."""
        found: list[bytes] = []
        for page in self.form_pages(form):
            small = page.resize((width, int(page.height * width / page.width)))
            out = io.BytesIO()
            small.save(out, format="PNG", optimize=True)
            found.append(out.getvalue())
        return found

    def _foot(self, image: Image.Image, reference: str, number: int, total: int) -> None:
        """The barcode and the reference at the foot of a page, and its page number."""
        draw = ImageDraw.Draw(image)
        body, small = _font(30), _font(25)
        right = WIDTH - MARGIN
        bars = barcode_image(reference)
        bar_x = right - bars.width
        bar_y = HEIGHT - MARGIN - BAR_HEIGHT - 50
        image.paste(bars, (bar_x, bar_y))
        draw.text(
            (bar_x + (bars.width - _width(draw, reference, body)) / 2, bar_y + BAR_HEIGHT + 8),
            reference,
            font=body,
            fill=0,
        )
        draw.text(
            (MARGIN, bar_y + BAR_HEIGHT - 20),
            f"Page {number} of {total}. Reference {reference}.",
            font=small,
            fill=60,
        )

    def cover_sheet(self, cover: CoverSheet) -> Image.Image:
        image = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(image)
        big, title, body, small = _font(44), _font(36), _font(30), _font(25)
        right = WIDTH - MARGIN
        inner = right - MARGIN
        y = MARGIN
        draw.text((MARGIN, y), cover.client_name, font=big, fill=0)
        draw.text((right - _width(draw, "FAX", big), y), "FAX", font=big, fill=0)
        y += 60
        for line in cover.client_lines:
            draw.text((MARGIN, y), line, font=small, fill=60)
            y += 34
        y += 16
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 30
        facts = (
            *cover.to_lines,
            f"Date: {cover.date}",
            f"Reference: {cover.reference}",
            f"Pages, this page included: {cover.page_count}",
        )
        for line in facts:
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        y += 10
        back = (
            f"Fax back to: {cover.fax_back}" if cover.fax_back else "Fax back to: the number above"
        )
        draw.rectangle((MARGIN, y, right, y + 64), outline=0, width=3)
        draw.text((MARGIN + 20, y + 14), back, font=title, fill=0)
        y += 96
        if cover.notice:
            draw.text((MARGIN, y), cover.notice, font=body, fill=0)
            y += 52
        for line in _wrap(draw, cover.note, body, inner):
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        y += 24
        draw.text((MARGIN, y), "In this fax:", font=body, fill=0)
        y += 42
        for line in cover.contents:
            draw.text((MARGIN + 30, y), f"- {line}", font=body, fill=0)
            y += 42
        return image

    def written_order_page(self, order: WrittenOrder, client_name: str) -> Image.Image:
        image = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(image)
        big, title, body, small = _font(40), _font(34), _font(28), _font(24)
        right = WIDTH - MARGIN
        y = MARGIN
        draw.text((MARGIN, y), "DETAILED WRITTEN ORDER", font=big, fill=0)
        y += 56
        draw.text(
            (MARGIN, y),
            "Please check each line, fill in any blank, then sign and date.",
            font=small,
            fill=60,
        )
        y += 44
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 24
        blank = "______________________________"

        def row(label: str, value: str) -> None:
            nonlocal y
            draw.text((MARGIN, y), label, font=small, fill=60)
            draw.text((MARGIN + 420, y - 2), value or blank, font=body, fill=0)
            y += 46

        row("Patient name", order.patient_name)
        row("Date of birth", order.patient_dob)
        row("Order date", order.order_date)
        y += 8
        draw.text((MARGIN, y), "Items ordered", font=title, fill=0)
        y += 48
        draw.text((MARGIN, y), "HCPCS", font=small, fill=60)
        draw.text((MARGIN + 220, y), "Description", font=small, fill=60)
        draw.text((right - 200, y), "Quantity", font=small, fill=60)
        y += 36
        lines = [*order.items]
        if order.more_items or not lines:
            lines.append(OrderLine(""))
        for item in lines:
            draw.text((MARGIN, y), item.hcpcs or "________", font=body, fill=0)
            draw.text((MARGIN + 220, y), item.description or blank, font=body, fill=0)
            draw.text((right - 200, y), item.quantity or "______", font=body, fill=0)
            y += 46
        y += 8
        row("Length of need", order.length_of_need)
        row(
            "Diagnoses (ICD-10)",
            ", ".join(order.diagnoses) + (", ____________" if order.diagnoses else ""),
        )
        row("Treating practitioner", order.prescriber_name)
        row("Practitioner NPI", order.prescriber_npi)
        y += 8
        draw.text((MARGIN, y), "Supplier", font=small, fill=60)
        for line in order.supplier_lines:
            draw.text((MARGIN + 420, y - 2), line, font=body, fill=0)
            y += 40
        sign_y = max(y + 90, HEIGHT - MARGIN - BAR_HEIGHT - 240)
        sign_end = MARGIN + int((right - MARGIN) * 0.6)
        draw.line((MARGIN, sign_y, sign_end, sign_y), fill=0, width=2)
        draw.line((sign_end + 60, sign_y, right, sign_y), fill=0, width=2)
        draw.text((MARGIN, sign_y + 12), "Treating practitioner signature", font=small, fill=0)
        draw.text((sign_end + 60, sign_y + 12), "Date signed", font=small, fill=0)
        draw.text((MARGIN, MARGIN - 70), client_name, font=small, fill=60)
        return image

    def cmn_page(self, cmn: CmnPage, client_name: str) -> Image.Image:
        image = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(image)
        title, body, small = _font(32), _font(28), _font(24)
        right = WIDTH - MARGIN
        inner = right - MARGIN
        y = MARGIN
        for line in _wrap(draw, cmn.title, title, inner):
            draw.text((MARGIN, y), line, font=title, fill=0)
            y += 44
        y += 8
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 20
        blank = "______________________________"
        facts = (
            ("Patient name", cmn.patient_name),
            ("Date of birth", cmn.patient_dob),
            ("HCPCS", ", ".join(cmn.hcpcs)),
            ("Treating practitioner", cmn.prescriber_name),
            ("Practitioner NPI", cmn.prescriber_npi),
            ("Supplier", " / ".join(cmn.supplier_lines)),
        )
        for label, value in facts:
            draw.text((MARGIN, y), label, font=small, fill=60)
            draw.text((MARGIN + 420, y - 2), value or blank, font=body, fill=0)
            y += 42
        y += 12
        draw.text(
            (MARGIN, y),
            "To be answered by the practitioner, not the supplier. Tick Yes or No.",
            font=small,
            fill=0,
        )
        y += 40
        box = 26
        questions = cmn.questions or ("Describe the medical need for the item:",)
        for number, question in enumerate(questions, start=1):
            lines = _wrap(draw, f"{number}. {question}", small, inner - 220)
            for index, line in enumerate(lines):
                draw.text((MARGIN, y), line, font=small, fill=0)
                if index == 0 and cmn.questions:
                    for at, word in ((right - 190, "Yes"), (right - 90, "No")):
                        draw.rectangle((at, y + 2, at + box, y + 2 + box), outline=0, width=2)
                        draw.text((at + box + 8, y), word, font=small, fill=0)
                y += 32
            y += 8
            if y > HEIGHT - MARGIN - BAR_HEIGHT - 320:
                break
        y += 12
        attest = (
            "I certify that I am the treating practitioner named above and that the answers "
            "are true, accurate and complete to the best of my knowledge."
        )
        for line in _wrap(draw, attest, small, inner):
            draw.text((MARGIN, y), line, font=small, fill=0)
            y += 32
        sign_y = max(y + 80, HEIGHT - MARGIN - BAR_HEIGHT - 200)
        sign_end = MARGIN + int(inner * 0.6)
        draw.line((MARGIN, sign_y, sign_end, sign_y), fill=0, width=2)
        draw.line((sign_end + 60, sign_y, right, sign_y), fill=0, width=2)
        draw.text((MARGIN, sign_y + 12), "Treating practitioner signature", font=small, fill=0)
        draw.text((sign_end + 60, sign_y + 12), "Date signed", font=small, fill=0)
        draw.text((MARGIN, MARGIN - 70), client_name, font=small, fill=60)
        return image

    def signed(self, signature: Signature, *, client_name: str, time_zone: str) -> bytes:
        """The record of a signed document: the words shown, then who signed, when, the
        document's version, the IP address and the browser. One page or more."""
        pages = self.signed_pages(signature, client_name=client_name, time_zone=time_zone)
        out = io.BytesIO()
        pages[0].save(
            out,
            format="PDF",
            resolution=float(DPI),
            save_all=True,
            append_images=pages[1:],
        )
        return out.getvalue()

    def packet(self, cover: PacketCover, pages: Sequence[bytes | None]) -> bytes:
        """The cover sheet, the appeal letter when there is one, then each page picture
        scaled to the page. A page that could not be drawn gets a page that says so."""
        drawn = self.packet_pages(cover, pages)
        out = io.BytesIO()
        drawn[0].save(
            out, format="PDF", resolution=float(DPI), save_all=True, append_images=drawn[1:]
        )
        return out.getvalue()

    def packet_pages(self, cover: PacketCover, pages: Sequence[bytes | None]) -> list[Image.Image]:
        drawn = [self.cover_page(cover)]
        if cover.letter:
            drawn.extend(self.letter_pages(cover))
        for number, data in enumerate(pages, start=1):
            drawn.append(_picture_page(data, number))
        return drawn

    def cover_page(self, cover: PacketCover) -> Image.Image:
        image = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(image)
        big, title, body, small = _font(44), _font(36), _font(30), _font(25)
        right = WIDTH - MARGIN
        inner = right - MARGIN
        y = MARGIN
        draw.text((MARGIN, y), cover.client_name, font=big, fill=0)
        y += 60
        for line in cover.client_lines:
            draw.text((MARGIN, y), line, font=small, fill=60)
            y += 34
        y += 20
        draw.text((MARGIN, y), cover.title, font=title, fill=0)
        y += 56
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 30
        facts = (
            f"Date: {cover.date}",
            f"Reference: {cover.reference or 'not yet given'}",
            f"Pages, this page included: {cover.page_count}",
        )
        for line in (*cover.to_lines, *facts):
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        y += 20
        for line in cover.about_lines:
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        y += 20
        draw.text((MARGIN, y), "In this packet:", font=body, fill=0)
        y += 42
        for line in cover.contents:
            draw.text((MARGIN + 30, y), f"- {line}", font=body, fill=0)
            y += 42
        notice = _wrap(draw, cover.notice, small, inner - 40)
        box_top = HEIGHT - MARGIN - len(notice) * 34 - 40
        draw.rectangle((MARGIN, box_top, right, HEIGHT - MARGIN), outline=0, width=3)
        line_y = box_top + 20
        for line in notice:
            draw.text((MARGIN + 20, line_y), line, font=small, fill=0)
            line_y += 34
        return image

    def letter_pages(self, cover: PacketCover) -> list[Image.Image]:
        body = _font(LETTER_SIZE)
        pages: list[Image.Image] = []
        for lines in _letter_lines(cover.letter):
            image = Image.new("L", (WIDTH, HEIGHT), 255)
            draw = ImageDraw.Draw(image)
            y = MARGIN
            for line in lines:
                draw.text((MARGIN, y), line, font=body, fill=0)
                y += LETTER_LINE
            pages.append(image)
        return pages

    def letter_page_count(self, letter: str) -> int:
        """How many pages the appeal letter takes, laid out as `letter_pages` draws it."""
        return len(_letter_lines(letter)) if letter else 0

    def signed_pages(
        self, signature: Signature, *, client_name: str, time_zone: str
    ) -> list[Image.Image]:
        big, body, small = _font(40), _font(28), _font(24)
        right = WIDTH - MARGIN
        inner = right - MARGIN
        bottom = HEIGHT - MARGIN
        pages: list[Image.Image] = []

        def new_page() -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
            image = Image.new("L", (WIDTH, HEIGHT), 255)
            draw = ImageDraw.Draw(image)
            draw.text((MARGIN, MARGIN), client_name or "Signed document", font=big, fill=0)
            title = f"Signed: {PAPER_TITLE[signature.document]}"
            draw.text((MARGIN, MARGIN + 56), title, font=body, fill=0)
            y = MARGIN + 110
            draw.line((MARGIN, y, right, y), fill=120, width=2)
            pages.append(image)
            return image, draw, y + 24

        _image, draw, y = new_page()
        for line in _wrap(draw, signature.text, small, inner):
            if y + 34 > bottom - 40:
                _image, draw, y = new_page()
            draw.text((MARGIN, y), line, font=small, fill=0)
            y += 34

        local = signature.signed_at.astimezone(zone(time_zone))
        facts = (
            ("Signed by (typed name)", signature.name),
            ("Signed on", f"{local:%B} {local.day}, {local.year} at {local:%H:%M} {time_zone}"),
            ("Document version (SHA-256)", signature.version_hash),
            ("Wording version", str(signature.template_version or "built-in")),
            ("IP address", signature.ip or "not known"),
            ("Browser", signature.user_agent or "not known"),
        )
        drawing = None
        if signature.drawing:
            try:
                drawing = Image.open(io.BytesIO(signature.drawing)).convert("L")
                drawing.thumbnail((inner // 2, 220))
            except OSError, ValueError, Image.DecompressionBombError:
                # A drawing that cannot be read prints as no drawing, never as a failure.
                drawing = None
        needed = 60 + len(facts) * 70 + (drawing.height + 40 if drawing else 0)
        if y + needed > bottom:
            _image, draw, y = new_page()
        y += 30
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 24
        if drawing is not None:
            draw.text((MARGIN, y), "Drawn signature", font=small, fill=60)
            y += 32
            _image.paste(drawing, (MARGIN, y))
            y += drawing.height + 16
        for label, value in facts:
            draw.text((MARGIN, y), label, font=small, fill=60)
            y += 30
            for line in _wrap(draw, value, body, inner):
                draw.text((MARGIN, y), line, font=body, fill=0)
                y += 36
        return pages

    def page(self, form: OrderStatusForm) -> Image.Image:
        image = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(image)
        big, title, body, small = _font(44), _font(36), _font(30), _font(25)
        right = WIDTH - MARGIN
        inner = right - MARGIN

        # The client, and the form's title and reference.
        y = MARGIN
        draw.text((MARGIN, y), form.client_name, font=big, fill=0)
        heading = form.title
        draw.text((right - _width(draw, heading, title), y + 4), heading, font=title, fill=0)
        y += 60
        for line in form.client_lines:
            draw.text((MARGIN, y), line, font=small, fill=60)
            y += 34
        ref_line = f"Reference {form.reference}   {form.date}"
        draw.text((right - _width(draw, ref_line, body), MARGIN + 60), ref_line, font=body, fill=0)
        y = max(y, MARGIN + 110) + 20
        draw.line((MARGIN, y, right, y), fill=120, width=2)
        y += 30

        # To and about, side by side.
        half = MARGIN + inner // 2
        top = y
        for line in form.to_lines:
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        left_end = y
        y = top
        for line in form.about_lines:
            draw.text((half, y), line, font=body, fill=0)
            y += 42
        y = max(y, left_end) + 24

        if form.notice:
            draw.rectangle((MARGIN, y, right, y + 56), outline=0, width=3)
            draw.text((MARGIN + 20, y + 10), form.notice, font=body, fill=0)
            y += 80

        for line in _wrap(draw, form.intro, body, inner):
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42
        y += 16

        # The items, each with a box to tick.
        box = 30
        for item in form.items:
            draw.rectangle((MARGIN, y + 4, MARGIN + box, y + 4 + box), outline=0, width=3)
            text = f"{item.text}: {item.blank}" if item.blank else item.text
            lines = _wrap(draw, text, body, inner - box - 24)
            for line in lines:
                draw.text((MARGIN + box + 24, y), line, font=body, fill=0)
                y += 42
            # The reason and what would satisfy it, under the item, while the page has
            # room above the signature; past that the item alone is printed.
            detail = _font(23)
            for label, words_ in (("Why", item.why), ("What would satisfy it", item.satisfies)):
                if not words_ or y > HEIGHT - MARGIN - BAR_HEIGHT - 420:
                    continue
                for line in _wrap(draw, f"{label}: {words_}", detail, inner - box - 40):
                    draw.text((MARGIN + box + 40, y), line, font=detail, fill=40)
                    y += 30
            y += 14

        if form.on_file:
            y += 10
            draw.text((MARGIN, y), "On file:", font=small, fill=60)
            y += 34
            for label, value in form.on_file:
                draw.text((MARGIN + 20, y), f"{label}: {value}", font=small, fill=60)
                y += 32
        y += 24

        for line in _wrap(draw, form.return_text, body, inner):
            draw.text((MARGIN, y), line, font=body, fill=0)
            y += 42

        # Signature and date, then the barcode at the foot of the page.
        sign_y = max(y + 110, HEIGHT - MARGIN - BAR_HEIGHT - 260)
        sign_end = MARGIN + int(inner * 0.6)
        draw.line((MARGIN, sign_y, sign_end, sign_y), fill=0, width=2)
        draw.line((sign_end + 60, sign_y, right, sign_y), fill=0, width=2)
        draw.text((MARGIN, sign_y + 12), "Practitioner signature", font=small, fill=0)
        draw.text((sign_end + 60, sign_y + 12), "Date", font=small, fill=0)

        bars = barcode_image(form.reference)
        bar_x = right - bars.width
        bar_y = HEIGHT - MARGIN - BAR_HEIGHT - 50
        image.paste(bars, (bar_x, bar_y))
        label = form.reference
        draw.text(
            (bar_x + (bars.width - _width(draw, label, body)) / 2, bar_y + BAR_HEIGHT + 8),
            label,
            font=body,
            fill=0,
        )
        draw.text(
            (MARGIN, bar_y + BAR_HEIGHT - 20),
            "Keep this page on top when you fax it back.",
            font=small,
            fill=60,
        )
        return image
