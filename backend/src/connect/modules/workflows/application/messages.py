"""Messages on a stage change: the rules, preparing a message when a record enters a
stage, a person sending or turning it down, the workflow worker sending what a rule sends
automatically, and the problems a running workflow ran into.

`moved` is the `StageHook` `WorkflowService.apply` calls after every move, in the same
transaction. It only writes: the message waits for a person unless its rule says "send
automatically", and then the workflow worker sends it. Nothing leaves from inside a move.

Who may do it is decided before the call by the route's permission. The service adds what
never bends: "send automatically" is turned on, and a rule that sends automatically is
changed, only by a person who approves workflows (`may_automate`); a message leaves its
waiting state once; every send and refusal is in the audit log.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.workflows.application.ports import (
    StageMessageStore,
    StageSender,
    WorkflowStore,
)
from connect.modules.workflows.domain.messages import (
    CHANNEL_WORDS,
    OPEN_STATUSES,
    Channel,
    MessageStatus,
    Problem,
    ProblemKind,
    RuleAction,
    RuleLine,
    Sent,
    StageMessage,
    StageRule,
    channel_of,
    clean_body,
    clean_problem,
    clean_rule_name,
    fill,
)
from connect.modules.workflows.domain.workflows import (
    Definition,
    Instance,
    RecordKind,
    clean_reason,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
DEFAULT_WORDS = "The {record} is now {stage}."
"""Used when a rule has no words of its own and the organization has no template."""
AUTOMATE = "only a person who approves workflows can make a rule send automatically"


class StageMessageService:
    def __init__(
        self,
        store: StageMessageStore,
        workflows: WorkflowStore,
        kinds: Sequence[RecordKind],
        sender: StageSender,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._workflows = workflows
        self._kinds: Mapping[str, RecordKind] = {k.record_type: k for k in kinds}
        self._sender = sender
        self._audit = audit
        self._now = now
        self._new_id = new_id

    # ---- rules ----------------------------------------------------------------------------

    def _kind(self, record_type: str) -> RecordKind:
        found = self._kinds.get(record_type.strip())
        if found is None:
            raise NotFoundError("there is no workflow for that kind of record")
        return found

    async def _labels(self, tenant_id: UUID, kind: RecordKind) -> dict[str, str]:
        definition = await self._workflows.approved(tenant_id, kind.record_type)
        stages = definition.stages if definition is not None else kind.default.stages
        return {stage.key: stage.label for stage in stages}

    async def rules(self, tenant_id: UUID, record_type: str = "") -> list[StageRule]:
        if record_type.strip():
            self._kind(record_type)
        return await self._store.rules(tenant_id, record_type.strip())

    async def rule(self, tenant_id: UUID, rule_id: UUID) -> StageRule:
        found = await self._store.rule(tenant_id, rule_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that rule is not in your records")
        return found

    async def rule_history(self, tenant_id: UUID, rule_id: UUID) -> list[RuleLine]:
        found = await self.rule(tenant_id, rule_id)
        return await self._store.rule_lines(tenant_id, found.id)

    async def _line(self, rule: StageRule, action: RuleAction, by: UUID, note: str = "") -> None:
        await self._store.add_rule_line(
            RuleLine(
                id=self._new_id(),
                tenant_id=rule.tenant_id,
                rule_id=rule.id,
                at=self._now(),
                action=action,
                by_user=by,
                note=note,
            )
        )
        await self._audit_entry(
            by, f"workflows.stage_rule.{action}", "workflow_stage_rule", rule.id
        )

    async def add_rule(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        record_type: str,
        stage: str,
        channel: str,
        name: str = "",
        body: str = "",
        send_automatically: bool = False,
        active: bool = True,
        may_automate: bool = False,
    ) -> StageRule:
        """A new rule. "Send automatically" is off unless asked for by a person who
        approves workflows."""
        kind = self._kind(record_type)
        labels = await self._labels(tenant_id, kind)
        key = stage.strip()
        if key not in labels:
            raise ValidationError(f"{key[:40]} is not a stage of the {kind.noun} workflow")
        chosen = channel_of(channel)
        if send_automatically and not may_automate:
            raise PermissionDeniedError(AUTOMATE)
        now = self._now()
        made = StageRule(
            id=self._new_id(),
            tenant_id=tenant_id,
            record_type=kind.record_type,
            stage=key,
            channel=chosen,
            name=clean_rule_name(name, f"{CHANNEL_WORDS[chosen]} when {labels[key]}"),
            body=clean_body(body),
            send_automatically=send_automatically,
            active=active,
            created_at=now,
            created_by=by,
            updated_at=now,
            updated_by=by,
            automatic_by=by if send_automatically else None,
        )
        await self._store.add_rule(made)
        await self._line(made, "created", by)
        if send_automatically:
            await self._line(made, "automatic_on", by)
        return made

    async def change_rule(
        self,
        tenant_id: UUID,
        by: UUID,
        rule_id: UUID,
        *,
        stage: str | None = None,
        channel: str | None = None,
        name: str | None = None,
        body: str | None = None,
        send_automatically: bool | None = None,
        active: bool | None = None,
        may_automate: bool = False,
    ) -> StageRule:
        """Change a rule. A rule that sends automatically, before or after, is changed only
        by a person who approves workflows. Messages already prepared keep their words."""
        found = await self.rule(tenant_id, rule_id)
        kind = self._kind(found.record_type)
        automatic = found.send_automatically if send_automatically is None else send_automatically
        if (found.send_automatically or automatic) and not may_automate:
            raise PermissionDeniedError(AUTOMATE)
        key = found.stage if stage is None else stage.strip()
        if key != found.stage:
            labels = await self._labels(tenant_id, kind)
            if key not in labels:
                raise ValidationError(f"{key[:40]} is not a stage of the {kind.noun} workflow")
        chosen = found.channel if channel is None else channel_of(channel)
        changed = replace(
            found,
            stage=key,
            channel=chosen,
            name=found.name if name is None else clean_rule_name(name, found.name),
            body=found.body if body is None else clean_body(body),
            send_automatically=automatic,
            active=found.active if active is None else active,
            updated_at=self._now(),
            updated_by=by,
            automatic_by=(by if automatic and not found.send_automatically else found.automatic_by)
            if automatic
            else None,
        )
        if changed == replace(found, updated_at=changed.updated_at, updated_by=by):
            return found
        await self._store.save_rule(changed)
        await self._line(changed, "changed", by)
        if automatic != found.send_automatically:
            await self._line(changed, "automatic_on" if automatic else "automatic_off", by)
        if found.active and not changed.active:
            await self._line(changed, "switched_off", by)
        return changed

    # ---- preparing ------------------------------------------------------------------------

    async def moved(
        self, instance: Instance, from_stage: str, definition: Definition, noun: str
    ) -> None:
        """A record entered a stage: prepare a message for each active rule of it."""
        rules = await self._store.rules_for(
            instance.tenant_id, instance.record_type, instance.stage
        )
        if not rules:
            return
        values = {
            "stage": definition.label(instance.stage),
            "previous_stage": definition.label(from_stage),
            "record": noun,
        }
        templates: dict[Channel, str] = {}
        for rule in rules:
            words = rule.body
            if not words:
                if rule.channel not in templates:
                    templates[rule.channel] = (
                        await self._sender.wording(instance.tenant_id, rule.channel)
                    ) or DEFAULT_WORDS
                words = templates[rule.channel]
            await self._store.add_message(
                StageMessage(
                    id=self._new_id(),
                    tenant_id=instance.tenant_id,
                    rule_id=rule.id,
                    instance_id=instance.id,
                    record_type=instance.record_type,
                    record_id=instance.record_id,
                    from_stage=from_stage,
                    to_stage=instance.stage,
                    channel=rule.channel,
                    body=fill(words, values)[:1500],
                    status="queued" if rule.send_automatically else "waiting",
                    automatic=rule.send_automatically,
                    prepared_at=self._now(),
                )
            )

    # ---- messages -------------------------------------------------------------------------

    async def message(self, tenant_id: UUID, message_id: UUID) -> StageMessage:
        found = await self._store.message(tenant_id, message_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that message is not in your records")
        return found

    async def messages(
        self,
        tenant_id: UUID,
        *,
        status: MessageStatus | None = None,
        record_type: str = "",
        instance_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StageMessage], int]:
        return await self._store.messages(
            tenant_id,
            status=status,
            record_type=record_type.strip(),
            instance_id=instance_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def _locked_open(self, tenant_id: UUID, message_id: UUID) -> StageMessage:
        await self.message(tenant_id, message_id)
        locked = await self._store.message(tenant_id, message_id, lock=True)
        if locked is None or locked.status not in OPEN_STATUSES:
            raise ConflictError("that message was already sent or turned down")
        return locked

    async def _send(self, message: StageMessage, by: UUID | None) -> StageMessage:
        outcome: Sent = await self._sender.send(message, by=by)
        now = self._now()
        done = replace(
            message,
            status="sent" if outcome.sent else "not_sent",
            decided_by=message.decided_by if message.decided_by is not None else by,
            decided_at=message.decided_at or now,
            sent_at=now if outcome.sent else None,
            problem=clean_problem(outcome.problem),
            message_id=outcome.message_id,
        )
        await self._store.save_message(done)
        if not outcome.sent:
            await self.record_problem(
                message.tenant_id,
                message.instance_id,
                "message_not_sent",
                f"{CHANNEL_WORDS[message.channel].capitalize()} was not sent: "
                f"{outcome.problem or 'no reason given'}",
            )
        return done

    async def send(
        self, tenant_id: UUID, by: UUID, message_id: UUID, *, body: str | None = None
    ) -> StageMessage:
        """A person sends a prepared message, with its words changed if they wish."""
        locked = await self._locked_open(tenant_id, message_id)
        if body is not None:
            words = " ".join(body.split()) if locked.channel != "note" else body.strip()
            if not words:
                raise ValidationError("the message has no words")
            if len(words) > 1500:
                raise ValidationError("a message can be at most 1500 characters")
            locked = replace(locked, body=words)
        locked = replace(locked, decided_by=by, decided_at=self._now())
        done = await self._send(locked, by)
        await self._audit_entry(
            by,
            "workflows.stage_message.sent"
            if done.status == "sent"
            else "workflows.stage_message.not_sent",
            "workflow_stage_message",
            done.id,
            channel=done.channel,
        )
        return done

    async def turn_down(
        self, tenant_id: UUID, by: UUID, message_id: UUID, *, reason: str
    ) -> StageMessage:
        cleaned = clean_reason(reason)
        if not cleaned:
            raise ValidationError("say why the message is not sent")
        locked = await self._locked_open(tenant_id, message_id)
        done = replace(
            locked,
            status="turned_down",
            decided_by=by,
            decided_at=self._now(),
            problem=cleaned,
        )
        await self._store.save_message(done)
        await self._audit_entry(
            by, "workflows.stage_message.turned_down", "workflow_stage_message", done.id
        )
        return done

    async def send_queued(self, tenant_id: UUID, *, limit: int = 50) -> int:
        """The workflow worker's pass: send each message a rule sends automatically, in the
        name of the person who turned that on. A rule switched off or no longer automatic
        meanwhile leaves its message waiting for a person. How many were handled."""
        handled = 0
        for message in await self._store.queued(tenant_id, max(1, min(limit, MAX_PAGE))):
            rule = await self._store.rule(tenant_id, message.rule_id)
            if rule is None or not rule.active or not rule.send_automatically:
                await self._store.save_message(replace(message, status="waiting", automatic=False))
                handled += 1
                continue
            await self._send(message, rule.automatic_by)
            handled += 1
        return handled

    # ---- problems -------------------------------------------------------------------------

    async def record_problem(
        self, tenant_id: UUID, instance_id: UUID, kind: ProblemKind, detail: str
    ) -> Problem:
        problem = Problem(
            id=self._new_id(),
            tenant_id=tenant_id,
            instance_id=instance_id,
            at=self._now(),
            kind=kind,
            detail=clean_problem(detail),
        )
        await self._store.add_problem(problem)
        return problem

    async def problems(self, tenant_id: UUID, instance_id: UUID) -> list[Problem]:
        return await self._store.problems(tenant_id, instance_id)

    async def _audit_entry(
        self, by: UUID, action: str, target_type: str, target: UUID, **detail: str
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=by,
                action=action,
                target_type=target_type,
                target_id=str(target),
                detail=detail,
            )
        )
