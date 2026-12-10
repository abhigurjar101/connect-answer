"""The case header, the indexing draft, the clean order check and the message preview
(client wireframes, pages 3 and 10).

- `header`: the fax's sender number, its page count and when it came, and whether the
  patient's acknowledgement text went, or why not.
- `save_draft` / `draft`: "Save draft" on the fields a person is confirming. The order does
  not move; the fields come back when the person returns to the same item.
- `clean_order`: the six checks of a clean order from what the order already holds.
- `preview`: a patient message as it would go now, with its merge fields filled, its text
  segment count and whether it says how to stop.
- `opened`: the messages whose link the patient opened.

"Send reminder now" is `PatientSteps.remind_now`, beside the patient's steps.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import IntakeAgent, Store
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.drafts import IndexDraft, clean_draft
from connect.modules.intake.domain.ready import (
    AckStatus,
    CleanLine,
    ack_status,
    clean_order,
    opened_ids,
    sender_number,
)
from connect.modules.intake.domain.templates import (
    LINK_PURPOSE,
    patient_kind,
)
from connect.modules.messaging.domain.templates import segments
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

DRAFT_REASON = "confirm_field"
"""The "Needs you" item whose fields a person confirms: the indexing confirmation."""
LINK_SHOWN = "[secure link]"
"""How the preview shows the patient's link. A real link is made for the count only."""


@dataclass(frozen=True, slots=True)
class CaseHeader:
    sender: str
    """The fax's sender as the inbox shows it."""
    fax_number: str
    """The 10-digit number the fax came from, when the fax service gave it. Empty if not."""
    page_count: int
    received_at: datetime | None
    ack: AckStatus


@dataclass(frozen=True, slots=True)
class Preview:
    kind: str
    channel: str
    body: str
    """The words as they would go, the link shown as `LINK_SHOWN`."""
    characters: int
    segments: int
    """Text messages the words go as. 0 for an email."""
    unicode: bool
    stop_line: bool
    """True when the words say how to stop: "Reply STOP"."""
    fields: tuple[tuple[str, str], ...]
    """Each merge field filled, with the value used. The link is not shown."""


class ReadyDesk:
    def __init__(
        self, store: Store, engine: Engine, *, now: Callable[[], datetime] = utcnow
    ) -> None:
        self._store = store
        self._engine = engine
        self._now = now

    async def _case(self, tenant_id: UUID, case_id: UUID) -> tuple[IntakeAgent, Case]:
        agent = await self._store.agent(tenant_id)
        case = await self._store.get_case(tenant_id, case_id) if agent else None
        if agent is None or case is None:
            raise NotFoundError("case not found")
        return agent, case

    async def header(self, tenant_id: UUID, case_id: UUID) -> CaseHeader:
        agent, case = await self._case(tenant_id, case_id)
        fax = await self._store.get_fax(tenant_id, case.fax_id)
        messages = await self._store.messages(tenant_id, case_id)
        return CaseHeader(
            sender=fax.sender if fax else "",
            fax_number=sender_number(fax.sender) if fax else "",
            page_count=fax.page_count if fax else 0,
            received_at=fax.received_at if fax else None,
            ack=ack_status(
                messages,
                turned_on=agent.settings.text_order_received,
                opened=opened_ids(case.marks),
            ),
        )

    async def opened(self, tenant_id: UUID, case_id: UUID) -> frozenset[UUID]:
        _agent, case = await self._case(tenant_id, case_id)
        return opened_ids(case.marks)

    async def clean_order(self, tenant_id: UUID, case_id: UUID) -> tuple[CleanLine, ...]:
        _agent, case = await self._case(tenant_id, case_id)
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        return clean_order(case, order)

    # ---- the indexing draft -------------------------------------------------------------

    async def draft(self, tenant_id: UUID, case_id: UUID, item_id: UUID) -> IndexDraft | None:
        """The draft for this item, or None when there is none for it."""
        _agent, case = await self._case(tenant_id, case_id)
        found = case.index_draft
        return found if found is not None and found.item_id == item_id else None

    async def save_draft(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        item_id: UUID,
        values: Mapping[str, str],
    ) -> IndexDraft | None:
        """Keep what a person typed so far on the fields of an open "Field to confirm"
        item. The item stays open and the order does not move. Nothing typed clears the
        draft."""
        item = await self._store.get_item(tenant_id, item_id)
        if item is None or item.case_id != case_id:
            raise NotFoundError("item not found")
        if item.state != "open":
            raise ConflictError("this item is already settled")
        if item.reason != DRAFT_REASON:
            raise ValidationError("only the fields to confirm can be saved as a draft")
        kept = clean_draft(values, frozenset(choice.key for choice in item.choices))
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        draft = IndexDraft(item_id, kept, actor.user_id, self._now()) if kept else None
        # The case's own time is not changed: a draft is not a change to the order.
        await self._store.save_case(replace(case, index_draft=draft))
        return draft

    # ---- the message preview --------------------------------------------------------------

    async def preview(self, tenant_id: UUID, case_id: UUID, kind: str, channel: str) -> Preview:
        """A patient message as it would go now: the client's wording with this order's
        merge fields. Nothing is sent and nothing is kept."""
        which = patient_kind(kind)
        if channel not in ("text", "email"):
            raise ValidationError("choose text or email")
        agent, case = await self._case(tenant_id, case_id)
        wording, _version = await self._engine.wording(tenant_id, which, channel)
        purpose = LINK_PURPOSE.get(which)
        link = self._engine.patient_link(case, agent, purpose) if purpose else ""
        body = await self._engine.patient_words(case, agent, which, wording, attempt=0, link=link)
        shown = body.replace(link, LINK_SHOWN) if link else body
        count = segments(body) if channel == "text" else None
        settings = agent.settings
        filled = (
            ("first_name", case.written("patient_first_name")),
            ("client_name", settings.practice_name),
            ("client_phone", settings.callback_phone),
            ("link", LINK_SHOWN if link else ""),
        )
        return Preview(
            kind=which,
            channel=channel,
            body=shown,
            characters=count.characters if count else len(body),
            segments=count.segments if count else 0,
            unicode=count.unicode if count else False,
            stop_line="STOP" in body.upper(),
            fields=tuple((name, value) for name, value in filled if value),
        )
