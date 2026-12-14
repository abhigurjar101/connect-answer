"""Rules, and the wiring from a module's port to it.

`rules` imports no other module. Here it is given every module's kinds of rule set:
Intake's two kinds of qualification rules and its client-defined process (`process`, from
its domain, asked through Intake's `Rules` port) and orders' per-payer order
checks, whose validator and schema orders keeps in its own domain, so orders imports no
other module. Intake reaches the rule service through its `Rules` port (see
`composition/intake/wiring.py`); orders asks for a payer's checks through `PayerChecks` (see
`composition/orders/wiring.py`), answered here by `OrderPayerChecks`. Billing's patient share rules
(the kind `patient_share`) are asked through billing's `ShareRules` port (see
`composition/billing/wiring.py`). A payer's replacement schedule for resupply (the kind
`replacement_schedule`) is asked through resupply's `Schedules` port (see
`composition/resupply/wiring.py`). A device usage pattern (the kind `usage_pattern`) is asked
through compliance's `Rules` port (see `composition/compliance/wiring.py`).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.coding import (
    CODING_SCOPE,
    MODIFIER_RULES,
    MODIFIER_SCHEMA,
    NARRATIVE_RULES,
    NARRATIVE_SCHEMA,
    clean_modifier_rules,
    clean_narrative_rules,
)
from connect.modules.billing.domain.coding import clean_scope_value as coding_scope_value
from connect.modules.billing.domain.pricing import (
    SHARE_RULES,
    SHARE_RULES_SCHEMA,
    SHARE_SCOPE,
    clean_share_rules,
)
from connect.modules.billing.domain.routing import (
    ROUTING_RULES,
    ROUTING_SCHEMA,
    ROUTING_SCOPE,
    clean_routing_rules,
)
from connect.modules.billing.domain.scrub import (
    SCRUB_RULES,
    SCRUB_RULES_SCHEMA,
    SCRUB_SCOPE,
    clean_scrub_rules,
)
from connect.modules.compliance.domain.rules import OWNER as COMPLIANCE
from connect.modules.compliance.domain.rules import (
    USAGE_RULES,
    USAGE_RULES_SCHEMA,
    USAGE_SCOPE,
    clean_usage_rules,
)
from connect.modules.intake.domain.npi_lookup import NPI_LOOKUP_RULE_KIND
from connect.modules.intake.domain.process import PROCESS_RULE_KIND
from connect.modules.intake.domain.rules import RULE_KINDS as INTAKE_RULE_KINDS
from connect.modules.knowledge.domain.policy_rules import OWNER as KNOWLEDGE
from connect.modules.knowledge.domain.policy_rules import (
    POLICY_CHECKS,
    POLICY_CHECKS_SCHEMA,
    POLICY_SCOPE,
    clean_policy_checks,
)
from connect.modules.orders.domain.checks import BY_KEY as ORDER_CHECKS
from connect.modules.orders.domain.checks import (
    PAYER_CHECKS,
    PAYER_CHECKS_SCHEMA,
    PAYER_SCOPE,
    CheckSetting,
    SafetySwitches,
    clean_payer_checks,
    payer_settings,
    severity_of,
)
from connect.modules.orders.domain.lists import OWNER as ORDERS
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.orders.domain.paperwork import (
    PAYER_PAPERWORK,
    PAYER_PAPERWORK_SCHEMA,
    PAYER_PAPERWORK_SCOPE,
    PayerPaperwork,
    clean_payer_paperwork,
    payer_paperwork,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    QUESTIONNAIRE_RULES as RESUPPLY_QUESTIONNAIRE_RULES,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    QUESTIONNAIRE_SCHEMA as RESUPPLY_QUESTIONNAIRE_SCHEMA,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    QUESTIONNAIRE_SCOPE as RESUPPLY_QUESTIONNAIRE_SCOPE,
)
from connect.modules.resupply.domain.employee_questionnaire import (
    clean_questionnaire as clean_resupply_questionnaire,
)
from connect.modules.resupply.domain.programs import (
    OWNER as RESUPPLY,
)
from connect.modules.resupply.domain.programs import (
    SCHEDULE_RULES,
    SCHEDULE_RULES_SCHEMA,
    SCHEDULE_SCOPE,
    clean_schedule_rules,
)
from connect.modules.rules.api.dependencies import RulesRuntime
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.custom import CUSTOM_RULE_KIND
from connect.modules.rules.domain.dx_mapping import DX_RULE_KIND
from connect.modules.rules.domain.rules import RuleKind, RuleSet
from connect.modules.rules.domain.rx import RX_RULE_KIND
from connect.modules.rules.infrastructure.checks_repository import SqlStudioStore
from connect.modules.rules.infrastructure.repository import SqlRuleStore
from connect.platform.common.time import utcnow

ORDERS_RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=ORDERS,
        key=PAYER_CHECKS,
        label="Order checks for a payer",
        scope_keys=PAYER_SCOPE,
        validate=clean_payer_checks,
        required=("payer_id",),
        schema=PAYER_CHECKS_SCHEMA,
        description="Per status, which order checks apply and how much each matters for an"
        " order whose primary policy is with this payer (and of this order type, when one is"
        " named). A status it does not name keeps the order type's settings.",
    ),
    RuleKind(
        owner=ORDERS,
        key=PAYER_PAPERWORK,
        label="Order paperwork for a payer",
        scope_keys=PAYER_PAPERWORK_SCOPE,
        validate=clean_payer_paperwork,
        required=("payer_id",),
        schema=PAYER_PAPERWORK_SCHEMA,
        description="The paperwork kinds an order needs, for the whole order and per item code,"
        " when its primary policy is with this payer (and of this order type, when one is"
        " named). A part it leaves out keeps the client's paperwork settings.",
    ),
)

BILLING = "billing"

BILLING_RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=BILLING,
        key=SHARE_RULES,
        label="Patient share for a payer",
        scope_keys=SHARE_SCOPE,
        validate=clean_share_rules,
        required=("payer_id",),
        schema=SHARE_RULES_SCHEMA,
        description="How this payer splits the allowed amount: whether the deductible and the"
        " co-insurance apply, whether a co-payment is added, the only share or none, and"
        " whether the out-of-pocket left caps the patient's share.",
    ),
    RuleKind(
        owner=BILLING,
        key=SCRUB_RULES,
        label="Claim scrub for a payer",
        scope_keys=SCRUB_SCOPE,
        validate=clean_scrub_rules,
        required=("payer_id",),
        schema=SCRUB_RULES_SCHEMA,
        description="Per claim check, whether it is an error, a warning or off for a claim"
        " to this payer. A check it does not name keeps the client's billing settings.",
    ),
    RuleKind(
        owner=BILLING,
        key=ROUTING_RULES,
        label="Claim routing matrix",
        scope_keys=ROUTING_SCOPE,
        validate=clean_routing_rules,
        schema=ROUTING_SCHEMA,
        description="Which way a claim goes, row by row: by payer, plan, group, branch, order"
        " type and dates, a route (clearinghouse, portal, paper CMS-1500, specialized invoice"
        " or manual review), active or termed, with its reason. Off while no version is"
        " approved; once on, a claim with no route, an expired one or two that disagree is"
        " held for review. Kept with no scope: one matrix per organization.",
    ),
    RuleKind(
        owner=BILLING,
        key=NARRATIVE_RULES,
        label="Claim line narratives",
        scope_keys=CODING_SCOPE,
        validate=clean_narrative_rules,
        schema=NARRATIVE_SCHEMA,
        description="Narrative templates for claim lines, for an item code and a payer (or"
        " either): the facts in braces come from what the order and its people recorded, and"
        " a template that needs a fact nobody recorded proposes nothing. Used only while the"
        " organization's narratives are switched on. The platform's starter templates are"
        " drafts that need your review.",
        clean_value=coding_scope_value,
    ),
    RuleKind(
        owner=BILLING,
        key=MODIFIER_RULES,
        label="Claim line modifiers",
        scope_keys=CODING_SCOPE,
        validate=clean_modifier_rules,
        schema=MODIFIER_SCHEMA,
        description="When to propose a modifier (such as KX, GA or GZ) for a claim line, with"
        " its reason, for an item code and a payer (or either). A person accepts each, unless"
        " the organization switched on applying them. The platform's starter rules are drafts"
        " that need your review.",
        clean_value=coding_scope_value,
    ),
)

RESUPPLY_RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=RESUPPLY,
        key=SCHEDULE_RULES,
        label="Replacement schedule for a payer",
        scope_keys=SCHEDULE_SCOPE,
        validate=clean_schedule_rules,
        required=SCHEDULE_SCOPE,
        schema=SCHEDULE_RULES_SCHEMA,
        description="The fewest days this payer allows between two deliveries of an item, and"
        " the most it pays for in one delivery. Resupply never asks before the later of this"
        " and the program's own schedule.",
    ),
    RuleKind(
        owner=RESUPPLY,
        key=RESUPPLY_QUESTIONNAIRE_RULES,
        label="Resupply confirmation questions (resupply employee)",
        scope_keys=RESUPPLY_QUESTIONNAIRE_SCOPE,
        validate=clean_resupply_questionnaire,
        required=RESUPPLY_QUESTIONNAIRE_SCOPE,
        schema=RESUPPLY_QUESTIONNAIRE_SCHEMA,
        description="The questions the resupply employee asks before a reorder (still using,"
        " how often, need supplies now, address changed) and the answers that leave an item"
        " out or hold the order for a person. Only an approved version is asked. The"
        " platform's starter questions are a draft that needs your review.",
    ),
)

COMPLIANCE_RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=COMPLIANCE,
        key=USAGE_RULES,
        label="Device usage pattern",
        scope_keys=USAGE_SCOPE,
        validate=clean_usage_rules,
        schema=USAGE_RULES_SCHEMA,
        description="At least so many minutes of use on a share of the days within any window"
        " of consecutive days in the first days from setup, for a payer and an item code (or"
        " the whole organization). Compliance decides met, at risk and not met by it.",
    ),
)

KNOWLEDGE_RULE_KINDS: tuple[RuleKind, ...] = (
    RuleKind(
        owner=KNOWLEDGE,
        key=POLICY_CHECKS,
        label="Policy checks from a policy",
        scope_keys=POLICY_SCOPE,
        validate=clean_policy_checks,
        schema=POLICY_CHECKS_SCHEMA,
        description="Checks the knowledge assistant proposed from an approved policy or the"
        " organization's own source, each quoting the policy word for word, tested on the"
        " organization's golden cases before they were sent here. Nothing reads them to stop"
        " an order yet: approving one records the organization's reading of the policy.",
    ),
)

KINDS: tuple[RuleKind, ...] = (
    *INTAKE_RULE_KINDS,
    PROCESS_RULE_KIND,
    NPI_LOOKUP_RULE_KIND,
    *ORDERS_RULE_KINDS,
    *BILLING_RULE_KINDS,
    *RESUPPLY_RULE_KINDS,
    *COMPLIANCE_RULE_KINDS,
    CUSTOM_RULE_KIND,
    *KNOWLEDGE_RULE_KINDS,
    RX_RULE_KIND,
    DX_RULE_KIND,
)
"""Every module's kinds of rule set, in the order the kinds list shows them."""


