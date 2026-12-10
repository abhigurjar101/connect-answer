"""The digital PIN: a short number a person types to confirm a signature or another
sensitive action while already signed in.

It is not a way to sign in. It is hashed like a password, locks after the organization's
number of wrong tries in a row (five unless changed), and only an administrator can unlock
it, by clearing it so the person chooses a new one. Nobody, not even an administrator, can
see or set another person's PIN.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime

from connect.platform.common.errors import ValidationError

PIN_MIN = 4
PIN_MAX = 8


@dataclass(frozen=True, slots=True)
class DigitalPin:
    pin_hash: str
    set_at: datetime
    failed_count: int
    locked_at: datetime | None
    last_used_at: datetime | None

    @property
    def locked(self) -> bool:
        return self.locked_at is not None


def check_pin(pin: str) -> str:
    """The PIN as stored before hashing, or a plain-English reason it is refused."""
    if not pin.isdigit() or not PIN_MIN <= len(pin) <= PIN_MAX:
        raise ValidationError(f"a PIN is {PIN_MIN} to {PIN_MAX} digits")
    if len(set(pin)) == 1:
        raise ValidationError("a PIN cannot be one digit repeated")
    steps = {int(b) - int(a) for a, b in itertools.pairwise(pin)}
    if steps in ({1}, {-1}):
        raise ValidationError("a PIN cannot be digits in a row such as 1234")
    return pin
