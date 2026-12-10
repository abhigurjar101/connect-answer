"""Rule sets over HTTP: the kinds each module registers, a list with filters, one version,
every version of its scope, its history, a new draft, changing a draft, approving and
retiring, and the set that applies to a scope.

Looking needs `rules.see`; a draft and changing it need `rules.change`; approving and
retiring need `rules.approve`; writing a version and approving it in one step needs both.
The signed-in person is the one who approves: an AI employee never comes through these
routes, it proposes through its module. Every route names the
organization in the path, the signed-in person must belong to it, and a rule set of another
organization is answered as not found. A rule set's `legacy_id` is never returned. Nothing
is deleted. Intake's old rule routes keep their shapes and reach the same records.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.rules.api.dependencies import RulesClient, get_rules
from connect.modules.rules.api.permissions import APPROVE, CHANGE, SEE, WRITE_AND_APPROVE
from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.rules import (
    Actor,
    HistoryLine,
    Origin,
    RuleKind,
    RuleSet,
    State,
    origin_of,
    state_of,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/rules", tags=["rules"])

Client = Annotated[RulesClient, Depends(get_rules)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Short = Annotated[str, Query(max_length=40)]
Scope = Annotated[list[str] | None, Query()]
"""Each `key=value`, such as `payer_id=P1`."""


class RulesKindModel(BaseModel):
    owner: str
    key: str
    label: str
    description: str
    scope_keys: list[str]
    """The scope keys a set may name, the most telling first."""
    required: list[str]
    body_schema: dict[str, Any]
    """What a body holds, as a JSON schema. The owner's code decides."""

    @classmethod
    def of(cls, kind: RuleKind) -> RulesKindModel:
        return cls(
            owner=kind.owner,
            key=kind.key,
            label=kind.label,
            description=kind.description,
            scope_keys=list(kind.scope_keys),
            required=list(kind.required),
            body_schema=dict(kind.schema),
        )


class RulesKindsResponse(BaseModel):
    kinds: list[RulesKindModel]


class RulesRuleSetModel(BaseModel):
    id: UUID
    owner: str
    kind: str
    scope: dict[str, str]
    version: int
    name: str
    state: str
    """draft, approved or retired."""
    body: dict[str, Any]
    effective_from: date | None
    origin: str
    """person, or employee for a draft an AI employee proposed."""
    proposed_by: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None
    approved_at: datetime | None
    approved_by: UUID | None
    retired_at: datetime | None
    retired_by: UUID | None
    retire_reason: str
    note: str
    source: str
    effective_to: date | None = None
    """The last day an approved version applies (wave 3). None: until replaced."""

    @classmethod
    def of(cls, rule_set: RuleSet) -> RulesRuleSetModel:
        return cls(
            id=rule_set.id,
            owner=rule_set.owner,
            kind=rule_set.kind,
            scope=dict(rule_set.scope),
            version=rule_set.version,
            name=rule_set.name,
            state=rule_set.state,
            body=dict(rule_set.body),
            effective_from=rule_set.effective_from,
            origin=rule_set.origin,
            proposed_by=rule_set.proposed_by,
            created_at=rule_set.created_at,
            created_by=rule_set.created_by,
            updated_at=rule_set.updated_at,
            updated_by=rule_set.updated_by,
            approved_at=rule_set.approved_at,
            approved_by=rule_set.approved_by,
            retired_at=rule_set.retired_at,
            retired_by=rule_set.retired_by,
            retire_reason=rule_set.retire_reason,
            note=rule_set.note,
            source=rule_set.source,
            effective_to=rule_set.effective_to,
        )


class RulesRuleSetsResponse(BaseModel):
    rule_sets: list[RulesRuleSetModel]
    total: int


class RulesVersionsResponse(BaseModel):
    versions: list[RulesRuleSetModel]
    """Oldest first."""


