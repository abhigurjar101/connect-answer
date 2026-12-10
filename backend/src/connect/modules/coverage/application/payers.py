"""The payer use cases: finding, adding, changing, deactivating and reactivating a payer, and
saving a whole list at once.

Who may do it is decided before the call: by the route's permission for coverage's own
routes, and by the calling module (Intake checks for an administrator on its old route). A
payer is never deleted one at a time: deactivating keeps it on the orders that name it and
stops it being matched to new documents. Other modules keep a payer's id on their records;
no database key joins them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from uuid import UUID

from connect.modules.coverage.application.master import HistoryRecorder, payer_fields
from connect.modules.coverage.application.ports import PayerStore
from connect.modules.coverage.domain.master import HistoryAction
from connect.modules.coverage.domain.payer_class import clean_payer_class
from connect.modules.coverage.domain.payers import (
    Payer,
    clean_payer,
    clean_payers,
    payer_duplicate,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

MAX_PAGE = 200


def _by_name(payers: Sequence[Payer]) -> list[Payer]:
    return sorted(payers, key=lambda payer: (payer.name.casefold(), payer.payer_id))


def _kept(payer: Payer, old: Payer | None) -> Payer:
    """A payer of a whole list saved at once keeps where it came from and its eligibility
    id; a list that does not send the branches, route ids, eligibility identity or member id
    formats (Intake's Fee schedule) keeps them too."""
    if old is None:
        return replace(
            payer, source="person", legacy_id=None, eligibility_payer_id="", end_date=None
        )
    return replace(
        payer,
        # The class is set on its own route (`set_payer_class`); a list that does not send
        # it keeps it.
        payer_class=payer.payer_class or old.payer_class,
        source=old.source,
        end_date=old.end_date,
        legacy_id=old.legacy_id,
        eligibility_payer_id=old.eligibility_payer_id,
        branch_ids=payer.branch_ids or old.branch_ids,
        route_ids=payer.route_ids or old.route_ids,
        eligibility_identity=payer.eligibility_identity
        if payer.eligibility_identity.given
        else old.eligibility_identity,
        member_id_formats=payer.member_id_formats or old.member_id_formats,
        details=payer.details or old.details,
    )


class PayerService:
    def __init__(self, store: PayerStore, *, history: HistoryRecorder | None = None) -> None:
        self._store = store
        self._history = history
        # Each change is kept in coverage's master history when given (t_0107).

    async def _record(
        self,
        tenant_id: UUID,
        payer_id: str,
        *,
        by: UUID | None,
        action: HistoryAction,
        before: Payer | None,
        after: Payer | None,
        note: str = "",
    ) -> None:
        if self._history is None:
            return
        await self._history.record(
            tenant_id,
            "payer",
            payer_id,
            by=by,
            action=action,
            before=payer_fields(before) if before else None,
            after=payer_fields(after) if after else None,
            note=note,
        )

    async def all(self, tenant_id: UUID) -> list[Payer]:
        """Every payer, active or not, by name: what a payer on a document is matched
        against (only active ones match)."""
        return _by_name(await self._store.all(tenant_id))

    async def payers(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
        branch_id: UUID | None = None,
    ) -> tuple[list[Payer], int]:
        """One page of the payers. Inactive payers only when asked for; with a branch, only
        those used at it."""
        return await self._store.page(
            tenant_id,
            query=query,
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
            branch_id=branch_id,
        )

    async def payer(self, tenant_id: UUID, payer_id: str) -> Payer | None:
        return await self._store.get(tenant_id, payer_id.strip())

    async def existing(self, tenant_id: UUID, payer_id: str) -> Payer:
        payer = await self.payer(tenant_id, payer_id)
        if payer is None:
            raise NotFoundError("that payer is not in your payers")
        return payer

    async def add(
        self,
        tenant_id: UUID,
        payer: Payer,
        *,
        legacy_id: str | None = None,
        by: UUID | None = None,
    ) -> Payer:
        """Someone adds a payer. An id already used, or a name written the same way as
        another payer's, is refused. With a `legacy_id` it was loaded."""
        payer = clean_payer(
            replace(
                payer,
                active=True,
                source="legacy" if legacy_id else "person",
                legacy_id=legacy_id or None,
            )
        )
        if await self._store.get(tenant_id, payer.payer_id) is not None:
            raise ConflictError(f"payer ID {payer.payer_id} is already in your payers")
        payer_duplicate(payer, await self._store.all(tenant_id))
        await self._store.add(tenant_id, payer)
        await self._record(
            tenant_id, payer.payer_id, by=by, action="added", before=None, after=payer
        )
        return payer

    async def change(
        self,
        tenant_id: UUID,
        payer_id: str,
        payer: Payer,
        *,
        keep_details: bool = False,
        by: UUID | None = None,
    ) -> Payer:
        """Someone changes a payer. Its id, whether it is active, and where it came from
        stay as they were. With `keep_details`, so do its other details (a screen that does
        not show them)."""
        before = await self.existing(tenant_id, payer_id)
        payer = clean_payer(
            replace(
                payer,
                payer_id=before.payer_id,
                active=before.active,
                source=before.source,
                legacy_id=before.legacy_id,
                eligibility_payer_id=before.eligibility_payer_id,
                details=before.details if keep_details else payer.details,
                end_date=before.end_date,
                # Set on its own route (`set_payer_class`): a change keeps it.
                payer_class=before.payer_class,
            )
        )
        payer_duplicate(payer, await self._store.all(tenant_id))
        await self._store.save(tenant_id, payer)
        await self._record(
            tenant_id, payer.payer_id, by=by, action="changed", before=before, after=payer
        )
        return payer

    async def set_active(
        self, tenant_id: UUID, payer_id: str, active: bool, *, by: UUID | None = None
    ) -> Payer:
        before = await self.existing(tenant_id, payer_id)
        payer = replace(before, active=active)
        await self._store.save(tenant_id, payer)
        if before.active != active:
            await self._record(
                tenant_id,
                payer.payer_id,
                by=by,
                action="reactivated" if active else "deactivated",
                before=before,
                after=payer,
            )
        return payer

    async def set_end_date(
        self,
        tenant_id: UUID,
        payer_id: str,
        end_date: date | None,
        *,
        by: UUID | None = None,
        note: str = "",
    ) -> Payer:
        """The day the payer stops being used, or none. Informational (t_0107): matching
        and what is offered do not change."""
        before = await self.existing(tenant_id, payer_id)
        payer = replace(before, end_date=end_date)
        await self._store.save(tenant_id, payer)
        await self._record(
            tenant_id,
            payer.payer_id,
            by=by,
            action="ended" if end_date else "changed",
            before=before,
            after=payer,
            note=note,
        )
        return payer

    async def replace_all(
        self, tenant_id: UUID, payers: Sequence[Payer], *, by: UUID | None = None
    ) -> list[Payer]:
        """The whole list at once, as Intake's settings page saves it. A payer that was in
        the list before keeps where it came from (and its end date)."""
        before = {payer.payer_id: payer for payer in await self._store.all(tenant_id)}
        cleaned = [_kept(payer, before.get(payer.payer_id)) for payer in clean_payers(payers)]
        await self._store.replace_all(tenant_id, cleaned)
        if self._history is not None:
            kept = {payer.payer_id for payer in cleaned}
            for payer in cleaned:
                old = before.get(payer.payer_id)
                await self._record(
                    tenant_id,
                    payer.payer_id,
                    by=by,
                    action="changed" if old else "added",
                    before=old,
                    after=payer,
                    note="whole payer list saved",
                )
            for payer_id, old in before.items():
                if payer_id not in kept:
                    await self._record(
                        tenant_id,
                        payer_id,
                        by=by,
                        action="removed",
                        before=old,
                        after=None,
                        note="left out when the whole payer list was saved",
                    )
        return cleaned

    async def set_payer_class(
        self, tenant_id: UUID, payer_id: str, payer_class: str, *, by: UUID | None = None
    ) -> Payer:
        """The payer's class (GF1), a code of the `payer_class` list. Empty: none of its
        own, so rules read the default from the payer record, if any. Kept in the payer's
        history like any other change."""
        before = await self.existing(tenant_id, payer_id)
        payer = replace(before, payer_class=clean_payer_class(payer_class))
        if payer.payer_class == before.payer_class:
            return before
        await self._store.save(tenant_id, payer)
        await self._record(
            tenant_id, payer.payer_id, by=by, action="changed", before=before, after=payer
        )
        return payer

    async def map_eligibility(
        self, tenant_id: UUID, payer_id: str, source_payer_id: str, *, by: UUID | None = None
    ) -> Payer:
        """Name the eligibility provider's id for this payer. Empty: the payer's own id."""
        text = source_payer_id.strip()
        if len(text) > 80 or any(character.isspace() for character in text):
            raise ValidationError("the provider's payer id is at most 80 characters, no spaces")
        before = await self.existing(tenant_id, payer_id)
        payer = replace(before, eligibility_payer_id=text)
        await self._store.save(tenant_id, payer)
        await self._record(
            tenant_id, payer.payer_id, by=by, action="changed", before=before, after=payer
        )
        return payer
