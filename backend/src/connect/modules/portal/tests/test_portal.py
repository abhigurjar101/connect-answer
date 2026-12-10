"""The portal with its records in memory: secure links (expiry, one use, withdrawal,
purpose), sign-in by code (the same answer whether or not anything matched, the CAPTCHA,
lockout after wrong tries, the resend timer, a caregiver for two patients, access switched
off), sessions (idle end, choosing a patient), forms to sign, and requests a person
decides. All people are invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.captcha.fake import FAKE_PASS, FakeCaptcha
from connect.modules.portal.application.links import LinkRefused, SecureLinkService
from connect.modules.portal.application.ports import FormView
from connect.modules.portal.application.service import PatientPortal, PortalStaff
from connect.modules.portal.application.sign_in import INVITE, PortalSignIn
from connect.modules.portal.domain.links import token_hash
from connect.modules.portal.domain.requests import (
    Access,
    PortalSettings,
    clean_values,
)
from connect.modules.portal.domain.sign_in import (
    CAPTCHA,
    LOCKED,
    SENT,
    address_of,
    masked,
)
from connect.modules.portal.tests.fakes import (
    KnownPatients,
    MemoryLinks,
    MemoryPortal,
    Person,
    PlainRecords,
    RaisedItems,
    SentCodes,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
STAFF = UUID("33333333-3333-4333-8333-333333333333")
RILEY = UUID("55555555-5555-4555-8555-555555555551")
JORDAN = UUID("55555555-5555-4555-8555-555555555552")
CAREGIVER = UUID("55555555-5555-4555-8555-555555555553")
STRANGER = UUID("55555555-5555-4555-8555-555555555554")
START = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
CALLER = "203.0.113.7"


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def move(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class Rig:
    def __init__(self, *, everyone: bool = True) -> None:
        self.clock = Clock()
        self.store = MemoryPortal()
        self.store.portal_settings[TENANT] = PortalSettings(
            TENANT, everyone=everyone, document_kinds=("DT",)
        )
        self.link_store = MemoryLinks()
        self.links = SecureLinkService(self.link_store, now=self.clock)
        self.patients = KnownPatients(
            [
                Person(RILEY, "Riley", "Fixture", "1950-03-04", mobile="5550100111"),
                Person(JORDAN, "Jordan", "Fixture", "1952-07-08"),
                Person(
                    CAREGIVER,
                    "Casey",
                    "Fixture",
                    "",
                    email="casey@example.test",
                    cares_for=(RILEY, JORDAN),
                ),
            ]
        )
        self.sent = SentCodes()
        self.captcha = FakeCaptcha()
        self.sign_in = PortalSignIn(
            self.store,
            self.patients,
            self.sent,
            self.links,
            captcha=self.captcha,
            now=self.clock,
        )
        self.records = PlainRecords()
        self.items = RaisedItems()
        self.portal = PatientPortal(self.store, self.records, self.items, now=self.clock)
        self.staff = PortalStaff(
            self.store,
            self.links,
            self.patients,
            self.records,
            self.sent,
            self.items,
            portal_url=lambda t: f"https://app.example.test/p/portal/{t}",
            now=self.clock,
        )

    async def start(self, address: str = "555-010-0111", dob: str = "1950-03-04", **kw: str):
        return await self.sign_in.start(
            TENANT,
            kind=kw.get("kind", "text"),
            address=address,
            dob=dob,
            captcha=kw.get("captcha", FAKE_PASS),
            caller=CALLER,
        )

    async def signed_in(
        self, address: str = "5550100111", dob: str = "1950-03-04", kind: str = "text"
    ):
        started = await self.start(address, dob, kind=kind)
        return await self.sign_in.verify(
            TENANT, started.challenge_id, code=self.sent.last_code(), caller=CALLER
        )


# ---- domain ---------------------------------------------------------------------------


def test_addresses_and_masks() -> None:
    assert address_of("text", "+1 (555) 010-0111") == ("text", "5550100111")
    assert address_of("email", " Casey@Example.TEST ") == ("email", "casey@example.test")
    with pytest.raises(ValidationError):
        address_of("text", "12345")
    assert masked("text", "5550100111") == "(***) ***-**11"
    assert masked("email", "casey@example.test") == "c***@example.test"


def test_request_values_are_checked() -> None:
    asked = {"address": "1 Sample St", "city": "Plano", "zip": "75001", "state": "tx"}
    assert clean_values("details", {**asked, "mobile": "1-555-010-0199"}) == {
        **asked,
        "state": "TX",
        "mobile": "5550100199",
    }
    with pytest.raises(ValidationError):
        clean_values("details", {"first_name": "Someone"})
    with pytest.raises(ValidationError):
        clean_values("insurance", {"note": "changed jobs"})
    with pytest.raises(ValidationError):
        clean_values("details", {"zip": "7"})
    with pytest.raises(ValidationError):
        clean_values("details", {"city": "Springfield"})


# ---- secure links -----------------------------------------------------------------------


async def test_a_link_works_for_its_purpose_until_used_expired_or_withdrawn() -> None:
    rig = Rig()
    issued = await rig.links.issue(
        TENANT,
        purpose="resupply.confirm",
        contact_id=RILEY,
        record_type="resupply_cycle",
        record_id=uuid4(),
        days=2,
    )
    assert rig.link_store.links[issued.link.id].token_hash == token_hash(issued.token)
    assert issued.token not in repr(rig.link_store.links)
    opened = await rig.links.open(TENANT, issued.token, "resupply.confirm")
    assert opened.open_count == 1
    with pytest.raises(NotFoundError):
        await rig.links.open(TENANT, issued.token, "portal.invite")
    with pytest.raises(NotFoundError):
        await rig.links.open(uuid4(), issued.token, "resupply.confirm")
    await rig.links.use(TENANT, issued.link.id)
    with pytest.raises(LinkRefused) as used:
        await rig.links.open(TENANT, issued.token, "resupply.confirm")
    assert used.value.state == "used"

    other = await rig.links.issue(
        TENANT,
        purpose="resupply.confirm",
        contact_id=RILEY,
        record_type="resupply_cycle",
        record_id=uuid4(),
        days=1,
    )
    rig.clock.move(days=1, seconds=1)
    with pytest.raises(LinkRefused) as expired:
        await rig.links.open(TENANT, other.token, "resupply.confirm")
    assert "expired" in expired.value.message

    third = await rig.links.issue(
        TENANT,
        purpose="resupply.confirm",
        contact_id=RILEY,
        record_type="resupply_cycle",
        record_id=uuid4(),
    )
    await rig.links.withdraw(TENANT, STAFF, third.link.id)
    with pytest.raises(LinkRefused) as stopped:
        await rig.links.open(TENANT, third.token, "resupply.confirm")
    assert stopped.value.state == "withdrawn"
    with pytest.raises(ValidationError):
        await rig.links.issue(
            TENANT, purpose="no-dot", contact_id=RILEY, record_type="x_y", record_id=uuid4()
        )
    with pytest.raises(ValidationError):
        await rig.links.issue(
            TENANT,
            purpose="portal.invite",
            contact_id=RILEY,
            record_type="contact",
            record_id=uuid4(),
            days=91,
        )


# ---- sign-in ----------------------------------------------------------------------------


async def test_a_patient_signs_in_with_a_code_and_strangers_get_the_same_answer() -> None:
    rig = Rig()
    started = await rig.start()
    assert started.message == SENT
    assert started.local_code == ""
    assert rig.sent.codes[-1][:2] == (RILEY, "5550100111")

    wrong_dob = await rig.start(dob="1950-03-05")
    unknown = await rig.start(address="5550100999")
    assert wrong_dob.message == unknown.message == started.message
    assert len(rig.sent.codes) == 1

    signed = await rig.sign_in.verify(
        TENANT, started.challenge_id, code=rig.sent.last_code(), caller=CALLER
    )
    assert signed.session.contact_ids == (RILEY,)
    assert signed.session.contact_id == RILEY
    assert signed.session.token_hash == token_hash(signed.token)
    assert (await rig.sign_in.session(TENANT, signed.token)).id == signed.session.id
    with pytest.raises(ConflictError):
        await rig.sign_in.verify(
            TENANT, started.challenge_id, code=rig.sent.last_code(), caller=CALLER
        )
    # A code for a try that matched nobody never signs in, whatever is typed.
    with pytest.raises(ValidationError):
        await rig.sign_in.verify(TENANT, unknown.challenge_id, code="000000", caller=CALLER)


async def test_the_captcha_is_asked_first() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match=CAPTCHA):
        await rig.start(captcha="")
    assert rig.sent.codes == []
    assert rig.store.events[-1].outcome == "captcha_failed"


async def test_wrong_tries_lock_the_phone_for_thirty_minutes() -> None:
    rig = Rig()
    for _ in range(5):
        await rig.start(dob="1950-01-01")
    with pytest.raises(ConflictError, match=LOCKED):
        await rig.start()
    rig.clock.move(minutes=31)
    await rig.start()
    assert rig.sent.codes


async def test_wrong_codes_count_and_the_code_stops_after_five() -> None:
    rig = Rig()
    started = await rig.start()
    for _ in range(4):
        with pytest.raises(ValidationError):
            await rig.sign_in.verify(TENANT, started.challenge_id, code="999999", caller=CALLER)
    with pytest.raises(ValidationError):
        await rig.sign_in.verify(TENANT, started.challenge_id, code="999998", caller=CALLER)
    with pytest.raises(ConflictError):
        await rig.sign_in.verify(
            TENANT, started.challenge_id, code=rig.sent.last_code(), caller=CALLER
        )


async def test_a_new_code_after_a_minute_to_the_same_phone() -> None:
    rig = Rig()
    started = await rig.start()
    with pytest.raises(ConflictError):
        await rig.sign_in.resend(TENANT, started.challenge_id, address="5550100111", caller=CALLER)
    rig.clock.move(seconds=61)
    with pytest.raises(ValidationError):
        await rig.sign_in.resend(TENANT, started.challenge_id, address="5550100222", caller=CALLER)
    first = rig.sent.last_code()
    await rig.sign_in.resend(TENANT, started.challenge_id, address="5550100111", caller=CALLER)
    assert len(rig.sent.codes) == 2
    second = rig.sent.last_code()
    if first != second:
        with pytest.raises(ValidationError):
            await rig.sign_in.verify(TENANT, started.challenge_id, code=first, caller=CALLER)
    signed = await rig.sign_in.verify(TENANT, started.challenge_id, code=second, caller=CALLER)
    assert signed.session.contact_ids == (RILEY,)


async def test_a_caregiver_chooses_between_two_patients() -> None:
    rig = Rig()
    signed = await rig.signed_in("casey@example.test", "1952-07-08", kind="email")
    assert set(signed.session.contact_ids) == {RILEY, JORDAN}
    assert signed.session.contact_id is None
    assert rig.sent.codes[-1][0] == CAREGIVER
    with pytest.raises(PermissionDeniedError):
        await rig.portal.orders(signed.session)
    chosen = await rig.sign_in.choose(TENANT, signed.token, JORDAN)
    assert chosen.contact_id == JORDAN
    with pytest.raises(NotFoundError):
        await rig.sign_in.choose(TENANT, signed.token, STRANGER)
    names = dict(await rig.sign_in.names(TENANT, chosen.contact_ids))
    assert names[JORDAN] == "Jordan F."


async def test_access_switched_off_is_kept_out_and_ends_the_session() -> None:
    rig = Rig(everyone=False)
    await rig.start()
    assert rig.sent.codes == []
    await rig.staff.set_access(TENANT, STAFF, RILEY, True)
    signed = await rig.signed_in()
    await rig.staff.set_access(TENANT, STAFF, RILEY, False)
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, signed.token)


async def test_a_session_ends_after_thirty_quiet_minutes_and_on_sign_out() -> None:
    rig = Rig()
    signed = await rig.signed_in()
    rig.clock.move(minutes=29)
    await rig.sign_in.session(TENANT, signed.token)
    rig.clock.move(minutes=29)
    await rig.sign_in.session(TENANT, signed.token)
    rig.clock.move(minutes=31)
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, signed.token)
    again = await rig.signed_in()
    await rig.sign_in.end(TENANT, again.token)
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, again.token)
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, "")


async def test_an_invitation_switches_access_on_and_its_link_is_used_once() -> None:
    rig = Rig(everyone=False)
    issued = await rig.staff.invite(TENANT, STAFF, RILEY, channel="text", days=None)
    assert rig.sent.invites[-1][1] == "5550100111"
    assert rig.sent.invites[-1][2].endswith(f"/invite#t={issued.token}")
    assert (await rig.store.access(TENANT, RILEY)) is not None
    started = await rig.sign_in.start_from_invite(
        TENANT, token=issued.token, dob="1950-03-04", captcha=FAKE_PASS, caller=CALLER
    )
    await rig.sign_in.verify(TENANT, started.challenge_id, code=rig.sent.last_code(), caller=CALLER)
    with pytest.raises(LinkRefused):
        await rig.sign_in.start_from_invite(
            TENANT, token=issued.token, dob="1950-03-04", captcha=FAKE_PASS, caller=CALLER
        )
    view = await rig.staff.view(TENANT, RILEY)
    assert view.enabled and not view.by_settings
    assert view.links[0].purpose == INVITE
    assert view.last_sign_in_at == START
    with pytest.raises(ValidationError):
        await rig.staff.invite(TENANT, STAFF, JORDAN, channel="text", days=None)


# ---- the patient's records ----------------------------------------------------------------


async def test_forms_are_signed_only_when_waiting_for_this_patient() -> None:
    rig = Rig()
    order_id, form_id = uuid4(), uuid4()
    rig.records.forms_of[RILEY] = [
        FormView(form_id, order_id, "O-1001", "Delivery ticket", uuid4(), START)
    ]
    signed = await rig.signed_in()
    with pytest.raises(ValidationError):
        await rig.portal.sign(
            signed.session,
            order_id,
            form_id,
            name="Riley Fixture",
            relation="Self",
            drawing=b"",
            agreed=False,
        )
    with pytest.raises(NotFoundError):
        await rig.portal.sign(
            signed.session,
            uuid4(),
            form_id,
            name="Riley Fixture",
            relation="Self",
            drawing=b"",
            agreed=True,
        )
    await rig.portal.sign(
        signed.session,
        order_id,
        form_id,
        name="Riley Fixture",
        relation="Self",
        drawing=b"",
        agreed=True,
    )
    assert rig.records.signed == [(RILEY, form_id, "Riley Fixture")]
    assert (await rig.portal.home(signed.session)).to_sign == 0


async def test_a_request_waits_for_a_person_who_approves_or_declines() -> None:
    rig = Rig()
    signed = await rig.signed_in()
    asked = await rig.portal.ask(signed.session, "details", {"mobile": "555 010 0199"})
    assert asked.status == "pending" and asked.work_item_id is not None
    assert rig.items.raised[0].id == asked.id
    assert rig.records.applied == []
    done = await rig.staff.decide(TENANT, STAFF, asked.id, approve=True, reason="")
    assert done.status == "approved"
    assert rig.records.applied == [(RILEY, {"mobile": "5550100199"})]
    assert rig.items.settled[-1][1] == "Approved"
    with pytest.raises(ConflictError):
        await rig.staff.decide(TENANT, STAFF, asked.id, approve=False, reason="late")

    insurance = await rig.portal.ask(
        signed.session, "insurance", {"payer_name": "Sample Health Plan", "member_id": "X1"}
    )
    with pytest.raises(ValidationError):
        await rig.staff.decide(TENANT, STAFF, insurance.id, approve=False, reason="")
    declined = await rig.staff.decide(
        TENANT, STAFF, insurance.id, approve=False, reason="Please send a photo of the card"
    )
    assert declined.status == "declined"
    assert len(rig.records.applied) == 1
    mine = await rig.portal.requests(signed.session)
    assert {r.status for r in mine} == {"approved", "declined"}

    third = await rig.portal.ask(signed.session, "details", {"email": "riley@example.test"})
    withdrawn = await rig.portal.withdraw(signed.session, third.id)
    assert withdrawn.status == "withdrawn"


async def test_documents_follow_the_settings_and_never_another_patients() -> None:
    from connect.modules.portal.application.ports import DocumentView

    rig = Rig()
    ticket, invoice = uuid4(), uuid4()
    rig.records.documents_of[RILEY] = [
        DocumentView(ticket, "Delivery ticket", "DT", START, "application/pdf"),
        DocumentView(invoice, "Invoice", "INV", START, "application/pdf"),
    ]
    signed = await rig.signed_in()
    shown = await rig.portal.documents(signed.session)
    assert [d.id for d in shown] == [ticket]
    assert (await rig.portal.download(signed.session, ticket)).data.startswith(b"%PDF")
    with pytest.raises(NotFoundError):
        await rig.portal.download(signed.session, invoice)


async def test_paying_needs_a_balance() -> None:
    rig = Rig()
    signed = await rig.signed_in()
    with pytest.raises(ConflictError):
        await rig.portal.pay(signed.session, "https://app.example.test/back")
    rig.records.balance = 2500
    assert (await rig.portal.pay(signed.session, "https://app.example.test/back")).startswith(
        "https://pay.example.test/"
    )
    assert rig.records.paid[-1] == (2500, 0)


async def test_the_patient_chooses_the_amount_and_sees_the_fee() -> None:
    rig = Rig()
    signed = await rig.signed_in()
    rig.records.balance = 2500
    back = "https://app.example.test/back"
    await rig.portal.pay(signed.session, back, 1000)
    assert rig.records.paid[-1] == (1000, 0)
    for wrong in (50, 2600):
        with pytest.raises(ValidationError):
            await rig.portal.pay(signed.session, back, wrong)
    with pytest.raises(ValidationError):
        await rig.staff.save_pay_settings(
            TENANT, STAFF, minimum_cents=500, fee_cents=9_999, fee_basis_points=0
        )
    await rig.staff.save_pay_settings(
        TENANT, STAFF, minimum_cents=500, fee_cents=100, fee_basis_points=300
    )
    bills = await rig.portal.bills(signed.session)
    assert (bills.pay_minimum_cents, bills.pay_fee_cents, bills.pay_fee_basis_points) == (
        500,
        100,
        300,
    )
    await rig.portal.pay(signed.session, back, 1000)
    assert rig.records.paid[-1] == (1000, 130)
    # The document settings keep the pay settings.
    await rig.staff.save_settings(TENANT, STAFF, everyone=True, document_kinds=["DT"])
    assert (await rig.staff.settings(TENANT)).pay_fee_cents == 100


async def test_a_card_photo_goes_on_a_waiting_insurance_request_only() -> None:
    rig = Rig()
    signed = await rig.signed_in()
    details = await rig.portal.ask(signed.session, "details", {"mobile": "555 010 0199"})
    with pytest.raises(ConflictError):
        await rig.portal.attach_card(
            signed.session, details.id, side="front", data=b"x", content_type="image/png"
        )
    asked = await rig.portal.ask(signed.session, "insurance", {"payer_name": "Sample Plan"})
    with pytest.raises(ValidationError):
        await rig.portal.attach_card(
            signed.session, asked.id, side="front", data=b"x", content_type="text/html"
        )
    with pytest.raises(ValidationError):
        await rig.portal.attach_card(
            signed.session, asked.id, side="side", data=b"x", content_type="image/png"
        )
    done = await rig.portal.attach_card(
        signed.session, asked.id, side="front", data=b"\x89PNG", content_type="image/png"
    )
    assert done.values["card_front"] == str(rig.records.cards[-1][2])
    with pytest.raises(NotFoundError):
        await rig.portal.attach_card(
            signed.session, uuid4(), side="back", data=b"x", content_type="image/png"
        )


async def test_settings_take_only_known_document_kinds() -> None:
    rig = Rig()
    saved = await rig.staff.save_settings(TENANT, STAFF, everyone=True, document_kinds=["DT", "DT"])
    assert saved.document_kinds == ("DT",)
    with pytest.raises(ValidationError):
        await rig.staff.save_settings(TENANT, STAFF, everyone=True, document_kinds=["NOPE"])
    assert Access(TENANT, RILEY, True, START).enabled


async def test_offices_come_nearest_first_from_a_zip_code() -> None:
    from connect.modules.portal.domain.branches import Office

    rig = Rig()
    signed = await rig.signed_in()
    rig.records.office_list = [
        Office("Far", "1 A St", "", "Townsville", "IL", "62999", "5550100001", 40.0, -89.0),
        Office("Near", "2 B St", "", "Springfield", "IL", "62701", "5550100002", 39.8, -89.6),
        Office("Unknown", "3 C St", "", "Elsewhere", "IL", "62702", "5550100003"),
    ]
    rig.records.located["62704"] = (39.78, -89.65)
    zip_code, found = await rig.portal.offices(signed.session, "62704")
    assert zip_code == "62704"
    assert [o.name for o in found] == ["Near", "Far", "Unknown"]
    assert found[0].miles is not None and found[0].miles < 5
    with pytest.raises(ValidationError):
        await rig.portal.offices(signed.session, "6270")
