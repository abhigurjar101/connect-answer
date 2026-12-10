"""A letter as a PDF, written by hand with the standard library only, as billing's forms and
reporting's printouts are: portrait US letter pages in Helvetica (one of the fourteen fonts
every reader has, so nothing is embedded), the heading in bold on the first page, the words
wrapped to the page and a page number at the foot. A blank line starts a new paragraph.
Text outside Latin-1 is shown as "?". Nothing here logs a word of the letter.
"""

from __future__ import annotations

import io

PAGE_W, PAGE_H = 612, 792
MARGIN = 72
FONT = 11
LINE = 15
TITLE = 15
_CHAR = FONT * 0.5
"""An average Helvetica character at this size, close enough to wrap by."""


def _text(value: str) -> str:
    safe = value.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def wrap(body: str, width: float = PAGE_W - 2 * MARGIN) -> list[str]:
    """The lines of the letter: each paragraph wrapped by words, a long word cut."""
    most = max(10, int(width / _CHAR))
    lines: list[str] = []
    for paragraph in body.replace("\r\n", "\n").split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            while len(word) > most:
                if current:
                    lines.append(current)
                    current = ""
                lines.append(word[:most])
                word = word[most:]
            candidate = f"{current} {word}" if current else word
            if len(candidate) > most:
                lines.append(current)
                current = word
            else:
                current = candidate
        lines.append(current)
    return lines


class LetterPdf:
    """`LetterPrinter`: the heading and the words on letter pages."""

    def pdf(self, title: str, body: str) -> bytes:
        lines = wrap(body)
        first_room = int((PAGE_H - 2 * MARGIN - (2 * TITLE if title else 0)) / LINE)
        room = int((PAGE_H - 2 * MARGIN) / LINE)
        pages: list[list[str]] = [lines[:first_room]]
        rest = lines[first_room:]
        while rest:
            pages.append(rest[:room])
            rest = rest[room:]
        streams: list[bytes] = []
        for number, page in enumerate(pages, start=1):
            ops: list[str] = []
            y = PAGE_H - MARGIN
            if number == 1 and title:
                ops.append(f"BT /F2 {TITLE} Tf {MARGIN} {y} Td ({_text(title)}) Tj ET")
                y -= 2 * TITLE
            for line in page:
                if line:
                    ops.append(f"BT /F1 {FONT} Tf {MARGIN} {y} Td ({_text(line)}) Tj ET")
                y -= LINE
            if len(pages) > 1:
                ops.append(
                    f"BT /F1 9 Tf {MARGIN} {MARGIN - 30} Td "
                    f"({_text(f'Page {number} of {len(pages)}')}) Tj ET"
                )
            streams.append("\n".join(ops).encode("latin-1"))
        return _document(streams)


def _document(streams: list[bytes]) -> bytes:
    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(streams))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )
    for pid, stream in zip(page_ids, streams, strict=True):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {pid + 1} 0 R >>".encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return out.getvalue()
