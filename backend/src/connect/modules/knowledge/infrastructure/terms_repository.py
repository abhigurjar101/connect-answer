"""Terms and licence acceptances in the control-plane database (`cp_0014`). Staff only: the
session carries the staff context its row-level security asks for."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.domain.terms import TermsAcceptance

_COLUMNS = (
    "id, source_code, kind, accepted_by, accepted_by_name, accepted_at, terms_note,"
    " withdrawn_by, withdrawn_by_name, withdrawn_at, withdrawn_note"
)


def _acceptance(row: Any) -> TermsAcceptance:
    return TermsAcceptance(
        id=row.id,
        source_code=row.source_code,
        kind=row.kind,
        accepted_by=row.accepted_by,
        accepted_by_name=row.accepted_by_name,
        accepted_at=row.accepted_at,
        terms_note=row.terms_note,
        withdrawn_by=row.withdrawn_by,
        withdrawn_by_name=row.withdrawn_by_name,
        withdrawn_at=row.withdrawn_at,
        withdrawn_note=row.withdrawn_note,
    )


class SqlTermsStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def current(self, code: str) -> TermsAcceptance | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM public.knowledge_terms_acceptances"
                    " WHERE source_code = :code AND withdrawn_at IS NULL"
                ),
                {"code": code},
            )
        ).first()
        return _acceptance(row) if row is not None else None

    async def acceptance(self, acceptance_id: UUID) -> TermsAcceptance | None:
        row = (
            await self._session.execute(
                text(f"SELECT {_COLUMNS} FROM public.knowledge_terms_acceptances WHERE id = :id"),
                {"id": acceptance_id},
            )
        ).first()
        return _acceptance(row) if row is not None else None

    async def all(self) -> list[TermsAcceptance]:
        rows = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM public.knowledge_terms_acceptances"
                " ORDER BY accepted_at DESC, id LIMIT 500"
            )
        )
        return [_acceptance(r) for r in rows]

    async def add(self, acceptance: TermsAcceptance) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO public.knowledge_terms_acceptances ({_COLUMNS}) VALUES (:id, :code,"
                " :kind, :by, :by_name, :at, :note, NULL, '', NULL, '')"
            ),
            {
                "id": acceptance.id,
                "code": acceptance.source_code,
                "kind": acceptance.kind,
                "by": acceptance.accepted_by,
                "by_name": acceptance.accepted_by_name,
                "at": acceptance.accepted_at,
                "note": acceptance.terms_note,
            },
        )

    async def save(self, acceptance: TermsAcceptance) -> None:
        await self._session.execute(
            text(
                "UPDATE public.knowledge_terms_acceptances SET withdrawn_by = :by,"
                " withdrawn_by_name = :by_name, withdrawn_at = :at, withdrawn_note = :note"
                " WHERE id = :id"
            ),
            {
                "id": acceptance.id,
                "by": acceptance.withdrawn_by,
                "by_name": acceptance.withdrawn_by_name,
                "at": acceptance.withdrawn_at,
                "note": acceptance.withdrawn_note,
            },
        )
