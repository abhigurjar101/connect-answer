"""Claim files and the client's clearinghouse, with records in memory and the real X12
translator: a claim file made from released claims and sent only when a person says it was
uploaded, response files (277CA, 835) uploaded and run again without applying twice,
the organization's own clearinghouse choice, status requests, the missing-setup check and
reopening a closed deposit. All people, numbers and payers are invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.clearinghouse.fake import FakeClearinghouse
from connect.integrations.ports import (
    ClaimStatusAnswer,
    ClaimStatusRequest,
    Clearinghouse,
)
from connect.integrations.x12 import X12Translator
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.edi import EdiDetails, EdiHouses, EdiService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.edi import (
    BillingOptions,
    ClaimStatusRecord,
    ClearinghouseSetup,
    DepositReopening,
    EdiFileRecord,
    SetupFacts,
    clean_upload,
    setup_gaps,
)
from connect.modules.billing.domain.forms import ClaimFormFacts, Party, PayerForm
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.remittance import Deposit
from connect.modules.billing.domain.scrub import BranchIdentity
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownAuthorizations,
    KnownCoverage,
    KnownIdentities,
    KnownMedical,
    KnownOrders,
    KnownScrubRules,
    KnownSendingFacts,
    MemoryClaimStore,
    MemoryPricingStore,
    MemoryRemittanceStore,
    RaisedItems,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

X12 = X12Translator()
CONTACT = uuid4()
NPI = "1234567893"
TODAY = NOW.date()


class RemittanceRig:
    def __init__(self, *, house: FakeClearinghouse | None = None) -> None:
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.medical = KnownMedical()
        self.work = RaisedItems()
        self.claim_store = MemoryClaimStore()
        self.house = house or FakeClearinghouse()
        self.pricing = PricingService(
            MemoryPricingStore(), orders=self.orders, coverage=self.coverage, now=lambda: NOW
        )
        self.claims = ClaimService(
            self.claim_store,
            self.pricing,
            coverage=self.coverage,
            medical=self.medical,
            authorizations=KnownAuthorizations(),
            identities=KnownIdentities(
                BranchIdentity(uuid4(), "Main", NPI, True, "332B00000X", True, True)
            ),
            work=self.work,
            scrub_rules=KnownScrubRules(),
            electronic=True,
            now=lambda: NOW,
        )
        self.store = MemoryRemittanceStore()
        self.remittances = RemittanceService(
            self.store,
            self.claim_store,
            self.claims,
            clearinghouse=self.house,
            clearinghouse_name="fake",
            sending=KnownSendingFacts(),
            now=lambda: NOW,
        )

    async def claim(self, *, secondary: bool = False) -> tuple[UUID, UUID]:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        self.coverage.policies.append(
            PolicyFacts(uuid4(), CONTACT, "P", "PAYER1", True, member_id_given=True)
        )
        if secondary:
            self.coverage.policies.append(
                PolicyFacts(uuid4(), CONTACT, "S", "PAYER2", True, member_id_given=True)
            )
        item = OrderLine(uuid4(), "A7030")
        order = BillingOrder(
            uuid4(),
            TENANT,
            CONTACT,
            "ORD-1",
            "done",
            (item,),
            prescriber_name="Dr. Example",
            prescriber_npi=NPI,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        self.medical.diagnoses_by_order[order.id] = {item.id: ("G47.33",)}
        await self.claims.charge_order(TENANT, order.id, by=USER)
        claim = (await self.claims.create_claims(TENANT, order.id, by=USER))[0]
        assert (await self.claims.mark_ready(TENANT, USER, claim.id)).moved
        return order.id, claim.id


@dataclass
class MemoryEdiStore:
    setups: dict[UUID, ClearinghouseSetup] = field(default_factory=dict[UUID, ClearinghouseSetup])
    kept_options: dict[UUID, BillingOptions] = field(default_factory=dict[UUID, BillingOptions])
    records: dict[UUID, EdiFileRecord] = field(default_factory=dict[UUID, EdiFileRecord])
    contents: dict[UUID, str] = field(default_factory=dict[UUID, str])
    statuses: list[ClaimStatusRecord] = field(default_factory=list[ClaimStatusRecord])
    reopened: list[DepositReopening] = field(default_factory=list[DepositReopening])

    async def setup(self, tenant_id: UUID) -> ClearinghouseSetup | None:
        return self.setups.get(tenant_id)

    async def save_setup(self, setup: ClearinghouseSetup) -> None:
        self.setups[setup.tenant_id] = setup

    async def options(self, tenant_id: UUID) -> BillingOptions | None:
        return self.kept_options.get(tenant_id)

    async def save_options(self, options: BillingOptions) -> None:
        self.kept_options[options.tenant_id] = options

    async def add_file(self, record: EdiFileRecord, content: str) -> None:
        self.records[record.id] = record
        self.contents[record.id] = content

    async def save_file(self, record: EdiFileRecord) -> None:
        self.records[record.id] = record

    async def file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None:
        return self.records.get(file_id)

    async def lock_file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None:
        return self.records.get(file_id)

    async def content(self, tenant_id: UUID, file_id: UUID) -> str | None:
        return self.contents.get(file_id)

    async def received_named(self, tenant_id: UUID, clearinghouse: str, name: str) -> bool:
        return any(
            r.direction == "received" and r.clearinghouse == clearinghouse and r.name == name
            for r in self.records.values()
        )

    async def files(
        self,
        tenant_id: UUID,
        *,
        direction: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[EdiFileRecord], int]:
        found = [
            r
            for r in self.records.values()
            if (direction is None or r.direction == direction)
            and (status is None or r.status == status)
        ]
        return found[offset : offset + limit], len(found)

    async def claims_waiting_in_files(self, tenant_id: UUID) -> set[UUID]:
        return {
            c
            for r in self.records.values()
            if r.direction == "sent" and r.status == "ready"
            for c in r.claim_ids
        }

    async def add_claim_status(self, record: ClaimStatusRecord) -> None:
        self.statuses.append(record)

    async def claim_statuses(
        self, tenant_id: UUID, claim_id: UUID
    ) -> builtins.list[ClaimStatusRecord]:
        return [s for s in self.statuses if s.claim_id == claim_id]

    async def last_status_at(
        self, tenant_id: UUID, claim_ids: builtins.list[UUID]
    ) -> dict[UUID, datetime]:
        found: dict[UUID, datetime] = {}
        for s in self.statuses:
            if s.claim_id in claim_ids and (s.claim_id not in found or s.at > found[s.claim_id]):
                found[s.claim_id] = s.at
        return found

    async def add_reopening(self, reopening: DepositReopening) -> None:
        self.reopened.append(reopening)

    async def reopenings(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[DepositReopening]:
        return [r for r in self.reopened if r.deposit_id == deposit_id]


HOME = Party(
    name="SAMPLE, SAM",
    line1="1 Sample Lane",
    city="Testville",
    state="TX",
    zip="75001",
    birth_date=date(1970, 1, 1),
    sex="M",
)


@dataclass
class KnownFormFacts:
    patient: Party = HOME

    async def facts(self, tenant_id: UUID, claim: Claim) -> ClaimFormFacts:
        return ClaimFormFacts(
            patient=self.patient,
            insured=self.patient,
            payer=Party(name="SAMPLE HEALTH PLAN"),
            billing=Party(
                name="SYNTHETIC DME",
                line1="9 Example Road",
                city="Testville",
                state="TX",
                zip="750021234",
                phone="5555550100",
            ),
            member_id="SYN000111",
            tax_id="123456789",
        )


@dataclass
class KnownPayerForms:
    forms: dict[str, PayerForm] = field(default_factory=dict[str, PayerForm])

    async def payer_form(self, tenant_id: UUID, payer_id: str) -> PayerForm | None:
        return self.forms.get(payer_id)


@dataclass
class KnownRoles:
    roles: dict[UUID, str] = field(default_factory=dict[UUID, str])

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        return self.roles.get(user_id)


class StatusHouse(FakeClearinghouse):
    """The local fake, able to answer claim status requests."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[ClaimStatusRequest] = []

    def request_status(
        self, *, account: str, requests: Sequence[ClaimStatusRequest]
    ) -> Sequence[ClaimStatusAnswer]:
        self.asked.extend(requests)
        return [
            ClaimStatusAnswer(r.claim_number, "P1", "20", datetime(2026, 12, 3, tzinfo=UTC))
            for r in requests
        ]