def rule_service(session: AsyncSession, *, now: Callable[[], datetime] = utcnow) -> RuleService:
    """The rule sets on a tenant's session: what a module's own port is wired to."""
    return RuleService(SqlRuleStore(session), KINDS, now=now, inbox=_RuleConflicts(session))


class _RuleConflicts:
    """A conflict found on approval, as a "Needs you" item for the rule approver (wave 3,
    `hosts.check_runs`, imported when used: it imports this module)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def raise_conflict(
        self, tenant_id: UUID, rule_set: RuleSet, conflict: ApprovalConflict
    ) -> None:
        from connect.composition.checks.runs import RuleConflictNeedsYou

        await RuleConflictNeedsYou(self._session).raise_conflict(tenant_id, rule_set, conflict)


class OrderPayerChecks:
    """A payer's own order checks, asked of `rules`: the most specific current rule set of
    the kind `payer_checks` for the payer and the order type. When it does not name the
    status, the order type's settings apply."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def checks(
        self, tenant_id: UUID, payer_id: str, order_type: str, status: OrderStatus, day: date
    ) -> tuple[CheckSetting, ...] | None:
        found = await self._rules.resolve(
            tenant_id, ORDERS, PAYER_CHECKS, {"payer_id": payer_id, "order_type": order_type}, day
        )
        return payer_settings(found.body, status) if found is not None else None


