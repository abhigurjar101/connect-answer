"""A confirmation sent to the contact, as a one-page PDF to download: what was sent, how,
when, and the words. Drawn with Pillow, as the order forms are; no new library."""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1275, 1650  # US letter at 150 dpi
MARGIN = 110


def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    width: float,
) -> list[str]:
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


def confirmation_pdf(title: str, facts: Sequence[tuple[str, str]], words: str) -> bytes:
    pages: list[Image.Image] = []
    heading = ImageFont.load_default(size=40)
    body = ImageFont.load_default(size=26)

    def new_page() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        page = Image.new("RGB", (WIDTH, HEIGHT), "white")
        pages.append(page)
        return page, ImageDraw.Draw(page)

    _page, draw = new_page()
    y = MARGIN
    draw.text((MARGIN, y), title, fill="black", font=heading)
    y += 70
    for label, value in facts:
        draw.text((MARGIN, y), f"{label}: {value}", fill="black", font=body)
        y += 38
    y += 20
    draw.line((MARGIN, y, WIDTH - MARGIN, y), fill="black", width=2)
    y += 30
    for line in _wrap(
        draw, words or "The words of this message were not kept.", body, WIDTH - 2 * MARGIN
    ):
        if y > HEIGHT - MARGIN:
            _page, draw = new_page()
            y = MARGIN
        draw.text((MARGIN, y), line, fill="black", font=body)
        y += 36
    out = io.BytesIO()
    first, *rest = pages
    first.save(out, format="PDF", resolution=150.0, save_all=True, append_images=rest)
    return out.getvalue()
