"""What the digital PIN check answers (no web framework here, so modules can implement it)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

PinAnswer = Literal["off", "confirmed", "not_set", "missing", "wrong", "locked"]


@dataclass(frozen=True, slots=True)
class PinVerdict:
    answer: PinAnswer
    tries_left: int = 0


class DigitalPinGate(Protocol):
    async def confirm(
        self, *, tenant_id: UUID, user_id: UUID, pin: str | None, purpose: str
    ) -> PinVerdict: ...
