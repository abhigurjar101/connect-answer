"""Address checks for any screen: city and state from a ZIP code, and checking and
standardising a US address, through the `AddressCheck` port of `connect.integrations.ports`
in a worker thread (D28). Served by orders because a label is where a wrong address costs
most; contacts, directory, intake, scheduling and any other screen use the same routes.

A check never changes a record. It says whether the address was found and what the postal
service would write instead, field by field; a person accepts the suggestion (the screen
puts it in the form) or keeps what they typed. With no check connected the answer is "not
connected"; when the postal service cannot answer now, it says so (503).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from connect.integrations.ports import (
    AddressCheck,
    AddressCheckResult,
    CityState,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    PostalAddress,
)
from connect.platform.common.errors import ServiceUnavailableError, ValidationError

_ZIP = re.compile(r"^\d{5}(-?\d{4})?$")
_STATE = re.compile(r"^[A-Za-z]{2}$")
NOT_ANSWERING = "The postal service is not answering now. Try again shortly."
NOT_SET_UP = "Address checking is not set up yet"


def _zip(value: str) -> str:
    text = value.strip()
    if not _ZIP.match(text):
        raise ValidationError("a ZIP code is 5 digits, or 9 with the ZIP+4")
    return text


async def _ask[T](call: Callable[[], T]) -> T:
    try:
        return await asyncio.to_thread(call)
    except NotConnected as exc:
        raise ServiceUnavailableError(NOT_SET_UP) from exc
    except (NoAnswer, OutsideSystemError) as exc:
        raise ServiceUnavailableError(NOT_ANSWERING) from exc


class AddressChecks:
    def __init__(self, check: AddressCheck | None) -> None:
        self._check = check

    def _port(self) -> AddressCheck:
        if self._check is None:
            raise NotConnected("no address check is connected yet")
        return self._check

    @property
    def connected(self) -> bool:
        return self._check is not None

    async def city_state(self, postal_code: str) -> CityState | None:
        code = _zip(postal_code)
        port = self._port()
        return await _ask(lambda: port.city_state(postal_code=code[:5]))

    async def check(self, address: PostalAddress) -> AddressCheckResult:
        """Needs the street and either a ZIP code or a city and state. A nine-digit ZIP is
        written 12345-6789 and the state in capitals before asking."""
        if not address.line1.strip():
            raise ValidationError("the address needs a street")
        state = address.state.strip()
        if state and not _STATE.match(state):
            raise ValidationError("a state is its two-letter code")
        postal_code = address.postal_code.strip()
        if not postal_code and not (address.city.strip() and state):
            raise ValidationError("give a ZIP code, or a city and state")
        if postal_code:
            postal_code = _zip(postal_code)
            if len(postal_code) == 9:
                postal_code = f"{postal_code[:5]}-{postal_code[5:]}"
        port = self._port()
        cleaned = PostalAddress(
            line1=address.line1.strip(),
            line2=address.line2.strip(),
            city=address.city.strip(),
            state=state.upper(),
            postal_code=postal_code,
        )
        return await _ask(lambda: port.check(cleaned))
