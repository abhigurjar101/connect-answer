"""The AI usage meter over HTTP.

Staff (`/admin/ai-usage`): every organization's month, one organization's month in detail,
the model prices (`ai_usage.read`), adding a price and setting an organization's limit
(`ai_usage.manage`, written to the staff audit log with a reason).

An organization (`/tenants/{tenant_id}/ai-usage`): its own month (`ai_usage.see`) and its
limit (`ai_usage.limit.change`, written to the organization's audit log). Amounts are US
dollars as decimal strings. No prompt or answer is ever returned: the meter has none.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.ai.metering.application import UsageDesk
from connect.ai.metering.domain import (
    AT_LIMIT_LABELS,
    EMPLOYEE_LABELS,
    FEATURE_LABELS,
    NEAR_SHARE,
    MonthReport,
    Price,
    month_of,
)
from connect.ai.metering.infrastructure import SqlUsageStore
from connect.platform.audit import AuditRecord
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import AI_USAGE_LIMIT_CHANGE, AI_USAGE_SEE, Level
from connect.platform.security.policies import require_tenant_access
from connect.platform.staff_ops import StaffOps, get_staff_ops

staff_router = APIRouter(prefix="/admin/ai-usage", tags=["ai-usage"])
router = APIRouter(prefix="/tenants/{tenant_id}/ai-usage", tags=["ai-usage"])

Staff = Annotated[StaffOps, Depends(get_staff_ops)]
Month = Annotated[str, Query(pattern=r"^(\d{4}-\d{2})?$")]


class UsageLineModel(BaseModel):
    employee: str
    employee_label: str
    feature: str
    feature_label: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    cost: Decimal
    unpriced_calls: int
    """Calls whose model has no price for their day: counted, never shown as free."""
    starter_priced: bool
    """Some calls were priced with a starter value staff have not replaced."""
    unmeasured_calls: int
    """Calls the vendor gave no token count for."""


class LimitModel(BaseModel):
    monthly_limit: Decimal | None
    at_limit: str
    at_limit_label: str
    changed_at: datetime | None
    changed_by: str


class MonthReportModel(BaseModel):
    tenant_id: UUID | None
    """None: the public website's concierge, which belongs to no organization."""
    month: str
    cost: Decimal
    calls: int
    unpriced_calls: int
    limit: LimitModel | None
    state: str
    """no_limit, under, near (80% or more) or reached."""
    used_percent: int | None
    warn_at_percent: int
    lines: list[UsageLineModel]

    @classmethod
    def of(cls, report: MonthReport) -> MonthReportModel:
        limit = report.limit
        share = report.share
        return cls(
            tenant_id=report.tenant_id,
            month=report.month.strftime("%Y-%m"),
            cost=report.cost.quantize(Decimal("0.0001")),
            calls=report.calls,
            unpriced_calls=report.unpriced_calls,
            limit=None
            if limit is None
            else LimitModel(
                monthly_limit=limit.monthly_limit,
                at_limit=limit.at_limit,
                at_limit_label=AT_LIMIT_LABELS[limit.at_limit],
                changed_at=limit.changed_at,
                changed_by=limit.changed_by,
            ),
            state=report.state,
            used_percent=None if share is None else int(share * 100),
            warn_at_percent=int(NEAR_SHARE * 100),
            lines=[
                UsageLineModel(
                    employee=line.employee,
                    employee_label=EMPLOYEE_LABELS.get(line.employee, line.employee),
                    feature=line.feature,
                    feature_label=FEATURE_LABELS.get(line.feature, line.feature),
                    provider=line.provider,
                    model=line.model,
                    calls=line.calls,
                    input_tokens=line.input_tokens,
                    cached_tokens=line.cached_tokens,
                    output_tokens=line.output_tokens,
                    cost=line.cost.quantize(Decimal("0.0001")),
                    unpriced_calls=line.unpriced_calls,
                    starter_priced=line.starter_priced,
                    unmeasured_calls=line.unmeasured,
                )
                for line in report.lines
            ],
        )


class MonthReportsResponse(BaseModel):
    month: str
    reports: list[MonthReportModel]
    """Largest cost first. Lines are left out here; ask for one organization's month."""


class PriceModel(BaseModel):
    id: UUID
    provider: str
    model: str
    effective_from: date
    input_per_million: Decimal
    cached_input_per_million: Decimal
    output_per_million: Decimal
    currency: str
    starter: bool
    note: str
    created_at: datetime | None
    created_by: str

    @classmethod
    def of(cls, price: Price) -> PriceModel:
        return cls(
            id=price.id,
            provider=price.provider,
            model=price.model,
            effective_from=price.effective_from,
            input_per_million=price.input_per_million,
            cached_input_per_million=price.cached_input_per_million,
            output_per_million=price.output_per_million,
            currency=price.currency,
            starter=price.starter,
            note=price.note,
            created_at=price.created_at,
            created_by=price.created_by,
        )


class PricesResponse(BaseModel):
    prices: list[PriceModel]


class PriceBody(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)
    effective_from: date
    input_per_million: Decimal = Field(ge=0, max_digits=14, decimal_places=6)
    cached_input_per_million: Decimal = Field(ge=0, max_digits=14, decimal_places=6)
    output_per_million: Decimal = Field(ge=0, max_digits=14, decimal_places=6)
    note: str = Field(default="", max_length=500)


