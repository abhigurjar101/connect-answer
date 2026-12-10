"""Intake accuracy on the screens: the organization's switches with a preview before a
change, the accuracy panel of one order, and cancelling the remaining attempts.

A switch is changed only by an owner or an administrator of the organization. The preview
changes nothing: it says what the change would do to the open orders ("these 3 sends would
now wait for a person"). Every change is written to the organization's audit log with the
switches that changed (names only, no patient data).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import ATTEMPTS_CANCELLED, HELD, Engine
from connect.modules.intake.application.ports import AccuracyStore, Store
from connect.modules.intake.domain.accuracy import (
    BUILTIN_OVER,
    DELAY_TOLD,
    SEND_CHANNELS,
    AccuracySettings,
    Attempts,
    CaseAccuracy,
    OpenWork,
    PreviewLine,
    SendChannel,
    accuracy_json,
    attempts,
    changed_keys,
    clean_accuracy,
    conflicts_of,
    episode_key,
    hours_since,
    legacy,
    waits_for_person,
)
from connect.modules.intake.domain.accuracy import (
    preview as preview_change,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.request_tracking import ReminderPlan
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from connect.platform.common.time import utcnow

Origin = Literal["today", "saved"]


@dataclass(frozen=True, slots=True)
class AccuracyView:
    settings: AccuracySettings
    origin: Origin
    """`today`: nothing was saved, so today's behavior applies (an organization live before
    these switches). `saved`: the organization's own (new organizations start saved with
    the new defaults)."""


class AccuracyDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        accuracy: AccuracyStore | None,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._accuracy = accuracy
        self._audit = audit
        self._now = now

    def _kept(self) -> AccuracyStore:
        if self._accuracy is None:
            raise ServiceUnavailableError("Intake's accuracy switches are not set up here")
        return self._accuracy

    async def view(self, tenant_id: UUID) -> AccuracyView:
        found = await self._kept().get(tenant_id)
        return AccuracyView(found or legacy(), "saved" if found is not None else "today")

    async def _work(self, tenant_id: UUID) -> list[OpenWork]:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            return []
        found: list[OpenWork] = []
        cases = [
            case
            for case in await self._store.work_cases(tenant_id, finished_limit=0)
            if case.state not in ("done", "closed")
        ]
        # Which open orders follow the built-in process, read together as the pass does.
        plans = await self._engine.processes.plans(cases, agent)
        now = self._now()
        for case in cases:
            episode = episode_key(case.stage, case.step_since)
            messages = await self._store.messages(tenant_id, case.id)
            ahead = {
                m.channel
                for m in messages
                if m.audience == "patient" and m.status == "scheduled" and m.scheduled_by is None
            }
            if case.state == "waiting" and case.waiting_for == "patient":
                ahead |= {"text", "email"}
            found.append(
                OpenWork(
                    case_id=case.id,
                    number=case.number,
                    level=agent.settings.level(case.owner),
                    waiting_on_doctor=case.state == "waiting" and case.waiting_for == "doctor",
                    patient_sends_ahead=tuple(sorted(ahead)),
                    patient_conflict=bool(await self._engine.patient_problems(case)),
                    benefit_conflicts=len(conflicts_of(case.eligibility_facts)),
                    stage=case.stage,
                    state=case.state,
                    waiting_for=case.waiting_for,
                    hours_in_step=hours_since(case.step_since, now),
                    has_patient=case.patient_id is not None,
                    builtin=plans[case.id].applied is None,
                    delay_told=f"{DELAY_TOLD}{episode}" in case.marks,
                    overdue_said=f"{BUILTIN_OVER}{episode}" in case.marks,
                )
            )
        return found

    async def preview(self, tenant_id: UUID, proposed: AccuracySettings) -> tuple[PreviewLine, ...]:
        """What saving `proposed` would do to the open orders. Nothing is changed."""
        current = (await self.view(tenant_id)).settings
        return preview_change(current, clean_accuracy(proposed), await self._work(tenant_id))

    async def save(
        self, tenant_id: UUID, actor: Actor, proposed: AccuracySettings, *, now: datetime
    ) -> tuple[AccuracyView, tuple[PreviewLine, ...]]:
        """Save the switches. Only an owner or an administrator may. The preview of what
        changed is returned and the change is audited."""
        if not actor.administrator:
            raise PermissionDeniedError(
                "only an owner or an administrator changes Intake's safety switches"
            )
        cleaned = clean_accuracy(proposed)
        before = (await self.view(tenant_id)).settings
        lines = await self.preview(tenant_id, cleaned)
        await self._kept().save(tenant_id, cleaned, at=now, by=actor.user_id)
        changed = changed_keys(before, cleaned)
        if self._audit is not None and changed:
            data = accuracy_json(cleaned)
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action="intake.accuracy_changed",
                    target_type="intake_accuracy",
                    target_id=str(tenant_id),
                    detail={
                        "changed": ",".join(changed)[:500],
                        "send_allowed": ",".join(sorted(cleaned.send_allowed)) or "none",
                        "conflicting_benefits": cleaned.conflicting_benefits,
                        "wrong_patient_stop": cleaned.wrong_patient_stop,
                        "delivery_review": cleaned.delivery_review,
                        "fax_checks": cleaned.fax_checks,
                        "internal_npi_no_fax": cleaned.internal_npi_no_fax,
                        "payer_guess_review": cleaned.payer_guess_review,
                        "after_last_attempt": str(data["after_last_attempt"]),
                        "delay_notice": cleaned.delay_notice,
                        "delay_notice_days": cleaned.delay_notice_days,
                        "delivery_follow_up": cleaned.delivery_follow_up,
                        "delivery_follow_up_days": cleaned.delivery_follow_up_days,
                        "builtin_overdue": cleaned.builtin_overdue,
                        "builtin_hours": ",".join(
                            f"{stage}={hours}" for stage, hours in cleaned.builtin_hours
                        )[:500],
                        "orders_affected": sum(line.count for line in lines),
                    },
                )
            )
        saved = replace(cleaned, saved=True, updated_at=now, updated_by=actor.user_id)
        return AccuracyView(saved, "saved"), lines

    async def case(self, tenant_id: UUID, case_id: UUID) -> CaseAccuracy:
        """The accuracy panel of one order. Only reads."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        agent = await self._store.agent(tenant_id)
        settings = await self._engine.accuracy_settings(tenant_id)
        npi = (
            next((item for item in case.checks_run.rx.items if item.key == "npi"), None)
            if case.checks_run is not None
            else None
        )
        doctor: Attempts | None = None
        patient: list[tuple[str, Attempts]] = []
        messages = await self._store.messages(tenant_id, case.id)
        if agent is not None:
            plan = _plan(case, agent.settings.doctor_reminders)
            if case.stage == "documents" or case.attempts or case.waiting_for == "doctor":
                sent = len(
                    {
                        m.attempt
                        for m in messages
                        if m.audience == "doctor" and m.kind == "doctor_request" and m.sent_at
                    }
                )
                doctor = attempts(
                    max(sent, case.attempts if case.waiting_for == "doctor" else sent),
                    plan.reminders,
                    cancelled=f"{ATTEMPTS_CANCELLED}doctor" in case.marks,
                )
            kinds: dict[str, set[int]] = {}
            for m in messages:
                if m.audience == "patient" and m.sent_at is not None:
                    kinds.setdefault(m.kind, set()).add(m.attempt)
            for kind, tries in sorted(kinds.items()):
                label = next((v for k, v in MESSAGE_LABEL.items() if k == kind), kind)
                patient.append(
                    (
                        str(label),
                        attempts(
                            len(tries),
                            agent.settings.patient_reminders,
                            cancelled=f"{ATTEMPTS_CANCELLED}patient" in case.marks,
                        ),
                    )
                )
        level = agent.settings.level(case.owner) if agent is not None else "shadow"
        waiting: tuple[SendChannel, ...] = tuple(
            channel for channel in SEND_CHANNELS if waits_for_person(level, channel, settings)
        )
        problems = await self._engine.patient_problems(case)
        holds = tuple(sorted(m.removeprefix(HELD) for m in case.marks if m.startswith(HELD)))
        return CaseAccuracy(
            npi_reason=npi.reason if npi is not None else "",
            npi_words=npi.reason_label if npi is not None else "",
            npi_internal=npi is not None and npi.internal,
            benefit_conflicts=conflicts_of(case.eligibility_facts),
            benefits_mode=settings.conflicting_benefits,
            patient_problems=problems,
            patient_stop=settings.wrong_patient_stop and bool(problems),
            doctor_attempts=doctor,
            patient_attempts=tuple(patient),
            delivery_holds=holds,
            send_waiting=waiting,
        )

    async def cancel(
        self, tenant_id: UUID, case_id: UUID, actor: Actor, who: str, reason: str
    ) -> Case:
        """Cancel the remaining attempts, when the organization's policy lets this person."""
        settings = await self._engine.accuracy_settings(tenant_id)
        if settings.who_may_cancel == "admin" and not actor.administrator:
            raise PermissionDeniedError(
                "your organization lets only an owner or an administrator cancel attempts"
            )
        return await self._engine.cancel_attempts(tenant_id, case_id, who, reason, by=actor.user_id)


def _plan(case: Case, reminders: int) -> ReminderPlan:
    """This order's doctor reminders: its own count when a person set one."""
    own = case.doctor_request.reminders
    return ReminderPlan(
        reminders=own if own is not None else reminders,
        days=0,
        text_patient=False,
        own=own is not None,
    )
