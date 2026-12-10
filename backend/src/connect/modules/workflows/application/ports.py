"""What the workflow use cases need from storage and from the modules that own records.

Workflows imports no other module. An owner's checks and, for records whose stage the
owner keeps itself, the way to ask the owner to move one, are given by the host.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol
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


class WorkflowStore(Protocol):
    async def get(self, tenant_id: UUID, definition_id: UUID) -> Definition | None: ...

    async def approved(self, tenant_id: UUID, record_type: str) -> Definition | None:
        """The one approved version of a record type's workflow, if any."""
        ...

    async def group(
        self, tenant_id: UUID, record_type: str, *, lock: bool = False
    ) -> builtins.list[Definition]:
        """Every version of a record type's workflow, oldest first. With `lock` the rows
        are held until the transaction ends, so two approvals are made one after the
        other."""
        ...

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
        """Last changed first, and how many fit in all."""
        ...

    async def install(self, definition: Definition) -> bool:
        """Add an owner's default as version 1, unless a version 1 is already there (made
        by another transaction at the same time). True when this call added it."""
        ...

    async def add(self, definition: Definition) -> None: ...

    async def save(self, definition: Definition) -> None: ...

    async def add_line(self, line: DefinitionLine) -> None: ...

    async def lines(self, tenant_id: UUID, definition_id: UUID) -> builtins.list[DefinitionLine]:
        """Oldest first."""
        ...

    async def instance(
        self, tenant_id: UUID, instance_id: UUID, *, lock: bool = False
    ) -> Instance | None: ...

    async def instance_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, lock: bool = False
    ) -> Instance | None:
        """With `lock` the row is read fresh and held until the transaction ends."""
        ...

    async def add_instance(self, instance: Instance) -> bool:
        """Add the instance unless the record has one already. True when this call added
        it."""
        ...

    async def save_instance(self, instance: Instance) -> None: ...

    async def add_move(self, line: InstanceLine) -> None: ...

    async def moves(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[InstanceLine]:
        """Oldest first."""
        ...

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
        """Longest in their stage first, and how many fit in all."""
        ...

    async def count_by_stage(self, tenant_id: UUID, definition_id: UUID) -> dict[str, int]:
        """How many instances sit in each stage of this version."""
        ...

    async def repoint(
        self, tenant_id: UUID, from_ids: Sequence[UUID], to: Definition, at: datetime
    ) -> int:
        """Every instance on one of `from_ids` now follows `to`. How many moved."""
        ...

    async def due(
        self,
        tenant_id: UUID,
        definition_id: UUID,
        stage: str,
        entered_before: datetime,
        limit: int,
    ) -> builtins.list[Instance]:
        """Instances of this version in `stage` since before `entered_before`, not frozen,
        longest in the stage first."""
        ...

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
        """Instances of every kind (or of `record_type`), last changed first, and how many
        fit in all. `finished` names, per record type, the stages where a workflow is over
        (done or cancelled): running is not frozen and not there, paused is frozen, and
        finished is there."""
        ...


class CheckPort(Protocol):
    """The owner's named checks, run before a move."""

    async def refusal(
        self, tenant_id: UUID, instance: Instance, to: str, names: tuple[str, ...]
    ) -> str:
        """Why the move may not be made, or empty when it may. Called for every move, also
        one that names no check, so the owner can refuse on its own grounds."""
        ...


class RecordMover(Protocol):
    """For a record whose stage its owner keeps: ask the owner to move it, as a timer. The
    owner's own move calls back into `WorkflowService.apply`."""

    async def move(
        self, tenant_id: UUID, record_id: UUID, to: str, *, expected_from: str, reason: str
    ) -> None: ...


class StageHook(Protocol):
    """Told of every move `WorkflowService.apply` makes, in the same transaction."""

    async def moved(
        self, instance: Instance, from_stage: str, definition: Definition, noun: str
    ) -> None: ...


class StageMessageStore(Protocol):
    async def rule(self, tenant_id: UUID, rule_id: UUID) -> StageRule | None: ...

    async def rules(self, tenant_id: UUID, record_type: str) -> builtins.list[StageRule]:
        """Every rule, or a record type's, by record type, stage and name."""
        ...

    async def rules_for(
        self, tenant_id: UUID, record_type: str, stage: str
    ) -> builtins.list[StageRule]:
        """The active rules of a record type's stage."""
        ...

    async def add_rule(self, rule: StageRule) -> None: ...

    async def save_rule(self, rule: StageRule) -> None: ...

    async def add_rule_line(self, line: RuleLine) -> None: ...

    async def rule_lines(self, tenant_id: UUID, rule_id: UUID) -> builtins.list[RuleLine]:
        """Oldest first."""
        ...

    async def add_message(self, message: StageMessage) -> None: ...

    async def save_message(self, message: StageMessage) -> None: ...

    async def message(
        self, tenant_id: UUID, message_id: UUID, *, lock: bool = False
    ) -> StageMessage | None: ...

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
        """Newest first, and how many fit in all."""
        ...

    async def queued(self, tenant_id: UUID, limit: int) -> builtins.list[StageMessage]:
        """Messages a rule sends automatically, oldest first, each held until the
        transaction ends; one another worker holds is skipped."""
        ...

    async def add_problem(self, problem: Problem) -> None: ...

    async def problems(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[Problem]:
        """Newest first."""
        ...


class StageSender(Protocol):
    """Where a stage message goes: a text or an email through messaging to the record's
    contact, a note through the work queue on the record. Given by the host."""

    async def wording(self, tenant_id: UUID, channel: Channel) -> str:
        """The organization's template for workflow messages on this channel, with its
        merge fields not yet filled. Empty when there is none."""
        ...

    async def send(self, message: StageMessage, *, by: UUID | None) -> Sent:
        """Send it. A refusal or failure is answered, never raised."""
        ...