class Rig:
    def __init__(
        self,
        *,
        houses: dict[str, Clearinghouse] | None = None,
        default: Clearinghouse | None = None,
    ) -> None:
        self.base = RemittanceRig()
        self.store = MemoryEdiStore()
        self.facts = KnownFormFacts()
        self.roles = KnownRoles()
        self.chooser = EdiHouses(
            self.store,
            houses or {},
            default_name="fake" if default is not None else "",
            default_house=default,
        )
        self.base.claims._chooser = self.chooser  # pyright: ignore[reportPrivateUsage]
        self.remittances = RemittanceService(
            self.base.store,
            self.base.claim_store,
            self.base.claims,
            sending=KnownSendingFacts(),
            chooser=self.chooser,
            details=EdiDetails(self.store, self.facts, KnownPayerForms()),
            now=lambda: NOW,
        )
        self.edi = EdiService(
            self.store,
            self.remittances,
            self.base.store,
            self.base.claim_store,
            self.base.claims,
            self.chooser,
            translator=X12,
            roles=self.roles,
            now=lambda: NOW,
        )
        self.remittances.keep_sent_files(self.edi.keep_sent)

    async def choose(self, choice: str, **more: object) -> None:
        setup = ClearinghouseSetup(
            tenant_id=TENANT,
            updated_at=NOW,
            clearinghouse=choice,  # type: ignore[arg-type]
            submitter_id="SUBMITTER01",
            submitter_name="SYNTHETIC DME",
            contact_name="SAM BILLER",
            contact_phone="5555550100",
            receiver_id="CLEARHOUSE",
            receiver_name="SAMPLE CLEARINGHOUSE",
            usage="test",
        )
        await self.edi.save_setup(TENANT, USER, replace(setup, **more))  # type: ignore[arg-type]

    async def released(self) -> UUID:
        _order, claim_id = await self.base.claim()
        await self.base.claims.submit(TENANT, USER, claim_id, how="electronic")
        return claim_id


