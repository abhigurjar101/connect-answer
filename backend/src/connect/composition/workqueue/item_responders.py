"""What a person did with a "Needs you" item goes back to the module that raised it.

The work queue tells a module, in the same transaction, through its `ItemResponder`
(`modules/workqueue/application/ports.py`). This host wires one for each module that
raises items:

- **Intake** settles its own items. An item with choices asks for an answer: the answer is
  the key of the chosen option, and Intake's engine settles it exactly as its own "Needs
  you" screen does (an item kept open by Intake, such as a Voice AI call it starts, stays
  open). Approve and reject map to an option that means yes or no, when there is one.
- **Integrations** settles its own items: reject turns the message down with the person's
  reason; an answer names the contact the message is about (a contact id) or `new`.
- **Every other module that raises items** (billing, compliance, CRM, inventory, orders,
  payables, portal, resupply, workqueue's own queues) has its items closed by a person
  directly. Their items may ask for a review; the responder writes the person's answer as
  a note on the item's record, so the record shows what was decided and by whom.

Intake and integrations need the process's settings; the API host calls `configure` at
start-up. A process that did not (the scheduler) wires only the note responder, so an
Intake or integrations item that asks something is refused there, never guessed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workqueue.application.ports import ItemResponder
from connect.modules.workqueue.domain.work import Item, Note
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

NOTE_MODULES = (
    "billing",
    "compliance",
    "crm",
    "inventory",
    "orders",
    "payables",
    "portal",
    "resupply",
    "workqueue",
)
"""Modules whose items a person closes directly; their answers are kept as a note."""

_YES = ("approve", "accept", "confirm", "yes", "keep", "use")
_NO = ("reject", "decline", "no", "cancel", "skip")


@dataclass(slots=True)
class _Configured:
    intake: object | None = None
    """The Intake runtime (`IntakeRuntime`), set by the API host."""
    integrations: object | None = None
    """A builder of the integrations service on a session, set by the API host."""


_configured = _Configured()


def configure(*, intake: object | None, integrations: object | None) -> None:
    """Called once by the API host with what Intake's and integrations' responders need."""
    _configured.intake = intake
    _configured.integrations = integrations


def choice_for(item: Item) -> str:
    """The option key a person's response picks on an Intake item."""
    keys = [str(choice[0]) for choice in item.details or () if isinstance(choice, list | tuple)]
    if item.response == "answer":
        wanted = item.answer.strip()
        if wanted not in keys:
            raise ValidationError("choose one of the options this item offers")
        return wanted
    words = _YES if item.response == "approve" else _NO if item.response == "reject" else ()
    for key in keys:
        if key.lower() in words or key.lower().split("_")[0] in words:
            return key
    raise ValidationError("this item needs one of its options chosen; answer with the option")


class NoteResponder:
    """Keeps the person's answer as a note on the item's record."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def item_answered(self, item: Item) -> None:
        if item.state != "resolved" or item.response is None or item.closed_by is None:
            return
        from connect.composition.workqueue.wiring import workqueue_service

        words = f'{item.resolution} on "{item.summary[:200]}"'
        if item.answer:
            words += f": {item.answer}"
        await workqueue_service(self._session).record_note(
            Note(
                id=_new_id(),
                tenant_id=item.tenant_id,
                record_type=item.record_type,
                record_id=item.record_id,
                kind="",
                reason="",
                severity="",
                text=words[:4000],
                created_by=item.closed_by,
                created_at=utcnow(),
            )
        )


class IntakeResponder:
    """Settles an Intake item with Intake's own engine, as its "Needs you" screen does."""

    def __init__(self, session: AsyncSession, runtime: object) -> None:
        self._session = session
        self._runtime = runtime

    async def item_answered(self, item: Item) -> None:
        if item.state == "withdrawn" or item.closed_by is None:
            return
        from connect.modules.intake.api.dependencies import IntakeRuntime, build_desks
        from connect.modules.intake.domain.case import Resolution

        if not isinstance(self._runtime, IntakeRuntime):
            return
        from dataclasses import replace

        from connect.composition.workqueue.wiring import workqueue_service

        # The inbox marked it answered; Intake settles its own items, so it is handed back
        # open and Intake's engine settles it (or keeps it open while it waits).
        await workqueue_service(self._session).update_item(
            replace(item, state="open", closed_at=None, closed_by=None, resolution="")
        )
        _desk, _patient, engine = build_desks(self._session, self._runtime)
        await engine.resolve(
            item.tenant_id,
            item.id,
            Resolution(
                action=choice_for(item), note=item.answer if item.response == "reject" else ""
            ),
            by=item.closed_by,
        )


class IntegrationsResponder:
    """Applies or turns down an inbound message, as the integrations screen does."""

    def __init__(self, session: AsyncSession, build: Callable[[AsyncSession], Any]) -> None:
        self._session = session
        self._build = build

    async def item_answered(self, item: Item) -> None:
        if item.state == "withdrawn" or item.closed_by is None:
            return
        service: Any = self._build(self._session)
        message_id = item.record_id
        if item.response == "reject":
            await service.reject_inbound(item.tenant_id, item.closed_by, message_id, item.answer)
            return
        if item.response != "answer":
            raise ValidationError("answer with the contact the message is about, or reject it")
        answer = item.answer.strip().lower()
        if answer == "new":
            await service.resolve(item.tenant_id, item.closed_by, message_id, create_contact=True)
            return
        try:
            contact_id = UUID(answer)
        except ValueError as error:
            raise ValidationError("answer with a contact's id, or new") from error
        await service.resolve(item.tenant_id, item.closed_by, message_id, contact_id=contact_id)


def _new_id() -> UUID:
    from uuid import uuid4

    return uuid4()


def responders_for(session: AsyncSession) -> dict[str, ItemResponder]:
    """Every module's responder on this session."""
    note = NoteResponder(session)
    found: dict[str, ItemResponder] = dict.fromkeys(NOTE_MODULES, note)
    if _configured.intake is not None:
        found["intake"] = IntakeResponder(session, _configured.intake)
    build = _configured.integrations
    if build is not None and callable(build):
        found["integrations"] = IntegrationsResponder(session, build)
    return found
