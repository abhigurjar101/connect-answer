"""Second factors: authenticator-app codes (TOTP, RFC 6238) and one-time recovery codes.

TOTP is SHA-1, 6 digits, 30-second steps, the defaults every authenticator app reads from an
`otpauth://` link. A code is accepted for the current step and one step either side (clock
drift), and never twice: the last step used is kept, and a code for that step or an earlier
one is refused.

Recovery codes are 10 random codes of 10 characters, shown once. Only their hashes are
stored; each works once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

DIGITS = 6
PERIOD = 30
DRIFT_STEPS = 1
SECRET_BYTES = 20
RECOVERY_CODES = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i


def new_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def secret_text(secret: bytes) -> str:
    """The key as people type it into an app: base32, no padding, in groups of four."""
    plain = base64.b32encode(secret).decode("ascii").rstrip("=")
    return " ".join(plain[index : index + 4] for index in range(0, len(plain), 4))


def otpauth_uri(secret: bytes, *, account: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}", safe="@:")
    query = urlencode(
        {
            "secret": base64.b32encode(secret).decode("ascii").rstrip("="),
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": PERIOD,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def step_at(moment: datetime) -> int:
    return int(moment.timestamp()) // PERIOD


def code_for(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def clean_code(raw: str) -> str:
    return "".join(character for character in raw if not character.isspace() and character != "-")


def matching_step(secret: bytes, code: str, *, now: datetime, last_step: int | None) -> int | None:
    """The step this code belongs to, or None. Codes for `last_step` or earlier are refused,
    so a code that was seen cannot be used again."""
    cleaned = clean_code(code)
    if len(cleaned) != DIGITS or not cleaned.isdigit():
        return None
    current = step_at(now)
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_for(secret, step), cleaned):
            return step
    return None


def new_recovery_codes() -> list[str]:
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def recovery_hash(code: str) -> str:
    """Recovery codes carry about 49 bits each, so a plain SHA-256 is enough to store them."""
    return hashlib.sha256(clean_code(code).lower().encode("ascii")).hexdigest()


def looks_like_recovery_code(code: str) -> bool:
    cleaned = clean_code(code).lower()
    return len(cleaned) == 10 and all(character in _RECOVERY_ALPHABET for character in cleaned)
