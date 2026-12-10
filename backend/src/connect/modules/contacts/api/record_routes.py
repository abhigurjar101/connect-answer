"""The record around a contact over HTTP: recent contacts, the picker's autocomplete, the
quick add with a first order, settings and branch access, header alerts, the allergy and
disease lists, the history of changes, the channels a message may use, the equipment on
file and the printed face sheet.

Included before the contacts router, so its single-word paths (`/recent`, `/settings`)
are not read as a contact's id. Looking needs `contacts.see`; changing `contacts.change`;
the allergy and disease lists the patient profile's permissions; settings and branch access
`contacts.settings.change`. A quick add with an order also needs `orders.change`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from connect.modules.contacts.api.dependencies import ContactsClient, get_contacts
from connect.modules.contacts.api.permissions import (
    CHANGE,
    CHANGE_PROFILE,
    CHANGE_SETTINGS,
    SEE,
    SEE_PROFILE,
    SEE_SETTINGS,
)
from connect.modules.contacts.api.routes import ContactListResponse, ContactModel, NewContactBody
from connect.modules.contacts.application.record_ports import FirstOrder, FirstOrderLine
from connect.modules.contacts.domain.record import (
    ALERT_LABEL,
    CHANNEL_LABEL,
    ChangeEntry,
    ClinicalEntry,
    ContactAlert,
    ContactSettings,
    EquipmentLine,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import CONTACTS_PATIENT_PROFILE_SEE, ORDERS_CHANGE

router = APIRouter(prefix="/tenants/{tenant_id}/contacts", tags=["contacts"])

Client = Annotated[ContactsClient, Depends(get_contacts)]


async def _medical(client: ContactsClient) -> bool:
    return await client.may(CONTACTS_PATIENT_PROFILE_SEE)


# ---- recent, autocomplete and quick add --------------------------------------------------


@router.get("/recent", **SEE)
async def list_recent_contacts(client: Client) -> ContactListResponse:
    """The contacts the signed-in person opened last, newest first (at most 20)."""
    people = await client.record.recent(client.tenant_id, client.user_id)
    return ContactListResponse(contacts=[ContactModel.of(p) for p in people], total=len(people))


@router.post("/{contact_id}/opened", **SEE)
async def contact_opened(contact_id: UUID, client: Client) -> None:
    """The signed-in person opened the contact: it goes to the top of their recent ones."""
    await client.record.opened(client.tenant_id, client.user_id, contact_id)


class ContactsPickModel(BaseModel):
    id: UUID
    label: str
    """"Last, First (01/02/1950)" with the id's first part."""
    dob: str
    active: bool


class ContactsAutocompleteResponse(BaseModel):
    contacts: list[ContactsPickModel]


@router.get("/autocomplete", **SEE)
async def autocomplete_contacts(
    client: Client, q: Annotated[str, Query(max_length=100)] = ""
) -> ContactsAutocompleteResponse:
    """Up to 10 contacts for a picker: whole first or last names with a birth date, a
    phone's 10 digits, or a contact's id. Only branches the person may see."""
    people = await client.record.autocomplete(client.tenant_id, client.user_id, q)
    picks: list[ContactsPickModel] = []
    for person in people:
        name = ", ".join(p for p in (person.last_name, person.first_name) if p)
        born = ""
        if person.dob:
            year, month, day = person.dob.split("-")
            born = f" ({month}/{day}/{year})"
        picks.append(
            ContactsPickModel(
                id=person.id,
                label=f"{name}{born} · {str(person.id)[:8]}",
                dob=person.dob,
                active=person.active,
            )
        )
    return ContactsAutocompleteResponse(contacts=picks)


class ContactsFirstOrderLine(BaseModel):
    code: str = Field(max_length=20)
    quantity: int = Field(default=1, ge=1, le=999)


class ContactsFirstOrderBody(BaseModel):
    order_type: str = Field(default="", max_length=20)
    branch_id: UUID | None = None
    needed_date: str = Field(default="", max_length=10)
    lines: list[ContactsFirstOrderLine] = Field(default_factory=list, max_length=20)


