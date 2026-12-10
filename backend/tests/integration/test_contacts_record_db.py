"""The record around a contact against PostgreSQL and over HTTP (t_0079): search by phone
through the fingerprint table, alerts and the allergy and condition list kept sealed, the
change history that refuses an update, the settings only an administrator changes, branch
access that narrows a member's search, and the printable face sheet. All names and numbers
are invented."""

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_contacts_db import MEMBER, OWNER, Rig, rig  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_outreach_send_db import TENANT

from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

PERSON = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}


def _add(rig: Rig, **more: object) -> str:  # noqa: F811
    made = rig.call(MEMBER, "POST", "", {**PERSON, "allow_duplicate": True, **more})
    assert made.status_code == 200, made.text
    return made.json()["contact"]["id"]


@pytest.mark.isolation
def test_phone_search_alerts_clinical_and_history(rig: Rig) -> None:  # noqa: F811
    contact = _add(rig, mobile="(555) 010-0199")
    _add(rig, first_name="Other", mobile="555-010-0100")
    found = rig.call(MEMBER, "GET", "?phone=5550100199").json()
    assert [c["id"] for c in found["contacts"]] == [contact]

    alert = rig.call(MEMBER, "POST", f"/{contact}/alerts", {"kind": "vip", "text": "Board member"})
    assert alert.status_code == 200, alert.text
    entry = rig.call(
        MEMBER,
        "POST",
        f"/{contact}/clinical",
        {"kind": "allergy", "name": "Latex", "reaction": "Rash", "alert": True},
    )
    assert entry.status_code == 200, entry.text
    header = rig.call(MEMBER, "GET", f"/{contact}/header-alerts").json()
    assert {a["kind"] for a in header["alerts"]} == {"vip", "allergy"}

    changed = rig.call(MEMBER, "PUT", f"/{contact}", {**PERSON, "middle_name": "Q"})
    assert changed.status_code == 200, changed.text
    history = rig.call(MEMBER, "GET", f"/{contact}/history").json()["changes"]
    assert any(
        change["name"] == "middle_name" and change["after"] == "Q"
        for entry in history
        for change in entry["changes"]
    )
    channels = rig.call(MEMBER, "GET", f"/{contact}/allowed-channels?purpose=care").json()
    assert {c["channel"] for c in channels["channels"]} == {"text", "email", "voice"}

    sheet = rig.call(MEMBER, "GET", f"/{contact}/face-sheet")
    assert sheet.status_code == 200, sheet.text
    assert sheet.headers["content-type"] == "application/pdf"
    assert sheet.content.startswith(b"%PDF")


@pytest.mark.isolation
async def test_the_history_and_the_values_are_sealed_and_kept(
    rig: Rig,  # noqa: F811
    tenant_dbs: TenantDatabases,
) -> None:
    contact = _add(rig)
    rig.call(MEMBER, "POST", f"/{contact}/alerts", {"kind": "other", "text": "Gate code 1234"})
    rig.call(MEMBER, "PUT", f"/{contact}", {**PERSON, "middle_name": "Q"})
    async with tenant_dbs.session(TENANT) as session:
        sealed = (await session.execute(text("SELECT text_sealed FROM contacts_alerts"))).scalar()
        assert sealed is not None and b"Gate code" not in bytes(sealed)
        with pytest.raises(DBAPIError):
            await session.execute(text("UPDATE contacts_changes SET part = 'contact'"))
        await session.rollback()


@pytest.mark.isolation
def test_settings_and_branch_access_belong_to_an_administrator(rig: Rig) -> None:  # noqa: F811
    assert rig.call(MEMBER, "GET", "/settings").status_code == 200
    body = {"birthday_greetings": True, "birthday_channel": "email", "lock_identity": False}
    assert rig.call(MEMBER, "PUT", "/settings", body).status_code == 403
    saved = rig.call(OWNER, "PUT", "/settings", body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["birthday_greetings"] is True
    assert rig.call(MEMBER, "GET", "/branch-access").status_code == 403
    unknown = rig.call(OWNER, "PUT", f"/branch-access/{MEMBER}", {"branch_ids": [str(UUID(int=7))]})
    assert unknown.status_code == 400, unknown.text


@pytest.mark.isolation
def test_recent_and_autocomplete(rig: Rig) -> None:  # noqa: F811
    contact = _add(rig)
    assert rig.call(MEMBER, "POST", f"/{contact}/opened").status_code in (200, 204)
    recent = rig.call(MEMBER, "GET", "/recent").json()
    assert [c["id"] for c in recent["contacts"]] == [contact]
    assert rig.call(OWNER, "GET", "/recent").json()["contacts"] == []
    found = rig.call(MEMBER, "GET", "/autocomplete?q=sampleton 01/02/1950").json()
    assert [c["id"] for c in found["contacts"]] == [contact]
