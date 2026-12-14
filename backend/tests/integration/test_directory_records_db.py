# pyright: reportPrivateUsage=false
"""The directory's final parity rows against PostgreSQL (t_0079): the new fields round
trip through the real store, facility groups and doctor-to-place links with the database's
own keys, the marketing rep owning a new CRM account by default, and over HTTP the NPI
registry search answering "not set up" while it is switched off. All names and numbers are
invented; nothing goes outside."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_crm_db import _member
from test_outreach_send_db import TENANT, _tenants

from connect.composition.crm.wiring import crm_with
from connect.composition.directory.wiring import directory_service
from connect.hosts.api.app import create_app
from connect.modules.directory.application.groups import GroupService
from connect.modules.directory.domain.entries import Person, Place, WorkingSpan
from connect.modules.directory.infrastructure.repository import SqlGroupStore
from connect.platform.common.errors import ValidationError
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
REP = UUID("77777777-7777-4777-8777-777777777777")
STRANGER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 3, tzinfo=UTC)


@pytest.mark.isolation
async def test_new_fields_groups_links_and_the_rep_round_trip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, REP, "member")
    async with tenant_dbs.session(TENANT) as session:
        directory = directory_service(session)
        pat = await directory.add_person(
            TENANT,
            OWNER,
            Person(
                uuid4(),
                TENANT,
                "Pat",
                "Exampleson",
                NOW,
                NOW,
                npi="1999999984",
                fax="5550100199",
                contact_preference="F",
                medicaid_id="TX-12345",
                medicaid_state="TX",
                working_hours=(WorkingSpan(0, "08:00", "12:00"), WorkingSpan(0, "13:00", "17:00")),
                rep_user_id=REP,
            ),
        )
        with pytest.raises(ValidationError, match="organization's people"):
            await directory.add_place(
                TENANT, OWNER, Place(uuid4(), TENANT, "Nowhere", NOW, NOW, rep_user_id=STRANGER)
            )
        center = await directory.add_place(
            TENANT,
            OWNER,
            Place(
                uuid4(),
                TENANT,
                "Sample Sleep Center",
                NOW,
                NOW,
                email="desk@example.test",
                contact_preference="E",
                working_hours=(WorkingSpan(5, "09:00", "12:00"),),
            ),
        )
        lab = await directory.add_place(TENANT, OWNER, Place(uuid4(), TENANT, "Lab", NOW, NOW))
        await directory.record_pecos(TENANT, pat.id, True, NOW)

        groups = GroupService(directory, SqlGroupStore(session))
        north = await groups.add_group(TENANT, OWNER, "North system")
        await groups.add_to_group(TENANT, north.id, center.id)
        await groups.add_to_group(TENANT, north.id, lab.id)
        await groups.add_to_group(TENANT, north.id, lab.id)
        await groups.link(TENANT, OWNER, pat.id, center.id, main=True, note="Mondays")
        await groups.link(TENANT, OWNER, pat.id, lab.id)
        await groups.link(TENANT, OWNER, pat.id, lab.id, main=True)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        directory = directory_service(session)
        found = await directory.person(TENANT, pat.id)
        assert found is not None
        assert (found.contact_preference, found.medicaid_id, found.rep_user_id) == (
            "F",
            "TX-12345",
            REP,
        )
        assert [s.label for s in found.working_hours] == [
            "Monday 08:00 to 12:00",
            "Monday 13:00 to 17:00",
        ]
        assert (found.pecos_enrolled, found.pecos_checked_at) == (True, NOW)
        place = await directory.place(TENANT, center.id)
        assert place is not None and (place.email, place.contact_preference) == (
            "desk@example.test",
            "E",
        )
        groups = GroupService(directory, SqlGroupStore(session))
        assert [(g.name, g.place_count) for g in await groups.groups(TENANT)] == [
            ("North system", 2)
        ]
        assert [g.name for g in await groups.place_groups(TENANT, lab.id)] == ["North system"]
        linked = await groups.person_places(TENANT, pat.id)
        assert [(i.place.name, i.link.main) for i in linked] == [
            ("Lab", True),
            ("Sample Sleep Center", False),
        ]
        assert [i.person.id for i in await groups.place_people(TENANT, center.id)] == [pat.id]
        with pytest.raises(ValidationError, match="already a group"):
            await groups.add_group(TENANT, OWNER, "NORTH SYSTEM")

        # No owner chosen: the directory's rep owns the new account.
        crm = crm_with(session)
        account = await crm.add_account(TENANT, OWNER, directory_kind="person", directory_id=pat.id)
        assert account.account.owner_user_id == REP
        unowned = await crm.add_account(TENANT, OWNER, directory_kind="place", directory_id=lab.id)
        assert unowned.account.owner_user_id is None
        await session.commit()

    # The database keeps one main place per doctor and refuses a bad PECOS pair.
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE directory_person_places SET main = true WHERE person_id = :p"),
                {"p": pat.id},
            )
        await session.rollback()
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE directory_people SET pecos_checked_at = NULL WHERE id = :p"),
                {"p": pat.id},
            )
        await session.rollback()


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(OWNER),
            "x-connect-dev-email": "owner@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/directory{path}", json=body, headers=headers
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
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_the_routes_for_groups_links_and_the_switched_off_registry(rig: Rig) -> None:
    # Tests switch the public sources off: the search says so, and adds nothing.
    searched = rig.call("GET", "/npi-registry?last_name=Exampleson")
    assert searched.status_code == 200 and searched.json() == {"results": [], "ready": False}
    assert rig.call("POST", "/npi-registry/1999999984/add").status_code == 503

    person = rig.call(
        "POST",
        "/people",
        {
            "first_name": "Pat",
            "last_name": "Exampleson",
            "npi": "1999999984",
            "working_hours": [{"day": 1, "opens": "08:00", "closes": "16:30"}],
            "medicaid_id": "abc-1",
        },
    )
    assert person.status_code == 200, person.text
    assert person.json()["working_hours"] == [{"day": 1, "opens": "08:00", "closes": "16:30"}]
    assert person.json()["medicaid_id"] == "ABC-1"
    assert rig.call("POST", f"/people/{person.json()['id']}/pecos").status_code == 503
    place = rig.call("POST", "/places", {"name": "Sample Sleep Center"}).json()
    group = rig.call("POST", "/groups", {"name": "North system"}).json()
    added = rig.call("POST", f"/groups/{group['id']}/places", {"place_id": place["id"]})
    assert [p["name"] for p in added.json()["places"]] == ["Sample Sleep Center"]
    assert [g["name"] for g in rig.call("GET", f"/places/{place['id']}/groups").json()["groups"]]
    link = {"person_id": person.json()["id"], "place_id": place["id"], "main": True}
    assert rig.call("PUT", "/links", link).json()["main"] is True
    people = rig.call("GET", f"/places/{place['id']}/people").json()["people"]
    assert [p["person"]["last_name"] for p in people] == ["Exampleson"]
    gone = rig.call("DELETE", f"/links/{person.json()['id']}/{place['id']}")
    assert gone.status_code == 200 and gone.json() == {"places": []}
    removed = rig.call("DELETE", f"/groups/{group['id']}/places/{place['id']}")
    assert removed.json()["places"] == []


@pytest.mark.isolation
def test_the_details_round_trip_and_are_kept_when_left_out(rig: Rig) -> None:
    body = {
        "first_name": "Riley",
        "last_name": "Fixture",
        "details": {"prefix": "DR", "middle_name": "Quinn", "mobile": "555-010-0400"},
    }
    added = rig.call("POST", "/people", body)
    assert added.status_code == 200, added.text
    person = added.json()
    assert person["details"]["prefix"] == "DR"
    assert person["legacy_id"] is None
    # The newer screens do not send details: the saved ones stay.
    kept = rig.call("PUT", f"/people/{person['id']}", {"first_name": "Riley", "last_name": "F"})
    assert kept.json()["details"]["mobile"] == "5550100400"

    place = rig.call(
        "POST",
        "/places",
        {"name": "Sample Sleep Center", "details": {"location_id": "L-7", "crm_probability": 40}},
    ).json()
    found = rig.call("GET", f"/places/{place['id']}").json()
    assert (found["details"]["location_id"], found["details"]["crm_probability"]) == ("L-7", 40)
    wrong = rig.call("POST", "/places", {"name": "X", "details": {"crm_probability": 140}})
    assert wrong.status_code == 400

    group = rig.call("POST", "/groups", {"name": "North", "details": {"code": "n1"}}).json()
    assert group["details"]["code"] == "N1"
    renamed = rig.call("PUT", f"/groups/{group['id']}", {"name": "North system"}).json()
    assert renamed["details"]["code"] == "N1"
