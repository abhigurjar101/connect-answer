"""Prints a plain report (a title, then sections of label and value lines) as a PDF with
Pillow, as the order status form is printed: pages drawn at fax resolution and saved as a
PDF. Used for an order's eligibility report and a receipt confirmation."""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont

DPI = 150
WIDTH, HEIGHT = int(8.5 * DPI), 11 * DPI
MARGIN = 100
LINE = 30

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


class PillowReportPrinter:
    """Implements Intake's `ReportPrinter`."""

    def pages(
        self, title: str, sections: Sequence[tuple[str, Sequence[tuple[str, str]]]]
    ) -> list[Image.Image]:
        heading, label_font, body = _font(34), _font(22), _font(22)
        pages: list[Image.Image] = []

        def new_page() -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
            page = Image.new("L", (WIDTH, HEIGHT), 255)
            draw = ImageDraw.Draw(page)
            draw.text((MARGIN, MARGIN), title, font=heading, fill=0)
            pages.append(page)
            return page, draw, MARGIN + 70

        _page, draw, y = new_page()
        value_left = MARGIN + 330
        for name, rows in sections:
            if y > HEIGHT - MARGIN - 3 * LINE:
                _page, draw, y = new_page()
            if name:
                y += LINE // 2
                draw.text((MARGIN, y), name, font=label_font, fill=0)
                y += LINE
                draw.line((MARGIN, y, WIDTH - MARGIN, y), fill=0, width=2)
                y += LINE // 2
            for label, value in rows:
                left = value_left if label else MARGIN
                wrapped = _wrap(draw, value, body, WIDTH - MARGIN - left)
                if y + LINE * len(wrapped) > HEIGHT - MARGIN:
                    _page, draw, y = new_page()
                if label:
                    draw.text((MARGIN, y), label, font=body, fill=0)
                for line in wrapped:
                    draw.text((left, y), line, font=body, fill=0)
                    y += LINE
        for number, page in enumerate(pages, start=1):
            ImageDraw.Draw(page).text(
                (WIDTH - MARGIN - 160, HEIGHT - MARGIN + 30),
                f"Page {number} of {len(pages)}",
                font=_font(18),
                fill=0,
            )
        return pages

    def report(
        self, title: str, sections: Sequence[tuple[str, Sequence[tuple[str, str]]]]
    ) -> bytes:
        pages = self.pages(title, sections)
        out = io.BytesIO()
        pages[0].save(out, format="PDF", resolution=DPI, save_all=True, append_images=pages[1:])
        return out.getvalue()
