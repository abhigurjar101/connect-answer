"""Healthcare Core readiness: what the other modules hold of a medical organization's setup.

`tenants` declares the `HealthcareSetupSource` port and imports no other module; the hosts
count here, on the tenant's session, through each module's own application API: order
types and their default items (`orders`), doctors (`directory`), payers (`coverage`), fee
schedules in effect (`billing`) and the HCPCS and ICD-10 catalogs (`reference`). Only
counts leave this file. Nothing is written.

`SetupReadiness` gives code (the check builder, later) a feature's readiness for one
organization: "setup missing" before a real transaction. The caller says whether the
organization is medical (the organization type is kept on the control plane); outside
healthcare nothing is ever missing.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.wiring import pricing_service
from connect.composition.coverage.wiring import payer_service
from connect.composition.directory.wiring import directory_service
from connect.composition.orders.wiring import order_type_basics
from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.infrastructure.hcpcs_repository import SqlHcpcsStore
from connect.modules.reference.infrastructure.icd_repository import SqlIcdStore
from connect.modules.tenants.application.setup import OrganizationSetup
from connect.modules.tenants.domain.onboarding import Feature, Readiness, SetupCounts
from connect.modules.tenants.domain.tenant import Tenant
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlInvitationStore,
    SqlMemberStore,
    SqlProfileStore,
    SqlSkipStore,
)
from connect.platform.common.time import utcnow
from connect.platform.messaging.outbox import SqlOutbox

_PAGE = 200
_MAX_PAGES = 50
"""Counting stops after this many pages."""


class ModuleSetupCounts:
    """`tenants`' `HealthcareSetupSource`, on a tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def counts(self, tenant_id: UUID) -> SetupCounts:
        listed, with_items = await self._order_types(tenant_id)
        return SetupCounts(
            order_types_listed=listed,
            order_types_with_items=with_items,
            doctors=await self._doctors(tenant_id),
            payers=await self._payers(tenant_id),
            fee_schedules=await self._fee_schedules(tenant_id, utcnow().date()),
            hcpcs_codes=await SqlHcpcsStore(self._session).count(tenant_id),
            icd_codes=await IcdLookup(SqlIcdStore(self._session)).loaded(tenant_id),
        )

    async def _order_types(self, tenant_id: UUID) -> tuple[int, int]:
        service = order_type_basics(self._session)
        listed = with_items = 0
        for view in await service.types(tenant_id):
            if not view.active:
                continue
            listed += 1
            if await service.lines(tenant_id, view.code):
                with_items += 1
        return listed, with_items

    async def _doctors(self, tenant_id: UUID) -> int:
        directory = directory_service(self._session)
        found = 0
        for page in range(_MAX_PAGES):
            people, total = await directory.people(tenant_id, limit=_PAGE, offset=page * _PAGE)
            found += sum(1 for person in people if person.active and person.npi)
            if (page + 1) * _PAGE >= total or not people:
                break
        return found

    async def _payers(self, tenant_id: UUID) -> int:
        payers = await payer_service(self._session).all(tenant_id)
        return sum(1 for payer in payers if payer.active)

    async def _fee_schedules(self, tenant_id: UUID, today: date) -> int:
        pricing = pricing_service(self._session)
        found = 0
        for page in range(_MAX_PAGES):
            schedules, total = await pricing.schedules(
                tenant_id, active_only=True, limit=_PAGE, offset=page * _PAGE
            )
            for schedule in schedules:
                versions = await pricing.versions(tenant_id, schedule.id)
                if any(version.applies_on(today) for version in versions):
                    found += 1
            if (page + 1) * _PAGE >= total or not schedules:
                break
        return found


class _NoControlPlane:
    """`SetupReadiness` never reads or moves the organization's lifecycle."""

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return None

    async def request_go_live(self, tenant_id: UUID) -> bool:
        return False


class SetupReadiness:
    """A feature's Healthcare Core readiness for one organization, on its own session.
    For the check builder to register "setup missing" checks: `ready` False with the
    `missing` items (each with where to set it up). Read-only."""

    def __init__(self, session: AsyncSession) -> None:
        branches = SqlBranchStore(session)
        self._setup = OrganizationSetup(
            tenants=_NoControlPlane(),
            profiles=SqlProfileStore(session),
            branches=branches,
            skips=SqlSkipStore(session),
            members=SqlMemberStore(session),
            invitations=SqlInvitationStore(session),
            outbox=SqlOutbox(session),
            links=branches,
            healthcare=ModuleSetupCounts(session),
        )

    async def readiness(self, tenant_id: UUID, feature: Feature, *, medical: bool) -> Readiness:
        return await self._setup.readiness_of(tenant_id, feature, medical=medical)
