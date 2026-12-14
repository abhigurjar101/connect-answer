"""Wave 3 H1: the order entry to qualification checks' wiring (`EntryHost`) from orders to
the modules around it.

- Service area: the patient's ZIP (`contacts`) against the locations' service areas
  (`inventory`).
- Payer and plan identity, secondary insurance, the payers' order: the contact's policies,
  the client's payers and plans (`coverage`), and the primary policy's latest eligibility
  answer.
- In network and the contract to link: billing's payer contracts in force on the order's
  day (the contract-based network list), and the payer's own answer.
- Competitive bidding: the competitive bidding area of the patient's ZIP in the
  organization's Medicare ZIP list (`billing`).
- Documentation dates: the dates Intake read from the order's papers, the order's own
  dates and its "doctor signed" detail, the delivery day.

Only ids, codes and dates are read into the check's words; nothing is kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.infrastructure.depth_repository import SqlContractStore
from connect.modules.billing.infrastructure.models import MedicareZipCodeRow
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.answer import NormalisedAnswer
from connect.modules.coverage.domain.payers import Payer, words
from connect.modules.coverage.domain.plans import code_key
from connect.modules.coverage.domain.policies import Policy, coverage_on
from connect.modules.coverage.infrastructure.checks import SqlCheckStore
from connect.modules.coverage.infrastructure.plans_repository import SqlPlanStore
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.inventory.infrastructure.models import ServiceAreaRow
from connect.modules.orders.domain.entry import ContractFacts, EntryFacts, NetworkFacts
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.desk import SqlDeskStore


def _zip5(text: str) -> str:
    digits = "".join(ch for ch in text if ch.isdigit())
    return digits[:5] if len(digits) >= 5 else ""


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10]) if text else None
    except ValueError:
        return None


def contract_for(
    contracts: Sequence[Contract], order: Order, plan: str, day: date
) -> Contract | None:
    """The contract in force with the payer on the day, for the order's plan and branch: a
    contract naming the plan or the branch before one for every plan or branch."""
    fitting = [
        c
        for c in contracts
        if c.covers(day)
        and (not c.plan_id or code_key(c.plan_id) == code_key(plan))
        and (c.branch_id is None or c.branch_id == order.branch_id)
    ]
    fitting.sort(key=lambda c: (not c.plan_id, c.branch_id is None, -c.version))
    return fitting[0] if fitting else None


def other_coverage_missing(
    answer: NormalisedAnswer | None, policies: Sequence[Policy]
) -> tuple[str, ...]:
    """Other coverage the payer's answer names that is not one of the contact's policies."""
    if answer is None:
        return ()
    have_ids = {p.payer_id.upper() for p in policies if p.payer_id}
    have_names = {words(p.payer_name) for p in policies if p.payer_name}
    missing: list[str] = []
    for other in answer.other_insurance:
        payer_id = (other.payer_id.value if other.payer_id else "").upper()
        name = words(other.payer.value if other.payer else "")
        if (payer_id and payer_id in have_ids) or (name and name in have_names):
            continue
        missing.append(f"the payer's answer names other coverage ({other.label}) not on file")
    return tuple(missing)


def order_problems(policies: Sequence[Policy], answer: NormalisedAnswer | None) -> tuple[str, ...]:
    """Why the payers' order is not settled: a level held twice, a secondary with no
    primary, or the payer saying another plan pays first."""
    problems: list[str] = []
    levels: dict[str, int] = {}
    for policy in policies:
        levels[policy.level] = levels.get(policy.level, 0) + 1
    for level, count in sorted(levels.items()):
        if count > 1:
            problems.append(f"{count} policies in force at level {level}: choose which pays first")
    if ("S" in levels or "T" in levels) and "P" not in levels:
        problems.append("a secondary policy is in force with no primary")
    if answer is not None and answer.replacing_plan is not None:
        problems.append(
            f"the payer says another plan ({answer.replacing_plan.label}) pays instead: settle "
            "which pays first"
        )
    return tuple(problems)


def plan_problems(
    primary: Policy | None, payers: Sequence[Payer], plans: Sequence[str]
) -> tuple[str, ...]:
    """Why the primary policy's payer and plan are not known: no primary, a payer written
    by name only or not one of the client's, or a plan number the payer does not list."""
    if primary is None:
        return ("no primary policy in force",)
    if not primary.payer_id:
        return (
            f"the payer {primary.payer_name or 'written on the policy'} "
            "is not matched to your payers",
        )
    if not any(p.payer_id == primary.payer_id and p.active for p in payers):
        return (f"payer {primary.payer_id} is not one of your active payers",)
    if not plans:
        return ()
    if not primary.plan_number:
        return (f"payer {primary.payer_id} lists its plans: the policy names none",)
    if code_key(primary.plan_number) not in {code_key(p) for p in plans}:
        return (f"plan {primary.plan_number} is not one of payer {primary.payer_id}'s plans",)
    return ()


