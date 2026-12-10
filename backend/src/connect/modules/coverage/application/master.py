"""Payer and plan master data use cases (t_0107): the history of each record, plan
administrators and networks, the ids other systems know a record by, and the payer portal and
integration directory.

Who may do it is decided by the route: `coverage.see` to look, `coverage.change` to change,
as for payers and plans. Nothing here is deleted: an administrator, network or source id is
switched off, and history is only added to.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

from connect.modules.coverage.application.ports import PayerStore
from connect.modules.coverage.domain.master import (
    DIRECTORY_DETAILS,
    DIRECTORY_EDI,
    EntityKind,
    HistoryAction,
    HistoryLine,
    MappedKind,
    PartyKind,
    PlanParty,
    SourceId,
    TypedDetail,
    clean_note,
    clean_party,
    clean_source_id,
    clean_system,
    field_changes,
    mapped_kind_of,
    party_values,
    taken_by_other,
    typed_details,
)
from connect.modules.coverage.domain.payers import Payer, payer_matches
from connect.modules.coverage.domain.plans import PayerPlan
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class HistoryStore(Protocol):
    async def add(self, line: HistoryLine) -> None: ...

    async def of(
        self, tenant_id: UUID, entity_kind: EntityKind, entity_key: str, *, limit: int
    ) -> builtins.list[HistoryLine]:
        """The record's lines, newest first."""
        ...


class PartyStore(Protocol):
    async def all(self, tenant_id: UUID) -> builtins.list[PlanParty]: ...

    async def get(self, tenant_id: UUID, party_id: UUID) -> PlanParty | None: ...

    async def add(self, party: PlanParty) -> None: ...

    async def save(self, party: PlanParty) -> None: ...


class SourceIdStore(Protocol):
    async def of_entity(
        self, tenant_id: UUID, entity_kind: MappedKind, entity_key: str
    ) -> builtins.list[SourceId]: ...

    async def matching(
        self, tenant_id: UUID, entity_kind: MappedKind, system: str, source_id: str
    ) -> builtins.list[SourceId]: ...

    async def of_tenant(self, tenant_id: UUID, entity_kind: MappedKind) -> builtins.list[SourceId]:
        """Every active source id of a kind."""
        ...

    async def get(self, tenant_id: UUID, item_id: UUID) -> SourceId | None: ...

    async def add(self, item: SourceId) -> None: ...

    async def save(self, item: SourceId) -> None: ...


class PlanLookup(Protocol):
    async def get(self, tenant_id: UUID, plan_id: UUID) -> PayerPlan | None: ...


# ---- history ------------------------------------------------------------------------------


def payer_fields(payer: Payer) -> dict[str, Any]:
    """What a payer says, field by field, for its history."""
    return {
        "name": payer.name,
        "aliases": list(payer.aliases),
        "route": payer.route,
        "medicare": payer.medicare,
        "phone": payer.phone,
        "fax": payer.fax,
        "claims_address": payer.claims_address,
        "website": payer.website,
        "notes": payer.notes,
        "active": payer.active,
        "auth_fax": payer.auth_fax,
        "appeal_days": payer.appeal_days,
        "eligibility_payer_id": payer.eligibility_payer_id,
        "states": list(payer.states),
        "member_prefixes": list(payer.member_prefixes),
        "branch_ids": [str(value) for value in payer.branch_ids],
        "route_ids": dict(payer.route_ids),
        "eligibility_identity": {
            "npi": payer.eligibility_identity.npi,
            "name": payer.eligibility_identity.name,
            "tax_id": payer.eligibility_identity.tax_id,
        },
        "member_id_formats": list(payer.member_id_formats),
        "end_date": payer.end_date,
        "payer_class": payer.payer_class,
        **{f"details.{key}": value for key, value in payer.details.items()},
    }


def plan_fields(plan: PayerPlan) -> dict[str, Any]:
    return {
        "code": plan.code,
        "name": plan.name,
        "plan_id": plan.plan_id,
        "plan_type": plan.plan_type,
        "administrator": plan.administrator,
        "administrator_id": plan.administrator_id,
        "employer": plan.employer,
        "network": plan.network,
        "network_id": plan.network_id,
        "notes": plan.notes,
        "active": plan.active,
        "end_date": plan.end_date,
        "payer_class": plan.payer_class,
    }


def source_id_fields(item: SourceId) -> dict[str, Any]:
    return {
        "entity": f"{item.entity_kind}:{item.entity_key}",
        "system": item.system,
        "source_id": item.source_id,
        "note": item.note,
        "active": item.active,
    }


