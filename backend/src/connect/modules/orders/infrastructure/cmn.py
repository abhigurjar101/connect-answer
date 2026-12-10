"""Paper links, question sets and Rx drafts in the tenant's database (t_0079). An Rx draft's
body is sealed, bound to "orders_rx_drafts"."""

from __future__ import annotations

import builtins
import json
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.cmn import (
    PaperLink,
    Question,
    QuestionSet,
    RxBody,
    RxDraft,
    RxLine,
    RxStatus,
    answer_kind_of,
)
from connect.modules.orders.infrastructure.type_models import (
    PaperLinkRow,
    QuestionSetRow,
    RxDraftRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_RX_AT = "orders_rx_drafts"
_RX_AS = "body"


def _link(row: PaperLinkRow) -> PaperLink:
    return PaperLink(
        id=row.id,
        tenant_id=row.tenant_id,
        paper_id=row.paper_id,
        order_id=row.order_id,
        item_id=row.item_id,
        linked_at=row.linked_at,
        linked_by=row.linked_by,
        unlinked_at=row.unlinked_at,
        unlinked_by=row.unlinked_by,
    )


def _set(row: QuestionSetRow) -> QuestionSet:
    questions: list[Question] = []
    for entry in row.questions:
        item = cast(dict[str, Any], entry)
        questions.append(
            Question(
                key=str(item.get("key", "")),
                text=str(item.get("text", "")),
                kind=answer_kind_of(item.get("kind", "text")),
                choices=tuple(str(c) for c in cast(list[Any], item.get("choices") or [])),
                section=str(item.get("section", "")),
            )
        )
    return QuestionSet(
        key=row.key,
        title=row.title,
        questions=tuple(questions),
        paper_kind=row.paper_kind,
        active=row.active,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _body_json(body: RxBody) -> str:
    return json.dumps(
        {
            "lines": [
                {
                    "item": line.item,
                    "directions": line.directions,
                    "quantity": line.quantity,
                    "refills": line.refills,
                }
                for line in body.lines
            ],
            "diagnoses": list(body.diagnoses),
            "settings": body.settings,
            "length_of_need_months": body.length_of_need_months,
            "notes": body.notes,
        },
        sort_keys=True,
    )


def _body(text: str) -> RxBody:
    found = cast(dict[str, Any], json.loads(text))
    lines = [
        RxLine(
            item=str(entry.get("item", "")),
            directions=str(entry.get("directions", "")),
            quantity=str(entry.get("quantity", "")),
            refills=int(entry.get("refills", 0)),
        )
        for entry in cast(list[dict[str, Any]], found.get("lines") or [])
    ]
    months = found.get("length_of_need_months")
    return RxBody(
        lines=tuple(lines),
        diagnoses=tuple(str(d) for d in cast(list[Any], found.get("diagnoses") or [])),
        settings=str(found.get("settings", "")),
        length_of_need_months=int(months) if months is not None else None,
        notes=str(found.get("notes", "")),
    )


def _status(value: str) -> RxStatus:
    if value == "prescribed":
        return "prescribed"
    if value == "cancelled":
        return "cancelled"
    return "draft"


class SqlCmnStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- links -------------------------------------------------------------------------------

    async def links_of_paper(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperLink]:
        rows = await self._session.scalars(
            select(PaperLinkRow)
            .where(PaperLinkRow.tenant_id == tenant_id, PaperLinkRow.paper_id == paper_id)
            .order_by(PaperLinkRow.linked_at)
            .execution_options(populate_existing=True)
        )
        return [_link(row) for row in rows]

    async def links_of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[PaperLink]:
        rows = await self._session.scalars(
            select(PaperLinkRow)
            .where(
                PaperLinkRow.tenant_id == tenant_id,
                PaperLinkRow.order_id == order_id,
                PaperLinkRow.unlinked_at.is_(None),
            )
            .order_by(PaperLinkRow.linked_at)
            .execution_options(populate_existing=True)
        )
        return [_link(row) for row in rows]

    async def add_link(self, link: PaperLink) -> None:
        self._session.add(
            PaperLinkRow(
                id=link.id,
                tenant_id=link.tenant_id,
                paper_id=link.paper_id,
                order_id=link.order_id,
                item_id=link.item_id,
                linked_at=link.linked_at,
                linked_by=link.linked_by,
            )
        )
        await self._session.flush()

    async def end_link(self, tenant_id: UUID, link_id: UUID, *, by: UUID, at: datetime) -> bool:
        result = await self._session.execute(
            update(PaperLinkRow)
            .where(
                PaperLinkRow.tenant_id == tenant_id,
                PaperLinkRow.id == link_id,
                PaperLinkRow.unlinked_at.is_(None),
            )
            .values(unlinked_at=at, unlinked_by=by)
        )
        return bool(getattr(result, "rowcount", 0))

    async def relink(self, tenant_id: UUID, old_paper: UUID, new_paper: UUID, at: datetime) -> int:
        result = await self._session.execute(
            update(PaperLinkRow)
            .where(
                PaperLinkRow.tenant_id == tenant_id,
                PaperLinkRow.paper_id == old_paper,
                PaperLinkRow.unlinked_at.is_(None),
            )
            .values(paper_id=new_paper)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    # ---- question sets -----------------------------------------------------------------------

    async def question_sets(self, tenant_id: UUID) -> builtins.list[QuestionSet]:
        rows = await self._session.scalars(
            select(QuestionSetRow).where(QuestionSetRow.tenant_id == tenant_id)
        )
        return [_set(row) for row in rows]

    async def save_question_set(self, tenant_id: UUID, found: QuestionSet) -> None:
        values: dict[str, Any] = {
            "title": found.title,
            "paper_kind": found.paper_kind,
            "questions": [
                {
                    "key": q.key,
                    "text": q.text,
                    "kind": q.kind,
                    "choices": list(q.choices),
                    "section": q.section,
                }
                for q in found.questions
            ],
            "active": found.active,
            "updated_at": found.updated_at,
            "updated_by": found.updated_by,
        }
        await self._session.execute(
            insert(QuestionSetRow)
            .values(tenant_id=tenant_id, key=found.key, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "key"], set_=values)
        )

    async def remove_question_set(self, tenant_id: UUID, key: str) -> bool:
        result = await self._session.execute(
            delete(QuestionSetRow).where(
                QuestionSetRow.tenant_id == tenant_id, QuestionSetRow.key == key
            )
        )
        return bool(getattr(result, "rowcount", 0))

    # ---- Rx drafts ---------------------------------------------------------------------------

    async def _draft(self, row: RxDraftRow) -> RxDraft:
        cipher = await field_cipher(self._session)
        body = _body(cipher.open(bytes(row.body_sealed), place(_RX_AT, _RX_AS, row.id)))
        return RxDraft(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            order_id=row.order_id,
            status=_status(row.status),
            body=body,
            created_at=row.created_at,
            updated_at=row.updated_at,
            prescriber_id=row.prescriber_id,
            prescriber_name=row.prescriber_name,
            prescriber_npi=row.prescriber_npi,
            document_id=row.document_id,
            handed_at=row.handed_at,
            closed_at=row.closed_at,
            closed_by=row.closed_by,
            close_note=row.close_note,
            external_ref=row.external_ref,
            created_by=row.created_by,
            updated_by=row.updated_by,
        )

    async def drafts(
        self, tenant_id: UUID, *, contact_id: UUID | None, order_id: UUID | None
    ) -> builtins.list[RxDraft]:
        statement = select(RxDraftRow).where(RxDraftRow.tenant_id == tenant_id)
        if contact_id is not None:
            statement = statement.where(RxDraftRow.contact_id == contact_id)
        if order_id is not None:
            statement = statement.where(RxDraftRow.order_id == order_id)
        rows = await self._session.scalars(
            statement.order_by(RxDraftRow.created_at.desc())
            .limit(200)
            .execution_options(populate_existing=True)
        )
        return [await self._draft(row) for row in rows]

    async def draft(self, tenant_id: UUID, draft_id: UUID) -> RxDraft | None:
        row = await self._session.scalar(
            select(RxDraftRow)
            .where(RxDraftRow.tenant_id == tenant_id, RxDraftRow.id == draft_id)
            .execution_options(populate_existing=True)
        )
        return await self._draft(row) if row is not None else None

    async def save_draft(self, draft: RxDraft) -> None:
        cipher = await field_cipher(self._session)
        sealed = cipher.seal(_body_json(draft.body), place(_RX_AT, _RX_AS, draft.id))
        values: dict[str, Any] = {
            "tenant_id": draft.tenant_id,
            "contact_id": draft.contact_id,
            "order_id": draft.order_id,
            "status": draft.status,
            "prescriber_id": draft.prescriber_id,
            "prescriber_name": draft.prescriber_name,
            "prescriber_npi": draft.prescriber_npi,
            "body_sealed": sealed,
            "document_id": draft.document_id,
            "handed_at": draft.handed_at,
            "closed_at": draft.closed_at,
            "closed_by": draft.closed_by,
            "close_note": draft.close_note,
            "external_ref": draft.external_ref,
            "created_at": draft.created_at,
            "created_by": draft.created_by,
            "updated_at": draft.updated_at,
            "updated_by": draft.updated_by,
        }
        await self._session.execute(
            insert(RxDraftRow)
            .values(id=draft.id, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )
