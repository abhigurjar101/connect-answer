"""In-memory stand-ins for the workflow store, a check port and a record mover."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.workflows.domain.messages import (
    Channel,
    MessageStatus,
    Problem,
    RuleLine,
    Sent,
    StageMessage,
    StageRule,
)
from connect.modules.workflows.domain.workflows import (
    Definition,
    DefinitionLine,
    Instance,
    InstanceLine,
    RunStatus,
    State,
)
from connect.platform.audit import AuditRecord


class MemoryWorkflowStore:
    def __init__(self) -> None:
        self.definitions: dict[UUID, Definition] = {}
        self.lines_by: dict[UUID, list[DefinitionLine]] = {}
        self.instances: dict[UUID, Instance] = {}
        self.history: dict[UUID, list[InstanceLine]] = {}

    async def get(self, tenant_id: UUID, definition_id: UUID) -> Definition | None:
        found = self.definitions.get(definition_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def approved(self, tenant_id: UUID, record_type: str) -> Definition | None:
        return next(
            (
                d
                for d in self.definitions.values()
                if d.tenant_id == tenant_id
                and d.record_type == record_type
                and d.state == "approved"
            ),
            None,
        )

    async def group(
        self, tenant_id: UUID, record_type: str, *, lock: bool = False
    ) -> builtins.list[Definition]:
        found = [
            d
            for d in self.definitions.values()
            if d.tenant_id == tenant_id and d.record_type == record_type
        ]
        return sorted(found, key=lambda d: d.version)

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str,
        record_type: str,
        state: State | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Definition], int]:
        found = [
            d
            for d in self.definitions.values()
            if d.tenant_id == tenant_id
            and (not owner or d.owner == owner)
            and (not record_type or d.record_type == record_type)
            and (state is None or d.state == state)
        ]
        found.sort(key=lambda d: d.updated_at, reverse=True)
        return found[offset : offset + limit], len(found)

    def _one_approved(self, definition: Definition) -> None:
        if definition.state != "approved":
            return
        for other in self.definitions.values():
            if (
                other.id != definition.id
                and other.tenant_id == definition.tenant_id
                and other.record_type == definition.record_type
                and other.state == "approved"
            ):
                raise AssertionError("two approved versions of one record type")

    async def install(self, definition: Definition) -> bool:
        if await self.group(definition.tenant_id, definition.record_type):
            return False
        await self.add(definition)
        return True

    async def add(self, definition: Definition) -> None:
        if any(
            d.tenant_id == definition.tenant_id
            and d.record_type == definition.record_type
            and d.version == definition.version
            for d in self.definitions.values()
        ):
            raise AssertionError("two versions with one number")
        self._one_approved(definition)
        self.definitions[definition.id] = definition

    async def save(self, definition: Definition) -> None:
        self._one_approved(definition)
        self.definitions[definition.id] = definition

    async def add_line(self, line: DefinitionLine) -> None:
        self.lines_by.setdefault(line.definition_id, []).append(line)

    async def lines(self, tenant_id: UUID, definition_id: UUID) -> builtins.list[DefinitionLine]:
        return [
            line for line in self.lines_by.get(definition_id, []) if line.tenant_id == tenant_id
        ]

    async def instance(
        self, tenant_id: UUID, instance_id: UUID, *, lock: bool = False
    ) -> Instance | None:
        found = self.instances.get(instance_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def instance_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, lock: bool = False
    ) -> Instance | None:
        return next(
            (
                i
                for i in self.instances.values()
                if i.tenant_id == tenant_id
                and i.record_type == record_type
                and i.record_id == record_id
            ),
            None,
        )

    async def add_instance(self, instance: Instance) -> bool:
        if await self.instance_of(instance.tenant_id, instance.record_type, instance.record_id):
            return False
        self.instances[instance.id] = instance
        return True

    async def save_instance(self, instance: Instance) -> None:
        self.instances[instance.id] = instance

    async def add_move(self, line: InstanceLine) -> None:
        self.history.setdefault(line.instance_id, []).append(line)

    async def moves(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[InstanceLine]:
        return [line for line in self.history.get(instance_id, []) if line.tenant_id == tenant_id]

    async def page_instances(
        self,
        tenant_id: UUID,
        *,
        record_type: str,
        stage: str,
        frozen: bool | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Instance], int]:
        found = [
            i
            for i in self.instances.values()
            if i.tenant_id == tenant_id
            and i.record_type == record_type
            and (not stage or i.stage == stage)
            and (frozen is None or i.frozen == frozen)
        ]
        found.sort(key=lambda i: (i.entered_at, i.id))
        return found[offset : offset + limit], len(found)

    async def count_by_stage(self, tenant_id: UUID, definition_id: UUID) -> dict[str, int]:
        counts: dict[str, int] = {}
        for i in self.instances.values():
            if i.tenant_id == tenant_id and i.definition_id == definition_id:
                counts[i.stage] = counts.get(i.stage, 0) + 1
        return counts

    async def repoint(
        self, tenant_id: UUID, from_ids: Sequence[UUID], to: Definition, at: datetime
    ) -> int:
        moved = 0
        for key, i in list(self.instances.items()):
            if i.tenant_id == tenant_id and i.definition_id in from_ids:
                self.instances[key] = replace(
                    i, definition_id=to.id, definition_version=to.version, updated_at=at
                )
                moved += 1
        return moved

    async def due(
        self,
        tenant_id: UUID,
        definition_id: UUID,
        stage: str,
        entered_before: datetime,
        limit: int,
    ) -> builtins.list[Instance]:
        found = [
            i
            for i in self.instances.values()
            if i.tenant_id == tenant_id
            and i.definition_id == definition_id
            and i.stage == stage
            and not i.frozen
            and i.entered_at <= entered_before
        ]
        found.sort(key=lambda i: (i.entered_at, i.id))
        return found[:limit]

    async def browse(
        self,
        tenant_id: UUID,
        *,
        finished: Mapping[str, frozenset[str]],
        record_type: str,
        status: RunStatus | None,
        stage: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Instance], int]:
        def fits(i: Instance) -> bool:
            over = i.stage in finished.get(i.record_type, frozenset())
            return (
                i.tenant_id == tenant_id
                and (not record_type or i.record_type == record_type)
                and (not stage or i.stage == stage)
                and (
                    status is None
                    or (status == "finished" and over)
                    or (status == "paused" and i.frozen and not over)
                    or (status == "running" and not i.frozen and not over)
                )
            )

        found = sorted(
            (i for i in self.instances.values() if fits(i)),
            key=lambda i: i.updated_at,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)


class MemoryStageMessageStore:
    def __init__(self) -> None:
        self.rules_by: dict[UUID, StageRule] = {}
        self.lines: list[RuleLine] = []
        self.messages_by: dict[UUID, StageMessage] = {}
        self.problems_by: list[Problem] = []

    async def rule(self, tenant_id: UUID, rule_id: UUID) -> StageRule | None:
        found = self.rules_by.get(rule_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def rules(self, tenant_id: UUID, record_type: str) -> builtins.list[StageRule]:
        found = [
            r
            for r in self.rules_by.values()
            if r.tenant_id == tenant_id and (not record_type or r.record_type == record_type)
        ]
        return sorted(found, key=lambda r: (r.record_type, r.stage, r.name))

    async def rules_for(
        self, tenant_id: UUID, record_type: str, stage: str
    ) -> builtins.list[StageRule]:
        return [
            r for r in await self.rules(tenant_id, record_type) if r.stage == stage and r.active
        ]

    async def add_rule(self, rule: StageRule) -> None:
        self.rules_by[rule.id] = rule

    async def save_rule(self, rule: StageRule) -> None:
        self.rules_by[rule.id] = rule

    async def add_rule_line(self, line: RuleLine) -> None:
        self.lines.append(line)

    async def rule_lines(self, tenant_id: UUID, rule_id: UUID) -> builtins.list[RuleLine]:
        return [x for x in self.lines if x.tenant_id == tenant_id and x.rule_id == rule_id]

    async def add_message(self, message: StageMessage) -> None:
        self.messages_by[message.id] = message

    async def save_message(self, message: StageMessage) -> None:
        self.messages_by[message.id] = message

    async def message(
        self, tenant_id: UUID, message_id: UUID, *, lock: bool = False
    ) -> StageMessage | None:
        found = self.messages_by.get(message_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def messages(
        self,
        tenant_id: UUID,
        *,
        status: MessageStatus | None,
        record_type: str,
        instance_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[StageMessage], int]:
        found = [
            m
            for m in self.messages_by.values()
            if m.tenant_id == tenant_id
            and (status is None or m.status == status)
            and (not record_type or m.record_type == record_type)
            and (instance_id is None or m.instance_id == instance_id)
        ]
        found.sort(key=lambda m: m.prepared_at, reverse=True)
        return found[offset : offset + limit], len(found)

    async def queued(self, tenant_id: UUID, limit: int) -> builtins.list[StageMessage]:
        found = [
            m
            for m in self.messages_by.values()
            if m.tenant_id == tenant_id and m.status == "queued"
        ]
        return sorted(found, key=lambda m: m.prepared_at)[:limit]

    async def add_problem(self, problem: Problem) -> None:
        self.problems_by.append(problem)

    async def problems(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[Problem]:
        return [
            p
            for p in reversed(self.problems_by)
            if p.tenant_id == tenant_id and p.instance_id == instance_id
        ]


class FakeSender:
    """Sends nothing: records what it was asked, refusing a channel in `refuse`."""

    def __init__(self, *refuse: str, template: str = "") -> None:
        self.refuse = set(refuse)
        self.template = template
        self.sent: list[tuple[StageMessage, UUID | None]] = []

    async def wording(self, tenant_id: UUID, channel: Channel) -> str:
        return self.template

    async def send(self, message: StageMessage, *, by: UUID | None) -> Sent:
        if message.channel in self.refuse:
            return Sent(False, problem="the contact has not agreed to this")
        self.sent.append((message, by))
        return Sent(True, message_id=message.id)


class MemoryAudit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)

    @property
    def actions(self) -> list[str]:
        return [entry.action for entry in self.entries]


class NamedChecks:
    """A check port that refuses while any of `failing` is named by the move."""

    def __init__(self, *failing: str) -> None:
        self.failing = set(failing)
        self.asked: list[tuple[str, tuple[str, ...]]] = []

    async def refusal(
        self, tenant_id: UUID, instance: Instance, to: str, names: tuple[str, ...]
    ) -> str:
        self.asked.append((to, names))
        bad = [name for name in names if name in self.failing]
        return f"not yet: {', '.join(bad)}" if bad else ""


class RecordingMover:
    """An owner that keeps the stage itself: it records what a timer asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[UUID, str, str, str]] = []

    async def move(
        self, tenant_id: UUID, record_id: UUID, to: str, *, expected_from: str, reason: str
    ) -> None:
        self.asked.append((record_id, expected_from, to, reason))