class HistoryRecorder:
    """Adds a history line for a change, with the fields that differ. A change that changed
    nothing adds no line."""

    def __init__(
        self,
        store: HistoryStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._now = now
        self._new_id = new_id

    async def record(
        self,
        tenant_id: UUID,
        entity_kind: EntityKind,
        entity_key: str,
        *,
        by: UUID | None,
        action: HistoryAction,
        before: Mapping[str, Any] | None,
        after: Mapping[str, Any] | None,
        note: str = "",
    ) -> HistoryLine | None:
        changes = field_changes(before or {}, after or {})
        if action == "changed" and not changes:
            return None
        line = HistoryLine(
            id=self._new_id(),
            tenant_id=tenant_id,
            entity_kind=entity_kind,
            entity_key=entity_key[:80],
            at=self._now(),
            by=by,
            action=action,
            changes=changes,
            note=clean_note(note),
        )
        await self._store.add(line)
        return line

    async def of(
        self, tenant_id: UUID, entity_kind: EntityKind, entity_key: str, *, limit: int = 100
    ) -> builtins.list[HistoryLine]:
        return await self._store.of(
            tenant_id, entity_kind, entity_key.strip(), limit=max(1, min(limit, MAX_PAGE))
        )


# ---- administrators and networks ----------------------------------------------------------


class PartyService:
    def __init__(
        self,
        store: PartyStore,
        *,
        history: HistoryRecorder | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._history = history
        self._now = now
        self._new_id = new_id

    async def parties(
        self, tenant_id: UUID, *, kind: PartyKind | None = None, include_inactive: bool = True
    ) -> builtins.list[PlanParty]:
        found = [
            p
            for p in await self._store.all(tenant_id)
            if (kind is None or p.kind == kind) and (include_inactive or p.active)
        ]
        return sorted(found, key=lambda p: (p.kind, not p.active, p.name.casefold()))

    async def party(self, tenant_id: UUID, party_id: UUID) -> PlanParty:
        found = await self._store.get(tenant_id, party_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that administrator or network is not in your records")
        return found

    async def _unique(self, party: PlanParty) -> None:
        for other in await self._store.all(party.tenant_id):
            if (
                other.id != party.id
                and other.kind == party.kind
                and other.name.casefold() == party.name.casefold()
            ):
                raise ConflictError(f"{party.name} is already in your records")

    async def add(self, tenant_id: UUID, by: UUID | None, party: PlanParty) -> PlanParty:
        now = self._now()
        cleaned = clean_party(
            replace(
                party,
                id=self._new_id(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                active=True,
            )
        )
        await self._unique(cleaned)
        await self._store.add(cleaned)
        if self._history is not None:
            await self._history.record(
                tenant_id,
                cleaned.kind,
                str(cleaned.id),
                by=by,
                action="added",
                before=None,
                after=party_values(cleaned),
            )
        return cleaned

    async def change(
        self, tenant_id: UUID, by: UUID | None, party_id: UUID, party: PlanParty
    ) -> PlanParty:
        """Its kind, source and when it was added stay as they were."""
        before = await self.party(tenant_id, party_id)
        cleaned = clean_party(
            replace(
                party,
                id=before.id,
                tenant_id=tenant_id,
                kind=before.kind,
                source=before.source,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._unique(cleaned)
        await self._store.save(cleaned)
        if self._history is not None:
            action: HistoryAction = "changed"
            if before.active != cleaned.active:
                action = "reactivated" if cleaned.active else "deactivated"
            await self._history.record(
                tenant_id,
                cleaned.kind,
                str(cleaned.id),
                by=by,
                action=action,
                before=party_values(before),
                after=party_values(cleaned),
            )
        return cleaned


# ---- source ids ---------------------------------------------------------------------------


class SourceIdService:
    """The ids other systems know a payer, plan, administrator or network by."""

    def __init__(
        self,
        store: SourceIdStore,
        *,
        payers: PayerStore,
        plans: PlanLookup | None = None,
        parties: PartyStore | None = None,
        history: HistoryRecorder | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._payers = payers
        self._plans = plans
        self._parties = parties
        self._history = history
        self._now = now
        self._new_id = new_id

    async def _entity_key(self, tenant_id: UUID, kind: MappedKind, key: str) -> str:
        text = key.strip()
        if kind == "payer":
            payer = await self._payers.get(tenant_id, text)
            if payer is None:
                raise NotFoundError("that payer is not in your payers")
            return payer.payer_id
        try:
            record_id = UUID(text)
        except ValueError as error:
            raise ValidationError("name the record by its id") from error
        if kind == "plan":
            plan = await self._plans.get(tenant_id, record_id) if self._plans else None
            if plan is None or plan.tenant_id != tenant_id:
                raise NotFoundError("that plan or group is not in your records")
            return str(plan.id)
        party = await self._parties.get(tenant_id, record_id) if self._parties else None
        if party is None or party.tenant_id != tenant_id or party.kind != kind:
            raise NotFoundError("that administrator or network is not in your records")
        return str(party.id)

    async def of_entity(
        self, tenant_id: UUID, entity_kind: str, entity_key: str
    ) -> builtins.list[SourceId]:
        kind = mapped_kind_of(entity_kind)
        found = await self._store.of_entity(tenant_id, kind, entity_key.strip())
        return sorted(found, key=lambda s: (not s.active, s.system, s.source_id))

    async def add(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        entity_kind: str,
        entity_key: str,
        system: str,
        source_id: str,
        note: str = "",
    ) -> SourceId:
        kind = mapped_kind_of(entity_kind)
        now = self._now()
        item = clean_source_id(
            SourceId(
                id=self._new_id(),
                tenant_id=tenant_id,
                entity_kind=kind,
                entity_key=await self._entity_key(tenant_id, kind, entity_key),
                system=system,
                source_id=source_id,
                created_at=now,
                updated_at=now,
                note=note,
                created_by=by,
                updated_by=by,
            )
        )
        same = await self._store.matching(tenant_id, kind, item.system, item.source_id)
        taken = taken_by_other(item, same)
        if taken is not None:
            if taken.entity_key == item.entity_key:
                raise ConflictError("this id is already listed for the record")
            raise ConflictError(
                f"{item.system} id {item.source_id} already names another {kind}"
                f" ({taken.entity_key})"
            )
        await self._store.add(item)
        if self._history is not None:
            await self._history.record(
                tenant_id,
                kind,
                item.entity_key,
                by=by,
                action="added",
                before=None,
                after=source_id_fields(item),
                note=f"source id {item.system} {item.source_id}",
            )
        return item

    async def switch_off(
        self, tenant_id: UUID, by: UUID | None, item_id: UUID, note: str = ""
    ) -> SourceId:
        found = await self._store.get(tenant_id, item_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that source id is not in your records")
        if not found.active:
            raise ConflictError("the source id is already switched off")
        updated = replace(found, active=False, updated_at=self._now(), updated_by=by)
        await self._store.save(updated)
        if self._history is not None:
            await self._history.record(
                tenant_id,
                found.entity_kind,
                found.entity_key,
                by=by,
                action="removed",
                before=source_id_fields(found),
                after=source_id_fields(updated),
                note=note or f"source id {found.system} {found.source_id} switched off",
            )
        return updated

    async def resolve(
        self, tenant_id: UUID, entity_kind: str, system: str, source_id: str
    ) -> str | None:
        """The record another system's id names, or None. Never a guess: the same system
        and the same id."""
        kind = mapped_kind_of(entity_kind)
        found = [
            s
            for s in await self._store.matching(
                tenant_id, kind, clean_system(system), source_id.strip()
            )
            if s.active
        ]
        return found[0].entity_key if len(found) == 1 else None


# ---- the payer portal and integration directory -------------------------------------------


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    payer: Payer
    portal: Mapping[str, Any]
    """The payer's portal, remittance and claim submission details (`DIRECTORY_DETAILS`)."""
    edi: tuple[str, ...]
    """The EDI transactions the payer is marked as supporting: 837P, 837I, 835, 276."""
    source_ids: tuple[SourceId, ...]
    typed: tuple[TypedDetail, ...]

    @property
    def ended(self) -> bool:
        return self.payer.end_date is not None and self.payer.end_date <= date.today()


class PayerDirectory:
    """How to reach each payer: authorization route and fax, portal and its contacts,
    eligibility and claim ids, claim submission and EDI, and other systems' ids. Read-only."""

    def __init__(self, payers: PayerStore, source_ids: SourceIdStore) -> None:
        self._payers = payers
        self._source_ids = source_ids

    async def entries(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        portal: str = "",
    ) -> builtins.list[DirectoryEntry]:
        payers = [
            p
            for p in await self._payers.all(tenant_id)
            if (include_inactive or p.active) and (not query.strip() or payer_matches(p, query))
        ]
        ids: dict[str, list[SourceId]] = {}
        for item in await self._source_ids.of_tenant(tenant_id, "payer"):
            ids.setdefault(item.entity_key, []).append(item)
        found: list[DirectoryEntry] = []
        for payer in sorted(payers, key=lambda p: (p.name.casefold(), p.payer_id)):
            details = payer.details
            kept = {key: details[key] for key in DIRECTORY_DETAILS if details.get(key)}
            wanted = portal.strip().casefold()
            if wanted and wanted not in str(kept.get("portal_type", "")).casefold():
                continue
            edi = tuple(
                key.removeprefix("edi_").upper() for key in DIRECTORY_EDI if details.get(key)
            )
            found.append(
                DirectoryEntry(
                    payer=payer,
                    portal=kept,
                    edi=edi,
                    source_ids=tuple(ids.get(payer.payer_id, ())),
                    typed=typed_details(details),
                )
            )
        return found
