"""In-memory stand-ins for compliance's store and the modules around it. Invented data."""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from uuid import UUID

from connect.integrations.ports import (
    OutsideSystemError,
    TherapyDay,
    UsageDevice,
    UsageEnrolment,
    UsagePatient,
    UsageReading,
    UsageReport,
)
from connect.modules.compliance.application.ports import (
    ComplianceOrderDraft,
    ContactState,
    DeliveredOrder,
    OrderFacts,
    PatientFacts,
    ReportReadError,
    StoredFile,
)
from connect.modules.compliance.domain.devices import (
    AHI_LIMIT,
    CENTRAL_LIMIT,
    DEVICE_STATUSES,
    ISSUE_DAYS,
    LEAK_LIMIT,
    LIVE,
    NO_DATA_DAYS,
    Device,
    DeviceIssue,
    DeviceMove,
    DeviceStatus,
    Settings,
    UsageDay,
    Window,
)
from connect.modules.compliance.domain.rules import UsageRule
from connect.modules.compliance.domain.work import (
    FollowUp,
    LongTermCheck,
    Note,
    ProposedDay,
    Report,
    Therapy,
)
from connect.platform.common.errors import ConflictError


class FakeFacts:
    """Facts by order id, set by a test."""

    def __init__(self, by_order: Mapping[UUID, OrderFacts] | None = None) -> None:
        self.by_order = dict(by_order or {})
        self.details_asked = False

    async def facts(
        self, tenant_id: UUID, devices: Sequence[Device], today: date, *, details: bool = False
    ) -> dict[UUID, OrderFacts]:
        self.details_asked = details
        return {d.id: self.by_order.get(d.order_id, OrderFacts()) for d in devices}


