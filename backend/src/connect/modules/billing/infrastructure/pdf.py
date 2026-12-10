"""A sheet as a PDF, written with the standard library only.

Billing's forms and statements need text, boxes and lines on letter pages, nothing more:
Helvetica and Helvetica-Bold (two of the fourteen fonts every PDF reader has, so nothing
is embedded), each page's content compressed. Text outside Latin-1 is shown as "?".
"""

from __future__ import annotations

import zlib

from connect.modules.billing.domain.sheets import HEIGHT, WIDTH, Page, Sheet


def _escape(text: str) -> bytes:
    raw = text.encode("latin-1", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _number(value: float) -> bytes:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return (text if text not in ("", "-0") else "0").encode()


def _color(rgb: tuple[float, float, float], op: bytes) -> bytes:
    return b" ".join(_number(c) for c in rgb) + b" " + op


def _content(page: Page) -> bytes:
    out: list[bytes] = []
    for rect in page.rects:
        out.append(
            b"q "
            + _color(rect.color, b"RG")
            + b" "
            + _number(rect.width_of_line)
            + b" w "
            + b" ".join(
                _number(v) for v in (rect.x, HEIGHT - rect.y - rect.height, rect.width, rect.height)
            )
            + b" re S Q"
        )
    for rule in page.rules:
        out.append(
            b"q "
            + _color(rule.color, b"RG")
            + b" "
            + _number(rule.width_of_line)
            + b" w "
            + _number(rule.x1)
            + b" "
            + _number(HEIGHT - rule.y1)
            + b" m "
            + _number(rule.x2)
            + b" "
            + _number(HEIGHT - rule.y2)
            + b" l S Q"
        )
    for text in page.texts:
        out.append(
            b"BT "
            + _color(text.color, b"rg")
            + (b" /F2 " if text.bold else b" /F1 ")
            + _number(text.size)
            + b" Tf "
            + _number(text.x)
            + b" "
            + _number(HEIGHT - text.y)
            + b" Td ("
            + _escape(text.text)
            + b") Tj ET"
        )
    return b"\n".join(out)


def render(sheet: Sheet) -> bytes:
    """The sheet's pages, in order, as one PDF file."""
    pages = sheet.pages or (Page(),)
    objects: list[bytes] = []
    # 1 catalog, 2 pages, 3 and 4 fonts, then a page and its content for each page.
    page_ids = [5 + 2 * index for index in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = b" ".join(f"{pid} 0 R".encode() for pid in page_ids)
    objects.append(
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(pages)).encode() + b" >>"
    )
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )
    for index, page in enumerate(pages):
        content_id = page_ids[index] + 1
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + _number(WIDTH)
            + b" "
            + _number(HEIGHT)
            + b"] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents "
            + f"{content_id} 0 R".encode()
            + b" >>"
        )
        data = zlib.compress(_content(page))
        objects.append(
            b"<< /Length "
            + str(len(data)).encode()
            + b" /Filter /FlateDecode >>\nstream\n"
            + data
            + b"\nendstream"
        )
    title = _escape(sheet.title[:120])
    objects.append(b"<< /Title (" + title + b") /Producer (Connect Answer) >>")
    info_id = len(objects)
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {info_id} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


class PdfPrinter:
    """Billing's `SheetPrinter`."""

    def pdf(self, sheet: Sheet) -> bytes:
        return render(sheet)
