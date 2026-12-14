# pyright: reportPrivateUsage=false
"""Contacts against PostgreSQL: t_0022 renames Intake's patients with their key and index,
moves the member id fingerprint to the profiles and drops the keys from Intake's tables; a
patient sealed before the move still opens, keeps its medical part and moves it to the
profile on its next save; a merge repoints Intake's own records in the same transaction;
and over HTTP a member may look and change but only an administrator may merge. All names
and numbers are invented."""

import json
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.intake.wiring import intake_store
from connect.hosts.api.app import create_app
from connect.modules.contacts.domain.people import Person
from connect.modules.intake.application.patients import PatientRecords
from connect.modules.intake.domain.orders import PatientDetails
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

NOW = datetime(2026, 11, 26, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
PATIENT = UUID("66666666-6666-4666-8666-666666666661")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0022_renames_the_patients_and_moves_the_member_fingerprint(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_con_t0022"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0021")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_patients (id, tenant_id, details_sealed, first_hash,"
                    " last_hash, dob_hash, member_hash, consent_text, created_at, updated_at)"
                    " VALUES (:id, :tenant, 'x', 'f', 'l', 'd', 'm', true, now(), now())"
                ),
                {"id": PATIENT, "tenant": TENANT},
            )
        migrations.upgrade("tenant", url, "t_0022")
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT to_regclass('intake_patients')")).scalar() is None
            )
            person = connection.execute(
                text(
                    "SELECT consent_text, consent_call, do_not_contact, active, source,"
                    " legacy_id, merged_into FROM contacts_people"
                )
            ).one()
            assert tuple(person) == (True, False, False, True, "intake", None, None)
            profile = connection.execute(
                text(
                    "SELECT contact_id, details_sealed, member_hash FROM contacts_patient_profiles"
                )
            ).one()
            assert (profile[0], profile[1], bytes(profile[2])) == (PATIENT, None, b"m")
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'contacts_people'"
                    )
                ).scalars()
            )
            assert "member_hash" not in columns and not any("ssn" in c for c in columns)
            names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.contacts_people", "bare": "contacts_people"}
                ).scalars()
            )
            assert {
                "contacts_people_pkey",
                "contacts_people_dob_idx",
                "contacts_people_source",
                "contacts_people_merged_into_fkey",
            } <= names
            assert not any(n.startswith("intake_") for n in names)
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid IN ('intake_orders'::regclass, 'intake_cases'::regclass,"
                    " 'intake_opportunities'::regclass)"
                    " AND confrelid = 'contacts_people'::regclass"
                )
            ).all()
            assert keys == []
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_a_patient_sealed_before_the_move_still_opens_and_moves_its_medical_part(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    details = PatientDetails(
        "Testa", "Sampleton", "1950-01-02", weight_lbs=180.0, member_id="ZZT0001234"
    )
    old = {**asdict(details), "do_not_disturb": True, "ssn_last4": "0000"}
    async with tenant_dbs.session(TENANT) as session:
        cipher = await field_cipher(session)
        await session.execute(
            text(
                "INSERT INTO contacts_people (id, tenant_id, details_sealed, first_hash,"
                " last_hash, dob_hash, source, created_at, updated_at)"
                " VALUES (:id, :tenant, :details, :first, :last, :dob, 'intake', now(), now())"
            ),
            {
                "id": PATIENT,
                "tenant": TENANT,
                # Sealed as Intake sealed it, bound to the old table.
                "details": cipher.seal(
                    json.dumps(old), place("intake_patients", "details", PATIENT)
                ),
                "first": cipher.lookup("testa", b"patient.name"),
                "last": cipher.lookup("sampleton", b"patient.name"),
                "dob": cipher.lookup("1950-01-02", b"patient.dob"),
            },
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        contacts, profiles = contact_service(session), profile_service(session)
        person = await contacts.get(TENANT, PATIENT)
        assert person is not None
        assert (person.first_name, person.dob, person.do_not_contact) == (
            "Testa",
            "1950-01-02",
            True,
        )
        profile = await profiles.get(TENANT, PATIENT)
        assert profile is not None and (profile.weight_lbs, profile.member_id) == (
            180.0,
            "ZZT0001234",
        )
        assert [
            p.id for p in await contacts.candidates(TENANT, names=["Sampleton"], dob="1950-01-02")
        ] == [PATIENT]
        await contacts.update(person)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        row = (
            await session.execute(
                text("SELECT details_sealed FROM contacts_people WHERE id = :id"), {"id": PATIENT}
            )
        ).scalar_one()
        cipher = await field_cipher(session)
        kept = json.loads(cipher.open(bytes(row), place("intake_patients", "details", PATIENT)))
        assert "weight_lbs" not in kept and "ssn_last4" not in kept and "member_id" not in kept
        profile = await profile_service(session).get(TENANT, PATIENT)
        assert profile is not None and profile.weight_lbs == 180.0
        assert await profile_service(session).with_member(TENANT, "zzt 0001234") == [PATIENT]


@pytest.mark.isolation
async def test_a_merge_moves_intakes_records_in_the_same_transaction(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        assert case.patient_id is not None and case.order_id is not None
        contacts = contact_service(session)
        added = await contacts.add(
            TENANT,
            OWNER,
            Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW),
        )
        assert added.contact is not None
        kept = added.contact
        await contacts.merge(TENANT, OWNER, kept.id, case.patient_id)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        moved = await store.get_case(TENANT, case.id)
        order = await store.get_order(TENANT, case.order_id)
        assert moved is not None and moved.patient_id == kept.id
        assert order is not None and order.patient_id == kept.id
        patients = PatientRecords(
            contact_service(session), profile_service(session), policy_service(session)
        )
        patient = await patients.get(TENANT, case.patient_id)
        assert patient is not None and patient.id == kept.id
        [merge] = await contact_service(session).merges(TENANT, kept.id)
        assert merge.merged_id == case.patient_id
    # The other organization's database holds nothing of it.
    async with tenant_dbs.session(OTHER) as session:
        assert (await contact_service(session).search(OTHER, include_inactive=True))[1] == 0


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
            method, f"/api/v1/tenants/{TENANT}/contacts{path}", json=body, headers=headers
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
def test_a_member_looks_and_changes_and_only_an_administrator_merges(rig: Rig) -> None:
    body = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    one = rig.call(MEMBER, "POST", "", body)
    assert one.status_code == 200, one.text
    first = one.json()["contact"]["id"]
    second = rig.call(MEMBER, "POST", "", {**body, "allow_duplicate": True}).json()["contact"]["id"]
    assert rig.call(MEMBER, "GET", "?q=sampleton").json()["total"] == 2
    put = rig.call(MEMBER, "PUT", f"/{first}/patient-profile", {"height_ft": 5})
    assert put.status_code == 200, put.text
    refused = rig.call(MEMBER, "POST", f"/{first}/merge", {"merged_id": second})
    assert refused.status_code == 403
    merged = rig.call(OWNER, "POST", f"/{first}/merge", {"merged_id": second})
    assert merged.status_code == 200, merged.text
    assert rig.call(MEMBER, "GET", f"/{second}").json()["id"] == first
    assert rig.call(MEMBER, "GET", f"/{first}/patient-profile").json()["height_ft"] == 5


@pytest.mark.isolation
def test_a_member_records_call_consent_with_written_permission(rig: Rig) -> None:
    body = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.call(MEMBER, "POST", "", body).json()["contact"]["id"]
    missing = rig.call(MEMBER, "PUT", f"/{contact}/consent/call", {"call": True, "written": True})
    assert missing.status_code == 400, missing.text
    given = rig.call(
        MEMBER,
        "PUT",
        f"/{contact}/consent/call",
        {"call": True, "written": True, "source": "signed_form", "wording_version": "v1"},
    )
    assert given.status_code == 200, given.text
    consent = rig.call(MEMBER, "GET", f"/{contact}").json()["consent"]
    assert consent["call"] and consent["call_written"]
    assert (consent["call_written_source"], consent["call_wording_version"]) == (
        "signed_form",
        "v1",
    )
    assert consent["call_recorded_at"]
    spoken = rig.call(MEMBER, "PUT", f"/{contact}/consent/call", {"call": True})
    assert spoken.status_code == 200, spoken.text
    assert not spoken.json()["consent"]["call_written"]
