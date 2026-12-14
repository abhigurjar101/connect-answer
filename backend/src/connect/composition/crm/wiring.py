"""The CRM, and the wiring from its ports to the modules around it.

`crm` imports no other module. Here, on the tenant's session: the people and places are
read from `directory` (by id, and by name for a search); whether someone is one of the
organization's people is asked of `tenants`; the orders a referral source sent are counted
by `orders` (read only, never copied: a person by their NPI on the order, a place by its
own NPI and its people's); tasks and "Needs you" items go to `workqueue`; a stop's
appointment is booked and cancelled through `scheduling`. No other module imports crm.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.directory.wiring import directory_service
from connect.composition.identity.teams import team_directory
from connect.composition.scheduling.wiring import scheduling_service
from connect.composition.workqueue.wiring import TenantMembers, workqueue_service
from connect.integrations.ports import Geocoder
from connect.modules.crm.api.dependencies import CrmRuntime
from connect.modules.crm.application.details import CrmDetails
from connect.modules.crm.application.opportunities import CrmOpportunities
from connect.modules.crm.application.ports import (
    DirectoryEntry,
    Period,
    ReferralSource,
    TaskSummary,
)
from connect.modules.crm.application.service import CrmService
from connect.modules.crm.domain.accounts import Account, DirectoryKind
from connect.modules.crm.infrastructure.detail_repository import SqlDetailStore
from connect.modules.crm.infrastructure.opportunity_repository import SqlOpportunityStore
from connect.modules.crm.infrastructure.repository import SqlCrmStore
from connect.modules.directory.infrastructure.models import DirectoryPersonRow, DirectoryPlaceRow
from connect.modules.orders.infrastructure.reports import SqlOrderReports, period_starts
from connect.modules.scheduling.domain.appointments import LIVE, Booker, BookingDraft
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

OWNER = "crm"
ACCOUNT_RECORD = "crm_account"
"""How an account is named as the record of a task or a "Needs you" item."""
STOP_RECORD = "crm_visit_stop"
"""How a visit plan's stop is named as the record of an appointment."""


class CrmDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def entries(
        self, tenant_id: UUID, refs: Sequence[tuple[DirectoryKind, UUID]]
    ) -> dict[tuple[DirectoryKind, UUID], DirectoryEntry]:
        people = [i for k, i in refs if k == "person"]
        places = [i for k, i in refs if k == "place"]
        found: dict[tuple[DirectoryKind, UUID], DirectoryEntry] = {}
        if people:
            for row in await self._session.scalars(
                select(DirectoryPersonRow).where(
                    DirectoryPersonRow.tenant_id == tenant_id, DirectoryPersonRow.id.in_(people)
                )
            ):
                name = " ".join(f"{row.first_name} {row.last_name}".split())
                found[("person", row.id)] = DirectoryEntry(
                    "person", row.id, name, row.active, row.rep_user_id
                )
        if places:
            for row in await self._session.scalars(
                select(DirectoryPlaceRow).where(
                    DirectoryPlaceRow.tenant_id == tenant_id, DirectoryPlaceRow.id.in_(places)
                )
            ):
                found[("place", row.id)] = DirectoryEntry(
                    "place", row.id, row.name, row.active, row.rep_user_id
                )
        return found

    async def search(self, tenant_id: UUID, q: str, limit: int) -> list[tuple[DirectoryKind, UUID]]:
        directory = directory_service(self._session)
        people, _ = await directory.people(tenant_id, query=q, include_inactive=True, limit=limit)
        places, _ = await directory.places(tenant_id, query=q, include_inactive=True, limit=limit)
        found: list[tuple[DirectoryKind, UUID]] = [("person", p.id) for p in people]
        found.extend(("place", p.id) for p in places)
        return found


class CrmMembers:
    def __init__(self, session: AsyncSession) -> None:
        self._members = TenantMembers(session)

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await self._members.role(tenant_id, user_id) is not None


