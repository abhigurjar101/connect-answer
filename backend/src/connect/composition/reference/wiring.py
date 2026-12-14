"""The lists of values every module offers, and the wiring from a module's port to them.

`reference` imports no other module, so the hosts add each module's lists to its registry
here, once per process, and give a module its own lists on a tenant's session.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.inventory.stock_lists import STOCK_LISTS
from connect.composition.reference.setup_records import record_registry
from connect.modules.billing.domain.lists import DEFAULT_LISTS as BILLING_LISTS
from connect.modules.contacts.domain.lists import DEFAULT_LISTS as CONTACTS_LISTS
from connect.modules.coverage.domain.lists import DEFAULT_LISTS as COVERAGE_LISTS
from connect.modules.directory.domain.lists import DEFAULT_LISTS as DIRECTORY_LISTS
from connect.modules.documents.domain.lists import DEFAULT_LISTS as DOCUMENTS_LISTS
from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_SCREEN_LISTS
from connect.modules.intake.domain.lists import OWN_LISTS as INTAKE_LISTS
from connect.modules.orders.domain.lists import DEFAULT_LISTS as ORDERS_LISTS
from connect.modules.reference.api.dependencies import ReferenceRuntime
from connect.modules.reference.application.hcpcs import HcpcsReference
from connect.modules.reference.application.lists import ListRegistry, OwnerLists, ReferenceLists
from connect.modules.reference.domain.code_lists import DEFAULT_LISTS as CODE_TABLE_LISTS
from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, options_from
from connect.modules.reference.infrastructure.hcpcs_repository import SqlHcpcsStore
from connect.modules.reference.infrastructure.repository import SqlListStore
from connect.modules.scheduling.domain import lists as scheduling_lists
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS as WORKQUEUE_LISTS

SCHEDULING_LISTS: tuple[ListDef, ...] = tuple(
    ListDef(
        owner=scheduling_lists.OWNER,
        key=item.key,
        label=item.label,
        group=scheduling_lists.GROUP,
        options=options_from(item.values),
        origin="standard",
        note=ORIGIN_NOTE["standard"],
    )
    for item in scheduling_lists.LISTS
)
"""Scheduling imports no other module, so its lists are made into definitions here."""

INTAKE_VIEW = "intake"
"""The view of the lists Intake's screens show."""


@cache
def list_registry() -> ListRegistry:
    """Every module's lists. Add a module's lists here when it gets its first. The view
    `intake` is every list Intake's Lists tab shows, its own and other modules', in its
    order."""
    registry = ListRegistry(
        (
            *INTAKE_LISTS,
            *DIRECTORY_LISTS,
            *COVERAGE_LISTS,
            *CONTACTS_LISTS,
            *DOCUMENTS_LISTS,
            *ORDERS_LISTS,
            *WORKQUEUE_LISTS,
            *STOCK_LISTS,
            *SCHEDULING_LISTS,
            *BILLING_LISTS,
            *CODE_TABLE_LISTS,
        )
    )
    registry.add_view(INTAKE_VIEW, [(item.owner, item.key) for item in INTAKE_SCREEN_LISTS])
    return registry


def owner_lists(*owners: str) -> Callable[[AsyncSession], OwnerLists]:
    """One module's lists on a tenant's session: what the module's own port is wired to.
    A module that also shows another module's lists names both owners, its own first."""
    registry = list_registry()

    def build(session: AsyncSession) -> OwnerLists:
        return ReferenceLists(SqlListStore(session), registry).for_owner(*owners)

    return build


def build_reference_runtime() -> ReferenceRuntime:
    return ReferenceRuntime(registry=list_registry(), records=record_registry())


def hcpcs_reference(session: AsyncSession) -> HcpcsReference:
    """The HCPCS Level II codes loaded from CMS's file, on a tenant's session. Intake and
    billing read them through their own ports."""
    return HcpcsReference(SqlHcpcsStore(session))
