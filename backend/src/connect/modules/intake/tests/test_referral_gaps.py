"""Intake's referral and document gaps (wave 3, builder G): the flags noticed on each fax,
an unreadable fax, copies on every route, urgency, receipt confirmations, documents not
needed, retention, the eligibility report, Same or Similar per payer, the "no approved rule"
stop, the NPI lookup before asking the doctor, a PDF's own text and the page clean-up.

Every option is off unless a test switches it on: off is today's behavior."""

from __future__ import annotations

import builtins
import io
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

import pytest
from PIL import Image, ImageDraw

from connect.integrations.ports import NpiRecord
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.referral_ports import RetentionRun
from connect.modules.intake.application.referrals import (
    DirectoryReceiptGate,
    ReferralDesk,
    flag_words,
)
from connect.modules.intake.application.request_forms import registry_npi, stays_internal
from connect.modules.intake.domain.case import FaxSource, Resolution
from connect.modules.intake.domain.directory import Doctor
from connect.modules.intake.domain.document_flags import (
    DocumentFlags,
    KnownSender,
    flags_json,
    flags_of,
    handwriting,
    language,
    missing_pages,
    native_text_reliable,
    phone_digits,
    read_flags,
    referral_source,
    urgency,
)
from connect.modules.intake.domain.npi_lookup import (
    NPI_LOOKUP_RULE_KIND,
    clean_npi_lookup,
    registry_name_agrees,
)
from connect.modules.intake.domain.options import (
    AppliedRule,
    FeeFlag,
    IntakeOptions,
    OpenFax,
    PayerFacts,
    RetentionCount,
    applicability,
    case_due,
    changed,
    clean_options,
    fax_due,
    not_needed_problem,
    options_json,
    options_of,
    preview,
    without_payer_rule,
)
from connect.modules.intake.domain.order_checks import (
    INTERNAL_NPI_REASONS,
    Enrollment,
    NpiKnown,
    RxItem,
    Seen,
    check_npi,
)
from connect.modules.intake.domain.receipts import Receipt
from connect.modules.intake.domain.review import result_of
from connect.modules.intake.infrastructure.page_cleanup import (
    PillowPageCleaner,
    sideways,
    skew,
)
from connect.modules.intake.infrastructure.report_pdf import PillowReportPrinter
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, RULES_CPAP, TENANT, USER, World
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
NPI = "1999999984"
SENDER_FAX = "5550100199"
NO_NPI_FAX = CPAP_FAX.replace("NPI: 1999999984   ", "")
NO_STUDY_FAX = CPAP_FAX.split("\f")[0]


# ---- in-memory stores, as the tenant database keeps them -----------------------------------


class MemoryOptions:
    def __init__(self) -> None:
        self.rows: dict[UUID, IntakeOptions] = {}

    async def get(self, tenant_id: UUID) -> IntakeOptions | None:
        return self.rows.get(tenant_id)

    async def save(
        self, tenant_id: UUID, options: IntakeOptions, *, at: datetime, by: UUID | None
    ) -> None:
        self.rows[tenant_id] = replace(options, saved=True, updated_at=at, updated_by=by)


