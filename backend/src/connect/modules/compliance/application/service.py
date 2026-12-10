"""The compliance use cases: monitored devices, daily usage, evaluations against the usage
pattern a person approved, and the jobs that fetch usage and evaluate; and the work around
a device: the makers' systems (adding a patient, reports, therapy detail), reports read
for a person to accept, notes, follow-ups, orders made from compliance, long-term checks,
a second trial, and bucket upkeep.

Who may do it is decided before the call, by the route's permission. Every call names the
organization; a record of another organization is answered as not found. `_move` is the
only way a device's status changes, with a history line. The model proposes, code
decides: the answer comes from `domain.evaluation`, and every evaluation that changed is
kept with the rule version and its inputs. A report's reading only proposes days: nothing
is kept as usage until a person accepts them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.integrations.ports import (
    OutsideSystemError,
    TherapyDay,
    UsageData,
    UsagePatient,
)
from connect.modules.compliance.application.ports import (
    Branches,
    Coaching,
    ComplianceOrderDraft,
    Contacts,
    Facts,
    Files,
    Maker,
    Makers,
    OrderFacts,
    OrderMaker,
    Orders,
    PatientEmail,
    Patients,
    ReportReader,
    ReportReadError,
    Rules,
    Serials,
    Store,
    WorkQueue,
)
from connect.modules.compliance.domain.devices import (
    BUCKETS,
    LIVE,
    Device,
    DeviceIssue,
    DeviceMove,
    DeviceStatus,
    Origin,
    Settings,
    UsageDay,
    UsageSource,
    Window,
    check_device_move,
    check_minutes,
    clean_codes,
    clean_follow_up_days,
    clean_reference,
)
from connect.modules.compliance.domain.evaluation import Evaluation, evaluate
from connect.modules.compliance.domain.work import (
    MAX_READ_TRIES,
    MAX_SUBJECT,
    RETRY_AFTER,
    FollowUp,
    LongTermCheck,
    Note,
    ProposedDay,
    Report,
    Therapy,
    check_proposed,
    clean_text,
    long_term_result,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_DAYS = 400
DEFAULT_TIME_ZONE = "America/New_York"
REFETCH_DAYS = 3
"""Days already fetched that are asked for again, for data the maker's system sends late."""
COACH_EVERY = timedelta(days=7)
REPORT_DAYS = 30
"""The days a maker's report covers when a person names none."""
AT_RISK = "compliance_at_risk"
NOT_MET = "compliance_not_met"
FOLLOW_UP = "compliance_follow_up"
REPORT_UNREAD = "compliance_report_unread"
LONG_TERM_LOW = "compliance_long_term_low"
"""The kinds of "Needs you" item compliance raises."""
FACETS_SCAN = 2000
"""The most devices read to filter by what other modules keep (doctor, payer, plan type,
technician); the page is cut from those that fit."""
LOCAL_MAKER = "default"
"""The name of a maker's system given straight to the service (tests, a developer's
machine)."""


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo(DEFAULT_TIME_ZONE)


def order_id_for(device_id: UUID, why: str) -> UUID:
    """The id of an order a device makes for a reason: the same each time, so a second try
    can never make a second order."""
    return uuid5(NAMESPACE_URL, f"connect:compliance:{device_id}:{why}")


def _therapy(device_id: UUID, day: TherapyDay, now: datetime) -> Therapy:
    return Therapy(
        device_id=device_id,
        day=day.day,
        minutes=check_minutes(day.minutes),
        received_at=now,
        ahi=day.ahi,
        leak_median=day.leak_median,
        leak_95=day.leak_95,
        pressure_median=day.pressure_median,
        pressure_95=day.pressure_95,
        pressure_max=day.pressure_max,
        hourly=day.hourly if len(day.hourly) == 24 else (),
        settings=dict(day.settings),
        central_ai=day.central_ai,
        obstructive_ai=day.obstructive_ai,
        unknown_ai=day.unknown_ai,
        rera_index=day.rera_index,
    )


