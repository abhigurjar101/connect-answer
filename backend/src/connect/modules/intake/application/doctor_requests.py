"""What a client's people do with the request to the doctor, and the outbox.

The "Request to doctor" screen shows every page of the request before it goes, with the
reason for each document; a person adds or removes a document, changes the cover note,
skips the request with a reason, or sends it. Sending goes through the engine's own step,
so the team member's level, the check of the doctor's fax number and the once-only record
all still apply.

The outbox lists every fax and email to doctors' offices and payers on every order. It is
read from the message records `messaging` keeps for Intake, and from the open "Delivery
unknown" items; it keeps nothing of its own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Store
from connect.modules.intake.application.request_forms import RequestView
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.doctor_request import (
    OutboxFilter,
    OutboxRow,
    filter_outbox,
    outbox_status,
)
from connect.modules.intake.domain.messages import SentMessage
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.templates import MessageKind

OUTBOX_MESSAGES: tuple[MessageKind, ...] = (
    "doctor_request",
    "compliance_request",
    "authorization_packet",
    "appeal_letter",
)
"""The message records the outbox reads: requests to doctors and packets to payers."""
OUTBOX_LIMIT = 500
"""The most rows the outbox shows at once, newest first."""


def outbox_kind(message: SentMessage) -> str:
    if message.kind == "doctor_request":
        return "reminder" if message.attempt > 0 else "doctor_request"
    if message.kind == "appeal_letter":
        return "appeal"
    return message.kind


def _answered(kind: str, case: Case | None) -> bool:
    """Whether the request was answered: the order moved past the step that waited for it.
    A renewal request has no step to move past, so it never shows as answered."""
    if case is None:
        return False
    if kind in ("doctor_request", "reminder"):
        return case.stage != "documents" or case.state in ("done", "closed")
    if kind in ("authorization_packet", "appeal"):
        return case.stage != "authorization" or case.state in ("done", "closed")
    return False


def _kind_of_key(key: str) -> tuple[str, int]:
    """The outbox kind and the attempt of a once-only send key `<case>:<kind>:<attempt>`."""
    _case, _, rest = key.partition(":")
    kind, _, attempt = rest.rpartition(":")
    number = int(attempt) if attempt.isdigit() else 0
    if kind.startswith("doctor_request"):
        return ("reminder" if number else "doctor_request"), number
    if kind.startswith("compliance"):
        return "compliance_request", number
    if kind.startswith("auth_packet"):
        return "authorization_packet", number
    return kind or "doctor_request", number


class RequestDesk:
    def __init__(self, store: Store, engine: Engine) -> None:
        self._store = store
        self._engine = engine

    async def view(self, tenant_id: UUID, case_id: UUID) -> RequestView:
        return await self._engine.request_view(tenant_id, case_id)

    async def add(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, *, document: str, reason: str
    ) -> RequestView:
        await self._engine.edit_request(
            tenant_id, case_id, by=actor.user_id, add=(document, reason)
        )
        return await self.view(tenant_id, case_id)

    async def remove(self, tenant_id: UUID, actor: Actor, case_id: UUID, key: str) -> RequestView:
        await self._engine.edit_request(tenant_id, case_id, by=actor.user_id, remove=key)
        return await self.view(tenant_id, case_id)

    async def restore(self, tenant_id: UUID, actor: Actor, case_id: UUID, key: str) -> RequestView:
        await self._engine.edit_request(tenant_id, case_id, by=actor.user_id, restore=key)
        return await self.view(tenant_id, case_id)

    async def note(self, tenant_id: UUID, actor: Actor, case_id: UUID, note: str) -> RequestView:
        await self._engine.edit_request(tenant_id, case_id, by=actor.user_id, note=note)
        return await self.view(tenant_id, case_id)

    async def follow_up(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        *,
        reminders: int | None,
        reminder_days: int | None,
        text_patient: Literal["on", "off", "default", ""] = "",
    ) -> RequestView:
        """This order's reminders and days (None: the client's setting), and whether the
        patient is texted that we are waiting on their doctor."""
        await self._engine.edit_request(
            tenant_id, case_id, by=actor.user_id, follow_up=(reminders, reminder_days)
        )
        if text_patient:
            await self._engine.edit_request(
                tenant_id, case_id, by=actor.user_id, text_patient=text_patient
            )
        return await self.view(tenant_id, case_id)

    async def skip(self, tenant_id: UUID, actor: Actor, case_id: UUID, reason: str) -> RequestView:
        await self._engine.skip_request(tenant_id, case_id, by=actor.user_id, reason=reason)
        return await self.view(tenant_id, case_id)

    async def send(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> RequestView:
        await self._engine.send_request(tenant_id, case_id, by=actor.user_id)
        return await self.view(tenant_id, case_id)

    async def outbox(self, tenant_id: UUID, wanted: OutboxFilter | None = None) -> list[OutboxRow]:
        """Every fax and email to doctors and payers, newest first, filtered."""
        rows = await self._rows(tenant_id)
        return filter_outbox(rows, wanted or OutboxFilter())[:OUTBOX_LIMIT]

    async def _rows(self, tenant_id: UUID) -> list[OutboxRow]:
        sent = await self._store.outgoing_messages(tenant_id, OUTBOX_MESSAGES)
        unknown = [
            item
            for item in await self._store.items(tenant_id, open_only=True)
            if item.reason == "delivery_unknown"
        ]
        case_ids = list(
            dict.fromkeys([m.case_id for m in sent] + [item.case_id for item in unknown])
        )
        cases = {case.id: case for case in await self._store.get_cases(tenant_id, case_ids)}
        order_ids = [case.order_id for case in cases.values() if case.order_id]
        orders = {o.id: o for o in await self._store.get_orders(tenant_id, order_ids)}
        payers = {p.payer_id: p.name for p in await self._engine.payers.all(tenant_id)}
        agent = await self._store.agent(tenant_id)
        reminders = agent.settings.doctor_reminders if agent else 0
        newest: set[UUID] = set()
        rows: list[OutboxRow] = []
        for message in sent:
            case = cases.get(message.case_id)
            kind = outbox_kind(message)
            order = orders.get(case.order_id) if case and case.order_id else None
            next_at: datetime | None = None
            if kind in ("doctor_request", "reminder") and message.case_id not in newest:
                # Only the newest request of an order has a next reminder.
                newest.add(message.case_id)
                if (
                    case is not None
                    and case.stage == "documents"
                    and case.waiting_for == "doctor"
                    and case.attempts
                    <= (
                        case.doctor_request.reminders
                        if case.doctor_request.reminders is not None
                        else reminders
                    )
                ):
                    next_at = case.wait_until
            rows.append(
                OutboxRow(
                    id=str(message.id),
                    case_id=message.case_id,
                    case_number=case.number if case else "",
                    at=message.sent_at or message.created_at,
                    to_name=_to_name(message.audience, case, order, payers),
                    to_number=message.address or _to_number(message.audience, case),
                    audience=message.audience,
                    channel=message.channel,
                    kind=kind,
                    status=outbox_status(message.status, answered=_answered(kind, case)),
                    reference=(
                        case.form_reference
                        if case and message.audience == "doctor"
                        else message.provider_id
                    ),
                    pages=case.doctor_request.pages_of(message.id) if case else 0,
                    next_reminder=next_at,
                    problem=message.problem,
                    attempt=message.attempt,
                    final=message.final,
                )
            )
        for item in unknown:
            case = cases.get(item.case_id)
            order = orders.get(case.order_id) if case and case.order_id else None
            for key in item.choices[0].seen if item.choices else ():
                kind, attempt = _kind_of_key(key)
                audience = "payer" if kind == "authorization_packet" else "doctor"
                rows.append(
                    OutboxRow(
                        id=f"unknown:{key}",
                        case_id=item.case_id,
                        case_number=case.number if case else "",
                        at=item.created_at,
                        to_name=_to_name(audience, case, order, payers),
                        to_number=_to_number(audience, case),
                        audience=audience,
                        channel="fax",
                        kind=kind,
                        status="delivery_unknown",
                        reference=case.form_reference if case and audience == "doctor" else "",
                        problem=item.detail,
                        attempt=attempt,
                    )
                )
        return sorted(rows, key=lambda row: row.at, reverse=True)


def _to_name(audience: str, case: Case | None, order: Order | None, payers: dict[str, str]) -> str:
    if audience == "payer":
        payer_id = case.payer_id if case else ""
        return payers.get(payer_id, "") or payer_id or "Payer"
    name = (order.physician_name if order else "") or (case.value("physician_name") if case else "")
    return name or "Doctor's office"


def _to_number(audience: str, case: Case | None) -> str:
    """For a record kept before the number was: the doctor's fax on the order now."""
    if audience == "doctor" and case is not None:
        return case.value("physician_fax")
    return ""