class ContactsQuickAddBody(BaseModel):
    contact: NewContactBody
    order: ContactsFirstOrderBody | None = None
    """The patient's first order, made with them in the same transaction."""


class ContactsQuickAddResponse(BaseModel):
    contact: ContactModel | None
    duplicates: list[ContactModel]
    order_id: UUID | None = None
    order_number: str = ""


@router.post("/quick-add", **CHANGE)
async def quick_add_contact(body: ContactsQuickAddBody, client: Client) -> ContactsQuickAddResponse:
    """Add a patient, and their first order when one is given, in one step. When the
    patient may be someone on file nothing is added and the matches come back; send again
    with `allow_duplicate`."""
    order = None
    if body.order is not None:
        if not await client.may(ORDERS_CHANGE):
            raise PermissionDeniedError("your permissions in this organization do not allow this")
        order = FirstOrder(
            order_type=body.order.order_type,
            branch_id=body.order.branch_id,
            needed_date=body.order.needed_date,
            lines=tuple(FirstOrderLine(line.code, line.quantity) for line in body.order.lines),
        )
    done = await client.record.quick_add(
        client.tenant_id,
        client.user_id,
        body.contact.person(client.tenant_id),
        allow_duplicate=body.contact.allow_duplicate,
        order=order,
    )
    added = done.added
    return ContactsQuickAddResponse(
        contact=ContactModel.of(added.contact) if added.contact else None,
        duplicates=[ContactModel.of(p) for p in added.duplicates],
        order_id=done.order.id if done.order else None,
        order_number=done.order.number if done.order else "",
    )


# ---- settings and branch access ----------------------------------------------------------


class ContactsSettingsModel(BaseModel):
    birthday_greetings: bool
    birthday_channel: Literal["text", "email", "text_then_email"]
    lock_identity: bool
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, saved: ContactSettings) -> ContactsSettingsModel:
        return cls(
            birthday_greetings=saved.birthday_greetings,
            birthday_channel=saved.birthday_channel,
            lock_identity=saved.lock_identity,
            updated_at=saved.updated_at,
            updated_by=saved.updated_by,
        )


class ContactsSettingsBody(BaseModel):
    birthday_greetings: bool = False
    """Send a birthday greeting each day to the people whose birthday it is, only with
    their consent. Off by default."""
    birthday_channel: Literal["text", "email", "text_then_email"] = "text_then_email"
    lock_identity: bool = True
    """Lock a person's names and birth date once a device is registered to them."""


@router.get("/settings", **SEE)
async def get_contacts_settings(client: Client) -> ContactsSettingsModel:
    return ContactsSettingsModel.of(await client.record.settings(client.tenant_id))


@router.put("/settings", **CHANGE_SETTINGS)
async def save_contacts_settings(
    body: ContactsSettingsBody, client: Client
) -> ContactsSettingsModel:
    saved = await client.record.save_settings(
        client.tenant_id,
        client.user_id,
        birthday_greetings=body.birthday_greetings,
        channel=body.birthday_channel,
        lock_identity=body.lock_identity,
    )
    return ContactsSettingsModel.of(saved)


class ContactsBranchModel(BaseModel):
    id: UUID
    name: str


class ContactsBranchesResponse(BaseModel):
    branches: list[ContactsBranchModel]


@router.get("/branches", **SEE)
async def list_contacts_branches(client: Client) -> ContactsBranchesResponse:
    """The organization's branches, to choose a contact's branch."""
    names = await client.record.branch_names(client.tenant_id)
    return ContactsBranchesResponse(
        branches=[
            ContactsBranchModel(id=key, name=name)
            for key, name in sorted(names.items(), key=lambda item: item[1].lower())
        ]
    )


class ContactsBranchAccessModel(BaseModel):
    user_id: UUID
    branch_ids: list[UUID]


class ContactsBranchAccessResponse(BaseModel):
    people: list[ContactsBranchAccessModel]
    """Only the people limited to some branches; everyone else sees every branch."""