class RulesHistoryLineModel(BaseModel):
    at: datetime
    action: str
    state: str
    by_user: UUID | None
    by_employee: str
    note: str

    @classmethod
    def of(cls, line: HistoryLine) -> RulesHistoryLineModel:
        return cls(
            at=line.at,
            action=line.action,
            state=line.state,
            by_user=line.by_user,
            by_employee=line.by_employee,
            note=line.note,
        )


class RulesHistoryResponse(BaseModel):
    lines: list[RulesHistoryLineModel]
    """Oldest first."""


class RulesDraftBody(BaseModel):
    owner: str = Field(max_length=40)
    kind: str = Field(max_length=60)
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=10)
    body: dict[str, Any] = Field(default_factory=dict[str, Any])
    name: str = Field(default="", max_length=200)
    effective_from: date | None = None
    note: str = Field(default="", max_length=1000)


class RulesApprovedBody(BaseModel):
    owner: str = Field(max_length=40)
    kind: str = Field(max_length=60)
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=10)
    body: dict[str, Any] = Field(default_factory=dict[str, Any])
    name: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=1000)


class RulesCurrentResponse(BaseModel):
    rule_sets: list[RulesRuleSetModel]
    """Each scope's version that applies on the day, by scope then version."""


class RulesChangeBody(BaseModel):
    body: dict[str, Any] = Field(default_factory=dict[str, Any])
    name: str = Field(default="", max_length=200)
    effective_from: date | None = None
    note: str = Field(default="", max_length=1000)


class RulesApproveBody(BaseModel):
    effective_from: date | None = None
    """From when the version applies: the draft's date, else today. Never a day past."""
    note: str = Field(default="", max_length=1000)


class RulesRetireBody(BaseModel):
    reason: str = Field(default="", max_length=1000)
    """Needed to retire an approved version."""


class RulesResolveResponse(BaseModel):
    rule_set: RulesRuleSetModel | None
    """The most specific current set that fits, or none: the owner's default applies."""


class RulesConflictModel(BaseModel):
    """A conflict between two approved versions of one kind (wave 3): a tie (two as
    specific for one scope), a specific version that loosens a broader one, a mandatory
    check lowered, or two policy check sets that disagree."""

    kind: str
    rule_set_id: str
    other_id: str
    other_version: int
    other_scope: dict[str, str]
    summary: str
    fingerprint: str

    @classmethod
    def of(cls, c: ApprovalConflict) -> RulesConflictModel:
        return cls(
            kind=c.kind,
            rule_set_id=c.rule_set_id,
            other_id=c.other_id,
            other_version=c.other_version,
            other_scope=dict(c.other_scope),
            summary=c.summary,
            fingerprint=c.fingerprint,
        )


class RulesApprovedModel(RulesRuleSetModel):
    conflicts: list[RulesConflictModel] = Field(default_factory=list["RulesConflictModel"])
    """What the approved version conflicts with on the day it starts; each is also a "Needs
    you" item for the rule approver. Approval is not refused for it."""


class RulesConflictsResponse(BaseModel):
    conflicts: list[RulesConflictModel]


class RulesRestoreBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class RulesEndBody(BaseModel):
    last_day: date
    """The last day the approved version applies; never a day already past."""
    note: str = Field(default="", max_length=1000)


def _scope(given: list[str] | None) -> dict[str, str]:
    values = given or []
    if len(values) > 10:
        raise ValidationError("name at most ten scope keys")
    found: dict[str, str] = {}
    for value in values:
        key, sep, rest = value.partition("=")
        if not sep or not key.strip() or len(value) > 160:
            raise ValidationError("give each scope as key=value")
        found[key.strip()] = rest.strip()
    return found


def _state(value: str) -> State | None:
    return state_of(value) if value else None


def _origin(value: str) -> Origin | None:
    return origin_of(value) if value else None


@router.get("/kinds", **SEE)
async def list_rule_kinds(client: Client) -> RulesKindsResponse:
    """Every kind of rule set a module registered."""
    return RulesKindsResponse(kinds=[RulesKindModel.of(k) for k in client.rules.kinds()])


