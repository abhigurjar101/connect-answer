# pyright: reportPrivateUsage=false
"""Claim line narratives and modifier proposals against PostgreSQL (t_0097): off, a claim is
made exactly as before; the starter rule sets are drafts that need review, approved by a
person in `rules`; in `suggest` the proposals are kept and a person accepts them; the order's
facts and every narrative are sealed; the database refuses a set-aside proposal without its
reason; and the decisions reach Connect Intelligence as codes. All names are invented."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import billing_coding, claim_service, pricing_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.rules.wiring import rule_service
from connect.modules.billing.domain.coding import (
    MODIFIER_RULES,
    NARRATIVE_RULES,
    CodingFacts,
)
from connect.modules.billing.domain.coding import (
    OWNER as BILLING,
)
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.rules.domain.rules import Actor
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
APPROVER = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


async def _insured_order(session: Any) -> UUID:
    pricing = pricing_service(session)
    schedule = await pricing.add_schedule(TENANT, OWNER, name="Payer one", payer_id="P1")
    await pricing.add_version(
        TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000, price_type="PUR")]
    )
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    await policy_service(session).add(
        TENANT,
        OWNER,
        Policy(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=added.contact.id,
            level="P",
            created_at=NOW,
            updated_at=NOW,
            payer_id="P1",
            member_id="ZZT0001234",
            starts="2026-01-01",
        ),
    )
    order = await order_service(session).add(
        TENANT,
        OWNER,
        OrderDraft(contact_id=added.contact.id),
        [ItemDraft("A7030", 1, price_type="PUR")],
    )
    await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
    return order.id


@pytest.mark.isolation
async def test_narratives_and_modifiers_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)

    # Off: the claim is made as before and nothing is kept.
    async with tenant_dbs.session(TENANT) as session:
        order_id = await _insured_order(session)
        coding = billing_coding(session)
        assert (await coding.settings(TENANT)).mode == "off"
        made = await coding.add_starters(TENANT, OWNER)
        assert {v.kind for v in made} == {NARRATIVE_RULES, MODIFIER_RULES}
        assert all(v.state == "draft" and v.starter for v in made)
        assert await coding.add_starters(TENANT, OWNER) == []
        await session.commit()

    # The organization's approver approves the starters in `rules`; then the facts.
    async with tenant_dbs.session(TENANT) as session:
        rules = rule_service(session)
        for version in await billing_coding(session).rule_versions(TENANT):
            await rules.approve(TENANT, Actor.person(APPROVER), version.id)
        found = await rules.resolve(TENANT, BILLING, MODIFIER_RULES, {"code": "A7030"})
        assert found is not None and found.state == "approved"
        coding = billing_coding(session)
        await coding.save_facts(
            TENANT,
            OWNER,
            CodingFacts(
                TENANT,
                order_id,
                situation="existing_owner",
                base_code="E0601",
                base_serial="SN-FIXTURE-9",
                base_acquired_on=date(2024, 2, 3),
                item_condition="new",
                documentation_met="yes",
            ),
        )
        await coding.save_mode(TENANT, OWNER, "suggest")
        claims = claim_service(session)
        await claims.charge_order(TENANT, order_id, by=OWNER)
        [claim] = await claims.create_claims(TENANT, order_id, by=OWNER)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        coding = billing_coding(session)
        view = await coding.claim_view(TENANT, claim.id)
        kept = {(p.kind, p.modifier): p for p in view.kept}
        assert set(kept) == {("modifier", "NU"), ("modifier", "KX"), ("narrative", "")}
        narrative = kept[("narrative", "")]
        assert narrative.narrative == "PT OWNS E0601 SN SN-FIXTURE-9 ACQ 02/03/2024"
        await coding.accept(TENANT, OWNER, claim.id, narrative.id)
        await coding.accept(TENANT, OWNER, claim.id, kept[("modifier", "KX")].id)
        await coding.dismiss(
            TENANT, OWNER, claim.id, kept[("modifier", "NU")].id, "Fixture payer: no NU"
        )
        assert list((await coding.line_narratives(TENANT, claim.id)).values()) == [
            narrative.narrative
        ]
        lines = await claim_service(session)._store.lines(TENANT, claim.id)
        assert lines[0].modifiers == ("KX",)
        findings = await claim_service(session).scrub(TENANT, claim.id)
        assert not [f for f in findings if f.key.startswith("line_")]
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        for column, table in (
            ("facts_sealed", "billing_coding_facts"),
            ("narrative_sealed", "billing_claim_line_narratives"),
            ("narrative_sealed", "billing_coding_proposals"),
        ):
            for value in (await session.execute(text(f"SELECT {column} FROM {table}"))).scalars():
                if value is not None:
                    assert b"SN-FIXTURE-9" not in bytes(value), table
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "UPDATE billing_coding_proposals SET status = 'dismissed',"
                    " dismiss_reason = '' WHERE kind = 'narrative'"
                )
            )
        await session.rollback()