class OrderPaperworkRules:
    """A payer's own paperwork, asked of `rules`: the most specific current rule set of
    the kind `paperwork_required` for the payer and the order type."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def paperwork(
        self, tenant_id: UUID, payer_id: str, order_type: str, day: date
    ) -> PayerPaperwork | None:
        found = await self._rules.resolve(
            tenant_id,
            ORDERS,
            PAYER_PAPERWORK,
            {"payer_id": payer_id, "order_type": order_type},
            day,
        )
        return payer_paperwork(found.body) if found is not None else None


class OrderCheckSafety:
    """The organization's safety switches for its order checks, kept by `rules` (the Check
    Studio). An organization without a row was made after the change: both on."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlStudioStore(session)

    async def switches(self, tenant_id: UUID) -> SafetySwitches:
        found = await self._store.switches(tenant_id)
        if found is None:
            return SafetySwitches(mandatory_lock=True, payer_adds=True)
        return SafetySwitches(mandatory_lock=found.mandatory_lock, payer_adds=found.payer_adds)


class OrderStudioChecks:
    """The checks the Check Studio switches on for the item codes on an order."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlStudioStore(session)

    async def extra(
        self, tenant_id: UUID, order: Order, status: OrderStatus, day: date
    ) -> tuple[CheckSetting, ...]:
        del day
        codes = {item.code.strip().upper() for item in order.items}
        if not codes:
            return ()
        found: dict[str, CheckSetting] = {}
        rank = {"information": 0, "warning": 1, "error": 2}
        for choice in await self._store.choices(tenant_id):
            if choice.hcpcs not in codes or choice.status != status or choice.severity == "off":
                continue
            if (
                choice.order_check not in ORDER_CHECKS
                or not ORDER_CHECKS[choice.order_check].available
            ):
                continue
            before = found.get(choice.order_check)
            if before is None or rank[choice.severity] > rank[before.severity]:
                found[choice.order_check] = CheckSetting(
                    choice.order_check, severity_of(choice.severity)
                )
        return tuple(found.values())


def build_rules_runtime() -> RulesRuntime:
    # Imported here: the Check Studio's wiring imports the orders and billing hosts, which
    # import this module.
    from connect.composition.checks.lists import list_rules_service
    from connect.composition.checks.runs import check_writer, run_service
    from connect.composition.checks.wiring import studio_service

    return RulesRuntime(
        service=rule_service,
        studio=studio_service,
        runs=run_service,
        writer=check_writer,
        lists=list_rules_service,
    )
