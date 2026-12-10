"""Question sets and each cycle's answers in the tenant's database (t_0075).

A set's questions are kept as one JSON list with the set. An answer is sealed, bound to
"resupply_answers"; the question is kept as it was asked. One answer per question per
cycle: a later one replaces it.
"""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ARRAY, Boolean, DateTime, ForeignKey, LargeBinary, Text, Uuid, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.resupply.domain.questions import (
    Answer,
    Effect,
    QuestionSet,
    question_data,
    question_from,
)
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
SEALED_AT = "resupply_answers"
_EFFECTS: dict[str, Effect] = {
    "none": "none",
    "skip_item": "skip_item",
    "needs_person": "needs_person",
}


class QuestionSetRow(Base):
    __tablename__ = "resupply_question_sets"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    payer_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    order_types: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    questions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class AnswerRow(Base):
    __tablename__ = "resupply_answers"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    cycle_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_cycles.id"))
    question_set_id: Mapped[UUID] = mapped_column(_ID, ForeignKey("resupply_question_sets.id"))
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    effect: Mapped[str] = mapped_column(Text, nullable=False)
    item_code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    answered_by: Mapped[str] = mapped_column(Text, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    reference: Mapped[str] = mapped_column(Text, nullable=False, default="")
    answered_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


def _set(row: QuestionSetRow) -> QuestionSet:
    return QuestionSet(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        questions=tuple(question_from(q) for q in row.questions),
        created_at=row.created_at,
        updated_at=row.updated_at,
        codes=tuple(row.codes),
        payer_id=row.payer_id,
        order_types=tuple(row.order_types or ()),
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _set_values(found: QuestionSet) -> dict[str, Any]:
    return {
        "name": found.name,
        "codes": list(found.codes),
        "payer_id": found.payer_id,
        "order_types": list(found.order_types),
        "questions": [question_data(q) for q in found.questions],
        "active": found.active,
        "updated_at": found.updated_at,
        "updated_by": found.updated_by,
    }


class SqlQuestionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def question_sets(
        self, tenant_id: UUID, *, active_only: bool
    ) -> builtins.list[QuestionSet]:
        statement = select(QuestionSetRow).where(QuestionSetRow.tenant_id == tenant_id)
        if active_only:
            statement = statement.where(QuestionSetRow.active.is_(True))
        rows = await self._session.scalars(
            statement.order_by(QuestionSetRow.name, QuestionSetRow.id).execution_options(
                populate_existing=True
            )
        )
        return [_set(row) for row in rows]

    async def get_question_set(self, tenant_id: UUID, set_id: UUID) -> QuestionSet | None:
        row = await self._session.scalar(
            select(QuestionSetRow)
            .where(QuestionSetRow.tenant_id == tenant_id, QuestionSetRow.id == set_id)
            .execution_options(populate_existing=True)
        )
        return _set(row) if row is not None else None

    async def add_question_set(self, found: QuestionSet) -> None:
        self._session.add(
            QuestionSetRow(
                id=found.id,
                tenant_id=found.tenant_id,
                created_at=found.created_at,
                created_by=found.created_by,
                **_set_values(found),
            )
        )
        await self._session.flush()

    async def save_question_set(self, found: QuestionSet) -> None:
        row = await self._session.get(QuestionSetRow, found.id)
        if row is None or row.tenant_id != found.tenant_id:
            return
        for name, value in _set_values(found).items():
            setattr(row, name, value)
        await self._session.flush()

    async def answers(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[Answer]:
        rows = list(
            await self._session.scalars(
                select(AnswerRow)
                .where(AnswerRow.tenant_id == tenant_id, AnswerRow.cycle_id == cycle_id)
                .order_by(AnswerRow.answered_at, AnswerRow.id)
                .execution_options(populate_existing=True)
            )
        )
        if not rows:
            return []
        cipher = await field_cipher(self._session)
        return [
            Answer(
                id=row.id,
                tenant_id=row.tenant_id,
                cycle_id=row.cycle_id,
                question_set_id=row.question_set_id,
                question_key=row.question_key,
                question=row.question,
                answer=cipher.open(bytes(row.answer_sealed), place(SEALED_AT, "answer", row.id)),
                effect=_EFFECTS.get(row.effect, "none"),
                answered_by="person" if row.answered_by == "person" else "contact",
                answered_at=row.answered_at,
                item_code=row.item_code,
                by_user=row.by_user,
                reference=row.reference,
            )
            for row in rows
        ]

    async def save_answer(self, answer: Answer) -> None:
        cipher = await field_cipher(self._session)
        existing = await self._session.scalar(
            select(AnswerRow.id).where(
                AnswerRow.tenant_id == answer.tenant_id,
                AnswerRow.cycle_id == answer.cycle_id,
                AnswerRow.question_set_id == answer.question_set_id,
                AnswerRow.question_key == answer.question_key,
            )
        )
        # The seal is bound to the row it is kept in: a replaced answer keeps its row.
        row_id = existing or answer.id
        values = {
            "question": answer.question,
            "answer_sealed": cipher.seal(answer.answer, place(SEALED_AT, "answer", row_id)),
            "effect": answer.effect,
            "item_code": answer.item_code,
            "answered_by": answer.answered_by,
            "by_user": answer.by_user,
            "reference": answer.reference,
            "answered_at": answer.answered_at,
        }
        await self._session.execute(
            insert(AnswerRow)
            .values(
                id=row_id,
                tenant_id=answer.tenant_id,
                cycle_id=answer.cycle_id,
                question_set_id=answer.question_set_id,
                question_key=answer.question_key,
                **values,
            )
            .on_conflict_do_update(constraint="resupply_answers_one", set_=values)
        )
