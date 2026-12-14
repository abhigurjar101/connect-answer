"""Contacts, and the wiring from a module's port to it.

`contacts` imports no other module but `reference`'s types, so the hosts give it its lists
and the modules it tells about merges here. The fields of a contact still use Intake's
patient lists (gender, title, language, address type, state, time zone and the rest) until
the patient screens move to contacts, so contacts reads its own lists and Intake's. When
two contacts are merged, Intake's cases and opportunities of the merged patient,
coverage's policies and eligibility results, the orders kept by `orders`, and the notes,
tasks and items the work queue keeps on the contact, the messages messaging keeps for it,
and the appointments scheduling keeps for it, billing's charges and claims, compliance's
monitored devices, and resupply's enrolments and cycles (a program both are enrolled in
keeps the kept contact's), move to the one kept, in the same transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import NoFiles
from connect.composition.integrations.events import ContactHl7Feed
from connect.composition.messaging.wiring import messaging_service
from connect.composition.reference.wiring import owner_lists
from connect.composition.rules.wiring import rule_service
from connect.composition.workflows.wiring import order_status_flow
from connect.modules.billing.application.merges import FollowContactMerges as BillingFollow
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.compliance.application.merges import FollowContactMerges as ComplianceFollow
from connect.modules.compliance.infrastructure.repository import SqlComplianceStore
from connect.modules.contacts.api.dependencies import ContactsRuntime
from connect.modules.contacts.application.consent import ConsentEventsFollow
from connect.modules.contacts.application.contacts import ContactService, ContactWatcher
from connect.modules.contacts.application.ports import ContactMerged
from connect.modules.contacts.application.profiles import PatientProfileService
from connect.modules.contacts.application.record import ContactRecordService
from connect.modules.contacts.domain.lists import OWNER as CONTACTS_LISTS
from connect.modules.contacts.infrastructure.consent_repository import SqlConsentStore
from connect.modules.contacts.infrastructure.repository import SqlContactStore, SqlProfileStore
from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.merges import FollowContactMerges as CoverageFollows
from connect.modules.coverage.infrastructure.records import SqlPolicyStore, SqlResultStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.infrastructure.repository import SqlDocumentStore
from connect.modules.intake.application.patients import FollowContactMerges
from connect.modules.intake.domain.lists import OWNER as INTAKE_LISTS
from connect.modules.intake.infrastructure.repository import SqlStore
from connect.modules.messaging.application.merges import FollowContactMerges as MessagingFollow
from connect.modules.messaging.infrastructure.repository import SqlMessagingStore
from connect.modules.orders.application.merges import FollowContactMerges as OrdersFollow
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.reference.domain.lists import ListDef
from connect.modules.resupply.application.merges import FollowContactMerges as ResupplyFollow
from connect.modules.resupply.infrastructure.repository import SqlResupplyStore
from connect.modules.scheduling.application.merges import FollowContactMerges as SchedulingFollow
from connect.modules.scheduling.infrastructure.repository import SqlSchedulingStore
from connect.modules.workqueue.application.merges import FollowContactMerges as WorkFollow
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.infrastructure.repository import SqlWorkStore
from connect.platform.config.settings import Settings

contact_lists = owner_lists(CONTACTS_LISTS, INTAKE_LISTS)


class _NoLists:
    """Intake's merge follower reads no document's kind."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return ()


_no_lists = _NoLists()


class _NoMembers:
    """Intake's merge follower assigns no task."""

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        return None


def change_watchers(session: AsyncSession) -> Sequence[ContactWatcher]:
    """Told when someone adds or changes a contact: integrations queues it for an HL7
    connection that asked (`composition/integrations/events.py`)."""
    return (ContactHl7Feed(session),)


def merge_followers(session: AsyncSession) -> Sequence[ContactMerged]:
    """Every module whose records point at a contact, told of a merge on this session."""
    results = EligibilityService(SqlResultStore(session), SqlPolicyStore(session))
    documents = DocumentService(SqlDocumentStore(session), NoFiles(), _no_lists)
    orders = OrderService(SqlOrderStore(session), _no_lists, flow=order_status_flow(session))
    work = WorkQueueService(SqlWorkStore(session), _no_lists, _NoMembers())
    return (
        FollowContactMerges(
            SqlStore(
                session,
                results,
                documents,
                orders,
                work,
                messaging_service(session),
                rule_service(session),
            )
        ),
        CoverageFollows(SqlPolicyStore(session), SqlResultStore(session)),
        OrdersFollow(SqlOrderStore(session)),
        WorkFollow(SqlWorkStore(session)),
        MessagingFollow(SqlMessagingStore(session)),
        SchedulingFollow(SqlSchedulingStore(session)),
        BillingFollow(SqlClaimStore(session)),
        ResupplyFollow(SqlResupplyStore(session)),
        ComplianceFollow(SqlComplianceStore(session)),
        ConsentEventsFollow(SqlConsentStore(session)),
    )


def contact_service(session: AsyncSession) -> ContactService:
    """Contacts on a tenant's session: what a module's own port is wired to."""
    return ContactService(
        SqlContactStore(session),
        contact_lists(session),
        profiles=SqlProfileStore(session),
        followers=merge_followers(session),
        watchers=change_watchers(session),
    )


def profile_service(session: AsyncSession) -> PatientProfileService:
    """The patient profiles on a tenant's session."""
    return PatientProfileService(
        SqlProfileStore(session), SqlContactStore(session), contact_lists(session)
    )


def build_contacts_runtime(settings: Settings | None = None) -> ContactsRuntime:
    """With the ports around a contact's record (see `composition/contacts/record.py`, imported
    here so that the hosts it needs, which import this one, are loaded first)."""
    from connect.composition.contacts.record import record_ports
    from connect.composition.contacts.retention import retention_service

    return ContactsRuntime(
        lists=contact_lists,
        followers=merge_followers,
        record=record_ports(settings),
        watchers=change_watchers,
        retention=retention_service,
    )


def contact_record_service(session: AsyncSession, settings: Settings) -> ContactRecordService:
    """The record around contacts on a tenant's session, for the scheduler's birthday
    greetings."""
    from connect.composition.contacts.record import record_ports

    ports = record_ports(settings)(session)
    store = SqlContactStore(session)
    contacts = ContactService(
        store,
        contact_lists(session),
        profiles=SqlProfileStore(session),
        followers=merge_followers(session),
        ports=ports,
        watchers=change_watchers(session),
    )
    return ContactRecordService(contacts, store, ports, profiles=SqlProfileStore(session))
