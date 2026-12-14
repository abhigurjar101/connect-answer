"""Reporting, and the report definitions of each module.

`reporting` imports no other module and reads no other module's tables. Each report here
is its owner module's: the owner's permission, its typed parameters and columns, and a
query function that calls the owner's own read-only queries (`infrastructure/reports.py`
in orders, workqueue, scheduling, inventory, billing, resupply and compliance) or its
service (crm's referral counts, payables' aging). The names a person sees are looked up
from the module that keeps them: payers from `coverage`, a patient from `contacts`
(only with the permission to see a patient's medical part). No other module imports
reporting.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.contacts.wiring import contact_service
from connect.composition.crm.wiring import crm_service
from connect.composition.payables.wiring import payables_service
from connect.integrations.bi.powerbi import FakeBiReports, PowerBiReports
from connect.integrations.ports import BiReports
from connect.modules.billing.infrastructure.models import ClaimRow
from connect.modules.billing.infrastructure.reports import SqlBillingReports
from connect.modules.compliance.infrastructure.reports import SqlComplianceReports
from connect.modules.contacts.infrastructure.record_repository import SqlRecordStore
from connect.modules.coverage.infrastructure.models import CoveragePayerRow
from connect.modules.inventory.infrastructure.reports import SqlInventoryReports
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.orders.infrastructure.reports import SqlOrderReports
from connect.modules.reporting.api.dependencies import ReportingRuntime
from connect.modules.reporting.application.rollup import BranchRollup
from connect.modules.reporting.application.service import ReportingService
from connect.modules.reporting.application.trends import ReportingTrends
from connect.modules.reporting.domain.reports import (
    Column,
    Counter,
    Param,
    Params,
    ReportDefinition,
    Row,
)
from connect.modules.reporting.domain.rollup import (
    BRANCH_COLUMNS,
    GROUP_BY,
    TREE_DAY,
    BranchNode,
)
from connect.modules.reporting.infrastructure.repository import SqlReportingStore
from connect.modules.reporting.infrastructure.trends import SqlTrendStore
from connect.modules.resupply.infrastructure.reports import SqlResupplyReports
from connect.modules.scheduling.infrastructure.reports import SqlSchedulingReports
from connect.modules.tenants.domain.branch_tree import parents_on
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.infrastructure.reports import SqlWorkReports
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    BILLING_SEE,
    COMPLIANCE_SEE,
    CONTACTS_PATIENT_PROFILE_SEE,
    CRM_SEE,
    INVENTORY_SEE,
    ORDERS_SEE,
    PAYABLES_SEE,
    RESUPPLY_SEE,
    SCHEDULING_SEE,
    WORKQUEUE_SEE,
)

MAX_PAGE = 200


def _date(params: Params, name: str) -> date | None:
    value = params.get(name)
    return value if isinstance(value, date) else None


def _today(params: Params) -> date:
    return _date(params, "as_of") or utcnow().date()


def _required(params: Params, name: str) -> date:
    value = _date(params, name)
    if value is None:
        raise ValueError(f"{name} is required by the report's definition")
    return value


AS_OF = Param("as_of", "As of", "date")
CREATED_FROM = Param("created_from", "Made from", "date")
CREATED_TO = Param("created_to", "Made to", "date")
START = Param("start", "From", "date", required=True)
END = Param("end", "To", "date", required=True)
STATUS = Column("status", "Status", "text")
AGE = Column("age", "Age", "text")


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


class TenantBranchTree:
    """Reporting's `BranchTree`: the branches and their parents on a day, from `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def nodes(self, tenant_id: UUID, on: date) -> list[BranchNode]:
        parents = parents_on(await self._branches.links(tenant_id), on)
        return [
            BranchNode(branch.id, branch.name, parents.get(branch.id))
            for branch in await self._branches.list(tenant_id)
        ]


