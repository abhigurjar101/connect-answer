"""The work around a monitored device, with the records in memory: the maker's system
(adding the patient, its report, therapy detail), reports read for a person to accept
(retried, then parked), notes, follow-ups per bucket and by hand, orders made from
compliance (once), long-term checks, a second trial, and bucket upkeep (out of the bucket,
error, the nightly pass and the counts). All names and numbers are invented.

Parity list (from the existing product's compliance notes, as tests):

- Each maker the client uses, behind one port; a patient is added at the maker by a person.
- The maker's compliance report is filed with the contact and the order.
- A report's usage is read for a person: nothing is kept until the person accepts it;
  failures are tried again and then raised as a "Needs you" item.
- Follow-ups per bucket and by hand, with a due day, an assignee, a note and done.
- An order is made when compliance is met (setting off by default, or a person's click),
  never twice.
- Long-term tracking after the initial period, with periodic orders when switched on.
- A second trial after a not met result, linked to the first.
- Therapy detail (AHI, leak, pressures, hourly use, settings) per day.
- Bucket counts; out of the bucket for an open order; move to error; a nightly pass.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.compliance.application.ports import ContactState, DeliveredOrder, PatientFacts
from connect.modules.compliance.application.service import (
    FOLLOW_UP,
    LONG_TERM_LOW,
    NOT_MET,
    REPORT_UNREAD,
    ComplianceService,
    order_id_for,
)
from connect.modules.compliance.domain.rules import UsageRule
from connect.modules.compliance.domain.work import (
    ProposedDay,
    day_in,
    long_term_result,
    minutes_in,
    proposed_from_lines,
)
from connect.modules.compliance.tests.fakes import (
    FixedBranches,
    FixedRules,
    KnownContacts,
    KnownOrders,
    KnownPatients,
    KnownSerials,
    MadeOrders,
    MakerSystem,
    MemoryComplianceStore,
    MemoryFiles,
    RaisedItems,
    ScriptedReader,
    SentEmails,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
SETUP = date(2026, 9, 1)
RULE = UsageRule(min_minutes=240, percent=70, window_days=30, within_days=90, version=2)


class Rig:
    def __init__(self, *, maker: MakerSystem | None = None, reader: ScriptedReader | None = None):
        self.clock = datetime(2026, 9, 10, 15, 0, tzinfo=UTC)
        self.store = MemoryComplianceStore()
        self.items = RaisedItems()
        self.files = MemoryFiles()
        self.made = MadeOrders()
        self.emails = SentEmails()
        self.maker = maker
        self.reader = reader or ScriptedReader()
        self.service = ComplianceService(
            self.store,
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=KnownOrders(
                {
                    ORDER: DeliveredOrder(
                        id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), delivered_on=SETUP
                    )
                }
            ),
            rules=FixedRules(RULE),
            serials=KnownSerials({(ORDER, "E0601"): "SN-FIXTURE-1"}),
            branches=FixedBranches(),
            usage=maker,
            queue=self.items,
            patients=KnownPatients({CONTACT: PatientFacts("Riley", "Fixture", date(1960, 1, 2))}),
            files=self.files,
            reader=self.reader,
            order_maker=self.made,
            email=self.emails,
            now=lambda: self.clock,
        )

    def on(self, day: date) -> None:
        self.clock = datetime(day.year, day.month, day.day, 15, 0, tzinfo=UTC)

    async def device(self) -> UUID:
        made = await self.service.monitor(
            TENANT, USER, contact_id=CONTACT, order_id=ORDER, item_code="E0601"
        )
        return made.id

    async def met(self) -> UUID:
        device_id = await self.device()
        self.on(SETUP + timedelta(days=25))
        await self.service.record_usage(
            TENANT, device_id, [(SETUP + timedelta(days=i), 300) for i in range(21)]
        )
        return device_id


# ---- reading words from a report -------------------------------------------------------


def test_a_line_names_one_day_and_its_use() -> None:
    assert day_in("Night of 2026-09-03: 5:42") == date(2026, 9, 3)
    assert day_in("09/04/2026 6.5 hours") == date(2026, 9, 4)
    assert minutes_in("2026-09-03 5:42") == 342
    assert minutes_in("09/04/26 6.5 hours") == 390
    assert minutes_in("2026-09-03 no data") is None
    found = proposed_from_lines(
        [(1, ["Usage report", "2026-09-03  5:42", "2026-09-04  0:00", "2026-09-03 1:00"])]
    )
    # A day read twice with different minutes is left for the person.
    assert [(p.day, p.minutes) for p in found] == [(date(2026, 9, 4), 0)]


def test_a_long_term_check_counts_the_days_of_its_period() -> None:
    start, end = date(2026, 1, 1), date(2026, 1, 10)
    usage = {start + timedelta(days=i): 300 for i in range(7)}
    assert long_term_result(usage, start, end, 240, 70) == ("met", 7, 7, 7)
    assert long_term_result(usage, start, end, 240, 80)[0] == "low"
    assert long_term_result({}, start, end, 240, 70)[0] == "no_data"


# ---- the maker's system ----------------------------------------------------------------


async def test_a_person_adds_the_patient_at_the_maker_and_usage_follows() -> None:
    maker = MakerSystem()
    rig = Rig(maker=maker)
    device_id = await rig.device()
    assert not (await rig.service.device(TENANT, device_id)).device_reference
    added = await rig.service.add_at_maker(TENANT, USER, device_id)
    assert added.device_reference and added.patient_reference and added.enrolled_at
    assert maker.added[0].serial == "SN-FIXTURE-1" and maker.added[0].last_name == "Fixture"
    assert maker.added[0].reference == str(CONTACT)
    with pytest.raises(ConflictError, match="knows this device"):
        await rig.service.add_at_maker(TENANT, USER, device_id)
    # The feed brings the days and the therapy detail.
    rig.on(SETUP + timedelta(days=5))
    assert await rig.service.fetch(TENANT) == 5
    therapy = await rig.service.therapy(TENANT, device_id, None, None)
    assert len(therapy) == 5 and therapy[0].ahi == 2.5 and len(therapy[0].hourly) == 24
    assert therapy[0].settings == {"mode": "Auto"}


async def test_adding_at_the_maker_needs_a_serial_and_a_working_system() -> None:
    maker = MakerSystem(down=True)
    rig = Rig(maker=maker)
    device_id = await rig.device()
    with pytest.raises(ServiceUnavailableError):
        await rig.service.add_at_maker(TENANT, USER, device_id)
    plain = Rig()
    plain_id = await plain.device()
    with pytest.raises(IntegrationNotConfigured, match="not set up"):
        await plain.service.add_at_maker(TENANT, USER, plain_id)


async def test_the_makers_report_is_filed_with_the_contact_and_the_order() -> None:
    maker = MakerSystem()
    rig = Rig(maker=maker)
    device_id = await rig.device()
    with pytest.raises(ConflictError, match="does not know"):
        await rig.service.download_report(TENANT, USER, device_id)
    await rig.service.add_at_maker(TENANT, USER, device_id)
    report = await rig.service.download_report(TENANT, USER, device_id)
    assert report.origin == "maker" and report.read_status == "not_read"
    assert report.start == SETUP and report.end == date(2026, 9, 9)
    kept = rig.files.files[report.document_id]
    assert ("contact", CONTACT) in kept.owners and ("order", ORDER) in kept.owners
    # The scheduler downloads one only when the setting says, and not again too soon.
    assert await rig.service.download_due_reports(TENANT) == 0
    await rig.service.save_settings(TENANT, USER, coaching=False, alerts=True, report_every_days=7)
    assert await rig.service.download_due_reports(TENANT) == 0
    rig.on(SETUP + timedelta(days=20))
    assert await rig.service.download_due_reports(TENANT) == 1


# ---- reports read for a person ---------------------------------------------------------


async def test_a_reports_days_are_kept_only_when_a_person_accepts_them() -> None:
    reader = ScriptedReader(
        [
            [
                ProposedDay(SETUP + timedelta(days=1), 300, 1, "09/02 5:00"),
                ProposedDay(SETUP + timedelta(days=30), 300, 1, "later"),
            ]
        ]
    )
    rig = Rig(reader=reader)
    device_id = await rig.device()
    report = await rig.service.add_report(
        TENANT, USER, device_id, title="Fax", data=b"%PDF", content_type="application/pdf"
    )
    assert report.read_status == "proposed" and report.origin == "upload"
    # A day after yesterday is never proposed.
    assert [p.day for p in report.proposed] == [SETUP + timedelta(days=1)]
    assert await rig.service.usage(TENANT, device_id, None, None) == []
    accepted = await rig.service.accept_report(
        TENANT, USER, report.id, [(SETUP + timedelta(days=1), 280)], "corrected"
    )
    assert accepted.read_status == "accepted" and accepted.decided_by == USER
    usage = await rig.service.usage(TENANT, device_id, None, None)
    assert [(u.minutes, u.source) for u in usage] == [(280, "report")]
    with pytest.raises(ConflictError):
        await rig.service.accept_report(TENANT, USER, report.id, [(SETUP, 1)])


async def test_a_report_on_file_must_be_the_contacts_or_the_orders() -> None:
    rig = Rig(reader=ScriptedReader([[ProposedDay(SETUP, 300)]]))
    device_id = await rig.device()
    other = await rig.files.keep(
        TENANT,
        USER,
        contact_id=UUID(int=9),
        order_id=UUID(int=10),
        title="x",
        data=b"x",
        content_type="application/pdf",
    )
    with pytest.raises(ValidationError, match="not the contact"):
        await rig.service.add_report(TENANT, USER, device_id, document_id=other)
    mine = await rig.files.keep(
        TENANT,
        USER,
        contact_id=CONTACT,
        order_id=ORDER,
        title="x",
        data=b"x",
        content_type="application/pdf",
    )
    report = await rig.service.add_report(TENANT, USER, device_id, document_id=mine)
    assert report.origin == "document" and report.read_status == "proposed"


async def test_a_report_that_cannot_be_read_is_tried_again_then_parked() -> None:
    reader = ScriptedReader(["blurred", "blurred", "blurred"])
    rig = Rig(reader=reader)
    device_id = await rig.device()
    report = await rig.service.add_report(
        TENANT, USER, device_id, data=b"%PDF", content_type="application/pdf"
    )
    assert report.read_status == "queued" and report.attempts == 1
    assert await rig.service.read_queued(TENANT) == 0  # not due yet
    rig.clock += timedelta(hours=1)
    assert await rig.service.read_queued(TENANT) == 1
    rig.clock += timedelta(hours=2)
    assert await rig.service.read_queued(TENANT) == 1
    parked = (await rig.service.reports(TENANT, device_id))[0]
    assert parked.read_status == "failed" and parked.attempts == 3
    assert (device_id, REPORT_UNREAD) in rig.items.raised
    rejected = await rig.service.reject_report(TENANT, USER, parked.id, "Typed by hand")
    assert rejected.read_status == "rejected"


# ---- notes, email, follow-ups ----------------------------------------------------------


async def test_notes_are_open_until_closed_and_email_goes_through_messaging() -> None:
    rig = Rig()
    device_id = await rig.device()
    note = await rig.service.add_note(TENANT, USER, device_id, "  Called, left a message ")
    assert note.open and note.body == "Called, left a message"
    closed = await rig.service.close_note(TENANT, USER, note.id)
    assert not closed.open and closed.closed_by == USER
    with pytest.raises(ConflictError):
        await rig.service.close_note(TENANT, USER, note.id)
    assert (await rig.service.close_note(TENANT, USER, note.id, closed=False)).open
    with pytest.raises(ValidationError):
        await rig.service.add_note(TENANT, USER, device_id, "  ")
    status = await rig.service.email_patient(
        TENANT, USER, device_id, subject="Your equipment", body="Call us."
    )
    assert status == "sent" and rig.emails.sent == [(device_id, "Your equipment")]


async def test_follow_ups_come_from_each_bucket_and_by_hand() -> None:
    rig = Rig()
    await rig.service.save_settings(
        TENANT, USER, coaching=False, alerts=True, follow_up_days={"monitoring": 7, "not_met": 2}
    )
    device_id = await rig.device()
    found, total = await rig.service.follow_ups(TENANT, device_id=device_id)
    assert total == 1 and found[0].origin == "schedule" and found[0].bucket == "monitoring"
    assert found[0].due_on == date(2026, 9, 17)
    mine = await rig.service.add_follow_up(
        TENANT, USER, device_id, due_on=date(2026, 9, 11), note="Check mask", assignee_id=USER
    )
    assert mine.origin == "person"
    rig.on(date(2026, 9, 12))
    assert await rig.service.raise_due_follow_ups(TENANT) == 1
    assert await rig.service.raise_due_follow_ups(TENANT) == 0  # raised once
    assert (device_id, FOLLOW_UP) in rig.items.raised
    done = await rig.service.finish_follow_up(TENANT, USER, mine.id, "Spoke to them")
    assert not done.open and done.done_note == "Spoke to them"
    with pytest.raises(ConflictError):
        await rig.service.finish_follow_up(TENANT, USER, mine.id)
    # Entering not met closes the monitoring one and schedules its own.
    rig.on(SETUP + timedelta(days=100))
    await rig.service.evaluate(TENANT, device_id)
    open_now, _total = await rig.service.follow_ups(TENANT, device_id=device_id)
    assert [f.bucket for f in open_now] == ["not_met"]
    with pytest.raises(ValidationError):
        await rig.service.save_settings(
            TENANT, USER, coaching=False, alerts=True, follow_up_days={"ended": 3}
        )


# ---- orders, long-term tracking --------------------------------------------------------


async def test_an_order_is_made_once_when_a_person_asks_or_the_setting_says() -> None:
    rig = Rig()
    device_id = await rig.met()
    device = await rig.service.device(TENANT, device_id)
    assert device.status == "met" and device.met_order_id is None  # off by default
    ordered = await rig.service.make_order(TENANT, USER, device_id)
    assert ordered.met_order_id == order_id_for(device_id, "met")
    assert rig.made.made[order_id_for(device_id, "met")].codes == ("E0601",)
    with pytest.raises(ConflictError, match="made already"):
        await rig.service.make_order(TENANT, USER, device_id)
    automatic = Rig()
    await automatic.service.save_settings(
        TENANT, USER, coaching=False, alerts=True, order_when_met=True, met_order_codes=["a7034"]
    )
    auto_id = await automatic.met()
    made = await automatic.service.device(TENANT, auto_id)
    assert made.met_order_id is not None
    assert automatic.made.made[made.met_order_id].codes == ("A7034",)
    await automatic.service.evaluate(TENANT, auto_id)
    assert len(automatic.made.made) == 1


async def test_long_term_checks_follow_a_met_device() -> None:
    rig = Rig()
    await rig.service.save_settings(
        TENANT,
        USER,
        coaching=False,
        alerts=True,
        long_term=True,
        long_term_every_days=30,
        long_term_orders=True,
    )
    device_id = await rig.met()
    device = await rig.service.device(TENANT, device_id)
    assert device.long_term_since == SETUP + timedelta(days=25)
    assert device.next_check_on == SETUP + timedelta(days=55)
    assert await rig.service.check_long_term(TENANT) == 0  # not due
    rig.on(SETUP + timedelta(days=56))
    assert await rig.service.check_long_term(TENANT) == 1
    check = (await rig.service.checks(TENANT, device_id))[0]
    assert check.result == "no_data"
    assert (device_id, LONG_TERM_LOW) in rig.items.raised
    rig.on(SETUP + timedelta(days=86))
    await rig.service.record_usage(
        TENANT, device_id, [(SETUP + timedelta(days=55 + i), 300) for i in range(30)]
    )
    assert await rig.service.check_long_term(TENANT) == 1
    met = (await rig.service.checks(TENANT, device_id))[0]
    assert met.result == "met" and met.order_id is not None


# ---- second trial and bucket upkeep ----------------------------------------------------


async def test_a_second_trial_starts_after_a_not_met_first() -> None:
    rig = Rig()
    device_id = await rig.device()
    with pytest.raises(ConflictError, match="not met"):
        await rig.service.second_trial(TENANT, USER, device_id, setup_on=date(2026, 9, 5))
    rig.on(SETUP + timedelta(days=100))
    first = await rig.service.evaluate(TENANT, device_id)
    assert first.status == "not_met" and (device_id, NOT_MET) in rig.items.raised
    second = await rig.service.second_trial(
        TENANT, USER, device_id, setup_on=SETUP + timedelta(days=75), reason="New mask"
    )
    assert second.trial == 2 and second.first_trial_id == device_id
    assert second.setup_on == SETUP + timedelta(days=75) and second.status == "monitoring"
    ended = await rig.service.device(TENANT, device_id)
    assert ended.status == "ended" and ended.status_reason.startswith("Second trial started")
    with pytest.raises(ConflictError):
        await rig.service.second_trial(TENANT, USER, second.id, setup_on=date(2026, 11, 20))


async def test_bucket_upkeep_out_of_the_bucket_error_and_counts() -> None:
    rig = Rig()
    device_id = await rig.device()
    removed = await rig.service.remove(TENANT, USER, device_id, "Open order for a new mask")
    assert removed.removed and removed.status == "monitoring"
    listed, _total = await rig.service.devices(TENANT, removed=False)
    assert listed == []
    counts = await rig.service.counts(TENANT)
    assert counts["removed"] == 1 and counts["monitoring"] == 0
    back = await rig.service.put_in_bucket(TENANT, USER, device_id)
    assert not back.removed
    with pytest.raises(ValidationError, match="say why"):
        await rig.service.to_error(TENANT, USER, device_id, " ")
    wrong = await rig.service.to_error(TENANT, USER, device_id, "Wrong serial at the maker")
    assert wrong.status == "error" and not wrong.live
    with pytest.raises(ConflictError):
        await rig.service.record_usage(TENANT, device_id, [(SETUP, 300)])
    assert (await rig.service.counts(TENANT))["error"] == 1
    restored = await rig.service.restore(TENANT, USER, device_id)
    assert restored.status == "monitoring"
    history = [m.to_status for m in await rig.service.history(TENANT, device_id)]
    assert history == ["monitoring", "error", "monitoring"]
    assert await rig.service.upkeep(TENANT) >= 0
