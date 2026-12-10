"""Straightens fax page pictures before they are read, with Pillow only (already a
dependency: no OpenCV, no numpy).

- A page lying on its side (text lines running down the page) is turned a quarter turn.
  Which way up it then is cannot be told from the ink alone; the reader handles a page
  upside down.
- A small skew (up to `MAX_SKEW` degrees) is taken out: the angle at which the rows of ink
  line up best (the projection profile method).

The file as received is never changed: the clean copy is only read. A picture that cannot
be opened is returned as it came.
"""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image, ImageSequence

MAX_SKEW = 5.0
STEP = 0.5
WORK_WIDTH = 700
"""Pages are measured at this width: enough to see the lines, quick to turn."""
GAIN = 1.08
"""A turn is kept only when the rows line up this much better than unturned."""
SIDEWAYS = 1.6
"""Columns lining up this much better than rows means the page lies on its side."""

_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/tiff": "TIFF"}


_INK_TABLE = [255 if value < 128 else 0 for value in range(256)]
"""Dark pixels are ink."""


def _profile(image: Image.Image) -> list[float]:
    return [float(value) for value in image.tobytes()]


def _variance(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return sum((value - mean) ** 2 for value in values) / len(values)


def _ink(page: Image.Image) -> Image.Image:
    """Ink as white on black, at the working width."""
    grey = page.convert("L")
    if grey.width > WORK_WIDTH:
        grey = grey.resize((WORK_WIDTH, max(1, round(grey.height * WORK_WIDTH / grey.width))))
    return grey.point(_INK_TABLE)


def _rows(ink: Image.Image) -> list[float]:
    return _profile(ink.resize((1, ink.height), Image.Resampling.BOX))


def _columns(ink: Image.Image) -> list[float]:
    return _profile(ink.resize((ink.width, 1), Image.Resampling.BOX))


def sideways(page: Image.Image) -> bool:
    """Whether the lines of text run down the page rather than across it."""
    ink = _ink(page)
    rows, columns = _variance(_rows(ink)), _variance(_columns(ink))
    return rows > 0 and columns > rows * SIDEWAYS


def skew(page: Image.Image) -> float:
    """The angle, in degrees, that lines the rows of ink up best; 0 when none is clearly
    better than leaving the page as it is."""
    ink = _ink(page)
    flat = _variance(_rows(ink))
    if flat <= 0:
        return 0.0
    best, best_score = 0.0, flat
    steps = round(MAX_SKEW / STEP)
    for at in range(-steps, steps + 1):
        angle = at * STEP
        if angle == 0:
            continue
        score = _variance(_rows(ink.rotate(angle, fillcolor=0)))
        if score > best_score:
            best, best_score = angle, score
    return best if best_score > flat * GAIN else 0.0


def straighten(page: Image.Image) -> tuple[Image.Image, list[str]]:
    done: list[str] = []
    if sideways(page):
        page = page.rotate(90, expand=True, fillcolor="white")
        done.append("turned a quarter turn")
    angle = skew(page)
    if angle:
        mode = page.mode
        rgb = page.convert("RGB") if mode not in ("RGB", "L") else page
        fill = "white" if rgb.mode == "RGB" else 255
        page = rgb.rotate(angle, expand=False, fillcolor=fill)
        done.append(f"straightened by {abs(angle):g} degrees")
    return page, done


class PillowPageCleaner:
    """Implements Intake's `PageCleaner`."""

    def clean(self, *, data: bytes, content_type: str) -> tuple[bytes, str]:
        kind = content_type.split(";")[0].strip().lower()
        fmt = _FORMATS.get(kind)
        if fmt is None:
            return data, ""
        try:
            source = Image.open(io.BytesIO(data))
            pages: list[Image.Image] = []
            said: list[str] = []
            for number, frame in enumerate(ImageSequence.Iterator(source), start=1):
                cleaned, done = straighten(frame.copy())
                pages.append(cleaned)
                if done:
                    said.append(f"page {number} {' and '.join(done)}")
        except Exception:  # a picture Pillow cannot open is read as it came
            return data, ""
        if not said:
            return data, ""
        out = io.BytesIO()
        first, rest = pages[0], pages[1:]
        if fmt == "JPEG":
            first = first.convert("RGB")
        if rest and fmt == "TIFF":
            first.save(out, format=fmt, save_all=True, append_images=rest)
        else:
            first.save(out, format=fmt)
        return out.getvalue(), "Before reading: " + "; ".join(said) + "."