def isa(control: int = 101) -> str:
    return (
        f"ISA*00*{' ' * 10}*00*{' ' * 10}*ZZ*{'CLEARHOUSE':<15}*ZZ*{'SUBMITTER01':<15}"
        f"*261201*1200*^*00501*{control:09d}*0*T*:"
    )


def wrap(kind: str, version: str, body: list[str], *, functional: str = "HC") -> str:
    segments = [
        isa(),
        f"GS*{functional}*CLEARHOUSE*SUBMITTER01*20261201*1200*101*X*{version}",
        f"ST*{kind}*0001*{version}",
        *body,
        f"SE*{len(body) + 2}*0001",
        "GE*1*101",
        "IEA*1*000000101",
    ]
    return "~\n".join(segments) + "~\n"


def ack_277ca(claim_number: str) -> str:
    return wrap(
        "277",
        "005010X214",
        [
            "BHT*0085*08*BATCH1*20261202*1200*TH",
            "HL*1**20*1",
            "NM1*AY*2*SAMPLE CLEARINGHOUSE*****46*CLEARHOUSE",
            "TRN*1*BATCH1",
            "DTP*050*D8*20261202",
            "HL*2*1*21*1",
            "NM1*41*2*SYNTHETIC DME*****46*SUBMITTER01",
            "TRN*2*42",
            "STC*A1:19:PR*20261202*WQ*4000",
            "HL*3*2*19*1",
            "NM1*85*2*SYNTHETIC DME*****XX*1234567893",
            "HL*4*3*PT",
            "NM1*QC*1*SAMPLE*SAM****MI*SYN000111",
            f"TRN*2*{claim_number}",
            "STC*A2:20:PR*20261202*WQ*4000",
            "REF*1K*PAYER-1001",
            "DTP*472*D8*20261101",
        ],
    )


def remit_835(claim_number: str, day: date) -> str:
    return wrap(
        "835",
        "005010X221A1",
        [
            "BPR*I*25.6*C*ACH*CCP*01*999999999*DA*123456*1512345678**01*888888888*DA*654321*20261205",
            "TRN*1*EFT-7788*1512345678",
            "N1*PR*SAMPLE HEALTH PLAN",
            "REF*2U*PAYER1",
            "N1*PE*SYNTHETIC DME*XX*1234567893",
            "LX*1",
            f"CLP*{claim_number}*1*40*25.6*6.4*12*PAYER-1001*12*1",
            "SVC*HC:A7030*40*25.6**1",
            f"DTM*472*{day.strftime('%Y%m%d')}",
            "CAS*CO*45*8",
            "CAS*PR*2*6.4",
        ],
        functional="HP",
    )


