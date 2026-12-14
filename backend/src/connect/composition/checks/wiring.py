"""The check catalog, and the wiring from its ports to the modules around it.

`rules` keeps the catalog of 140 checks, the Check Studio's choices and the safety switches,
and imports no other module. Here its ports are wired on the tenant's session:

- the order check settings are read and written through orders' own service
  (`OrdersCheckConfig`), so the order settings screen shows what the Studio wrote;
- billing's scrub settings through billing's claim service (`BillingScrubConfig`);
- an order's facts (`CheckOrderFacts`): the order and its items from orders, the primary
  payer from coverage, Intake's case of the order (its stage, state and missing list, and
  for custom checks its read values, never returned), the delivery from orders, the
  claims' statuses from billing, the order checks of the next move from orders' own merge
  (`OrderService.explain_checks`) and the claim checks for the payer from billing's
  settings and its `claim_scrub` rule set;
- conflicts become "Needs you" items on the order in `workqueue` (`ConflictNeedsYou`);
- a safety switch and the starter pack's review are written to the organization's audit
  log.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.checks.sources import tenant_is_medical
from connect.composition.orders.wiring import ORDER_OWNER, CoverageFacts, order_service
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.scrub import REGISTRY as SCRUB_REGISTRY
from connect.modules.billing.domain.scrub import SCRUB_RULES
from connect.modules.billing.infrastructure.models import ClaimRow
from connect.modules.contacts.domain.people import Person
from connect.modules.intake.infrastructure.models import IntakeCaseRow, IntakeOrderFactsRow
from connect.modules.orders.domain.checks import BY_KEY as ORDER_CHECKS
from connect.modules.orders.domain.checks import SafetySwitches
from connect.modules.orders.domain.orders import Order, status_of
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.rules.application.check_ports import TypeSettings
from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.domain.catalog import CATALOG
from connect.modules.rules.domain.custom import DOCUMENT_FIELDS, Value
from connect.modules.rules.domain.effective import ConfigLine, OrderScope, Was
from connect.modules.rules.domain.scope_keys import SharedFacts, service_day, shared_facts
from connect.modules.rules.domain.stages import INTAKE_ORDER, Qualification, StageFacts
from connect.modules.rules.domain.studio import Switches
from connect.modules.rules.infrastructure.checks_repository import SqlStudioStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.persistence.audit_log import SqlAuditLog

BILLING = "billing"
CHECK_CONFLICT = "check_conflict"
"""The kind of a "Needs you" item for a conflict in an order's configuration."""


class OrdersCheckConfig:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> list[TypeSettings]:
        kept = await order_service(self._session).check_settings(tenant_id)
        return [
            TypeSettings(
                order_type=s.order_type,
                status=s.status,
                checks=tuple((c.key, c.severity, tuple(c.kinds)) for c in s.checks),
            )
            for s in kept
        ]

    async def save(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        status: str,
        rows: Any,
    ) -> None:
        await order_service(self._session).save_check_settings(
            tenant_id, by, order_type, status_of(status), list(rows)
        )


class BillingScrubConfig:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _claims(self) -> Any:
        from connect.composition.billing.wiring import claim_service

        return claim_service(self._session)

    async def settings(self, tenant_id: UUID) -> dict[str, str]:
        return dict((await self._claims().settings(tenant_id)).scrub)

    async def save(self, tenant_id: UUID, by: UUID, checks: Any) -> None:
        claims = self._claims()
        current = await claims.settings(tenant_id)
        await claims.save_settings(
            tenant_id,
            by,
            rental_cap_months=current.rental_cap_months,
            scrub_checks=dict(checks),
        )


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10]) if text else None
    except ValueError:
        return None


MANDATORY_CATALOG: dict[str, str] = {
    c.impl.key: c.key for c in CATALOG if c.mandatory and c.impl.kind == "order_check"
}