class ContactsBranchAccessBody(BaseModel):
    branch_ids: list[UUID] = Field(default_factory=list, max_length=200)
    """Empty: the person sees every branch."""


@router.get("/branch-access", **SEE_SETTINGS)
async def list_contacts_branch_access(client: Client) -> ContactsBranchAccessResponse:
    found = await client.record.all_branch_access(client.tenant_id)
    return ContactsBranchAccessResponse(
        people=[
            ContactsBranchAccessModel(user_id=user, branch_ids=sorted(branches))
            for user, branches in found.items()
        ]
    )


@router.put("/branch-access/{user_id}", **CHANGE_SETTINGS)
async def set_contacts_branch_access(
    user_id: UUID, body: ContactsBranchAccessBody, client: Client
) -> ContactsBranchAccessModel:
    """Which branches' contacts the person sees in searches, the picker and their recent
    contacts. None chosen: every branch."""
    saved = await client.record.set_branch_access(
        client.tenant_id, client.user_id, user_id, frozenset(body.branch_ids)
    )
    return ContactsBranchAccessModel(user_id=user_id, branch_ids=sorted(saved))


# ---- header alerts -----------------------------------------------------------------------


class ContactsHeaderAlertModel(BaseModel):
    kind: str
    label: str
    text: str
    alert_id: UUID | None
    clinical_id: UUID | None


class ContactsHeaderAlertsResponse(BaseModel):
    alerts: list[ContactsHeaderAlertModel]
    medical_hidden: bool
    """Allergies and conditions are not shown: the person may not see the medical part."""


@router.get("/{contact_id}/header-alerts", **SEE)
async def list_contact_header_alerts(
    contact_id: UUID, client: Client
) -> ContactsHeaderAlertsResponse:
    """What shows at the top of the record: VIP, insurance and other notes, and allergies
    and conditions marked to show, for a person allowed to see them."""
    medical = await _medical(client)
    found = await client.record.header_alerts(client.tenant_id, contact_id, medical=medical)
    return ContactsHeaderAlertsResponse(
        alerts=[
            ContactsHeaderAlertModel(
                kind=a.kind,
                label=a.label,
                text=a.text,
                alert_id=a.alert_id,
                clinical_id=a.clinical_id,
            )
            for a in found
        ],
        medical_hidden=not medical,
    )


class ContactsAlertModel(BaseModel):
    id: UUID
    kind: str
    label: str
    text: str
    active: bool
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime

    @classmethod
    def of(cls, alert: ContactAlert) -> ContactsAlertModel:
        return cls(
            id=alert.id,
            kind=alert.kind,
            label=ALERT_LABEL[alert.kind],
            text=alert.text,
            active=alert.active,
            created_at=alert.created_at,
            created_by=alert.created_by,
            updated_at=alert.updated_at,
        )


class ContactsAlertsResponse(BaseModel):
    alerts: list[ContactsAlertModel]


class ContactsAlertBody(BaseModel):
    kind: Literal["vip", "insurance", "other"]
    text: str = Field(default="", max_length=300)
    active: bool = True


@router.get("/{contact_id}/alerts", **SEE)
async def list_contact_alerts(contact_id: UUID, client: Client) -> ContactsAlertsResponse:
    """Every alert of the contact, ended ones too."""
    found = await client.record.alerts(client.tenant_id, contact_id)
    return ContactsAlertsResponse(alerts=[ContactsAlertModel.of(a) for a in found])


@router.post("/{contact_id}/alerts", **CHANGE)
async def add_contact_alert(
    contact_id: UUID, body: ContactsAlertBody, client: Client
) -> ContactsAlertModel:
    alert = await client.record.add_alert(
        client.tenant_id, client.user_id, contact_id, body.kind, body.text
    )
    return ContactsAlertModel.of(alert)


