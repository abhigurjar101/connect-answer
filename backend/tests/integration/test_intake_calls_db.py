# pyright: reportPrivateUsage=false
"""Intake's Voice AI calls against PostgreSQL (t_0052): a call and its settings read back,
the transcript, the number and the values are sealed, the daily count works, and the checks
on purpose and state hold. Synthetic data."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.modules.intake.domain.calls import (
    CallResult,
    CallSettings,
    Checked,
    Turn,
    VoiceCall,
    number_key,
)
from connect.modules.intake.infrastructure.call_repository import SqlCalls
from connect.modules.intake.tests.fakes import NOW, USER
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


async def test_calls_keep_the_transcript_and_number_sealed_and_count_by_day(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    case_id = uuid4()
    key = number_key(TENANT, "5550100142")
    call = VoiceCall(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case_id,
        purpose="patient_schedule",
        state="answered",
        attempt=1,
        to_label="Patient ***-***-0142",
        number_key=key,
        script_version="patient_schedule.v1",
        created_at=NOW,
        updated_at=NOW,
        review="open",
        placed_at=NOW,
        ended_at=NOW + timedelta(minutes=3),
        provider_call_id="sim-call-1",
        requested_by=USER,
        outcome="Answered. Some values are not proven.",
        to_number="+15550100142",
        turns=(Turn("callee", "This is Testa Sampleton, born 03/04/1957."),),
        recording="sim-recording-1",
        result=CallResult(
            (
                Checked(
                    "spoken_name",
                    "Name said",
                    "Testa Sampleton",
                    "This is Testa Sampleton, born 03/04/1957.",
                    True,
                ),
            ),
            ("Time chosen: not found in the call.",),
        ),
    )
    async with tenant_dbs.session(TENANT) as session:
        calls = SqlCalls(session)
        await calls.add(call)
        await calls.save_settings(TENANT, CallSettings(payer_benefits=True, per_day=3), USER)
        await session.commit()

        found = await calls.get(TENANT, call.id)
        assert found is not None
        assert found.turns == call.turns and found.to_number == "+15550100142"
        assert found.result == call.result and found.recording == "sim-recording-1"
        assert [c.id for c in await calls.for_case(TENANT, case_id)] == [call.id]
        assert await calls.active(TENANT) == []
        assert await calls.placed_since(TENANT, "patient_schedule", key, NOW - timedelta(1)) == 1
        assert await calls.placed_since(TENANT, "payer_benefits", key, NOW - timedelta(1)) == 0
        settings = await calls.settings(TENANT)
        assert settings.payer_benefits and settings.per_day == 3 and not settings.patient_schedule

        await calls.save(replace(call, review="discarded"))
        await session.commit()
        again = await calls.get(TENANT, call.id)
        assert again is not None and again.review == "discarded"

        raw = (
            await session.execute(
                text("SELECT sealed, to_label FROM intake_calls WHERE id = :i"), {"i": call.id}
            )
        ).one()
        assert b"Sampleton" not in bytes(raw[0]) and b"5550100142" not in bytes(raw[0])
        assert raw[1] == "Patient ***-***-0142"

        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO intake_calls (id, tenant_id, case_id, purpose, state, attempt,"
                    " number_key, script_version, created_at, updated_at) VALUES (:i, :t, :c,"
                    " 'sales_pitch', 'queued', 1, 'k', 'v1', now(), now())"
                ),
                {"i": uuid4(), "t": TENANT, "c": case_id},
            )
        await session.rollback()


async def test_a_patients_delivered_orders_are_read_for_the_supplier_call_rule(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from connect.composition.intake.stock import IntakeDeliveries
    from connect.composition.orders.wiring import delivery_service, order_lists
    from connect.composition.workflows.wiring import order_status_flow
    from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
    from connect.modules.orders.infrastructure.repository import SqlOrderStore

    _tenants(admin_engine, tenant_dbs)
    patient = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        orders = OrderService(
            SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
        )
        delivered = await orders.add(
            TENANT, USER, OrderDraft(contact_id=patient), [ItemDraft("E0601", 1)]
        )
        await orders.add(TENANT, USER, OrderDraft(contact_id=patient), [ItemDraft("A7030", 1)])
        self_pay = await orders.add(
            TENANT, USER, OrderDraft(contact_id=patient, self_pay=True), [ItemDraft("A7030", 1)]
        )
        other = await orders.add(
            TENANT, USER, OrderDraft(contact_id=uuid4()), [ItemDraft("E0601", 1)]
        )
        for order in (delivered, self_pay, other):
            await delivery_service(session).deliver(TENANT, order.id, by=USER, method="pickup")
        await session.commit()
        found = await IntakeDeliveries(session).delivered(TENANT, patient)
        # Only the patient's delivered order that is not self pay, with when it was delivered.
        assert [d.order_id for d in found] == [delivered.id]
        assert found[0].at is not None