class OrderEntryHost:
    """`EntryHost` on the tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _zip(self, order: Order) -> str:
        person = await SqlContactStore(self._session).get(order.tenant_id, order.contact_id)
        if person is None or person.tenant_id != order.tenant_id:
            return ""
        return _zip5(person.zip)

    async def _policies(self, order: Order, day: date) -> tuple[Policy, ...]:
        found = await SqlPolicyStore(self._session).of_contact(order.tenant_id, order.contact_id)
        return coverage_on(found, day).policies

    async def _answer(self, order: Order, policy: Policy | None) -> NormalisedAnswer | None:
        if policy is None:
            return None
        check = await SqlCheckStore(self._session).latest_complete(
            order.tenant_id, policy_id=policy.id
        )
        return check.answer if check is not None else None

    async def contract_in_force(self, order: Order, day: date) -> tuple[UUID, str] | None:
        primary = next((p for p in await self._policies(order, day) if p.level == "P"), None)
        if primary is None or not primary.payer_id:
            return None
        contracts = await SqlContractStore(self._session).contracts(
            order.tenant_id, payer_id=primary.payer_id
        )
        found = contract_for(contracts, order, primary.plan_number, day)
        return (found.id, found.name) if found is not None else None

    async def gather(self, order: Order, keys: frozenset[str], day: date) -> EntryFacts:
        facts = EntryFacts()
        on = _day(order.order_date) or _day(order.needed_date) or day
        policies: tuple[Policy, ...] = ()
        primary: Policy | None = None
        answer: NormalisedAnswer | None = None
        if keys & {
            "payer_plan_known",
            "in_network",
            "secondary_insurance",
            "payers_ordered",
            "competitive_bidding",
            "contract_linked",
        }:
            policies = await self._policies(order, on)
            primary = next((p for p in policies if p.level == "P"), None)
        if keys & {"in_network", "secondary_insurance", "payers_ordered"}:
            answer = await self._answer(order, primary)
        if keys & {"service_area", "competitive_bidding"}:
            zip5 = await self._zip(order)
            if "service_area" in keys:
                facts = await self._service_area(facts, order, zip5)
            if "competitive_bidding" in keys:
                facts = await self._bid_area(facts, order, zip5, primary)
        if "payer_plan_known" in keys:
            payers = await SqlPayerStore(self._session).all(order.tenant_id)
            plans = (
                [
                    p.code
                    for p in await SqlPlanStore(self._session).of_payer(
                        order.tenant_id, primary.payer_id
                    )
                    if p.kind == "plan" and p.active
                ]
                if primary is not None and primary.payer_id
                else []
            )
            facts = _with(facts, plan_problems=plan_problems(primary, payers, plans))
        contract: Contract | None = None
        if keys & {"in_network", "contract_linked"} and primary is not None and primary.payer_id:
            contracts = await SqlContractStore(self._session).contracts(
                order.tenant_id, payer_id=primary.payer_id
            )
            contract = contract_for(contracts, order, primary.plan_number, on)
        if "in_network" in keys:
            says = answer.in_network.value if answer is not None and answer.in_network else None
            facts = _with(
                facts,
                network=NetworkFacts(
                    contract=contract.name if contract is not None else None,
                    payer_says=says,
                    payer=primary.payer_name or primary.payer_id if primary is not None else "",
                ),
            )
        if "contract_linked" in keys:
            facts = _with(
                facts,
                contract=ContractFacts(
                    linked=order.contract_id is not None,
                    candidate=contract.name if contract is not None else "",
                ),
            )
        if "secondary_insurance" in keys:
            facts = _with(facts, secondary_problems=other_coverage_missing(answer, policies))
        if "payers_ordered" in keys:
            facts = _with(facts, order_problems=order_problems(policies, answer))
        if "documentation_dates" in keys:
            facts = _with(facts, dates=await self._dates(order))
        return facts

    async def _service_area(self, facts: EntryFacts, order: Order, zip5: str) -> EntryFacts:
        count = await self._session.scalar(
            select(func.count())
            .select_from(ServiceAreaRow)
            .where(ServiceAreaRow.tenant_id == order.tenant_id)
        )
        if not count:
            return facts  # No service areas set up: "not checked".
        if not zip5:
            return _with(facts, service_area="the patient's address has no ZIP code")
        served = await self._session.scalar(
            select(func.count())
            .select_from(ServiceAreaRow)
            .where(
                ServiceAreaRow.tenant_id == order.tenant_id,
                ServiceAreaRow.postal_code == zip5,
            )
        )
        return _with(
            facts,
            service_area="" if served else f"ZIP {zip5} is not in any of your service areas",
        )

    async def _bid_area(
        self, facts: EntryFacts, order: Order, zip5: str, primary: Policy | None
    ) -> EntryFacts:
        if primary is not None and primary.payer_id:
            payers = await SqlPayerStore(self._session).all(order.tenant_id)
            payer = next((p for p in payers if p.payer_id == primary.payer_id), None)
            if payer is not None and not payer.medicare:
                return _with(facts, bid_area="")  # Competitive bidding is Medicare's.
        if not zip5:
            return facts
        cba = await self._session.scalar(
            select(MedicareZipCodeRow.cba)
            .where(
                MedicareZipCodeRow.tenant_id == order.tenant_id,
                MedicareZipCodeRow.active,
                func.left(MedicareZipCodeRow.zip, 5) == zip5,
            )
            .order_by(MedicareZipCodeRow.updated_at.desc())
            .limit(1)
        )
        if cba is None:
            return facts  # The ZIP is not in the organization's Medicare ZIP list.
        return _with(facts, bid_area=str(cba or ""))

    async def _dates(self, order: Order) -> dict[str, date]:
        from connect.composition.checks.wiring import CheckOrderFacts

        found: dict[str, date] = {}
        values = await CheckOrderFacts(self._session).values(order.tenant_id, order.id)
        for key, value in values.items():
            if isinstance(value, date):
                found[key] = value
        details = await SqlDeskStore(self._session).details(order.tenant_id, order.id)
        signed = _day(details.values.get("doctor_signed_date", ""))
        if signed is not None:
            found["order.doctor_signed_date"] = signed
        return found


def _with(facts: EntryFacts, **changes: object) -> EntryFacts:
    from dataclasses import replace

    return replace(facts, **changes)  # pyright: ignore[reportArgumentType]
