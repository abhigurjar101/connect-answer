# pyright: reportPrivateUsage=false
"""Working claims and statements against PostgreSQL: holds stop a claim and the database
keeps one open hold of a kind; notes, comments and the work list with its buckets read
from the ledger; a CMS-1500 print is kept as a PDF document with its history; a balance
moved to the patient sums to zero; a credit on account is applied to a later charge; a
facility is billed and paid with ledger rows; a statement cycle prepares its run once a
day; the database refuses the same person deciding a write-off batch and any change to a
comment, a print or a provider-level adjustment. All names are invented."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import (
    claim_service,
    payment_services,
    pricing_service,
    statement_services,
    work_services,
)
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.orders.wiring import delivery_service, order_lists, order_service
from connect.composition.workflows.wiring import order_status_flow
from connect.modules.billing.application.merges import FollowContactMerges as BillingFollow
from connect.modules.billing.domain.claim_work import Assignment, WorkFilter
from connect.modules.billing.domain.claims import balance
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.billing.infrastructure.work_repository import SqlClaimWorkStore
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
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
SECOND = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
LOCAL = Settings(env="local", auth_dev_bypass=False)


async def _priced(session: Any) -> None:
    pricing = pricing_service(session)
    schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
    await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])


async def _insured_claim(session: Any) -> tuple[UUID, UUID]:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    contact_id = added.contact.id
    await policy_service(session).add(
        TENANT,
        OWNER,
        Policy(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=contact_id,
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
        TENANT, OWNER, OrderDraft(contact_id=contact_id), [ItemDraft("A7030", 1)]
    )
    await orders.put_medical(
        TENANT, OWNER, order.id, [LineDraft(order.items[0].id, ("G47.33",))], ""
    )
    await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
    claims = claim_service(session)
    await claims.charge_order(TENANT, order.id, by=OWNER)
    [claim] = await claims.create_claims(TENANT, order.id, by=OWNER)
    return claim.id, contact_id


async def _self_pay_charge(session: Any, contact_id: UUID) -> UUID:
    orders = OrderService(
        SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
    )
    order = await orders.add(
        TENANT, OWNER, OrderDraft(contact_id=contact_id, self_pay=True), [ItemDraft("A7030", 1)]
    )
    await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
    run = await claim_service(session).charge_order(TENANT, order.id, by=OWNER)
    return run.made[0].id


@pytest.mark.isolation
async def test_holds_notes_the_work_list_and_prints_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _priced(session)
        claim_id, _contact = await _insured_claim(session)
        work = work_services(LOCAL)(session)
        hold = await work.place_hold(TENANT, OWNER, claim_id, "manual", reason="Check the notes")
        with pytest.raises(ConflictError):
            await work.place_hold(TENANT, OWNER, claim_id, "manual", reason="Again")
        note = await work.add_note(
            TENANT, OWNER, claim_id, text="Call the payer", follow_up_on=date(2099, 1, 1)
        )
        await work.comment(TENANT, SECOND, note.id, text="Left a message")
        store = SqlClaimWorkStore(session)
        await store.assign(Assignment(claim_id, TENANT, SECOND, NOW, OWNER))
        rows, total = await work.work_list(TENANT, WorkFilter(bucket="held"))
        assert total == 1 and rows[0].holds == ("manual",) and rows[0].balance_cents == 4000
        assert rows[0].assigned_to == SECOND and rows[0].follow_up_on == date(2099, 1, 1)
        buckets = {b.bucket: (b.count, b.amount_cents) for b in await work.buckets(TENANT)}
        assert buckets["held"] == (1, 4000) and buckets["draft"] == (1, 4000)
        assert buckets["unassigned"] == (0, 0) and buckets["follow_up"] == (0, 0)
        mine = await work.buckets(TENANT, assigned_to=OWNER)
        assert all(b.count == 0 for b in mine)
        await work.release_hold(TENANT, OWNER, hold.id, reason="Checked")
        printed = await work.print_claim(TENANT, OWNER, claim_id, data_only=False)
        assert printed.number == 1 and printed.document_id is not None
        overview = await work.overview(TENANT, claim_id)
        assert overview.notes[0].comments[0].text == "Left a message"
        assert not overview.holds[0].active and overview.prints[0].form == "cms1500"
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        kind = (
            await session.execute(
                text("SELECT owner_type, content_type FROM documents_files WHERE id = :id"),
                {"id": printed.document_id},
            )
        ).one()
        assert tuple(kind) == ("billing_claim", "application/pdf")
        for statement in (
            "UPDATE billing_claim_note_comments SET text = 'x'",
            "DELETE FROM billing_claim_prints",
        ):
            with pytest.raises(DBAPIError, match="cannot be changed"):
                await session.execute(text(statement))
            await session.rollback()
        with pytest.raises(IntegrityError, match="billing_claim_holds_until"):
            await session.execute(
                text(
                    "INSERT INTO billing_claim_holds (id, tenant_id, claim_id, kind, placed_at)"
                    " SELECT gen_random_uuid(), tenant_id, id, 'span_date', now()"
                    " FROM billing_claims"
                )
            )
        await session.rollback()


@pytest.mark.isolation
async def test_balances_move_credit_applies_and_a_facility_pays(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _priced(session)
        claim_id, contact_id = await _insured_claim(session)
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        # Sent on paper: the fixture has no ordering doctor for the scrubber.
        await session.execute(text("UPDATE billing_claims SET status = 'submitted'"))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        claims = claim_service(session)
        work = work_services(LOCAL)(session)
        view = await work.transfer(TENANT, OWNER, claim_id, "to_patient", 1500, reason="Deductible")
        assert view.balance_cents == 2500
        rows = await claims.ledger(TENANT, contact_id=contact_id)
        assert balance(r for r in rows if r.kind == "transfer") == 0
        assert balance(r for r in rows if r.party == "patient") == 1500
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        payer = uuid4()
        await _self_pay_charge(session, payer)
        accounts = payment_services(LOCAL)(session)
        await accounts.record_manual(
            TENANT, OWNER, contact_id=payer, amount_cents=9000, method="check", reference="C1"
        )
        statements = statement_services(LOCAL)(session)
        await statements.apply_credit(TENANT, OWNER, payer)
        await _self_pay_charge(session, payer)
        assert await statements.apply_credit(TENANT, OWNER, payer) == 4000
        rows = await claim_service(session).ledger(TENANT, contact_id=payer)
        assert balance(r for r in rows if r.party == "patient") == -1000
        assert balance(r for r in rows if r.kind == "credit_applied") == 0
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        facility_id = uuid4()
        await session.execute(
            text(
                "INSERT INTO directory_places (id, tenant_id, name, source, created_at,"
                " updated_at) VALUES (:id, :tenant, 'Example Care Home', 'person', now(), now())"
            ),
            {"id": facility_id, "tenant": TENANT},
        )
        resident = uuid4()
        charge_id = await _self_pay_charge(session, resident)
        statements = statement_services(LOCAL)(session)
        made = await statements.create_facility_invoice(
            TENANT, OWNER, facility_id=facility_id, charge_ids=[charge_id]
        )
        assert made.invoice.total_cents == 4000
        paid = await statements.record_facility_payment(
            TENANT,
            OWNER,
            made.invoice.id,
            amount_cents=4000,
            reference="FAC-CHK-1",
            received_on=NOW.date(),
        )
        assert paid.invoice.status == "paid"
        rows = await claim_service(session).ledger(TENANT, contact_id=resident)
        assert balance(r for r in rows if r.party == "facility") == 0
        assert balance(r for r in rows if r.party == "patient") == 0
        await session.commit()


@pytest.mark.isolation
async def test_a_cycle_runs_once_a_day_and_two_people_decide_a_write_off(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _priced(session)
        contact_id = uuid4()
        charge_id = await _self_pay_charge(session, contact_id)
        statements = statement_services(LOCAL)(session)
        cycle = await statements.save_cycle(
            TENANT,
            OWNER,
            cycle_id=None,
            name="Monthly",
            day_of_month=1,
            minimum_cents=100,
            max_statements=0,
            due_in_days=30,
            message="Thank you.",
            disclaimer="Sample disclaimer.",
            active=True,
        )
        run = await statements.prepare_run(TENANT, OWNER, cycle.id)
        assert run.run.statements == 1 and run.details[0].aging.total_cents == 4000
        again = await statements.prepare_run(TENANT, OWNER, cycle.id)
        assert again.run.id == run.run.id
        work = work_services(LOCAL)(session)
        found = await work.write_off_candidates(TENANT, max_cents=5000, older_than_days=0)
        assert [c.charge_id for c in found] == [charge_id]
        batch = await work.propose_write_offs(TENANT, OWNER, items=found, reason="Small")
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError, match="billing_writeoff_batches_two_people"):
            await session.execute(
                text(
                    "UPDATE billing_writeoff_batches SET status = 'approved', decided_at = now(),"
                    " decided_by = proposed_by"
                )
            )
        await session.rollback()
        with pytest.raises(IntegrityError, match="billing_statement_runs_once"):
            await session.execute(
                text(
                    "INSERT INTO billing_statement_runs (id, tenant_id, cycle_id, run_on, status,"
                    " created_at) SELECT gen_random_uuid(), tenant_id, cycle_id, run_on,"
                    " 'prepared', now() FROM billing_statement_runs"
                )
            )
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        work = work_services(LOCAL)(session)
        decided = await work.decide_write_offs(TENANT, SECOND, batch.id, approve=True)
        assert decided.posted_cents == 4000
        rows = await claim_service(session).ledger(TENANT, contact_id=contact_id)
        assert balance(r for r in rows if r.party == "patient") == 0
        await session.commit()


_MERGE_ROWS = (
    "INSERT INTO billing_writeoff_batches (id, tenant_id, number, status, reason,"
    " proposed_at, proposed_by) VALUES (:batch, :t, 'WO-T1', 'proposed', 'Small',"
    " now(), gen_random_uuid())",
    "INSERT INTO billing_writeoff_items (id, tenant_id, batch_id, number, contact_id,"
    " claim_id, amount_cents) VALUES (:item, :t, :batch, 1, :c, :claim, 100)",
    "INSERT INTO billing_patient_invoices (id, tenant_id, number, contact_id, kind,"
    " issued_on, due_on, total_cents, status, created_at) VALUES (:invoice, :t,"
    " 'ST-T1', :c, 'statement', '2026-12-01', '2026-12-31', 100, 'open', now())",
    "INSERT INTO billing_statement_details (invoice_id, tenant_id, contact_id, aging,"
    " sequence) VALUES (:invoice, :t, :c, '{100,0,0,0,0}', 1)",
    "INSERT INTO billing_statement_prints (id, tenant_id, invoice_id, contact_id,"
    " printed_at) VALUES (:print, :t, :invoice, :c, now())",
    "INSERT INTO billing_facility_invoices (id, tenant_id, number, facility_id,"
    " facility_name, issued_on, due_on, status, created_at) VALUES (:facility, :t,"
    " 'FI-T1', gen_random_uuid(), 'Example Care Home', '2026-12-01', '2026-12-31',"
    " 'open', now())",
    "INSERT INTO billing_facility_invoice_lines (invoice_id, number, tenant_id,"
    " charge_id, contact_id, description, amount_cents, from_party) VALUES (:facility,"
    " 1, :t, :charge, :c, 'Supplies', 100, 'patient')",
    "INSERT INTO billing_balance_reminders (id, tenant_id, invoice_id, contact_id, day,"
    " status, sent_at, owed_cents) VALUES (:remind, :t, :invoice, :c, 30, 'sent',"
    " now(), 100)",
)

_MERGE_TABLES = (
    "billing_writeoff_items",
    "billing_statement_details",
    "billing_statement_prints",
    "billing_facility_invoice_lines",
    "billing_balance_reminders",
    "billing_claims",
    "billing_charges",
)


@pytest.mark.isolation
async def test_a_merge_moves_the_claim_work_and_statement_rows_to_the_kept_contact(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Merging two contacts repoints the merged one's write-off items, statement details
    and prints, facility invoice lines and balance reminders, with its claims and
    charges."""
    _tenants(admin_engine, tenant_dbs)
    kept = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        await _priced(session)
        claim_id, merged = await _insured_claim(session)
        charge_id = await session.scalar(
            text("SELECT id FROM billing_charges WHERE contact_id = :c LIMIT 1"), {"c": merged}
        )
        await session.commit()
    names = ("batch", "item", "invoice", "print", "facility", "remind")
    values: dict[str, Any] = {name: uuid4() for name in names}
    values |= {"t": TENANT, "c": merged, "claim": claim_id, "charge": charge_id}
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for statement in _MERGE_ROWS:
            await session.execute(text(statement), values)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        await BillingFollow(SqlClaimStore(session)).contact_merged(TENANT, kept, merged)
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for table in _MERGE_TABLES:
            counts = [
                await session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE contact_id = :c"), {"c": who}
                )
                for who in (merged, kept)
            ]
            assert counts[0] == 0, table
            assert counts[1], table
