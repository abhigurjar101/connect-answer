"""What the engine asks of Voice AI calls (`application/calls.py`), kept apart so the engine
does not import the calls service that uses it."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from connect.modules.intake.domain.calls import CallPurpose
from connect.modules.intake.domain.case import Case


class CallHook(Protocol):
    async def offered(self, case: Case, purpose: CallPurpose) -> bool:
        """Whether "Call ... with Voice AI" is offered: the client turned the purpose on and
        a voice provider is connected."""
        ...

    async def chosen(self, case: Case, purpose: CallPurpose, *, by: UUID) -> None:
        """A person chose the call on an open item. Refuses with a `ValidationError` in
        plain words when it cannot go."""
        ...

    async def automatic(self, case: Case, purpose: CallPurpose) -> None:
        """The engine raised an item a call can answer. The call is queued only when the
        team member is at Automatic; otherwise nothing happens."""
        ...
