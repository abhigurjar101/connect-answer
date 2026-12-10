"""The referral portal: a referral source signs in with an emailed code, finds a location,
registers a patient with documents and sees what they sent; staff invite and switch off
referral sources; Intake's pass hands each registration to Intake, where a person confirms
the patient. Every person here is invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.captcha.fake import FAKE_PASS, FakeCaptcha
from connect.integrations.ports import DocumentReadError, EditedDocument
from connect.modules.intake.application.referral_portal import (
    FacilityView,
    OrganizationView,
    ReferralDesk,
    ReferralHandover,
    ReferralSignIn,
    ReferralStaff,
    UploadedFile,
)
from connect.modules.intake.domain.branch_choice import BranchOffice
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.referral_portal import (
    CONFIRM_PATIENT,
    CONFIRM_PATIENT_TEXT,
    FAILURES,
    HOUR,
    LOCK_WINDOW,
    MAX_FAILURES_IN_WINDOW,
    PORTAL_OFF,
    REFERRAL_MARK,
    SENT,
    CaseState,
    Challenge,
    Counts,
    ListedLocation,
    Outcome,
    PatientEntry,
    PortalSettings,
    ReferralUser,
    Session,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    check_file,
    find_locations,
    progress_of,
    sniffed_type,
)
from connect.modules.intake.infrastructure.referral_sheet import ReferralSheetPrinter
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
CALLER = "198.51.100.7"
HOSPITAL = UUID("44444444-4444-4444-8444-444444444444")
CLOSED_PLACE = UUID("44444444-4444-4444-8444-444444444445")
NORTH = UUID("55555555-5555-4555-8555-555555555551")
SOUTH = UUID("55555555-5555-4555-8555-555555555552")
SHUT = UUID("55555555-5555-4555-8555-555555555553")
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class MemoryReferralStore:
    def __init__(self) -> None:
        self.events: list[tuple[bytes | None, bytes, Outcome, datetime]] = []
        self.challenges: dict[UUID, Challenge] = {}
        self.sessions: dict[UUID, Session] = {}
        self.portal = PortalSettings(TENANT)
        self.listed: dict[UUID, ListedLocation] = {}
        self.people: dict[UUID, ReferralUser] = {}
        self.sent: dict[UUID, Submission] = {}
        self.states: dict[UUID, CaseState] = {}

    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        return f"{tenant_id}:{kind}:{value}".encode()

    async def counts(self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime) -> Counts:
        mine = [e for e in self.events if e[0] == address]
        failed = [e for e in mine if e[2] in FAILURES]
        return Counts(
            sends_hour=sum(1 for e in mine if e[2] == "sent" and e[3] > now - HOUR),
            failures_window=sum(1 for e in failed if e[3] > now - LOCK_WINDOW),
            failures_day=len(failed),
            last_failure=max((e[3] for e in failed), default=None),
            caller_sends_hour=sum(1 for e in self.events if e[1] == caller and e[2] == "sent"),
            caller_failures_hour=sum(
                1 for e in self.events if e[1] == caller and e[2] in (*FAILURES, "captcha_failed")
            ),
        )

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None:
        self.events.append((address, caller, outcome, at))

    async def add_challenge(self, challenge: Challenge) -> None:
        self.challenges[challenge.id] = challenge

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        return self.challenges.get(challenge_id)

    async def save_challenge(self, challenge: Challenge) -> None:
        self.challenges[challenge.id] = challenge

    async def add_session(self, session: Session) -> None:
        self.sessions[session.id] = session

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None:
        return next((s for s in self.sessions.values() if s.token_hash == token_hash), None)

    async def save_session(self, session: Session) -> None:
        self.sessions[session.id] = session

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        return self.portal

    async def save_settings(self, settings: PortalSettings) -> None:
        self.portal = settings

    async def locations(self, tenant_id: UUID) -> dict[UUID, ListedLocation]:
        return dict(self.listed)

    async def save_location(self, location: ListedLocation) -> None:
        self.listed[location.branch_id] = location

    async def user(self, tenant_id: UUID, user_id: UUID) -> ReferralUser | None:
        return self.people.get(user_id)

    async def user_by_email(self, tenant_id: UUID, email: str) -> ReferralUser | None:
        return next((u for u in self.people.values() if u.email == email.lower()), None)

    async def users(
        self, tenant_id: UUID, *, place_id: UUID | None = None
    ) -> builtins.list[ReferralUser]:
        return [u for u in self.people.values() if place_id in (None, u.place_id)]

    async def add_user(self, user: ReferralUser) -> None:
        self.people[user.id] = user

    async def save_user(self, user: ReferralUser) -> None:
        self.people[user.id] = user

    async def add_submission(self, submission: Submission) -> None:
        self.sent[submission.id] = submission

    async def get_submission(self, tenant_id: UUID, submission_id: UUID) -> Submission | None:
        return self.sent.get(submission_id)

    async def save_submission(self, submission: Submission) -> None:
        self.sent[submission.id] = submission

    async def submissions(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        place_id: UUID | None = None,
        status: SubmissionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Submission], int]:
        found = [
            s
            for s in sorted(self.sent.values(), key=lambda s: s.created_at, reverse=True)
            if user_id in (None, s.user_id)
            and place_id in (None, s.place_id)
            and status in (None, s.status)
        ]
        return found[offset : offset + limit], len(found)

    async def waiting(self, tenant_id: UUID, limit: int) -> builtins.list[Submission]:
        return [s for s in self.sent.values() if s.status == "received"][:limit]

    async def sent_since(self, tenant_id: UUID, user_id: UUID, since: datetime) -> int:
        return sum(1 for s in self.sent.values() if s.user_id == user_id and s.created_at >= since)

    async def case_states(self, tenant_id: UUID, case_ids: Sequence[UUID]) -> dict[UUID, CaseState]:
        return {c: self.states[c] for c in case_ids if c in self.states}


class Files:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.data[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.data[key]


class Branches:
    async def offices(self, tenant_id: UUID) -> list[BranchOffice]:
        return [
            BranchOffice(NORTH, "North Office", zip="75001", state="TX", city="Faketown"),
            BranchOffice(SOUTH, "South Office", zip="77001", state="TX", city="Sampleville"),
            BranchOffice(
                SHUT, "Old Office", zip="75002", state="TX", city="Faketown", active=False
            ),
        ]


class Facilities:
    def __init__(self) -> None:
        self.rows = {
            HOSPITAL: FacilityView(HOSPITAL, "Sample General Hospital", True, "Faketown", "TX"),
            CLOSED_PLACE: FacilityView(CLOSED_PLACE, "Closed Clinic", False),
        }

    async def facility(self, tenant_id: UUID, place_id: UUID) -> FacilityView | None:
        return self.rows.get(place_id)

    async def facilities(
        self, tenant_id: UUID, place_ids: Sequence[UUID]
    ) -> dict[UUID, FacilityView]:
        return {p: self.rows[p] for p in place_ids if p in self.rows}

    async def search(self, tenant_id: UUID, text: str, limit: int) -> list[FacilityView]:
        return [f for f in self.rows.values() if f.active and text.lower() in f.name.lower()]


class Organizations:
    async def organization(self, tenant_id: UUID) -> OrganizationView:
        return OrganizationView("Sample Medical Supply", "5550100100")


class Mail:
    def __init__(self) -> None:
        self.codes: list[tuple[str, str]] = []
        self.invites: list[tuple[str, str]] = []

    async def send_code(self, tenant_id: UUID, email: str, code: str, organization: str) -> bool:
        self.codes.append((email, code))
        return True

    async def send_invite(
        self, tenant_id: UUID, user: ReferralUser, organization: str, url: str
    ) -> bool:
        self.invites.append((user.email, url))
        return True


class Portal:
    def __init__(self) -> None:
        self.clock = Clock()
        self.store = MemoryReferralStore()
        self.files = Files()
        self.mail = Mail()
        self.captcha = FakeCaptcha()
        self.sign_in = ReferralSignIn(
            self.store, self.mail, Organizations(), captcha=self.captcha, now=self.clock
        )
        self.desk = ReferralDesk(
            self.store, self.files, Branches(), Facilities(), Organizations(), now=self.clock
        )
        self.staff = ReferralStaff(
            self.store,
            self.files,
            Branches(),
            Facilities(),
            Organizations(),
            self.mail,
            portal_url=lambda tenant_id: f"https://example.test/p/referrals/{tenant_id}",
            now=self.clock,
        )

    async def open(self) -> None:
        await self.staff.save_settings(TENANT, USER, enabled=True, welcome="")

    async def invite(self, email: str = "nurse.sample@hospital.example") -> ReferralUser:
        return await self.staff.invite(
            TENANT,
            USER,
            place_id=HOSPITAL,
            first_name="Jamie",
            last_name="Navigator",
            email=email,
            title="Nurse navigator",
        )

    async def signed_in(self) -> tuple[str, ReferralUser]:
        await self.open()
        await self.invite()
        started = await self.sign_in.start(
            TENANT, email="Nurse.Sample@hospital.example", captcha=FAKE_PASS, caller=CALLER
        )
        code = self.mail.codes[-1][1]
        signed = await self.sign_in.verify(TENANT, started.challenge_id, code=code, caller=CALLER)
        return signed.token, signed.user


PATIENT = PatientEntry(
    first_name="Testa",
    last_name="Sampleton",
    dob="1957-03-04",
    phone="(555) 010-0142",
    zip="75001",
    payer="Sample Health Plan",
    member_id="ZZT0001234",
    doctor="Dr. Pat Exampleton",
    needed="Oxygen concentrator at home after discharge",
)


# ---- signing in ---------------------------------------------------------------------------


async def test_the_portal_is_closed_until_a_person_opens_it() -> None:
    portal = Portal()
    await portal.invite()
    with pytest.raises(ConflictError) as raised:
        await portal.sign_in.start(
            TENANT, email="nurse.sample@hospital.example", captcha=FAKE_PASS, caller=CALLER
        )
    assert str(raised.value) == PORTAL_OFF
    assert portal.mail.codes == []


async def test_an_unknown_email_gets_the_same_answer_and_no_code() -> None:
    portal = Portal()
    await portal.open()
    started = await portal.sign_in.start(
        TENANT, email="stranger@example.test", captcha=FAKE_PASS, caller=CALLER
    )
    assert started.message == SENT
    assert started.sent_to == "s***@example.test"
    assert portal.mail.codes == []
    with pytest.raises(ValidationError):
        await portal.sign_in.verify(TENANT, started.challenge_id, code="123456", caller=CALLER)


async def test_a_referral_source_signs_in_with_the_emailed_code() -> None:
    portal = Portal()
    token, user = await portal.signed_in()
    assert user.status == "active" and user.last_sign_in_at == NOW
    _, found = await portal.sign_in.session(TENANT, token)
    assert found.id == user.id
    await portal.sign_in.end(TENANT, token)
    with pytest.raises(UnauthorizedError):
        await portal.sign_in.session(TENANT, token)


async def test_the_captcha_must_pass() -> None:
    portal = Portal()
    await portal.open()
    await portal.invite()
    with pytest.raises(ValidationError):
        await portal.sign_in.start(
            TENANT, email="nurse.sample@hospital.example", captcha="", caller=CALLER
        )
    assert [e[2] for e in portal.store.events] == ["captcha_failed"]


async def test_wrong_codes_lock_the_email_for_a_while() -> None:
    portal = Portal()
    await portal.open()
    await portal.invite()
    started = await portal.sign_in.start(
        TENANT, email="nurse.sample@hospital.example", captcha=FAKE_PASS, caller=CALLER
    )
    for _ in range(MAX_FAILURES_IN_WINDOW):
        with pytest.raises(ValidationError):
            await portal.sign_in.verify(TENANT, started.challenge_id, code="000000", caller=CALLER)
    with pytest.raises(ConflictError, match="Too many tries"):
        await portal.sign_in.verify(
            TENANT, started.challenge_id, code=portal.mail.codes[-1][1], caller=CALLER
        )


async def test_switching_a_source_off_or_closing_the_portal_ends_the_session() -> None:
    portal = Portal()
    token, user = await portal.signed_in()
    await portal.staff.set_enabled(TENANT, USER, user.id, enabled=False)
    with pytest.raises(UnauthorizedError):
        await portal.sign_in.session(TENANT, token)
    # Switched off: no code is sent any more, and the answer looks the same.
    portal.clock.now += timedelta(minutes=1)
    started = await portal.sign_in.start(TENANT, email=user.email, captcha=FAKE_PASS, caller=CALLER)
    assert started.message == SENT and len(portal.mail.codes) == 1
    back = await portal.staff.set_enabled(TENANT, USER, user.id, enabled=True)
    assert back.status == "active"
    again = await portal.sign_in.start(TENANT, email=user.email, captcha=FAKE_PASS, caller=CALLER)
    signed = await portal.sign_in.verify(
        TENANT, again.challenge_id, code=portal.mail.codes[-1][1], caller=CALLER
    )
    token = signed.token
    await portal.sign_in.session(TENANT, token)
    await portal.staff.save_settings(TENANT, USER, enabled=False, welcome="")
    with pytest.raises(UnauthorizedError):
        await portal.sign_in.session(TENANT, token)


# ---- staff --------------------------------------------------------------------------------


async def test_inviting_needs_an_active_facility_and_a_new_email() -> None:
    portal = Portal()
    user = await portal.invite()
    assert user.status == "invited" and user.invite_sent
    assert portal.mail.invites == [
        ("nurse.sample@hospital.example", f"https://example.test/p/referrals/{TENANT}")
    ]
    with pytest.raises(ConflictError):
        await portal.invite("NURSE.SAMPLE@hospital.example")
    with pytest.raises(ValidationError):
        await portal.staff.invite(
            TENANT,
            USER,
            place_id=CLOSED_PLACE,
            first_name="Alex",
            last_name="Example",
            email="alex@clinic.example",
        )
    with pytest.raises(NotFoundError):
        await portal.staff.invite(
            TENANT, USER, place_id=uuid4(), first_name="A", last_name="B", email="a@b.example"
        )
    listed = await portal.staff.users(TENANT)
    assert [(u.email, facility) for u, facility in listed] == [
        ("nurse.sample@hospital.example", "Sample General Hospital")
    ]


async def test_locations_are_listed_by_a_person_and_found_by_zip_city_and_service() -> None:
    portal = Portal()
    await portal.staff.save_location(
        TENANT, USER, NORTH, listed=True, services=["Oxygen", "CPAP", "oxygen"], note="Mon-Fri"
    )
    await portal.staff.save_location(
        TENANT, USER, SOUTH, listed=True, services=["Wheelchairs"], note=""
    )
    with pytest.raises(ValidationError):
        await portal.staff.save_location(TENANT, USER, SHUT, listed=True, services=[], note="")
    assert portal.store.listed[NORTH].services == ("Oxygen", "CPAP")
    near = await portal.desk.locations(TENANT, zip_code="77002")
    assert [found.branch.name for found in near] == ["South Office", "North Office"]
    assert [f.branch.name for f in await portal.desk.locations(TENANT, city="faketown")] == [
        "North Office"
    ]
    assert [f.branch.name for f in await portal.desk.locations(TENANT, service="cpap")] == [
        "North Office"
    ]
    assert await portal.desk.services(TENANT) == ["CPAP", "Oxygen", "Wheelchairs"]


def test_unlisted_and_inactive_branches_are_never_found() -> None:
    offices = [
        BranchOffice(NORTH, "North", zip="75001"),
        BranchOffice(SHUT, "Shut", zip="75001", active=False),
    ]
    listed = {
        SHUT: ListedLocation(TENANT, SHUT, listed=True),
    }
    assert find_locations(offices, listed) == []


# ---- registering --------------------------------------------------------------------------


def test_a_file_is_taken_by_what_it_is_not_by_its_name() -> None:
    assert sniffed_type(PDF) == "application/pdf"
    assert check_file(PNG, "image/png") == "image/png"
    assert check_file(PDF, "application/octet-stream") == "application/pdf"
    with pytest.raises(ValidationError):
        check_file(b"MZ\x90\x00 not a document", "application/pdf")
    with pytest.raises(ValidationError):
        check_file(PNG, "application/pdf")
    with pytest.raises(ValidationError):
        check_file(b"", "application/pdf")


async def test_a_registration_is_kept_with_its_files_and_shown_to_its_sender_only() -> None:
    portal = Portal()
    _, user = await portal.signed_in()
    await portal.staff.save_location(TENANT, USER, NORTH, listed=True, services=["Oxygen"], note="")
    view = await portal.desk.submit(
        TENANT,
        user,
        patient=PATIENT,
        branch_id=NORTH,
        service="Oxygen",
        files=[
            UploadedFile("order.pdf", "order", "application/pdf", PDF),
            UploadedFile("face sheet.png", "face_sheet", "image/png", PNG),
        ],
    )
    sent = view.submission
    assert view.progress == "received" and view.location == "North Office"
    assert sent.patient.phone == "5550100142" and sent.number.startswith("R-")
    assert [f.kind for f in sent.files] == ["order", "face_sheet"]
    assert portal.files.data[sent.files[0].storage_key] == PDF
    mine, total = await portal.desk.mine(TENANT, user)
    assert total == 1 and mine[0].submission.id == sent.id
    other = await portal.invite("other.nurse@hospital.example")
    with pytest.raises(NotFoundError):
        await portal.desk.one(TENANT, other, sent.id)


async def test_a_registration_is_checked_before_it_is_kept() -> None:
    portal = Portal()
    _, user = await portal.signed_in()
    with pytest.raises(ValidationError):
        await portal.desk.submit(
            TENANT, user, patient=replace(PATIENT, dob=""), branch_id=None, service="", files=[]
        )
    with pytest.raises(ValidationError):
        await portal.desk.submit(
            TENANT, user, patient=replace(PATIENT, needed=""), branch_id=None, service="", files=[]
        )
    with pytest.raises(ValidationError):
        await portal.desk.submit(
            TENANT,
            user,
            patient=PATIENT,
            branch_id=None,
            service="",
            files=[UploadedFile("x.pdf", "order", "application/pdf", b"<html>")],
        )
    with pytest.raises(ValidationError):
        # A location that is not listed.
        await portal.desk.submit(
            TENANT, user, patient=PATIENT, branch_id=SOUTH, service="", files=[]
        )
    assert portal.store.sent == {} and portal.files.data == {}


async def test_a_referral_source_may_send_only_so_many_a_day() -> None:
    portal = Portal()
    _, user = await portal.signed_in()
    for _ in range(30):
        await portal.desk.submit(
            TENANT, user, patient=PATIENT, branch_id=None, service="", files=[]
        )
    with pytest.raises(ConflictError):
        await portal.desk.submit(
            TENANT, user, patient=PATIENT, branch_id=None, service="", files=[]
        )


async def test_staff_decline_only_what_is_not_yet_in_intake() -> None:
    portal = Portal()
    _, user = await portal.signed_in()
    view = await portal.desk.submit(
        TENANT, user, patient=PATIENT, branch_id=None, service="", files=[]
    )
    with pytest.raises(ValidationError):
        await portal.staff.decline(TENANT, USER, view.submission.id, "  ")
    declined = await portal.staff.decline(
        TENANT, USER, view.submission.id, "We do not serve this area."
    )
    assert declined.progress == "declined"
    shown = await portal.desk.one(TENANT, user, view.submission.id)
    assert shown.submission.decline_reason == "We do not serve this area."
    with pytest.raises(ValidationError):
        await portal.staff.decline(TENANT, USER, view.submission.id, "again")


def test_where_a_registration_stands_comes_from_intake() -> None:
    sent = Submission(uuid4(), TENANT, "R-1", uuid4(), HOSPITAL, PATIENT, NOW)
    assert progress_of(sent, []) == "received"
    handed = replace(sent, status="handed_over", case_ids=(uuid4(), uuid4()))
    assert progress_of(handed, [CaseState("needs_person"), CaseState("closed")]) == "in_review"
    assert progress_of(handed, [CaseState("done"), CaseState("closed")]) == "accepted"
    assert progress_of(handed, [CaseState("closed"), CaseState("closed")]) == "closed"


# ---- into Intake ---------------------------------------------------------------------------


class Editor:
    """Joins files as the page tools do; a file it cannot open is refused."""

    def __init__(self) -> None:
        self.joined: list[str] = []

    def append(
        self, data: bytes, content_type: str, *, other: bytes, other_type: str
    ) -> EditedDocument:
        if other.startswith(b"BAD"):
            raise DocumentReadError("cannot open")
        self.joined.append(other_type)
        return EditedDocument(data + b"|" + other, "application/pdf", 2)


def _handover(world: World, portal: Portal, editor: Editor | None) -> ReferralHandover:
    return ReferralHandover(
        portal.store,
        world.engine,
        world.store,
        portal.files,
        Facilities(),
        Branches(),
        Organizations(),
        sheets=None if editor is None else ReferralSheetPrinter(),
        editor=editor,
        now=portal.clock,
    )


async def _sent(portal: Portal, files: list[tuple[bytes, str]]) -> Submission:
    _, user = await portal.signed_in()
    sent = Submission(uuid4(), TENANT, "R-TEST0001", user.id, HOSPITAL, PATIENT, NOW)
    kept: list[SubmissionFile] = []
    for data, kind in files:
        key = f"intake/{TENANT}/referrals/{sent.id}/{len(kept)}"
        await portal.files.put(key=key, data=data, content_type=kind)
        kept.append(
            SubmissionFile(uuid4(), TENANT, sent.id, "order", kind, len(data), "x", key, NOW, "a")
        )
    sent = replace(sent, files=tuple(kept))
    await portal.store.add_submission(sent)
    return sent


async def test_a_registration_goes_to_intake_and_a_person_confirms_the_patient() -> None:
    world, portal = World(), Portal()
    sent = await _sent(portal, [(CPAP_FAX.encode(), "text/plain")])
    handed = await _handover(world, portal, None).hand_over(TENANT)
    assert handed == 1
    kept = portal.store.sent[sent.id]
    assert kept.status == "handed_over" and len(kept.fax_ids) == 2 and kept.case_ids
    faxes = [world.store.faxes[fax_id] for fax_id in kept.fax_ids]
    assert {fax.sender for fax in faxes} == {
        "Referral portal: Jamie Navigator, Sample General Hospital"
    }
    assert all(fax.subject == "Referral R-TEST0001" for fax in faxes)
    for case_id in kept.case_ids:
        case = world.store.cases[case_id]
        assert {REFERRAL_MARK, CONFIRM_PATIENT, f"referral:{sent.id}"} <= case.marks
        # Code never creates or links the patient by itself.
        assert case.patient_id is None
    order = next(
        world.store.cases[c]
        for c in kept.case_ids
        if world.store.cases[c].reason == "which_patient"
    )
    item = world.open_item(order)
    assert item.detail == CONFIRM_PATIENT_TEXT
    assert [choice.key for choice in item.choices] == ["new", "close"]
    await world.engine.resolve(TENANT, item.id, Resolution("new"), by=USER)
    assert world.store.cases[order.id].patient_id is not None
    # A second pass hands nothing over again.
    assert await _handover(world, portal, None).hand_over(TENANT) == 0


async def test_an_exact_match_is_offered_not_linked() -> None:
    world, portal = World(), Portal()
    first = await world.one()
    assert first.patient_id is not None
    sent = await _sent(portal, [(CPAP_FAX.encode(), "text/plain")])
    await _handover(world, portal, None).hand_over(TENANT)
    case = next(
        world.store.cases[c]
        for c in portal.store.sent[sent.id].case_ids
        if world.store.cases[c].reason == "which_patient"
    )
    item = world.open_item(case)
    assert [choice.key for choice in item.choices] == [str(first.patient_id), "new", "close"]
    await world.engine.resolve(TENANT, item.id, Resolution(str(first.patient_id)), by=USER)
    assert world.store.cases[case.id].patient_id == first.patient_id


async def test_the_page_tools_make_one_packet_and_a_file_they_cannot_open_goes_apart() -> None:
    world, portal = World(), Portal()
    editor = Editor()
    sent = await _sent(portal, [(PDF, "application/pdf"), (b"BAD file", "image/png")])
    await _handover(world, portal, editor).hand_over(TENANT)
    kept = portal.store.sent[sent.id]
    assert editor.joined == ["application/pdf"]
    assert len(kept.fax_ids) == 2
    packet = world.store.faxes[kept.fax_ids[0]]
    assert packet.content_type == "application/pdf"