class CheckOrderFacts:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await SqlOrderStore(self._session).get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def _payer(self, order: Order) -> str:
        if order.self_pay:
            return ""
        return await CoverageFacts(self._session).primary_payer(
            order.tenant_id, order.contact_id, utcnow().date()
        )

    async def scope(self, tenant_id: UUID, order_id: UUID) -> OrderScope:
        order = await self._order(tenant_id, order_id)
        codes = tuple(dict.fromkeys(i.code.strip().upper() for i in order.items if i.code))
        payer_id = await self._payer(order)
        # Wave 3: the primary policy's plan, the payer's contract in force and the branch,
        # read only by rule kinds and custom checks that name those keys.
        plan_id = await self._plan(order) if payer_id else ""
        contract = await self.contract_for(tenant_id, payer_id, plan_id) if payer_id else None
        shared = await self.shared_facts(order, payer_id, plan_id)
        return OrderScope(
            order_id=str(order.id),
            order_type=order.order_type,
            payer_id=payer_id,
            hcpcs=codes,
            self_pay=order.self_pay,
            status=order.status,
            plan_id=plan_id,
            contract_id=str(contract.id) if contract is not None else "",
            branch_id=str(order.branch_id) if order.branch_id is not None else "",
            # GF1: read only by rule kinds and custom checks that name the shared keys.
            payer_class=shared.payer_class,
            patient_state=shared.patient_state,
            patient_county=shared.patient_county,
            delivery_type=shared.delivery_type,
        )

    async def shared_facts(self, order: Order, payer_id: str, plan_id: str) -> SharedFacts:
        """GF1: the payer's class (the primary policy's plan's first), the patient's home
        state, county and ZIP, the age on the service date (delivered, else needed, else
        order date) and the delivery type. Worked out for the check only, never kept."""
        payer_class = await self.payer_class(order.tenant_id, payer_id, plan_id)
        person = await self._person(order.tenant_id, order.contact_id)
        delivery = await SqlDeliveryStore(self._session).get(order.tenant_id, order.id)
        delivered = delivery.delivered_at.date() if delivery and delivery.delivered_at else None
        day = service_day(
            delivered=delivered, needed=_day(order.needed_date), ordered=_day(order.order_date)
        )
        return shared_facts(
            payer_class=payer_class,
            dob=str(person.dob or "") if person is not None else None,
            service_date=day,
            state=person.state if person is not None else "",
            county=person.county if person is not None else "",
            zip_code=person.zip if person is not None else "",
            delivery_type=delivery.method if delivery is not None else "",
        )

    async def payer_class(self, tenant_id: UUID, payer_id: str, plan_id: str) -> str:
        """The class of the payer, its plan's own first (GF1). Empty: not known."""
        from connect.composition.coverage.wiring import CoveragePayerClasses

        return await CoveragePayerClasses(self._session).class_of(tenant_id, payer_id, plan_id)

    async def _plan(self, order: Order) -> str:
        """The primary policy's plan number, as billing's routing matches it."""
        from connect.modules.coverage.domain.policies import coverage_on
        from connect.modules.coverage.infrastructure.records import SqlPolicyStore
        from connect.modules.rules.domain.custom import plan_key

        policies = await SqlPolicyStore(self._session).of_contact(order.tenant_id, order.contact_id)
        primary = coverage_on(policies, utcnow().date()).primary
        return plan_key(primary.plan_number) if primary is not None else ""

    async def contract_for(self, tenant_id: UUID, payer_id: str, plan_id: str) -> Contract | None:
        """The payer's contract in force today: one for the plan before one for every plan,
        the newest version first."""
        from connect.modules.billing.infrastructure.depth_repository import SqlContractStore
        from connect.modules.rules.domain.custom import plan_key

        if not payer_id:
            return None
        day = utcnow().date()
        found = [
            c
            for c in await SqlContractStore(self._session).contracts(tenant_id, payer_id=payer_id)
            if c.covers(day) and (not c.plan_id or plan_key(c.plan_id) == plan_id)
        ]
        if not found:
            return None
        return max(found, key=lambda c: (bool(c.plan_id), c.version, c.effective_from))

    async def _case(self, tenant_id: UUID, order_id: UUID) -> IntakeCaseRow | None:
        return await self._session.scalar(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.order_id == order_id)
            .order_by(IntakeCaseRow.created_at)
            .limit(1)
        )

    async def stage_facts(self, tenant_id: UUID, order_id: UUID) -> StageFacts:
        order = await self._order(tenant_id, order_id)
        case = await self._case(tenant_id, order_id)
        qualification: Qualification = "unknown"
        if case is not None and case.stage in INTAKE_ORDER and case.state != "cancelled":
            at = INTAKE_ORDER.index(case.stage)
            qualify = INTAKE_ORDER.index("qualify")
            if at == qualify:
                qualification = "needs_review"
            elif at > qualify:
                qualification = "not_met" if list(case.missing or []) else "met"
        outcome = await order_service(self._session).run_checks(tenant_id, order_id)
        failed = tuple(
            MANDATORY_CATALOG[r.key]
            for r in outcome.errors
            if r.key in MANDATORY_CATALOG and ORDER_CHECKS[r.key].mandatory
        )
        needs_auth = any(i.authorization_required for i in order.items)
        auth_ok = (
            await CoverageFacts(self._session).has_authorization(
                tenant_id, order.id, utcnow().date()
            )
            if needs_auth
            else None
        )
        delivery = await SqlDeliveryStore(self._session).get(tenant_id, order_id)
        claims = await self._session.scalars(
            select(ClaimRow.status).where(
                ClaimRow.tenant_id == tenant_id, ClaimRow.order_id == order_id
            )
        )
        return StageFacts(
            order_status=order.status,
            order_source=order.source,
            has_items=bool(order.items),
            intake_stage=case.stage if case is not None else "",
            intake_state=case.state if case is not None else "",
            qualification=qualification,
            mandatory_failed=failed,
            authorization_needed=needs_auth,
            authorization_ok=auth_ok,
            delivery="none" if delivery is None else delivery.status,
            claim_statuses=tuple(claims),
        )

    async def config_lines(self, tenant_id: UUID, order_id: UUID) -> list[ConfigLine]:
        order = await self._order(tenant_id, order_id)
        choice = await order_service(self._session).explain_checks(tenant_id, order_id)
        lines: list[ConfigLine] = []
        for chosen in choice.chosen:
            check = ORDER_CHECKS.get(chosen.setting.key)
            lines.append(
                ConfigLine(
                    impl_kind="order_check",
                    key=chosen.setting.key,
                    severity=chosen.setting.severity,
                    source=chosen.source,
                    overrode=tuple(Was(o.source, o.severity) for o in chosen.overrode),
                    locked=chosen.locked,
                    applicable=not (check is not None and check.insurance and order.self_pay),
                    note="self pay: an insurance check is skipped"
                    if check is not None and check.insurance and order.self_pay
                    else "",
                )
            )
        for dropped in choice.dropped:
            lines.append(
                ConfigLine(
                    impl_kind="order_check",
                    key=dropped.setting.key,
                    severity="off",
                    source="none",
                    overrode=(Was(dropped.source, dropped.setting.severity),),
                    note="the payer's list replaces the order type's for this status",
                )
            )
        lines.extend(await self._scrub_lines(order))
        return lines

    async def _scrub_lines(self, order: Order) -> list[ConfigLine]:
        return await self.scrub_lines_for(order.tenant_id, await self._payer(order))

    async def scrub_lines_for(self, tenant_id: UUID, payer_id: str) -> list[ConfigLine]:
        """The claim checks for a payer (none: every claim), from billing's settings and
        the payer's claim rules."""
        from connect.composition.billing.wiring import claim_service

        client = dict((await claim_service(self._session).settings(tenant_id)).scrub)
        payer: dict[str, Any] = {}
        if payer_id:
            found = await rule_service(self._session).resolve(
                tenant_id, BILLING, SCRUB_RULES, {"payer_id": payer_id}
            )
            if found is not None:
                payer = dict(found.body.get("checks") or {})
        lines: list[ConfigLine] = []
        for check in SCRUB_REGISTRY:
            severity: str = check.severity
            source = "claim check default"
            overrode: list[Was] = []
            if check.key in client:
                if client[check.key] != severity:
                    overrode.append(Was(source, severity))
                severity, source = client[check.key], "billing settings"
            if check.key in payer:
                if str(payer[check.key]) != severity:
                    overrode.append(Was(source, severity))
                severity, source = str(payer[check.key]), f"payer {payer_id} claim rules"
            lines.append(ConfigLine("scrub", check.key, severity, source, tuple(overrode)))
        return lines

    async def values(self, tenant_id: UUID, order_id: UUID) -> dict[str, Value]:
        order = await self._order(tenant_id, order_id)
        found: dict[str, Value] = {
            "today": utcnow().date(),
            "order.order_date": _day(order.order_date),
            "order.needed_date": _day(order.needed_date),
            "order.item_count": float(len(order.items)),
            "order.item_quantity_total": float(sum(i.quantity for i in order.items)),
            "order.charge_total_cents": float(
                sum((i.charge_cents or 0) * i.quantity for i in order.items)
            ),
            # Wave 2 building blocks: counts, the order's own fields and the patient's.
            "order.items": tuple(i.code.strip().upper() for i in order.items if i.code),
            "order.prescriber_npi": order.prescriber_npi or None,
            "order.order_type": order.order_type or None,
        }
        found.update(await self._patient_values(tenant_id, order.contact_id))
        # GF1: the payer's class and the patient facts, by name only in any result.
        payer_id = await self._payer(order)
        shared = await self.shared_facts(
            order, payer_id, await self._plan(order) if payer_id else ""
        )
        found["payer.class"] = shared.payer_class or None
        found["patient.age_years"] = (
            float(shared.patient_age_years) if shared.patient_age_years is not None else None
        )
        found["patient.state"] = shared.patient_state or None
        found["patient.zip"] = shared.patient_zip or None
        found["delivery.type"] = shared.delivery_type or None
        facts = await self._session.get(IntakeOrderFactsRow, order_id)
        if facts is not None and facts.tenant_id == tenant_id:
            found["intake.signed_date"] = _day(facts.signed_date)
            found["intake.authorization_expires"] = _day(facts.authorization_expires)
        delivery = await SqlDeliveryStore(self._session).get(tenant_id, order_id)
        if delivery is not None and delivery.delivered_at is not None:
            found["delivery.delivered_on"] = delivery.delivered_at.date()
        found.update(await self._document_values(tenant_id, order_id))
        return {k: v for k, v in found.items() if v is not None}

    async def _person(self, tenant_id: UUID, contact_id: UUID) -> Person | None:
        """The patient's record, or None. Kept in memory for the check only."""
        from connect.composition.orders.wiring import _NoLists  # pyright: ignore[reportPrivateUsage]
        from connect.modules.contacts.application.contacts import ContactService
        from connect.modules.contacts.infrastructure.repository import SqlContactStore

        try:
            person = await ContactService(SqlContactStore(self._session), _NoLists()).get(
                tenant_id, contact_id
            )
        except NotFoundError:
            return None
        if person is None or person.tenant_id != tenant_id:
            return None
        return person

    async def _patient_values(self, tenant_id: UUID, contact_id: UUID) -> dict[str, Value]:
        """The patient's name and date of birth on the patient's record, for a name match
        across documents. Kept in memory for the check only."""
        person = await self._person(tenant_id, contact_id)
        if person is None:
            return {}
        return {
            "patient.first_name": (person.first_name or "").strip() or None,
            "patient.last_name": (person.last_name or "").strip() or None,
            "patient.dob": _day(str(person.dob or "")),
            # GF1: the county as the record writes it (a scope key ignores case and a
            # trailing "County").
            "patient.county": " ".join((person.county or "").split()) or None,
        }

    async def _document_values(self, tenant_id: UUID, order_id: UUID) -> dict[str, Value]:
        """The values Intake read from the order's documents, by document kind. Kept in
        memory for the check only."""
        from connect.composition.intake.wiring import intake_store

        case = await intake_store(self._session).case_for_order(tenant_id, order_id)
        if case is None:
            return {}
        found: dict[str, Value] = {}
        for value in case.values:
            if value.name not in DOCUMENT_FIELDS or not value.value:
                continue
            for document in case.documents:
                if value.page in document.pages and document.fax_id == value.fax_id:
                    found.setdefault(f"documents.{document.kind}.{value.name}", value.value)
        found["documents"] = tuple(str(d.kind) for d in case.documents)
        return found

    async def open_orders(self, tenant_id: UUID, limit: int) -> list[UUID]:
        from connect.modules.orders.application.ports import OrderFilter

        found, _ = await order_service(self._session).page(
            tenant_id, OrderFilter(statuses=("open", "on_hold")), limit=min(limit, 200)
        )
        ids = [o.id for o in found]
        offset = len(found)
        while len(ids) < limit and len(found) == 200:
            found, _ = await order_service(self._session).page(
                tenant_id, OrderFilter(statuses=("open", "on_hold")), limit=200, offset=offset
            )
            ids.extend(o.id for o in found)
            offset += len(found)
        return ids[:limit]

    async def newly_blocking(
        self, tenant_id: UUID, order_id: UUID, before: Switches, after: Switches
    ) -> tuple[str, ...]:
        order = await self._order(tenant_id, order_id)
        return await order_service(self._session).newly_blocking(
            order,
            SafetySwitches(before.mandatory_lock, before.payer_adds),
            SafetySwitches(after.mandatory_lock, after.payer_adds),
        )