class LimitBody(BaseModel):
    monthly_limit: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    """None: no limit."""
    at_limit: str = "warn"
    """warn (the default) or pause_new_work."""


class StaffLimitBody(LimitBody):
    reason: str = Field(min_length=3, max_length=500)


# ---- staff ------------------------------------------------------------------------------


@staff_router.get("")
async def ai_usage_by_organization(staff: Staff, month: Month = "") -> MonthReportsResponse:
    staff.require("ai_usage.read")
    desk = UsageDesk(SqlUsageStore(staff.platform))
    chosen = month_of(month, desk.today())
    found = await desk.reports(chosen)
    return MonthReportsResponse(
        month=chosen.strftime("%Y-%m"),
        reports=[MonthReportModel.of(item).model_copy(update={"lines": []}) for item in found],
    )


@staff_router.get("/organizations/{tenant_id}")
async def ai_usage_of_organization(
    tenant_id: UUID, staff: Staff, month: Month = ""
) -> MonthReportModel:
    staff.require("ai_usage.read")
    desk = UsageDesk(SqlUsageStore(staff.platform))
    return MonthReportModel.of(await desk.report(tenant_id, month_of(month, desk.today())))


@staff_router.put("/organizations/{tenant_id}/limit")
async def set_ai_limit_for_organization(
    tenant_id: UUID, body: StaffLimitBody, staff: Staff
) -> MonthReportModel:
    staff.require("ai_usage.manage")
    desk = UsageDesk(SqlUsageStore(staff.platform))
    limit = await desk.set_limit(
        tenant_id, monthly_limit=body.monthly_limit, at_limit=body.at_limit, by=staff.email
    )
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action="ai_usage.limit_set",
        tenant_id=tenant_id,
        subject=f"{limit.monthly_limit or 'no limit'} / {limit.at_limit}",
        reason=" ".join(body.reason.split()),
        now=utcnow(),
    )
    return MonthReportModel.of(await desk.report(tenant_id, desk.today().replace(day=1)))


@staff_router.get("/prices")
async def ai_model_prices(staff: Staff) -> PricesResponse:
    staff.require("ai_usage.read")
    return PricesResponse(
        prices=[PriceModel.of(p) for p in await UsageDesk(SqlUsageStore(staff.platform)).prices()]
    )


@staff_router.post("/prices")
async def add_ai_model_price(body: PriceBody, staff: Staff) -> PriceModel:
    """A new price from a day on; older prices stay as they were (409 when that model
    already has a price from that day)."""
    staff.require("ai_usage.manage")
    price = await UsageDesk(SqlUsageStore(staff.platform)).add_price(
        provider=body.provider,
        model=body.model,
        effective_from=body.effective_from,
        input_per_million=body.input_per_million,
        cached_input_per_million=body.cached_input_per_million,
        output_per_million=body.output_per_million,
        note=body.note,
        by=staff.email,
    )
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action="ai_usage.price_added",
        tenant_id=None,
        subject=f"{price.provider} {price.model} from {price.effective_from.isoformat()}",
        reason=price.note,
        now=utcnow(),
    )
    return PriceModel.of(price)


# ---- the organization ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrganizationUsage:
    tenant_id: UUID
    user_id: UUID
    desk: UsageDesk
    settings: Settings


async def get_organization_usage(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[OrganizationUsage]:
    require_tenant_access(principal, tenant_id)
    session = get_databases(settings).platform()
    try:
        yield OrganizationUsage(
            tenant_id=tenant_id,
            user_id=principal.user_id,
            desk=UsageDesk(SqlUsageStore(session)),
            settings=settings,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


Organization = Annotated[OrganizationUsage, Depends(get_organization_usage)]


@router.get("", **needs(AI_USAGE_SEE, Level.READ))
async def organization_ai_usage(client: Organization, month: Month = "") -> MonthReportModel:
    return MonthReportModel.of(
        await client.desk.report(client.tenant_id, month_of(month, client.desk.today()))
    )


@router.put("/limit", **needs(AI_USAGE_LIMIT_CHANGE, Level.WRITE))
async def set_organization_ai_limit(body: LimitBody, client: Organization) -> MonthReportModel:
    """Set or clear the monthly limit and choose what happens when it is reached."""
    limit = await client.desk.set_limit(
        client.tenant_id,
        monthly_limit=body.monthly_limit,
        at_limit=body.at_limit,
        by=str(client.user_id),
    )
    async with get_databases(client.settings).tenant(client.tenant_id) as session:
        await SqlAuditLog(session).record(
            AuditRecord(
                actor_kind="user",
                actor_id=client.user_id,
                action="ai_usage.limit_set",
                target_type="ai_usage_limit",
                target_id=str(client.tenant_id),
                detail={
                    "monthly_limit": str(limit.monthly_limit) if limit.monthly_limit else None,
                    "at_limit": limit.at_limit,
                },
            )
        )
        await session.commit()
    return MonthReportModel.of(
        await client.desk.report(client.tenant_id, client.desk.today().replace(day=1))
    )