async def test_a_claim_file_is_sent_only_when_a_person_says_it_was_uploaded() -> None:
    rig = Rig()
    await rig.choose("files")
    claim_id = await rig.released()
    assert await rig.remittances.send_released(TENANT) == 0, "a person sends claim files"
    made = await rig.edi.make_claim_files(TENANT, USER)
    (record,) = made.files
    assert (record.kind, record.status, record.claim_ids) == ("837P", "ready", (claim_id,))
    content = rig.store.contents[record.id]
    assert content.startswith("ISA") and "SUBMITTER01" in content
    readout = X12.read(content)
    assert (readout.kind, readout.claims, readout.problems) == ("837P", 1, ())
    waiting = await rig.base.claims.view(TENANT, claim_id)
    assert waiting.claim.status == "ready", "not sent until the person uploads it"
    again = await rig.edi.make_claim_files(TENANT, USER)
    assert again.files == () and "waiting to be uploaded" in again.skipped[0]
    uploaded = await rig.edi.mark_uploaded(TENANT, USER, record.id)
    assert uploaded.status == "uploaded" and uploaded.batch_id is not None
    sent = await rig.base.claims.view(TENANT, claim_id)
    assert sent.claim.status == "submitted"
    assert rig.base.store.batches_kept[-1].clearinghouse == "files"
    with pytest.raises(ConflictError):
        await rig.edi.mark_uploaded(TENANT, USER, record.id)


async def test_a_withdrawn_claim_file_frees_its_claims() -> None:
    rig = Rig()
    await rig.choose("files")
    await rig.released()
    (first,) = (await rig.edi.make_claim_files(TENANT, USER)).files
    await rig.edi.withdraw(TENANT, USER, first.id)
    (second,) = (await rig.edi.make_claim_files(TENANT, USER)).files
    assert second.id != first.id


async def test_a_claim_with_missing_details_is_left_out_with_why() -> None:
    rig = Rig()
    await rig.choose("files")
    rig.facts.patient = Party(name="SAMPLE, SAM")
    await rig.released()
    made = await rig.edi.make_claim_files(TENANT, USER)
    assert made.files == ()
    assert "birth date" in made.skipped[0] and "address" in made.skipped[0]


async def test_claim_files_need_the_setup() -> None:
    rig = Rig()
    with pytest.raises(ConflictError):
        await rig.edi.make_claim_files(TENANT, USER)
    await rig.choose("files", submitter_id="")
    with pytest.raises(ValidationError):
        await rig.edi.make_claim_files(TENANT, USER)


async def test_response_files_uploaded_by_hand_are_applied_once() -> None:
    rig = Rig()
    await rig.choose("files")
    claim_id = await rig.released()
    (record,) = (await rig.edi.make_claim_files(TENANT, USER)).files
    await rig.edi.mark_uploaded(TENANT, USER, record.id)
    claim = (await rig.base.claims.view(TENANT, claim_id)).claim
    ack = await rig.edi.upload(TENANT, USER, "ack.277", ack_277ca(claim.number).encode())
    assert ack.status == "processed" and ack.kind == "277CA"
    accepted = await rig.base.claims.view(TENANT, claim_id)
    assert accepted.claim.status == "accepted"
    assert accepted.claim.payer_claim_number == "PAYER-1001"
    acks = len(rig.base.store.acks_kept)
    statuses = len(rig.store.statuses)
    again = await rig.edi.run_again(TENANT, USER, ack.id)
    assert again.status == "processed"
    assert len(rig.base.store.acks_kept) == acks and len(rig.store.statuses) == statuses
    lines = await rig.base.claim_store.lines(TENANT, claim_id)
    remit = await rig.edi.upload(
        TENANT, USER, "era.835", remit_835(claim.number, lines[0].service_from).encode()
    )
    assert remit.status == "processed" and "1 remittances, 1 posted" in remit.summary
    paid = await rig.base.claims.view(TENANT, claim_id)
    assert paid.claim.status == "paid"
    rerun = await rig.edi.run_again(TENANT, USER, remit.id)
    assert "0 posted" in rerun.summary


async def test_an_upload_that_is_not_x12_is_refused() -> None:
    with pytest.raises(ValidationError):
        clean_upload("x.txt", b"hello")
    with pytest.raises(ValidationError):
        clean_upload("x.txt", b"")


async def test_an_organization_without_a_clearinghouse_sends_nothing() -> None:
    house = FakeClearinghouse()
    rig = Rig(houses={"fake": house}, default=house)
    claim_id = await rig.released()
    await rig.choose("none")
    assert await rig.remittances.send_released(TENANT) == 0
    await rig.choose("fake")
    assert await rig.remittances.send_released(TENANT) == 1
    sent = await rig.base.claims.view(TENANT, claim_id)
    assert sent.claim.status == "submitted"