class ContactsBranchAccess:
    """Reporting's `BranchAccess`: the branches a person sees, as the organization set
    them for contact searches (`contacts`). No branches set: not limited."""

    def __init__(self, session: AsyncSession) -> None:
        self._records = SqlRecordStore(session)

    async def allowed(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID] | None:
        found = await self._records.branch_access(tenant_id, user_id)
        return found or None


class HostCatalog:
    """Every module's reports, bound to one tenant session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._rollup = BranchRollup(TenantBranchTree(session), ContactsBranchAccess(session))

    async def _orders_by_branch(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        """Orders by their branch, for the branch roll-up (orders' own table, read-only)."""
        where: list[Any] = [OrderRow.tenant_id == tenant_id]
        start, end = _date(params, "created_from"), _date(params, "created_to")
        if start is not None:
            where.append(OrderRow.created_at >= _start(start))
        if end is not None:
            where.append(OrderRow.created_at < _start(end + timedelta(days=1)))
        rows = await self._session.execute(
            select(OrderRow.branch_id, func.count()).where(*where).group_by(OrderRow.branch_id)
        )
        return [{"branch_id": branch, "orders": int(count)} for branch, count in rows]

    async def _claims_by_branch(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        """Claims by their billing branch, for the branch roll-up (billing's own table)."""
        where: list[Any] = [ClaimRow.tenant_id == tenant_id]
        start, end = _date(params, "created_from"), _date(params, "created_to")
        if start is not None:
            where.append(ClaimRow.created_at >= _start(start))
        if end is not None:
            where.append(ClaimRow.created_at < _start(end + timedelta(days=1)))
        rows = await self._session.execute(
            select(ClaimRow.billing_branch_id, func.count(), func.sum(ClaimRow.total_cents))
            .where(*where)
            .group_by(ClaimRow.billing_branch_id)
        )
        return [
            {"branch_id": branch, "claims": int(count), "billed": int(total or 0)}
            for branch, count, total in rows
        ]

    async def _payer_names(self, tenant_id: UUID, ids: Sequence[str]) -> dict[str, str]:
        wanted = sorted({i for i in ids if i})
        if not wanted:
            return {}
        rows = await self._session.execute(
            select(CoveragePayerRow.payer_id, CoveragePayerRow.name).where(
                CoveragePayerRow.tenant_id == tenant_id, CoveragePayerRow.payer_id.in_(wanted)
            )
        )
        return dict(rows)

    # ---- the query functions ----------------------------------------------------------

    async def _orders(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlOrderReports(self._session).by_status_and_age(
            tenant_id,
            utcnow().date(),
            _date(params, "created_from"),
            _date(params, "created_to"),
        )

    async def _work(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        module = params.get("module")
        return await SqlWorkReports(self._session).open_items(
            tenant_id, utcnow().date(), module if isinstance(module, str) else None
        )

    async def _appointments(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlSchedulingReports(self._session).by_day_and_status(
            tenant_id, _required(params, "start"), _required(params, "end")
        )

    async def _stock(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlInventoryReports(self._session).stock_on_hand(
            tenant_id, low_only=params.get("low_only") == "yes"
        )

    async def _claims(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlBillingReports(self._session).claims_by_status_and_age(
            tenant_id, utcnow().date(), _date(params, "created_from"), _date(params, "created_to")
        )

    async def _by_payer(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        rows = await SqlBillingReports(self._session).receivables(
            tenant_id, _today(params), "insurance"
        )
        names = await self._payer_names(tenant_id, [str(r["payer"]) for r in rows])
        return [
            {
                "payer": names.get(str(r["payer"]), "") or (str(r["payer"]) or "No payer"),
                "payer_id": str(r["payer"]),
                "age": r["age"],
                "balance": r["balance"],
            }
            for r in rows
        ]

    async def _by_patient(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        rows = await SqlBillingReports(self._session).receivables(
            tenant_id, _today(params), "patient"
        )
        contacts = contact_service(self._session)
        names: dict[UUID, str] = {}
        for contact_id in {r["contact_id"] for r in rows}:
            if isinstance(contact_id, UUID):
                person = await contacts.get(tenant_id, contact_id)
                names[contact_id] = (
                    " ".join(f"{person.first_name} {person.last_name}".split()) if person else ""
                )
        return [
            {
                "patient": names.get(r["contact_id"], ""),
                "contact_id": r["contact_id"],
                "age": r["age"],
                "balance": r["balance"],
            }
            for r in rows
        ]

    async def _payments(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlBillingReports(self._session).payments_by_day(
            tenant_id, _required(params, "start"), _required(params, "end")
        )

    async def _denials(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlBillingReports(self._session).denials_by_reason(
            tenant_id, _required(params, "start"), _required(params, "end")
        )

    async def _cycles(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlResupplyReports(self._session).cycles_by_status(
            tenant_id, _date(params, "due_from"), _date(params, "due_to")
        )

    async def _devices(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        return await SqlComplianceReports(self._session).devices_by_status(
            tenant_id, _date(params, "setup_from"), _date(params, "setup_to")
        )

    async def _referrals(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        crm = crm_service(self._session)
        start, end = _required(params, "start"), _required(params, "end")
        found: list[Row] = []
        offset = 0
        while True:
            page, total = await crm.ranked(
                tenant_id, start=start, end=end, limit=MAX_PAGE, offset=offset
            )
            found.extend(
                {
                    "account": r.view.name,
                    "kind": r.view.account.directory_kind,
                    "status": r.view.account.status,
                    "territory": r.view.account.territory,
                    "tier": r.view.account.tier,
                    "referrals": r.referrals,
                }
                for r in page
            )
            offset += MAX_PAGE
            if offset >= total or not page:
                return found

    async def _payables_aging(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        payables = payables_service(self._session)
        found: list[Row] = []
        offset = 0
        while True:
            page, total = await payables.aging(
                tenant_id, as_of=_today(params), limit=MAX_PAGE, offset=offset
            )
            for row in page:
                values: dict[str, Any] = {"vendor": row.vendor.name}
                values.update(row.buckets)
                values["total"] = row.total
                values["unapplied_credits"] = row.unapplied_credits
                found.append(values)
            offset += MAX_PAGE
            if offset >= total or not page:
                return found

    # ---- the definitions --------------------------------------------------------------

    def reports(self) -> Sequence[ReportDefinition]:
        return (
            ReportDefinition(
                id="orders.by_status_age",
                title="Orders by status and age",
                owner="orders",
                permission=ORDERS_SEE,
                run=self._orders,
                params=(CREATED_FROM, CREATED_TO),
                columns=(STATUS, AGE, Column("orders", "Orders", "integer")),
                description="How many orders are in each status, by days since made.",
                counter=Counter("status", "orders"),
                date_span=("created_from", "created_to"),
            ),
            ReportDefinition(
                id="workqueue.open_items",
                title="Open Needs you items by kind and age",
                owner="workqueue",
                permission=WORKQUEUE_SEE,
                run=self._work,
                params=(Param("module", "Raised by", "text"),),
                columns=(
                    Column("module", "Raised by", "text"),
                    Column("kind", "Kind", "text"),
                    AGE,
                    Column("items", "Items", "integer"),
                ),
                counter=Counter("kind", "items"),
            ),
            ReportDefinition(
                id="scheduling.appointments_by_day",
                title="Appointments by day and status",
                owner="scheduling",
                permission=SCHEDULING_SEE,
                run=self._appointments,
                params=(START, END),
                columns=(
                    Column("day", "Day", "date"),
                    STATUS,
                    Column("appointments", "Appointments", "integer"),
                ),
                counter=Counter("status", "appointments"),
                date_span=("start", "end"),
            ),
            ReportDefinition(
                id="inventory.stock",
                title="Stock on hand and low stock",
                owner="inventory",
                permission=INVENTORY_SEE,
                run=self._stock,
                params=(Param("low_only", "Low stock only", "choice", choices=("yes", "no")),),
                columns=(
                    Column("code", "Item", "text"),
                    Column("name", "Name", "text"),
                    Column("on_hand", "On hand", "integer"),
                    Column("allocated", "Held for orders", "integer"),
                    Column("available", "Available", "integer"),
                    Column("reorder_point", "Reorder point", "integer"),
                    Column("low", "Low", "text"),
                ),
            ),
            ReportDefinition(
                id="billing.claims_by_status_age",
                title="Claims by status and age",
                owner="billing",
                permission=BILLING_SEE,
                run=self._claims,
                params=(CREATED_FROM, CREATED_TO),
                columns=(
                    STATUS,
                    AGE,
                    Column("claims", "Claims", "integer"),
                    Column("billed", "Billed", "money"),
                ),
                counter=Counter("status", "claims"),
                date_span=("created_from", "created_to"),
            ),
            ReportDefinition(
                id="billing.receivables_by_payer",
                title="Receivables aging by payer",
                owner="billing",
                permission=BILLING_SEE,
                run=self._by_payer,
                params=(AS_OF,),
                columns=(
                    Column("payer", "Payer", "text"),
                    Column("payer_id", "Payer id", "text"),
                    Column("age", "Days from service", "text"),
                    Column("balance", "Balance", "money"),
                ),
                counter=Counter("age", "balance"),
            ),
            ReportDefinition(
                id="billing.receivables_by_patient",
                title="Receivables aging by patient",
                owner="billing",
                permission=BILLING_SEE,
                run=self._by_patient,
                params=(AS_OF,),
                columns=(
                    Column("patient", "Patient", "text", permission=CONTACTS_PATIENT_PROFILE_SEE),
                    Column(
                        "contact_id", "Patient id", "uuid", permission=CONTACTS_PATIENT_PROFILE_SEE
                    ),
                    Column("age", "Days from service", "text"),
                    Column("balance", "Balance", "money"),
                ),
                description="Who a patient is shows only with the permission to see a"
                " patient's medical part.",
                counter=Counter("age", "balance"),
            ),
            ReportDefinition(
                id="billing.payments_by_day",
                title="Payments received by day",
                owner="billing",
                permission=BILLING_SEE,
                run=self._payments,
                params=(START, END),
                columns=(
                    Column("day", "Day", "date"),
                    Column("source", "From", "text"),
                    Column("payments", "Payments", "integer"),
                    Column("amount", "Amount", "money"),
                ),
                counter=Counter("source", "amount"),
                date_span=("start", "end"),
            ),
            ReportDefinition(
                id="billing.denials_by_reason",
                title="Denials by reason",
                owner="billing",
                permission=BILLING_SEE,
                run=self._denials,
                params=(START, END),
                columns=(
                    Column("group", "Group", "text"),
                    Column("reason", "Reason", "text"),
                    Column("lines", "Lines", "integer"),
                    Column("billed", "Billed", "money"),
                ),
                counter=Counter("reason", "lines"),
                date_span=("start", "end"),
            ),
            ReportDefinition(
                id="resupply.cycles_by_status",
                title="Resupply cycles by status",
                owner="resupply",
                permission=RESUPPLY_SEE,
                run=self._cycles,
                params=(Param("due_from", "Due from", "date"), Param("due_to", "Due to", "date")),
                columns=(
                    Column("program", "Program", "text"),
                    STATUS,
                    Column("cycles", "Cycles", "integer"),
                ),
                counter=Counter("status", "cycles"),
                date_span=("due_from", "due_to"),
            ),
            ReportDefinition(
                id="compliance.devices_by_status",
                title="Monitored devices by status",
                owner="compliance",
                permission=COMPLIANCE_SEE,
                run=self._devices,
                params=(
                    Param("setup_from", "Set up from", "date"),
                    Param("setup_to", "Set up to", "date"),
                ),
                columns=(
                    Column("item_code", "Item code", "text"),
                    STATUS,
                    Column("devices", "Devices", "integer"),
                ),
                counter=Counter("status", "devices"),
                date_span=("setup_from", "setup_to"),
            ),
            ReportDefinition(
                id="crm.referrals_by_account",
                title="Referrals by account",
                owner="crm",
                permission=CRM_SEE,
                run=self._referrals,
                params=(START, END),
                columns=(
                    Column("account", "Account", "text"),
                    Column("kind", "Person or place", "text"),
                    STATUS,
                    Column("territory", "Territory", "text"),
                    Column("tier", "Tier", "text"),
                    Column("referrals", "Referrals", "integer"),
                ),
                counter=Counter("status", "referrals"),
                date_span=("start", "end"),
            ),
            ReportDefinition(
                id="orders.by_branch",
                title="Orders by branch, with parent roll-up",
                owner="orders",
                permission=ORDERS_SEE,
                run=self._orders_by_branch,
                run_for=self._rollup.run(self._orders_by_branch, ("orders",)),
                params=(CREATED_FROM, CREATED_TO, GROUP_BY, TREE_DAY),
                columns=(*BRANCH_COLUMNS, Column("orders", "Orders", "integer")),
                description="Orders by branch, or added up by parent or top branch. Only"
                " the branches you may see are counted.",
                date_span=("created_from", "created_to"),
            ),
            ReportDefinition(
                id="billing.claims_by_branch",
                title="Claims by billing branch, with parent roll-up",
                owner="billing",
                permission=BILLING_SEE,
                run=self._claims_by_branch,
                run_for=self._rollup.run(self._claims_by_branch, ("claims", "billed")),
                params=(CREATED_FROM, CREATED_TO, GROUP_BY, TREE_DAY),
                columns=(
                    *BRANCH_COLUMNS,
                    Column("claims", "Claims", "integer"),
                    Column("billed", "Billed", "money"),
                ),
                description="Claims by billing branch, or added up by parent or top branch."
                " Only the branches you may see are counted.",
                date_span=("created_from", "created_to"),
            ),
            ReportDefinition(
                id="payables.aging",
                title="Payables aging by vendor",
                owner="payables",
                permission=PAYABLES_SEE,
                run=self._payables_aging,
                params=(AS_OF,),
                columns=(
                    Column("vendor", "Vendor", "text"),
                    Column("current", "Not yet due", "money"),
                    Column("days_1_30", "1-30 days late", "money"),
                    Column("days_31_60", "31-60 days late", "money"),
                    Column("days_61_90", "61-90 days late", "money"),
                    Column("days_over_90", "Over 90 days late", "money"),
                    Column("total", "Total open", "money"),
                    Column("unapplied_credits", "Credits not applied", "money"),
                ),
            ),
        )


def reporting_service(session: AsyncSession) -> ReportingService:
    return ReportingService(SqlReportingStore(session), HostCatalog(session))


def reporting_trends(session: AsyncSession, service: ReportingService) -> ReportingTrends:
    return ReportingTrends(service, SqlTrendStore(session))


def build_bi_reports(settings: Settings | None) -> BiReports | None:
    """Power BI when its secrets are set; the made-up reports locally; else not set up.
    Needs the owner's Power BI account."""
    if settings is None:
        return None
    if settings.powerbi_client_id and settings.powerbi_client_secret:
        return PowerBiReports(
            tenant_id=settings.powerbi_tenant_id,
            client_id=settings.powerbi_client_id,
            client_secret=settings.powerbi_client_secret,
            workspace_id=settings.powerbi_workspace_id,
        )
    if settings.env in ("local", "test"):
        return FakeBiReports()
    return None


def build_reporting_runtime(settings: Settings | None = None) -> ReportingRuntime:
    return ReportingRuntime(
        service=reporting_service, trends=reporting_trends, bi=build_bi_reports(settings)
    )
