"""What kind of picture a file is, from its first bytes, never from its name.

A patient uploads a photo of an insurance card from a phone. Only JPEG, PNG and WebP are
taken. A file that says it is a picture but is not one is refused.
"""

from __future__ import annotations

import io
from typing import Literal

from PIL import Image

from connect.platform.common.errors import ValidationError

ImageType = Literal["image/jpeg", "image/png", "image/webp"]

MAX_CARD_BYTES = 10 * 1024 * 1024
"""A phone photo is a few megabytes. Anything over this is refused."""
MAX_CARD_SIDE = 12_000
MAX_CARD_PIXELS = 50_000_000
"""A phone photo is up to about 50 megapixels. A small file claiming more is a trick."""
MAX_DRAWING_BYTES = 300 * 1024
"""A drawn signature is a small PNG."""
MAX_DRAWING_WIDTH = 2000
MAX_DRAWING_HEIGHT = 1000
"""The signature pad is a few hundred pixels across, a little more on a sharp screen."""

EXTENSION: dict[ImageType, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def sniff_image(data: bytes) -> ImageType | None:
    """The picture type the bytes start with, or None when they are not a picture taken."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


UNSUPPORTED_PHOTO = (
    "We could not use this photo. Please take the photo again or choose a JPEG or PNG."
)


def pixel_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the picture's header, without decoding it. None when the
    picture cannot be read or claims a size that would be a decompression bomb."""
    try:
        with Image.open(io.BytesIO(data)) as picture:
            return picture.size
    except OSError, ValueError, Image.DecompressionBombError:
        return None


def card_image(data: bytes) -> ImageType:
    """Check a photo of an insurance card: not empty, not too big, and a picture."""
    if not data:
        raise ValidationError("choose a photo to send")
    if len(data) > MAX_CARD_BYTES:
        raise ValidationError("the photo is too big; it must be under 10 MB")
    kind = sniff_image(data)
    if kind is None:
        # Often a phone's HEIC photo. Say what to do, not what went wrong.
        raise ValidationError(UNSUPPORTED_PHOTO)
    size = pixel_size(data)
    if size is None:
        raise ValidationError(UNSUPPORTED_PHOTO)
    width, height = size
    if width > MAX_CARD_SIDE or height > MAX_CARD_SIDE or width * height > MAX_CARD_PIXELS:
        raise ValidationError("the photo is too big; please take it again")
    return kind


def drawn_signature(data: bytes) -> bytes:
    """Check a drawn signature. Empty is fine: drawing is optional. It is decoded here, so a
    drawing that cannot be printed is refused when signing, not when staff print it."""
    if not data:
        return b""
    if len(data) > MAX_DRAWING_BYTES:
        raise ValidationError("the drawn signature is too big")
    if sniff_image(data) != "image/png":
        raise ValidationError("the drawn signature must be a PNG picture")
    width, height = pixel_size(data) or (0, 0)
    if width <= 0 or height <= 0:
        raise ValidationError("the drawn signature could not be read")
    if width > MAX_DRAWING_WIDTH or height > MAX_DRAWING_HEIGHT:
        raise ValidationError("the drawn signature is too big")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            picture.load()
    except OSError, ValueError, Image.DecompressionBombError:
        raise ValidationError("the drawn signature could not be read") from None
    return data
