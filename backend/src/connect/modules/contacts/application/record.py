"""The record around a contact: header alerts, the allergy and disease lists, recent
contacts, branch access, the contact settings, the history of changes, the channels a
message may use, the equipment on file, the printed face sheet, the quick add with a first
order, and the daily birthday greetings.

Who may do it is decided before the call by the route's permission; whether the person may
see the medical part (`medical`) is decided by the route too. Every call names the tenant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from uuid import UUID

from connect.modules.contacts.application.contacts import Added, ContactService
from connect.modules.contacts.application.ports import ContactStore, ProfileStore
from connect.modules.contacts.application.record_ports import (
    FirstOrder,
    MadeOrder,
    RecordPorts,
    RecordStore,
)
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.domain.record import (
    ALERT_LABEL,
    MEDICAL_PARTS,
    ChangeEntry,
    ChannelAnswer,
    ClinicalEntry,
    ContactAlert,
    ContactSettings,
    EquipmentLine,
    FaceSheet,
    FieldChange,
    alert_kind,
    allowed_channels,
    birthday_channel,
    birthday_dates,
    channel_address,
    clean_alert,
    clean_clinical,
    greeting_channel,
)
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

RECENT = 20
HISTORY = 500
_CLINICAL_FIELDS = ("name", "code", "reaction", "severity", "onset", "note", "alert", "active")
_ALERT_FIELDS = ("kind", "text", "active")
HIDDEN = "Hidden"
"""What a medical value shows as to a person not allowed to see the medical part."""


@dataclass(frozen=True, slots=True)
class HeaderAlert:
    kind: str
    label: str
    text: str
    alert_id: UUID | None = None
    """The alert to change; None for one shown from the allergy and disease lists."""
    clinical_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class QuickAdded:
    added: Added
    order: MadeOrder | None = None


class ContactRecordService:
    def __init__(
        self,
        contacts: ContactService,
        people: ContactStore,
        ports: RecordPorts,
        *,
        profiles: ProfileStore | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._contacts = contacts
        self._people = people
        self._ports = ports
        self._profiles = profiles
        self._now = now

    @property
    def _store(self) -> RecordStore:
        if self._ports.store is None:
            raise ServiceUnavailableError("the contact record is not set up here")
        return self._ports.store

    # ---- alerts -------------------------------------------------------------------------

    async def header_alerts(
        self, tenant_id: UUID, contact_id: UUID, *, medical: bool
    ) -> list[HeaderAlert]:
        """The active alerts at the top of the record: VIP first, then the insurance and
        other notes, then (for a person allowed to see them) allergies and conditions
        marked to show."""
        person = await self._contacts.existing(tenant_id, contact_id)
        order = {"vip": 0, "insurance": 1, "other": 2}
        found = [
            HeaderAlert(a.kind, ALERT_LABEL[a.kind], a.text, alert_id=a.id)
            for a in sorted(
                await self._store.alerts(tenant_id, person.id),
                key=lambda a: (order.get(a.kind, 9), a.created_at),
            )
            if a.active
        ]
        if medical:
            for entry in await self._store.clinical(tenant_id, person.id):
                if entry.active and entry.alert:
                    text = entry.name + (f" ({entry.reaction})" if entry.reaction else "")
                    found.append(
                        HeaderAlert(entry.kind, ALERT_LABEL[entry.kind], text, clinical_id=entry.id)
                    )
        return found

    async def alerts(self, tenant_id: UUID, contact_id: UUID) -> list[ContactAlert]:
        person = await self._contacts.existing(tenant_id, contact_id)
        return await self._store.alerts(tenant_id, person.id)

    async def add_alert(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, kind: str, text: str
    ) -> ContactAlert:
        person = await self._contacts.existing(tenant_id, contact_id)
        now = self._now()
        alert = clean_alert(
            ContactAlert(
                id=new_id(),
                tenant_id=tenant_id,
                contact_id=person.id,
                kind=alert_kind(kind),
                text=text,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        )
        await self._store.save_alert(alert)
        await self._contacts.journal(
            tenant_id, person.id, "alert", {}, _alert_values(alert), _ALERT_FIELDS, by=by
        )
        return alert

    async def change_alert(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        alert_id: UUID,
        *,
        kind: str,
        text: str,
        active: bool,
    ) -> ContactAlert:
        person = await self._contacts.existing(tenant_id, contact_id)
        before = await self._store.get_alert(tenant_id, alert_id)
        if before is None or before.contact_id != person.id:
            raise NotFoundError("that alert is not on this contact")
        after = clean_alert(
            replace(
                before,
                kind=alert_kind(kind),
                text=text,
                active=active,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_alert(after)
        await self._contacts.journal(
            tenant_id,
            person.id,
            "alert",
            _alert_values(before),
            _alert_values(after),
            _ALERT_FIELDS,
            by=by,
        )
        return after

    # ---- allergies and diseases ---------------------------------------------------------

    async def clinical(self, tenant_id: UUID, contact_id: UUID) -> list[ClinicalEntry]:
        person = await self._contacts.existing(tenant_id, contact_id)
        return sorted(
            await self._store.clinical(tenant_id, person.id),
            key=lambda e: (e.kind, not e.active, e.name.lower()),
        )

    async def add_clinical(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, entry: ClinicalEntry
    ) -> ClinicalEntry:
        person = await self._contacts.existing(tenant_id, contact_id)
        now = self._now()
        cleaned = clean_clinical(
            replace(
                entry,
                id=new_id(),
                tenant_id=tenant_id,
                contact_id=person.id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                active=True,
            ),
            now.date(),
        )
        await self._store.save_clinical(cleaned)
        await self._contacts.journal(
            tenant_id,
            person.id,
            "clinical",
            {},
            asdict(cleaned),
            _CLINICAL_FIELDS,
            by=by,
            what=cleaned.kind,
        )
        return cleaned

    async def change_clinical(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, entry_id: UUID, entry: ClinicalEntry
    ) -> ClinicalEntry:
        person = await self._contacts.existing(tenant_id, contact_id)
        before = await self._store.get_clinical(tenant_id, entry_id)
        if before is None or before.contact_id != person.id:
            raise NotFoundError("that entry is not on this patient")
        now = self._now()
        after = clean_clinical(
            replace(
                entry,
                id=before.id,
                tenant_id=tenant_id,
                contact_id=person.id,
                kind=before.kind,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=now,
                updated_by=by,
            ),
            now.date(),
        )
        await self._store.save_clinical(after)
        await self._contacts.journal(
            tenant_id,
            person.id,
            "clinical",
            asdict(before),
            asdict(after),
            _CLINICAL_FIELDS,
            by=by,
            what=after.kind,
        )
        return after

    # ---- recent contacts and branch access ----------------------------------------------

    async def opened(self, tenant_id: UUID, user_id: UUID, contact_id: UUID) -> None:
        person = await self._contacts.existing(tenant_id, contact_id)
        await self._store.opened(tenant_id, user_id, person.id, self._now())

    async def _visible(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID] | None:
        allowed = await self._store.branch_access(tenant_id, user_id)
        return allowed or None

    async def recent(self, tenant_id: UUID, user_id: UUID) -> list[Person]:
        """The contacts the person opened last, each once, merged ones given as the one
        kept, only those of branches they may see."""
        visible = await self._visible(tenant_id, user_id)
        found: dict[UUID, Person] = {}
        for contact_id in await self._store.recent(tenant_id, user_id, RECENT * 2):
            person = await self._contacts.get(tenant_id, contact_id)
            if person is None or person.id in found:
                continue
            if visible is not None and person.branch_id and person.branch_id not in visible:
                continue
            found[person.id] = person
        return list(found.values())[:RECENT]

    async def autocomplete(self, tenant_id: UUID, user_id: UUID, query: str) -> list[Person]:
        """Up to 10 contacts for a picker: by whole first or last names and a birth date
        ("smith 01/02/1950"), by a phone, or by a contact's id."""
        text = query.strip()
        if not text:
            return []
        try:
            wanted = UUID(text)
        except ValueError:
            wanted = None
        if wanted is not None:
            person = await self._contacts.get(tenant_id, wanted)
            return [person] if person is not None else []
        digits = "".join(c for c in text if c.isdigit())
        if len(digits) >= 10 and len(digits) == len(text.replace("-", "").replace(" ", "")):
            people, _total = await self._contacts.search(
                tenant_id, phone=digits, limit=10, user_id=user_id
            )
            return people
        people, _total = await self._contacts.search(
            tenant_id, query=text, limit=10, user_id=user_id
        )
        return people

    async def all_branch_access(self, tenant_id: UUID) -> dict[UUID, frozenset[UUID]]:
        return await self._store.all_branch_access(tenant_id)

    async def set_branch_access(
        self, tenant_id: UUID, by: UUID, user_id: UUID, branches: frozenset[UUID]
    ) -> frozenset[UUID]:
        """The branches whose contacts the person sees in searches; none is every branch."""
        if self._ports.branches is not None and branches:
            known = await self._ports.branches.names(tenant_id)
            if not branches <= set(known):
                raise ValidationError("choose branches of your organization")
        await self._store.set_branch_access(tenant_id, user_id, branches, by, self._now())
        return branches

    async def branch_names(self, tenant_id: UUID) -> dict[UUID, str]:
        if self._ports.branches is None:
            return {}
        return dict(await self._ports.branches.names(tenant_id))

    # ---- settings -----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> ContactSettings:
        return await self._store.settings(tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        birthday_greetings: bool,
        channel: str,
        lock_identity: bool,
    ) -> ContactSettings:
        saved = ContactSettings(
            tenant_id=tenant_id,
            birthday_greetings=birthday_greetings,
            birthday_channel=birthday_channel(channel),
            lock_identity=lock_identity,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(saved)
        return saved

    # ---- the history of changes ---------------------------------------------------------

    async def history(
        self, tenant_id: UUID, contact_id: UUID, *, medical: bool
    ) -> list[ChangeEntry]:
        """Who changed which fields and when, newest first, with the records merged into
        this one. A medical change shows its values only to a person allowed to see them."""
        person = await self._contacts.existing(tenant_id, contact_id)
        ids = [person.id]
        for merge in await self._contacts.merges(tenant_id, person.id):
            if merge.kept_id == person.id:
                ids.append(merge.merged_id)
        found = await self._store.changes(tenant_id, ids, HISTORY)
        if medical:
            return found
        return [
            replace(
                entry,
                changes=tuple(FieldChange(c.name, HIDDEN, HIDDEN) for c in entry.changes),
                what="",
            )
            if entry.part in MEDICAL_PARTS
            else entry
            for entry in found
        ]

    # ---- channels, equipment and the face sheet -----------------------------------------

    async def allowed_channels(
        self, tenant_id: UUID, contact_id: UUID, purpose: str
    ) -> tuple[ChannelAnswer, ...]:
        if purpose not in ("transactional", "care", "marketing"):
            raise ValidationError("say why the message is sent")
        person = await self._contacts.existing(tenant_id, contact_id)
        consent = await self._contacts.consent(tenant_id, person.id)
        return allowed_channels(person, consent, purpose)

    async def equipment(self, tenant_id: UUID, contact_id: UUID) -> list[EquipmentLine]:
        person = await self._contacts.existing(tenant_id, contact_id)
        if self._ports.equipment is None:
            return []
        return await self._ports.equipment.on_file(tenant_id, person.id)

    async def face_sheet(self, tenant_id: UUID, contact_id: UUID, *, medical: bool) -> bytes:
        """The printed patient summary as a PDF. The allergy and disease lists are on it
        only for a person allowed to see them."""
        if self._ports.printer is None:
            raise ServiceUnavailableError("printing is not set up here")
        person = await self._contacts.existing(tenant_id, contact_id)
        branches = await self.branch_names(tenant_id)
        organization = (
            await self._ports.branches.organization(tenant_id, person.branch_id)
            if self._ports.branches is not None
            else ""
        )
        links: list[tuple[str, str, str]] = []
        for link in await self._contacts.links(tenant_id, person.id):
            if link.contact_id != person.id:
                continue
            other = await self._contacts.get(tenant_id, link.linked_contact_id)
            if other is not None:
                links.append((link.kind, other.label, other.mobile or other.phone))
        policies = (
            await self._ports.policies.of_contact(tenant_id, person.id)
            if self._ports.policies is not None
            else []
        )
        clinical = await self._store.clinical(tenant_id, person.id) if medical else []
        header = await self.header_alerts(tenant_id, person.id, medical=False)
        sheet = FaceSheet(
            organization=organization,
            printed_at=self._now(),
            person=person,
            branch=branches.get(person.branch_id, "") if person.branch_id else "",
            links=tuple(links),
            policies=tuple(policies),
            alerts=tuple((alert.label, alert.text) for alert in header),
            allergies=tuple(e for e in clinical if e.kind == "allergy" and e.active),
            diseases=tuple(e for e in clinical if e.kind == "disease" and e.active),
            equipment=tuple(
                line for line in await self.equipment(tenant_id, person.id) if line.with_person
            ),
            medical_shown=medical,
        )
        return self._ports.printer.face_sheet(sheet)

    async def file_face_sheet(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, *, medical: bool
    ) -> UUID:
        """Print the face sheet and keep it as a document of the contact."""
        if self._ports.filer is None:
            raise ServiceUnavailableError("filing documents is not set up here")
        person = await self._contacts.existing(tenant_id, contact_id)
        pdf = await self.face_sheet(tenant_id, person.id, medical=medical)
        title = f"Face sheet {self._now():%Y-%m-%d}"
        return await self._ports.filer.file(tenant_id, by, person.id, title, pdf)

    # ---- quick add ----------------------------------------------------------------------

    async def quick_add(
        self,
        tenant_id: UUID,
        by: UUID,
        person: Person,
        *,
        allow_duplicate: bool = False,
        order: FirstOrder | None = None,
    ) -> QuickAdded:
        """Add a patient and, when asked, their first order, in one transaction. When the
        patient may be someone on file, nothing is added and the matches come back."""
        if order is not None and self._ports.first_orders is None:
            raise ServiceUnavailableError("adding an order here is not set up")
        added = await self._contacts.add(tenant_id, by, person, allow_duplicate=allow_duplicate)
        if added.contact is None or order is None or self._ports.first_orders is None:
            return QuickAdded(added)
        made = await self._ports.first_orders.add(tenant_id, by, added.contact.id, order)
        return QuickAdded(added, made)

    # ---- birthdays ----------------------------------------------------------------------

    async def send_birthdays(self, tenant_id: UUID, today: date | None = None) -> int:
        """Greet each person whose birthday is today, once a year, when the client turned
        greetings on, by the channel the settings choose and only with the person's consent
        to it. Counts the greetings that went to messaging."""
        settings = await self._store.settings(tenant_id)
        greeter = self._ports.greeter
        if not settings.birthday_greetings or greeter is None:
            return 0
        day = today or self._now().date()
        sent = 0
        for person in await self._people.born_on(tenant_id, birthday_dates(day)):
            consent = await self._people.consent(tenant_id, person.id)
            channel = greeting_channel(person, consent, settings.birthday_channel)
            if channel is None:
                continue
            if not await self._store.greeted(tenant_id, person.id, day.year, channel, self._now()):
                continue
            message_id = await greeter.greet(
                tenant_id,
                person,
                channel,
                channel_address(person, consent, channel),
                f"contacts:birthday:{person.id}:{day.year}",
            )
            await self._store.greeting_sent(tenant_id, person.id, day.year, message_id)
            sent += 1
        return sent


def _alert_values(alert: ContactAlert) -> dict[str, object]:
    return {"kind": ALERT_LABEL[alert.kind], "text": alert.text, "active": alert.active}
