# pyright: reportPrivateUsage=false
"""A card on file against PostgreSQL (decision P22, changed 30 November 2026): a payment plan
set up with the local fake provider, the first payment charged and recorded once, the
token alone kept; the database refuses a card number as a token, a later charge without an
agreement, a changed agreement, and any change to a try at a charge; with no Intake
employee nothing charges; the patient's own stop (P31) keeps the agreement's words. All names
are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import BillingCardRules, payment_services
from connect.integrations.payments.fake import FakePayments
from connect.modules.billing.application.card_on_file import CardOnFileService
from connect.modules.billing.domain.card_on_file import AgreementIn, wording_version
from connect.modules.billing.domain.payments import INTAKE_CASE
from connect.modules.billing.infrastructure.card_repository import SqlCardStore
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
LOCAL = Settings(env="local", auth_dev_bypass=False)
WORDS = "I agree to three payments on the card I save. Synthetic wording."


class Allowed:
    async def may_charge(self, tenant_id: UUID) -> bool:
        return True

    async def sender(self, tenant_id: UUID) -> tuple[str, str]:
        return ("Synthetic DME", "")


@pytest.mark.isolation
async def test_a_plan_on_a_saved_card_is_kept_whole(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    contact, case = uuid4(), uuid4()
    provider = FakePayments()
    async with tenant_dbs.session(TENANT) as session:
        # With no Intake employee (so no autonomy), nothing charges.
        assert await BillingCardRules(session).may_charge(TENANT) is False
        cards = CardOnFileService(
            SqlCardStore(session),
            payment_services(LOCAL)(session),
            SqlClaimStore(session),
            cards=provider,
            provider_name="fake",
            rules=Allowed(),
            now=lambda: NOW,
        )
        started = await cards.start(
            TENANT,
            contact_id=contact,
            record_type=INTAKE_CASE,
            record_id=case,
            order_id=None,
            choice="plan",
            keep_card=False,
            total_cents=24001,
            count=3,
            rental_month_cents=0,
            agreements=[
                AgreementIn(
                    "plan", WORDS, wording_version(WORDS), "Testa Exampleson", "198.51.100.7"
                )
            ],
            description="Synthetic DME",
            return_url="",
        )
        assert started.arrangement.status == "waiting_card"
        view = await cards.settle(TENANT, INTAKE_CASE, case)
        assert view is not None and view.card is not None
        assert [(c.amount_cents, c.status) for c in view.charges] == [
            (8000, "paid"),
            (8000, "scheduled"),
            (8001, "scheduled"),
        ]
        again = await cards.settle(TENANT, INTAKE_CASE, case)
        assert again is not None and len(again.charges) == 3
        overview = await cards.overview(TENANT, contact)
        assert [a.outcome for a in overview.attempts] == ["approved"]
        assert [a.name for a in overview.agreements] == ["Testa Exampleson"]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        tokens = (await session.execute(text("SELECT token, last4 FROM billing_saved_cards"))).all()
        assert [(t.startswith("FAKE-TOKEN-"), last4) for t, last4 in tokens] == [(True, "4242")]
        paid = (await session.execute(text("SELECT count(*) FROM billing_payments"))).scalar()
        assert paid == 1
        for statement, error, match in (
            (
                "UPDATE billing_saved_cards SET token = '4111111111111111'",
                IntegrityError,
                "billing_saved_cards_token",
            ),
            (
                "UPDATE billing_card_arrangements SET charge_agreement_id = NULL",
                IntegrityError,
                "billing_card_arrangements_agreed",
            ),
            (
                "UPDATE billing_payment_agreements SET text = 'Other words'",
                DBAPIError,
                "kept as accepted",
            ),
            ("DELETE FROM billing_payment_agreements", DBAPIError, "kept as accepted"),
            ("UPDATE billing_card_charge_attempts SET outcome = 'declined'", DBAPIError, "cannot"),
            ("DELETE FROM billing_card_charge_attempts", DBAPIError, "cannot"),
        ):
            with pytest.raises(error, match=match):
                await session.execute(text(statement))
            await session.rollback()
        # Withdrawing the agreement is the one change allowed.
        await session.execute(text("UPDATE billing_payment_agreements SET revoked_at = now()"))
        await session.commit()


@pytest.mark.isolation
async def test_the_patient_stops_a_plan_on_real_tables(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Decision P31: the stop keeps the agreement's words and sets only its withdrawal
    time, cancels the charges still to come, and removes the unused card at the provider."""
    _tenants(admin_engine, tenant_dbs)
    contact, case = uuid4(), uuid4()
    provider = FakePayments()
    async with tenant_dbs.session(TENANT) as session:
        cards = CardOnFileService(
            SqlCardStore(session),
            payment_services(LOCAL)(session),
            SqlClaimStore(session),
            cards=provider,
            provider_name="fake",
            rules=Allowed(),
            now=lambda: NOW,
        )
        await cards.start(
            TENANT,
            contact_id=contact,
            record_type=INTAKE_CASE,
            record_id=case,
            order_id=None,
            choice="plan",
            keep_card=False,
            total_cents=24001,
            count=3,
            rental_month_cents=0,
            agreements=[
                AgreementIn(
                    "plan", WORDS, wording_version(WORDS), "Testa Exampleson", "198.51.100.7"
                )
            ],
            description="Synthetic DME",
            return_url="",
        )
        await cards.settle(TENANT, INTAKE_CASE, case)
        view = await cards.stop_by_patient(TENANT, INTAKE_CASE, case)
        assert view.arrangement.stop_reason == "Stopped by the patient"
        assert [c.status for c in view.charges] == ["paid", "cancelled", "cancelled"]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text("SELECT text, name, revoked_at FROM billing_payment_agreements")
            )
        ).one()
        assert (row.text, row.name) == (WORDS, "Testa Exampleson") and row.revoked_at is not None
        status = (await session.execute(text("SELECT status FROM billing_saved_cards"))).scalar()
        assert status == "removed" and len(provider.deleted) == 1
        stopped = (
            await session.execute(text("SELECT status, stop_reason FROM billing_card_arrangements"))
        ).one()
        assert tuple(stopped) == ("stopped", "Stopped by the patient")
