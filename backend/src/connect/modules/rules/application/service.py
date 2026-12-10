"""The rule set use cases: the kinds, drafts, approving, retiring, history, and finding the
current set for a scope.

Who may do it is decided before the call, by the route's permission or by the calling
module; the service adds the rule that never bends: only a person approves, retires or
changes a draft, and an AI employee only proposes. Every call names the organization, and a
rule set that is not that organization's is answered as not found. Every change writes a
history line. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.rules.application.ports import ConflictInbox, RuleStore
from connect.modules.rules.domain.approval import (
    COMPARISONS,
    ApprovalConflict,
    Comparison,
    conflicts_of,
    every_conflict,
)
from connect.modules.rules.domain.rules import (
    Action,
    Actor,
    HistoryLine,
    Origin,
    RuleKind,
    RuleSet,
    State,
    check_draft,
    check_effective,
    clean_body,
    clean_lookup,
    clean_name,
    clean_note,
    clean_scope,
    current_versions,
    must_be_person,
    resolve,
    scope_key,
    superseded,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class RuleService:
    def __init__(
        self,
        store: RuleStore,
        kinds: Sequence[RuleKind],
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        comparisons: Mapping[tuple[str, str], Comparison] | None = None,
        inbox: ConflictInbox | None = None,
    ) -> None:
        self._store = store
        # How each kind's bodies are compared for conflicts (wave 3), and where a conflict
        # found at approval goes for the organization's rule approver.
        self._comparisons = dict(COMPARISONS if comparisons is None else comparisons)
        self._inbox = inbox
        self._kinds: dict[tuple[str, str], RuleKind] = {}
        for kind in kinds:
            if (kind.owner, kind.key) in self._kinds:
                raise ValueError(f"the rule kind {kind.owner}/{kind.key} is registered twice")
            if not set(kind.required) <= set(kind.scope_keys):
                raise ValueError(f"{kind.owner}/{kind.key} requires a scope key it does not name")
            self._kinds[(kind.owner, kind.key)] = kind
        self._now = now
        self._new_id = new_id

    # ---- kinds ----------------------------------------------------------------------------

    def kinds(self) -> tuple[RuleKind, ...]:
        return tuple(self._kinds.values())

    def kind(self, owner: str, key: str) -> RuleKind:
        found = self._kinds.get((owner.strip(), key.strip()))
        if found is None:
            raise NotFoundError("there is no such kind of rule set")
        return found

    def today(self) -> date:
        return self._now().date()

    # ---- reading --------------------------------------------------------------------------

    async def get(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet | None:
        found = await self._store.get(tenant_id, rule_set_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def existing(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet:
        found = await self.get(tenant_id, rule_set_id)
        if found is None:
            raise NotFoundError("that rule set is not in your records")
        return found

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str = "",
        kind: str = "",
        state: State | None = None,
        origin: Origin | None = None,
        scope: Mapping[str, str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RuleSet], int]:
        return await self._store.page(
            tenant_id,
            owner=owner.strip(),
            kind=kind.strip(),
            state=state,
            origin=origin,
            scope={k.strip(): " ".join(v.split()) for k, v in (scope or {}).items()},
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def versions(self, tenant_id: UUID, rule_set_id: UUID) -> list[RuleSet]:
        """Every version of the set's owner, kind and scope, oldest first."""
        found = await self.existing(tenant_id, rule_set_id)
        return await self._store.group(tenant_id, found.owner, found.kind, found.scope_key)

    async def history(self, tenant_id: UUID, rule_set_id: UUID) -> list[HistoryLine]:
        found = await self.existing(tenant_id, rule_set_id)
        return await self._store.history(tenant_id, found.id)

    async def current(
        self, tenant_id: UUID, owner: str, kind: str, on: date | None = None
    ) -> list[RuleSet]:
        """Every scope's current version of one owner's kind, on `on` (today by default)."""
        registered = self.kind(owner, kind)
        sets = await self._store.of_kind(
            tenant_id, registered.owner, registered.key, states=("approved",)
        )
        found = current_versions(sets, on or self.today())
        return sorted(found.values(), key=lambda s: (s.scope_key, s.version))

    async def listed(self, tenant_id: UUID, owner: str, kind: str) -> list[RuleSet]:
        """Every approved and retired version of one owner's kind: what was ever in use."""
        registered = self.kind(owner, kind)
        return await self._store.of_kind(
            tenant_id, registered.owner, registered.key, states=("approved", "retired")
        )

    async def resolve(
        self,
        tenant_id: UUID,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        on: date | None = None,
    ) -> RuleSet | None:
        """The most specific current set that fits the scope, or None: the owner's code then
        applies its own default."""
        registered = self.kind(owner, kind)
        sets = await self._store.of_kind(
            tenant_id, registered.owner, registered.key, states=("approved",)
        )
        return resolve(registered, sets, clean_lookup(registered, scope), on or self.today())

    # ---- changing -------------------------------------------------------------------------

    async def _note(
        self, rule_set: RuleSet, action: Action, actor: Actor | None, note: str = ""
    ) -> None:
        await self._store.add_history(
            HistoryLine(
                id=self._new_id(),
                tenant_id=rule_set.tenant_id,
                rule_set_id=rule_set.id,
                at=self._now(),
                action=action,
                state=rule_set.state,
                by_user=actor.user_id if actor is not None else None,
                by_employee=actor.employee if actor is not None else "",
                note=note,
            )
        )

    async def draft(
        self,
        tenant_id: UUID,
        actor: Actor,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        body: Mapping[str, Any],
        *,
        name: str = "",
        effective_from: date | None = None,
        note: str = "",
    ) -> RuleSet:
        """A new draft, the next version of its scope. Made by an AI employee it is marked
        proposed, for a person to approve."""
        actor = actor.checked()
        registered = self.kind(owner, kind)
        cleaned_scope = clean_scope(registered, scope)
        cleaned_body = clean_body(registered, body)
        group = await self._store.group(
            tenant_id, registered.owner, registered.key, scope_key(cleaned_scope), lock=True
        )
        now = self._now()
        employee = not actor.is_person
        rule_set = RuleSet(
            id=self._new_id(),
            tenant_id=tenant_id,
            owner=registered.owner,
            kind=registered.key,
            scope=cleaned_scope,
            version=max((s.version for s in group), default=0) + 1,
            state="draft",
            body=cleaned_body,
            created_at=now,
            updated_at=now,
            name=clean_name(name),
            effective_from=effective_from,
            origin="employee" if employee else "person",
            proposed_by=actor.employee if employee else "",
            created_by=actor.user_id,
            updated_by=actor.user_id,
            note=clean_note(note),
        )
        await self._store.add(rule_set)
        await self._note(rule_set, "proposed" if employee else "created", actor, rule_set.note)
        return rule_set

    async def change(
        self,
        tenant_id: UUID,
        actor: Actor,
        rule_set_id: UUID,
        body: Mapping[str, Any],
        *,
        name: str = "",
        effective_from: date | None = None,
        note: str = "",
    ) -> RuleSet:
        """A person changes a draft. An approved or retired version never changes: a new
        draft is the next version."""
        by = must_be_person(actor.checked(), "change")
        found = await self.existing(tenant_id, rule_set_id)
        check_draft(found, "changed")
        registered = self.kind(found.owner, found.kind)
        changed = replace(
            found,
            body=clean_body(registered, body),
            name=clean_name(name),
            effective_from=effective_from,
            note=clean_note(note),
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save(changed)
        await self._note(changed, "changed", actor, changed.note)
        return changed

    async def approve(
        self,
        tenant_id: UUID,
        actor: Actor,
        rule_set_id: UUID,
        *,
        effective_from: date | None = None,
        note: str = "",
    ) -> RuleSet:
        """A person approves a draft from a day (the draft's, else today), never one already
        past. Every approved version of its scope that applies from that day or later is
        retired, so one version is current on any day."""
        by = must_be_person(actor.checked(), "approve")
        found = await self.existing(tenant_id, rule_set_id)
        group = await self._store.group(
            tenant_id, found.owner, found.kind, found.scope_key, lock=True
        )
        fresh = next((s for s in group if s.id == found.id), found)
        check_draft(fresh, "approved")
        self.kind(fresh.owner, fresh.kind)
        today = self.today()
        effective = check_effective(effective_from or fresh.effective_from or today, today)
        now = self._now()
        approved = replace(
            fresh,
            state="approved",
            effective_from=effective,
            approved_at=now,
            approved_by=by,
            updated_at=now,
            updated_by=by,
        )
        for other in superseded(approved, group):
            retired = replace(
                other,
                state="retired",
                retired_at=now,
                retired_by=by,
                retire_reason=f"replaced by version {approved.version}",
                updated_at=now,
                updated_by=by,
            )
            await self._store.save(retired)
            await self._note(retired, "superseded", actor, retired.retire_reason)
        await self._store.save(approved)
        await self._note(approved, "approved", actor, clean_note(note))
        return approved

    async def retire(
        self, tenant_id: UUID, actor: Actor, rule_set_id: UUID, *, reason: str = ""
    ) -> RuleSet:
        """A person retires a draft or an approved version. It is kept, and never used
        again."""
        by = must_be_person(actor.checked(), "retire")
        found = await self.existing(tenant_id, rule_set_id)
        if found.state == "retired":
            raise ConflictError("this version is already retired")
        cleaned = clean_note(reason)
        if found.state == "approved" and not cleaned:
            raise ValidationError("say why the rules stop applying")
        now = self._now()
        retired = replace(
            found,
            state="retired",
            retired_at=now,
            retired_by=by,
            retire_reason=cleaned,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save(retired)
        await self._note(retired, "retired", actor, cleaned)
        return retired

    async def approve_now(
        self,
        tenant_id: UUID,
        actor: Actor,
        owner: str,
        kind: str,
        scope: Mapping[str, object],
        body: Mapping[str, Any],
        *,
        name: str = "",
        note: str = "",
    ) -> RuleSet:
        """A person saves rules that apply from today: a draft approved at once by the same
        person, as on Intake's Rules screen, where saving has always added a version that
        applies at once."""
        must_be_person(actor.checked(), "approve")
        made = await self.draft(tenant_id, actor, owner, kind, scope, body, name=name, note=note)
        return await self.approve(tenant_id, actor, made.id, effective_from=self.today())

    # ---- versions: restore, roll back, end (wave 3) ----------------------------------

    async def restore(
        self, tenant_id: UUID, actor: Actor, rule_set_id: UUID, *, note: str = ""
    ) -> RuleSet:
        """A new draft with the rules of an earlier version (any state): the next version
        of its scope, for a person to approve. Nothing applies until then."""
        must_be_person(actor.checked(), "restore")
        found = await self.existing(tenant_id, rule_set_id)
        made = await self.draft(
            tenant_id,
            actor,
            found.owner,
            found.kind,
            found.scope,
            found.body,
            name=found.name,
            note=clean_note(note) or f"restored from version {found.version}",
        )
        await self._note(made, "restored", actor, f"from version {found.version}")
        return made

    async def rollback(
        self, tenant_id: UUID, actor: Actor, rule_set_id: UUID, *, note: str = ""
    ) -> RuleSet:
        """One step back: a draft of the version approved before the one in force for this
        scope, for a person to approve. The version in force keeps applying until then."""
        found = await self.existing(tenant_id, rule_set_id)
        group = await self._store.group(tenant_id, found.owner, found.kind, found.scope_key)
        current = current_versions(group, self.today()).get(found.scope_key)
        if current is None:
            raise ConflictError("no version of these rules is in force to roll back from")
        earlier = [s for s in group if s.version < current.version and s.approved_at is not None]
        if not earlier:
            raise ConflictError("no earlier approved version to roll back to")
        previous = max(earlier, key=lambda s: s.version)
        return await self.restore(
            tenant_id,
            actor,
            previous.id,
            note=clean_note(note)
            or f"roll back from version {current.version} to version {previous.version}",
        )

    async def end(
        self, tenant_id: UUID, actor: Actor, rule_set_id: UUID, last_day: date, *, note: str = ""
    ) -> RuleSet:
        """A person sets the last day an approved version applies (never a day already
        past, never before it starts). After it the scope has no version in force until
        another is approved."""
        by = must_be_person(actor.checked(), "end")
        found = await self.existing(tenant_id, rule_set_id)
        if found.state != "approved":
            raise ConflictError("only an approved version is given a last day")
        if last_day < self.today():
            raise ValidationError("the last day cannot be a day already past")
        if found.effective_from is not None and last_day < found.effective_from:
            raise ValidationError("the last day cannot be before the version starts")
        ended = replace(found, effective_to=last_day, updated_at=self._now(), updated_by=by)
        await self._store.save(ended)
        await self._note(
            ended, "ended", actor, clean_note(note) or f"last day {last_day.isoformat()}"
        )
        return ended

    # ---- conflicts (wave 3) -----------------------------------------------------------

    async def conflicts_for(
        self, tenant_id: UUID, rule_set_id: UUID, on: date | None = None
    ) -> list[ApprovalConflict]:
        """What a version (a draft about to be approved, or an approved one) conflicts with
        among the current versions of its kind. Reads only."""
        found = await self.existing(tenant_id, rule_set_id)
        kind = self.kind(found.owner, found.kind)
        sets = await self._store.of_kind(tenant_id, kind.owner, kind.key, states=("approved",))
        current = list(current_versions(sets, on or self.today()).values())
        return conflicts_of(kind, found, current, self._comparisons.get((kind.owner, kind.key)))

    async def conflicts(
        self, tenant_id: UUID, owner: str, kind: str, on: date | None = None
    ) -> list[ApprovalConflict]:
        """Every conflict among one kind's current versions, each pair once."""
        registered = self.kind(owner, kind)
        sets = await self._store.of_kind(
            tenant_id, registered.owner, registered.key, states=("approved",)
        )
        current = sorted(
            current_versions(sets, on or self.today()).values(), key=lambda s: s.scope_key
        )
        return every_conflict(
            registered, current, self._comparisons.get((registered.owner, registered.key))
        )

    async def approve_and_check(
        self,
        tenant_id: UUID,
        actor: Actor,
        rule_set_id: UUID,
        *,
        effective_from: date | None = None,
        note: str = "",
    ) -> tuple[RuleSet, list[ApprovalConflict]]:
        """Approve as `approve` does (what applies is unchanged), then find what the new
        version conflicts with on the day it starts. Each conflict is raised once for the
        organization's rule approver."""
        approved = await self.approve(
            tenant_id, actor, rule_set_id, effective_from=effective_from, note=note
        )
        found = await self.conflicts_for(tenant_id, approved.id, approved.effective_from)
        if found and self._inbox is not None:
            for conflict in found:
                await self._inbox.raise_conflict(tenant_id, approved, conflict)
        return approved, found