class MemoryFlags:
    def __init__(self) -> None:
        self.rows: dict[UUID, DocumentFlags] = {}

    async def get(self, tenant_id: UUID, fax_id: UUID) -> DocumentFlags | None:
        return self.rows.get(fax_id)

    async def many(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> dict[UUID, DocumentFlags]:
        return {fax_id: self.rows[fax_id] for fax_id in fax_ids if fax_id in self.rows}

    async def save(self, tenant_id: UUID, flags: DocumentFlags, *, at: datetime) -> None:
        # Kept as JSON, as the table keeps it.
        self.rows[flags.fax_id] = flags_of(flags.fax_id, flags_json(flags))


class MemoryReceipts:
    def __init__(self) -> None:
        self.rows: dict[UUID, Receipt] = {}

    async def add(self, receipt: Receipt) -> None:
        self.rows[receipt.id] = receipt

    async def get(self, tenant_id: UUID, receipt_id: UUID) -> Receipt | None:
        return self.rows.get(receipt_id)

    async def save(self, receipt: Receipt) -> None:
        self.rows[receipt.id] = receipt

    async def for_fax(self, tenant_id: UUID, fax_id: UUID) -> Receipt | None:
        return next((r for r in self.rows.values() if r.fax_id == fax_id), None)

    async def listed(
        self, tenant_id: UUID, *, state: str = "", limit: int = 100
    ) -> builtins.list[Receipt]:
        return [r for r in self.rows.values() if not state or r.state == state][:limit]


class MemoryRetention:
    def __init__(self, world: World) -> None:
        self.world = world
        self.marked: dict[tuple[str, UUID], UUID] = {}
        self.kept_runs: list[RetentionRun] = []

    async def old_faxes(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        found = sorted(
            (f for f in self.world.store.faxes.values() if f.received_at < before),
            key=lambda f: f.received_at,
        )
        return [f.id for f in found if ("fax", f.id) not in self.marked][:limit]

    async def old_cases(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        found = [
            c
            for c in self.world.store.cases.values()
            if c.state in ("done", "closed") and c.updated_at < before
        ]
        return [c.id for c in found if ("order", c.id) not in self.marked][:limit]

    async def done(self, tenant_id: UUID, kind: str, ids: Sequence[UUID]) -> set[UUID]:
        return {item for item in ids if (kind, item) in self.marked}

    async def mark(self, tenant_id: UUID, kind: str, item_id: UUID, run_id: UUID) -> None:
        self.marked[(kind, item_id)] = run_id

    async def add_run(self, run: RetentionRun) -> None:
        self.kept_runs.append(run)

    async def runs(self, tenant_id: UUID, limit: int = 20) -> builtins.list[RetentionRun]:
        return self.kept_runs[-limit:]


class Removals:
    def __init__(self, world: World) -> None:
        self.world = world
        self.keys: list[str] = []

    async def delete(self, *, key: str) -> None:
        self.keys.append(key)
        self.world.files.data.pop(key, None)


class Audit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)


class Registry:
    def __init__(self, record: NpiRecord) -> None:
        self.record = record
        self.asked: list[str] = []

    def lookup(self, npi: str) -> NpiRecord:
        self.asked.append(npi)
        return self.record


class Layer:
    def __init__(self, pages: list[str]) -> None:
        self.given = pages

    def pages(self, data: bytes, content_type: str) -> list[str]:
        return list(self.given)


class Rig:
    """A World with the wave 3 stores wired, and the referral desk on top."""

    def __init__(self, world: World | None = None, **switches: object) -> None:
        self.world = world or World()
        self.options = MemoryOptions()
        self.flags = MemoryFlags()
        self.receipts = MemoryReceipts()
        self.retention = MemoryRetention(self.world)
        self.removed = Removals(self.world)
        self.audit = Audit()
        engine = self.world.engine
        engine.options = self.options
        engine.flags = self.flags
        engine.receipts = self.receipts
        engine.cleaner = PillowPageCleaner()
        if switches:
            self.options.rows[TENANT] = replace(IntakeOptions(), **switches)  # pyright: ignore[reportArgumentType]
        self.desk = ReferralDesk(
            self.world.store,
            engine,
            self.options,
            flags=self.flags,
            receipts=self.receipts,
            retention=self.retention,
            files=self.removed,
            gate=DirectoryReceiptGate(self.world.directory),
            fax=self.world.outbox,
            printer=PillowReportPrinter(),
            audit=self.audit,
        )

    def switch(self, **switches: object) -> None:
        current = self.options.rows.get(TENANT, IntakeOptions())
        self.options.rows[TENANT] = replace(current, **switches)  # pyright: ignore[reportArgumentType]

    def doctor(self, **changes: object) -> Doctor:
        doctor = Doctor(
            id=UUID(int=7),
            tenant_id=TENANT,
            first_name="Pat",
            last_name="Exampleson",
            created_at=NOW,
            updated_at=NOW,
            npi=NPI,
            fax=SENDER_FAX,
        )
        doctor = replace(doctor, **changes)  # pyright: ignore[reportArgumentType]
        self.world.directory_store.people_rows[doctor.id] = doctor
        return doctor

    async def fax(
        self,
        text: str = CPAP_FAX,
        *,
        source: str = "upload",
        sender: str = "test",
        content_type: str = "text/plain",
    ):  # type: ignore[no-untyped-def]
        fax = await self.world.engine.receive(
            TENANT,
            data=text.encode(),
            content_type=content_type,
            source=cast(FaxSource, source),
            sender=sender,
        )
        cases = await self.world.engine.sort(TENANT, fax.id)
        return fax, [await self.world.engine.advance(TENANT, case.id) for case in cases]


# ---- the domain: what is noticed on a fax --------------------------------------------------


def test_urgency_words_count_and_negations_do_not() -> None:
    assert urgency(["STAT order for CPAP", "please process ASAP"]) == ("stat", "asap")
    assert urgency(["This is not urgent", "Priority: routine", "non-emergency transport"]) == ()
    assert urgency(["Statement of medical necessity"]) == ()


def test_an_urgent_field_answered_no_is_not_urgent() -> None:
    assert urgency(["Date: 12/07/2026   Pages: 2   URGENT: no"]) == ()
    assert urgency(["Stat? N", "ASAP - none"]) == ()
    assert urgency(["URGENT: yes"]) == ("urgent",)


def test_handwriting_is_a_share_of_weak_line_scores() -> None:
    assert handwriting([0.9, 0.95, 0.4]) == (False, 0.0)  # too few lines to say
    flagged, share = handwriting([0.3, 0.4, 0.9, 0.9, 0.5, None])
    assert flagged and share == 0.6
    assert handwriting([0.9] * 9 + [0.2]) == (False, 0.1)


def test_the_documents_language_is_told_by_its_words() -> None:
    english = "The patient is a man with sleep apnea and he uses the machine at night for the study"
    spanish = (
        "El paciente es un hombre con apnea del sueño y usa la máquina por la noche para el estudio"
    )
    assert language([english]) == "en"
    assert language([spanish]) == "es"
    assert language(["short"]) == ""


def test_missing_pages_from_the_numbering_and_the_cover_sheet() -> None:
    gap = missing_pages(["Page 1 of 3", "Page 3 of 3"])
    assert gap.gap and gap.missing == (2,) and "3" in gap.why
    whole = missing_pages(["Page 1 of 2", "Page 2 of 2"])
    assert not whole.gap
    cover = missing_pages(["FAX COVER SHEET\nNumber of pages: 5", "order"])
    assert cover.gap and cover.declared == 5 and "cover sheet says 5" in cover.why
    assert not missing_pages(["no numbering here", "nor here"]).gap


def test_the_referral_source_is_the_directory_entry_with_the_senders_number() -> None:
    doctor = KnownSender(UUID(int=1), "Dr. Pat Exampleson", "doctor", fax="(555) 010-0199")
    clinic = KnownSender(UUID(int=2), "Sample Sleep Center", "facility", phone="555-010-0199")
    assert phone_digits("+1 (555) 010-0199") == SENDER_FAX
    found = referral_source("+1 555 010 0199", [doctor, clinic])
    assert found.known and found.id == doctor.id and found.matched_by == "fax"
    by_phone = referral_source("5550100199", [clinic])
    assert by_phone.matched_by == "phone" and by_phone.kind == "facility"
    twin = replace(doctor, id=UUID(int=3))
    assert not referral_source(SENDER_FAX, [doctor, twin]).known  # two: a person picks
    assert not referral_source("office@example.test", [doctor]).known


def test_a_pdf_text_layer_is_used_only_when_every_page_is_clean() -> None:
    page = "Patient Testa Sampleton ordered a CPAP machine on 11/02/2026 with the sleep study."
    assert native_text_reliable([page, page], 2)[0]
    assert not native_text_reliable([page], 2)[0]  # a page has no layer
    assert not native_text_reliable([page, "  "], 2)[0]  # a scanned page
    assert not native_text_reliable(["þÿ ¤¤ ¦§ " * 20], 1)[0]  # broken glyphs


def test_the_flags_round_trip_and_say_their_warnings() -> None:
    flags = read_flags(
        UUID(int=9),
        [[("URGENT referral", 0.4), ("Page 1 of 2", 0.5), ("a", 0.3), ("b", 0.2), ("c", 0.9)]],
        sender="5550109999",
        directory=[],
    )
    assert flags.urgent and flags.handwriting and flags.pages.gap
    assert flags_of(flags.fax_id, flags_json(flags)) == flags
    said = flags.warnings()
    assert any("urgent" in line for line in said)
    assert "The sender is not in your directory." in said
    words = flag_words(flags)
    assert set(words) == {"urgent", "pages", "handwriting"}


# ---- the domain: options -------------------------------------------------------------------


def test_options_are_off_by_default_and_round_trip() -> None:
    today = IntakeOptions()
    assert not any(today.on(name) for name in ("retention", "urgent_first", "no_rule_stop"))
    saved = clean_options(
        IntakeOptions(
            urgent_first=True,
            fax_days=400,
            same_similar_not_applicable=(("SHP01", "  The plan  does not use it "),),
        )
    )
    assert saved.same_similar_not_applicable == (("SHP01", "The plan does not use it"),)
    back = options_of(options_json(saved))
    assert back.urgent_first and back.fax_days == 400 and back.saved
    assert back.same_similar_skip("SHP01") == "The plan does not use it"
    assert back.same_similar_skip("DEMO2") == ""
    assert changed(today, saved) == ("urgent_first", "fax_days", "same_similar_not_applicable")
    with pytest.raises(ValidationError):
        clean_options(IntakeOptions(fax_days=5))
    with pytest.raises(ValidationError):
        clean_options(IntakeOptions(same_similar_not_applicable=(("SHP01", " "),)))


def test_the_preview_names_what_a_switch_would_change() -> None:
    open_now = [OpenFax(("IN-1",), urgent=True), OpenFax(("IN-2",), copy_route=True)]
    lines = preview(
        IntakeOptions(),
        IntakeOptions(urgent_first=True, retention=True),
        open_now,
        RetentionCount(faxes=3, orders=1),
    )
    by_key = {line.key: line for line in lines}
    assert by_key["urgent_first"].numbers == ("IN-1",)
    assert by_key["retention"].count == 4 and "cannot be undone" in by_key["retention"].words
    assert preview(IntakeOptions(), IntakeOptions(), open_now, RetentionCount()) == ()


def test_retention_is_due_only_for_finished_work_past_its_period() -> None:
    old = NOW - timedelta(days=40)
    assert fax_due(old, True, NOW, 30)
    assert not fax_due(old, False, NOW, 30)  # an order from it is still open
    assert not fax_due(NOW - timedelta(days=10), True, NOW, 30)
    assert case_due("done", old, NOW, 30) and case_due("closed", old, NOW, 30)
    assert not case_due("running", old, NOW, 30)


def test_a_document_is_not_needed_only_with_a_reason_and_never_the_written_order() -> None:
    reason = "The payer waives the study for a replacement."
    assert not_needed_problem("document", "study", "fail", reason, False) == ""
    assert "written order" in not_needed_problem("document", "prescription", "fail", reason, False)
    assert "already" in not_needed_problem("document", "study", "pass", reason, False)
    assert "finished" in not_needed_problem("document", "study", "fail", reason, True)
    assert "only a document" in not_needed_problem("finding", "ahi", "fail", reason, False)
    assert "say why" in not_needed_problem("document", "study", "fail", "no", False)


def test_without_payer_rule_is_a_product_with_only_base_medicare_rules() -> None:
    base = AppliedRule("E0601", "medicare", "")
    own = AppliedRule("E0562", "client", "")
    assert without_payer_rule(["E0601", "E0562"], [base, own], "SHP01", False) == ("E0601",)
    assert without_payer_rule(["E0601"], [base], "MCR", True) == ()  # Medicare's own rules
    scoped = AppliedRule("E0601", "medicare", "SHP01")
    assert without_payer_rule(["E0601"], [scoped], "SHP01", False) == ()
    assert without_payer_rule(["E0999"], [], "SHP01", False) == ()  # no rule: stopped already


def test_applicability_per_payer() -> None:
    payers = [PayerFacts("SHP01", "Sample Health Plan", False), PayerFacts("MCR", "Medicare", True)]
    fees = [FeeFlag("", "E0601", True), FeeFlag("", "E0562", False), FeeFlag("MCR", "E0601", False)]
    options = IntakeOptions(same_similar_not_applicable=(("SHP01", "Not used by this plan"),))
    plan, medicare = applicability(payers, fees, options)
    assert (plan.same_similar, plan.same_similar_why) == (False, "Not used by this plan")
    assert (plan.authorization, plan.authorization_codes) == ("needed", ("E0601",))
    assert medicare.same_similar and medicare.authorization == "not_flagged"
    assert applicability([PayerFacts("X", "X", False)], [], options)[0].authorization == "no_lines"
    assert applicability([PayerFacts("X", "X", False, active=False)], [], options) == ()


def test_the_npi_lookup_rule_kind_validates_its_body_and_scope() -> None:
    assert clean_npi_lookup({"registry_before_doctor": True}) == {"registry_before_doctor": True}
    with pytest.raises(ValidationError):
        clean_npi_lookup({"registry_before_doctor": "yes"})
    with pytest.raises(ValidationError):
        clean_npi_lookup({"registry_before_doctor": True, "other": 1})
    assert NPI_LOOKUP_RULE_KIND.clean_value is not None
    assert NPI_LOOKUP_RULE_KIND.clean_value("npi", f" {NPI} ") == NPI
    with pytest.raises(ValidationError):
        NPI_LOOKUP_RULE_KIND.clean_value("npi", "12345")
    assert registry_name_agrees("Dr. Pat Exampleson", "EXAMPLESON")
    assert not registry_name_agrees("Dr. Pat Exampleson", "Doctorson")
    assert not registry_name_agrees("", "Exampleson")


def test_our_directory_gap_is_an_internal_npi_reason() -> None:
    read = Seen(NPI)
    gap = check_npi(read, "", Enrollment(False), NpiKnown(directory="missing_npi"))
    assert (gap.status, gap.reason, gap.internal) == ("ok", "directory_missing_npi", True)
    other = check_npi(read, "", Enrollment(False), NpiKnown(directory="differs"))
    assert other.reason == "directory_npi_differs"
    assert {"directory_missing_npi", "directory_npi_differs"} <= INTERNAL_NPI_REASONS
    # Without the comparison, today's reasons are unchanged.
    assert check_npi(read, "", Enrollment(False), NpiKnown(in_list=True)).reason == "ok"


# ---- the page clean-up ---------------------------------------------------------------------


def _lines_page(*, sideways_page: bool = False, angle: float = 0.0) -> bytes:
    page = Image.new("L", (600, 800), 255)
    draw = ImageDraw.Draw(page)
    for row in range(60, 760, 40):
        draw.rectangle((40, row, 560, row + 8), fill=0)
    if angle:
        page = page.rotate(angle, fillcolor=255)
    if sideways_page:
        page = page.rotate(90, expand=True, fillcolor=255)
    out = io.BytesIO()
    page.save(out, format="PNG")
    return out.getvalue()


def test_a_page_on_its_side_is_turned_and_a_skew_is_taken_out() -> None:
    upright = Image.open(io.BytesIO(_lines_page()))
    assert not sideways(upright) and skew(upright) == 0.0
    turned = Image.open(io.BytesIO(_lines_page(sideways_page=True)))
    assert sideways(turned)
    tilted = Image.open(io.BytesIO(_lines_page(angle=3)))
    assert abs(skew(tilted) + 3) <= 0.5
    cleaner = PillowPageCleaner()
    data, said = cleaner.clean(data=_lines_page(sideways_page=True), content_type="image/png")
    assert "turned a quarter turn" in said and data != _lines_page(sideways_page=True)
    plain = _lines_page()
    assert cleaner.clean(data=plain, content_type="image/png") == (plain, "")
    assert cleaner.clean(data=b"not a picture", content_type="image/png") == (b"not a picture", "")
    assert cleaner.clean(data=b"%PDF", content_type="application/pdf") == (b"%PDF", "")


# ---- the engine: flags, an unreadable fax, copies, urgency -----------------------------------


async def test_flags_are_kept_for_each_fax_and_said_without_changing_the_order() -> None:
    rig = Rig()
    rig.doctor()
    fax, [case] = await rig.fax("URGENT\n" + CPAP_FAX, sender="+1 (555) 010-0199")
    flags = rig.flags.rows[fax.id]
    assert flags.urgent_words == ("urgent",)
    assert flags.referral is not None and flags.referral.label and flags.referral.known
    # Off by default: urgency is only noticed, the order's priority is not changed.
    assert case.priority == ""
    assert any("Marked urgent" in line for line in rig.world.said())
    assert (await rig.desk.case_flags(TENANT, case.id)) == flags


async def test_with_the_switch_an_urgent_referral_gets_the_priority_urgent() -> None:
    rig = Rig(urgent_first=True)
    _fax, [case] = await rig.fax("STAT\n" + CPAP_FAX)
    assert case.priority == "urgent"
    _fax, [calm] = await rig.fax(CPAP_FAX.replace("Testa", "Calma"))
    assert calm.priority == ""


async def test_an_unreadable_fax_raises_a_needs_you_item_and_can_be_read_again() -> None:
    rig = Rig()
    fax, cases = await rig.fax(content_type="application/pdf")
    assert cases == []
    assert rig.world.store.faxes[fax.id].state == "failed"
    [held] = [c for c in rig.world.store.cases.values() if c.fax_id == fax.id]
    item = rig.world.open_item(held)
    assert item.reason == "unreadable_fax"
    assert [choice.key for choice in item.choices] == ["read_again", "close"]
    assert rig.flags.rows[fax.id].unreadable
    # Still unreadable: the item is settled and a new one is raised for the fax.
    await rig.world.engine.resolve(TENANT, item.id, Resolution("read_again"), by=USER)
    assert rig.world.store.cases[held.id].state == "closed"
    open_items = [
        i
        for i in rig.world.store.needs.values()
        if i.state == "open" and i.reason == "unreadable_fax"
    ]
    assert len(open_items) == 1 and open_items[0].case_id != held.id


async def test_copies_are_looked_for_on_every_route_only_with_the_switch() -> None:
    rig = Rig()
    await rig.fax(sender="5550100199")
    _again, cases = await rig.fax(sender="5550100199")
    assert len(cases) == 1  # off: an upload is not checked for a copy, as today
    rig.switch(copies_every_route=True)
    third, cases = await rig.fax(sender="5550100199")
    assert cases == []
    assert rig.world.store.faxes[third.id].state == "copy"


# ---- receipt confirmations -----------------------------------------------------------------


async def test_a_receipt_is_drafted_for_a_known_sender_and_sent_by_a_person() -> None:
    rig = Rig()
    rig.doctor()
    await rig.fax(sender=SENDER_FAX)
    assert rig.receipts.rows == {}  # off by default
    rig.switch(receipt_confirmation=True)
    fax, _cases = await rig.fax(CPAP_FAX.replace("Testa", "Recia"), sender=SENDER_FAX)
    [draft] = rig.receipts.rows.values()
    assert (draft.fax_id, draft.to_number, draft.state) == (fax.id, SENDER_FAX, "draft")
    assert "Sample Medical Supply" in draft.words and draft.reference in draft.words
    assert "Testa" not in draft.words and "Recia" not in draft.words
    assert rig.world.outbox.all("fax") == []  # nothing is sent by itself
    sent = await rig.desk.send_receipt(TENANT, draft.id, ADMIN, now=NOW)
    assert sent.state == "sent" and sent.sent_reference
    [out] = [s for s in rig.world.outbox.all("fax") if s.subject == "Referral received"]
    assert out.attachment is not None and out.attachment.data.startswith(b"%PDF")
    assert rig.audit.records[-1].action == "intake.receipt_sent"
    with pytest.raises(ConflictError):
        await rig.desk.send_receipt(TENANT, draft.id, ADMIN, now=NOW)


async def test_a_receipt_to_an_office_that_wants_email_only_is_blocked() -> None:
    rig = Rig(receipt_confirmation=True)
    rig.doctor(contact_preference="E")
    await rig.fax(sender=SENDER_FAX)
    [draft] = rig.receipts.rows.values()
    blocked = await rig.desk.send_receipt(TENANT, draft.id, ADMIN, now=NOW)
    assert blocked.state == "blocked" and "email only" in blocked.problem
    assert all(s.subject != "Referral received" for s in rig.world.outbox.all("fax"))
    assert rig.audit.records[-1].action == "intake.receipt_blocked"


async def test_no_receipt_for_an_unknown_sender_and_a_draft_can_be_cancelled() -> None:
    rig = Rig(receipt_confirmation=True)
    rig.doctor()
    await rig.fax(sender="5550109999")
    assert rig.receipts.rows == {}
    await rig.fax(CPAP_FAX.replace("Testa", "Cancela"), sender=SENDER_FAX)
    [draft] = rig.receipts.rows.values()
    cancelled = await rig.desk.cancel_receipt(TENANT, draft.id, MEMBER, now=NOW)
    assert cancelled.state == "cancelled"
    rig.switch(receipt_confirmation=False)
    with pytest.raises(ConflictError):
        await rig.desk.send_receipt(TENANT, draft.id, ADMIN, now=NOW)


# ---- options on the screen -----------------------------------------------------------------


async def test_only_an_administrator_saves_the_options_with_a_preview_and_an_audit() -> None:
    rig = Rig()
    view = await rig.desk.view(TENANT)
    assert view.origin == "today" and not view.options.retention
    proposed = IntakeOptions(urgent_first=True)
    lines = await rig.desk.preview(TENANT, proposed)
    assert [line.key for line in lines] == ["urgent_first"]
    assert rig.options.rows == {}  # a preview changes nothing
    with pytest.raises(PermissionDeniedError):
        await rig.desk.save(TENANT, MEMBER, proposed, now=NOW)
    saved, _lines = await rig.desk.save(TENANT, ADMIN, proposed, now=NOW)
    assert saved.origin == "saved" and saved.options.urgent_first
    record = rig.audit.records[-1]
    assert record.action == "intake.options_changed"
    assert record.detail["changed"] == "urgent_first" and record.detail["urgent_first"] is True


# ---- documents not needed ------------------------------------------------------------------


async def test_a_person_marks_a_document_not_needed_with_a_reason_and_it_is_audited() -> None:
    rig = Rig()
    _fax, [case] = await rig.fax(NO_STUDY_FAX)
    study = next(c for c in case.checks if c.key == "study")
    prescription = next(c for c in case.checks if c.key == "prescription")
    assert study.outcome != "pass"
    with pytest.raises(ValidationError):
        await rig.desk.documents_not_needed(TENANT, case.id, [study.id], "no", ADMIN)
    with pytest.raises(ValidationError):
        await rig.desk.documents_not_needed(
            TENANT, case.id, [prescription.id], "The payer waives it for this order.", ADMIN
        )
    why = "The payer waives the sleep study for a replacement machine."
    marked = await rig.desk.documents_not_needed(TENANT, case.id, [study.id], why, MEMBER)
    again = next(c for c in marked.checks if c.key == "study")
    assert again.outcome != "pass" and result_of(again, marked.rule_marks)  # Intake's word stays
    record = rig.audit.records[-1]
    assert record.action == "intake.documents_not_needed" and record.actor_id == MEMBER.user_id
    assert record.detail == {"requirements": study.id, "reason": why}


# ---- retention -----------------------------------------------------------------------------


async def test_retention_deletes_only_finished_work_past_its_period_and_only_when_on() -> None:
    rig = Rig()
    done_fax, [done] = await rig.fax()
    rig.world.store.cases[done.id] = replace(done, state="closed", updated_at=NOW)
    open_fax, _open = await rig.fax(CPAP_FAX.replace("Testa", "Opena"))
    rig.world.later(days=40)
    assert await rig.desk.run_retention(TENANT, by=USER) is None  # off by default
    assert rig.removed.keys == []
    rig.switch(retention=True, fax_days=30, case_days=30)
    plan = await rig.desk.retention_plan(TENANT, rig.options.rows[TENANT])
    assert plan.faxes == (done_fax.id,) and plan.orders == (done.id,)
    run = await rig.desk.run_retention(TENANT, by=USER)
    assert run is not None and (run.faxes, run.orders) == (1, 1)
    assert done_fax.file_key in rig.removed.keys
    assert open_fax.file_key in rig.world.files.data  # its order is still open
    kept = rig.world.store.cases[done.id]
    assert kept.values == () and kept.eligibility_facts == {}
    assert rig.audit.records[-1].action == "intake.retention_run"
    assert rig.audit.records[-1].detail["faxes"] == 1
    again = await rig.desk.run_retention(TENANT, by=USER)
    assert again is not None and (again.faxes, again.orders) == (0, 0)  # nothing twice
    assert len(await rig.desk.retention_runs(TENANT)) == 2


# ---- the eligibility report, Same or Similar per payer ---------------------------------------


async def test_the_eligibility_report_is_a_pdf_with_the_fee_schedule_estimate() -> None:
    rig = Rig()
    case = await rig.world.one()
    case = rig.world.case(case)
    assert case.coverage is not None
    sections = dict(await rig.desk.eligibility_lines(TENANT, case.id))
    assert "Coverage" in sections and "Benefits" in sections
    owed = next((v for k, v in sections.items() if k.startswith("Patient responsibility")), None)
    assert owed is not None
    name, data = await rig.desk.eligibility_report(TENANT, case.id)
    assert name == f"eligibility-{case.number}.pdf" and data.startswith(b"%PDF")


async def test_same_or_similar_is_skipped_for_a_payer_the_organization_named() -> None:
    rig = Rig(same_similar_not_applicable=(("SHP01", "The plan does not use it"),))
    case = await rig.world.one()
    assert any("Same or Similar does not apply" in line for line in rig.world.said(case))
    found = {line.payer_id: line for line in await rig.desk.payer_applicability(TENANT)}
    assert not found["SHP01"].same_similar and found["DEMO2"].same_similar
    assert found["SHP01"].authorization == "needed"


# ---- the "no approved rule" stop -----------------------------------------------------------


async def test_an_order_only_base_medicare_rules_cover_stops_for_a_person_when_switched_on() -> (
    None
):
    world = World()
    base = replace(world.store.rules[RULES_CPAP], source="medicare")
    world.store.rules[RULES_CPAP] = base
    before = await world.one()
    assert world.case(before).reason != "qualify_by_hand"  # off: as today
    rig = Rig(World(), no_rule_stop=True)
    rig.world.store.rules[RULES_CPAP] = replace(
        rig.world.store.rules[RULES_CPAP], source="medicare"
    )
    case = await rig.world.one()
    assert case.reason == "qualify_by_hand"
    assert "No rule your organization approved covers E0601" in case.detail


# ---- the NPI lookup before asking the doctor -------------------------------------------------


async def test_a_missing_npi_found_in_the_directory_and_registry_is_not_asked_of_the_doctor() -> (
    None
):
    record = NpiRecord(NPI, True, True, True, "Pat", "Exampleson")
    asked = World()
    Rig(asked).doctor()
    off = await asked.one(NO_NPI_FAX)
    assert not registry_npi(asked.case(off))  # off: as today
    rig = Rig(registry_before_doctor=True)
    rig.doctor()
    registry = Registry(record)
    rig.world.engine._outside = replace(rig.world.outside, npi_registry=registry)  # pyright: ignore[reportPrivateUsage]
    case = rig.world.case(await rig.world.one(NO_NPI_FAX))
    assert registry.asked == [NPI]
    assert registry_npi(case) == NPI
    assert stays_internal(case, RxItem("npi", "missing", "No NPI."))
    assert any("active in the NPI registry" in line for line in rig.world.said(case))


async def test_the_registry_naming_another_doctor_leaves_the_request_as_today() -> None:
    rig = Rig(registry_before_doctor=True)
    rig.doctor()
    registry = Registry(NpiRecord(NPI, True, True, True, "Other", "Doctorson"))
    rig.world.engine._outside = replace(rig.world.outside, npi_registry=registry)  # pyright: ignore[reportPrivateUsage]
    case = rig.world.case(await rig.world.one(NO_NPI_FAX))
    assert registry_npi(case) == ""
    assert any("did not confirm" in line for line in rig.world.said(case))


def _with_registry(rig: Rig) -> None:
    rig.doctor()
    registry = Registry(NpiRecord(NPI, True, True, True, "Pat", "Exampleson"))
    rig.world.engine._outside = replace(rig.world.outside, npi_registry=registry)  # pyright: ignore[reportPrivateUsage]


def _npi_items(world: World) -> list[object]:
    return [
        i
        for i in world.store.needs.values()
        if i.state == "open" and any(c.key == "npi_confirmed" for c in i.choices)
    ]


async def test_a_registry_found_npi_raises_the_item_it_promises_only_with_the_switch() -> None:
    off = Rig()
    off.doctor()
    await off.world.one(NO_NPI_FAX)
    assert _npi_items(off.world) == []  # off: as today, nothing about a registry NPI
    rig = Rig(registry_before_doctor=True)
    _with_registry(rig)
    case = rig.world.case(await rig.world.one(NO_NPI_FAX))
    item = rig.world.open_item(case)
    assert (case.state, case.reason) == ("needs_person", "qualify_by_hand")
    assert item.reason == "qualify_by_hand"
    assert [c.key for c in item.choices] == ["npi_confirmed", "npi_ask_doctor", "close"]
    assert NPI in item.detail and "NPI registry" in item.detail
    assert "fix on our side" not in item.detail


async def test_the_item_is_raised_even_when_the_doctor_is_asked_for_other_things() -> None:
    rig = Rig(registry_before_doctor=True)
    _with_registry(rig)
    no_study = NO_NPI_FAX.split("")[0]
    case = rig.world.case(await rig.world.one(no_study))
    assert len(_npi_items(rig.world)) == 1
    assert case.state == "needs_person"


async def test_a_person_confirming_the_npi_goes_on_without_asking_the_doctor_for_it() -> None:
    rig = Rig(registry_before_doctor=True)
    _with_registry(rig)
    world = rig.world
    case = world.case(await world.one(NO_NPI_FAX))
    item = world.open_item(case)
    done = await world.engine.resolve(TENANT, item.id, Resolution("npi_confirmed", {}), by=USER)
    assert f"npi:confirmed:{NPI}" in done.marks
    after = world.case(await world.engine.advance(TENANT, done.id))
    assert _npi_items(world) == []  # not asked again
    assert after.missing == ()
    assert after.stage == "authorization"  # past qualification, nothing asked of the doctor


async def test_a_person_can_ask_the_doctor_for_the_npi_instead() -> None:
    rig = Rig(registry_before_doctor=True)
    _with_registry(rig)
    world = rig.world
    case = world.case(await world.one(NO_NPI_FAX))
    item = world.open_item(case)
    done = await world.engine.resolve(TENANT, item.id, Resolution("npi_ask_doctor", {}), by=USER)
    after = world.case(await world.engine.advance(TENANT, done.id))
    assert registry_npi(after) == ""
    assert _npi_items(world) == []
    assert after.stage == "documents"
    assert any("npi" in line.lower() for line in after.missing)  # the doctor is asked, as today


# ---- a PDF's own text ------------------------------------------------------------------------


async def test_a_pdf_with_a_clean_text_layer_is_read_from_it_only_with_the_switch() -> None:
    rig = Rig()
    rig.world.engine.text_layer = Layer(list[str](CPAP_FAX.split("\f")))
    _fax, cases = await rig.fax(content_type="application/pdf")
    assert cases == []  # off: the reader cannot read it, as today
    rig.switch(native_text=True)
    fax, cases = await rig.fax(CPAP_FAX.replace("Testa", "Layera"), content_type="application/pdf")
    assert len(cases) == 1
    assert rig.flags.rows[fax.id].native_text
