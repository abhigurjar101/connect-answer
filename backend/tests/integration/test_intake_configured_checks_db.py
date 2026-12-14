# pyright: reportPrivateUsage=false
"""GF11 against PostgreSQL: with the Configured checks stage switched on, the order Intake
made is judged by the organization's approved custom checks through the real orders and
rules services. RMS Golden Rules 10 and 11, as the blueprint expresses them, fire inside
Intake: GR10, a custom check scoped by payer and contract that blocks a count of the
order's portable concentrator codes above 0; GR11, a count of tank and concentrator codes
above 1. A check scoped by payer class runs only for that class. The switch and the run are
kept on real storage. All payers, contracts and codes are invented."""

from dataclasses import replace
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.checks.wiring import studio_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import payer_service, policy_service
from connect.composition.intake.configured_checks import IntakeConfiguredChecks
from connect.composition.intake.wiring import intake_store
from connect.composition.rules.wiring import rule_service
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.infrastructure.depth_repository import SqlContractStore
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.configured_checks import ACCEPT
from connect.modules.intake.domain.rules import FeeLine, Requirement, RuleSet
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, USER, World
from connect.modules.intake.tests.test_configured_checks import QUIET
from connect.modules.rules.domain.rules import Actor as RuleActor
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

CONCENTRATOR, TANK, PORTABLE = "E1390", "E0431", "E1392"
OXYGEN_FAX = CPAP_FAX.replace(
    "HCPCS: E0601, E0562", f"HCPCS: E0601, {CONCENTRATOR}, {TANK}, {PORTABLE}"
)


def _oxygen(world: World) -> None:
    """The sample client also takes oxygen orders: a prescription is enough for each code."""
    for n, code in enumerate((CONCENTRATOR, TANK, PORTABLE)):
        world.store.rules[UUID(int=0x50 + n)] = RuleSet(
            id=UUID(int=0x50 + n),
            source="client",
            hcpcs=code,
            payer_id="",
            version=1,
            requirements=(Requirement("document", "prescription", "A signed prescription"),),
        )
        world.store.fees.append(FeeLine("", code, 10000, False))


async def _on_file(session: AsyncSession) -> None:
    """The fax's patient is already on file with their coverage, as a returning patient is.
    The orders and rules services read an order's payer (and so its class and contract)
    from the patient's policies; a patient Intake creates from a fax has none yet."""
    added = await contact_service(session).add(
        TENANT,
        USER,
        Person(
            uuid4(),
            TENANT,
            "Testa",
            "Sampleton",
            NOW,
            NOW,
            dob="1957-03-04",
            phone="5550100142",
            address="12 Example Street",
            city="Faketown",
            state="TX",
            zip="75001",
        ),
    )
    assert added.contact is not None
    await policy_service(session).add(
        TENANT,
        USER,
        Policy(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=added.contact.id,
            level="P",
            created_at=NOW,
            updated_at=NOW,
            payer_id="SHP01",
            payer_name="Sample Health Plan",
            member_id="ZZT0001234",
            starts="2026-01-01",
        ),
    )


async def _check(
    session: AsyncSession, key: str, label: str, scope: dict[str, str], block: dict[str, Any]
) -> UUID:
    body = {"key": key, "label": label, "stage": 4, "severity": "error", "block": block}
    made = await studio_service(session).draft_custom(TENANT, USER, body, scope)
    await rule_service(session).approve(TENANT, RuleActor.person(USER), made.id)
    return made.id


def _count(codes: list[str], at_most: int) -> dict[str, Any]:
    return {
        "type": "count",
        "of": "order.items",
        "codes": codes,
        "compare": "at_most",
        "value": at_most,
    }