class ConflictNeedsYou:
    """A conflict in an order's configuration, as a "Needs you" item on the order. Raised
    once: an open item with the same fingerprint is not raised again."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        items = await self._work.module_items(
            tenant_id, module="rules", record_type=ORDER_OWNER, record_id=order_id
        )
        return frozenset(
            str((i.details or {}).get("fingerprint", ""))
            for i in items
            if i.kind == CHECK_CONFLICT and isinstance(i.details, dict)
        )

    async def raise_conflict(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=CHECK_CONFLICT,
                record_type=ORDER_OWNER,
                record_id=order_id,
                summary=summary[:500],
                raised_by="check_studio",
                raised_by_module="rules",
                opened_at=utcnow(),
                severity="high",
                details={"fingerprint": fingerprint},
                source="orders",
            )
        )


def studio_service(session: AsyncSession) -> CheckStudioService:
    """The check catalog on a tenant's session, with every port wired."""
    return CheckStudioService(
        SqlStudioStore(session),
        rule_service(session),
        orders=OrdersCheckConfig(session),
        scrub=BillingScrubConfig(session),
        facts=CheckOrderFacts(session),
        queue=ConflictNeedsYou(session),
        audit=SqlAuditLog(session),
        levels=SqlStudioStore(session),
        medical=tenant_is_medical,
    )