class MemoryComplianceStore:
    def __init__(self) -> None:
        self.devices_by_id: dict[UUID, Device] = {}
        self.days: dict[tuple[UUID, date], UsageDay] = {}
        self.kept_windows: list[Window] = []
        self.lines: list[DeviceMove] = []
        self.saved_settings: dict[UUID, Settings] = {}
        self.kept_notes: dict[UUID, Note] = {}
        self.kept_follow_ups: dict[UUID, FollowUp] = {}
        self.kept_reports: dict[UUID, Report] = {}
        self.therapy_days: dict[tuple[UUID, date], Therapy] = {}
        self.kept_checks: list[LongTermCheck] = []

    async def add_device(self, device: Device) -> None:
        for other in self.devices_by_id.values():
            if (
                other.order_id == device.order_id
                and other.item_code == device.item_code
                and other.status in LIVE
            ):
                raise ConflictError("this item of the order is already monitored")
        self.devices_by_id[device.id] = device

    async def get_device(self, tenant_id: UUID, device_id: UUID) -> Device | None:
        found = self.devices_by_id.get(device_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_device(self, tenant_id: UUID, device_id: UUID) -> Device | None:
        return await self.get_device(tenant_id, device_id)

    async def save_device(self, device: Device) -> None:
        self.devices_by_id[device.id] = device

    async def devices(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[DeviceStatus],
        contact_id: UUID | None,
        order_id: UUID | None,
        setup_from: date | None,
        setup_to: date | None,
        limit: int,
        offset: int,
        removed: bool | None = None,
        issue: DeviceIssue | None = None,
        today: date | None = None,
        branch_id: UUID | None = None,
        maker: str | None = None,
    ) -> tuple[builtins.list[Device], int]:
        found = [
            d
            for d in self.devices_by_id.values()
            if d.tenant_id == tenant_id
            and (issue is None or self._in_issue(d, issue, today or date.today()))
            and (branch_id is None or d.branch_id == branch_id)
            and (maker is None or d.maker == maker)
            and (removed is None or d.removed == removed)
            and (not statuses or d.status in statuses)
            and (contact_id is None or d.contact_id == contact_id)
            and (order_id is None or d.order_id == order_id)
            and (setup_from is None or d.setup_on >= setup_from)
            and (setup_to is None or d.setup_on <= setup_to)
            and (not q or q.lower() in (d.item_code + d.status_reason).lower())
        ]
        found.sort(key=lambda d: d.setup_on, reverse=True)
        return found[offset : offset + limit], len(found)

    def _mean(self, device: Device, field_name: str, since: date) -> float | None:
        values = [
            getattr(t, field_name)
            for (who, day), t in self.therapy_days.items()
            if who == device.id and day >= since and getattr(t, field_name) is not None
        ]
        return sum(values) / len(values) if values else None

    def _in_issue(self, d: Device, issue: DeviceIssue, today: date) -> bool:
        live = d.live and not d.removed
        recent = any(
            who == d.id and day >= today - timedelta(days=NO_DATA_DAYS) for who, day in self.days
        )
        since = today - timedelta(days=ISSUE_DAYS)
        leak, ahi = self._mean(d, "leak_95", since), self._mean(d, "ahi", since)
        central = self._mean(d, "central_ai", since)
        flags = {
            "therapy": leak is not None and leak > LEAK_LIMIT,
            "ahi": ahi is not None and ahi >= AHI_LIMIT,
            "central_apnea": central is not None and central >= CENTRAL_LIMIT,
        }
        if issue == "no_data":
            return live and not recent
        if issue == "ad_hoc":
            return live and not d.maker and not d.device_reference
        if issue in flags:
            return live and flags[issue]
        if issue == "initial":
            return d.status == "met" and d.long_term_since is None
        if issue == "long_term":
            return d.status == "met" and d.long_term_since is not None
        return live and recent and not any(flags.values())

    async def latest_windows(
        self, tenant_id: UUID, device_ids: Collection[UUID]
    ) -> dict[UUID, Window]:
        found: dict[UUID, Window] = {}
        for window in self.kept_windows:
            if window.device_id in device_ids:
                found[window.device_id] = window
        return found

    async def usage_days(self, tenant_id: UUID, device_ids: Collection[UUID]) -> dict[UUID, int]:
        found: dict[UUID, int] = {}
        for who, _day in self.days:
            if who in device_ids:
                found[who] = found.get(who, 0) + 1
        return found

    async def live_devices(self, tenant_id: UUID) -> builtins.list[Device]:
        return [d for d in self.devices_by_id.values() if d.tenant_id == tenant_id and d.live]

    async def put_usage(self, days: Sequence[UsageDay]) -> int:
        changed = 0
        for day in days:
            before = self.days.get((day.device_id, day.day))
            if before is None or (before.minutes, before.source) != (day.minutes, day.source):
                self.days[(day.device_id, day.day)] = day
                changed += 1
        return changed

    async def usage(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[UsageDay]:
        return sorted(
            (
                d
                for (who, day), d in self.days.items()
                if who == device_id
                and (start is None or day >= start)
                and (end is None or day <= end)
            ),
            key=lambda d: d.day,
        )

    async def add_window(self, window: Window) -> None:
        self.kept_windows.append(window)

    async def windows(
        self, tenant_id: UUID, device_id: UUID, *, limit: int
    ) -> builtins.list[Window]:
        return [w for w in reversed(self.kept_windows) if w.device_id == device_id][:limit]

    async def add_move(self, move: DeviceMove) -> None:
        self.lines.append(move)

    async def moves(self, tenant_id: UUID, device_id: UUID) -> builtins.list[DeviceMove]:
        return [m for m in self.lines if m.device_id == device_id]

    async def settings(self, tenant_id: UUID) -> Settings | None:
        return self.saved_settings.get(tenant_id)

    async def save_settings(self, settings: Settings) -> None:
        self.saved_settings[settings.tenant_id] = settings

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for d in list(self.devices_by_id.values()):
            if d.tenant_id == tenant_id and d.contact_id == from_id:
                self.devices_by_id[d.id] = replace(d, contact_id=to_id)

    # ---- the work around a device ----

    async def add_note(self, note: Note) -> None:
        self.kept_notes[note.id] = note

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        found = self.kept_notes.get(note_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_note(self, note: Note) -> None:
        self.kept_notes[note.id] = note

    async def notes(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Note]:
        return sorted(
            (n for n in self.kept_notes.values() if n.device_id == device_id),
            key=lambda n: n.created_at,
            reverse=True,
        )

    async def add_follow_up(self, follow_up: FollowUp) -> None:
        self.kept_follow_ups[follow_up.id] = follow_up

    async def get_follow_up(self, tenant_id: UUID, follow_up_id: UUID) -> FollowUp | None:
        found = self.kept_follow_ups.get(follow_up_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_follow_up(self, follow_up: FollowUp) -> None:
        self.kept_follow_ups[follow_up.id] = follow_up

    async def follow_ups(
        self,
        tenant_id: UUID,
        *,
        device_id: UUID | None,
        open_only: bool,
        due_by: date | None,
        assignee_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FollowUp], int]:
        found = sorted(
            (
                f
                for f in self.kept_follow_ups.values()
                if f.tenant_id == tenant_id
                and (device_id is None or f.device_id == device_id)
                and (not open_only or f.open)
                and (due_by is None or f.due_on <= due_by)
                and (assignee_id is None or f.assignee_id == assignee_id)
            ),
            key=lambda f: (f.due_on, f.created_at),
        )
        return found[offset : offset + limit], len(found)

    async def due_follow_ups(self, tenant_id: UUID, day: date) -> builtins.list[FollowUp]:
        return [
            f
            for f in self.kept_follow_ups.values()
            if f.tenant_id == tenant_id and f.open and f.raised_at is None and f.due_on <= day
        ]

    async def add_report(self, report: Report) -> None:
        self.kept_reports[report.id] = report

    async def get_report(self, tenant_id: UUID, report_id: UUID) -> Report | None:
        found = self.kept_reports.get(report_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_report(self, report: Report) -> None:
        self.kept_reports[report.id] = report

    async def reports(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Report]:
        return sorted(
            (r for r in self.kept_reports.values() if r.device_id == device_id),
            key=lambda r: r.created_at,
            reverse=True,
        )

    async def reports_to_read(self, tenant_id: UUID, now: datetime) -> builtins.list[Report]:
        return [
            r
            for r in self.kept_reports.values()
            if r.tenant_id == tenant_id
            and r.read_status == "queued"
            and r.next_try_at is not None
            and r.next_try_at <= now
        ]

    async def put_therapy(self, rows: Sequence[Therapy]) -> int:
        for row in rows:
            self.therapy_days[(row.device_id, row.day)] = row
        return len(rows)

    async def therapy(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[Therapy]:
        return sorted(
            (
                t
                for (who, day), t in self.therapy_days.items()
                if who == device_id
                and (start is None or day >= start)
                and (end is None or day <= end)
            ),
            key=lambda t: t.day,
        )

    async def add_check(self, check: LongTermCheck) -> None:
        self.kept_checks.append(check)

    async def checks(self, tenant_id: UUID, device_id: UUID) -> builtins.list[LongTermCheck]:
        return [c for c in reversed(self.kept_checks) if c.device_id == device_id]

    async def counts(self, tenant_id: UUID, branch_id: UUID | None) -> dict[str, int]:
        found: dict[str, int] = dict.fromkeys(DEVICE_STATUSES, 0)
        found["removed"] = 0
        for d in self.devices_by_id.values():
            if d.tenant_id != tenant_id or (branch_id is not None and d.branch_id != branch_id):
                continue
            key = "removed" if d.removed and d.status != "ended" else d.status
            found[key] += 1
        found["reports_to_review"] = sum(
            1 for r in self.kept_reports.values() if r.read_status in ("proposed", "failed")
        )
        return found


@dataclass
class KnownContacts:
    states: dict[UUID, ContactState] = field(default_factory=dict[UUID, ContactState])

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState:
        return self.states.get(contact_id, ContactState(found=False))


@dataclass
class KnownOrders:
    orders: dict[UUID, DeliveredOrder] = field(default_factory=dict[UUID, DeliveredOrder])

    async def order(self, tenant_id: UUID, order_id: UUID) -> DeliveredOrder | None:
        return self.orders.get(order_id)


@dataclass
class KnownSerials:
    serials: dict[tuple[UUID, str], str] = field(default_factory=dict[tuple[UUID, str], str])

    async def serial(self, tenant_id: UUID, order_id: UUID, code: str) -> str:
        return self.serials.get((order_id, code), "")


@dataclass
class FixedRules:
    rule_now: UsageRule | None = None

    async def rule(
        self, tenant_id: UUID, contact_id: UUID, code: str, day: date
    ) -> UsageRule | None:
        return self.rule_now


@dataclass
class FixedBranches:
    zone: str = "America/Chicago"

    async def time_zone(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return self.zone


@dataclass
class SentCoaching:
    sent: list[UUID] = field(default_factory=list[UUID])

    async def coach(self, device: Device, summary: Mapping[str, object]) -> bool:
        self.sent.append(device.id)
        return True


@dataclass
class RaisedItems:
    raised: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def raise_item(self, device: Device, kind: str, summary: str) -> None:
        self.raised.append((device.id, kind))


@dataclass
class MakerSystem:
    """A device maker's system: the devices it knows per patient, 5 hours a day."""

    known: dict[str, list[UsageDevice]] = field(default_factory=dict[str, list[UsageDevice]])
    minutes: int = 300
    down: bool = False
    added: list[UsagePatient] = field(default_factory=list[UsagePatient])

    def add_device(self, patient_reference: str, serial: str) -> UsageDevice:
        device = UsageDevice(reference=f"DEV-{patient_reference}-{serial}", serial=serial)
        self.known.setdefault(patient_reference, []).append(device)
        return device

    def devices(self, *, patient_reference: str) -> Sequence[UsageDevice]:
        return tuple(self.known.get(patient_reference, []))

    def daily_usage(
        self, *, device_reference: str, start: date, end: date
    ) -> Sequence[UsageReading]:
        return tuple(
            UsageReading(day=start + timedelta(days=i), minutes=self.minutes)
            for i in range((end - start).days + 1)
        )

    def therapy(self, *, device_reference: str, start: date, end: date) -> Sequence[TherapyDay]:
        if self.down:
            raise OutsideSystemError("the maker's system is down")
        return tuple(
            TherapyDay(
                day=start + timedelta(days=i),
                minutes=self.minutes,
                ahi=2.5,
                leak_median=4.0,
                leak_95=18.0,
                pressure_median=8.5,
                pressure_95=11.0,
                pressure_max=14.0,
                hourly=tuple([60] * 5 + [0] * 19),
                settings={"mode": "Auto"},
            )
            for i in range((end - start).days + 1)
        )

    def add_patient(self, patient: UsagePatient) -> UsageEnrolment:
        if self.down:
            raise OutsideSystemError("the maker's system is down")
        self.added.append(patient)
        reference = f"PT-{patient.reference[:8]}"
        device = self.add_device(reference, patient.serial)
        return UsageEnrolment(patient_reference=reference, device_reference=device.reference)

    def report(
        self, *, patient_reference: str, device_reference: str, start: date, end: date
    ) -> UsageReport:
        if self.down:
            raise OutsideSystemError("the maker's system is down")
        return UsageReport(name="report.pdf", content_type="application/pdf", data=b"%PDF-1.4 x")


@dataclass
class KnownPatients:
    facts: dict[UUID, PatientFacts] = field(default_factory=dict[UUID, PatientFacts])

    async def patient(self, tenant_id: UUID, contact_id: UUID) -> PatientFacts | None:
        return self.facts.get(contact_id)


@dataclass
class MemoryFiles:
    """Documents: each kept file with the records it belongs to."""

    files: dict[UUID, StoredFile] = field(default_factory=dict[UUID, StoredFile])

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        order_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        document_id = UUID(int=len(self.files) + 1)
        self.files[document_id] = StoredFile(
            content_type=content_type,
            data=data,
            owners=frozenset({("contact", contact_id), ("order", order_id)}),
        )
        return document_id

    async def read(self, tenant_id: UUID, document_id: UUID) -> StoredFile | None:
        return self.files.get(document_id)


@dataclass
class ScriptedReader:
    """Answers each reading in turn: a list of days, or an error's words."""

    answers: list[list[ProposedDay] | str] = field(default_factory=list[list[ProposedDay] | str])
    calls: int = 0

    def read(self, *, data: bytes, content_type: str) -> Sequence[ProposedDay]:
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else "nothing left to read"
        if isinstance(answer, str):
            raise ReportReadError(answer)
        return answer


@dataclass
class MadeOrders:
    made: dict[UUID, ComplianceOrderDraft] = field(default_factory=dict[UUID, ComplianceOrderDraft])

    async def create(self, tenant_id: UUID, draft: ComplianceOrderDraft) -> UUID:
        self.made.setdefault(draft.order_id, draft)
        return draft.order_id


@dataclass
class SentEmails:
    sent: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def email(self, device: Device, by: UUID, subject: str, body: str) -> str:
        self.sent.append((device.id, subject))
        return "sent"