class ComplianceService:
    def __init__(
        self,
        store: Store,
        *,
        contacts: Contacts,
        orders: Orders,
        rules: Rules,
        serials: Serials | None = None,
        branches: Branches | None = None,
        usage: UsageData | None = None,
        makers: Makers | None = None,
        coaching: Coaching | None = None,
        queue: WorkQueue | None = None,
        patients: Patients | None = None,
        files: Files | None = None,
        reader: ReportReader | None = None,
        order_maker: OrderMaker | None = None,
        email: PatientEmail | None = None,
        facts: Facts | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._contacts = contacts
        self._orders = orders
        self._rules = rules
        self._serials = serials
        self._branches = branches
        self._usage = usage
        self._makers = makers
        self._coaching = coaching
        self._queue = queue
        self._patients = patients
        self._files = files
        self._reader = reader
        self._order_maker = order_maker
        self._email = email
        self._facts = facts
        self._now = now
        self._new_id = new_id

    @property
    def connected(self) -> bool:
        """Whether a device maker's system may be set up here at all."""
        return self._usage is not None or self._makers is not None

    @property
    def reads_reports(self) -> bool:
        return self._reader is not None and self._files is not None

    async def today(self, tenant_id: UUID, branch_id: UUID | None) -> date:
        name = await self._branches.time_zone(tenant_id, branch_id) if self._branches else ""
        return self._now().astimezone(_zone(name)).date()

    # ---- the makers' systems -----------------------------------------------------------

    async def makers(self, tenant_id: UUID) -> list[Maker]:
        """Every maker's system the organization can use, and whether it is set up."""
        found: list[Maker] = []
        if self._usage is not None:
            found.append(Maker(LOCAL_MAKER, "Device maker's system", self._usage))
        if self._makers is not None:
            found.extend(await asyncio.to_thread(self._makers.makers, tenant_id))
        return found

    async def _systems(self, tenant_id: UUID) -> dict[str, UsageData]:
        return {m.name: m.system for m in await self.makers(tenant_id) if m.system is not None}

    @staticmethod
    def _pick(device: Device, systems: dict[str, UsageData]) -> UsageData | None:
        if device.maker:
            return systems.get(device.maker)
        return next(iter(systems.values())) if len(systems) == 1 else None

    async def _system(self, device: Device) -> tuple[str, UsageData]:
        systems = await self._systems(device.tenant_id)
        system = self._pick(device, systems)
        if system is None:
            raise IntegrationNotConfigured(
                "the device maker's system is not set up for this organization"
            )
        name = device.maker or next(iter(systems))
        return name, system

    # ---- devices -----------------------------------------------------------------------

    async def device(self, tenant_id: UUID, device_id: UUID) -> Device:
        found = await self._store.get_device(tenant_id, device_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that device is not in your records")
        return found

    async def _locked(self, tenant_id: UUID, device_id: UUID) -> Device:
        found = await self._store.lock_device(tenant_id, device_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that device is not in your records")
        return found

    async def devices(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[DeviceStatus] = (),
        contact_id: UUID | None = None,
        order_id: UUID | None = None,
        setup_from: date | None = None,
        setup_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
        removed: bool | None = None,
        issue: DeviceIssue | None = None,
        branch_id: UUID | None = None,
        maker: str | None = None,
        prescriber_npi: str = "",
        payer_id: str = "",
        plan_type: str = "",
        technician_id: UUID | None = None,
    ) -> tuple[list[Device], int]:
        """The devices that fit, newest setup first. A doctor, payer, plan type or
        technician is matched on what the modules around compliance keep, over at most
        `FACETS_SCAN` devices."""
        if setup_from is not None and setup_to is not None and setup_to < setup_from:
            raise ValidationError("the end of the dates is before their start")
        today = await self.today(tenant_id, branch_id) if issue is not None else None
        limit = max(1, min(limit, MAX_PAGE))
        offset = max(0, offset)
        facets = bool(prescriber_npi or payer_id or plan_type or technician_id)

        async def read(page_limit: int, page_offset: int) -> tuple[list[Device], int]:
            return await self._store.devices(
                tenant_id,
                q=" ".join(q.split())[:80],
                statuses=tuple(statuses),
                contact_id=contact_id,
                order_id=order_id,
                setup_from=setup_from,
                setup_to=setup_to,
                limit=page_limit,
                offset=page_offset,
                removed=removed,
                issue=issue,
                today=today,
                branch_id=branch_id,
                maker=maker,
            )

        if not facets:
            return await read(limit, offset)
        if self._facts is None:
            raise IntegrationNotConfigured("filtering by order and coverage is not set up")
        found, _total = await read(FACETS_SCAN, 0)
        facts = await self._facts.facts(tenant_id, found, today or self._now().date())

        def fits(device: Device) -> bool:
            fact = facts.get(device.id, OrderFacts())
            return (
                (not prescriber_npi or fact.prescriber_npi == prescriber_npi)
                and (not payer_id or fact.primary_payer_id == payer_id)
                and (not plan_type or fact.plan_type.lower() == plan_type.lower())
                and (technician_id is None or fact.technician_id == technician_id)
            )

        kept = [d for d in found if fits(d)]
        return kept[offset : offset + limit], len(kept)

    async def device_facts(
        self, tenant_id: UUID, device_ids: Sequence[UUID]
    ) -> list[tuple[Device, OrderFacts, Window | None, int]]:
        """What the old grids showed beside each device: the facts other modules keep
        (with the order's referral source, facility, marketing rep and STAT), the newest
        evaluation and the days of use kept. Devices of another organization are
        left out."""
        devices: list[Device] = []
        for device_id in dict.fromkeys(device_ids):
            found = await self._store.get_device(tenant_id, device_id)
            if found is not None and found.tenant_id == tenant_id:
                devices.append(found)
        if not devices:
            return []
        ids = [d.id for d in devices]
        facts = (
            await self._facts.facts(tenant_id, devices, self._now().date(), details=True)
            if self._facts is not None
            else {}
        )
        windows = await self._store.latest_windows(tenant_id, ids)
        days = await self._store.usage_days(tenant_id, ids)
        return [
            (d, facts.get(d.id, OrderFacts()), windows.get(d.id), days.get(d.id, 0))
            for d in devices
        ]

    async def filter_choices(self, tenant_id: UUID) -> list[tuple[Device, OrderFacts]]:
        """The live devices with their facts, for the dashboard filter's choices."""
        found, _total = await self._store.devices(
            tenant_id,
            q="",
            statuses=tuple(sorted(LIVE)),
            contact_id=None,
            order_id=None,
            setup_from=None,
            setup_to=None,
            limit=FACETS_SCAN,
            offset=0,
        )
        if self._facts is None:
            return [(d, OrderFacts()) for d in found]
        facts = await self._facts.facts(tenant_id, found, self._now().date())
        return [(d, facts.get(d.id, OrderFacts())) for d in found]

    async def mark_long_term(self, tenant_id: UUID, by: UUID, device_id: UUID) -> Device:
        """A person moves a met device to long-term tracking (the old "Mark as Long
        Term"): its first check is due after the settings' period."""
        device = await self._locked(tenant_id, device_id)
        if device.status != "met":
            raise ConflictError("only a device that met its pattern goes to long-term tracking")
        if device.long_term_since is not None:
            raise ConflictError("the device is already under long-term tracking")
        settings = await self.settings(tenant_id)
        today = await self.today(tenant_id, device.branch_id)
        now = self._now()
        marked = replace(
            device,
            long_term_since=today,
            next_check_on=today + timedelta(days=settings.long_term_every_days),
            updated_at=now,
        )
        await self._store.save_device(marked)
        await self._store.add_move(
            DeviceMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                device_id=device.id,
                from_status=device.status,
                to_status=device.status,
                at=now,
                origin="person",
                by_user=by,
                reason="Marked as long term",
            )
        )
        return marked

    async def history(self, tenant_id: UUID, device_id: UUID) -> list[DeviceMove]:
        await self.device(tenant_id, device_id)
        return await self._store.moves(tenant_id, device_id)

    async def windows(self, tenant_id: UUID, device_id: UUID, limit: int = 50) -> list[Window]:
        await self.device(tenant_id, device_id)
        return await self._store.windows(tenant_id, device_id, limit=max(1, min(limit, MAX_PAGE)))

    async def usage(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> list[UsageDay]:
        if start is not None and end is not None and end < start:
            raise ValidationError("the end of the dates is before their start")
        await self.device(tenant_id, device_id)
        return await self._store.usage(tenant_id, device_id, start, end)

    async def _find_device_reference(
        self, system: UsageData | None, patient_reference: str, serial: str
    ) -> str:
        if system is None or not patient_reference:
            return ""
        try:
            found = await asyncio.to_thread(system.devices, patient_reference=patient_reference)
        except OutsideSystemError:
            return ""
        if serial:
            matched = [d for d in found if d.serial == serial]
            if len(matched) == 1:
                return matched[0].reference
            if found:
                raise ValidationError(
                    "the device maker's system knows no device with this serial for the patient"
                )
            return ""
        return found[0].reference if len(found) == 1 else ""

    async def monitor(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        item_code: str,
        setup_on: date | None = None,
        patient_reference: str = "",
        maker: str = "",
    ) -> Device:
        """Start watching a delivered device of the contact's order. The setup day is the
        delivery day unless a person names another; the serial comes from inventory. The
        maker's system is the one named, or the only one set up."""
        state = await self._contacts.state(tenant_id, contact_id)
        if not state.found:
            raise ValidationError("that contact is not in your records")
        if state.merged:
            raise ValidationError("that contact was merged into another; use the one kept")
        order = await self._orders.order(tenant_id, order_id)
        if order is None:
            raise ValidationError("that order is not in your records")
        if order.contact_id != contact_id:
            raise ValidationError("that order is not the contact's")
        code = "".join(item_code.split()).upper()
        if code not in order.codes:
            raise ValidationError(f"{code[:20]} is not an item of the order")
        day = setup_on or order.delivered_on
        if day is None:
            raise ValidationError("the order is not delivered: give the setup day")
        today = await self.today(tenant_id, order.branch_id)
        if day > today:
            raise ValidationError("the setup day cannot be in the future")
        systems = await self._systems(tenant_id)
        chosen = maker.strip()
        if chosen and chosen not in systems:
            raise ValidationError("that maker's system is not set up for this organization")
        if not chosen and len(systems) == 1:
            chosen = next(iter(systems))
        serial = await self._serials.serial(tenant_id, order_id, code) if self._serials else ""
        patient = clean_reference(patient_reference)
        now = self._now()
        device = Device(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            order_id=order_id,
            item_code=code,
            setup_on=day,
            status="monitoring",
            created_at=now,
            updated_at=now,
            branch_id=order.branch_id,
            serial=serial,
            patient_reference=patient,
            device_reference=await self._find_device_reference(
                systems.get(chosen), patient, serial
            ),
            created_by=by,
            maker=chosen,
        )
        return await self._start(device, by)

    async def _start(self, device: Device, by: UUID) -> Device:
        await self._store.add_device(device)
        await self._store.add_move(
            DeviceMove(
                id=self._new_id(),
                tenant_id=device.tenant_id,
                device_id=device.id,
                from_status=None,
                to_status="monitoring",
                at=device.created_at,
                origin="person",
                by_user=by,
                reason="Second trial" if device.trial > 1 else "",
            )
        )
        await self._schedule(device, "monitoring")
        return await self.evaluate(device.tenant_id, device.id)

    async def _move(
        self,
        device: Device,
        to: DeviceStatus,
        *,
        origin: Origin,
        by: UUID | None = None,
        reason: str = "",
        changed: Device | None = None,
    ) -> Device:
        cleaned = check_device_move(device.status, to, reason)
        now = self._now()
        moved = replace(changed or device, status=to, status_reason=cleaned, updated_at=now)
        await self._store.save_device(moved)
        await self._store.add_move(
            DeviceMove(
                id=self._new_id(),
                tenant_id=device.tenant_id,
                device_id=device.id,
                from_status=device.status,
                to_status=to,
                at=now,
                origin=origin,
                by_user=by,
                reason=cleaned,
            )
        )
        await self._schedule(moved, to)
        return moved

    async def end(self, tenant_id: UUID, by: UUID, device_id: UUID, reason: str) -> Device:
        """A person stops watching a device (returned, changed, no longer needed)."""
        device = await self._locked(tenant_id, device_id)
        return await self._move(device, "ended", origin="person", by=by, reason=reason)

    async def settings(self, tenant_id: UUID) -> Settings:
        return await self._store.settings(tenant_id) or Settings(tenant_id=tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        coaching: bool,
        alerts: bool,
        follow_up_days: dict[str, int] | None = None,
        order_when_met: bool | None = None,
        met_order_type: str | None = None,
        met_order_codes: Sequence[str] | None = None,
        long_term: bool | None = None,
        long_term_every_days: int | None = None,
        long_term_orders: bool | None = None,
        report_every_days: int | None = None,
    ) -> Settings:
        """A value left out keeps the one saved."""
        before = await self.settings(tenant_id)
        every = (
            before.long_term_every_days if long_term_every_days is None else long_term_every_days
        )
        if not 7 <= every <= 366:
            raise ValidationError("a long-term check is every 7 to 366 days")
        reports = before.report_every_days if report_every_days is None else report_every_days
        if not 0 <= reports <= 366:
            raise ValidationError("reports are downloaded every 0 to 366 days")
        kind = before.met_order_type if met_order_type is None else met_order_type.strip()
        if len(kind) > 40:
            raise ValidationError("an order type is at most 40 characters")
        saved = Settings(
            tenant_id=tenant_id,
            coaching=coaching,
            alerts=alerts,
            updated_at=self._now(),
            updated_by=by,
            follow_up_days=before.follow_up_days
            if follow_up_days is None
            else clean_follow_up_days(follow_up_days),
            order_when_met=before.order_when_met if order_when_met is None else order_when_met,
            met_order_type=kind,
            met_order_codes=before.met_order_codes
            if met_order_codes is None
            else clean_codes(met_order_codes),
            long_term=before.long_term if long_term is None else long_term,
            long_term_every_days=every,
            long_term_orders=before.long_term_orders
            if long_term_orders is None
            else long_term_orders,
            report_every_days=reports,
        )
        await self._store.save_settings(saved)
        return saved

    # ---- usage -------------------------------------------------------------------------

    async def record_usage(
        self,
        tenant_id: UUID,
        device_id: UUID,
        days: Sequence[tuple[date, int]],
        *,
        source: UsageSource = "manual",
    ) -> Device:
        """Keep each day's use once per device (a day given again replaces it), then
        evaluate again. Days before setup or from today on are refused."""
        device = await self._locked(tenant_id, device_id)
        if not device.live:
            raise ConflictError("the device is no longer monitored")
        today = await self.today(tenant_id, device.branch_id)
        if len(days) > MAX_DAYS:
            raise ValidationError(f"at most {MAX_DAYS} days at once")
        seen: set[date] = set()
        rows: list[UsageDay] = []
        for day, minutes in days:
            if day in seen:
                raise ValidationError(f"{day} is given twice")
            seen.add(day)
            if day < device.setup_on or day >= today:
                raise ValidationError(f"{day} is not between the setup day and yesterday")
            rows.append(UsageDay(device.id, day, check_minutes(minutes), source, self._now()))
        await self._store.put_usage(rows)
        if rows and source in ("manual", "report"):
            last = max(r.day for r in rows)
            if device.fetched_through is None or last > device.fetched_through:
                device = replace(device, fetched_through=last, updated_at=self._now())
                await self._store.save_device(device)
        return await self.evaluate(tenant_id, device_id)

    async def fetch(self, tenant_id: UUID) -> int:
        """Ask the maker's system for each live device's days since the last asked (and a
        few before, for late data), up to yesterday, with the therapy detail. Returns how
        many days were kept."""
        systems = await self._systems(tenant_id)
        if not systems:
            return 0
        kept = 0
        for device in await self._store.live_devices(tenant_id):
            system = self._pick(device, systems)
            if not device.device_reference or system is None:
                continue
            kept += await self._fetch_one(device, system)
        return kept

    async def _fetch_one(self, device: Device, system: UsageData) -> int:
        today = await self.today(device.tenant_id, device.branch_id)
        end = today - timedelta(days=1)
        start = device.setup_on
        if device.fetched_through is not None:
            start = max(start, device.fetched_through - timedelta(days=REFETCH_DAYS - 1))
        if end < start:
            return 0
        try:
            found = await asyncio.to_thread(
                system.therapy, device_reference=device.device_reference, start=start, end=end
            )
        except OutsideSystemError:
            return 0
        now = self._now()
        days = [d for d in found if start <= d.day <= end]
        rows = [UsageDay(device.id, d.day, check_minutes(d.minutes), "vendor", now) for d in days]
        kept = await self._store.put_usage(rows)
        await self._store.put_therapy([_therapy(device.id, d, now) for d in days])
        locked = await self._locked(device.tenant_id, device.id)
        await self._store.save_device(replace(locked, fetched_through=end, updated_at=now))
        return kept

    async def therapy(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> list[Therapy]:
        if start is not None and end is not None and end < start:
            raise ValidationError("the end of the dates is before their start")
        await self.device(tenant_id, device_id)
        return await self._store.therapy(tenant_id, device_id, start, end)

    # ---- evaluation --------------------------------------------------------------------

    async def evaluate(self, tenant_id: UUID, device_id: UUID) -> Device:
        """Evaluate the device against the current usage pattern for its payer and code.
        With no approved pattern nothing is decided. An evaluation that changed is kept;
        the status follows it; at risk and not met raise a "Needs you" item once each time
        the device enters them; at risk sends a coaching message when the settings say."""
        device = await self._locked(tenant_id, device_id)
        if not device.live:
            return device
        today = await self.today(tenant_id, device.branch_id)
        rule = await self._rules.rule(tenant_id, device.contact_id, device.item_code, today)
        if rule is None:
            return device
        rows = await self._store.usage(tenant_id, device.id, None, None)
        found = evaluate(
            rule,
            device.setup_on,
            today,
            {r.day: r.minutes for r in rows},
            device.fetched_through,
        )
        await self._keep(device, found, rule.rule_set_id, rule.version)
        settings = await self.settings(tenant_id)
        changed = device
        if found.result == "met":
            changed = replace(changed, met_on=found.window_end)
        if found.result != device.status:
            device = await self._move(
                device,
                found.result,
                origin="system",
                reason=f"{found.days_met} of {found.days_required} days from"
                f" {found.window_start} to {found.window_end}",
                changed=changed,
            )
        elif changed != device:
            device = replace(changed, updated_at=self._now())
            await self._store.save_device(device)
        return await self._after(device, found, settings, today)

    async def _keep(
        self, device: Device, found: Evaluation, rule_set_id: UUID | None, version: int
    ) -> None:
        latest = await self._store.windows(device.tenant_id, device.id, limit=1)
        same = latest and (
            latest[0].result,
            latest[0].window_start,
            latest[0].days_met,
            latest[0].rule_version,
            latest[0].rule_set_id,
        ) == (found.result, found.window_start, found.days_met, version, rule_set_id)
        if same:
            return
        await self._store.add_window(
            Window(
                id=self._new_id(),
                tenant_id=device.tenant_id,
                device_id=device.id,
                evaluated_at=self._now(),
                result=found.result,
                window_start=found.window_start,
                window_end=found.window_end,
                days_required=found.days_required,
                days_met=found.days_met,
                rule_set_id=rule_set_id,
                rule_version=version,
                inputs=dict(found.inputs),
            )
        )

    async def _after(
        self, device: Device, found: Evaluation, settings: Settings, today: date
    ) -> Device:
        now = self._now()
        if device.status in ("at_risk", "not_met") and device.alerted_status != device.status:
            if settings.alerts and self._queue is not None and not device.removed:
                words = (
                    "is at risk of not meeting" if device.status == "at_risk" else "did not meet"
                )
                await self._queue.raise_item(
                    device,
                    AT_RISK if device.status == "at_risk" else NOT_MET,
                    f"The {device.item_code} device {words} its usage pattern:"
                    f" {found.days_met} of {found.days_required} days",
                )
            device = replace(device, alerted_status=device.status, updated_at=now)
            await self._store.save_device(device)
        elif device.status in ("monitoring", "met") and device.alerted_status:
            device = replace(device, alerted_status="", updated_at=now)
            await self._store.save_device(device)
        if (
            device.status == "at_risk"
            and settings.coaching
            and self._coaching is not None
            and (device.coached_at is None or now - device.coached_at >= COACH_EVERY)
        ):
            await self._coaching.coach(
                device, {"days_met": found.days_met, "days_required": found.days_required}
            )
            device = replace(device, coached_at=now, updated_at=now)
            await self._store.save_device(device)
        if device.status == "met":
            device = await self._when_met(device, settings, today)
        return device

    async def _when_met(self, device: Device, settings: Settings, today: date) -> Device:
        """Long-term tracking starts, and the follow-on order is made, when the settings
        say. Each once."""
        if settings.long_term and device.long_term_since is None:
            device = replace(
                device,
                long_term_since=today,
                next_check_on=today + timedelta(days=settings.long_term_every_days),
                updated_at=self._now(),
            )
            await self._store.save_device(device)
        if settings.order_when_met and device.met_order_id is None and not device.removed:
            device = await self._order_met(device, settings, None)
        return device

    async def evaluate_all(self, tenant_id: UUID) -> int:
        """Evaluate every live device. Returns how many changed status."""
        moved = 0
        for device in await self._store.live_devices(tenant_id):
            after = await self.evaluate(tenant_id, device.id)
            if after.status != device.status:
                moved += 1
        return moved

    async def met_for_order(self, tenant_id: UUID, order_id: UUID) -> list[Device]:
        """The order's devices, for billing and paperwork to read whether usage was met."""
        found, _total = await self._store.devices(
            tenant_id,
            q="",
            statuses=(),
            contact_id=None,
            order_id=order_id,
            setup_from=None,
            setup_to=None,
            limit=MAX_PAGE,
            offset=0,
        )
        return found

    # ---- bucket upkeep -----------------------------------------------------------------

    async def to_error(self, tenant_id: UUID, by: UUID, device_id: UUID, reason: str) -> Device:
        """A person moves a device whose data is wrong to error: it is not fetched or
        evaluated until put back."""
        device = await self._locked(tenant_id, device_id)
        return await self._move(device, "error", origin="person", by=by, reason=reason)

    async def restore(self, tenant_id: UUID, by: UUID, device_id: UUID) -> Device:
        """A person puts a device in error back to monitoring; it is evaluated again."""
        device = await self._locked(tenant_id, device_id)
        if device.status != "error":
            raise ConflictError("only a device in error is put back")
        await self._move(device, "monitoring", origin="person", by=by, reason="Put back")
        return await self.evaluate(tenant_id, device_id)

    async def remove(self, tenant_id: UUID, by: UUID, device_id: UUID, reason: str) -> Device:
        """A person takes a device out of its bucket (an open order, say): it is still
        evaluated, but left off the bucket lists, raises no item and gets no follow-up."""
        device = await self._locked(tenant_id, device_id)
        if not device.live:
            raise ConflictError("the device is not in a bucket")
        cleaned = clean_text(" ".join(reason.split()), "reason", 500)
        if device.removed:
            raise ConflictError("the device is already out of its bucket")
        moved = replace(
            device, removed_reason=cleaned, removed_at=self._now(), updated_at=self._now()
        )
        await self._store.save_device(moved)
        return moved

    async def put_in_bucket(self, tenant_id: UUID, by: UUID, device_id: UUID) -> Device:
        device = await self._locked(tenant_id, device_id)
        if not device.removed:
            raise ConflictError("the device is in its bucket")
        back = replace(device, removed_reason="", removed_at=None, updated_at=self._now())
        await self._store.save_device(back)
        return back

    async def counts(self, tenant_id: UUID, branch_id: UUID | None = None) -> dict[str, int]:
        """Devices by bucket (taken out of their bucket apart), follow-ups due by today and
        reports waiting for a person."""
        found = await self._store.counts(tenant_id, branch_id)
        today = await self.today(tenant_id, branch_id)
        _due, total = await self._store.follow_ups(
            tenant_id,
            device_id=None,
            open_only=True,
            due_by=today,
            assignee_id=None,
            limit=1,
            offset=0,
        )
        found["follow_ups_due"] = total
        return found

    async def upkeep(self, tenant_id: UUID) -> int:
        """The nightly pass: evaluate every live device, raise the follow-ups that are due,
        make the long-term checks that are due, download the makers' reports that are due
        and read the reports waiting. Returns how many things it handled."""
        handled = await self.evaluate_all(tenant_id)
        handled += await self.raise_due_follow_ups(tenant_id)
        handled += await self.check_long_term(tenant_id)
        handled += await self.download_due_reports(tenant_id)
        handled += await self.read_queued(tenant_id)
        return handled

    # ---- second trial ------------------------------------------------------------------

    async def second_trial(
        self, tenant_id: UUID, by: UUID, device_id: UUID, *, setup_on: date, reason: str = ""
    ) -> Device:
        """After a not met first trial, a person starts a second one: the first is ended,
        and a new period starts from the new setup day, linked to the first."""
        first = await self._locked(tenant_id, device_id)
        if first.status != "not_met":
            raise ConflictError("a second trial starts only after the first was not met")
        if first.trial > 1:
            raise ConflictError("this is already a second trial")
        today = await self.today(tenant_id, first.branch_id)
        if setup_on > today:
            raise ValidationError("the setup day cannot be in the future")
        if setup_on <= first.setup_on:
            raise ValidationError("the second trial starts after the first one's setup day")
        why = " ".join(reason.split())[:400]
        await self._move(
            first,
            "ended",
            origin="person",
            by=by,
            reason="Second trial started" + (f": {why}" if why else ""),
        )
        now = self._now()
        second = replace(
            first,
            id=self._new_id(),
            setup_on=setup_on,
            status="monitoring",
            status_reason="",
            created_at=now,
            updated_at=now,
            fetched_through=None,
            met_on=None,
            alerted_status="",
            coached_at=None,
            created_by=by,
            source="person",
            legacy_id=None,
            trial=2,
            first_trial_id=first.id,
            removed_reason="",
            removed_at=None,
            met_order_id=None,
            long_term_since=None,
            next_check_on=None,
        )
        return await self._start(second, by)

    # ---- the maker's system: adding the patient, reports -------------------------------

    async def add_at_maker(
        self, tenant_id: UUID, by: UUID, device_id: UUID, maker: str = ""
    ) -> Device:
        """A person adds the patient and the device at the maker's system. The device must
        have its serial; one the maker's system knows already is refused."""
        device = await self._locked(tenant_id, device_id)
        if not device.live:
            raise ConflictError("the device is no longer monitored")
        if device.device_reference:
            raise ConflictError("the device maker's system knows this device already")
        if not device.serial:
            raise ValidationError("no serial on file: the maker's system needs the serial")
        if maker:
            device = replace(device, maker=maker)
        name, system = await self._system(device)
        facts = (
            await self._patients.patient(tenant_id, device.contact_id) if self._patients else None
        )
        if facts is None:
            raise ValidationError("that contact is not in your records")
        try:
            enrolment = await asyncio.to_thread(
                system.add_patient,
                UsagePatient(
                    reference=str(device.contact_id),
                    first_name=facts.first_name,
                    last_name=facts.last_name,
                    birth_date=facts.birth_date,
                    serial=device.serial,
                    item_code=device.item_code,
                    setup_on=device.setup_on,
                ),
            )
        except OutsideSystemError as error:
            raise ServiceUnavailableError(
                "the device maker's system did not add the patient; try again later"
            ) from error
        now = self._now()
        added = replace(
            device,
            maker=name,
            patient_reference=clean_reference(enrolment.patient_reference),
            device_reference=clean_reference(enrolment.device_reference),
            enrolled_at=now,
            updated_at=now,
        )
        await self._store.save_device(added)
        return added

    async def download_report(
        self,
        tenant_id: UUID,
        by: UUID | None,
        device_id: UUID,
        *,
        start: date | None = None,
        end: date | None = None,
    ) -> Report:
        """Fetch the maker's compliance report and file it as a document of the contact,
        linked to the order. Not read: the maker's days come through the feed."""
        device = await self.device(tenant_id, device_id)
        if not device.device_reference or not device.patient_reference:
            raise ConflictError("the device maker's system does not know this device yet")
        if self._files is None:
            raise IntegrationNotConfigured("documents are not connected here")
        _name, system = await self._system(device)
        today = await self.today(tenant_id, device.branch_id)
        last = end or today - timedelta(days=1)
        first = start or max(device.setup_on, last - timedelta(days=REPORT_DAYS - 1))
        if last < first:
            raise ValidationError("the end of the dates is before their start")
        if last >= today:
            raise ValidationError("a report runs up to yesterday at the latest")
        try:
            found = await asyncio.to_thread(
                system.report,
                patient_reference=device.patient_reference,
                device_reference=device.device_reference,
                start=first,
                end=last,
            )
        except OutsideSystemError as error:
            raise ServiceUnavailableError(
                "the device maker's system did not give the report; try again later"
            ) from error
        document_id = await self._files.keep(
            tenant_id,
            by,
            contact_id=device.contact_id,
            order_id=device.order_id,
            title=f"Compliance report {device.item_code} {first} to {last}",
            data=found.data,
            content_type=found.content_type,
        )
        report = Report(
            id=self._new_id(),
            tenant_id=tenant_id,
            device_id=device.id,
            document_id=document_id,
            origin="maker",
            created_at=self._now(),
            created_by=by,
            start=first,
            end=last,
        )
        await self._store.add_report(report)
        return report

    async def download_due_reports(self, tenant_id: UUID) -> int:
        """For the scheduler: the maker's report of each connected live device whose last
        one is older than the setting says. Nothing when the setting is 0."""
        settings = await self.settings(tenant_id)
        if settings.report_every_days <= 0 or self._files is None:
            return 0
        systems = await self._systems(tenant_id)
        if not systems:
            return 0
        every = timedelta(days=settings.report_every_days)
        made = 0
        for device in await self._store.live_devices(tenant_id):
            if not device.device_reference or self._pick(device, systems) is None:
                continue
            kept = [
                r for r in await self._store.reports(tenant_id, device.id) if r.origin == "maker"
            ]
            if kept and self._now() - kept[0].created_at < every:
                continue
            try:
                await self.download_report(tenant_id, None, device.id)
            except ServiceUnavailableError, ValidationError, ConflictError:
                continue
            made += 1
        return made

    # ---- reports read for a person -----------------------------------------------------

    async def reports(self, tenant_id: UUID, device_id: UUID) -> list[Report]:
        await self.device(tenant_id, device_id)
        return await self._store.reports(tenant_id, device_id)

    async def _report(self, tenant_id: UUID, report_id: UUID) -> Report:
        found = await self._store.get_report(tenant_id, report_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that report is not in your records")
        return found

    async def add_report(
        self,
        tenant_id: UUID,
        by: UUID,
        device_id: UUID,
        *,
        document_id: UUID | None = None,
        title: str = "",
        data: bytes = b"",
        content_type: str = "",
    ) -> Report:
        """A maker's report a person gives to be read: one already on file for the contact
        or the order (a fax, say), or a file uploaded now and filed with the contact. It is
        read straight away; a failure is tried again later."""
        device = await self.device(tenant_id, device_id)
        if not device.live:
            raise ConflictError("the device is no longer monitored")
        if self._files is None:
            raise IntegrationNotConfigured("documents are not connected here")
        if document_id is not None:
            found = await self._files.read(tenant_id, document_id)
            owners = {("contact", device.contact_id), ("order", device.order_id)}
            if found is None or not (found.owners & owners):
                raise ValidationError("that document is not the contact's or the order's")
            origin = "document"
        else:
            if not data:
                raise ValidationError("give the report's file or choose a document")
            document_id = await self._files.keep(
                tenant_id,
                by,
                contact_id=device.contact_id,
                order_id=device.order_id,
                title=title.strip()[:200] or f"Compliance report {device.item_code}",
                data=data,
                content_type=content_type,
            )
            origin = "upload"
        now = self._now()
        report = Report(
            id=self._new_id(),
            tenant_id=tenant_id,
            device_id=device.id,
            document_id=document_id,
            origin=origin,
            created_at=now,
            created_by=by,
            read_status="queued",
            next_try_at=now,
        )
        await self._store.add_report(report)
        return await self._read(report, device)

    async def _read(self, report: Report, device: Device) -> Report:
        """Try reading once. The days found become proposals; a failure is tried again
        after a while, and after the last try the report is parked for a person."""
        now = self._now()
        if self._reader is None or self._files is None:
            parked = replace(
                report,
                read_status="not_read",
                next_try_at=None,
                problem="Reading reports is not set up here: type the days from the report.",
            )
            await self._store.save_report(parked)
            return parked
        problem = ""
        days: tuple[ProposedDay, ...] = ()
        try:
            stored = await self._files.read(report.tenant_id, report.document_id)
            if stored is None:
                raise ReportReadError("the document is no longer on file")
            proposed = await asyncio.to_thread(
                self._reader.read, data=stored.data, content_type=stored.content_type
            )
            today = await self.today(report.tenant_id, device.branch_id)
            days = check_proposed(proposed, device.setup_on, today)
            if not days:
                problem = "No day of use from the setup day to yesterday was found."
        except (ReportReadError, OutsideSystemError) as error:
            problem = str(error)[:300] or "The report could not be read."
        if not problem:
            done = replace(
                report,
                read_status="proposed",
                attempts=report.attempts + 1,
                next_try_at=None,
                problem="",
                proposed=days,
            )
            await self._store.save_report(done)
            return done
        attempts = report.attempts + 1
        if attempts >= MAX_READ_TRIES:
            parked = replace(
                report, read_status="failed", attempts=attempts, next_try_at=None, problem=problem
            )
            await self._store.save_report(parked)
            settings = await self.settings(report.tenant_id)
            if settings.alerts and self._queue is not None:
                await self._queue.raise_item(
                    device,
                    REPORT_UNREAD,
                    f"A compliance report for the {device.item_code} device could not be read:"
                    " type the days or try again",
                )
            return parked
        again = replace(
            report,
            read_status="queued",
            attempts=attempts,
            next_try_at=now + RETRY_AFTER * attempts,
            problem=problem,
        )
        await self._store.save_report(again)
        return again

    async def read_queued(self, tenant_id: UUID) -> int:
        """For the scheduler: read the reports whose next try is due."""
        read = 0
        for report in await self._store.reports_to_read(tenant_id, self._now()):
            device = await self.device(tenant_id, report.device_id)
            if not device.live:
                continue
            await self._read(report, device)
            read += 1
        return read

    async def read_again(self, tenant_id: UUID, by: UUID, report_id: UUID) -> Report:
        report = await self._report(tenant_id, report_id)
        if report.read_status in ("accepted", "proposed"):
            raise ConflictError("the report was read; accept or reject its days")
        device = await self.device(tenant_id, report.device_id)
        return await self._read(
            replace(report, read_status="queued", attempts=0, problem="", proposed=()), device
        )

    async def accept_report(
        self,
        tenant_id: UUID,
        by: UUID,
        report_id: UUID,
        days: Sequence[tuple[date, int]],
        note: str = "",
    ) -> Report:
        """A person accepts the days read (changed where the reading was wrong): they are
        kept as usage from a report and the device is evaluated again."""
        report = await self._report(tenant_id, report_id)
        if report.read_status != "proposed":
            raise ConflictError("only days read and waiting for a person are accepted")
        if not days:
            raise ValidationError("accept at least one day, or reject the reading")
        await self.record_usage(tenant_id, report.device_id, days, source="report")
        decided = replace(
            report,
            read_status="accepted",
            decided_at=self._now(),
            decided_by=by,
            decision_note=" ".join(note.split())[:500],
        )
        await self._store.save_report(decided)
        return decided

    async def reject_report(
        self, tenant_id: UUID, by: UUID, report_id: UUID, reason: str
    ) -> Report:
        report = await self._report(tenant_id, report_id)
        if report.read_status not in ("proposed", "failed", "queued", "not_read"):
            raise ConflictError("the report's days were already decided")
        decided = replace(
            report,
            read_status="rejected",
            next_try_at=None,
            decided_at=self._now(),
            decided_by=by,
            decision_note=clean_text(" ".join(reason.split()), "reason", 500),
        )
        await self._store.save_report(decided)
        return decided

    # ---- notes and email ---------------------------------------------------------------

    async def notes(self, tenant_id: UUID, device_id: UUID) -> list[Note]:
        await self.device(tenant_id, device_id)
        return await self._store.notes(tenant_id, device_id)

    async def add_note(self, tenant_id: UUID, by: UUID, device_id: UUID, body: str) -> Note:
        device = await self.device(tenant_id, device_id)
        note = Note(
            id=self._new_id(),
            tenant_id=tenant_id,
            device_id=device.id,
            body=clean_text(body, "note"),
            created_at=self._now(),
            created_by=by,
        )
        await self._store.add_note(note)
        return note

    async def close_note(
        self, tenant_id: UUID, by: UUID, note_id: UUID, *, closed: bool = True
    ) -> Note:
        """Close an open note, or open a closed one again."""
        note = await self._store.get_note(tenant_id, note_id)
        if note is None or note.tenant_id != tenant_id:
            raise NotFoundError("that note is not in your records")
        if closed != note.open:
            raise ConflictError("the note is closed already" if closed else "the note is open")
        changed = (
            replace(note, closed_at=self._now(), closed_by=by)
            if closed
            else replace(note, closed_at=None, closed_by=None)
        )
        await self._store.save_note(changed)
        return changed

    async def email_patient(
        self, tenant_id: UUID, by: UUID, device_id: UUID, *, subject: str, body: str
    ) -> str:
        """An email a person writes to the contact, through messaging (consent first)."""
        device = await self.device(tenant_id, device_id)
        if self._email is None:
            raise IntegrationNotConfigured("email is not connected here")
        return await self._email.email(
            device, by, clean_text(subject, "subject", MAX_SUBJECT), clean_text(body, "message")
        )

    # ---- follow-ups --------------------------------------------------------------------

    async def _schedule(self, device: Device, bucket: DeviceStatus) -> None:
        """A follow-up from the bucket's schedule when a device enters it; the open ones
        from its earlier bucket are closed, as they no longer apply."""
        if bucket not in BUCKETS and bucket not in ("error", "ended"):
            return
        found, _total = await self._store.follow_ups(
            device.tenant_id,
            device_id=device.id,
            open_only=True,
            due_by=None,
            assignee_id=None,
            limit=MAX_PAGE,
            offset=0,
        )
        now = self._now()
        for old in found:
            if old.origin == "schedule" and old.bucket != bucket:
                await self._store.save_follow_up(
                    replace(
                        old,
                        done_at=now,
                        done_note=f"The device moved to {bucket.replace('_', ' ')}",
                    )
                )
        if bucket not in BUCKETS or device.removed:
            return
        days = (await self.settings(device.tenant_id)).follow_up_days.get(bucket, 0)
        if days <= 0 or any(f.origin == "schedule" and f.bucket == bucket for f in found):
            return
        today = await self.today(device.tenant_id, device.branch_id)
        await self._store.add_follow_up(
            FollowUp(
                id=self._new_id(),
                tenant_id=device.tenant_id,
                device_id=device.id,
                due_on=today + timedelta(days=days),
                created_at=now,
                origin="schedule",
                bucket=bucket,
                note=f"Follow up: {bucket.replace('_', ' ')}",
            )
        )

    async def follow_ups(
        self,
        tenant_id: UUID,
        *,
        device_id: UUID | None = None,
        open_only: bool = True,
        due_by: date | None = None,
        assignee_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FollowUp], int]:
        if device_id is not None:
            await self.device(tenant_id, device_id)
        return await self._store.follow_ups(
            tenant_id,
            device_id=device_id,
            open_only=open_only,
            due_by=due_by,
            assignee_id=assignee_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def add_follow_up(
        self,
        tenant_id: UUID,
        by: UUID,
        device_id: UUID,
        *,
        due_on: date,
        note: str = "",
        assignee_id: UUID | None = None,
    ) -> FollowUp:
        device = await self.device(tenant_id, device_id)
        if device.status == "ended":
            raise ConflictError("the device is no longer monitored")
        follow_up = FollowUp(
            id=self._new_id(),
            tenant_id=tenant_id,
            device_id=device.id,
            due_on=due_on,
            created_at=self._now(),
            origin="person",
            bucket=device.status,
            note=clean_text(note, "note", 1000, required=False),
            assignee_id=assignee_id,
            created_by=by,
        )
        await self._store.add_follow_up(follow_up)
        return follow_up

    async def _follow_up(self, tenant_id: UUID, follow_up_id: UUID) -> FollowUp:
        found = await self._store.get_follow_up(tenant_id, follow_up_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that follow-up is not in your records")
        return found

    async def change_follow_up(
        self,
        tenant_id: UUID,
        by: UUID,
        follow_up_id: UUID,
        *,
        due_on: date,
        note: str,
        assignee_id: UUID | None,
    ) -> FollowUp:
        found = await self._follow_up(tenant_id, follow_up_id)
        if not found.open:
            raise ConflictError("the follow-up is done")
        changed = replace(
            found,
            due_on=due_on,
            note=clean_text(note, "note", 1000, required=False),
            assignee_id=assignee_id,
            raised_at=found.raised_at if due_on == found.due_on else None,
        )
        await self._store.save_follow_up(changed)
        return changed

    async def finish_follow_up(
        self, tenant_id: UUID, by: UUID, follow_up_id: UUID, note: str = ""
    ) -> FollowUp:
        found = await self._follow_up(tenant_id, follow_up_id)
        if not found.open:
            raise ConflictError("the follow-up is done already")
        done = replace(
            found,
            done_at=self._now(),
            done_by=by,
            done_note=clean_text(note, "note", 1000, required=False),
        )
        await self._store.save_follow_up(done)
        return done

    async def raise_due_follow_ups(self, tenant_id: UUID) -> int:
        """For the scheduler: a "Needs you" item for each open follow-up due by today, once."""
        today = await self.today(tenant_id, None)
        raised = 0
        for follow_up in await self._store.due_follow_ups(tenant_id, today):
            device = await self.device(tenant_id, follow_up.device_id)
            if device.removed or device.status == "ended":
                continue
            if self._queue is not None:
                await self._queue.raise_item(
                    device,
                    FOLLOW_UP,
                    f"Follow up the {device.item_code} device"
                    + (f": {follow_up.note[:200]}" if follow_up.note else ""),
                )
            await self._store.save_follow_up(replace(follow_up, raised_at=self._now()))
            raised += 1
        return raised

    # ---- orders made from compliance ---------------------------------------------------

    async def make_order(self, tenant_id: UUID, by: UUID, device_id: UUID) -> Device:
        """A person makes the follow-on order of a device that met its pattern. Made once."""
        device = await self._locked(tenant_id, device_id)
        if device.status != "met":
            raise ConflictError("an order is made from a device that met its pattern")
        if device.met_order_id is not None:
            raise ConflictError("the order was made already")
        return await self._order_met(device, await self.settings(tenant_id), by)

    async def _order_met(self, device: Device, settings: Settings, by: UUID | None) -> Device:
        if self._order_maker is None:
            if by is None:
                return device
            raise IntegrationNotConfigured("orders are not connected here")
        order_id = await self._order_maker.create(
            device.tenant_id,
            ComplianceOrderDraft(
                order_id=order_id_for(device.id, "met"),
                contact_id=device.contact_id,
                codes=settings.met_order_codes or (device.item_code,),
                branch_id=device.branch_id,
                order_type=settings.met_order_type,
                by_user=by,
            ),
        )
        ordered = replace(device, met_order_id=order_id, updated_at=self._now())
        await self._store.save_device(ordered)
        return ordered

    # ---- long-term tracking ------------------------------------------------------------

    async def checks(self, tenant_id: UUID, device_id: UUID) -> list[LongTermCheck]:
        await self.device(tenant_id, device_id)
        return await self._store.checks(tenant_id, device_id)

    async def check_long_term(self, tenant_id: UUID) -> int:
        """For the scheduler: each met device under long-term tracking whose check is due
        is checked over the period since the last one against the rule's minutes and
        share. Low raises a "Needs you" item; met makes an order when the settings say."""
        settings = await self.settings(tenant_id)
        if not settings.long_term:
            return 0
        checked = 0
        every = timedelta(days=settings.long_term_every_days)
        for listed in await self._store.live_devices(tenant_id):
            if listed.status != "met" or listed.next_check_on is None:
                continue
            today = await self.today(tenant_id, listed.branch_id)
            if listed.next_check_on > today:
                continue
            device = await self._locked(tenant_id, listed.id)
            rule = await self._rules.rule(tenant_id, device.contact_id, device.item_code, today)
            due = device.next_check_on or today
            if rule is None:
                await self._store.save_device(replace(device, next_check_on=due + every))
                continue
            start, end = due - every, due - timedelta(days=1)
            rows = await self._store.usage(tenant_id, device.id, start, end)
            result, known, counting, required = long_term_result(
                {r.day: r.minutes for r in rows}, start, end, rule.min_minutes, rule.percent
            )
            order_id: UUID | None = None
            if result == "met" and settings.long_term_orders and self._order_maker is not None:
                order_id = await self._order_maker.create(
                    tenant_id,
                    ComplianceOrderDraft(
                        order_id=order_id_for(device.id, f"long-term:{end.isoformat()}"),
                        contact_id=device.contact_id,
                        codes=settings.met_order_codes or (device.item_code,),
                        branch_id=device.branch_id,
                        order_type=settings.met_order_type,
                    ),
                )
            await self._store.add_check(
                LongTermCheck(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    device_id=device.id,
                    period_start=start,
                    period_end=end,
                    checked_at=self._now(),
                    result=result,
                    days_known=known,
                    days_counting=counting,
                    days_required=required,
                    min_minutes=rule.min_minutes,
                    rule_set_id=rule.rule_set_id,
                    rule_version=rule.version,
                    order_id=order_id,
                )
            )
            if (
                result != "met"
                and settings.alerts
                and self._queue is not None
                and not device.removed
            ):
                await self._queue.raise_item(
                    device,
                    LONG_TERM_LOW,
                    f"The {device.item_code} device's long-term use is low:"
                    f" {counting} of {required} days from {start} to {end}",
                )
            await self._store.save_device(
                replace(device, next_check_on=due + every, updated_at=self._now())
            )
            checked += 1
        return checked
