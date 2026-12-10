"""Consent events and the outbound setting in the tenant's database (t_0090).

The address a consent was given for is sealed, bound to "contacts_consent_events". The
database refuses to delete an event and to change one after it was revoked.
"""

from __future__ import annotations

import builtins
from typing import cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.contacts.domain.consent_events import (
    ConsentAction,
    ConsentChannel,
    ConsentEvent,
    ConsentSource,
    EventPurpose,
    OutboundSetting,
)
from connect.modules.contacts.infrastructure.models import (
    ContactConsentEventRow,
    ContactOutboundSettingRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_SEALED_AT = "contacts_consent_events"


class SqlConsentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _event(self, row: ContactConsentEventRow) -> ConsentEvent:
        address = ""
        if row.address_sealed is not None:
            cipher = await field_cipher(self._session)
            address = cipher.open(bytes(row.address_sealed), place(_SEALED_AT, "address", row.id))
        return ConsentEvent(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            channel=cast(ConsentChannel, row.channel),
            purpose=cast(EventPurpose, row.purpose),
            action=cast(ConsentAction, row.action),
            source=cast(ConsentSource, row.source),
            given_at=row.given_at,
            recorded_at=row.recorded_at,
            recorded_by=row.recorded_by,
            wording_text=row.wording_text,
            wording_version=row.wording_version,
            evidence_document_id=row.evidence_document_id,
            evidence_recording_ref=row.evidence_recording_ref,
            organization=row.organization,
            address=address,
            ai_disclosure=row.ai_disclosure,
            recording_consent=row.recording_consent,
            note=row.note,
            module=row.module,
            revoked_at=row.revoked_at,
            revoked_how=row.revoked_how,
            revoked_by=row.revoked_by,
        )

    async def events(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ConsentEvent]:
        rows = await self._session.scalars(
            select(ContactConsentEventRow)
            .where(
                ContactConsentEventRow.tenant_id == tenant_id,
                ContactConsentEventRow.contact_id == contact_id,
            )
            .order_by(ContactConsentEventRow.given_at.desc(), ContactConsentEventRow.id)
            .execution_options(populate_existing=True)
        )
        return [await self._event(row) for row in rows]

    async def get_event(self, tenant_id: UUID, event_id: UUID) -> ConsentEvent | None:
        row = await self._session.scalar(
            select(ContactConsentEventRow)
            .where(
                ContactConsentEventRow.tenant_id == tenant_id,
                ContactConsentEventRow.id == event_id,
            )
            .execution_options(populate_existing=True)
        )
        return await self._event(row) if row is not None else None

    async def add_event(self, event: ConsentEvent) -> None:
        sealed: bytes | None = None
        if event.address:
            cipher = await field_cipher(self._session)
            sealed = cipher.seal(event.address, place(_SEALED_AT, "address", event.id))
        self._session.add(
            ContactConsentEventRow(
                id=event.id,
                tenant_id=event.tenant_id,
                contact_id=event.contact_id,
                channel=event.channel,
                purpose=event.purpose,
                action=event.action,
                source=event.source,
                given_at=event.given_at,
                recorded_at=event.recorded_at,
                recorded_by=event.recorded_by,
                wording_text=event.wording_text,
                wording_version=event.wording_version,
                evidence_document_id=event.evidence_document_id,
                evidence_recording_ref=event.evidence_recording_ref,
                organization=event.organization,
                address_sealed=sealed,
                ai_disclosure=event.ai_disclosure,
                recording_consent=event.recording_consent,
                note=event.note,
                module=event.module,
                revoked_at=event.revoked_at,
                revoked_how=event.revoked_how,
                revoked_by=event.revoked_by,
            )
        )
        await self._session.flush()

    async def save_revocation(self, event: ConsentEvent) -> None:
        await self._session.execute(
            update(ContactConsentEventRow)
            .where(
                ContactConsentEventRow.tenant_id == event.tenant_id,
                ContactConsentEventRow.id == event.id,
            )
            .values(
                revoked_at=event.revoked_at,
                revoked_how=event.revoked_how,
                revoked_by=event.revoked_by,
            )
        )

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(ContactConsentEventRow)
            .where(
                ContactConsentEventRow.tenant_id == tenant_id,
                ContactConsentEventRow.contact_id == from_id,
            )
            .values(contact_id=to_id)
        )

    async def outbound(self, tenant_id: UUID) -> OutboundSetting | None:
        row = await self._session.scalar(
            select(ContactOutboundSettingRow)
            .where(ContactOutboundSettingRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return OutboundSetting(
            unasked_outbound=row.unasked_outbound,
            confirmed_by=row.confirmed_by,
            confirmed_by_email=row.confirmed_by_email,
            confirmed_at=row.confirmed_at,
            wording_version=row.wording_version,
            updated_by=row.updated_by,
            updated_at=row.updated_at,
        )

    async def save_outbound(self, tenant_id: UUID, setting: OutboundSetting) -> None:
        values = {
            "unasked_outbound": setting.unasked_outbound,
            "confirmed_by": setting.confirmed_by,
            "confirmed_by_email": setting.confirmed_by_email,
            "confirmed_at": setting.confirmed_at,
            "wording_version": setting.wording_version,
            "updated_by": setting.updated_by,
            "updated_at": setting.updated_at,
        }
        await self._session.execute(
            insert(ContactOutboundSettingRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )
