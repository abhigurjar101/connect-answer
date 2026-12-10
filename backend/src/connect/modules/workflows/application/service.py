"""The workflow use cases: the kinds, definitions and their versions, a record's instance,
its moves, freezing, and the timed moves.

Who may do it is decided before the call, by the route's permission or by the calling
module. The service adds what never bends: only a person approves, retires or changes a
draft; an AI employee only proposes. Every call names the organization, and a definition
or instance of another organization is answered as not found.

`apply` is the one place a stage changes. It checks the move against the definition, the
freeze, who may make it and the reason, runs the owner's named checks, and writes a history
line. An owner that keeps the stage on its own record (orders) calls `apply` from its own
move, in the same transaction. The workflow routes and the timers go through `move` and
`run_due`, which ask such an owner to move its record instead of writing the stage behind
its back.

A tenant's workflow of a kind is installed from the owner's default, as version 1, the
first time it is used. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.workflows.application.ports import (
    CheckPort,
    RecordMover,
    StageHook,
    WorkflowStore,
)
from connect.modules.workflows.domain.workflows import (
    Actor,
    Applied,
    Definition,
    DefinitionAction,
    DefinitionLine,
    DefinitionSpec,
    Due,
    Instance,
    InstanceAction,
    InstanceLine,
    InstanceSource,
    LineOrigin,
    Move,
    RecordKind,
    RunStatus,
    Stage,
    State,
    a_or_an,
    blockers_message,
    cancel_move,
    check_move,
    clean_definition,
    clean_note,
    clean_reason,
    finished_stages,
    is_due,
    must_be_person,
    plural,
    stage_blockers,
    timer_reason,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    ConnectError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200


@dataclass(frozen=True, slots=True)
class TimerRun:
    moved: int = 0
    skipped: int = 0
    refused: int = 0


class WorkflowService:
    def __init__(
        self,
        store: WorkflowStore,
        kinds: Sequence[RecordKind],
        *,
        checks: Mapping[str, CheckPort] | None = None,
        movers: Mapping[str, RecordMover] | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        hook: StageHook | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._hook = hook
        self._audit = audit
        self._store = store
        self._kinds: dict[str, RecordKind] = {}
        for kind in kinds:
            if kind.record_type in self._kinds:
                raise ValueError(f"the record type {kind.record_type} is registered twice")
            default = clean_definition(
                kind, kind.default.name, kind.default.stages, kind.default.moves
            )
            self._kinds[kind.record_type] = replace(kind, default=default)
        self._checks = dict(checks or {})
        self._movers = dict(movers or {})
        self._now = now
        self._new_id = new_id

    # ---- kinds ----------------------------------------------------------------------------

    def kinds(self) -> tuple[RecordKind, ...]:
        return tuple(self._kinds.values())

    def kind(self, record_type: str) -> RecordKind:
        found = self._kinds.get(record_type.strip())
        if found is None:
            raise NotFoundError("there is no workflow for that kind of record")
        return found

    # ---- definitions ----------------------------------------------------------------------

    async def _line(
        self,
        definition: Definition,
        action: DefinitionAction,
        actor: Actor | None = None,
        note: str = "",
    ) -> None:
        await self._store.add_line(
            DefinitionLine(
                id=self._new_id(),
                tenant_id=definition.tenant_id,
                definition_id=definition.id,
                at=self._now(),
                action=action,
                state=definition.state,
                by_user=actor.user_id if actor is not None else None,
                by_employee=actor.employee if actor is not None else "",
                note=note,
            )
        )

    async def current(self, tenant_id: UUID, record_type: str) -> Definition:
        """The approved version of the record type's workflow. The first time a tenant's
        workflow of a kind is used, the owner's default is installed as version 1."""
        kind = self.kind(record_type)
        found = await self._store.approved(tenant_id, kind.record_type)
        if found is not None:
            return found
        if not await self._store.group(tenant_id, kind.record_type):
            now = self._now()
            spec = kind.default
            made = Definition(
                id=self._new_id(),
                tenant_id=tenant_id,
                owner=kind.owner,
                record_type=kind.record_type,
                name=spec.name,
                version=1,
                state="approved",
                stages=spec.stages,
                moves=spec.moves,
                created_at=now,
                updated_at=now,
                origin="system",
                approved_at=now,
                source="default",
            )
            if await self._store.install(made):
                await self._line(made, "installed", note=f"the default from {kind.owner}")
            found = await self._store.approved(tenant_id, kind.record_type)
        if found is None:
            raise ConflictError(f"no version of the {kind.noun} workflow is approved")
        return found

    async def ensure(self, tenant_id: UUID) -> None:
        """Every registered kind's workflow, installed from its default when it is new."""
        for kind in self._kinds.values():
            await self.current(tenant_id, kind.record_type)

    async def existing(self, tenant_id: UUID, definition_id: UUID) -> Definition:
        found = await self._store.get(tenant_id, definition_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that workflow is not in your records")
        return found

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str = "",
        record_type: str = "",
        state: State | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Definition], int]:
        await self.ensure(tenant_id)
        return await self._store.page(
            tenant_id,
            owner=owner.strip(),
            record_type=record_type.strip(),
            state=state,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def versions(self, tenant_id: UUID, definition_id: UUID) -> list[Definition]:
        found = await self.existing(tenant_id, definition_id)
        return await self._store.group(tenant_id, found.record_type)

    async def history(self, tenant_id: UUID, definition_id: UUID) -> list[DefinitionLine]:
        found = await self.existing(tenant_id, definition_id)
        return await self._store.lines(tenant_id, found.id)

    async def _blockers(self, kind: RecordKind, current: Definition, spec: DefinitionSpec) -> None:
        """A stage that holds instances of the current version is not removed or switched
        off. A 409 with the count."""
        counts = await self._store.count_by_stage(current.tenant_id, current.id)
        blockers = stage_blockers(spec, counts)
        if blockers:
            labels = {stage.key: stage.label for stage in current.stages}
            raise ConflictError(blockers_message(kind, blockers, labels))

    async def draft(
        self,
        tenant_id: UUID,
        actor: Actor,
        record_type: str,
        *,
        name: str = "",
        stages: Sequence[Stage] = (),
        moves: Sequence[Move] = (),
        note: str = "",
    ) -> Definition:
        """A new draft, the next version. With no stages it copies the approved version.
        Nothing uses it until a person approves it."""
        if actor.origin == "timer":
            raise PermissionDeniedError("a timer does not write workflows")
        if actor.origin == "employee" and not actor.employee:
            raise ValidationError("name the AI employee that proposes the workflow")
        kind = self.kind(record_type)
        current = await self.current(tenant_id, kind.record_type)
        if not stages:
            spec = clean_definition(kind, name or current.name, current.stages, current.moves)
        else:
            spec = clean_definition(kind, name, stages, moves)
        await self._blockers(kind, current, spec)
        group = await self._store.group(tenant_id, kind.record_type, lock=True)
        now = self._now()
        person = actor.origin == "person"
        made = Definition(
            id=self._new_id(),
            tenant_id=tenant_id,
            owner=kind.owner,
            record_type=kind.record_type,
            name=spec.name,
            version=max((d.version for d in group), default=0) + 1,
            state="draft",
            stages=spec.stages,
            moves=spec.moves,
            created_at=now,
            updated_at=now,
            origin="person" if person else "employee",
            proposed_by="" if person else actor.employee,
            created_by=actor.user_id,
            updated_by=actor.user_id,
            note=clean_note(note),
        )
        await self._store.add(made)
        await self._line(made, "created" if person else "proposed", actor, made.note)
        return made

    async def change(
        self,
        tenant_id: UUID,
        actor: Actor,
        definition_id: UUID,
        *,
        name: str = "",
        stages: Sequence[Stage] = (),
        moves: Sequence[Move] = (),
        note: str = "",
    ) -> Definition:
        """Change a draft. An approved or retired version never changes."""
        user = must_be_person(actor, "change")
        found = await self.existing(tenant_id, definition_id)
        if found.state != "draft":
            raise ConflictError("only a draft changes; write a new draft instead")
        kind = self.kind(found.record_type)
        spec = clean_definition(
            kind, name or found.name, stages or found.stages, moves if stages else found.moves
        )
        await self._blockers(kind, await self.current(tenant_id, kind.record_type), spec)
        changed = replace(
            found,
            name=spec.name,
            stages=spec.stages,
            moves=spec.moves,
            note=clean_note(note) if note else found.note,
            updated_at=self._now(),
            updated_by=user,
        )
        await self._store.save(changed)
        await self._line(changed, "changed", actor, clean_note(note))
        return changed

    async def approve(
        self, tenant_id: UUID, actor: Actor, definition_id: UUID, *, note: str = ""
    ) -> Definition:
        """Approve a draft. The approved version it replaces is retired and every instance
        on it follows the new one; a stage that still holds instances is not removed or
        switched off (a 409 with the count)."""
        user = must_be_person(actor, "approve")
        found = await self.existing(tenant_id, definition_id)
        kind = self.kind(found.record_type)
        await self.current(tenant_id, kind.record_type)
        group = await self._store.group(tenant_id, kind.record_type, lock=True)
        draft = next((d for d in group if d.id == found.id), None)
        if draft is None or draft.state != "draft":
            raise ConflictError("only a draft is approved")
        spec = clean_definition(kind, draft.name, draft.stages, draft.moves)
        current = next((d for d in group if d.state == "approved"), None)
        now = self._now()
        cleaned_note = clean_note(note)
        if current is not None:
            await self._blockers(kind, current, spec)
            retired = replace(
                current,
                state="retired",
                retired_at=now,
                retired_by=user,
                retire_reason=f"replaced by version {draft.version}",
                updated_at=now,
            )
            await self._store.save(retired)
            await self._line(retired, "superseded", actor, retired.retire_reason)
        approved = replace(
            draft,
            name=spec.name,
            stages=spec.stages,
            moves=spec.moves,
            state="approved",
            approved_at=now,
            approved_by=user,
            updated_at=now,
            updated_by=user,
        )
        await self._store.save(approved)
        if current is not None:
            await self._store.repoint(tenant_id, [current.id], approved, now)
        await self._line(approved, "approved", actor, cleaned_note)
        return approved

    async def retire(
        self, tenant_id: UUID, actor: Actor, definition_id: UUID, *, reason: str = ""
    ) -> Definition:
        """Retire a draft, or an approved version no instance sits in. The approved version
        is replaced by approving another, as a record type always has one."""
        user = must_be_person(actor, "retire")
        found = await self.existing(tenant_id, definition_id)
        kind = self.kind(found.record_type)
        group = await self._store.group(tenant_id, kind.record_type, lock=True)
        locked = next((d for d in group if d.id == found.id), found)
        if locked.state == "retired":
            raise ConflictError("that version is already retired")
        cleaned = clean_reason(reason)
        if locked.state == "approved":
            if not cleaned:
                raise ValidationError("say why the approved version is retired")
            counts = await self._store.count_by_stage(tenant_id, locked.id)
            total = sum(counts.values())
            if total:
                verb = "sits" if total == 1 else "sit"
                raise ConflictError(
                    f"{plural(total, kind.noun)} still {verb} in this version: approve a new "
                    "version to move them"
                )
            raise ConflictError(
                f"the {kind.noun} workflow needs one approved version: approve another "
                "version to replace this one"
            )
        now = self._now()
        retired = replace(
            locked,
            state="retired",
            retired_at=now,
            retired_by=user,
            retire_reason=cleaned,
            updated_at=now,
            updated_by=user,
        )
        await self._store.save(retired)
        await self._line(retired, "retired", actor, cleaned)
        return retired

    async def restore(
        self, tenant_id: UUID, actor: Actor, definition_id: UUID, *, note: str = ""
    ) -> Definition:
        """A new draft with the stages and moves of an earlier version (wave 3), for a
        person to approve. The approved version keeps applying until then."""
        must_be_person(actor, "restore")
        found = await self.existing(tenant_id, definition_id)
        said = clean_note(note)
        return await self.draft(
            tenant_id,
            actor,
            found.record_type,
            name=found.name,
            stages=found.stages,
            moves=found.moves,
            note=f"restored from version {found.version}" + (f": {said}" if said else ""),
        )

    async def rollback(
        self, tenant_id: UUID, actor: Actor, record_type: str, *, note: str = ""
    ) -> Definition:
        """One step back (wave 3): a draft of the version approved before the one in force,
        for a person to approve. The version in force keeps applying until then."""
        must_be_person(actor, "roll back")
        kind = self.kind(record_type)
        current = await self.current(tenant_id, kind.record_type)
        group = await self._store.group(tenant_id, kind.record_type)
        earlier = [d for d in group if d.version < current.version and d.approved_at is not None]
        if not earlier:
            raise ConflictError("no earlier approved version to roll back to")
        previous = max(earlier, key=lambda d: d.version)
        return await self.restore(tenant_id, actor, previous.id, note=note)

    # ---- instances ------------------------------------------------------------------------

    async def _add_line(
        self,
        instance: Instance,
        action: InstanceAction,
        *,
        to: str,
        origin: LineOrigin,
        actor: Actor | None = None,
        from_stage: str | None = None,
        reason: str = "",
    ) -> InstanceLine:
        line = InstanceLine(
            id=self._new_id(),
            tenant_id=instance.tenant_id,
            instance_id=instance.id,
            action=action,
            to_stage=to,
            at=self._now(),
            origin=origin,
            from_stage=from_stage,
            by_user=actor.user_id if actor is not None else None,
            by_employee=actor.employee if actor is not None else "",
            reason=reason,
        )
        await self._store.add_move(line)
        return line

    async def _begin(
        self,
        tenant_id: UUID,
        kind: RecordKind,
        record_id: UUID,
        stage: str,
        *,
        actor: Actor | None,
        source: InstanceSource,
    ) -> Instance:
        definition = await self.current(tenant_id, kind.record_type)
        found = definition.stage(stage)
        if found is None:
            raise ValidationError(f"{stage[:40]} is not a stage of the {kind.noun} workflow")
        now = self._now()
        instance = Instance(
            id=self._new_id(),
            tenant_id=tenant_id,
            definition_id=definition.id,
            definition_version=definition.version,
            owner=kind.owner,
            record_type=kind.record_type,
            record_id=record_id,
            stage=found.key,
            entered_at=now,
            created_at=now,
            updated_at=now,
            source=source,
        )
        if await self._store.add_instance(instance):
            await self._add_line(
                instance,
                "started",
                to=found.key,
                origin=actor.origin if actor is not None else "system",
                actor=actor,
            )
        kept = await self._store.instance_of(tenant_id, kind.record_type, record_id)
        if kept is None:
            raise ConflictError(f"the {kind.noun}'s workflow could not be started")
        return kept

    async def start(
        self, tenant_id: UUID, record_type: str, record_id: UUID, stage: str, actor: Actor
    ) -> Instance:
        """The record's instance, started in `stage` when the record has none yet."""
        kind = self.kind(record_type)
        found = await self._store.instance_of(tenant_id, kind.record_type, record_id)
        if found is not None:
            return found
        return await self._begin(tenant_id, kind, record_id, stage, actor=actor, source="owner")

    async def apply(
        self,
        tenant_id: UUID,
        record_type: str,
        record_id: UUID,
        to: str,
        *,
        actor: Actor,
        reason: str = "",
        current: str | None = None,
        checks: CheckPort | None = None,
        expected_from: str | None = None,
    ) -> Applied:
        """The one place a stage changes.

        `current` is the stage as the owner's own record has it, for an owner that keeps
        it (orders): a record with no instance yet starts there, and an instance out of step
        is put back in step with a history line first. `checks` is the owner's check port
        for this move, else the one it registered. `expected_from` refuses the move when the
        record left that stage meanwhile (a timer's)."""
        kind = self.kind(record_type)
        instance = await self._store.instance_of(tenant_id, kind.record_type, record_id, lock=True)
        if instance is None:
            if current is None:
                raise NotFoundError(f"that {kind.noun} has no workflow yet")
            await self._begin(tenant_id, kind, record_id, current, actor=None, source="backfill")
            instance = await self._store.instance_of(
                tenant_id, kind.record_type, record_id, lock=True
            )
            if instance is None:
                raise ConflictError(f"the {kind.noun}'s workflow could not be started")
        definition = await self._store.get(tenant_id, instance.definition_id)
        if definition is None:
            raise ConflictError(f"the {kind.noun}'s workflow is missing")
        synced = False
        if current is not None and instance.stage != current:
            if definition.stage(current) is None:
                raise ConflictError(f"{current[:40]} is not a stage of the {kind.noun} workflow")
            before = instance.stage
            instance = replace(instance, stage=current, entered_at=self._now())
            await self._store.save_instance(replace(instance, updated_at=self._now()))
            await self._add_line(
                instance,
                "synced",
                to=current,
                origin="system",
                from_stage=before,
                reason=f"in step with the {kind.noun}",
            )
            synced = True
        if expected_from is not None and instance.stage != expected_from:
            raise ConflictError(f"the {kind.noun} moved meanwhile")
        move, cleaned = check_move(kind, definition, instance, to, actor.origin, reason)
        port = checks if checks is not None else self._checks.get(kind.record_type)
        if port is not None:
            refused = await port.refusal(tenant_id, instance, to, move.checks)
            if refused:
                raise ConflictError(refused)
        elif move.checks:
            raise ConflictError(f"the checks of this move are not connected for {kind.owner}")
        now = self._now()
        moved = replace(instance, stage=to, entered_at=now, updated_at=now)
        await self._store.save_instance(moved)
        line = await self._add_line(
            moved,
            "moved",
            to=to,
            origin=actor.origin,
            actor=actor,
            from_stage=instance.stage,
            reason=cleaned,
        )
        if self._hook is not None:
            await self._hook.moved(moved, instance.stage, definition, kind.noun)
        return Applied(moved, line, cleaned, synced)

    async def instance(self, tenant_id: UUID, instance_id: UUID) -> Instance:
        found = await self._store.instance(tenant_id, instance_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that workflow instance is not in your records")
        return found

    async def instance_of(self, tenant_id: UUID, record_type: str, record_id: UUID) -> Instance:
        kind = self.kind(record_type)
        found = await self._store.instance_of(tenant_id, kind.record_type, record_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError(f"that {kind.noun} has no workflow yet")
        return found

    async def moves(self, tenant_id: UUID, instance_id: UUID) -> list[InstanceLine]:
        found = await self.instance(tenant_id, instance_id)
        return await self._store.moves(tenant_id, found.id)

    async def page_instances(
        self,
        tenant_id: UUID,
        record_type: str,
        *,
        stage: str = "",
        frozen: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Instance], int]:
        kind = self.kind(record_type)
        return await self._store.page_instances(
            tenant_id,
            record_type=kind.record_type,
            stage=stage.strip(),
            frozen=frozen,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def move(
        self, tenant_id: UUID, actor: Actor, instance_id: UUID, to: str, *, reason: str = ""
    ) -> Applied:
        """A move asked from the workflow routes. A record whose owner keeps its stage is
        moved on the owner's own routes, where the owner's permission and rules apply."""
        found = await self.instance(tenant_id, instance_id)
        kind = self.kind(found.record_type)
        if kind.owner_moves:
            raise ConflictError(
                f"{a_or_an(kind.noun)} is moved by {kind.owner}, on its own screen and routes"
            )
        return await self.apply(
            tenant_id, kind.record_type, found.record_id, to.strip(), actor=actor, reason=reason
        )

    async def freeze(
        self, tenant_id: UUID, actor: Actor, instance_id: UUID, *, reason: str
    ) -> Instance:
        """Freeze an instance: no move is made, by anyone, until it is unfrozen."""
        found = await self.instance(tenant_id, instance_id)
        kind = self.kind(found.record_type)
        locked = await self._store.instance(tenant_id, found.id, lock=True) or found
        if locked.frozen:
            raise ConflictError(f"the {kind.noun} is already frozen")
        cleaned = clean_reason(reason)
        if not cleaned:
            raise ValidationError("say why it is frozen")
        now = self._now()
        frozen = replace(
            locked,
            frozen=True,
            frozen_reason=cleaned,
            frozen_by=actor.user_id,
            frozen_at=now,
            updated_at=now,
        )
        await self._store.save_instance(frozen)
        await self._add_line(
            frozen,
            "frozen",
            to=frozen.stage,
            origin=actor.origin,
            actor=actor,
            from_stage=frozen.stage,
            reason=cleaned,
        )
        await self._record(actor, "workflows.instance.paused", frozen)
        return frozen

    async def unfreeze(
        self, tenant_id: UUID, actor: Actor, instance_id: UUID, *, reason: str
    ) -> Instance:
        found = await self.instance(tenant_id, instance_id)
        kind = self.kind(found.record_type)
        locked = await self._store.instance(tenant_id, found.id, lock=True) or found
        if not locked.frozen:
            raise ConflictError(f"the {kind.noun} is not frozen")
        cleaned = clean_reason(reason)
        if not cleaned:
            raise ValidationError("say why it is unfrozen")
        now = self._now()
        thawed = replace(
            locked,
            frozen=False,
            frozen_reason="",
            frozen_by=None,
            frozen_at=None,
            updated_at=now,
        )
        await self._store.save_instance(thawed)
        await self._add_line(
            thawed,
            "unfrozen",
            to=thawed.stage,
            origin=actor.origin,
            actor=actor,
            from_stage=thawed.stage,
            reason=cleaned,
        )
        await self._record(actor, "workflows.instance.resumed", thawed)
        return thawed

    # ---- the running-workflow viewer ------------------------------------------------------

    async def _record(
        self, actor: Actor, action: str, instance: Instance, **detail: str | None
    ) -> None:
        """An entry in the organization's audit log: who, what, which instance. Ids and
        stage keys only."""
        if self._audit is None:
            return
        await self._audit.record(
            AuditRecord(
                actor_kind="user" if actor.origin == "person" else "system",
                actor_id=actor.user_id,
                action=action,
                target_type="workflow_instance",
                target_id=str(instance.id),
                detail={
                    "record_type": instance.record_type,
                    "record_id": str(instance.record_id),
                    "stage": instance.stage,
                    **detail,
                },
            )
        )

    async def finished(self, tenant_id: UUID) -> dict[str, frozenset[str]]:
        """Per record type, the stages where a workflow is over, by its approved version
        (the owner's default before one is installed)."""
        found: dict[str, frozenset[str]] = {}
        for kind in self._kinds.values():
            definition = await self._store.approved(tenant_id, kind.record_type)
            stages = definition.stages if definition is not None else kind.default.stages
            found[kind.record_type] = finished_stages(stages)
        return found

    async def browse(
        self,
        tenant_id: UUID,
        *,
        record_type: str = "",
        status: RunStatus | None = None,
        stage: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Instance], int]:
        """Running, paused and finished workflows of every kind, last changed first."""
        if record_type.strip():
            self.kind(record_type)
        return await self._store.browse(
            tenant_id,
            finished=await self.finished(tenant_id),
            record_type=record_type.strip(),
            status=status,
            stage=stage.strip(),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def definition_of(self, tenant_id: UUID, instance: Instance) -> Definition:
        found = await self._store.get(tenant_id, instance.definition_id)
        if found is None:
            raise ConflictError("the record's workflow is missing")
        return found

    def cancel_target(self, instance: Instance, definition: Definition) -> Move | None:
        """The move that cancels this workflow from where it stands, when the runtime may
        make it: the kind is moved from its workflow and a person may move it to an active
        cancelled stage."""
        kind = self.kind(instance.record_type)
        if kind.owner_moves:
            return None
        return cancel_move(definition, instance.stage)

    async def cancel(
        self, tenant_id: UUID, actor: Actor, instance_id: UUID, *, reason: str
    ) -> Applied:
        """Cancel a running workflow: move it to its cancelled stage, as a person, with a
        reason. A record whose owner keeps its stage is cancelled on its owner's screen."""
        must_be_person(actor, "cancel")
        found = await self.instance(tenant_id, instance_id)
        kind = self.kind(found.record_type)
        if kind.owner_moves:
            raise ConflictError(
                f"{a_or_an(kind.noun)} is cancelled by {kind.owner}, on its own screen"
            )
        definition = await self.definition_of(tenant_id, found)
        move = cancel_move(definition, found.stage)
        if move is None:
            raise ConflictError(
                f"there is no way to cancel {a_or_an(kind.noun)} that is "
                f"{definition.label(found.stage).lower()}"
            )
        cleaned = clean_reason(reason)
        if not cleaned:
            raise ValidationError("say why the workflow is cancelled")
        applied = await self.apply(
            tenant_id, kind.record_type, found.record_id, move.to_stage, actor=actor, reason=cleaned
        )
        await self._record(
            actor, "workflows.instance.cancelled", applied.instance, from_stage=found.stage
        )
        return applied

    # ---- timed moves ----------------------------------------------------------------------

    async def due(self, tenant_id: UUID, *, limit: int = 200) -> list[Due]:
        """The timed moves that are due, longest waiting first within each move. Frozen
        instances are left out. Only kinds already in use have instances."""
        found: list[Due] = []
        now = self._now()
        for kind in self._kinds.values():
            definition = await self._store.approved(tenant_id, kind.record_type)
            if definition is None:
                continue
            for move in definition.timed:
                if len(found) >= limit or move.after is None:
                    break
                instances = await self._store.due(
                    tenant_id,
                    definition.id,
                    move.from_stage,
                    now - move.after.delta,
                    limit - len(found),
                )
                found.extend(
                    Due(
                        instance_id=instance.id,
                        record_type=kind.record_type,
                        record_id=instance.record_id,
                        from_stage=move.from_stage,
                        to_stage=move.to_stage,
                        reason=timer_reason(definition, move),
                    )
                    for instance in instances
                )
        return found

    async def run_due(self, tenant_id: UUID, due: Due) -> bool:
        """Make one due timed move, through the same `apply` as every move, as a timer.
        False when it is no longer due (moved meanwhile, frozen, the timer changed)."""
        kind = self.kind(due.record_type)
        instance = await self._store.instance(tenant_id, due.instance_id)
        if instance is None or instance.stage != due.from_stage or instance.frozen:
            return False
        definition = await self._store.get(tenant_id, instance.definition_id)
        move = definition.move(due.from_stage, due.to_stage) if definition else None
        if definition is None or move is None or not is_due(instance, move, self._now()):
            return False
        reason = timer_reason(definition, move)
        mover = self._movers.get(kind.record_type)
        if mover is not None:
            await mover.move(
                tenant_id,
                instance.record_id,
                due.to_stage,
                expected_from=due.from_stage,
                reason=reason,
            )
        else:
            await self.apply(
                tenant_id,
                kind.record_type,
                instance.record_id,
                due.to_stage,
                actor=Actor.timer(),
                reason=reason,
                expected_from=due.from_stage,
            )
        return True

    async def run_timers(self, tenant_id: UUID, *, limit: int = 200) -> TimerRun:
        """Every due timed move, one after another, on this one session. A refused move
        (a check failed, frozen meanwhile) is left for the next run. The scheduler runs
        each move in its own transaction instead (see `hosts/scheduler`)."""
        moved = skipped = refused = 0
        for due in await self.due(tenant_id, limit=limit):
            try:
                if await self.run_due(tenant_id, due):
                    moved += 1
                else:
                    skipped += 1
            except ConnectError:
                refused += 1
        return TimerRun(moved, skipped, refused)
