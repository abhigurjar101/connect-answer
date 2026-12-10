"""Compliance with the records in memory: the usage pattern worked out by code (boundary
days, gaps in data, late data, the end of the period, time zones), monitored devices, the
local fake of a device maker's system, status moves with history, "Needs you" items and
coaching. All names and numbers are invented.

Parity list (from the existing product's compliance notes, as tests):

- Compliance is computed by code from daily usage and an approved rule, never taken from a
  maker's report; the result is kept with the rule version and its inputs.
- A day counts at the threshold, not a minute below; any window inside the period counts,
  none that runs past it.
- A known day with no data is no use; a day not yet received may still count; late data
  is evaluated again.
- Not met once no window can be reached, or once the period ended and late data was
  waited for.
- A device is matched to the maker's system by its serial; a mismatch is refused.
- A device is monitored once per order item; the setup day is the delivery day unless a
  person names another; never a future day.
- At risk and not met raise one "Needs you" item each time; coaching only when switched
  on, at most once a week.
- Only a person ends monitoring, with a reason; ended is the end.
- Days are the branch's days, in its time zone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.compliance.application.merges import FollowContactMerges
from connect.modules.compliance.application.ports import ContactState, DeliveredOrder
from connect.modules.compliance.application.service import (
    AT_RISK,
    NOT_MET,
    ComplianceService,
)
from connect.modules.compliance.domain.evaluation import evaluate
from connect.modules.compliance.domain.rules import UsageRule, clean_usage_rules
from connect.modules.compliance.tests.fakes import (
    FixedBranches,
    FixedRules,
    KnownContacts,
    KnownOrders,
    KnownSerials,
    MakerSystem,
    MemoryComplianceStore,
    RaisedItems,
    SentCoaching,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
SETUP = date(2026, 9, 1)
RULE = UsageRule(min_minutes=240, percent=70, window_days=30, within_days=90, version=2)


def _days(first: int, count: int, minutes: int = 300) -> dict[date, int]:
    """`count` days from day `first` after setup (day 0 is the setup day)."""
    return {SETUP + timedelta(days=first + i): minutes for i in range(count)}


# ---- the rule --------------------------------------------------------------------------


def test_the_share_of_days_is_rounded_up() -> None:
    assert RULE.days_required == 21
    assert UsageRule(240, 70, 7, 30).days_required == 5
    assert UsageRule(240, 100, 30, 30).days_required == 30


def test_a_rule_body_is_checked() -> None:
    body = {"min_minutes": 240, "percent": 70, "window_days": 30, "within_days": 90}
    assert clean_usage_rules(body)["grace_days"] == 7
    with pytest.raises(ValidationError, match="longer"):
        clean_usage_rules({**body, "window_days": 91})
    with pytest.raises(ValidationError, match="give"):
        clean_usage_rules({"min_minutes": 240})
    with pytest.raises(ValidationError, match="no hours"):
        clean_usage_rules({**body, "hours": 4})
    with pytest.raises(ValidationError):
        clean_usage_rules({**body, "percent": 0})


# ---- the evaluation --------------------------------------------------------------------


def test_met_on_the_day_the_window_has_enough() -> None:
    found = evaluate(RULE, SETUP, SETUP + timedelta(days=21), _days(0, 21), SETUP + timedelta(20))
    assert found.result == "met" and found.days_met == 21
    assert (found.window_start, found.window_end) == (SETUP, SETUP + timedelta(days=29))
    assert found.inputs["rule_version"] == 2 and found.inputs["days_required"] == 21
    short = evaluate(RULE, SETUP, SETUP + timedelta(days=21), _days(0, 20), SETUP + timedelta(20))
    assert short.result != "met" and short.days_met == 20


def test_a_day_counts_at_the_threshold_not_a_minute_below() -> None:
    usage = _days(0, 20) | {SETUP + timedelta(days=20): 240}
    assert (
        evaluate(RULE, SETUP, SETUP + timedelta(30), usage, SETUP + timedelta(29)).result == "met"
    )
    usage = _days(0, 20) | {SETUP + timedelta(days=20): 239}
    found = evaluate(RULE, SETUP, SETUP + timedelta(30), usage, SETUP + timedelta(29))
    assert found.result != "met" and found.days_met == 20


def test_the_last_window_ends_on_the_last_day_of_the_period() -> None:
    today = SETUP + timedelta(days=95)
    inside = evaluate(RULE, SETUP, today, _days(69, 21), SETUP + timedelta(94))
    assert inside.result == "met" and inside.window_end == SETUP + timedelta(days=89)
    past = evaluate(RULE, SETUP, today, _days(70, 21), SETUP + timedelta(94))
    assert past.result == "not_met" and past.days_met == 20


def test_a_gap_is_no_use_and_an_unknown_day_may_still_count() -> None:
    today = SETUP + timedelta(days=25)
    # Ten days known, five of them with no data: the window can still reach 21.
    usage = _days(0, 5)
    known = SETUP + timedelta(days=9)
    found = evaluate(RULE, SETUP, today, usage, known)
    assert found.result in ("monitoring", "at_risk")
    assert found.inputs["days_missing"] == 5 and found.inputs["days_known"] == 10
    # The same days with nothing received after them cannot be "not met" yet.
    assert evaluate(RULE, SETUP, today, {}, None).result == "monitoring"


def test_not_met_once_no_window_can_be_reached() -> None:
    rule = UsageRule(min_minutes=240, percent=70, window_days=30, within_days=30)
    known = SETUP + timedelta(days=9)
    found = evaluate(rule, SETUP, SETUP + timedelta(10), {}, known)
    assert found.result == "not_met" and found.inputs["spare_days"] == -1
    close = evaluate(rule, SETUP, SETUP + timedelta(10), {}, SETUP + timedelta(days=8))
    assert close.result == "at_risk" and close.inputs["spare_days"] == 0


def test_the_period_closes_after_the_grace_days() -> None:
    known = SETUP + timedelta(days=79)
    waiting = evaluate(RULE, SETUP, SETUP + timedelta(days=96), _days(68, 12), known)
    assert waiting.result != "not_met"  # the last days may still arrive
    closed = evaluate(RULE, SETUP, SETUP + timedelta(days=97), _days(68, 12), known)
    assert closed.result == "not_met" and closed.inputs["period_closed"]


def test_at_risk_below_the_spare_days() -> None:
    rule = UsageRule(min_minutes=240, percent=50, window_days=10, within_days=10)
    known = SETUP + timedelta(days=4)
    # Five needed; none of five known days count; five unknown days left: no spare day.
    assert evaluate(rule, SETUP, SETUP + timedelta(5), {}, known).result == "at_risk"
    assert evaluate(rule, SETUP, SETUP + timedelta(5), _days(0, 3), known).result == "monitoring"


def test_today_and_later_are_never_known() -> None:
    found = evaluate(RULE, SETUP, SETUP + timedelta(days=5), _days(0, 30), SETUP + timedelta(29))
    assert found.result == "monitoring" and found.days_met == 5


# ---- the service -----------------------------------------------------------------------


class Rig:
    def __init__(self, *, usage: MakerSystem | None = None) -> None:
        self.clock = datetime(2026, 9, 10, 15, 0, tzinfo=UTC)
        self.store = MemoryComplianceStore()
        self.orders = KnownOrders(
            {
                ORDER: DeliveredOrder(
                    id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), delivered_on=SETUP
                )
            }
        )
        self.serials = KnownSerials({(ORDER, "E0601"): "SN-FIXTURE-1"})
        self.rules = FixedRules(RULE)
        self.coaching = SentCoaching()
        self.items = RaisedItems()
        self.service = ComplianceService(
            self.store,
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=self.orders,
            rules=self.rules,
            serials=self.serials,
            branches=FixedBranches(),
            usage=usage,
            coaching=self.coaching,
            queue=self.items,
            now=lambda: self.clock,
        )

    async def device(self, patient_reference: str = "") -> UUID:
        made = await self.service.monitor(
            TENANT,
            USER,
            contact_id=CONTACT,
            order_id=ORDER,
            item_code="e0601",
            patient_reference=patient_reference,
        )
        return made.id

    def on(self, day: date) -> None:
        self.clock = datetime(day.year, day.month, day.day, 15, 0, tzinfo=UTC)


async def test_a_device_is_monitored_once_from_its_delivery() -> None:
    rig = Rig()
    device_id = await rig.device()
    device = await rig.service.device(TENANT, device_id)
    assert device.setup_on == SETUP and device.serial == "SN-FIXTURE-1"
    assert device.item_code == "E0601" and device.status == "monitoring"
    with pytest.raises(ConflictError, match="already monitored"):
        await rig.device()
    with pytest.raises(ValidationError, match="not an item"):
        await rig.service.monitor(TENANT, USER, contact_id=CONTACT, order_id=ORDER, item_code="X")
    other = uuid4()
    rig.orders.orders[other] = DeliveredOrder(
        id=other, contact_id=uuid4(), codes=frozenset({"E0601"})
    )
    with pytest.raises(ValidationError, match="not the contact's"):
        await rig.service.monitor(
            TENANT, USER, contact_id=CONTACT, order_id=other, item_code="E0601"
        )
    waiting = uuid4()
    rig.orders.orders[waiting] = DeliveredOrder(
        id=waiting, contact_id=CONTACT, codes=frozenset({"E0601"})
    )
    with pytest.raises(ValidationError, match="not delivered"):
        await rig.service.monitor(
            TENANT, USER, contact_id=CONTACT, order_id=waiting, item_code="E0601"
        )
    with pytest.raises(ValidationError, match="future"):
        await rig.service.monitor(
            TENANT,
            USER,
            contact_id=CONTACT,
            order_id=waiting,
            item_code="E0601",
            setup_on=date(2026, 9, 11),
        )
    with pytest.raises(NotFoundError):
        await rig.service.device(OTHER, device_id)


async def test_usage_is_kept_once_per_day_and_evaluated_again() -> None:
    rig = Rig()
    device_id = await rig.device()
    rig.on(SETUP + timedelta(days=22))
    days = [(SETUP + timedelta(days=i), 300) for i in range(20)]
    after = await rig.service.record_usage(TENANT, device_id, days)
    assert after.status == "monitoring" and after.fetched_through == SETUP + timedelta(19)
    # A day typed again replaces the one kept; late days make it met.
    late = [(SETUP + timedelta(days=19), 100), (SETUP + timedelta(days=20), 300)]
    after = await rig.service.record_usage(TENANT, device_id, late)
    assert after.status == "monitoring"
    after = await rig.service.record_usage(TENANT, device_id, [(SETUP + timedelta(21), 300)])
    assert after.status == "met" and after.met_on == SETUP + timedelta(days=29)
    usage = await rig.service.usage(TENANT, device_id, SETUP + timedelta(19), None)
    assert (usage[0].day, usage[0].minutes) == (SETUP + timedelta(19), 100)
    windows = await rig.service.windows(TENANT, device_id)
    assert windows[0].result == "met" and windows[0].rule_version == 2
    assert await rig.service.evaluate(TENANT, device_id) == after
    assert len(await rig.service.windows(TENANT, device_id)) == len(windows)  # unchanged
    with pytest.raises(ValidationError, match="between the setup day and yesterday"):
        await rig.service.record_usage(TENANT, device_id, [(SETUP + timedelta(22), 300)])
    with pytest.raises(ValidationError, match="twice"):
        day = SETUP + timedelta(days=2)
        await rig.service.record_usage(TENANT, device_id, [(day, 1), (day, 2)])
    history = await rig.service.history(TENANT, device_id)
    assert [(m.to_status, m.origin) for m in history] == [
        ("monitoring", "person"),
        ("met", "system"),
    ]


async def test_days_are_the_branchs_days() -> None:
    rig = Rig()
    device_id = await rig.device()
    rig.clock = datetime(2026, 9, 11, 3, 0, tzinfo=UTC)  # still 10 September in Chicago
    with pytest.raises(ValidationError, match="yesterday"):
        await rig.service.record_usage(TENANT, device_id, [(date(2026, 9, 10), 300)])
    await rig.service.record_usage(TENANT, device_id, [(date(2026, 9, 9), 300)])


async def test_at_risk_and_not_met_raise_one_item_and_coaching_waits_to_be_switched_on() -> None:
    rig = Rig()
    rig.rules.rule_now = UsageRule(240, 50, 10, 10, at_risk_slack_days=2)
    device_id = await rig.device()
    rig.on(SETUP + timedelta(days=6))
    zeros = [(SETUP + timedelta(days=i), 0) for i in range(5)]
    risky = await rig.service.record_usage(TENANT, device_id, zeros)
    assert risky.status == "at_risk" and rig.items.raised == [(device_id, AT_RISK)]
    assert rig.coaching.sent == []  # coaching is off by default
    await rig.service.save_settings(TENANT, USER, coaching=True, alerts=True)
    await rig.service.evaluate(TENANT, device_id)
    await rig.service.evaluate(TENANT, device_id)
    assert rig.coaching.sent == [device_id] and len(rig.items.raised) == 1
    failed = await rig.service.record_usage(TENANT, device_id, [(SETUP + timedelta(5), 0)])
    assert failed.status == "not_met"
    assert rig.items.raised == [(device_id, AT_RISK), (device_id, NOT_MET)]


async def test_without_an_approved_rule_nothing_is_decided() -> None:
    rig = Rig()
    rig.rules.rule_now = None
    device_id = await rig.device()
    rig.on(SETUP + timedelta(days=40))
    after = await rig.service.record_usage(TENANT, device_id, [(SETUP, 0)])
    assert after.status == "monitoring" and await rig.service.windows(TENANT, device_id) == []


async def test_only_a_person_ends_monitoring_and_ended_is_the_end() -> None:
    rig = Rig()
    device_id = await rig.device()
    with pytest.raises(ValidationError, match="say why"):
        await rig.service.end(TENANT, USER, device_id, "")
    ended = await rig.service.end(TENANT, USER, device_id, "Returned")
    assert ended.status == "ended" and ended.status_reason == "Returned"
    with pytest.raises(ConflictError):
        await rig.service.end(TENANT, USER, device_id, "Again")
    with pytest.raises(ConflictError, match="no longer"):
        await rig.service.record_usage(TENANT, device_id, [(SETUP, 300)])
    assert (await rig.service.evaluate(TENANT, device_id)).status == "ended"
    await rig.device()  # a new device for the same item may be monitored again


async def test_usage_is_fetched_from_the_makers_system_by_serial() -> None:
    fake = MakerSystem()
    fake.add_device("PT-FIXTURE", "SN-OTHER")
    rig = Rig(usage=fake)
    with pytest.raises(ValidationError, match="no device with this serial"):
        await rig.device("PT-FIXTURE")
    made = fake.add_device("PT-FIXTURE", "SN-FIXTURE-1")
    device_id = await rig.device("PT-FIXTURE")
    device = await rig.service.device(TENANT, device_id)
    assert device.device_reference == made.reference
    rig.on(SETUP + timedelta(days=10))
    assert await rig.service.fetch(TENANT) == 10
    assert await rig.service.fetch(TENANT) == 0  # the same days again change nothing
    fetched = await rig.service.device(TENANT, device_id)
    assert fetched.fetched_through == SETUP + timedelta(days=9)
    assert len(await rig.service.usage(TENANT, device_id, None, None)) == 10
    assert await rig.service.evaluate_all(TENANT) in (0, 1)


async def test_an_orders_devices_and_merges() -> None:
    rig = Rig()
    device_id = await rig.device()
    assert [d.id for d in await rig.service.met_for_order(TENANT, ORDER)] == [device_id]
    kept = uuid4()
    await FollowContactMerges(rig.store).contact_merged(TENANT, kept, CONTACT)
    assert (await rig.service.device(TENANT, device_id)).contact_id == kept
    found, total = await rig.service.devices(TENANT, q="e0601", setup_from=SETUP, setup_to=SETUP)
    assert total == 1 and found[0].id == device_id
    with pytest.raises(ValidationError, match="before their start"):
        await rig.service.devices(TENANT, setup_from=SETUP, setup_to=SETUP - timedelta(days=1))
