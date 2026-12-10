"""The recipient check before patient data leaves (audit row C0249), on every channel.

One gate (`messaging/application/recipients.py`) answers for email (a message or a
document), fax (Intake's doctor request), text and a portal share. Off for every
organization: each channel works exactly as before. On: a send carrying patient data to a
recipient not in the directory, not on file and not confirmed by a person waits for a person
("Needs you" item) and does not go. The preview lists the sends that would now wait, and the
switch needs it first and is audited. All names, numbers and addresses are invented.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.documents.domain.documents import Document
from connect.modules.documents.tests.test_manage import World as DocumentsWorld
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.tests.fakes import CPAP_FAX
from connect.modules.intake.tests.fakes import TENANT as INTAKE_TENANT
from connect.modules.intake.tests.fakes import USER as INTAKE_USER
from connect.modules.intake.tests.fakes import World as IntakeWorld
from connect.modules.messaging.application.recipients import RecipientGate, SendFacts
from connect.modules.messaging.domain.messages import Outgoing, Reach
from connect.modules.messaging.domain.recipients import (
    RecipientFacts,
    SentRecipient,
    decide,
    masked,
    verified_by,
)
from connect.modules.messaging.tests.recipient_fakes import GateRig
from connect.modules.messaging.tests.test_texting import PERSON, PHONE, TENANT, Rig
from connect.modules.portal.application.pros import ProStaff
from connect.modules.portal.tests.test_pros import LAB, ORDER, STAFF
from connect.modules.portal.tests.test_pros import TENANT as PORTAL_TENANT
from connect.modules.portal.tests.test_pros import Rig as PortalRig
from connect.modules.rules.domain.catalog import PROCESS_FACTS, check_of
from connect.platform.common.errors import ValidationError

STRANGER_PHONE = "5550100177"
EMAILER = UUID("44444444-4444-4444-8444-444444444449")
ON_FILE_EMAIL = "pat.sample@example.com"
STRANGER_EMAIL = "someone@elsewhere.example"
PARTIAL = CPAP_FAX.split("\f")[0]


# ---- the policy ---------------------------------------------------------------------------


def test_the_policy_verifies_by_directory_file_or_person_and_waits_only_when_on() -> None:
    fax = RecipientFacts(channel="fax", address="(555) 010-0199")
    assert verified_by(fax) == ""
    assert verified_by(RecipientFacts("fax", "5550100199", in_directory=True)) == "directory"
    assert verified_by(RecipientFacts("text", "+1 555 010 0142", on_file=("5550100142",))) == (
        "on_file"
    )
    assert verified_by(RecipientFacts("email", "A@B.example", confirmed=True)) == "confirmed"
    assert not decide(False, True, fax).waits, "off: as before"
    assert not decide(True, False, fax).waits, "no patient data: goes"
    assert decide(True, True, fax).waits
    assert masked("fax", "5550100199") == "***-***-0199"
    assert masked("email", "pat@example.com") == "p***@example.com"


def test_the_catalog_entry_points_at_the_gate_and_stays_mandatory() -> None:
    entry = check_of("s4.verify_recipient_before_phi")
    assert entry.klass == "M" and entry.impl.available
    assert (entry.impl.kind, entry.impl.key) == ("process", "messaging.recipient_gate")
    assert "when the organization's recipient check is on" in PROCESS_FACTS[entry.impl.key]


# ---- text and email (messaging) ------------------------------------------------------------


def _messaging(gates: GateRig) -> Rig:
    rig = Rig()
    rig.people.people[EMAILER] = Reach(
        found=True, email=True, email_address=ON_FILE_EMAIL, email_on_file=ON_FILE_EMAIL
    )
    rig.service._recipients = gates.gate(consent=rig.people)  # pyright: ignore[reportPrivateUsage]
    return rig


def _out(channel: str, contact: UUID, address: str) -> Outgoing:
    return Outgoing(
        tenant_id=TENANT,
        channel=channel,  # type: ignore[arg-type]
        contact_id=contact,
        address=address,
        body="Your order is ready.",
        purpose="transactional",
        module="testing",
        idempotency_key=f"k:{uuid4()}",
    )


@pytest.mark.parametrize(
    ("channel", "contact", "stranger"),
    [("text", PERSON, STRANGER_PHONE), ("email", EMAILER, STRANGER_EMAIL)],
)
async def test_messaging_with_the_switch_off_sends_as_before(
    channel: str, contact: UUID, stranger: str
) -> None:
    gates = GateRig()
    rig = _messaging(gates)
    sent = await rig.service.send(_out(channel, contact, stranger))
    assert sent.status == "queued" and rig.provider.taken[-1].to == stranger
    assert gates.waits.items == []


@pytest.mark.parametrize(
    ("channel", "contact", "known", "stranger"),
    [
        ("text", PERSON, PHONE, STRANGER_PHONE),
        ("email", EMAILER, ON_FILE_EMAIL, STRANGER_EMAIL),
    ],
)
async def test_messaging_with_the_switch_on_holds_a_stranger_and_sends_on_file(
    channel: str, contact: UUID, known: str, stranger: str
) -> None:
    gates = GateRig()
    gates.switch_on(TENANT)
    rig = _messaging(gates)
    held = await rig.service.send(_out(channel, contact, stranger))
    assert held.status == "held" and "waits for a person" in held.problem
    assert rig.provider.taken == []
    [item] = gates.waits.items
    assert item.record_id == held.id and item.details["channel"] == channel
    assert stranger not in item.summary, "the whole address is never on the item"
    on_file = await rig.service.send(_out(channel, contact, known))
    assert on_file.status == "queued"
    # A person confirms the recipient; the held message is sent again and goes.
    await gates.gate().confirm(TENANT, STAFF, channel=channel, address=stranger)
    again = await rig.service.resend(TENANT, held.id, by=STAFF)
    assert again.status == "queued" and rig.provider.taken[-1].to == stranger


# ---- email of a document (documents) --------------------------------------------------------


class DocumentGate:
    def __init__(self, gate: RecipientGate) -> None:
        self._gate = gate

    async def waits(
        self, tenant_id: UUID, *, channel: str, address: str, document: Document
    ) -> str:
        verdict = await self._gate.check(
            tenant_id,
            SendFacts(
                channel=channel,
                address=address,
                module="documents",
                record_type="document",
                record_id=document.id,
            ),
        )
        return verdict.why if verdict.waits else ""


async def _documents(gates: GateRig) -> tuple[DocumentsWorld, UUID]:
    world = DocumentsWorld()
    world.service._recipients = DocumentGate(gates.gate())  # pyright: ignore[reportPrivateUsage]
    return world, await world.upload(title="Signed order")


async def test_document_email_with_the_switch_off_goes_to_any_address_as_before() -> None:
    gates = GateRig()
    world, document = await _documents(gates)
    entry = await world.service.email(
        TENANT, STAFF, document, to=STRANGER_EMAIL, subject="", message=""
    )
    assert entry.action == "emailed" and len(world.mailer.sent) == 1


async def test_document_email_with_the_switch_on_waits_unless_the_directory_has_it() -> None:
    gates = GateRig()
    gates.switch_on(TENANT)
    world, document = await _documents(gates)
    held = await world.service.email(
        TENANT, STAFF, document, to=STRANGER_EMAIL, subject="", message=""
    )
    assert held.action == "held" and world.mailer.sent == []
    assert await world.service.document_history(TENANT, document) == [], "nothing was sent"
    assert gates.waits.items[0].record_id == document
    gates.directory.add("email", "office@clinic.example")
    sent = await world.service.email(
        TENANT, STAFF, document, to="office@clinic.example", subject="", message=""
    )
    assert sent.action == "emailed" and len(world.mailer.sent) == 1


# ---- fax (Intake's doctor request) ----------------------------------------------------------


class IntakeGate:
    def __init__(self, gate: RecipientGate) -> None:
        self._gate = gate

    async def strict(self, tenant_id: UUID) -> bool:
        return await self._gate.is_on(tenant_id)

    async def confirmed(self, tenant_id: UUID, channel: str, address: str) -> bool:
        return await self._gate.confirmed(tenant_id, channel, address)


async def test_fax_with_the_switch_off_goes_to_a_number_read_at_high_confidence() -> None:
    world = IntakeWorld(level="automatic")
    world.engine.recipients = IntakeGate(GateRig().gate())
    case = await world.one(PARTIAL)
    assert case.waiting_for == "doctor"
    assert [sent.to for sent in world.outbox.all("fax")] == ["5550100199"]


async def test_fax_with_the_switch_on_waits_for_a_person_then_goes() -> None:
    gates = GateRig()
    gates.switch_on(INTAKE_TENANT)
    world = IntakeWorld(level="automatic")
    world.engine.recipients = IntakeGate(gates.gate())
    case = await world.one(PARTIAL)
    assert (case.stage, case.reason) == ("documents", "confirm_fax_number")
    assert world.outbox.all("fax") == []
    item = world.open_item(case)
    assert "recipient check is on" in item.detail
    case = await world.engine.resolve(
        INTAKE_TENANT, item.id, Resolution("fax_number_right", {}), by=INTAKE_USER
    )
    assert case.waiting_for == "doctor"
    assert [sent.to for sent in world.outbox.all("fax")] == ["5550100199"]


async def test_fax_with_the_switch_on_goes_to_a_number_a_person_confirmed_before() -> None:
    gates = GateRig()
    gates.switch_on(INTAKE_TENANT)
    gates.confirm(INTAKE_TENANT, "fax", ["(555) 010-0199"])
    world = IntakeWorld(level="automatic")
    world.engine.recipients = IntakeGate(gates.gate())
    case = await world.one(PARTIAL)
    assert case.waiting_for == "doctor" and len(world.outbox.all("fax")) == 1


# ---- portal share ---------------------------------------------------------------------------


class PortalGate:
    def __init__(self, gate: RecipientGate) -> None:
        self._gate = gate

    async def waits(self, tenant_id: UUID, *, place_id: UUID, order_id: UUID) -> str:
        verdict = await self._gate.check(
            tenant_id,
            SendFacts(
                channel="portal",
                address=str(place_id),
                module="portal",
                record_type="order",
                record_id=order_id,
            ),
        )
        return verdict.why if verdict.waits else ""


def _portal(gates: GateRig) -> tuple[PortalRig, ProStaff]:
    rig = PortalRig()
    staff = ProStaff(
        rig.store,
        rig.links,
        rig.records,
        rig.sent,
        rig.items,
        portal_url=lambda t: f"https://example.test/p/pro/{t}",
        now=rig.clock,
        recipients=PortalGate(gates.gate()),
    )
    return rig, staff


async def test_portal_share_with_the_switch_off_is_made_as_before() -> None:
    gates = GateRig()
    rig, staff = _portal(gates)
    share = await staff.share(PORTAL_TENANT, STAFF, order_id=ORDER, place_id=LAB, note="")
    assert not share.held
    assert (await rig.store.shares(PORTAL_TENANT, place_id=LAB))[1] == 1


async def test_portal_share_with_the_switch_on_waits_unless_the_place_is_verified() -> None:
    gates = GateRig()
    gates.switch_on(PORTAL_TENANT)
    rig, staff = _portal(gates)
    held = await staff.share(PORTAL_TENANT, STAFF, order_id=ORDER, place_id=LAB, note="")
    assert "waits for a person" in held.held
    assert (await rig.store.shares(PORTAL_TENANT, place_id=LAB))[1] == 0
    assert gates.waits.items[0].record_type == "order"
    gates.directory.add("portal", str(LAB))
    made = await staff.share(PORTAL_TENANT, STAFF, order_id=ORDER, place_id=LAB, note="")
    assert not made.held and (await rig.store.shares(PORTAL_TENANT, place_id=LAB))[1] == 1


# ---- the preview and the switch --------------------------------------------------------------


async def test_the_preview_lists_the_sends_that_would_now_wait_and_changes_nothing() -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    gates = GateRig()
    gates.directory.add("fax", "5550100111")

    def sent(channel: str, address: str, days: int) -> SentRecipient:
        return SentRecipient(
            ref=str(uuid4()),
            channel=channel,  # type: ignore[arg-type]
            module="testing",
            at=now - timedelta(days=days),
            status="sent",
            address=address,
        )

    gates.sends.sends = [
        sent("fax", "5550100111", 1),  # in the directory
        sent("fax", "5550100199", 2),  # would wait
        sent("email", STRANGER_EMAIL, 3),  # would wait
        sent("portal", str(LAB), 4),  # would wait
        sent("text", STRANGER_PHONE, 45),  # older than 30 days
    ]
    gate = gates.gate(now=now)
    found = await gate.preview(TENANT)
    assert (found.looked_at, found.would_wait) == (4, 3)
    assert found.by_channel == {"email": 1, "fax": 1, "text": 0, "portal": 1}
    assert found.sends[0].recipient == "***-***-0199"
    assert found.words.startswith("3 sends since November 7")
    assert not (await gate.switch(TENANT)).on, "the preview changes nothing"


async def test_switching_on_needs_the_preview_and_is_audited() -> None:
    gates = GateRig()
    gate = gates.gate()
    assert not (await gate.switch(TENANT)).on, "off for every organization"
    with pytest.raises(ValidationError, match="preview"):
        await gate.set_switch(TENANT, STAFF, on=True, previewed=None)
    on = await gate.set_switch(TENANT, STAFF, on=True, previewed=3)
    assert on.on and on.updated_by == STAFF
    [line] = gates.audit.lines
    assert line.action == "messaging.recipient_check.switched" and line.detail["on"] is True
    await gate.set_switch(TENANT, STAFF, on=False, previewed=None)
    assert len(gates.audit.lines) == 2 and not (await gate.switch(TENANT)).on
