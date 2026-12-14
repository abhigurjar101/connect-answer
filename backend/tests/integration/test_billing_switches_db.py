# pyright: reportPrivateUsage=false
"""Billing's safety switches against PostgreSQL (t_0103): kept beside the billing options
without the options page resetting them, switched with the preview and written to the audit
log; a delivered order without proof waits once proof is required; an unknown share
estimate kept as unknown; a routed send kept once per idempotency key with its attempts.
All names and amounts are invented."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import billing_switches, claim_service, pricing_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.orders.wiring import delivery_service, order_lists, order_service
from connect.composition.workflows.wiring import order_status_flow
from connect.modules.billing.application.routing import RouteRecord, RouteSend
from connect.modules.billing.domain.edi import BillingOptions
from connect.modules.billing.domain.pricing import DEDUCTIBLE_UNKNOWN, FeeLine
from connect.modules.billing.domain.routing import idempotency_key
from connect.modules.billing.infrastructure.depth_repository import SqlRouteStore
from connect.modules.billing.infrastructure.edi_repository import SqlEdiStore
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.orders.application.service import (
    ItemDraft,
    LineDraft,
    OrderDraft,
    OrderService,
)
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import ConflictError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


async def _delivered_self_pay_order(session: Any) -> UUID:
    pricing = pricing_service(session)
    schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
    await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
    orders = OrderService(
        SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
    )
    order = await orders.add(
        TENANT, OWNER, OrderDraft(contact_id=uuid4(), self_pay=True), [ItemDraft("A7030", 1)]
    )
    await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
    return order.id


@pytest.mark.isolation
async def test_switches_are_kept_previewed_audited_and_proof_and_unknown_hold(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        switches = billing_switches(session)
        found = await switches.switches(TENANT)
        assert not (found.deductible_unknown or found.proof_before_claim or found.route_enforced)

        order_id = await _delivered_self_pay_order(session)
        preview = await switches.preview(TENANT, "proof_before_claim")
        assert [a.record_id for a in preview.affected] == [order_id]
        with pytest.raises(ConflictError):
            await switches.set(TENANT, OWNER, "proof_before_claim", True, previewed=0)
        await switches.set(TENANT, OWNER, "proof_before_claim", True, previewed=1)
        with pytest.raises(ConflictError, match="no proof"):
            await claim_service(session).charge_order(TENANT, order_id, by=OWNER)

        # The options page saves its own fields only: the switches stay as they are.
        edi = SqlEdiStore(session)
        await edi.save_options(BillingOptions(TENANT, NOW, deposit_reopen=True, updated_by=OWNER))
        kept = await edi.switches(TENANT)
        assert kept is not None and kept.proof_before_claim and kept.updated_by == OWNER

        pricing = pricing_service(session)
        before = await pricing.estimate_share(TENANT, OWNER, contact_id=uuid4(), allowed_cents=9000)
        assert before.result.unknown == "" and before.result.patient_cents == 0
        preview = await switches.preview(TENANT, "deductible_unknown")
        assert [a.record_id for a in preview.affected] == [before.id]
        await switches.set(TENANT, OWNER, "deductible_unknown", True, previewed=1)
        made = await pricing.estimate_share(TENANT, OWNER, contact_id=uuid4(), allowed_cents=9000)
        again = await pricing.estimate(TENANT, made.id)
        assert again.result.unknown == DEDUCTIBLE_UNKNOWN
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        actions = (
            await session.execute(
                text(
                    "SELECT target_id FROM audit_entry WHERE action = 'billing.switches.switched'"
                    " ORDER BY chain_seq"
                )
            )
        ).scalars()
        assert list(actions) == ["proof_before_claim", "deductible_unknown"]


@pytest.mark.isolation
async def test_a_routed_send_is_kept_once_per_key_with_its_attempts(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(TENANT, OWNER, name="Payer one", payer_id="P1")
        await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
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
        orders = order_service(session)
        order = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=added.contact.id), [ItemDraft("A7030", 1)]
        )
        await orders.put_medical(
            TENANT, OWNER, order.id, [LineDraft(order.items[0].id, ("G47.33",))], ""
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        claims = claim_service(session)
        await claims.charge_order(TENANT, order.id, by=OWNER)
        [claim] = await claims.create_claims(TENANT, order.id, by=OWNER)

        store = SqlRouteStore(session)
        key = idempotency_key(claim.id, "portal", None, 1)
        record = RouteRecord(
            id=uuid4(),
            tenant_id=TENANT,
            claim_id=claim.id,
            decided_at=NOW,
            outcome="routed",
            route="portal",
            rule_version=1,
            required_fields=("member_id", "destination"),
            authorization_ref="AUTH-SYN-1",
            idempotency_key=key,
        )
        await store.add_decision(record)
        [kept] = await store.decisions(TENANT, claim.id)
        assert kept.required_fields == ("member_id", "destination")
        assert (kept.authorization_ref, kept.idempotency_key) == ("AUTH-SYN-1", key)

        send = RouteSend(
            id=uuid4(),
            tenant_id=TENANT,
            claim_id=claim.id,
            route_id=record.id,
            route="portal",
            idempotency_key=key,
            how="portal",
            first_at=NOW,
            last_at=NOW,
            required_fields=record.required_fields,
            authorization_ref=record.authorization_ref,
            by_user=OWNER,
        )
        await store.save_send(send)
        first = await store.send_of(TENANT, key)
        assert first is not None
        await store.save_send(
            replace(first, attempts=2, acknowledgement="accepted", acknowledged_at=NOW)
        )
        [again] = await store.sends(TENANT, claim.id)
        assert (again.id, again.attempts, again.retries) == (send.id, 2, 1)
        assert again.acknowledgement == "accepted"
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError, match="billing_claim_route_sends_key"):
            await session.execute(
                text(
                    "INSERT INTO billing_claim_route_sends (id, tenant_id, claim_id, route_id,"
                    " route, idempotency_key, how, first_at, last_at) SELECT gen_random_uuid(),"
                    " tenant_id, claim_id, route_id, route, idempotency_key, how, first_at,"
                    " last_at FROM billing_claim_route_sends"
                )
            )
        await session.rollback()