async def test_golden_rules_10_and_11_fire_inside_intake_when_the_stage_is_on(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="suggest")
    world.set_settings(off=QUIET, configured_checks=True)
    _oxygen(world)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        engine.configured_checks = IntakeConfiguredChecks(session)
        # The invented payer is a state Medicaid plan under an invented state contract.
        await payer_service(session).set_payer_class(TENANT, "SHP01", "medicaid", by=USER)
        contract = Contract(
            id=uuid4(),
            tenant_id=TENANT,
            family_id=uuid4(),
            version=1,
            payer_id="SHP01",
            name="Sample State Oxygen Contract",
            effective_from=date(2026, 1, 1),
            created_at=NOW,
            updated_at=NOW,
        )
        await SqlContractStore(session).add(contract)
        gr10 = await _check(
            session,
            "no_portable_on_contract",
            "No portable concentrator under the state contract",
            {"payer_id": "SHP01", "contract_id": str(contract.id)},
            _count([PORTABLE], 0),
        )
        gr11 = await _check(
            session,
            "tank_or_concentrator",
            "A tank or a concentrator, not both",
            {},
            _count([CONCENTRATOR, TANK], 1),
        )
        # Scoped by payer class: the Medicaid one runs, the commercial one does not.
        await _check(
            session,
            "medicaid_one_unit",
            "One unit per code",
            {"payer_class": "medicaid"},
            _count([CONCENTRATOR], 1),
        )
        await _check(
            session,
            "commercial_no_tank",
            "No tank",
            {"payer_class": "commercial"},
            _count([TANK], 0),
        )
        await _on_file(session)
        await session.commit()

        case = await _fax(engine, TENANT, OXYGEN_FAX)
        await session.commit()
        assert (case.stage, case.state, case.reason) == (
            "checks",
            "needs_person",
            "configured_check",
        )
        run = case.configured_checks
        assert run is not None and run.act == "stop" and run.level == "suggest"
        custom = {f.key: f for f in run.findings if f.key.startswith("custom.")}
        assert set(custom) == {
            "custom.no_portable_on_contract",
            "custom.tank_or_concentrator",
            "custom.medicaid_one_unit",
        }
        blocking = {f.key: f for f in run.blocking}
        assert {"custom.no_portable_on_contract", "custom.tank_or_concentrator"} <= set(blocking)
        # The order checks chosen for the order count too, with where they were chosen.
        # (Authorization is switched off here, so its order check is open as well.)
        assert all(f.source for f in blocking.values())
        assert custom["custom.medicaid_one_unit"].outcome == "pass"
        # The rule reference names the approved set and its version.
        assert custom["custom.no_portable_on_contract"].rule_set_id == gr10
        assert custom["custom.tank_or_concentrator"].rule_set_id == gr11
        assert custom["custom.tank_or_concentrator"].rule_version == 1

        # Kept on real storage: the switch and the run read back the same.
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None and agent.settings.configured_checks is True
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.configured_checks == run
        items = [
            i for i in await store.items(TENANT, case_id=case.id) if i.reason == "configured_check"
        ]
        assert len(items) == len(blocking)

        # A person accepts both with a reason; the order goes on.
        for item in items:
            case = await engine.resolve(
                TENANT, item.id, Resolution(ACCEPT, note="Exception approved by the payer"), by=USER
            )
        await session.commit()
        assert case.stage == "review"  # Suggest stops every order at Review for a person
        assert case.configured_checks is not None and not case.configured_checks.blocking


async def test_off_the_stage_never_runs_and_the_order_moves_as_before_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="suggest")
    world.set_settings(off=QUIET)
    _oxygen(world)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        engine.configured_checks = IntakeConfiguredChecks(session)
        await _check(
            session, "tank_or_concentrator", "Not both", {}, _count([CONCENTRATOR, TANK], 1)
        )
        await session.commit()
        case = await _fax(engine, TENANT, OXYGEN_FAX)
        await session.commit()
        assert case.stage == "review" and case.configured_checks is None
        agent = await intake_store(session).agent(TENANT)
        assert agent is not None and agent.settings.configured_checks is False
        assert replace(agent.settings, configured_checks=True).configured_checks
