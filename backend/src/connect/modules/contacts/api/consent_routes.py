"""Contact permission over HTTP: a contact's consent history, recording and revoking a
consent, the answer "may we contact this person on this channel for this purpose, and why",
and the organization's "outbound to people who did not ask".

Looking needs `contacts.see`; recording and revoking need `contacts.change`; switching the
outbound setting needs `contacts.outbound.change` (administrators) and the confirmation of
the organization's own legal review. Registered before the contacts routes so that
`/outbound-setting` is not read as a contact's id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.contacts.api.dependencies import ContactsClient, get_contacts
from connect.modules.contacts.api.permissions import CHANGE, CHANGE_OUTBOUND, SEE
from connect.modules.contacts.application.consent import ConsentService
from connect.modules.contacts.domain.consent_events import (
    OUTBOUND_WORDING,
    OUTBOUND_WORDING_VERSION,
    ConsentEvent,
    ContactVerdict,
    NewConsent,
    OutboundSetting,
)
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/contacts", tags=["contacts"])

Client = Annotated[ContactsClient, Depends(get_contacts)]


def _consent(client: ContactsClient) -> ConsentService:
    if client.consent is None:
        raise ServiceUnavailableError("contact permission is not set up")
    return client.consent


class ConsentEventModel(BaseModel):
    id: UUID
    contact_id: UUID
    channel: str
    purpose: str
    action: str
    source: str
    given_at: datetime
    recorded_at: datetime
    recorded_by: UUID | None
    wording_text: str
    wording_version: str
    evidence_document_id: UUID | None
    evidence_recording_ref: str
    organization: str
    address: str
    """The number or email address it was given for."""
    ai_disclosure: bool
    recording_consent: bool
    note: str
    module: str
    revoked_at: datetime | None
    revoked_how: str
    revoked_by: UUID | None
    active: bool

    @classmethod
    def of(cls, event: ConsentEvent) -> ConsentEventModel:
        return cls(
            id=event.id,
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
            address=event.address,
            ai_disclosure=event.ai_disclosure,
            recording_consent=event.recording_consent,
            note=event.note,
            module=event.module,
            revoked_at=event.revoked_at,
            revoked_how=event.revoked_how,
            revoked_by=event.revoked_by,
            active=event.active,
        )


class ConsentEventsResponse(BaseModel):
    events: list[ConsentEventModel]


class ConsentEventBody(BaseModel):
    channel: str = Field(max_length=10)
    """text, email or voice."""
    purpose: str = Field(max_length=30)
    """care_coordination, order_updates, marketing or acquisition; `all` only to revoke."""
    action: str = Field(default="given", max_length=10)
    """given or revoked."""
    source: str = Field(max_length=20)
    """web_form, meta_lead_form, phone, paper, portal, import or staff."""
    given_at: datetime
    wording_text: str = Field(default="", max_length=4000)
    wording_version: str = Field(default="", max_length=40)
    evidence_document_id: UUID | None = None
    evidence_recording_ref: str = Field(default="", max_length=200)
    organization: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=254)
    ai_disclosure: bool = False
    recording_consent: bool = False
    note: str = Field(default="", max_length=500)


class RevokeBody(BaseModel):
    how: str = Field(max_length=20)
    """phone, email, paper, portal or staff."""


class ContactVerdictModel(BaseModel):
    channel: str
    purpose: str
    allowed: bool
    rule: str
    """transactional, consent_event, channel_consent, unasked_outbound (allowed), or
    refused, revoked, no_consent, call_terms (not allowed)."""
    reason: str
    consent_event_id: UUID | None
    ai_disclosure: bool
    recording_consent: bool

    @classmethod
    def of(cls, verdict: ContactVerdict) -> ContactVerdictModel:
        return cls(
            channel=verdict.channel,
            purpose=verdict.purpose,
            allowed=verdict.allowed,
            rule=verdict.rule,
            reason=verdict.reason,
            consent_event_id=verdict.consent_event_id,
            ai_disclosure=verdict.ai_disclosure,
            recording_consent=verdict.recording_consent,
        )


class ContactPermissionsResponse(BaseModel):
    verdicts: list[ContactVerdictModel]


class OutboundSettingModel(BaseModel):
    unasked_outbound: bool
    confirmed_by: UUID | None
    confirmed_by_email: str
    confirmed_at: datetime | None
    wording_version: str
    """The version of the wording that was confirmed."""
    updated_at: datetime | None
    current_wording: str
    """What an administrator confirms to switch it on."""
    current_wording_version: str

    @classmethod
    def of(cls, setting: OutboundSetting) -> OutboundSettingModel:
        return cls(
            unasked_outbound=setting.unasked_outbound,
            confirmed_by=setting.confirmed_by,
            confirmed_by_email=setting.confirmed_by_email,
            confirmed_at=setting.confirmed_at,
            wording_version=setting.wording_version,
            updated_at=setting.updated_at,
            current_wording=OUTBOUND_WORDING,
            current_wording_version=OUTBOUND_WORDING_VERSION,
        )


class OutboundSettingBody(BaseModel):
    unasked_outbound: bool
    legal_review_confirmed: bool = False
    """The administrator confirms the organization's own legal review is done."""
    wording_version: str = Field(default="", max_length=40)
    """The version of the wording the administrator read and confirmed."""


