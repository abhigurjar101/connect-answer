"""The opportunity use cases, comments on an account's tasks, visit check-ins and the map.

Every call goes through an account the person may see (`CrmService.existing_account`), so
team scope (C9) holds here too. An opportunity is approved or rejected only by a person
whose route asked for `crm.opportunities.approve`, never by the person who submitted it.
Every change is a history line. Nothing is sent outside except an account's directory
address to the maps provider, and only when a person asks to place it on the map.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from connect.modules.crm.application.opportunity_ports import (
    Locator,
    OpportunityQuery,
    OpportunityStore,
)
from connect.modules.crm.application.ports import Members
from connect.modules.crm.application.service import CrmService
from connect.modules.crm.domain.accounts import account_status_of
from connect.modules.crm.domain.opportunities import (
    BUSINESS_TYPES,
    LEAD_SOURCES,
    MAX_COMMENT,
    MAX_NAME,
    MAX_TEXT,
    Approval,
    BusinessType,
    CheckIn,
    LeadSource,
    Opportunity,
    OpportunityChange,
    Place,
    Stage,
    TaskComment,
    changed_fields,
    check_coordinates,
    clean_amount,
    clean_list,
    clean_probability,
    clean_stages,
    clean_text,
    default_stages,
    one_of,
    pipeline,
    stage_of,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAP_LIMIT = 500


@dataclass(frozen=True, slots=True)
class OpportunityInput:
    name: str
    stage: str = ""
    owner_user_id: UUID | None = None
    lead_source: str = "other"
    business_type: str = "new"
    probability: int | None = None
    amount: Decimal | str | int = 0
    expected_close: date | None = None
    next_step: str = ""
    competitors: Sequence[str] = ()
    products: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class StageTotal:
    stage: Stage
    count: int
    amount: Decimal
    weighted: Decimal


@dataclass(frozen=True, slots=True)
class MapPoint:
    account_id: UUID
    name: str
    status: str
    owner_user_id: UUID | None
    latitude: float
    longitude: float
    label: str


class CrmOpportunities:
    def __init__(
        self,
        store: OpportunityStore,
        crm: CrmService,
        *,
        members: Members,
        locator: Locator | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._crm = crm
        self._members = members
        self._locator = locator
        self._now = now
        self._new_id = new_id

    # ---- stages -----------------------------------------------------------------------

    async def stages(self, tenant_id: UUID) -> tuple[Stage, ...]:
        return await self._store.stages(tenant_id) or default_stages()

    async def save_stages(self, tenant_id: UUID, stages: Sequence[Stage]) -> tuple[Stage, ...]:
        """A stage that opportunities are at cannot be taken off the list."""
        cleaned = clean_stages(stages)
        keys = {stage.key for stage in cleaned}
        for old in await self.stages(tenant_id):
            if old.key in keys:
                continue
            _, count = await self._store.opportunities(
                tenant_id, OpportunityQuery(stage=old.key, limit=1)
            )
            if count:
                raise ConflictError(f"{count} opportunities are at {old.label}; move them first")
        await self._store.save_stages(tenant_id, cleaned)
        return cleaned

    # ---- opportunities ----------------------------------------------------------------

    async def _owner(self, tenant_id: UUID, user_id: UUID | None) -> UUID | None:
        if user_id is not None and not await self._members.is_member(tenant_id, user_id):
            raise ValidationError("that person is not one of your people")
        return user_id

    async def opportunities(
        self,
        tenant_id: UUID,
        *,
        account_id: UUID | None = None,
        stage: str = "",
        approval: Approval | None = None,
        open_only: bool = False,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Opportunity], int]:
        if account_id is not None:
            await self._crm.existing_account(tenant_id, account_id)
        return await self._store.opportunities(
            tenant_id,
            OpportunityQuery(
                account_id=account_id,
                stage=stage,
                approval=approval,
                open_only=open_only,
                owners=self._crm.scope(),
                q=clean_text(q, 80, "search"),
                limit=max(1, min(limit, 200)),
                offset=max(0, offset),
            ),
        )

    async def opportunity(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity:
        found = await self._store.get(tenant_id, opportunity_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that opportunity is not in your records")
        await self._crm.existing_account(tenant_id, found.account_id)
        return found

    async def _locked(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity:
        found = await self._store.lock(tenant_id, opportunity_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that opportunity is not in your records")
        await self._crm.existing_account(tenant_id, found.account_id)
        return found

    async def _note(
        self,
        opportunity: Opportunity,
        by: UUID | None,
        action: str,
        *,
        fields: tuple[str, ...] = (),
        from_stage: str = "",
        to_stage: str = "",
        reason: str = "",
    ) -> None:
        await self._store.add_change(
            OpportunityChange(
                id=self._new_id(),
                tenant_id=opportunity.tenant_id,
                opportunity_id=opportunity.id,
                at=self._now(),
                by=by,
                action=action,
                fields=fields,
                from_stage=from_stage,
                to_stage=to_stage,
                reason=reason,
            )
        )

    def _fields(self, base: Opportunity, form: OpportunityInput) -> Opportunity:
        lead: LeadSource = one_of(form.lead_source, LEAD_SOURCES, "where the lead came from")
        business: BusinessType = one_of(form.business_type, BUSINESS_TYPES, "the kind of business")
        return replace(
            base,
            name=clean_text(form.name, MAX_NAME, "opportunity's name", required=True),
            lead_source=lead,
            business_type=business,
            probability=clean_probability(
                base.probability if form.probability is None else form.probability
            ),
            amount=clean_amount(form.amount),
            expected_close=form.expected_close,
            next_step=clean_text(form.next_step, MAX_TEXT, "next step"),
            competitors=clean_list(form.competitors, "competitor"),
            products=clean_list(form.products, "product"),
        )

    async def add(
        self, tenant_id: UUID, by: UUID, account_id: UUID, form: OpportunityInput
    ) -> Opportunity:
        account = await self._crm.existing_account(tenant_id, account_id)
        stages = await self.stages(tenant_id)
        stage = stage_of(stages, form.stage) if form.stage else stages[0]
        if stage.outcome != "open":
            raise ValidationError("a new opportunity starts at an open stage")
        now = self._now()
        owner = await self._owner(tenant_id, form.owner_user_id or account.owner_user_id or by)
        opportunity = self._fields(
            Opportunity(
                id=self._new_id(),
                tenant_id=tenant_id,
                account_id=account.id,
                name="",
                stage=stage.key,
                created_at=now,
                updated_at=now,
                owner_user_id=owner,
                probability=stage.probability,
                created_by=by,
            ),
            form,
        )
        await self._store.add(opportunity)
        await self._note(opportunity, by, "added", to_stage=stage.key)
        return opportunity

    async def change(
        self, tenant_id: UUID, by: UUID, opportunity_id: UUID, form: OpportunityInput
    ) -> Opportunity:
        """Change the details. The stage moves only through `move`; an approved
        opportunity's amount and products go back for approval when they change."""
        current = await self._locked(tenant_id, opportunity_id)
        if current.closed_at is not None:
            raise ConflictError("the opportunity is closed; open it again first")
        changed = self._fields(current, form)
        changed = replace(
            changed,
            owner_user_id=await self._owner(tenant_id, form.owner_user_id)
            if form.owner_user_id is not None
            else current.owner_user_id,
        )
        fields = changed_fields(current, changed)
        if not fields:
            return current
        if current.approval in ("approved", "pending") and {"amount", "products"} & set(fields):
            changed = replace(changed, approval="none", decided_by=None, decided_at=None)
        changed = replace(changed, updated_at=self._now())
        await self._store.save(changed)
        await self._note(changed, by, "changed", fields=fields)
        return changed

    async def move(
        self, tenant_id: UUID, by: UUID, opportunity_id: UUID, to: str, reason: str = ""
    ) -> Opportunity:
        """Move to another stage. Won needs approval when the organization asks for it
        (the opportunity was submitted and approved); lost needs a reason; a closed one
        opens again only with a reason."""
        current = await self._locked(tenant_id, opportunity_id)
        stages = await self.stages(tenant_id)
        target = stage_of(stages, to)
        if target.key == current.stage:
            return current
        why = clean_text(reason, MAX_TEXT, "reason")
        if target.outcome == "lost" and not why:
            raise ValidationError("say why it was lost")
        if current.closed_at is not None and not why:
            raise ValidationError("say why it opens again")
        if target.outcome == "won" and current.approval == "pending":
            raise ConflictError("it waits for approval; it is won once it is approved")
        if target.outcome == "won" and current.approval == "rejected":
            raise ConflictError("it was rejected; change it and submit it again first")
        now = self._now()
        moved = replace(
            current,
            stage=target.key,
            probability=target.probability,
            updated_at=now,
            closed_at=now if target.outcome != "open" else None,
        )
        await self._store.save(moved)
        reopened = current.closed_at is not None and target.outcome == "open"
        await self._note(
            moved,
            by,
            "reopened" if reopened else "moved",
            from_stage=current.stage,
            to_stage=target.key,
            reason=why,
        )
        return moved

    async def submit(self, tenant_id: UUID, by: UUID, opportunity_id: UUID) -> Opportunity:
        """Ask for approval (of the amount, products and terms)."""
        current = await self._locked(tenant_id, opportunity_id)
        if current.closed_at is not None:
            raise ConflictError("the opportunity is closed")
        if current.approval == "pending":
            raise ConflictError("it already waits for approval")
        if current.approval == "approved":
            raise ConflictError("it is already approved")
        now = self._now()
        submitted = replace(
            current,
            approval="pending",
            submitted_by=by,
            submitted_at=now,
            decided_by=None,
            decided_at=None,
            decision_reason="",
            updated_at=now,
        )
        await self._store.save(submitted)
        await self._note(submitted, by, "submitted")
        return submitted

    async def decide(
        self, tenant_id: UUID, by: UUID, opportunity_id: UUID, *, approve: bool, reason: str = ""
    ) -> Opportunity:
        """A person with the approve permission approves or rejects (the route checks the
        permission). Never the person who submitted it; a rejection needs a reason."""
        current = await self._locked(tenant_id, opportunity_id)
        if current.approval != "pending":
            raise ConflictError("it does not wait for approval")
        if current.submitted_by == by:
            raise PermissionDeniedError("someone else approves what you submitted")
        why = clean_text(reason, MAX_TEXT, "reason")
        if not approve and not why:
            raise ValidationError("say why it is rejected")
        now = self._now()
        decided = replace(
            current,
            approval="approved" if approve else "rejected",
            decided_by=by,
            decided_at=now,
            decision_reason=why,
            updated_at=now,
        )
        await self._store.save(decided)
        await self._note(decided, by, "approved" if approve else "rejected", reason=why)
        return decided

    async def history(self, tenant_id: UUID, opportunity_id: UUID) -> list[OpportunityChange]:
        await self.opportunity(tenant_id, opportunity_id)
        return await self._store.changes(tenant_id, opportunity_id)

    async def pipeline(self, tenant_id: UUID) -> list[StageTotal]:
        """Per stage, the open and closed opportunities the person may see."""
        stages = await self.stages(tenant_id)
        found: list[Opportunity] = []
        offset = 0
        while True:
            page, total = await self._store.opportunities(
                tenant_id, OpportunityQuery(owners=self._crm.scope(), limit=500, offset=offset)
            )
            found.extend(page)
            offset += len(page)
            if not page or offset >= total or offset >= 5000:
                break
        totals = pipeline(found, stages)
        return [
            StageTotal(stage, *totals.get(stage.key, (0, Decimal(0), Decimal(0))))
            for stage in stages
        ]

    # ---- task comments ----------------------------------------------------------------

    async def _task(self, tenant_id: UUID, by: UUID, account_id: UUID, task_id: UUID) -> None:
        tasks = await self._crm.tasks(tenant_id, by, account_id)
        if all(task.id != task_id for task in tasks):
            raise NotFoundError("that task is not on this account")

    async def comment(
        self, tenant_id: UUID, by: UUID, account_id: UUID, task_id: UUID, text: str
    ) -> TaskComment:
        await self._task(tenant_id, by, account_id, task_id)
        body = str(text or "").strip()
        if not body:
            raise ValidationError("write the comment")
        if len(body) > MAX_COMMENT:
            raise ValidationError(f"a comment is at most {MAX_COMMENT} characters")
        comment = TaskComment(
            id=self._new_id(),
            tenant_id=tenant_id,
            task_id=task_id,
            account_id=account_id,
            text=body,
            by=by,
            at=self._now(),
        )
        await self._store.add_comment(comment)
        return comment

    async def comments(
        self, tenant_id: UUID, by: UUID, account_id: UUID, task_id: UUID
    ) -> list[TaskComment]:
        await self._task(tenant_id, by, account_id, task_id)
        return await self._store.comments(tenant_id, task_id)

    # ---- visit check-in ---------------------------------------------------------------

    async def check_in(
        self,
        tenant_id: UUID,
        by: UUID,
        plan_id: UUID,
        stop_id: UUID,
        *,
        latitude: float,
        longitude: float,
        accuracy_m: int,
    ) -> CheckIn:
        """Where the rep was, sent by their browser after they pressed Check in."""
        plan, stops = await self._crm.plan(tenant_id, plan_id)
        if all(stop.id != stop_id for stop in stops):
            raise NotFoundError("that stop is not on this plan")
        if plan.status != "planned":
            raise ConflictError("the visit plan is no longer planned")
        check_coordinates(latitude, longitude)
        found = CheckIn(
            id=self._new_id(),
            tenant_id=tenant_id,
            plan_id=plan_id,
            stop_id=stop_id,
            latitude=round(latitude, 6),
            longitude=round(longitude, 6),
            accuracy_m=max(0, min(int(accuracy_m), 100000)),
            at=self._now(),
            by=by,
        )
        await self._store.add_check_in(found)
        return found

    async def check_ins(self, tenant_id: UUID, plan_id: UUID) -> list[CheckIn]:
        await self._crm.plan(tenant_id, plan_id)
        return await self._store.check_ins(tenant_id, plan_id)

    # ---- map --------------------------------------------------------------------------

    async def locate(self, tenant_id: UUID, account_id: UUID) -> Place:
        """Place the account on the map from its directory record's address."""
        account = await self._crm.existing_account(tenant_id, account_id)
        if self._locator is None:
            raise ServiceUnavailableError("the maps provider is not set up here")
        found = await self._locator.locate(tenant_id, account.directory_kind, account.directory_id)
        if found is None:
            raise ValidationError("the directory record has no address the map can find")
        latitude, longitude, label = found
        check_coordinates(latitude, longitude)
        place = Place(
            tenant_id=tenant_id,
            account_id=account_id,
            latitude=latitude,
            longitude=longitude,
            label=label[:200],
            at=self._now(),
        )
        await self._store.save_place(place)
        return place

    async def map(self, tenant_id: UUID, *, status: str = "") -> tuple[list[MapPoint], int]:
        """The accounts the person may see that have a map position, and how many have
        none yet."""
        views, _ = await self._crm.accounts(
            tenant_id,
            statuses=(account_status_of(status),) if status else (),
            limit=MAP_LIMIT,
        )
        places = {
            place.account_id: place
            for place in await self._store.places(tenant_id, [v.account.id for v in views])
        }
        points = [
            MapPoint(
                account_id=view.account.id,
                name=view.name,
                status=view.account.status,
                owner_user_id=view.account.owner_user_id,
                latitude=place.latitude,
                longitude=place.longitude,
                label=place.label,
            )
            for view in views
            if (place := places.get(view.account.id)) is not None
        ]
        return points, len(views) - len(points)
