"""In-memory stand-ins for the resupply employee's ports. Invented data."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.resupply.application.employee import QuestionnaireVersion
from connect.modules.resupply.domain.cycles import Cycle
from connect.modules.resupply.domain.employee import (
    Activity,
    Attempt,
    AttemptState,
    Channel,
    EmployeeSettings,
    EventKind,
    OrderClaim,
    Verdict,
)
from connect.modules.resupply.domain.employee_questionnaire import clean_questionnaire
from connect.platform.audit import AuditRecord


class MemoryEmployeeStore:
    def __init__(self) -> None:
        self.kept_settings: dict[UUID, EmployeeSettings] = {}
        self.kept_attempts: dict[UUID, Attempt] = {}
        self.kept_activity: dict[tuple[UUID, str], Activity] = {}
        self.claims: dict[tuple[UUID, str], OrderClaim] = {}

    async def settings(self, tenant_id: UUID) -> EmployeeSettings | None:
        return self.kept_settings.get(tenant_id)

    async def save_settings(self, settings: EmployeeSettings) -> None:
        self.kept_settings[settings.tenant_id] = settings

    async def attempt_for(self, tenant_id: UUID, cycle_id: UUID, number: int) -> Attempt | None:
        found = [
            a
            for a in self.kept_attempts.values()
            if a.tenant_id == tenant_id and a.cycle_id == cycle_id and a.number == number
        ]
        return max(found, key=lambda a: a.created_at) if found else None

    async def get_attempt(self, tenant_id: UUID, attempt_id: UUID) -> Attempt | None:
        found = self.kept_attempts.get(attempt_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_attempt(self, attempt: Attempt) -> None:
        self.kept_attempts[attempt.id] = attempt

    async def attempts(
        self,
        tenant_id: UUID,
        *,
        states: builtins.list[AttemptState],
        cycle_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Attempt], int]:
        found = sorted(
            (
                a
                for a in self.kept_attempts.values()
                if a.tenant_id == tenant_id
                and (not states or a.state in states)
                and (cycle_id is None or a.cycle_id == cycle_id)
            ),
            key=lambda a: a.created_at,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def add_activity(self, activity: Activity) -> bool:
        key = (activity.tenant_id, activity.dedupe_key)
        if key in self.kept_activity:
            return False
        self.kept_activity[key] = activity
        return True

    async def activity(
        self, tenant_id: UUID, *, cycle_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Activity], int]:
        found = sorted(
            (
                a
                for a in self.kept_activity.values()
                if a.tenant_id == tenant_id and (cycle_id is None or a.cycle_id == cycle_id)
            ),
            key=lambda a: a.at,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def counts(
        self, tenant_id: UUID, since: datetime
    ) -> tuple[dict[str, int], dict[str, int]]:
        cycles: dict[str, set[UUID]] = {}
        for a in self.kept_activity.values():
            if a.tenant_id == tenant_id and a.at >= since:
                cycles.setdefault(a.kind, set()).add(a.cycle_id)
        states: dict[str, int] = {}
        for t in self.kept_attempts.values():
            if t.tenant_id == tenant_id and t.created_at >= since:
                states[t.state] = states.get(t.state, 0) + 1
        return {k: len(v) for k, v in cycles.items()}, states

    async def claim(self, claim: OrderClaim) -> UUID:
        key = (claim.tenant_id, claim.key)
        if key not in self.claims:
            self.claims[key] = claim
        return self.claims[key].cycle_id

    def kinds(self, cycle_id: UUID) -> list[str]:
        return sorted(a.kind for a in self.kept_activity.values() if a.cycle_id == cycle_id)


@dataclass
class FixedPermission:
    """Allowed per channel; everything else refused."""

    allowed: dict[Channel, str] = field(default_factory=dict[Channel, str])
    consent: UUID = field(default_factory=uuid4)
    asked: list[Channel] = field(default_factory=list[Channel])

    async def may_contact(self, tenant_id: UUID, contact_id: UUID, channel: Channel) -> Verdict:
        self.asked.append(channel)
        if channel in self.allowed:
            return Verdict(
                channel=channel,
                allowed=True,
                reason=self.allowed[channel],
                consent_event_id=self.consent,
            )
        return Verdict(channel=channel, allowed=False, reason=f"no consent to {channel}")


@dataclass
class HandOffs:
    raised: list[tuple[UUID, str, str, str]] = field(
        default_factory=list[tuple[UUID, str, str, str]]
    )

    async def raise_item(self, cycle: Cycle, kind: str, summary: str, role: str) -> None:
        self.raised.append((cycle.id, kind, summary, role))

    def kinds(self) -> list[str]:
        return [k for _c, k, _s, _r in self.raised]


@dataclass
class KeptEvents:
    sent: list[tuple[EventKind, dict[str, object]]] = field(
        default_factory=list[tuple[EventKind, dict[str, object]]]
    )

    def emit(self, tenant_id: UUID, kind: EventKind, payload: Mapping[str, object]) -> None:
        self.sent.append((kind, dict(payload)))

    def kinds(self) -> list[str]:
        return [k for k, _p in self.sent]


@dataclass
class Switch:
    value: bool = True

    async def on(self, tenant_id: UUID) -> bool:
        return self.value


@dataclass
class KeptAudit:
    rows: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.rows.append(entry)


class MemoryQuestionnaires:
    """Rule sets in memory: one current approved version per key."""

    def __init__(self) -> None:
        self.found: dict[UUID, QuestionnaireVersion] = {}

    async def current(self, tenant_id: UUID, key: str) -> QuestionnaireVersion | None:
        approved = [v for v in self.found.values() if v.key == key and v.state == "approved"]
        return max(approved, key=lambda v: v.version) if approved else None

    async def versions(self, tenant_id: UUID) -> builtins.list[QuestionnaireVersion]:
        return sorted(self.found.values(), key=lambda v: v.version)

    async def get(self, tenant_id: UUID, version_id: UUID) -> QuestionnaireVersion | None:
        return self.found.get(version_id)

    async def draft(
        self,
        tenant_id: UUID,
        key: str,
        body: Mapping[str, Any],
        *,
        by: UUID | None,
        name: str = "",
        note: str = "",
    ) -> QuestionnaireVersion:
        made = QuestionnaireVersion(
            id=uuid4(),
            key=key,
            version=len(self.found) + 1,
            state="draft",
            body=clean_questionnaire(body),
            name=name,
            proposed_by="person" if by is not None else "employee:resupply",
        )
        self.found[made.id] = made
        return made

    async def change(
        self,
        tenant_id: UUID,
        version_id: UUID,
        body: Mapping[str, Any],
        *,
        by: UUID,
        name: str = "",
    ) -> QuestionnaireVersion:
        found = self.found[version_id]
        changed = replace(found, body=clean_questionnaire(body), name=name or found.name)
        self.found[version_id] = changed
        return changed

    async def approve(self, tenant_id: UUID, version_id: UUID, *, by: UUID) -> QuestionnaireVersion:
        for other in list(self.found.values()):
            if other.state == "approved":
                self.found[other.id] = replace(other, state="retired")
        done = replace(self.found[version_id], state="approved")
        self.found[version_id] = done
        return done
