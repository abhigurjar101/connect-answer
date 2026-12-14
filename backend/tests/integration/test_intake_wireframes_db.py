# pyright: reportPrivateUsage=false
"""The wireframe follow-ups against PostgreSQL (t_0055): a prior authorization's log line
keeps the portal, the units asked for, the document kinds and a call back day; a payer
keeps the states it covers and the letters its member IDs start with. Synthetic data."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.coverage.wiring import authorization_service, payer_service
from connect.modules.coverage.domain.authorizations import AuthLogLine, Authorization
from connect.modules.coverage.domain.payers import Payer, match_payers
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


async def test_log_details_and_payer_signals_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    case_id, auth_id = uuid4(), uuid4()
    async with tenant_dbs.session(TENANT) as session:
        payers = payer_service(session)
        await payers.add(
            TENANT,
            Payer(
                "BCBS1",
                "Blue Advantage HMO",
                states=("tx", "OK"),
                member_prefixes=("xqb",),
            ),
        )
        auths = authorization_service(session)
        await auths.save(
            Authorization(
                id=auth_id,
                tenant_id=TENANT,
                case_id=case_id,
                order_id=uuid4(),
                kind="first",
                payer_id="BCBS1",
                payer_name="Blue Advantage HMO",
                channel="portal",
                status="drafted",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await auths.add_log(
            AuthLogLine(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case_id,
                authorization_id=auth_id,
                at=NOW,
                channel="portal",
                action="recorded",
                result="Submitted by a person, by portal on Availity.",
                by=OWNER,
                portal="Availity",
                units_requested="1 unit, 13 months",
                documents=("prescription", "study"),
            )
        )
        await auths.add_log(
            AuthLogLine(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case_id,
                authorization_id=auth_id,
                at=NOW.replace(hour=16),
                channel="phone",
                action="call",
                result="Pending at the payer. Call back on 2026-12-03.",
                contact="Rep Example",
                by=OWNER,
                callback_on="2026-12-03",
            )
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        [payer] = await payer_service(session).all(TENANT)
        assert (payer.states, payer.member_prefixes) == (("TX", "OK"), ("XQB",))
        [guess] = match_payers("Blue Advantage HMO", [payer], state="TX", member_id="XQB1")
        assert guess.reasons == ("name", "state", "member ID prefix XQB")
        call, submitted = await authorization_service(session).log_for_case(TENANT, case_id)
        assert (submitted.portal, submitted.units_requested, submitted.documents) == (
            "Availity",
            "1 unit, 13 months",
            ("prescription", "study"),
        )
        assert submitted.callback_on == "" and submitted.by == OWNER
        assert (call.callback_on, call.portal, call.documents) == ("2026-12-03", "", ())

    async with tenant_dbs.session(TENANT, admin=True) as session:
        # A line kept before t_0055 has empty details and still reads.
        await session.execute(
            text(
                "INSERT INTO coverage_authorization_log (id, tenant_id, case_id,"
                " authorization_id, at, channel, action, result) VALUES (:id, :t, :c, :a,"
                " now(), 'portal', 'checked', 'Portal check: Pending.')"
            ),
            {"id": uuid4(), "t": TENANT, "c": case_id, "a": auth_id},
        )
        defaults = (
            await session.execute(
                text(
                    "SELECT details::text, (SELECT states::text FROM coverage_payers LIMIT 1)"
                    " FROM coverage_authorization_log WHERE action = 'checked'"
                )
            )
        ).one()
        assert defaults[0] == "{}"
        assert defaults[1] == '["TX", "OK"]'
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        lines = await authorization_service(session).log_for_case(TENANT, case_id)
        checked = next(line for line in lines if line.action == "checked")
        assert (checked.portal, checked.documents, checked.callback_on) == ("", (), "")
