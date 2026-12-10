"""The digital PIN check a route can ask for before a signature or another sensitive action.

A route adds `dependencies=[Depends(digital_pin_confirmed("scribe.sign"))]`. When the
person's organization has the digital PIN switched on, the request must carry the person's
PIN in the `X-Connect-Pin` header; the identity module checks it (and counts wrong tries)
through the gate the API host installs. When the PIN is off, staff are acting, or no gate is
installed (a test app), the check passes. The PIN is never logged.

Answers, all `428` except a lock:
- `pin_required`: send the PIN (the page asks for it and sends the request again);
- `pin_not_set`: set a PIN under Your account first;
- `pin_wrong`: the PIN is not right (tries left in the message);
- `pin_locked` (`423`): an administrator must clear it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.pin_verdict import DigitalPinGate, PinVerdict
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import ConnectError

PIN_HEADER = "x-connect-pin"

__all__ = ["PIN_HEADER", "DigitalPinGate", "PinVerdict", "digital_pin_confirmed"]


class PinRequiredError(ConnectError):
    status_code = 428
    code = "pin_required"


class PinNotSetError(ConnectError):
    status_code = 428
    code = "pin_not_set"


class PinWrongError(ConnectError):
    status_code = 428
    code = "pin_wrong"


class PinLockedError(ConnectError):
    status_code = 423
    code = "pin_locked"


def digital_pin_confirmed(purpose: str) -> Callable[..., Awaitable[None]]:
    async def check(
        request: Request,
        tenant_id: UUID,
        principal: Annotated[Principal, Depends(get_principal)],
    ) -> None:
        gate = getattr(request.app.state, "digital_pin_gate", None)
        if gate is None or principal.kind != "client":
            return
        raw = request.headers.get(PIN_HEADER)
        verdict: PinVerdict = await gate.confirm(
            tenant_id=tenant_id,
            user_id=principal.user_id,
            pin=raw.strip() if raw else None,
            purpose=purpose,
        )
        if verdict.answer in ("off", "confirmed"):
            return
        if verdict.answer == "missing":
            raise PinRequiredError("enter your digital PIN to confirm")
        if verdict.answer == "not_set":
            raise PinNotSetError(
                "your organization asks for a digital PIN here. Set one under Your account,"
                " Sign-in security"
            )
        if verdict.answer == "wrong":
            raise PinWrongError(
                f"that PIN is not right. {verdict.tries_left} "
                f"{'try' if verdict.tries_left == 1 else 'tries'} left before it locks"
            )
        raise PinLockedError("your PIN is locked. Ask an administrator to clear it")

    return check
