"""Time-based one-time codes (RFC 6238): HMAC-SHA1, 30-second steps, 6 digits.

The browser worker is enrolled as an authenticator on a client's login, so it makes its own
sign-in codes from the shared secret. Nothing here logs the secret or a code.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import struct
import time

STEP_SECONDS = 30
DIGITS = 6


class TotpSecretError(ValueError):
    """The sign-in code secret is not valid base32."""


def secret_bytes(secret: str) -> bytes:
    """The key from the base32 text an authenticator app is given (spaces and case do not
    matter, padding is optional)."""
    cleaned = "".join(secret.split()).upper().rstrip("=")
    if not cleaned:
        raise TotpSecretError("the sign-in code secret is empty")
    padded = cleaned + "=" * (-len(cleaned) % 8)
    try:
        return base64.b32decode(padded, casefold=False)
    except binascii.Error, ValueError:
        raise TotpSecretError("the sign-in code secret is not valid base32") from None


def hotp(key: bytes, counter: int, *, digits: int = DIGITS) -> str:
    """RFC 4226: the code for one counter value."""
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10**digits)).zfill(digits)


def totp_at(key: bytes, at: float, *, step: int = STEP_SECONDS, digits: int = DIGITS) -> str:
    """RFC 6238: the code for a moment, in seconds since 1970."""
    return hotp(key, int(at // step), digits=digits)


def seconds_left(at: float, *, step: int = STEP_SECONDS) -> float:
    """How long the code for this moment stays valid."""
    return step - (at % step)


def current_code(secret: str, *, now: float | None = None, margin: float = 3.0) -> str:
    """The code to type now. When the current code has less than `margin` seconds left, the
    next one is given instead, so it is still valid when the page checks it. (Sites accept
    one step of drift either side, as RFC 6238 recommends.)"""
    moment = time.time() if now is None else now
    if seconds_left(moment) < margin:
        moment += seconds_left(moment)
    return totp_at(secret_bytes(secret), moment)
