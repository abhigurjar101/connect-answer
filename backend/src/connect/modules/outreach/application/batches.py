"""Keeping every upload as an import batch (living lists, t_0064): the Leads tab import,
the Campaigns intake and the Imports view all record what each file gave for each person,
and link new people to their organizations."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.orgs import OrgDesk
from connect.modules.outreach.application.ports import ImportStore
from connect.modules.outreach.domain.imports import (
    BatchOrigin,
    FieldSource,
    ImportBatch,
    header_signature,
    sources_for,
)
from connect.modules.outreach.domain.lead import Lead
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class BatchRecorder:
    """Keeps an upload as an applied batch: the counts, every person's source values, and
    each new person's organization."""

    def __init__(
        self,
        *,
        imports: ImportStore,
        orgs: OrgDesk,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._imports = imports
        self._orgs = orgs
        self._clock = clock or utcnow

    async def record(
        self,
        tenant_id: UUID,
        *,
        origin: BatchOrigin,
        filename: str,
        by: UUID | None,
        people: list[tuple[Lead, dict[str, str]]],
        counts: dict[str, int],
        headers: tuple[str, ...] = (),
        mapping: tuple[str, ...] = (),
    ) -> ImportBatch:
        """`people` holds each lead the file named (new or already known) with the
        values the file gave for it."""
        now = self._clock()
        batch = ImportBatch(
            id=new_id(),
            tenant_id=tenant_id,
            origin=origin,
            filename=filename.strip()[:255],
            state="applied",
            created_at=now,
            created_by=by,
            counts=counts,
            signature=header_signature(headers) if headers else "",
            headers=headers,
            mapping=mapping,
            applied_by=by,
            applied_at=now,
        )
        await self._imports.add_batch(batch)
        unlinked = [lead for lead, _ in people if lead.org_id is None]
        if unlinked:
            await self._orgs.link(tenant_id, unlinked)
        sources: list[FieldSource] = []
        for lead, values in people:
            kept = {
                "email": lead.email,
                "first_name": lead.first_name,
                "last_name": lead.last_name,
                "company": lead.company,
                "title": lead.title,
                "phone": lead.phone,
                "website": lead.website,
                "city": lead.city,
                "industry": lead.industry,
                "notes": lead.notes,
                "certainty": lead.certainty,
            }
            sources.extend(sources_for(lead.id, batch.id, values, kept))
        if sources:
            await self._imports.add_sources(tenant_id, sources, now=now)
        return batch


def values_of(lead: Lead) -> dict[str, str]:
    """A lead's details as an import's values (for files whose rows Sam turned straight
    into leads)."""
    return {
        "email": lead.email,
        "first_name": lead.first_name,
        "last_name": lead.last_name,
        "company": lead.company,
        "title": lead.title,
        "phone": lead.phone,
        "website": lead.website,
        "city": lead.city,
        "industry": lead.industry,
        "notes": lead.notes,
        "certainty": lead.certainty,
    }
