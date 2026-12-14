"""GF11: Intake's `ConfiguredChecks` port, wired to the orders and rules services.

The Configured checks stage asks, read only, what the organization's configured checks say
about the order Intake made, as the order's next completion would run them:

- `OrderService.run_checks(..., status="done")` (public, reads only): every order check at
  the severity chosen for the move to done (the order type's, the payer's, the Check
  Studio's, the mandatory lock, Healthcare Core), the approved custom checks and the
  knowledge list checks. Order checks that were not chosen run there as "information"; they
  are left out here: nothing configured them.
- `OrderService.explain_checks(..., status="done")` (public): where each chosen check came
  from, the rule reference shown to a person.
- `CheckStudioService.custom_for_move(..., None)` (public): the custom checks with their
  three outcomes (pass, fail, needs review) and the facts each read (the evidence), and the
  approved rule set each came from (`rules`' current custom checks, matched by the check's
  key and scope) for its version.

Nothing is written, the order is not moved, and `save_order`'s `run_checks=False` stays as it
is. No patient value is copied: a result carries the check's own words and fact names.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.application.ports import CasePayer
from connect.modules.intake.domain.configured_checks import (
    ConfiguredResults,
    Finding,
    FindingOutcome,
    Severity,
)
from connect.modules.orders.domain.checks import (
    EVERY_TYPE_SOURCE,
    EXTRA_SOURCE,
    LOCK_SOURCE,
    PAYER_SOURCE,
    SETUP_SOURCE,
    TYPE_SOURCE,
    Result,
)
from connect.modules.rules.domain.custom import CUSTOM_CHECK, CustomResult
from connect.modules.rules.domain.custom import OWNER as RULES_OWNER
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.rules import RuleSet
from connect.modules.rules.domain.scope_keys import shared_fit

SOURCE_WORDS: dict[str, str] = {
    TYPE_SOURCE: "Order type checks",
    EVERY_TYPE_SOURCE: "Order checks for every order type",
    PAYER_SOURCE: "Payer checks",
    EXTRA_SOURCE: "Check Studio",
    LOCK_SOURCE: "Mandatory lock",
    SETUP_SOURCE: "Healthcare Core",
}
CUSTOM_SOURCE = "Custom check"
LIST_SOURCE = "Knowledge list"


def _outcome(state: str) -> FindingOutcome:
    if state == "passed":
        return "pass"
    if state == "failed":
        return "fail"
    return "skipped"


def _severity(value: str) -> Severity:
    if value == "error":
        return "error"
    if value == "warning":
        return "warning"
    return "information"


def fits(scope: Mapping[str, str], order: OrderScope) -> bool:
    """Whether a custom check's scope fits the order, as `rules` decides it for
    `custom_for_move` (`_custom_fits`), to name the rule set a result came from."""
    plain = {
        "payer_id": order.payer_id,
        "order_type": order.order_type,
        "plan_id": order.plan_id,
        "contract_id": order.contract_id,
    }
    for key, value in scope.items():
        if key in plain and value != plain[key]:
            return False
        if key == "hcpcs" and value not in order.hcpcs:
            return False
        if key == "branch_id" and value.lower() != order.branch_id.lower():
            return False
    return shared_fit(scope, order.shared()) != "no"


def rule_of(key: str, sets: Sequence[RuleSet], order: OrderScope) -> RuleSet | None:
    """The approved custom check set a result with this key came from: the one whose scope
    fits the order, the most specific first."""
    found = [s for s in sets if str(s.body.get("key") or "") == key and fits(s.scope, order)]
    return max(found, key=lambda s: (len(s.scope), s.version), default=None)


def custom_finding(result: CustomResult, rule: RuleSet | None) -> Finding:
    return Finding(
        key=f"custom.{result.key}",
        label=result.label,
        severity="error" if result.severity == "error" else "warning",
        outcome=result.outcome,
        source=CUSTOM_SOURCE,
        detail=result.detail,
        rule_set_id=rule.id if rule is not None else None,
        rule_version=rule.version if rule is not None else 0,
        rule_name=(rule.name or str(rule.body.get("label") or "")) if rule is not None else "",
        fields=result.fields,
    )


def order_findings(results: Sequence[Result], sources: Mapping[str, str]) -> tuple[Finding, ...]:
    """The order checks that were configured for the move (`sources` names each chosen
    check's source) and the list checks. Custom results are read on their own."""
    found: list[Finding] = []
    for result in results:
        if result.key.startswith("custom."):
            continue
        if result.key.startswith("list."):
            source = LIST_SOURCE
            fields: tuple[str, ...] = ("order.items",)
        elif result.key in sources:
            source = SOURCE_WORDS.get(sources[result.key], sources[result.key].capitalize())
            fields = ()
        else:
            # Run as information only because nothing chose it: not configured.
            continue
        key = result.key if result.key.startswith("list.") else f"order.{result.key}"
        found.append(
            Finding(
                key=key,
                label=result.label,
                severity=_severity(result.severity),
                outcome=_outcome(result.state),
                source=source,
                detail=result.detail,
                fields=fields,
            )
        )
    return tuple(found)


class IntakeConfiguredChecks:
    """`ConfiguredChecks` on a tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def run(
        self, tenant_id: UUID, order_id: UUID, *, payer: CasePayer | None = None
    ) -> ConfiguredResults:
        fallback = await self._fallback(tenant_id, order_id, payer)
        if fallback is None:
            return await self._run(tenant_id, order_id)
        # Imported here: these hosts import Intake's host through orders and billing.
        from connect.composition.orders.wiring import case_payer_fallback

        contact_id, payer_id = fallback
        with case_payer_fallback(contact_id, payer_id):
            results = await self._run(tenant_id, order_id)
        return replace(results, payer_fallback=payer_id)

    async def _fallback(
        self, tenant_id: UUID, order_id: UUID, payer: CasePayer | None
    ) -> tuple[UUID, str] | None:
        """The order's patient and the case's payer, only when the patient has no policy on
        file at all (a patient Intake added from a fax) and the order is not self pay. A
        patient with any policy, even one no longer in force, is read from coverage as
        before."""
        if payer is None or not payer.payer_id:
            return None
        from connect.modules.coverage.infrastructure.records import SqlPolicyStore
        from connect.modules.orders.infrastructure.repository import SqlOrderStore

        order = await SqlOrderStore(self._session).get(tenant_id, order_id)
        if order is None or order.tenant_id != tenant_id or order.self_pay:
            return None
        if await SqlPolicyStore(self._session).of_contact(tenant_id, order.contact_id):
            return None
        return order.contact_id, payer.payer_id

    async def _run(self, tenant_id: UUID, order_id: UUID) -> ConfiguredResults:
        # Imported here: these hosts import Intake's host through orders and billing.
        from connect.composition.checks.wiring import CheckOrderFacts, studio_service
        from connect.composition.orders.wiring import order_service
        from connect.composition.rules.wiring import rule_service

        orders = order_service(self._session)
        outcome = await orders.run_checks(tenant_id, order_id, status="done")
        choice = await orders.explain_checks(tenant_id, order_id, status="done")
        sources = {chosen.setting.key: chosen.source for chosen in choice.chosen}
        findings = list(order_findings(outcome.results, sources))
        custom = await studio_service(self._session).custom_for_move(tenant_id, order_id, None)
        if custom:
            sets = await rule_service(self._session).current(tenant_id, RULES_OWNER, CUSTOM_CHECK)
            scope = await CheckOrderFacts(self._session).scope(tenant_id, order_id)
            findings.extend(custom_finding(r, rule_of(r.key, sets, scope)) for r in custom)
        return ConfiguredResults(tuple(findings), frozen=outcome.frozen)
