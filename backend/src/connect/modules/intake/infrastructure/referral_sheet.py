"""The first page of a referral packet, drawn with Pillow: a letter-size page at 200 dots
per inch with what the referral source typed, so Intake's readers read it like any form."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from connect.modules.intake.domain.referral_portal import Sheet

WIDTH, HEIGHT = 1700, 2200
MARGIN = 110
Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


def _font(size: int) -> Font:
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Font, width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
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


class ReferralSheetPrinter:
    def png(self, sheet: Sheet) -> bytes:
        page = Image.new("L", (WIDTH, HEIGHT), 255)
        draw = ImageDraw.Draw(page)
        title, label_font, body, small = _font(46), _font(30), _font(32), _font(26)
        y = MARGIN
        for line in _wrap(draw, sheet.title, title, WIDTH - 2 * MARGIN):
            draw.text((MARGIN, y), line, font=title, fill=0)
            y += 60
        y += 20
        draw.line((MARGIN, y, WIDTH - MARGIN, y), fill=0, width=3)
        y += 30
        label_width = 520
        for label, value in sheet.lines:
            lines = _wrap(draw, value, body, WIDTH - 2 * MARGIN - label_width)
            if y + 44 * len(lines) > HEIGHT - 260:
                break
            draw.text((MARGIN, y + 2), f"{label}:", font=label_font, fill=60)
            for line in lines:
                draw.text((MARGIN + label_width, y), line, font=body, fill=0)
                y += 44
            y += 8
        if sheet.extra:
            y += 20
            draw.text((MARGIN, y), "Documents sent:", font=label_font, fill=60)
            y += 44
            for line in sheet.extra:
                if y > HEIGHT - 260:
                    break
                draw.text((MARGIN + 30, y), f"- {line}", font=body, fill=0)
                y += 44
        y = HEIGHT - 200
        for line in _wrap(draw, sheet.footer, small, WIDTH - 2 * MARGIN):
            draw.text((MARGIN, y), line, font=small, fill=60)
            y += 36
        out = io.BytesIO()
        page.save(out, format="PNG", dpi=(200, 200))
        return out.getvalue()
