"""The directory of outside people and places, and the wiring from a module's port to it.

`directory` imports no other module but `reference`'s types, so the hosts give it its lists
here. The state on an address uses Intake's `us_state` list until a shared address list
exists, so the directory reads its own lists and Intake's. Whether a marketing rep is one
of the organization's people is asked of `tenants` (`TenantMembers`). The public NPI
registry (NPPES) and CMS's Order and Referring data (PECOS) are the adapters Intake uses,
switched on by the same settings; "off" leaves the directory's search and PECOS check
"not set up".

`OrderingEnrollment` is the orders module's PECOS port: the order check "The ordering
doctor is enrolled in Medicare (PECOS)" asks it with the order's NPI only.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.reference.wiring import owner_lists
from connect.composition.workqueue.wiring import TenantMembers, workqueue_service
from connect.integrations.exclusions.oig_leie import build_oig_leie
from connect.integrations.npi.nppes import build_nppes
from connect.integrations.npi.order_referring import build_order_referring
from connect.integrations.ports import (
    ExclusionList,
    NotConnected,
    OutsideSystemError,
    PractitionerEnrollment,
)
from connect.modules.directory.api.dependencies import DirectoryRuntime
from connect.modules.directory.application.exclusions import ExclusionService
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person
from connect.modules.directory.domain.exclusions import ExclusionCheck
from connect.modules.directory.domain.lists import OWNER as DIRECTORY_LISTS
from connect.modules.directory.infrastructure.exclusions_repository import SqlExclusionStore
from connect.modules.directory.infrastructure.repository import SqlDirectoryStore
from connect.modules.intake.domain.lists import OWNER as INTAKE_LISTS
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.config.settings import Settings, load_settings

directory_lists = owner_lists(DIRECTORY_LISTS, INTAKE_LISTS)


class DirectoryMembers:
    """The directory's `Members` port: one of the organization's people, from `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._members = TenantMembers(session)

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await self._members.role(tenant_id, user_id) is not None


def directory_service(session: AsyncSession) -> DirectoryService:
    """The directory on a tenant's session: what a module's own port is wired to."""
    return DirectoryService(
        SqlDirectoryStore(session), directory_lists(session), members=DirectoryMembers(session)
    )


class DirectoryReview:
    """The directory's `ReviewQueue`: a possible exclusion-list match or a failed lookup
    becomes a "Needs you" item on the doctor, for a person to check. Only the doctor's
    name and the list's name go in the summary."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_review(self, check: ExclusionCheck, person: Person, summary: str) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=check.tenant_id,
                kind=f"exclusion_{check.outcome}",
                record_type="directory_person",
                record_id=person.id,
                summary=summary[:300],
                raised_by="exclusion screening",
                raised_by_module="directory",
                opened_at=check.checked_at,
                details={"check_id": str(check.id), "source": check.source},
                # The work queue has no "directory" source yet: an outside list's lookup.
                source="integrations",
            )
        )
        return item_id


def exclusion_lists(settings: Settings) -> tuple[ExclusionList, ...]:
    """The public exclusion lists switched on. SAM.gov (`integrations/exclusions/sam.py`)
    is left out until the organization has a SAM.gov account."""
    found: list[ExclusionList] = []
    oig = build_oig_leie(settings.directory_oig_leie_source)
    if oig is not None:
        found.append(oig)
    return tuple(found)


def exclusion_service(session: AsyncSession, lists: tuple[ExclusionList, ...]) -> ExclusionService:
    """Exclusion screening on a tenant's session (the scheduled screening). The lists are
    built once per pass, so each is read once."""
    return ExclusionService(
        directory_service(session),
        SqlExclusionStore(session),
        lists=lists,
        review=DirectoryReview(session),
    )


def build_directory_runtime(settings: Settings | None = None) -> DirectoryRuntime:
    resolved = settings or load_settings()
    return DirectoryRuntime(
        lists=directory_lists,
        members=DirectoryMembers,
        registry=build_nppes(resolved.intake_nppes_url),
        enrollment=build_order_referring(resolved.intake_pecos_order_referring_source),
        exclusion_lists=exclusion_lists(resolved),
        review=DirectoryReview,
    )


@lru_cache(maxsize=1)
def _process_enrollment() -> PractitionerEnrollment | None:
    """One PECOS adapter per process (it keeps answers for a day), from the settings."""
    return build_order_referring(load_settings().intake_pecos_order_referring_source)


class OrderingEnrollment:
    """Orders' `Enrollment` port over CMS's Order and Referring data. Only the NPI is
    sent. None when the source is switched off or did not answer."""

    def __init__(self, source: PractitionerEnrollment | None = None) -> None:
        self._source = source if source is not None else _process_enrollment()

    async def enrolled(self, npi: str) -> bool | None:
        if self._source is None:
            return None
        try:
            answer = await asyncio.to_thread(self._source.ordering, npi)
        except NotConnected, OutsideSystemError:
            return None
        return answer.enrolled
