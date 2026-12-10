"""Sign-in codes against the RFC 6238 test vectors (appendix B, SHA-1)."""

from __future__ import annotations

import base64

import pytest

from connect.integrations.browser.totp import (
    TotpSecretError,
    current_code,
    hotp,
    secret_bytes,
    totp_at,
)

# The RFC's SHA-1 key is the ASCII text "12345678901234567890".
RFC_KEY = b"12345678901234567890"

# (time, 8-digit code) from RFC 6238 appendix B, SHA-1 column.
RFC_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.mark.parametrize(("moment", "code"), RFC_VECTORS)
def test_codes_match_the_rfc_vectors(moment: int, code: str) -> None:
    assert totp_at(RFC_KEY, moment, digits=8) == code
    # Six digits, as sites use, are the last six of the same number.
    assert totp_at(RFC_KEY, moment) == code[-6:]


def test_hotp_matches_rfc_4226() -> None:
    # RFC 4226 appendix D, counters 0 and 9.
    assert hotp(RFC_KEY, 0) == "755224"
    assert hotp(RFC_KEY, 9) == "520489"


def test_a_base32_secret_is_read_as_an_authenticator_app_reads_it() -> None:
    text = base64.b32encode(RFC_KEY).decode().rstrip("=").lower()
    spaced = " ".join(text[i : i + 4] for i in range(0, len(text), 4))
    assert secret_bytes(spaced) == RFC_KEY
    # 45 s is in the same step as the RFC's 59 s, with time to spare.
    assert current_code(spaced, now=45) == "287082"


def test_a_code_about_to_expire_is_replaced_by_the_next() -> None:
    text = base64.b32encode(RFC_KEY).decode()
    # 1111111109 is 29 s into its step (1 s left): the next step's code is typed.
    assert current_code(text, now=1111111109) == totp_at(RFC_KEY, 1111111110)


@pytest.mark.parametrize("bad", ["", "   ", "not base32!"])
def test_a_bad_secret_is_refused(bad: str) -> None:
    with pytest.raises(TotpSecretError):
        secret_bytes(bad)
