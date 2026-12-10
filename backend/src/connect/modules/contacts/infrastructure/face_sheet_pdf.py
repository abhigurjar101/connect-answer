"""Draws a patient's face sheet as a letter-size PDF with Pillow (already used by the
platform): each page is a picture at 150 dots per inch saved as a PDF page. What is on it
comes from `domain/record.FaceSheet`."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import date

from PIL import Image, ImageDraw, ImageFont

from connect.modules.contacts.domain.record import FaceSheet

DPI = 150
WIDTH, HEIGHT = int(8.5 * DPI), 11 * DPI
MARGIN = 90
LABEL = 270

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _font(size: int) -> Font:
    return ImageFont.load_default(size=size)


def _date(value: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%m/%d/%Y") if value else ""
    except ValueError:
        return value


def _phone(value: str) -> str:
    return f"({value[:3]}) {value[3:6]}-{value[6:]}" if len(value) == 10 else value


class _Pages:
    def __init__(self, footer: str) -> None:
        self.pages: list[Image.Image] = []
        self.footer = footer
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

    def _fit(self, text: str, font: Font, width: float) -> list[str]:
        lines: list[str] = []
        line = ""
        for word in text.split():
            trial = f"{line} {word}".strip()
            if line and self.draw.textlength(trial, font=font) > width:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
        return lines

    def title(self, text: str, size: int = 30) -> None:
        self.room(size + 12)
        self.draw.text((MARGIN, self.y), text, font=_font(size), fill=0)
        self.y += size + 12

    def heading(self, text: str) -> None:
        self.room(60)
        self.y += 12
        self.draw.text((MARGIN, self.y), text, font=_font(24), fill=0)
        self.y += 30
        self.draw.line((MARGIN, self.y, WIDTH - MARGIN, self.y), fill=0, width=2)
        self.y += 10

    def facts(self, rows: Sequence[tuple[str, str]]) -> None:
        font = _font(19)
        for label, value in rows:
            if not value:
                continue
            lines = self._fit(value, font, WIDTH - 2 * MARGIN - LABEL)
            self.room(26 * len(lines))
            self.draw.text((MARGIN, self.y), label, font=font, fill=90)
            for line in lines:
                self.draw.text((MARGIN + LABEL, self.y), line, font=font, fill=0)
                self.y += 26

    def note(self, text: str) -> None:
        font = _font(19)
        for line in self._fit(text, font, WIDTH - 2 * MARGIN):
            self.room(26)
            self.draw.text((MARGIN, self.y), line, font=font, fill=90)
            self.y += 26

    def table(
        self, heads: Sequence[str], widths: Sequence[int], rows: Sequence[Sequence[str]]
    ) -> None:
        font = _font(17)
        lefts = [MARGIN]
        for width in widths[:-1]:
            lefts.append(lefts[-1] + width)
        self.room(30)
        for left, word in zip(lefts, heads, strict=True):
            self.draw.text((left, self.y), word, font=font, fill=90)
        self.y += 26
        for row in rows:
            self.room(26)
            for left, width, cell in zip(lefts, widths, row, strict=True):
                shown = cell
                while shown and self.draw.textlength(shown, font=font) > width - 10:
                    shown = shown[:-1]
                self.draw.text((left, self.y), shown, font=font, fill=0)
            self.y += 26

    def finish(self) -> bytes:
        font = _font(15)
        count = len(self.pages)
        for number, page in enumerate(self.pages, 1):
            ImageDraw.Draw(page).text(
                (MARGIN, HEIGHT - MARGIN + 20),
                f"{self.footer} - Page {number} of {count} - Confidential",
                font=font,
                fill=90,
            )
        out = io.BytesIO()
        first, *rest = self.pages
        first.save(out, format="PDF", resolution=float(DPI), save_all=True, append_images=rest)
        return out.getvalue()


class PillowFaceSheetPrinter:
    """Implements contacts' `Printer`."""

    def face_sheet(self, sheet: FaceSheet) -> bytes:
        person = sheet.person
        pages = _Pages(f"Face sheet printed {sheet.printed_at:%m/%d/%Y %H:%M} UTC")
        if sheet.organization:
            pages.title(sheet.organization, 22)
        pages.title(f"Patient face sheet: {person.label}")
        if sheet.alerts:
            pages.heading("Alerts")
            pages.facts([(label, text or label) for label, text in sheet.alerts])
        pages.heading("Patient")
        address = ", ".join(
            part
            for part in (
                person.address,
                person.address2,
                " ".join(p for p in (person.city, person.state, person.zip) if p),
            )
            if part
        )
        pages.facts(
            [
                (
                    "Name",
                    " ".join(
                        p for p in (person.first_name, person.middle_name, person.last_name) if p
                    ),
                ),
                ("Date of birth", _date(person.dob)),
                ("Gender", person.gender),
                ("Language", person.language),
                ("Phone", _phone(person.phone)),
                ("Mobile", _phone(person.mobile)),
                ("Work phone", _phone(person.work_phone)),
                ("Email", person.email),
                ("Address", address),
                ("Branch", sheet.branch),
                ("Do not contact", "Yes" if person.do_not_contact else ""),
            ]
        )
        if sheet.links:
            pages.heading("Linked people")
            pages.table(
                ("Kind", "Name", "Phone"),
                (260, 560, 280),
                [(kind, name, _phone(phone)) for kind, name, phone in sheet.links],
            )
        pages.heading("Insurance")
        if sheet.policies:
            pages.table(
                ("Level", "Payer", "Member ID", "Group", "From", "To"),
                (130, 380, 200, 150, 120, 120),
                [
                    (p.level, p.payer, p.member_id, p.group_number, _date(p.starts), _date(p.ends))
                    for p in sheet.policies
                ],
            )
        else:
            pages.note("No policies on file.")
        if sheet.medical_shown:
            for title, entries in (("Allergies", sheet.allergies), ("Conditions", sheet.diseases)):
                pages.heading(title)
                if entries:
                    pages.table(
                        ("Name", "Code", "Reaction or note", "Severity"),
                        (380, 140, 440, 140),
                        [(e.name, e.code, e.reaction or e.note, e.severity) for e in entries],
                    )
                else:
                    pages.note(f"No {title.lower()} recorded.")
        pages.heading("Equipment on file")
        if sheet.equipment:
            pages.table(
                ("Item", "Serial", "Order", "Delivered"),
                (480, 260, 180, 180),
                [
                    (
                        f"{line.code} {line.item_name}".strip(),
                        line.serial,
                        line.order_number,
                        _date(line.delivered_on),
                    )
                    for line in sheet.equipment
                ],
            )
        else:
            pages.note("No equipment on file.")
        return pages.finish()
