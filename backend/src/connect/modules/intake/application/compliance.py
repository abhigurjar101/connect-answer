"""The compliance monitor: four lists of what is about to run out on active orders, and
asking the doctor for what renews it.

One call builds every list: the orders, the cases and the compliance requests are read
once each. A request goes the way a request for missing documents goes, through the
engine, so the team member's level and Shadow are respected. A row is never asked twice
within the client's reminder interval.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Checkpoint, Engine, isolated
from connect.modules.intake.application.ports import IntakeAgent, Outside, Store
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.compliance import (
    COMPLIANCE_LISTS,
    QUEUED,
    ComplianceList,
    ComplianceRow,
    OrderFacts,
    compliance_rows,
    may_ask_automatically,
    may_send_again,
    request_line,
)
from connect.modules.intake.domain.contact_hours import zone
from connect.modules.intake.domain.messages import SentMessage, initials
from connect.modules.intake.domain.workflow import compliance_rules, may
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

KEY_PREFIX = "compliance:"
COUNTED = frozenset({"sent", "delivered", "queued", "held"})
"""A request with one of these statuses counts as asked: held by Shadow too, so a pass at
Shadow does not fill the timeline."""


@dataclass(frozen=True, slots=True)
class Monitor:
    lists: dict[ComplianceList, list[ComplianceRow]]
    usage_connected: bool
    soon_days: dict[ComplianceList, int]
    auto: bool
    shadow: bool
    """Document Chaser is at Shadow: requests are held, not sent."""
    interval_days: int
    due_days: int = 14
    """Days before the end at which a row becomes Renewal due or Expiring."""


@dataclass(frozen=True, slots=True)
class SendResult:
    sent: int
    """Requests that went to a doctor (one per order)."""
    held: int
    """Held by Shadow."""
    skipped: tuple[str, ...]
    """Row keys not asked: asked within the interval, or no longer due."""
    problems: tuple[str, ...]


def _asked(messages: Sequence[SentMessage]) -> list[tuple[str, datetime]]:
    """Every row key a request asked for, with when. A request names its rows in its key."""
    return [
        (key, message.created_at)
        for message in messages
        if message.status in COUNTED and message.key.startswith(KEY_PREFIX)
        for key in message.key.removeprefix(KEY_PREFIX).split("|")
    ]


def last_sent(messages: Sequence[SentMessage]) -> dict[str, datetime]:
    """When each row key was last asked."""
    found: dict[str, datetime] = {}
    for key, at in _asked(messages):
        found[key] = max(found.get(key, at), at)
    return found


def times_asked(messages: Sequence[SentMessage]) -> dict[str, int]:
    """How many times each row key was asked."""
    return dict(Counter(key for key, _at in _asked(messages)))


class ComplianceDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        outside: Outside,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._outside = outside
        self._now = now

    async def monitor(self, tenant_id: UUID) -> Monitor:
        agent = await self._agent(tenant_id)
        settings = agent.settings
        rules = compliance_rules(settings)
        orders = await self._store.active_orders(tenant_id)
        # Every case an active order or a chart-notes date can come from, with no cap (B3).
        cases = await self._store.compliance_cases(tenant_id)
        by_order: dict[UUID, Case] = {}
        notes_seen: dict[UUID, date] = {}
        today = self._now().astimezone(zone(settings.time_zone)).date()
        for case in cases:
            if case.order_id is not None and case.state != "closed":
                by_order.setdefault(case.order_id, case)
            if case.patient_id is not None and any(
                doc.kind == "chart_notes" for doc in case.documents
            ):
                seen = case.created_at.date()
                notes_seen[case.patient_id] = max(notes_seen.get(case.patient_id, seen), seen)
        approvals: dict[UUID, list[tuple[str, str]]] = {}
        for auth in await self._engine.auths.approved(tenant_id):
            approvals.setdefault(auth.order_id, []).append((auth.number, auth.ends))
        facts: list[OrderFacts] = []
        for order in orders:
            case = by_order.get(order.id)
            if case is None:
                continue
            facts.append(
                OrderFacts(
                    case_id=case.id,
                    order_id=order.id,
                    order_number=order.number,
                    patient_id=order.patient_id,
                    patient=initials(
                        case.value("patient_first_name"), case.value("patient_last_name")
                    ),
                    codes=tuple(item.hcpcs for item in order.items),
                    made_on=order.created_at.date(),
                    authorization_number=order.authorization_number,
                    authorization_ends=order.authorization_expires,
                    approvals=tuple(approvals.get(order.id, ())),
                    signed_date=order.signed_date,
                    order_date=order.order_date,
                    length_of_need=order.extras.length_of_need,
                    doctor=order.physician_name,
                )
            )
        requests = await self._store.compliance_messages(tenant_id)
        lists = compliance_rows(
            facts,
            rules,
            today,
            notes_seen=notes_seen,
            last_sent=last_sent(requests),
            times_asked=times_asked(requests),
            queued=frozenset(
                mark.removeprefix(QUEUED)
                for case in by_order.values()
                for mark in case.marks
                if mark.startswith(QUEUED)
            ),
        )
        # No device data source is connected: the usage list stays empty.
        return Monitor(
            lists=lists,
            usage_connected=self._outside.usage is not None,
            soon_days=dict(rules.soon_days),
            auto=settings.compliance_auto,
            due_days=rules.due_days,
            shadow=may(settings.level("document_chaser"), "doctor_request") == "stop",
            interval_days=settings.doctor_reminder_days,
        )

    async def ask(
        self,
        tenant_id: UUID,
        actor: Actor | None,
        keys: Sequence[str],
        *,
        checkpoint: Checkpoint | None = None,
    ) -> SendResult:
        """Ask the doctor for the rows chosen. One request per order lists all its rows. A
        row asked within the reminder interval is skipped. Each order is held while it is
        asked, and its requests are read again then, so two people asking at once fax the
        doctor once. With a checkpoint (the background pass) each order is its own unit."""
        wanted = list(dict.fromkeys(key.strip() for key in keys if key.strip()))
        if not wanted:
            raise ValidationError("choose at least one row")
        if len(wanted) > 200:
            raise ValidationError("choose at most 200 rows at once")
        monitor = await self.monitor(tenant_id)
        rows = {row.key: row for found in monitor.lists.values() for row in found}
        now = self._now()
        skipped: list[str] = []
        by_case: dict[UUID, list[ComplianceRow]] = {}
        for key in wanted:
            row = rows.get(key)
            if row is None or row.kind == "usage":
                skipped.append(key)
                continue
            if not may_send_again(row.last_sent, now, monitor.interval_days):
                skipped.append(key)
                continue
            by_case.setdefault(row.case_id, []).append(row)
        if actor is not None and not by_case and skipped:
            raise ValidationError(
                f"Nothing to send: each row chosen was asked in the last "
                f"{monitor.interval_days} days, or is no longer due."
            )
        sent = held = 0
        problems: list[str] = []
        for case_id, chosen in by_case.items():

            async def one(case_id: UUID = case_id, chosen: list[ComplianceRow] = chosen) -> str:
                return await self._ask_order(
                    tenant_id, case_id, chosen, now, monitor.interval_days, actor is not None
                )

            outcome = await isolated(checkpoint, "compliance_order", case_id, one)
            if outcome in ("held", "sent"):
                # A request that went (or was held at Shadow) leaves the queue.
                await self._mark(tenant_id, case_id, [row.key for row in chosen], queued=False)
            if outcome is None:
                problems.append(f"Order {chosen[0].order_number}: it could not be sent now.")
            elif outcome == "held":
                held += 1
            elif outcome == "sent":
                sent += 1
            elif outcome == "skipped":
                skipped.extend(row.key for row in chosen)
            else:
                problems.append(f"Order {chosen[0].order_number}: {outcome}")
        return SendResult(sent, held, tuple(skipped), tuple(problems))

    async def queue(self, tenant_id: UUID, keys: Sequence[str], *, queued: bool = True) -> int:
        """Put rows in the queue to send later in one go, or take them out. Only rows on
        the monitor now that a request can be sent for. Returns how many changed."""
        wanted = list(dict.fromkeys(key.strip() for key in keys if key.strip()))
        if not wanted:
            raise ValidationError("choose at least one row")
        if len(wanted) > 200:
            raise ValidationError("choose at most 200 rows at once")
        monitor = await self.monitor(tenant_id)
        rows = {row.key: row for found in monitor.lists.values() for row in found}
        by_case: dict[UUID, list[str]] = {}
        for key in wanted:
            row = rows.get(key)
            if row is None or row.kind == "usage":
                raise ValidationError("a row chosen is no longer on the monitor")
            if row.queued != queued:
                by_case.setdefault(row.case_id, []).append(key)
        for case_id, chosen in by_case.items():
            await self._mark(tenant_id, case_id, chosen, queued=queued)
        return sum(len(chosen) for chosen in by_case.values())

    async def queued_keys(self, tenant_id: UUID) -> list[str]:
        monitor = await self.monitor(tenant_id)
        return [row.key for found in monitor.lists.values() for row in found if row.queued]

    async def _mark(
        self, tenant_id: UUID, case_id: UUID, keys: Sequence[str], *, queued: bool
    ) -> None:
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            return
        marks = {f"{QUEUED}{key}" for key in keys}
        after = case.marks | marks if queued else case.marks - marks
        if after != case.marks:
            await self._store.save_case(replace(case, marks=frozenset(after)))

    async def _ask_order(
        self,
        tenant_id: UUID,
        case_id: UUID,
        chosen: Sequence[ComplianceRow],
        now: datetime,
        interval_days: int,
        by_person: bool = True,
    ) -> str:
        """One request to the doctor of one order: "sent", "held", "skipped" when another
        request went for these rows in the meantime, or the problem in words."""
        await self._store.lock_case(tenant_id, case_id)
        fresh = last_sent(await self._store.messages(tenant_id, case_id))
        rows = [row for row in chosen if may_send_again(fresh.get(row.key), now, interval_days)]
        if not rows:
            return "skipped"
        key = KEY_PREFIX + "|".join(row.key for row in rows)
        try:
            message = await self._engine.compliance_request(
                tenant_id,
                case_id,
                [request_line(row) for row in rows],
                key=key,
                by_person=by_person,
            )
        except (ValidationError, ConflictError) as error:
            return str(error)
        return "held" if message.status == "held" else "sent"

    async def auto(
        self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> SendResult | None:
        """On the background pass: send every due row, only when the client switched on
        "send compliance requests automatically". Rows asked within the interval wait. A
        row is asked at most three times, and not once it is overdue by more than 60 days
        (`may_ask_automatically`): then a person decides."""
        agent = await self._store.agent(tenant_id)
        if agent is None or not agent.settings.compliance_auto:
            return None
        monitor = await self.monitor(tenant_id)
        now = self._now()
        keys = [
            row.key
            for name in COMPLIANCE_LISTS
            if name != "usage"
            for row in monitor.lists[name]
            if may_ask_automatically(row, now, monitor.interval_days)
        ]
        if not keys:
            return None
        return await self.ask(tenant_id, None, keys, checkpoint=checkpoint)

    async def _agent(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent
