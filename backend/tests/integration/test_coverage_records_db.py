# pyright: reportPrivateUsage=false
"""Coverage's policies, eligibility results and authorizations against PostgreSQL: t_0023
renames Intake's authorization tables with their keys, checks and indexes, drops their keys
to Intake's cases and moves the policy and eligibility lists; an authorization sealed
before the move still opens; a case's coverage becomes an eligibility result and a
patient's insurances become policies on the next save; and over HTTP a member may add a
policy and record a payer's decision, as through Intake today. All names and numbers are
invented."""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_intake_db import _fax, _hire
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.wiring import (
    authorization_service,
    eligibility_service,
    policy_service,
)
from connect.composition.intake.wiring import intake_store
from connect.hosts.api.app import create_app
from connect.modules.contacts.domain.people import PatientProfile, Person
from connect.modules.intake.application.patients import PatientRecords
from connect.modules.intake.tests.fakes import World
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 27, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
AUTH = UUID("99999999-9999-4999-8999-999999999991")
LINE = UUID("99999999-9999-4999-8999-999999999992")
CASE = UUID("88888888-8888-4888-8888-888888888881")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
PATIENT = UUID("66666666-6666-4666-8666-666666666661")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0023_renames_the_authorizations_and_moves_the_insurance_lists(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_cov_t0023"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0022")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(text("SET session_replication_role = replica"))
            connection.execute(
                text(
                    "INSERT INTO intake_authorizations (id, tenant_id, case_id, order_id, kind,"
                    " channel, status, created_at, updated_at) VALUES (:id, :tenant, :case,"
                    " :order, 'first', 'portal', 'approved', now(), now())"
                ),
                {"id": AUTH, "tenant": TENANT, "case": CASE, "order": ORDER},
            )
            connection.execute(
                text(
                    "INSERT INTO intake_authorization_log (id, tenant_id, case_id,"
                    " authorization_id, at, channel, action, by_user) VALUES (:id, :tenant,"
                    " :case, :auth, now(), 'phone', 'call', :by)"
                ),
                {"id": LINE, "tenant": TENANT, "case": CASE, "auth": AUTH, "by": OWNER},
            )
            for key in ("gender", "insurance_type", "eligibility_status"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0023")
        with engine.connect() as connection:
            for old in ("intake_authorizations", "intake_authorization_log"):
                assert connection.execute(text(f"SELECT to_regclass('{old}')")).scalar() is None
            auth = connection.execute(
                text("SELECT case_id, source, legacy_id FROM coverage_authorizations")
            ).one()
            assert tuple(auth) == (CASE, "intake", None)
            log = connection.execute(
                text("SELECT source, legacy_id FROM coverage_authorization_log")
            ).one()
            assert tuple(log) == ("person", None)
            names: set[str] = set()
            for table in (
                "coverage_authorizations",
                "coverage_authorization_log",
                "coverage_authorization_lines",
                "coverage_policies",
                "coverage_eligibility_results",
            ):
                names |= set(
                    connection.execute(
                        text(_NAMES), {"table": f"public.{table}", "bare": table}
                    ).scalars()
                )
            assert {
                "coverage_authorizations_pkey",
                "coverage_authorizations_status",
                "coverage_authorizations_linked_to_fkey",
                "coverage_authorizations_case_idx",
                "coverage_authorization_log_pkey",
                "coverage_authorization_log_authorization_id_fkey",
                "coverage_authorization_lines_code",
                "coverage_policies_not_self_pay",
                "coverage_eligibility_results_source",
            } <= names
            assert not any(n.startswith("intake_") for n in names)
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND confrelid = 'intake_cases'::regclass AND conrelid IN"
                    " ('coverage_authorizations'::regclass,"
                    " 'coverage_authorization_log'::regclass)"
                )
            ).all()
            assert keys == []
            owners = dict(connection.execute(text("SELECT key, owner FROM reference_lists")).all())
            assert owners == {
                "gender": "intake",
                "insurance_type": "coverage",
                "eligibility_status": "coverage",
            }
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name IN ('coverage_policies', 'coverage_eligibility_results')"
                    )
                ).scalars()
            )
            assert not any("ssn" in column for column in columns)
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_an_authorization_sealed_before_the_move_still_opens(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        cipher = await field_cipher(session)
        await session.execute(
            text(
                "INSERT INTO coverage_authorizations (id, tenant_id, case_id, order_id, kind,"
                " channel, status, words_sealed, created_at, updated_at) VALUES (:id, :tenant,"
                " :case, :order, 'first', 'portal', 'denied', :words, now(), now())"
            ),
            {
                "id": AUTH,
                "tenant": TENANT,
                "case": CASE,
                "order": ORDER,
                # Sealed as Intake sealed it, bound to the old table.
                "words": cipher.seal(
                    json.dumps({"denial_reason": "Not medically necessary."}),
                    place("intake_authorizations", "words", AUTH),
                ),
            },
        )
        await session.execute(
            text(
                "INSERT INTO coverage_authorization_log (id, tenant_id, case_id,"
                " authorization_id, at, channel, action, note_sealed) VALUES (:id, :tenant,"
                " :case, :auth, now(), 'phone', 'call', :note)"
            ),
            {
                "id": LINE,
                "tenant": TENANT,
                "case": CASE,
                "auth": AUTH,
                "note": cipher.seal(
                    "Spoke twice.", place("intake_authorization_log", "note", LINE)
                ),
            },
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        service = authorization_service(session)
        [auth] = await service.for_case(TENANT, CASE)
        assert (auth.status, auth.denial_reason) == ("denied", "Not medically necessary.")
        [line] = await service.log_for_case(TENANT, CASE)
        assert line.note == "Spoke twice."
        # Saving it again keeps the old binding, so it opens again.
        await service.save(replace(auth, reference="R-2"))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        [auth] = await authorization_service(session).for_case(TENANT, CASE)
        assert (auth.reference, auth.denial_reason) == ("R-2", "Not medically necessary.")
    async with tenant_dbs.session(OTHER) as session:
        assert await authorization_service(session).for_case(OTHER, CASE) == []


@pytest.mark.isolation
async def test_a_case_coverage_and_a_patients_insurances_move_to_coverage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        assert case.coverage is not None and case.coverage.raw
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.coverage is not None and kept.coverage == case.coverage
        rows = (
            await session.execute(
                text(
                    "SELECT id, asked_for_type, asked_for_id, contact_id, details_sealed"
                    " FROM coverage_eligibility_results"
                )
            )
        ).all()
        assert len(rows) == 1
        result_id, asked_type, asked_id, contact_id, sealed = rows[0]
        assert (asked_type, asked_id, contact_id) == ("intake_case", case.id, case.patient_id)
        assert case.coverage.raw.encode()[:20] not in bytes(sealed)
        pointer = (
            await session.execute(
                text("SELECT eligibility_result_id FROM intake_cases WHERE id = :id"),
                {"id": case.id},
            )
        ).scalar_one()
        assert pointer == result_id
        # The case names the result, so a screen reads the payer's answer from coverage.
        assert kept.coverage.result_id == result_id
        # Saved unchanged: no second result. Changed: a new one, the first kept.
        await store.save_case(kept)
        assert len((await eligibility_service(session).page(TENANT))[0]) == 1
        await store.save_case(replace(kept, coverage=replace(kept.coverage, copay_cents=1)))
        assert (await eligibility_service(session).page(TENANT))[1] == 2
        changed = await store.get_case(TENANT, case.id)
        assert changed is not None and changed.coverage is not None
        newest = (
            await session.execute(
                text("SELECT eligibility_result_id FROM intake_cases WHERE id = :id"),
                {"id": case.id},
            )
        ).scalar_one()
        assert newest != result_id and changed.coverage.result_id == newest
        await session.commit()

    # A patient saved before step 6 kept its insurances in the profile.
    async with tenant_dbs.session(TENANT) as session:
        contacts = contact_service(session)
        added = await contacts.add(
            TENANT, OWNER, Person(PATIENT, TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
        )
        assert added.contact is not None
        patient_id = added.contact.id
        old = {
            "kind": "P",
            "policy_number": "ZZT0005678",
            "payer_id": "SHP01",
            "payer_name": "Sample Health Plan",
            "relationship": "S",
            "starts": "2026-01-01",
        }
        await profile_service(session).save(
            PatientProfile(patient_id, TENANT, held={"insurances": [old, {"kind": "SP"}]})
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        patients = _patients(session)
        patient = await patients.get(TENANT, patient_id)
        assert patient is not None
        assert [i.kind for i in patient.details.insurances] == ["P", "SP"]
        assert await policy_service(session).of_contact(TENANT, patient_id) == []
        await patients.save(patient)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        [policy] = await policy_service(session).of_contact(TENANT, patient_id)
        assert (policy.member_id, policy.level) == ("ZZT0005678", "P")
        assert await policy_service(session).with_member(TENANT, "zzt-0005678") == [patient_id]
        sealed = (await session.execute(text("SELECT details_sealed FROM coverage_policies"))).one()
        assert b"ZZT0005678" not in bytes(sealed[0])
        again = await _patients(session).get(TENANT, patient_id)
        assert again is not None and [i.kind for i in again.details.insurances] == ["P", "SP"]
    async with tenant_dbs.session(OTHER) as session:
        assert (await policy_service(session).page(OTHER))[1] == 0
        assert (await eligibility_service(session).page(OTHER))[1] == 0


def _patients(session: AsyncSession) -> PatientRecords:
    return PatientRecords(
        contact_service(session), profile_service(session), policy_service(session)
    )


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/coverage{path}", json=body, headers=headers
        )


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_a_member_adds_a_policy_and_records_a_decision_but_not_a_payer(rig: Rig) -> None:
    contact = rig.client.request(
        "POST",
        f"/api/v1/tenants/{TENANT}/contacts",
        json={"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"},
        headers={
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(MEMBER),
            "x-connect-dev-email": "member@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        },
    )
    assert contact.status_code == 200, contact.text
    person = contact.json()["contact"]["id"]
    payer = {"payer_id": "SHP01", "name": "Sample Health Plan"}
    assert rig.call(MEMBER, "POST", "/payers", payer).status_code == 403
    assert rig.call(OWNER, "POST", "/payers", payer).status_code == 200
    policy = rig.call(
        MEMBER,
        "POST",
        "/policies",
        {"contact_id": person, "level": "P", "payer_id": "SHP01", "member_id": "ZZT0001234"},
    )
    assert policy.status_code == 200, policy.text
    assert rig.call(MEMBER, "GET", f"/policies?contact_id={person}").json()["total"] == 1
    auth = rig.call(
        MEMBER,
        "POST",
        "/authorizations",
        {"order_id": str(ORDER), "payer_id": "SHP01", "lines": [{"hcpcs": "E0601"}]},
    )
    assert auth.status_code == 200, auth.text
    auth_id = auth.json()["authorization"]["id"]
    decided = rig.call(
        MEMBER,
        "POST",
        f"/authorizations/{auth_id}/status",
        {"status": "denied", "reason": "Not medically necessary."},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["authorization"]["appeal_by"]
    assert "legacy_id" not in decided.json()["authorization"]
    # The old PAR screen's working details: kept sealed with the payer's words.
    described = rig.call(
        MEMBER,
        "PUT",
        f"/authorizations/{auth_id}",
        {
            "number": "",
            "assignee_id": str(MEMBER),
            "services": "CPAP",
            "authorized_by": "Sam at the plan",
            "comments": "Appeal with the sleep study.",
        },
    )
    assert described.status_code == 200, described.text
    again = rig.call(MEMBER, "GET", f"/authorizations/{auth_id}").json()
    assert again["authorization"]["assignee_id"] == str(MEMBER)
    assert again["authorization"]["services"] == "CPAP"
    assert again["authorization"]["authorized_by"] == "Sam at the plan"
    assert again["comments"] == "Appeal with the sleep study."
    assert again["denial_reason"] == "Not medically necessary."


def _person(rig: Rig) -> str:
    contact = rig.client.request(
        "POST",
        f"/api/v1/tenants/{TENANT}/contacts",
        json={"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"},
        headers={
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(OWNER),
            "x-connect-dev-email": "owner@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        },
    )
    assert contact.status_code == 200, contact.text
    return contact.json()["contact"]["id"]


@pytest.mark.isolation
def test_payer_fields_member_ids_benefit_order_and_the_expiry_list(rig: Rig) -> None:
    branch, elsewhere = str(uuid4()), str(uuid4())
    payer = {
        "payer_id": "SHP01",
        "name": "Sample Health Plan",
        "branch_ids": [branch],
        "route_ids": {"claims": "SHPCLM"},
        "eligibility_identity": {"npi": "1234567893"},
        "member_id_formats": ["ZZT#######"],
    }
    saved = rig.call(OWNER, "POST", "/payers", payer)
    assert saved.status_code == 200, saved.text
    assert (
        rig.call(
            OWNER,
            "POST",
            "/payers",
            {"payer_id": "MCR01", "name": "Sample Medicare", "medicare": True},
        ).status_code
        == 200
    )
    kept = rig.call(OWNER, "GET", "/payers/SHP01").json()
    assert kept["route_ids"]["claims"] == "SHPCLM" and kept["branch_ids"] == [branch]
    assert kept["eligibility_identity"]["npi"] == "1234567893"
    there = rig.call(OWNER, "GET", f"/payers?branch_id={elsewhere}").json()
    assert [p["payer_id"] for p in there["payers"]] == ["MCR01"]

    person = _person(rig)
    check = rig.call(
        OWNER, "POST", "/policies/number-check", {"payer_id": "MCR01", "member_id": "123456789A"}
    )
    assert check.status_code == 200 and "old Medicare number" in check.json()["problems"][0]
    secondary = {
        "contact_id": person,
        "level": "S",
        "payer_id": "MCR01",
        "member_id": "1EG4TE5MK73",
    }
    refused = rig.call(OWNER, "POST", "/policies", secondary)
    assert refused.status_code == 400 and "needs a primary" in refused.text
    wrong = rig.call(
        OWNER,
        "POST",
        "/policies",
        {"contact_id": person, "level": "P", "payer_id": "SHP01", "member_id": "12"},
    )
    assert wrong.status_code == 400 and "looks like ZZT#######" in wrong.text
    ends = (date.today() + timedelta(days=10)).isoformat()
    primary = rig.call(
        OWNER,
        "POST",
        "/policies",
        {
            "contact_id": person,
            "level": "P",
            "payer_id": "SHP01",
            "member_id": "ZZT0001234",
            "ends": ends,
        },
    )
    assert primary.status_code == 200, primary.text
    assert rig.call(OWNER, "POST", "/policies", secondary).status_code == 200
    soon = rig.call(OWNER, "GET", "/policies/ending?days=30").json()
    assert [p["member_id"] for p in soon["policies"]] == ["ZZT0001234"] and soon["days"] == 30
    assert rig.call(OWNER, "GET", "/policies/ending?days=0").status_code == 400


@pytest.mark.isolation
def test_one_authorization_on_several_orders_with_units_by_period(
    rig: Rig, tenant_dbs: TenantDatabases
) -> None:
    assert (
        rig.call(
            OWNER, "POST", "/payers", {"payer_id": "SHP01", "name": "Sample Health Plan"}
        ).status_code
        == 200
    )
    later = str(uuid4())
    today = date.today()
    auth = rig.call(
        OWNER,
        "POST",
        "/authorizations",
        {
            "order_id": str(ORDER),
            "payer_id": "SHP01",
            "lines": [
                {"hcpcs": "A7030", "units_approved": 12, "period": "month", "units_per_period": 1}
            ],
        },
    )
    assert auth.status_code == 200, auth.text
    auth_id = auth.json()["authorization"]["id"]
    approved = rig.call(
        OWNER,
        "POST",
        f"/authorizations/{auth_id}/status",
        {
            "status": "approved",
            "number": "A-1",
            "starts": (today - timedelta(days=60)).isoformat(),
            "ends": (today + timedelta(days=300)).isoformat(),
        },
    )
    assert approved.status_code == 200, approved.text
    linked = rig.call(
        OWNER, "POST", f"/authorizations/{auth_id}/carry-forward", {"order_id": later}
    )
    assert linked.status_code == 200, linked.text
    assert [o["how"] for o in linked.json()["orders"]] == ["carried"]
    used = rig.call(
        OWNER,
        "POST",
        f"/authorizations/{auth_id}/units",
        {"hcpcs": "A7030", "units": 1, "order_id": later, "service_date": today.isoformat()},
    )
    assert used.status_code == 200, used.text
    again = rig.call(
        OWNER,
        "POST",
        f"/authorizations/{auth_id}/units",
        {"hcpcs": "A7030", "units": 1, "order_id": str(ORDER), "service_date": today.isoformat()},
    )
    assert again.status_code == 409 and "remain for this month" in again.text
    body = used.json()
    assert body["lines"][0]["units_used"] == 1
    assert body["usage"][0]["by_order"] == [{"order_id": later, "units": 1}]
    assert (
        rig.call(OWNER, "POST", f"/authorizations/{auth_id}/orders/{later}/unlink").status_code
        == 409
    )
    listed = rig.call(OWNER, "GET", f"/authorizations?order_id={later}").json()
    assert [a["id"] for a in listed["authorizations"]] == [auth_id]
    said = rig.call(
        OWNER,
        "POST",
        f"/authorizations/{auth_id}/communications",
        {
            "channel": "email",
            "action": "sent",
            "at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            "what": "Clinical notes",
            "note": "Sent to the review desk.",
        },
    )
    assert said.status_code == 200, said.text
    line = next(item for item in said.json()["log"] if item["channel"] == "email")
    assert (line["action"], line["note"]) == ("sent", "Sent to the review desk.")
    setup = rig.call(OWNER, "GET", f"/setup-check?order_id={later}&day={today.isoformat()}")
    assert setup.json()["ok"] is True
    early = (today - timedelta(days=90)).isoformat()
    assert (
        rig.call(OWNER, "GET", f"/setup-check?order_id={later}&day={early}").json()["ok"] is False
    )
    # The usage record is kept: never changed or removed.
    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with (
            pytest.raises(Exception, match="never changed or removed"),
            engine.begin() as connection,
        ):
            connection.execute(text("DELETE FROM coverage_authorization_usage"))
    finally:
        engine.dispose()
