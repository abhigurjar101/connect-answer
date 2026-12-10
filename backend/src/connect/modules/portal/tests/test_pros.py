"""The doctor and facility portal with its records in memory: sign-in by code (the same
answer whether or not anything matched, a switched-off member), the signing PIN (first
choice, wrong PIN lock, reset by code), signing and declining papers, a doctor's orders,
patients and documents, a facility's shared orders, its zip and a result sent back, the
office's members, papers sent to sign and shares, a doctor's asked-for change, and the
"My organizations" index (off by default). All people are invented."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import DocumentView, FileView
from connect.modules.portal.application.pro_ports import (
    ComplianceView,
    DoctorView,
    OtherOrganization,
    PlaceView,
    ProItem,
    ProOrder,
    ProPaper,
    ProPatient,
    Raised,
    Signed,
)
from connect.modules.portal.application.pros import KeptRefusal, ProPortal, ProSignIn, ProStaff
from connect.modules.portal.domain.pros import (
    PIN_LOCKED,
    PIN_WRONG,
    Activity,
    Member,
    ProChallenge,
    ProfileRequest,
    ProKind,
    ProRequestStatus,
    ProSession,
    ProSettings,
    Share,
    SignRequest,
    SignStatus,
    clean_pin,
    directory_key,
    pin_hash,
    pin_matches,
)
from connect.modules.portal.domain.sign_in import SENT
from connect.modules.portal.tests.fakes import MemoryLinks, MemoryPortal
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER_TENANT = UUID("11111111-1111-4111-8111-111111111112")
STAFF = UUID("33333333-3333-4333-8333-333333333333")
DOCTOR = UUID("66666666-6666-4666-8666-666666666661")
LAB = UUID("66666666-6666-4666-8666-666666666662")
PATIENT = UUID("55555555-5555-4555-8555-555555555551")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
OTHER_ORDER = UUID("77777777-7777-4777-8777-777777777772")
PAPER = UUID("88888888-8888-4888-8888-888888888881")
DRAFT = UUID("99999999-9999-4999-8999-999999999991")
RESULT_DOC = UUID("99999999-9999-4999-8999-999999999992")
NPI = "1234567893"
START = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
CALLER = "203.0.113.9"
DOC_EMAIL = "dr.example@clinic.test"
LAB_PHONE = "5125550142"


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def move(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class MemoryPro(MemoryPortal):
    def __init__(self) -> None:
        super().__init__()
        self.members_: dict[UUID, Member] = {}
        self.pro_challenges: dict[UUID, ProChallenge] = {}
        self.pro_sessions: dict[UUID, ProSession] = {}
        self.signs: dict[UUID, SignRequest] = {}
        self.shares_: dict[UUID, Share] = {}
        self.profiles: dict[UUID, ProfileRequest] = {}
        self.settings_: dict[UUID, ProSettings] = {}
        self.activities: list[Activity] = []

    async def add_member(self, member: Member) -> None:
        self.members_[member.id] = member

    async def save_member(self, member: Member) -> None:
        self.members_[member.id] = member

    async def get_member(self, tenant_id: UUID, member_id: UUID) -> Member | None:
        found = self.members_.get(member_id)
        return found if found and found.tenant_id == tenant_id else None

    async def members_by_address(self, tenant_id: UUID, kind: str, lookup: bytes) -> list[Member]:
        found: list[Member] = []
        for m in self.members_.values():
            value = m.mobile if kind == "text" else m.email
            if value and await self.fingerprint(tenant_id, kind, value) == lookup:
                found.append(m)
        return found

    async def members(
        self,
        tenant_id: UUID,
        *,
        kind: ProKind | None,
        directory_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Member], int]:
        found = [
            m
            for m in self.members_.values()
            if m.tenant_id == tenant_id
            and (kind is None or m.kind == kind)
            and (directory_id is None or m.directory_id == directory_id)
        ]
        return found[offset : offset + limit], len(found)

    async def add_challenge(self, challenge: ProChallenge) -> None:  # type: ignore[override]
        self.pro_challenges[challenge.id] = challenge

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> ProChallenge | None:  # type: ignore[override]
        return self.pro_challenges.get(challenge_id)

    async def save_challenge(self, challenge: ProChallenge) -> None:  # type: ignore[override]
        self.pro_challenges[challenge.id] = challenge

    async def add_session(self, session: ProSession) -> None:  # type: ignore[override]
        self.pro_sessions[session.id] = session

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> ProSession | None:  # type: ignore[override]
        return next((s for s in self.pro_sessions.values() if s.token_hash == token_hash), None)

    async def save_session(self, session: ProSession) -> None:  # type: ignore[override]
        self.pro_sessions[session.id] = session

    async def add_sign_request(self, request: SignRequest) -> None:
        self.signs[request.id] = request

    async def save_sign_request(self, request: SignRequest) -> None:
        self.signs[request.id] = request

    async def get_sign_request(self, tenant_id: UUID, request_id: UUID) -> SignRequest | None:
        return self.signs.get(request_id)

    async def sign_requests(
        self,
        tenant_id: UUID,
        *,
        doctor_id: UUID | None = None,
        order_id: UUID | None = None,
        statuses: Sequence[SignStatus] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[SignRequest], int]:
        found = [
            r
            for r in self.signs.values()
            if (doctor_id is None or r.doctor_id == doctor_id)
            and (order_id is None or r.order_id == order_id)
            and (not statuses or r.status in statuses)
        ]
        return found[offset : offset + limit], len(found)

    async def add_share(self, share: Share) -> None:
        self.shares_[share.id] = share

    async def save_share(self, share: Share) -> None:
        self.shares_[share.id] = share

    async def get_share(self, tenant_id: UUID, share_id: UUID) -> Share | None:
        return self.shares_.get(share_id)

    async def shares(
        self,
        tenant_id: UUID,
        *,
        place_id: UUID | None = None,
        order_id: UUID | None = None,
        live_only: bool = True,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[Share], int]:
        found = [
            s
            for s in self.shares_.values()
            if (place_id is None or s.place_id == place_id)
            and (order_id is None or s.order_id == order_id)
            and (not live_only or s.live)
        ]
        return found[offset : offset + limit], len(found)

    async def add_profile_request(self, request: ProfileRequest) -> None:
        self.profiles[request.id] = request

    async def save_profile_request(self, request: ProfileRequest) -> None:
        self.profiles[request.id] = request

    async def get_profile_request(self, tenant_id: UUID, request_id: UUID) -> ProfileRequest | None:
        return self.profiles.get(request_id)

    async def profile_requests(
        self,
        tenant_id: UUID,
        *,
        member_id: UUID | None,
        status: ProRequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[list[ProfileRequest], int]:
        found = [
            r
            for r in self.profiles.values()
            if (member_id is None or r.member_id == member_id)
            and (status is None or r.status == status)
        ]
        return found[offset : offset + limit], len(found)

    async def pro_settings(self, tenant_id: UUID) -> ProSettings:
        return self.settings_.get(tenant_id, ProSettings(tenant_id))

    async def save_pro_settings(self, settings: ProSettings) -> None:
        self.settings_[settings.tenant_id] = settings

    async def add_activity(self, activity: Activity) -> None:
        self.activities.append(activity)

    async def activity(self, tenant_id: UUID, member_id: UUID, limit: int) -> list[Activity]:
        return [a for a in self.activities if a.member_id == member_id][:limit]


def _order(order_id: UUID, status: str = "open", number: str = "O-1001") -> ProOrder:
    return ProOrder(
        id=order_id,
        number=number,
        status=status,
        status_label=status.title(),
        created_on=date(2026, 11, 30),
        contact_id=PATIENT,
        patient_name="Avery Sample",
        patient_dob="1970-01-02",
        prescriber_npi=NPI,
        items=(ProItem("E0601", "CPAP device", 1),),
    )


class Records:
    def __init__(self) -> None:
        self.orders = {ORDER: _order(ORDER), OTHER_ORDER: _order(OTHER_ORDER, "done", "O-1002")}
        self.paper_state = "requested"
        self.asked: list[tuple[UUID, UUID]] = []
        self.signed: list[UUID] = []
        self.results: list[tuple[UUID, str]] = []
        self.profiles: list[Mapping[str, str]] = []
        self.docs = {
            DRAFT: DocumentView(DRAFT, "Written order", "RX", START, "application/pdf", "O-1001"),
            RESULT_DOC: DocumentView(
                RESULT_DOC, "Sleep study", "SLEEP", START, "application/pdf", "O-1001"
            ),
        }

    async def doctor(self, tenant_id: UUID, person_id: UUID) -> DoctorView | None:
        if person_id != DOCTOR:
            return None
        return DoctorView(DOCTOR, "Jamie", "Example", credential="MD", npi=NPI, phone="5125550100")

    async def place(self, tenant_id: UUID, place_id: UUID) -> PlaceView | None:
        return PlaceView(LAB, "Sample Sleep Lab") if place_id == LAB else None

    async def organization_name(self, tenant_id: UUID) -> tuple[str, str]:
        return "Sample Medical Supply", "5125550199"

    async def paper(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> ProPaper | None:
        if paper_id != PAPER:
            return None
        return ProPaper(
            PAPER,
            order_id,
            "O-1001",
            "RX",
            "Written order",
            self.paper_state,
            self.paper_state.title(),
            PATIENT,
            "Avery Sample",
            "1970-01-02",
        )

    async def papers(self, tenant_id: UUID, order_id: UUID) -> list[ProPaper]:
        found = await self.paper(tenant_id, order_id, PAPER)
        return [found] if found and order_id == ORDER else []

    async def ask_paper(
        self, tenant_id: UUID, by: UUID, order_id: UUID, paper_id: UUID, doctor_id: UUID
    ) -> None:
        self.asked.append((paper_id, doctor_id))

    async def sign_paper(
        self,
        tenant_id: UUID,
        request: SignRequest,
        *,
        signer: str,
        npi: str,
        signed_at: datetime,
        by: UUID,
    ) -> Signed:
        assert npi == NPI and "Jamie" in signer
        self.signed.append(request.paper_id)
        self.paper_state = "valid"
        return Signed(uuid4())

    async def order(self, tenant_id: UUID, order_id: UUID) -> ProOrder | None:
        return self.orders.get(order_id)

    async def orders_by_npi(self, tenant_id: UUID, npi: str) -> list[ProOrder]:
        return list(self.orders.values()) if npi == NPI else []

    async def order_number(self, tenant_id: UUID, number: str) -> ProOrder | None:
        return next((o for o in self.orders.values() if o.number == number), None)

    async def documents(
        self, tenant_id: UUID, order_ids: Sequence[UUID], kinds: Sequence[str]
    ) -> list[DocumentView]:
        if ORDER not in order_ids:
            return []
        return [d for d in self.docs.values() if not kinds or d.kind in kinds]

    async def order_documents_all(self, tenant_id: UUID, order_id: UUID) -> list[DocumentView]:
        return list(self.docs.values()) if order_id == ORDER else []

    async def open_document(self, tenant_id: UUID, document_id: UUID) -> FileView | None:
        found = self.docs.get(document_id)
        return FileView(found.title, "application/pdf", b"%PDF-1.4 sample") if found else None

    async def patient(self, tenant_id: UUID, contact_id: UUID) -> ProPatient | None:
        return ProPatient(PATIENT, "Avery Sample", "1970-01-02") if contact_id == PATIENT else None

    async def compliance(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> list[ComplianceView]:
        return (
            [
                ComplianceView(
                    uuid4(),
                    PATIENT,
                    ORDER,
                    "E0601",
                    "CPAP device",
                    date(2026, 11, 1),
                    "met",
                    "Met",
                    21,
                    21,
                )
            ]
            if ORDER in order_ids
            else []
        )

    async def add_result(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        kind: str,
        title: str,
        data: bytes,
        content_type: str,
        by: UUID,
    ) -> UUID:
        self.results.append((order_id, kind))
        return uuid4()

    async def apply_profile(
        self, tenant_id: UUID, by: UUID, doctor_id: UUID, values: Mapping[str, str]
    ) -> None:
        self.profiles.append(values)

    async def document_kinds(self, tenant_id: UUID) -> list[tuple[str, str]]:
        return [("RX", "Prescription"), ("SLEEP", "Sleep study"), ("RES", "Result")]


class Sent:
    def __init__(self) -> None:
        self.codes: list[tuple[UUID, str, str]] = []
        self.invites: list[str] = []

    async def send_code(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        code: str,
        challenge_id: UUID,
        attempt: int,
    ) -> bool:
        self.codes.append((member_id, address, code))
        return True

    async def send_invite(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        url: str,
        link_id: UUID,
        by: UUID,
        days: int,
    ) -> bool:
        self.invites.append(url)
        return True


class Items:
    def __init__(self) -> None:
        self.raised: list[Raised] = []
        self.settled: list[UUID] = []

    async def raise_item(self, tenant_id: UUID, raised: Raised) -> UUID:
        self.raised.append(raised)
        return uuid4()

    async def settle(self, tenant_id: UUID, item_id: UUID, by: UUID, resolution: str) -> None:
        self.settled.append(item_id)


class Index:
    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled
        self.rows: list[tuple[UUID, str]] = [(OTHER_TENANT, "")]

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def note(self, tenant_id: UUID, key: str) -> None:
        self.rows.append((tenant_id, key))
        self.rows = [(t, key) for t, _ in self.rows]

    async def find(self, key: str) -> list[OtherOrganization]:
        return [OtherOrganization(t, "Other Supply") for t, k in self.rows if k == key]


class Rig:
    def __init__(self, *, index: bool = False) -> None:
        self.clock = Clock()
        self.store = MemoryPro()
        self.links = SecureLinkService(MemoryLinks(), now=self.clock)
        self.records = Records()
        self.sent = Sent()
        self.items = Items()
        self.index = Index(index)
        self.sign_in = ProSignIn(
            self.store, self.sent, self.links, index=self.index, now=self.clock
        )
        self.portal = ProPortal(
            self.store, self.records, self.items, self.sign_in, actor=lambda m: m, now=self.clock
        )
        self.staff = ProStaff(
            self.store,
            self.links,
            self.records,
            self.sent,
            self.items,
            portal_url=lambda t: f"https://example.test/p/pro/{t}",
            now=self.clock,
        )

    async def doctor(self) -> Member:
        view = await self.staff.add(
            TENANT,
            STAFF,
            kind="doctor",
            directory_id=DOCTOR,
            name="",
            email=DOC_EMAIL,
            mobile="",
        )
        return view.member

    async def lab(self) -> Member:
        view = await self.staff.add(
            TENANT,
            STAFF,
            kind="facility",
            directory_id=LAB,
            name="Robin Tech",
            email="",
            mobile=LAB_PHONE,
        )
        return view.member

    async def signed_in(self, kind: str, address: str) -> tuple[ProSession, Member]:
        self.last_token = ""
        started = await self.sign_in.start(
            TENANT, kind=kind, address=address, captcha="", caller=CALLER
        )
        code = self.sent.codes[-1][2]
        done = await self.sign_in.verify(TENANT, started.challenge_id, code=code, caller=CALLER)
        self.last_token = done.token
        return done.session, done.member


async def test_the_answer_is_the_same_and_a_code_goes_only_to_a_member() -> None:
    rig = Rig()
    await rig.doctor()
    stranger = await rig.sign_in.start(
        TENANT, kind="email", address="nobody@clinic.test", captcha="", caller=CALLER
    )
    known = await rig.sign_in.start(
        TENANT, kind="email", address=DOC_EMAIL, captcha="", caller=CALLER
    )
    assert stranger.message == known.message == SENT
    assert len(rig.sent.codes) == 1
    with pytest.raises(ValidationError):
        await rig.sign_in.verify(TENANT, stranger.challenge_id, code="000000", caller=CALLER)


async def test_a_switched_off_member_gets_no_code_and_loses_the_session() -> None:
    rig = Rig()
    member = await rig.doctor()
    await rig.signed_in("email", DOC_EMAIL)
    token = rig.last_token
    assert (await rig.sign_in.session(TENANT, token))[1].id == member.id
    await rig.staff.change(
        TENANT, STAFF, member.id, name=member.name, email=DOC_EMAIL, mobile="", enabled=False
    )
    await rig.sign_in.start(TENANT, kind="email", address=DOC_EMAIL, captcha="", caller=CALLER)
    assert len(rig.sent.codes) == 1
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, token)
    with pytest.raises(UnauthorizedError):
        await rig.sign_in.session(TENANT, "not-the-token")


async def test_the_pin_is_chosen_checked_and_locks_after_five_wrong() -> None:
    rig = Rig()
    await rig.doctor()
    _, member = await rig.signed_in("email", DOC_EMAIL)
    with pytest.raises(ValidationError):
        await rig.sign_in.set_pin(member, "111111")
    member = await rig.sign_in.set_pin(member, "482915")
    assert member.has_pin and pin_matches("482915", member.pin_hash)
    with pytest.raises(ConflictError):
        await rig.sign_in.set_pin(member, "593021")
    for _ in range(4):
        with pytest.raises(KeptRefusal, match=PIN_WRONG):
            member = rig.store.members_[member.id]
            await rig.sign_in.check_pin(member, "000001")
    with pytest.raises(KeptRefusal, match=PIN_LOCKED):
        await rig.sign_in.check_pin(rig.store.members_[member.id], "000001")
    with pytest.raises(ConflictError):
        await rig.sign_in.check_pin(rig.store.members_[member.id], "482915")
    rig.clock.move(minutes=31)
    assert (await rig.sign_in.check_pin(rig.store.members_[member.id], "482915")).has_pin


async def test_a_forgotten_pin_is_reset_with_a_code() -> None:
    rig = Rig()
    await rig.doctor()
    _, member = await rig.signed_in("email", DOC_EMAIL)
    member = await rig.sign_in.set_pin(member, "482915")
    rig.clock.move(minutes=2)
    started = await rig.sign_in.start_pin_reset(member, channel="email", caller=CALLER)
    code = rig.sent.codes[-1][2]
    with pytest.raises(NotFoundError):
        await rig.sign_in.verify(TENANT, started.challenge_id, code=code, caller=CALLER)
    changed = await rig.sign_in.reset_pin(
        member, started.challenge_id, code=code, pin="730264", caller=CALLER
    )
    assert pin_matches("730264", changed.pin_hash)


async def test_staff_send_a_paper_and_the_doctor_signs_it_with_the_pin() -> None:
    rig = Rig()
    await rig.doctor()
    sent = await rig.staff.send_for_signature(
        TENANT,
        STAFF,
        order_id=ORDER,
        paper_id=PAPER,
        doctor_id=DOCTOR,
        document_id=DRAFT,
        note="Please sign",
    )
    assert rig.records.asked == [(PAPER, DOCTOR)]
    with pytest.raises(ConflictError):
        await rig.staff.send_for_signature(
            TENANT,
            STAFF,
            order_id=ORDER,
            paper_id=PAPER,
            doctor_id=DOCTOR,
            document_id=DRAFT,
            note="",
        )
    _, member = await rig.signed_in("email", DOC_EMAIL)
    waiting = await rig.portal.to_sign(member)
    assert [w.request.id for w in waiting] == [sent.id]
    assert (await rig.portal.draft(member, sent.id)).data.startswith(b"%PDF")
    with pytest.raises(ConflictError):
        await rig.portal.sign(member, [sent.id], "482915")
    member = await rig.sign_in.set_pin(member, "482915")
    with pytest.raises(KeptRefusal):
        await rig.portal.sign(member, [sent.id], "999990")
    done = await rig.portal.sign(rig.store.members_[member.id], [sent.id], "482915")
    assert done == [sent.id] and rig.records.signed == [PAPER]
    assert rig.store.signs[sent.id].status == "signed"
    assert (await rig.portal.home(rig.store.members_[member.id])).to_sign == 0


async def test_a_doctor_declines_and_a_person_is_told() -> None:
    rig = Rig()
    await rig.doctor()
    sent = await rig.staff.send_for_signature(
        TENANT,
        STAFF,
        order_id=ORDER,
        paper_id=PAPER,
        doctor_id=DOCTOR,
        document_id=DRAFT,
        note="",
    )
    _, member = await rig.signed_in("email", DOC_EMAIL)
    with pytest.raises(ValidationError):
        await rig.portal.decline(member, sent.id, " ")
    declined = await rig.portal.decline(member, sent.id, "Not my patient")
    assert declined.status == "declined" and rig.items.raised[-1].record_id == sent.id
    withdrawn = await rig.staff.withdraw_signature(TENANT, STAFF, sent.id, "")
    assert withdrawn.status == "withdrawn" and rig.items.settled


async def test_a_doctor_sees_their_orders_patients_compliance_and_chosen_documents() -> None:
    rig = Rig()
    await rig.doctor()
    _, member = await rig.signed_in("email", DOC_EMAIL)
    assert [o.id for o in await rig.portal.orders(member, open_only=True)] == [ORDER]
    assert len(await rig.portal.orders(member)) == 2
    patients = await rig.portal.patients(member, "avery")
    assert [p.contact_id for p in patients] == [PATIENT]
    _, orders, papers, devices = await rig.portal.patient(member, PATIENT)
    assert orders and papers and devices[0].status == "met"
    with pytest.raises(NotFoundError):
        await rig.portal.patient(member, uuid4())
    assert await rig.portal.doctor_documents(member) == []
    await rig.staff.save_settings(
        TENANT, STAFF, doctor_document_kinds=["SLEEP"], facility_document_kinds=[], result_kind=""
    )
    shown = await rig.portal.doctor_documents(member)
    assert [d.id for d in shown] == [RESULT_DOC]
    with pytest.raises(NotFoundError):
        await rig.portal.download(member, DRAFT)
    with pytest.raises(PermissionDeniedError):
        await rig.portal.shared_orders(member)


async def test_a_facility_sees_only_shared_orders_downloads_a_zip_and_sends_a_result() -> None:
    rig = Rig()
    await rig.lab()
    _, member = await rig.signed_in("text", LAB_PHONE)
    assert await rig.portal.shared_orders(member) == []
    share = await rig.staff.share(TENANT, STAFF, order_id=ORDER, place_id=LAB, note="Study")
    assert (await rig.staff.share(TENANT, STAFF, order_id=ORDER, place_id=LAB, note="")).id == (
        share.id
    )
    assert [o.id for _, o in await rig.portal.shared_orders(member)] == [ORDER]
    with pytest.raises(NotFoundError):
        await rig.portal.download_all(member, ORDER)
    await rig.staff.save_settings(
        TENANT,
        STAFF,
        doctor_document_kinds=[],
        facility_document_kinds=["RX"],
        result_kind="RES",
    )
    archive = zipfile.ZipFile(io.BytesIO(await rig.portal.download_all(member, ORDER)))
    assert archive.namelist() == ["Written order.pdf"]
    with pytest.raises(ValidationError):
        await rig.portal.send_result(
            member, ORDER, title="Study", data=b"x", content_type="text/html"
        )
    await rig.portal.send_result(
        member, ORDER, title="Study", data=b"%PDF", content_type="application/pdf"
    )
    assert rig.records.results == [(ORDER, "RES")] and rig.items.raised
    await rig.staff.unshare(TENANT, STAFF, share.id)
    with pytest.raises(NotFoundError):
        await rig.portal.facility_documents(member, ORDER)
    with pytest.raises(PermissionDeniedError):
        await rig.portal.to_sign(member)


async def test_members_need_a_reach_and_one_address_is_one_member() -> None:
    rig = Rig()
    await rig.doctor()
    with pytest.raises(ValidationError):
        await rig.staff.add(
            TENANT, STAFF, kind="facility", directory_id=LAB, name="Robin", email="", mobile=""
        )
    with pytest.raises(ConflictError):
        await rig.staff.add(
            TENANT,
            STAFF,
            kind="facility",
            directory_id=LAB,
            name="Robin",
            email=DOC_EMAIL,
            mobile="",
        )
    with pytest.raises(NotFoundError):
        await rig.staff.add(
            TENANT,
            STAFF,
            kind="doctor",
            directory_id=uuid4(),
            name="",
            email="a@b.test",
            mobile="",
        )


async def test_an_invitation_signs_in_without_typing_the_address() -> None:
    rig = Rig()
    member = await rig.doctor()
    await rig.staff.invite(TENANT, STAFF, member.id, channel="email", days=3)
    token = rig.sent.invites[-1].split("#t=")[1]
    started = await rig.sign_in.start_from_invite(TENANT, token=token, captcha="", caller=CALLER)
    code = rig.sent.codes[-1][2]
    done = await rig.sign_in.verify(TENANT, started.challenge_id, code=code, caller=CALLER)
    assert done.member.id == member.id


async def test_a_doctors_change_is_a_request_a_person_decides() -> None:
    rig = Rig()
    await rig.doctor()
    _, member = await rig.signed_in("email", DOC_EMAIL)
    asked = await rig.portal.ask_profile(member, {"fax": "(512) 555-0111"})
    assert asked.values == {"fax": "5125550111"} and rig.items.raised
    with pytest.raises(ValidationError):
        await rig.portal.ask_profile(member, {"npi": "1"})
    with pytest.raises(ValidationError):
        await rig.staff.decide_profile(TENANT, STAFF, asked.id, approve=False, reason="")
    done = await rig.staff.decide_profile(TENANT, STAFF, asked.id, approve=True, reason="")
    assert done.status == "approved" and rig.records.profiles == [{"fax": "5125550111"}]


async def test_my_organizations_is_off_by_default_and_needs_the_same_proven_address() -> None:
    off = Rig()
    await off.doctor()
    session, member = await off.signed_in("email", DOC_EMAIL)
    assert await off.sign_in.other_organizations(session, member) == []
    on = Rig(index=True)
    await on.doctor()
    session, member = await on.signed_in("email", DOC_EMAIL)
    assert session.directory_key == directory_key(NPI, "email", DOC_EMAIL)
    others = await on.sign_in.other_organizations(session, member)
    assert [o.tenant_id for o in others] == [OTHER_TENANT]


def test_pins_are_slow_hashes_and_simple_pins_are_refused() -> None:
    stored = pin_hash("482915")
    assert stored.startswith("scrypt$") and "482915" not in stored
    assert pin_matches("482915", stored) and not pin_matches("482916", stored)
    for weak in ("000000", "123456", "987654", "12345"):
        with pytest.raises(ValidationError):
            clean_pin(weak)