@router.put("/{contact_id}/alerts/{alert_id}", **CHANGE)
async def change_contact_alert(
    contact_id: UUID, alert_id: UUID, body: ContactsAlertBody, client: Client
) -> ContactsAlertModel:
    """Change the alert, or end it with `active` false. An alert is never deleted."""
    alert = await client.record.change_alert(
        client.tenant_id,
        client.user_id,
        contact_id,
        alert_id,
        kind=body.kind,
        text=body.text,
        active=body.active,
    )
    return ContactsAlertModel.of(alert)


# ---- allergies and diseases --------------------------------------------------------------


class ContactsClinicalBody(BaseModel):
    kind: Literal["allergy", "disease"] = "allergy"
    """Not changed once made."""
    name: str = Field(max_length=120)
    code: str = Field(default="", max_length=10)
    reaction: str = Field(default="", max_length=200)
    severity: Literal["", "mild", "moderate", "severe"] = ""
    onset: str = Field(default="", max_length=10)
    note: str = Field(default="", max_length=500)
    alert: bool = False
    """Show it at the top of the record."""
    active: bool = True

    def entry(self, tenant_id: UUID, contact_id: UUID) -> ClinicalEntry:
        now = utcnow()
        return ClinicalEntry(
            id=UUID(int=0),
            tenant_id=tenant_id,
            contact_id=contact_id,
            created_at=now,
            updated_at=now,
            **self.model_dump(),
        )


class ContactsClinicalModel(BaseModel):
    id: UUID
    kind: str
    name: str
    code: str
    reaction: str
    severity: str
    onset: str
    note: str
    alert: bool
    active: bool
    created_at: datetime
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, entry: ClinicalEntry) -> ContactsClinicalModel:
        return cls(
            id=entry.id,
            kind=entry.kind,
            name=entry.name,
            code=entry.code,
            reaction=entry.reaction,
            severity=entry.severity,
            onset=entry.onset,
            note=entry.note,
            alert=entry.alert,
            active=entry.active,
            created_at=entry.created_at,
            updated_at=entry.updated_at,
            updated_by=entry.updated_by,
        )


class ContactsClinicalResponse(BaseModel):
    entries: list[ContactsClinicalModel]


@router.get("/{contact_id}/clinical", **SEE_PROFILE)
async def list_contact_clinical(contact_id: UUID, client: Client) -> ContactsClinicalResponse:
    """The patient's allergies and diseases, ended ones too."""
    found = await client.record.clinical(client.tenant_id, contact_id)
    return ContactsClinicalResponse(entries=[ContactsClinicalModel.of(e) for e in found])


@router.post("/{contact_id}/clinical", **CHANGE_PROFILE)
async def add_contact_clinical(
    contact_id: UUID, body: ContactsClinicalBody, client: Client
) -> ContactsClinicalModel:
    entry = await client.record.add_clinical(
        client.tenant_id, client.user_id, contact_id, body.entry(client.tenant_id, contact_id)
    )
    return ContactsClinicalModel.of(entry)


@router.put("/{contact_id}/clinical/{entry_id}", **CHANGE_PROFILE)
async def change_contact_clinical(
    contact_id: UUID, entry_id: UUID, body: ContactsClinicalBody, client: Client
) -> ContactsClinicalModel:
    """Change it, or end it with `active` false. Never deleted."""
    entry = await client.record.change_clinical(
        client.tenant_id,
        client.user_id,
        contact_id,
        entry_id,
        body.entry(client.tenant_id, contact_id),
    )
    return ContactsClinicalModel.of(entry)


# ---- history -----------------------------------------------------------------------------


class ContactsFieldChangeModel(BaseModel):
    name: str
    label: str
    before: str
    after: str


class ContactsChangeModel(BaseModel):
    id: UUID
    part: str
    what: str
    at: datetime
    by: UUID | None
    changes: list[ContactsFieldChangeModel]

    @classmethod
    def of(cls, entry: ChangeEntry) -> ContactsChangeModel:
        return cls(
            id=entry.id,
            part=entry.part,
            what=entry.what,
            at=entry.at,
            by=entry.by,
            changes=[
                ContactsFieldChangeModel(name=c.name, label=c.label, before=c.before, after=c.after)
                for c in entry.changes
            ],
        )