class OrderReferrals:
    """Orders sent by each referral source, counted by `orders` from the NPI on the order:
    a person's own, a place's own and those of the directory people at the place."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._reports = SqlOrderReports(session)

    async def _npis(
        self, tenant_id: UUID, sources: Sequence[ReferralSource]
    ) -> dict[UUID, frozenset[str]]:
        people = {s.directory_id for s in sources if s.kind == "person"}
        people |= {p for s in sources for p in s.people}
        places = {s.directory_id for s in sources if s.kind == "place"}
        person_npi: dict[UUID, str] = {}
        place_npi: dict[UUID, str] = {}
        if people:
            rows = await self._session.execute(
                select(DirectoryPersonRow.id, DirectoryPersonRow.npi).where(
                    DirectoryPersonRow.tenant_id == tenant_id,
                    DirectoryPersonRow.id.in_(list(people)),
                )
            )
            person_npi = {i: n for i, n in rows if n}
        if places:
            rows = await self._session.execute(
                select(DirectoryPlaceRow.id, DirectoryPlaceRow.npi).where(
                    DirectoryPlaceRow.tenant_id == tenant_id,
                    DirectoryPlaceRow.id.in_(list(places)),
                )
            )
            place_npi = {i: n for i, n in rows if n}
        found: dict[UUID, frozenset[str]] = {}
        for source in sources:
            numbers: set[str] = set()
            own = (person_npi if source.kind == "person" else place_npi).get(source.directory_id)
            if own:
                numbers.add(own)
            numbers |= {person_npi[p] for p in source.people if p in person_npi}
            found[source.account_id] = frozenset(numbers)
        return found

    async def counts(
        self, tenant_id: UUID, sources: Sequence[ReferralSource], start: date, end: date
    ) -> dict[UUID, int]:
        npis = await self._npis(tenant_id, sources)
        wanted = sorted({n for numbers in npis.values() for n in numbers})
        per_npi: dict[str, int] = {}
        for npi, _period, count in await self._reports.referrals(
            tenant_id, wanted, start, end, None
        ):
            per_npi[npi] = per_npi.get(npi, 0) + count
        return {a: sum(per_npi.get(n, 0) for n in numbers) for a, numbers in npis.items()}

    async def series(
        self, tenant_id: UUID, source: ReferralSource, start: date, end: date, period: Period
    ) -> list[tuple[date, int]]:
        numbers = (await self._npis(tenant_id, [source]))[source.account_id]
        totals = dict.fromkeys(period_starts(start, end, period), 0)
        for _npi, first, count in await self._reports.referrals(
            tenant_id, sorted(numbers), start, end, period
        ):
            if first is not None:
                totals[first] = totals.get(first, 0) + count
        return sorted(totals.items())


class CrmTasks:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        account_id: UUID,
        title: str,
        due_on: date | None,
        assigned_to: UUID | None,
    ) -> UUID:
        task = await self._work.add_task(
            tenant_id,
            by,
            title=title,
            record_type=ACCOUNT_RECORD,
            record_id=account_id,
            assigned_to=assigned_to,
            due_on=due_on.isoformat() if due_on else "",
        )
        return task.id

    async def of_account(self, tenant_id: UUID, by: UUID, account_id: UUID) -> list[TaskSummary]:
        found, _total = await self._work.tasks(
            tenant_id, by, record_type=ACCOUNT_RECORD, record_id=account_id, limit=200
        )
        return [
            TaskSummary(
                id=t.id, title=t.title, status=t.status, due_on=t.due_on, assigned_to=t.assigned_to
            )
            for t in found
        ]


class CrmAppointments:
    def __init__(self, session: AsyncSession) -> None:
        self._scheduling = scheduling_service(session)

    async def book(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        stop_id: UUID,
        starts_at: datetime,
        minutes: int,
        resource_id: UUID | None,
        type_id: UUID | None,
        purpose: str,
    ) -> UUID:
        booked = await self._scheduling.book(
            tenant_id,
            BookingDraft(
                record_type=STOP_RECORD,
                record_id=stop_id,
                starts_at=starts_at,
                type_id=type_id,
                ends_at=None if type_id else starts_at + timedelta(minutes=minutes),
                mode=None if type_id else "in_person",
                resource_id=resource_id,
                purpose=purpose,
                notify=False,
            ),
            Booker(origin="person", user_id=by),
        )
        return booked.id

    async def cancel(self, tenant_id: UUID, by: UUID, appointment_id: UUID, reason: str) -> None:
        found = await self._scheduling.appointment(tenant_id, appointment_id)
        if found.status in LIVE:
            await self._scheduling.move(
                tenant_id, appointment_id, "cancelled", Booker(origin="person", user_id=by), reason
            )


class CrmNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, account: Account, kind: str, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=account.tenant_id,
                kind=kind,
                record_type=ACCOUNT_RECORD,
                record_id=account.id,
                summary=summary,
                raised_by="gone_quiet",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                assigned_to=account.owner_user_id,
                details={"account_id": str(account.id)},
                source="crm",
            )
        )


def crm_with(session: AsyncSession, *, now: Callable[[], datetime] = utcnow) -> CrmService:
    return CrmService(
        SqlCrmStore(session),
        directory=CrmDirectory(session),
        members=CrmMembers(session),
        referrals=OrderReferrals(session),
        tasks=CrmTasks(session),
        appointments=CrmAppointments(session),
        queue=CrmNeedsYou(session),
        now=now,
    )


def crm_service(session: AsyncSession) -> CrmService:
    return crm_with(session)


class CrmLocator:
    """An account's directory address on the map, through the maps provider. Only the
    address is sent, and only when a person asks."""

    def __init__(self, session: AsyncSession, geocoder: Geocoder) -> None:
        self._session = session
        self._geocoder = geocoder

    async def locate(
        self, tenant_id: UUID, kind: DirectoryKind, directory_id: UUID
    ) -> tuple[float, float, str] | None:
        model = DirectoryPersonRow if kind == "person" else DirectoryPlaceRow
        row = await self._session.scalar(
            select(model).where(model.tenant_id == tenant_id, model.id == directory_id)
        )
        if row is None:
            return None
        parts = [row.line1, row.city, " ".join(p for p in (row.state, row.zip) if p)]
        address = ", ".join(p for p in parts if p)
        if not address:
            return None
        point = await asyncio.to_thread(self._geocoder.locate, address)
        if point is None:
            return None
        return point.latitude, point.longitude, ", ".join(p for p in (row.city, row.state) if p)


def crm_opportunities(
    geocoder: Geocoder | None,
) -> Callable[[AsyncSession, CrmService], CrmOpportunities]:
    def build(session: AsyncSession, crm: CrmService) -> CrmOpportunities:
        return CrmOpportunities(
            SqlOpportunityStore(session),
            crm,
            members=CrmMembers(session),
            locator=CrmLocator(session, geocoder) if geocoder is not None else None,
        )

    return build


def crm_details(session: AsyncSession, crm: CrmService, deals: CrmOpportunities) -> CrmDetails:
    return CrmDetails(SqlDetailStore(session), crm, deals)


def build_crm_runtime(settings: Settings | None = None) -> CrmRuntime:
    """The map uses the maps provider set up for routes (the made-up one locally)."""
    geocoder: Geocoder | None = None
    if settings is not None:
        from connect.composition.scheduling.routes import build_maps

        geocoder = build_maps(settings)[0]
    return CrmRuntime(
        service=crm_service,
        team_scope=team_directory,
        opportunities=crm_opportunities(geocoder),
        details=crm_details,
    )