async def test_status_requests_only_when_turned_on_and_due() -> None:
    house = StatusHouse()
    rig = Rig(houses={"fake": house})
    await rig.choose("fake")
    claim_id = await rig.released()
    assert await rig.remittances.send_released(TENANT) == 1
    claim = await rig.base.claim_store.get_claim(TENANT, claim_id)
    assert claim is not None
    rig.base.claim_store.claims_by_id[claim_id] = replace(
        claim, submitted_at=NOW - timedelta(days=40)
    )
    assert await rig.edi.request_statuses(TENANT) == 0, "off until turned on"
    await rig.choose("fake", status_requests=True, status_after_days=30)
    assert await rig.edi.request_statuses(TENANT) == 1
    (asked,) = house.asked
    assert asked.member_id and asked.subscriber.last_name == "SAMPLE"
    (kept,) = await rig.edi.claim_statuses(TENANT, claim_id)
    assert (kept.category, kept.source, kept.label) == ("P1", "request", "Pending: in process")
    assert await rig.edi.request_statuses(TENANT) == 0, "asked again only after the wait"


async def test_reopening_a_closed_deposit_is_off_by_default_and_for_owners() -> None:
    rig = Rig()
    deposit = Deposit(
        id=uuid4(),
        tenant_id=TENANT,
        number="DEP-000001",
        deposited_on=NOW.date(),
        status="closed",
        created_at=NOW,
        closed_at=NOW,
        closed_by=USER,
    )
    await rig.base.store.add_deposit(deposit)
    with pytest.raises(ConflictError):
        await rig.edi.reopen_deposit(TENANT, USER, deposit.id, "keyed the wrong check")
    await rig.edi.save_options(
        TENANT, USER, BillingOptions(tenant_id=TENANT, updated_at=NOW, deposit_reopen=True)
    )
    rig.roles.roles[USER] = "member"
    with pytest.raises(PermissionDeniedError):
        await rig.edi.reopen_deposit(TENANT, USER, deposit.id, "keyed the wrong check")
    rig.roles.roles[USER] = "owner"
    with pytest.raises(ValidationError):
        await rig.edi.reopen_deposit(TENANT, USER, deposit.id, "  ")
    opened = await rig.edi.reopen_deposit(TENANT, USER, deposit.id, "keyed the wrong check")
    assert (opened.status, opened.closed_at) == ("open", None)
    (kept,) = await rig.edi.reopenings(TENANT, deposit.id)
    assert kept.reason == "keyed the wrong check" and kept.by_user == USER
    with pytest.raises(ConflictError):
        await rig.edi.reopen_deposit(TENANT, USER, deposit.id, "again")


def test_the_missing_setup_check() -> None:
    gaps = setup_gaps(
        SetupFacts(
            branch_npi=False,
            branch_tax_id=True,
            branch_address=True,
            default_schedule=False,
            payer_schedules_missing=("Sample Health Plan",),
            clearinghouse="files",
            environment_connected=True,
            submitter_id=False,
            files_receiver=False,
        )
    )
    assert [g.key for g in gaps] == [
        "npi",
        "schedule",
        "payer:Sample Health Plan",
        "submitter",
        "receiver",
    ]
    assert setup_gaps(SetupFacts(True, True, True, True, environment_connected=True)) == []


async def test_the_setup_screen_lists_what_is_connected() -> None:
    house = FakeClearinghouse()
    rig = Rig(houses={"fake": house}, default=house)
    view = await rig.edi.setup(TENANT)
    assert view.in_use == "fake" and view.connected and view.files_possible
    choices = {o.choice: o.connected for o in view.options}
    assert choices["optum"] is False and choices["files"] is True
    with pytest.raises(ValidationError):
        await rig.choose("files", status_after_days=0)


async def test_clean_claims_are_released_only_when_the_organization_chose_it() -> None:
    house = FakeClearinghouse()
    rig = Rig(houses={"fake": house}, default=house)
    _order, claim_id = await rig.base.claim()
    assert await rig.edi.release_clean(TENANT) == 0, "off by default"
    await rig.edi.save_options(
        TENANT, USER, BillingOptions(tenant_id=TENANT, updated_at=NOW, release_clean_claims=True)
    )
    assert await rig.edi.release_clean(TENANT) == 1
    released = await rig.base.claims.view(TENANT, claim_id)
    assert released.claim.queued_at is not None and released.claim.submitted_by == USER
    assert await rig.edi.release_clean(TENANT) == 0, "released once"