@router.get("/outbound-setting", **SEE)
async def get_outbound_setting(client: Client) -> OutboundSettingModel:
    """Whether outbound contact to people who did not ask is on, and who confirmed the
    organization's own legal review, when."""
    return OutboundSettingModel.of(await _consent(client).outbound(client.tenant_id))


@router.put("/outbound-setting", **CHANGE_OUTBOUND)
async def save_outbound_setting(body: OutboundSettingBody, client: Client) -> OutboundSettingModel:
    """Switch outbound contact to people who did not ask on (confirming the organization's
    own legal review of the wording's version) or off. Written to the audit log."""
    setting = await _consent(client).switch_outbound(
        client.tenant_id,
        on=body.unasked_outbound,
        confirmed=body.legal_review_confirmed,
        wording_version=body.wording_version,
        by=client.user_id,
        email=client.email,
    )
    return OutboundSettingModel.of(setting)


@router.get("/{contact_id}/consent-events", **SEE)
async def list_consent_events(contact_id: UUID, client: Client) -> ConsentEventsResponse:
    """The contact's consent history, newest first."""
    events = await _consent(client).events(client.tenant_id, contact_id)
    return ConsentEventsResponse(events=[ConsentEventModel.of(event) for event in events])


@router.post("/{contact_id}/consent-events", **CHANGE)
async def record_consent_event(
    contact_id: UUID, body: ConsentEventBody, client: Client
) -> ConsentEventModel:
    """Record that the person agreed to, or withdrew from, contact on a channel for a
    purpose, with where it came from, the wording and the evidence."""
    event = await _consent(client).record(
        client.tenant_id,
        contact_id,
        NewConsent(
            channel=body.channel,
            purpose=body.purpose,
            action=body.action,
            source=body.source,
            given_at=body.given_at,
            wording_text=body.wording_text,
            wording_version=body.wording_version,
            evidence_document_id=body.evidence_document_id,
            evidence_recording_ref=body.evidence_recording_ref,
            organization=body.organization,
            address=body.address,
            ai_disclosure=body.ai_disclosure,
            recording_consent=body.recording_consent,
            note=body.note,
        ),
        by=client.user_id,
    )
    return ConsentEventModel.of(event)


@router.post("/{contact_id}/consent-events/{event_id}/revoke", **CHANGE)
async def revoke_consent_event(
    contact_id: UUID, event_id: UUID, body: RevokeBody, client: Client
) -> ConsentEventModel:
    """Withdraw one consent. It stays in the history, with when and how."""
    event = await _consent(client).revoke(
        client.tenant_id, contact_id, event_id, how=body.how, by=client.user_id
    )
    return ConsentEventModel.of(event)


@router.get("/{contact_id}/contact-permission", **SEE)
async def contact_permission(
    contact_id: UUID,
    client: Client,
    channel: Annotated[str | None, Query(max_length=10)] = None,
    purpose: Annotated[str | None, Query(max_length=30)] = None,
) -> ContactPermissionsResponse:
    """May we contact this person on each channel for each purpose, and why. With a
    channel and a purpose, only that answer."""
    service = _consent(client)
    if channel is not None and purpose is not None:
        verdicts = [await service.may_contact(client.tenant_id, contact_id, channel, purpose)]
    else:
        verdicts = await service.permissions(client.tenant_id, contact_id)
    return ContactPermissionsResponse(verdicts=[ContactVerdictModel.of(one) for one in verdicts])
