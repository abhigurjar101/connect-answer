# pyright: reportPrivateUsage=false
"""Preferences against PostgreSQL (t_0077): a person's own look of the workspace, kept per
person in the organization's own database, cleared back to the organization's default, and
gone with the person. All names are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.modules.identity.application.preferences import Preferences
from connect.modules.identity.domain.preferences import Preference
from connect.modules.identity.infrastructure.preference_store import SqlPreferenceStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ADMIN = UUID("44444444-4444-4444-8444-444444444401")
MEMBER = UUID("44444444-4444-4444-8444-444444444402")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


async def _people(tenant_dbs: TenantDatabases) -> None:
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for user_id, name, role in (
            (ADMIN, "Avery Admin", "admin"),
            (MEMBER, "Mo Member", "member"),
        ):
            await session.execute(
                text(
                    "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                    " updated_at) VALUES (:id, :email, :name, now(), now(), now())"
                ),
                {"id": user_id, "email": f"{user_id.hex[-4:]}@example.test", "name": name},
            )
            await session.execute(
                text(
                    "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:id, :tenant, :user, :role, now())"
                ),
                {"id": uuid4(), "tenant": TENANT, "user": user_id, "role": role},
            )
        await session.commit()


def _ui(found: list[Preference]) -> tuple[str | None, str | None, str]:
    item = next(entry for entry in found if entry.key == "ui")
    return item.chosen, item.organization_default, item.effective


async def test_a_person_keeps_their_look_and_the_organization_sets_the_default(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _people(tenant_dbs)

    async with tenant_dbs.session(TENANT) as session:
        preferences = Preferences(store=SqlPreferenceStore(session), clock=lambda: NOW)
        assert _ui(await preferences.read(MEMBER)) == (None, None, "new")
        await preferences.choose(MEMBER, {"ui": "classic"})
        # Saving again replaces the row.
        await preferences.choose(MEMBER, {"ui": "classic"})
        await preferences.set_defaults(ADMIN, "admin", {"ui": "classic"})
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        preferences = Preferences(store=SqlPreferenceStore(session), clock=lambda: NOW)
        assert _ui(await preferences.read(MEMBER)) == ("classic", "classic", "classic")
        assert _ui(await preferences.read(ADMIN)) == (None, "classic", "classic")
        await preferences.choose(MEMBER, {"ui": None})
        await preferences.set_defaults(ADMIN, "admin", {"ui": None})
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        preferences = Preferences(store=SqlPreferenceStore(session), clock=lambda: NOW)
        assert _ui(await preferences.read(MEMBER)) == (None, None, "new")
        await preferences.choose(MEMBER, {"ui": "classic"})
        await session.commit()

    # A person's preferences go with the person.
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": MEMBER})
        left = await session.scalar(text("SELECT count(*) FROM identity_person_preferences"))
        assert left == 0
        await session.rollback()
