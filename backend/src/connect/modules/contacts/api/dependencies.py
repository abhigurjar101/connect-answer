"""Composition root for the contacts routes.

The host builds one `ContactsRuntime` per process. It says where the lists of values come
from and which modules are told when two contacts are merged, so this module imports no
other module but `reference`'s types.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.contacts.application.consent import ConsentService
from connect.modules.contacts.application.contacts import ContactService, ContactWatcher
from connect.modules.contacts.application.ports import ContactMerged, ListSource
from connect.modules.contacts.application.profiles import PatientProfileService
from connect.modules.contacts.application.record import ContactRecordService
from connect.modules.contacts.application.record_ports import RecordPorts
from connect.modules.contacts.application.retention import RetentionService
from connect.modules.contacts.infrastructure.consent_repository import SqlConsentStore
from connect.modules.contacts.infrastructure.face_sheet_pdf import PillowFaceSheetPrinter
from connect.modules.contacts.infrastructure.record_repository import SqlRecordStore
from connect.modules.contacts.infrastructure.repository import SqlContactStore, SqlProfileStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import Level
from connect.platform.security.policies import require_tenant_access


def _none(_session: AsyncSession) -> Sequence[ContactMerged]:
    return ()


def _no_watchers(_session: AsyncSession) -> Sequence[ContactWatcher]:
    return ()


def own_ports(session: AsyncSession) -> RecordPorts:
    """Contacts' own tables and printer, with no other module wired."""
    return RecordPorts(store=SqlRecordStore(session), printer=PillowFaceSheetPrinter())


@dataclass(frozen=True, slots=True)
class ContactsRuntime:
    # The lists contacts checks fields against, on the tenant's session.
    lists: Callable[[AsyncSession], ListSource]
    # The modules whose records follow a merged contact, on the tenant's session.
    followers: Callable[[AsyncSession], Sequence[ContactMerged]] = _none
    # What other modules answer around a contact's record (orders, inventory, coverage,
    # tenants, documents, messaging), on the tenant's session.
    record: Callable[[AsyncSession], RecordPorts] = own_ports
    # Told when someone adds or changes a contact (integrations' HL7 feed).
    watchers: Callable[[AsyncSession], Sequence[ContactWatcher]] = _no_watchers
    # Patient-record retention, with each module's records it looks at, on the tenant's
    # session. None: its routes answer "not set up".
    retention: Callable[[AsyncSession], RetentionService] | None = None


@dataclass(frozen=True, slots=True)
class ContactsClient:
    """Contacts for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    contacts: ContactService
    profiles: PatientProfileService
    record: ContactRecordService
    may: Callable[[str], Awaitable[bool]]
    """Whether the signed-in person holds this permission at write (or read, for a
    `.see` permission), by the same rules as a route's check."""
    consent: ConsentService | None = None
    """Contact permission: consent events and the outbound setting."""
    email: str = ""
    """The signed-in person's email, kept with a confirmation they make."""


def get_contacts_runtime(request: Request) -> ContactsRuntime:
    runtime = getattr(request.app.state, "contacts", None)
    if not isinstance(runtime, ContactsRuntime):
        raise ServiceUnavailableError("contacts are not configured")
    return runtime


async def get_contacts(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ContactsRuntime, Depends(get_contacts_runtime)],
) -> AsyncIterator[ContactsClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use contacts")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            store = SqlContactStore(session)
            profiles = SqlProfileStore(session)
            lists = runtime.lists(session)
            ports = runtime.record(session)
            contacts = ContactService(
                store,
                lists,
                profiles=profiles,
                followers=runtime.followers(session),
                ports=ports,
                watchers=runtime.watchers(session),
            )

            async def may(code: str) -> bool:
                level = Level.READ if code.endswith(".see") else Level.WRITE
                return await granted_level(session, principal.user_id, code) >= level

            yield ContactsClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                contacts=contacts,
                profiles=PatientProfileService(profiles, store, lists),
                record=ContactRecordService(contacts, store, ports, profiles=profiles),
                may=may,
                consent=ConsentService(SqlConsentStore(session), store, audit=SqlAuditLog(session)),
                email=principal.email,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