class ContactsHistoryResponse(BaseModel):
    changes: list[ContactsChangeModel]
    medical_hidden: bool


@router.get("/{contact_id}/history", **SEE)
async def list_contact_history(contact_id: UUID, client: Client) -> ContactsHistoryResponse:
    """Who changed which field and when, newest first, with the records merged into this
    one. Values of the medical part show as "Hidden" to a person not allowed to see it."""
    medical = await _medical(client)
    found = await client.record.history(client.tenant_id, contact_id, medical=medical)
    return ContactsHistoryResponse(
        changes=[ContactsChangeModel.of(e) for e in found], medical_hidden=not medical
    )


# ---- channels, equipment and the face sheet ----------------------------------------------


class ContactsChannelModel(BaseModel):
    channel: str
    label: str
    allowed: bool
    reason: str
    address: str


class ContactsChannelsResponse(BaseModel):
    channels: list[ContactsChannelModel]


@router.get("/{contact_id}/allowed-channels", **SEE)
async def list_contact_allowed_channels(
    contact_id: UUID,
    client: Client,
    purpose: Literal["transactional", "care", "marketing"] = "care",
) -> ContactsChannelsResponse:
    """The shared "allowed channels" rule every sender asks: for each channel, whether a
    message of this purpose may go, why not, and where it would go."""
    found = await client.record.allowed_channels(client.tenant_id, contact_id, purpose)
    return ContactsChannelsResponse(
        channels=[
            ContactsChannelModel(
                channel=a.channel,
                label=CHANNEL_LABEL[a.channel],
                allowed=a.allowed,
                reason=a.reason,
                address=a.address,
            )
            for a in found
        ]
    )


class ContactsEquipmentModel(BaseModel):
    order_id: UUID
    order_number: str
    code: str
    item_name: str
    quantity: int
    serial: str
    serial_status: str
    delivered_on: str
    purpose: str
    with_person: bool

    @classmethod
    def of(cls, line: EquipmentLine) -> ContactsEquipmentModel:
        return cls(
            order_id=line.order_id,
            order_number=line.order_number,
            code=line.code,
            item_name=line.item_name,
            quantity=line.quantity,
            serial=line.serial,
            serial_status=line.serial_status,
            delivered_on=line.delivered_on,
            purpose=line.purpose,
            with_person=line.with_person,
        )


class ContactsEquipmentResponse(BaseModel):
    equipment: list[ContactsEquipmentModel]


@router.get("/{contact_id}/equipment", **SEE)
async def list_contact_equipment(contact_id: UUID, client: Client) -> ContactsEquipmentResponse:
    """What the person has from completed orders, with serial numbers, newest first."""
    found = await client.record.equipment(client.tenant_id, contact_id)
    return ContactsEquipmentResponse(equipment=[ContactsEquipmentModel.of(e) for e in found])


@router.get(
    "/{contact_id}/face-sheet",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    **SEE,
)
async def get_contact_face_sheet(contact_id: UUID, client: Client) -> Response:
    """The printable patient summary as a PDF. Allergies and conditions are on it only for
    a person allowed to see the medical part."""
    pdf = await client.record.face_sheet(
        client.tenant_id, contact_id, medical=await _medical(client)
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="face-sheet.pdf"',
            "Cache-Control": "no-store",
        },
    )


class ContactsFiledModel(BaseModel):
    document_id: UUID


@router.post("/{contact_id}/face-sheet/file", **CHANGE)
async def file_contact_face_sheet(contact_id: UUID, client: Client) -> ContactsFiledModel:
    """Print the face sheet and keep it among the contact's documents (Patient Face
    Sheet)."""
    document_id = await client.record.file_face_sheet(
        client.tenant_id, client.user_id, contact_id, medical=await _medical(client)
    )
    return ContactsFiledModel(document_id=document_id)
