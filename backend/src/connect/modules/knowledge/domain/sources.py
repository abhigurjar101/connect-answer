"""An organization's own sources (SOPs, spreadsheets, contracts, payer policies it holds) and
the rule proposals made from a policy.

A source names its owner, what it covers (payers, HCPCS codes, jurisdiction, order types,
branches), when it is in effect and its review status. Its file stays in `documents`; the
source points at the document by id. Only an approved source is searched and may be read by
the rule assistant. Changing an approved source makes a new version that is reviewed again.

This is the organization's private knowledge: it lives in its own database and is never
mixed with the shared public library.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.knowledge.domain.policy_rules import (
    PolicyOrigin,
    RegressionRun,
    Requirement,
)
from connect.platform.common.errors import ConflictError, ValidationError

SourceKind = Literal["sop", "spreadsheet", "contract", "payer_policy", "other"]
SOURCE_KINDS: dict[str, str] = {
    "sop": "Standard operating procedure",
    "spreadsheet": "Spreadsheet",
    "contract": "Contract",
    "payer_policy": "Payer policy",
    "other": "Other",
}
ReviewStatus = Literal["draft", "in_review", "approved", "retired"]
REVIEW_LABELS: dict[str, str] = {
    "draft": "Draft",
    "in_review": "In review",
    "approved": "Approved",
    "retired": "Retired",
}
SCOPE_KEYS: tuple[str, ...] = (
    "payers",
    "hcpcs",
    "jurisdictions",
    "order_types",
    "branches",
    "plans",
)
MAX_TITLE = 300
MAX_SOURCE_TEXT = 400_000
MAX_SCOPE_VALUES = 100
MAX_VISIBLE = 50

AccessState = Literal["accessible", "inaccessible"]
ACCESS_LABELS: dict[str, str] = {
    "accessible": "Readable",
    "inaccessible": "Known but not readable",
}


@dataclass(frozen=True, slots=True)
class Governance:
    """What the organization knows about a source besides its text: where the original
    lives, its licence, the shape of its rows, how often it changes, who may see it and
    whether it can be read at all.

    `visible_to` empty: everyone with knowledge access sees it. Otherwise only the people
    and roles named (`user:<id>` or `role:<key>`) and the source's owner do. A source that
    is known but cannot be read (`inaccessible`) stays in the registry as an open
    dependency: it is never searched, approved or read by the rule assistant.
    """

    original_location: str = ""
    licence: str = ""
    dataset_schema: str = ""
    refresh_cadence: str = ""
    visible_to: tuple[str, ...] = ()
    access_state: AccessState = "accessible"
    access_note: str = ""


@dataclass(frozen=True, slots=True)
class Viewer:
    user_id: UUID
    roles: frozenset[str] = frozenset()


def clean_governance(raw: Governance) -> Governance:
    location = raw.original_location.strip()
    if len(location) > 2000:
        raise ValidationError("the original location is too long")
    if raw.access_state not in ACCESS_LABELS:
        raise ValidationError("that is not an access state")
    seen: list[str] = []
    for value in raw.visible_to:
        text = value.strip().lower()
        kind, _, rest = text.partition(":")
        if kind not in ("user", "role") or not rest:
            raise ValidationError("name who may see the source as user:<id> or role:<key>")
        if kind == "user":
            try:
                text = f"user:{UUID(rest)}"
            except ValueError as error:
                raise ValidationError("that is not a person's id") from error
        if text not in seen:
            seen.append(text)
    if len(seen) > MAX_VISIBLE:
        raise ValidationError(f"name at most {MAX_VISIBLE} people or roles")
    return Governance(
        original_location=location,
        licence=" ".join(raw.licence.split())[:500],
        dataset_schema=raw.dataset_schema.strip()[:2000],
        refresh_cadence=" ".join(raw.refresh_cadence.split())[:100],
        visible_to=tuple(seen),
        access_state=raw.access_state,
        access_note=" ".join(raw.access_note.split())[:1000],
    )


def may_see(source: OrgSource, viewer: Viewer | None) -> bool:
    """Whether this person may see the source. `None`: a system reader (search across the
    organization's own approved sources on behalf of no one) sees only unrestricted ones."""
    names = source.governance.visible_to
    if not names:
        return True
    if viewer is None:
        return False
    if source.owner_user_id is not None and source.owner_user_id == viewer.user_id:
        return True
    if f"user:{viewer.user_id}" in names:
        return True
    return any(f"role:{role.lower()}" in names for role in viewer.roles)


@dataclass(frozen=True, slots=True)
class OrgSource:
    id: UUID
    tenant_id: UUID
    title: str
    kind: SourceKind
    review_status: ReviewStatus
    version: int
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID
    owner_user_id: UUID | None = None
    owner_name: str = ""
    scope: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    effective_from: date | None = None
    effective_to: date | None = None
    next_review_on: date | None = None
    document_id: UUID | None = None
    text: str = ""
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    note: str = ""
    governance: Governance = field(default_factory=Governance)

    @property
    def plan(self) -> str:
        plans = self.scope.get("plans", ())
        return plans[0] if len(plans) == 1 else ""

    @property
    def payer(self) -> str:
        payers = self.scope.get("payers", ())
        return payers[0] if len(payers) == 1 else ""

    @property
    def jurisdiction(self) -> str:
        return ", ".join(self.scope.get("jurisdictions", ()))


@dataclass(frozen=True, slots=True)
class SourceDraft:
    title: str
    kind: str
    owner_user_id: UUID | None = None
    owner_name: str = ""
    scope: Mapping[str, Sequence[str]] = field(default_factory=dict[str, Sequence[str]])
    effective_from: date | None = None
    effective_to: date | None = None
    next_review_on: date | None = None
    document_id: UUID | None = None
    text: str = ""
    note: str = ""
    governance: Governance = field(default_factory=Governance)


@dataclass(frozen=True, slots=True)
class HistoryLine:
    id: UUID
    tenant_id: UUID
    source_id: UUID
    at: datetime
    by: UUID
    action: str
    version: int
    note: str = ""


def clean_scope(raw: Mapping[str, Sequence[str]]) -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    for key in SCOPE_KEYS:
        values = raw.get(key) or ()
        if isinstance(values, str):
            values = values.split(",")
        kept: list[str] = []
        for value in values:
            text = " ".join(str(value).split())[:100]
            if key == "hcpcs":
                text = text.upper()
            if key in ("payers", "plans"):
                text = text.lower()
            if text and text not in kept:
                kept.append(text)
        if len(kept) > MAX_SCOPE_VALUES:
            raise ValidationError(f"at most {MAX_SCOPE_VALUES} values for {key}")
        if kept:
            found[key] = tuple(kept)
    return found


def clean_draft(draft: SourceDraft) -> SourceDraft:
    title = " ".join(draft.title.split())[:MAX_TITLE]
    if not title:
        raise ValidationError("give the source a title")
    if draft.kind not in SOURCE_KINDS:
        raise ValidationError("that is not a kind of source")
    if (
        draft.effective_from is not None
        and draft.effective_to is not None
        and draft.effective_to < draft.effective_from
    ):
        raise ValidationError("the source ends before it starts")
    if len(draft.text) > MAX_SOURCE_TEXT:
        raise ValidationError("the source's text is too long; split it into parts")
    return replace(
        draft,
        title=title,
        owner_name=" ".join(draft.owner_name.split())[:200],
        scope=clean_scope(draft.scope),
        text=draft.text.strip(),
        note=" ".join(draft.note.split())[:1000],
        governance=clean_governance(draft.governance),
    )


def changed(source: OrgSource, draft: SourceDraft, *, by: UUID, at: datetime) -> OrgSource:
    """A change. An approved or retired source becomes a new draft version, to be reviewed
    again; a draft or one in review stays as it is."""
    again = source.review_status in ("approved", "retired")
    return replace(
        source,
        title=draft.title,
        kind=draft.kind,  # type: ignore[arg-type]
        owner_user_id=draft.owner_user_id,
        owner_name=draft.owner_name,
        scope=draft.scope,  # type: ignore[arg-type]
        effective_from=draft.effective_from,
        effective_to=draft.effective_to,
        next_review_on=draft.next_review_on,
        document_id=draft.document_id,
        text=draft.text,
        note=draft.note,
        governance=draft.governance,
        updated_at=at,
        updated_by=by,
        review_status="draft" if again else source.review_status,
        version=source.version + 1 if again else source.version,
        reviewed_by=None if again else source.reviewed_by,
        reviewed_at=None if again else source.reviewed_at,
    )


def submit(source: OrgSource, *, by: UUID, at: datetime) -> OrgSource:
    if source.review_status != "draft":
        raise ConflictError("only a draft is sent for review")
    return replace(source, review_status="in_review", updated_at=at, updated_by=by)


def approve(source: OrgSource, *, by: UUID, at: datetime) -> OrgSource:
    if source.review_status != "in_review":
        raise ConflictError("a source is sent for review before it is approved")
    if source.governance.access_state == "inaccessible":
        raise ConflictError(
            "this source is recorded as known but not readable; it cannot be approved until"
            " it can be read"
        )
    if not source.text.strip():
        raise ValidationError("a source is approved with its text: read it from the document first")
    return replace(
        source,
        review_status="approved",
        reviewed_by=by,
        reviewed_at=at,
        updated_at=at,
        updated_by=by,
    )


def send_back(source: OrgSource, *, by: UUID, at: datetime) -> OrgSource:
    if source.review_status != "in_review":
        raise ConflictError("only a source in review is sent back")
    return replace(source, review_status="draft", updated_at=at, updated_by=by)


def retire(source: OrgSource, *, by: UUID, at: datetime) -> OrgSource:
    if source.review_status == "retired":
        raise ConflictError("the source is already retired")
    return replace(source, review_status="retired", updated_at=at, updated_by=by)


def record_access(
    source: OrgSource, state: AccessState, note: str, *, by: UUID, at: datetime
) -> OrgSource:
    """Record whether the source can be read. A source found unreadable keeps its review
    status but is taken out of search (the service removes its passages)."""
    if state not in ACCESS_LABELS:
        raise ValidationError("that is not an access state")
    if state == "inaccessible" and not note.strip():
        raise ValidationError("say why the source cannot be read")
    governance = replace(
        source.governance, access_state=state, access_note=" ".join(note.split())[:1000]
    )
    return replace(source, governance=governance, updated_at=at, updated_by=by)


# ---- rule proposals ---------------------------------------------------------------------

ProposalState = Literal["draft", "tested", "submitted", "discarded"]
PROPOSAL_LABELS: dict[str, str] = {
    "draft": "Draft (not yet tested)",
    "tested": "Tested on the golden cases",
    "submitted": "Sent to rules for approval",
    "discarded": "Discarded",
}


@dataclass(frozen=True, slots=True)
class Proposal:
    id: UUID
    tenant_id: UUID
    origin: PolicyOrigin
    scope: Mapping[str, str]
    requirements: tuple[Requirement, ...]
    state: ProposalState
    reader: str
    """Who read the policy: `model` (the AI model) or `local` (the local reader, no AI)."""
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    dropped: tuple[str, ...] = ()
    """Requirements the reader proposed whose quote is not in the text: left out, listed."""
    regression: RegressionRun | None = None
    rule_set_id: UUID | None = None
    submitted_at: datetime | None = None
    submitted_by: UUID | None = None
    name: str = ""
    note: str = ""


def revise(
    proposal: Proposal,
    requirements: tuple[Requirement, ...],
    scope: Mapping[str, str],
    *,
    at: datetime,
    name: str = "",
) -> Proposal:
    if proposal.state in ("submitted", "discarded"):
        raise ConflictError("a proposal sent to rules or discarded is not changed")
    return replace(
        proposal,
        requirements=requirements,
        scope=dict(scope),
        name=" ".join(name.split())[:200] or proposal.name,
        state="draft",
        regression=None,
        updated_at=at,
    )


def tested(proposal: Proposal, run: RegressionRun) -> Proposal:
    if proposal.state in ("submitted", "discarded"):
        raise ConflictError("a proposal sent to rules or discarded is not run again")
    return replace(proposal, regression=run, state="tested", updated_at=run.ran_at)


def submitted(proposal: Proposal, rule_set_id: UUID, *, by: UUID, at: datetime) -> Proposal:
    if proposal.state != "tested" or proposal.regression is None:
        raise ConflictError("run the golden cases before sending the proposal to rules")
    if not proposal.regression.passed:
        raise ConflictError(
            "every golden case must give the verdict expected before the proposal is sent"
        )
    return replace(
        proposal,
        state="submitted",
        rule_set_id=rule_set_id,
        submitted_at=at,
        submitted_by=by,
        updated_at=at,
    )


def discarded(proposal: Proposal, *, at: datetime) -> Proposal:
    if proposal.state == "submitted":
        raise ConflictError("a proposal sent to rules is decided there")
    return replace(proposal, state="discarded", updated_at=at)