@router.get("/rule-sets", **SEE)
async def list_rule_sets(
    client: Client,
    owner: Short = "",
    kind: Annotated[str, Query(max_length=60)] = "",
    state: Short = "",
    origin: Short = "",
    scope: Scope = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> RulesRuleSetsResponse:
    """Rule sets that fit the filters, last changed first, and how many fit in all."""
    found, total = await client.rules.page(
        client.tenant_id,
        owner=owner,
        kind=kind,
        state=_state(state),
        origin=_origin(origin),
        scope=_scope(scope),
        limit=limit,
        offset=offset,
    )
    return RulesRuleSetsResponse(rule_sets=[RulesRuleSetModel.of(s) for s in found], total=total)


@router.get("/resolve", **SEE)
async def resolve_rule_set(
    client: Client,
    owner: Short,
    kind: Annotated[str, Query(max_length=60)],
    scope: Scope = None,
    on: date | None = None,
) -> RulesResolveResponse:
    """The set that applies to the scope on a day (today when none is named): the most
    specific current one, or none."""
    found = await client.rules.resolve(client.tenant_id, owner, kind, _scope(scope), on)
    return RulesResolveResponse(rule_set=RulesRuleSetModel.of(found) if found else None)


@router.get("/current", **SEE)
async def list_current_rule_sets(
    client: Client,
    owner: Short,
    kind: Annotated[str, Query(max_length=60)],
    on: date | None = None,
) -> RulesCurrentResponse:
    """Every scope's version of one kind that applies on a day (today when none is named):
    what a screen listing the rules in force shows."""
    found = await client.rules.current(client.tenant_id, owner, kind, on)
    return RulesCurrentResponse(rule_sets=[RulesRuleSetModel.of(s) for s in found])


@router.post("/rule-sets/approved", **WRITE_AND_APPROVE)
async def add_approved_rule_set(body: RulesApprovedBody, client: Client) -> RulesRuleSetModel:
    """Write the next version of a scope and approve it at once, from today: a draft approved
    by the same person, kept with both steps in its history. For a screen where saving the
    rules makes them apply, as Intake's always did. Needs `rules.change` and
    `rules.approve`."""
    saved = await client.rules.approve_now(
        client.tenant_id,
        Actor.person(client.user_id),
        body.owner,
        body.kind,
        body.scope,
        body.body,
        name=body.name,
        note=body.note,
    )
    return RulesRuleSetModel.of(saved)


@router.post("/rule-sets", **CHANGE)
async def add_rule_set_draft(body: RulesDraftBody, client: Client) -> RulesRuleSetModel:
    """A new draft, the next version of its scope. Nothing uses it until it is approved."""
    made = await client.rules.draft(
        client.tenant_id,
        Actor.person(client.user_id),
        body.owner,
        body.kind,
        body.scope,
        body.body,
        name=body.name,
        effective_from=body.effective_from,
        note=body.note,
    )
    return RulesRuleSetModel.of(made)


@router.get("/rule-sets/{rule_set_id}", **SEE)
async def get_rule_set(rule_set_id: UUID, client: Client) -> RulesRuleSetModel:
    return RulesRuleSetModel.of(await client.rules.existing(client.tenant_id, rule_set_id))


@router.put("/rule-sets/{rule_set_id}", **CHANGE)
async def change_rule_set_draft(
    rule_set_id: UUID, body: RulesChangeBody, client: Client
) -> RulesRuleSetModel:
    """Change a draft. An approved or retired version never changes."""
    changed = await client.rules.change(
        client.tenant_id,
        Actor.person(client.user_id),
        rule_set_id,
        body.body,
        name=body.name,
        effective_from=body.effective_from,
        note=body.note,
    )
    return RulesRuleSetModel.of(changed)


@router.get("/rule-sets/{rule_set_id}/versions", **SEE)
async def list_rule_set_versions(rule_set_id: UUID, client: Client) -> RulesVersionsResponse:
    versions = await client.rules.versions(client.tenant_id, rule_set_id)
    return RulesVersionsResponse(versions=[RulesRuleSetModel.of(v) for v in versions])


@router.get("/rule-sets/{rule_set_id}/history", **SEE)
async def get_rule_set_history(rule_set_id: UUID, client: Client) -> RulesHistoryResponse:
    lines = await client.rules.history(client.tenant_id, rule_set_id)
    return RulesHistoryResponse(lines=[RulesHistoryLineModel.of(line) for line in lines])


@router.post("/rule-sets/{rule_set_id}/approve", **APPROVE)
async def approve_rule_set(
    rule_set_id: UUID, body: RulesApproveBody, client: Client
) -> RulesRuleSetModel:
    """Approve a draft from a day. The approved versions of its scope that apply from that
    day or later are retired. What the version conflicts with is listed and raised for the
    rule approver (wave 3); approval is not refused for it."""
    approved, conflicts = await client.rules.approve_and_check(
        client.tenant_id,
        Actor.person(client.user_id),
        rule_set_id,
        effective_from=body.effective_from,
        note=body.note,
    )
    return RulesApprovedModel(
        **RulesRuleSetModel.of(approved).model_dump(),
        conflicts=[RulesConflictModel.of(c) for c in conflicts],
    )


@router.post("/rule-sets/{rule_set_id}/retire", **APPROVE)
async def retire_rule_set(
    rule_set_id: UUID, body: RulesRetireBody, client: Client
) -> RulesRuleSetModel:
    """Retire a draft or an approved version. It is kept, and never used again."""
    retired = await client.rules.retire(
        client.tenant_id, Actor.person(client.user_id), rule_set_id, reason=body.reason
    )
    return RulesRuleSetModel.of(retired)


@router.post("/rule-sets/{rule_set_id}/restore", **CHANGE)
async def restore_rule_set_version(
    rule_set_id: UUID, body: RulesRestoreBody, client: Client
) -> RulesRuleSetModel:
    """A new draft with the rules of this version (any earlier one), the next version of
    its scope, for the approver. Nothing changes until it is approved."""
    made = await client.rules.restore(
        client.tenant_id, Actor.person(client.user_id), rule_set_id, note=body.note
    )
    return RulesRuleSetModel.of(made)


@router.post("/rule-sets/{rule_set_id}/rollback", **CHANGE)
async def roll_back_rule_set(
    rule_set_id: UUID, body: RulesRestoreBody, client: Client
) -> RulesRuleSetModel:
    """One step back: a draft of the version approved before the one in force, for the
    approver. The version in force keeps applying until then."""
    made = await client.rules.rollback(
        client.tenant_id, Actor.person(client.user_id), rule_set_id, note=body.note
    )
    return RulesRuleSetModel.of(made)


@router.post("/rule-sets/{rule_set_id}/end", **APPROVE)
async def end_rule_set(rule_set_id: UUID, body: RulesEndBody, client: Client) -> RulesRuleSetModel:
    """Set the last day an approved version applies."""
    ended = await client.rules.end(
        client.tenant_id, Actor.person(client.user_id), rule_set_id, body.last_day, note=body.note
    )
    return RulesRuleSetModel.of(ended)


@router.get("/rule-sets/{rule_set_id}/conflicts", **SEE)
async def list_rule_set_conflicts(rule_set_id: UUID, client: Client) -> RulesConflictsResponse:
    """What this version conflicts with among the current versions of its kind. Reads
    only: a draft is checked as if approved today."""
    found = await client.rules.conflicts_for(client.tenant_id, rule_set_id)
    return RulesConflictsResponse(conflicts=[RulesConflictModel.of(c) for c in found])


@router.get("/conflicts", **SEE)
async def list_rule_conflicts(
    client: Client,
    owner: Short,
    kind: Annotated[str, Query(max_length=60)],
    on: date | None = None,
) -> RulesConflictsResponse:
    """Every conflict among one kind's versions in force on a day, each pair once."""
    found = await client.rules.conflicts(client.tenant_id, owner, kind, on)
    return RulesConflictsResponse(conflicts=[RulesConflictModel.of(c) for c in found])
