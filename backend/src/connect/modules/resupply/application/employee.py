"""The resupply AI employee's use cases, on top of resupply's own service.

`ResupplyEmployee` implements resupply's `EmployeeHooks`: before each ask it decides, by the
organization's level, the outbound switch and the contact permission, whether the ask goes
now (Automatic), waits for a person (Suggest), or is only worked out (Shadow, or outbound
off); every attempt keeps the contact permission's reason. It is told when a cycle is due,
confirmed, declined, not now, ordered, unanswered or handed to a person, keeps that once per
cycle, and sends due, contacted, confirmed, declined and no answer to Connect Intelligence
(ids and codes only). Before a reorder is made it keeps one key per patient, period and
items; a second cycle with the same key makes nothing and a person is told.

When the organization does not have the employee (`EmployeeSwitch.on` is False) every hook
answers as if it were not there, so resupply works exactly as before. Who may change the
settings or approve an ask is decided before the call, by the route's permission.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from connect.modules.resupply.application.ports import AskDecision, QuestionStore
from connect.modules.resupply.domain.cycles import Cycle
from connect.modules.resupply.domain.employee import (
    APPROVAL,
    DUPLICATE,
    EMPLOYEE_KEY,
    HANDOFF,
    INTELLIGENCE_KINDS,
    Activity,
    Attempt,
    AttemptState,
    Autonomy,
    Channel,
    EmployeeSettings,
    EventKind,
    Funnel,
    OrderClaim,
    Verdict,
    check_settings,
    chosen,
    clean_line,
    dedupe_key,
    event_kind_of,
    funnel,
    order_key,
    period_of,
    refusals,
    switch_outbound,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    SET_NAME,
    STARTER_KEY,
    clean_questionnaire,
    questions_of,
    starter_body,
)
from connect.modules.resupply.domain.programs import Program
from connect.modules.resupply.domain.questions import QuestionSet, check_question_set
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_FUNNEL_DAYS = 365


class EmployeeStore(Protocol):
    async def settings(self, tenant_id: UUID) -> EmployeeSettings | None: ...

    async def save_settings(self, settings: EmployeeSettings) -> None: ...

    async def attempt_for(self, tenant_id: UUID, cycle_id: UUID, number: int) -> Attempt | None:
        """The attempt kept for this ask of the cycle, if any."""
        ...

    async def get_attempt(self, tenant_id: UUID, attempt_id: UUID) -> Attempt | None: ...

    async def save_attempt(self, attempt: Attempt) -> None:
        """Adds it, or writes the new state of one already kept."""
        ...

    async def attempts(
        self,
        tenant_id: UUID,
        *,
        states: builtins.list[AttemptState],
        cycle_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Attempt], int]:
        """Newest first, and how many fit in all."""
        ...

    async def add_activity(self, activity: Activity) -> bool:
        """False when the same key was kept before (nothing is added)."""
        ...

    async def activity(
        self, tenant_id: UUID, *, cycle_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Activity], int]:
        """Newest first, and how many fit in all."""
        ...

    async def counts(
        self, tenant_id: UUID, since: datetime
    ) -> tuple[dict[str, int], dict[str, int]]:
        """Since then: the cycles each kind was noted on, and the attempts in each state."""
        ...

    async def claim(self, claim: OrderClaim) -> UUID:
        """Keeps the key for this cycle unless it was kept before; returns the cycle that
        holds it."""
        ...


class ContactPermission(Protocol):
    """Contact permission (`contacts`' `may_contact`): may this person be contacted on this
    channel for care coordination, and why."""

    async def may_contact(self, tenant_id: UUID, contact_id: UUID, channel: Channel) -> Verdict: ...


class EmployeeEvents(Protocol):
    """Connect Intelligence's event port: the organization's outbox, in this transaction."""

    def emit(self, tenant_id: UUID, kind: EventKind, payload: Mapping[str, object]) -> None: ...


class EmployeeSwitch(Protocol):
    async def on(self, tenant_id: UUID) -> bool:
        """Whether Connect Answer switched the resupply employee on for the organization."""
        ...


class HandOff(Protocol):
    """A "Needs you" item on a cycle, for a role when one is set."""

    async def raise_item(self, cycle: Cycle, kind: str, summary: str, role: str) -> None: ...


@dataclass(frozen=True, slots=True)
class QuestionnaireVersion:
    id: UUID
    key: str
    version: int
    state: str
    """draft, approved or retired"""
    body: Mapping[str, Any]
    name: str = ""
    proposed_by: str = ""
    approved_at: datetime | None = None


class Questionnaires(Protocol):
    """The confirmation questions as versioned rule sets in `rules`."""

    async def current(self, tenant_id: UUID, key: str) -> QuestionnaireVersion | None:
        """The approved version in force today."""
        ...

    async def versions(self, tenant_id: UUID) -> builtins.list[QuestionnaireVersion]: ...

    async def get(self, tenant_id: UUID, version_id: UUID) -> QuestionnaireVersion | None: ...

    async def draft(
        self,
        tenant_id: UUID,
        key: str,
        body: Mapping[str, Any],
        *,
        by: UUID | None,
        name: str = "",
        note: str = "",
    ) -> QuestionnaireVersion: ...

    async def change(
        self,
        tenant_id: UUID,
        version_id: UUID,
        body: Mapping[str, Any],
        *,
        by: UUID,
        name: str = "",
    ) -> QuestionnaireVersion: ...

    async def approve(
        self, tenant_id: UUID, version_id: UUID, *, by: UUID
    ) -> QuestionnaireVersion: ...


class Asker(Protocol):
    """Resupply's own service, for an ask a person approved."""

    async def ask_approved(self, tenant_id: UUID, cycle_id: UUID, channel: str) -> Cycle: ...


_HOLD = AskDecision(send=False)
_AS_BEFORE = AskDecision(send=True)


class ResupplyEmployee:
    def __init__(
        self,
        store: EmployeeStore,
        *,
        switch: EmployeeSwitch,
        permission: ContactPermission,
        handoff: HandOff,
        events: EmployeeEvents | None = None,
        questionnaires: Questionnaires | None = None,
        questions: QuestionStore | None = None,
        audit: AuditLog | None = None,
        voice_connected: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._voice_connected = voice_connected
        self._switch = switch
        self._permission = permission
        self._handoff = handoff
        self._events = events
        self._questionnaires = questionnaires
        self._questions = questions
        self._audit = audit
        self._now = now
        self._new_id = new_id
        self._on: dict[UUID, bool] = {}
        self._synced: set[UUID] = set()

    async def on(self, tenant_id: UUID) -> bool:
        if tenant_id not in self._on:
            self._on[tenant_id] = await self._switch.on(tenant_id)
        return self._on[tenant_id]

    # ---- settings ------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> EmployeeSettings:
        return await self._store.settings(tenant_id) or EmployeeSettings(tenant_id=tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        autonomy: Autonomy,
        channels: tuple[Channel, ...],
        handoff_role: str,
    ) -> EmployeeSettings:
        """The level, the channels in order and who takes hand-offs. The outbound switch
        has its own call. Audited."""
        before = await self.settings(tenant_id)
        after = check_settings(
            replace(
                before,
                autonomy=autonomy,
                channels=channels,
                handoff_role=handoff_role,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_settings(after)
        await self._audited(
            by,
            "resupply.employee.settings",
            {
                "autonomy": after.autonomy,
                "from_autonomy": before.autonomy,
                "channels": ",".join(after.channels),
            },
        )
        return after

    async def switch_outbound(
        self, tenant_id: UUID, *, on: bool, confirmed: bool, by: UUID
    ) -> EmployeeSettings:
        """Outbound contact on (after the person confirms the organization's own review)
        or off. Who and when are kept, and the switch is audited."""
        before = await self.settings(tenant_id)
        after = switch_outbound(before, on=on, confirmed=confirmed, by=by, at=self._now())
        await self._store.save_settings(after)
        await self._audited(
            by,
            "resupply.employee.outbound." + ("on" if on else "off"),
            {"confirmed_review": confirmed if on else False},
        )
        return after

    async def _audited(self, by: UUID, action: str, detail: Mapping[str, str | bool]) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=by,
                action=action,
                target_type="resupply_employee",
                target_id=EMPLOYEE_KEY,
                detail=dict(detail),
            )
        )

    # ---- the hooks resupply calls ----------------------------------------------------------

    async def before_ask(self, cycle: Cycle, program: Program, attempt: int) -> AskDecision:
        tenant_id = cycle.tenant_id
        if not await self.on(tenant_id):
            return _AS_BEFORE
        settings = await self.settings(tenant_id)
        await self._sync_questionnaire(tenant_id, settings)
        kept = await self._store.attempt_for(tenant_id, cycle.id, attempt)
        if kept is not None and kept.state in ("waiting_approval", "rejected"):
            return _HOLD
        if kept is not None and kept.state == "shadow" and not settings.sends:
            return _HOLD
        verdicts: dict[Channel, Verdict] = {
            channel: await self._verdict(tenant_id, cycle.contact_id, channel)
            for channel in settings.channels
        }
        pick = chosen(settings.channels, verdicts)
        if kept is not None and kept.state == "blocked" and pick is None:
            return _HOLD
        if not settings.sends:
            why = pick.reason if pick is not None else refusals(settings.channels, verdicts)
            note = "outbound is off" if not settings.outbound_on else "Shadow: nothing is sent"
            await self._attempt(cycle, attempt, kept, "shadow", settings, pick, why=why, note=note)
            return _HOLD
        if pick is None:
            why = refusals(settings.channels, verdicts)
            await self._attempt(cycle, attempt, kept, "blocked", settings, None, why=why)
            await self._hand_off(
                cycle,
                settings,
                HANDOFF,
                "The contact permission allows no channel for this resupply ask. Ask the"
                " patient yourself or close the cycle.",
            )
            return _HOLD
        if settings.autonomy == "suggest":
            await self._attempt(cycle, attempt, kept, "waiting_approval", settings, pick)
            await self._handoff.raise_item(
                cycle,
                APPROVAL,
                f"Approve the resupply ask by {pick.channel} (ask {attempt}).",
                settings.handoff_role,
            )
            return _HOLD
        await self._attempt(cycle, attempt, kept, "sent", settings, pick)
        await self._note(cycle, "contacted", settings.autonomy, number=attempt, code=pick.channel)
        return AskDecision(send=True, channel=pick.channel)

    async def _verdict(self, tenant_id: UUID, contact_id: UUID, channel: Channel) -> Verdict:
        if channel == "voice" and not self._voice_connected:
            return Verdict(
                channel="voice",
                allowed=False,
                reason="no voice line is connected yet: a person calls",
            )
        return await self._permission.may_contact(tenant_id, contact_id, channel)

    async def noted(self, cycle: Cycle, kind: str) -> None:
        if not await self.on(cycle.tenant_id):
            return
        settings = await self.settings(cycle.tenant_id)
        await self._note(cycle, event_kind_of(kind), settings.autonomy)

    async def handed_off(self, cycle: Cycle, kind: str) -> None:
        """Resupply raised a "Needs you" item of its own on the cycle (a reply it did not
        understand, an answer that needs a person, new details, an order held by the
        coverage check): kept as a hand-off, once per cycle."""
        if not await self.on(cycle.tenant_id):
            return
        settings = await self.settings(cycle.tenant_id)
        await self._note(cycle, "handed_off", settings.autonomy, code=kind[:80])

    async def claim_order(self, cycle: Cycle) -> bool:
        if not await self.on(cycle.tenant_id):
            return True
        codes = tuple(sorted(i.code for i in cycle.wanted()))
        period = period_of(cycle.due_on)
        key = order_key(cycle.tenant_id, cycle.contact_id, period, codes)
        holder = await self._store.claim(
            OrderClaim(
                tenant_id=cycle.tenant_id,
                key=key,
                cycle_id=cycle.id,
                contact_id=cycle.contact_id,
                period=period,
                codes=codes,
                created_at=self._now(),
            )
        )
        if holder == cycle.id:
            return True
        settings = await self.settings(cycle.tenant_id)
        if await self._note(cycle, "duplicate", settings.autonomy):
            await self._handoff.raise_item(
                cycle,
                DUPLICATE,
                f"A reorder of the same items for {period} was already made for this patient;"
                " nothing was made. Cancel this cycle, or change its items.",
                settings.handoff_role,
            )
        return False

    async def _attempt(
        self,
        cycle: Cycle,
        number: int,
        kept: Attempt | None,
        state: AttemptState,
        settings: EmployeeSettings,
        pick: Verdict | None,
        *,
        why: str = "",
        note: str = "",
    ) -> Attempt:
        attempt = Attempt(
            id=kept.id if kept is not None else self._new_id(),
            tenant_id=cycle.tenant_id,
            cycle_id=cycle.id,
            contact_id=cycle.contact_id,
            number=number,
            state=state,
            autonomy=settings.autonomy,
            created_at=kept.created_at if kept is not None else self._now(),
            channel=pick.channel if pick is not None else None,
            why=clean_line(why or (pick.reason if pick is not None else "")),
            consent_event_id=pick.consent_event_id if pick is not None else None,
            note=clean_line(note),
        )
        await self._store.save_attempt(attempt)
        return attempt

    async def _hand_off(
        self, cycle: Cycle, settings: EmployeeSettings, kind: str, summary: str
    ) -> None:
        if await self._note(cycle, "handed_off", settings.autonomy, code=kind):
            await self._handoff.raise_item(cycle, kind, summary, settings.handoff_role)

    async def _note(
        self,
        cycle: Cycle,
        kind: EventKind,
        autonomy: Autonomy,
        *,
        number: int = 0,
        code: str = "",
    ) -> bool:
        """Keeps it once; sends the kinds Connect Intelligence learns from. True when it
        was new."""
        now = self._now()
        added = await self._store.add_activity(
            Activity(
                id=self._new_id(),
                tenant_id=cycle.tenant_id,
                kind=kind,
                cycle_id=cycle.id,
                contact_id=cycle.contact_id,
                at=now,
                autonomy=autonomy,
                dedupe_key=dedupe_key(kind, cycle.id, number),
                code=code,
            )
        )
        if added and kind in INTELLIGENCE_KINDS and self._events is not None:
            self._events.emit(
                cycle.tenant_id,
                kind,
                {
                    "actor_kind": "employee",
                    "actor_ref": EMPLOYEE_KEY,
                    "record_type": "resupply_cycle",
                    "record_id": str(cycle.id),
                    "code": code,
                    "outcome": kind,
                    "attributes": {
                        "autonomy": autonomy,
                        "items": [i.code for i in cycle.items],
                        "ask": number,
                    },
                },
            )
        return added

    # ---- a person decides an ask (Suggest) ----------------------------------------------------

    async def attempt(self, tenant_id: UUID, attempt_id: UUID) -> Attempt:
        found = await self._store.get_attempt(tenant_id, attempt_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that ask is not in your records")
        return found

    async def approve(
        self, tenant_id: UUID, attempt_id: UUID, *, by: UUID, resupply: Asker
    ) -> Attempt:
        """A person approves an ask waiting for them: the contact permission is asked again
        now, and the ask is sent on its channel."""
        found = await self.attempt(tenant_id, attempt_id)
        if found.state != "waiting_approval" or found.channel is None:
            raise ConflictError("only an ask waiting for a person can be approved")
        settings = await self.settings(tenant_id)
        if not settings.outbound_on:
            raise ConflictError("outbound contact is off: switch it on in the settings first")
        verdict = await self._verdict(tenant_id, found.contact_id, found.channel)
        now = self._now()
        if not verdict.allowed:
            blocked = replace(
                found,
                state="blocked",
                why=clean_line(verdict.reason),
                decided_by=by,
                decided_at=now,
            )
            await self._store.save_attempt(blocked)
            return blocked
        cycle = await resupply.ask_approved(tenant_id, found.cycle_id, found.channel)
        sent = replace(
            found,
            state="sent",
            number=cycle.attempts or found.number,
            why=clean_line(verdict.reason),
            consent_event_id=verdict.consent_event_id,
            decided_by=by,
            decided_at=now,
        )
        await self._store.save_attempt(sent)
        await self._note(
            cycle, "contacted", settings.autonomy, number=sent.number, code=found.channel
        )
        return sent

    async def reject(self, tenant_id: UUID, attempt_id: UUID, *, by: UUID, note: str) -> Attempt:
        """A person says not to send this ask; the cycle stays for them to handle."""
        found = await self.attempt(tenant_id, attempt_id)
        if found.state != "waiting_approval":
            raise ConflictError("only an ask waiting for a person can be turned down")
        rejected = replace(
            found,
            state="rejected",
            decided_by=by,
            decided_at=self._now(),
            note=clean_line(note),
        )
        await self._store.save_attempt(rejected)
        return rejected

    # ---- what the staff screens read -------------------------------------------------------

    async def attempts(
        self,
        tenant_id: UUID,
        *,
        states: builtins.list[AttemptState],
        cycle_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Attempt], int]:
        return await self._store.attempts(
            tenant_id,
            states=states,
            cycle_id=cycle_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def activity(
        self, tenant_id: UUID, *, cycle_id: UUID | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[Activity], int]:
        return await self._store.activity(
            tenant_id, cycle_id=cycle_id, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def funnel(self, tenant_id: UUID, days: int = 30) -> Funnel:
        if not 1 <= days <= MAX_FUNNEL_DAYS:
            raise ValidationError(f"the funnel covers 1 to {MAX_FUNNEL_DAYS} days")
        kinds, states = await self._store.counts(tenant_id, self._now() - timedelta(days=days))
        return funnel(kinds, states)

    # ---- the confirmation questions (versioned rule sets) ------------------------------------

    def _rules(self) -> Questionnaires:
        if self._questionnaires is None:
            raise ConflictError("the resupply questions are not set up here")
        return self._questionnaires

    async def questionnaires(self, tenant_id: UUID) -> builtins.list[QuestionnaireVersion]:
        """Every version. The platform's starter is drafted the first time, marked "needs
        your review"; it is never asked until a person approves it."""
        rules = self._rules()
        found = await rules.versions(tenant_id)
        if not any(v.key == STARTER_KEY for v in found):
            await rules.draft(
                tenant_id,
                STARTER_KEY,
                starter_body(),
                by=None,
                name="Starter resupply questions",
                note="Platform starter questions: needs your review before they are asked.",
            )
            found = await rules.versions(tenant_id)
        return found

    async def draft_questionnaire(
        self, tenant_id: UUID, body: Mapping[str, Any], *, by: UUID, name: str = ""
    ) -> QuestionnaireVersion:
        return await self._rules().draft(
            tenant_id, STARTER_KEY, clean_questionnaire(body), by=by, name=name
        )

    async def approve_questionnaire(
        self, tenant_id: UUID, version_id: UUID, *, by: UUID
    ) -> QuestionnaireVersion:
        """Approving is the review: the "needs your review" mark is taken off in a new
        draft first. The approved version is then what the cycles ask."""
        rules = self._rules()
        found = await rules.get(tenant_id, version_id)
        if found is None:
            raise NotFoundError("that questionnaire is not in your records")
        body = dict(found.body)
        if body.get("needs_review"):
            body["needs_review"] = False
            found = await rules.change(tenant_id, version_id, body, by=by, name=found.name)
        approved = await rules.approve(tenant_id, found.id, by=by)
        self._synced.discard(tenant_id)
        await self._sync_questionnaire(tenant_id, await self.settings(tenant_id), by=by)
        return approved

    async def _sync_questionnaire(
        self, tenant_id: UUID, settings: EmployeeSettings, *, by: UUID | None = None
    ) -> None:
        """The approved version in force, copied into the resupply question set the cycles
        ask, once per version. Nothing is asked before a version is approved."""
        if tenant_id in self._synced:
            return
        self._synced.add(tenant_id)
        if self._questionnaires is None or self._questions is None:
            return
        current = await self._questionnaires.current(tenant_id, STARTER_KEY)
        if current is None or current.version == settings.questionnaire_version:
            return
        now = self._now()
        questions = questions_of(current.body)
        name = f"{SET_NAME} (version {current.version})"
        existing = (
            await self._questions.get_question_set(tenant_id, settings.questionnaire_set_id)
            if settings.questionnaire_set_id is not None
            else None
        )
        if existing is None:
            made = check_question_set(
                QuestionSet(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    name=name,
                    questions=questions,
                    created_at=now,
                    updated_at=now,
                    created_by=by,
                    updated_by=by,
                )
            )
            await self._questions.add_question_set(made)
        else:
            made = check_question_set(
                replace(
                    existing,
                    name=name,
                    questions=questions,
                    active=True,
                    updated_at=now,
                    updated_by=by,
                )
            )
            await self._questions.save_question_set(made)
        await self._store.save_settings(
            replace(settings, questionnaire_set_id=made.id, questionnaire_version=current.version)
        )
