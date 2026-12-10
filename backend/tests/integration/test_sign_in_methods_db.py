# pyright: reportPrivateUsage=false
"""Sign-in codes, the digital PIN, sign-in options and SAML settings against PostgreSQL
(t_0082). Phones are sealed, codes and PINs only hashed, assertions remembered once. All
people are invented; nothing is sent anywhere."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_crm_db import OWNER, _member
from test_outreach_send_db import TENANT, _tenants

from connect.modules.identity.application.digital_pin import DigitalPins
from connect.modules.identity.application.sign_in_codes import SignInCodes
from connect.modules.identity.domain.saml import SamlSettings
from connect.modules.identity.domain.sign_in_codes import CodeChannel, SignInOptions
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.sign_in_stores import (
    SqlAssertionLedger,
    SqlCodeMethodStore,
    SqlDigitalPinStore,
    SqlOneTimeCodeStore,
    SqlSamlSettingsStore,
    SqlSignInOptionsStore,
)
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


class Sent:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, str]] = []

    def send(self, *, channel: CodeChannel, to: str, text: str, reference: str) -> None:
        del reference
        self.items.append((channel, to, text))

    def code(self) -> str:
        return next(word.rstrip(".") for word in self.items[-1][2].split() if word[:6].isdigit())


@pytest.mark.isolation
async def test_codes_pin_options_and_single_sign_on_are_kept_safely(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    hasher = Argon2PasswordHasher()
    sent = Sent()
    async with tenant_dbs.session(TENANT) as session:
        options = SqlSignInOptionsStore(session)
        assert await options.get() == SignInOptions()  # all off until an administrator says
        await options.save(
            TENANT,
            SignInOptions(sms_codes=True, email_codes=True, digital_pin=True, pin_lockout=3),
            by=OWNER,
            now=NOW,
        )
        codes = SignInCodes(
            methods=SqlCodeMethodStore(session),
            codes=SqlOneTimeCodeStore(session),
            sender=sent,
            hasher=hasher,
            options=options,
            audit=SqlAuditLog(session),
        )
        await codes.start(OWNER, email="owner@example.test", channel="sms", phone="5551234567")
        assert await codes.confirm(OWNER, sent.code()) == "sms"
        assert await codes.active_channel(OWNER) == "sms"
        pins = DigitalPins(
            store=SqlDigitalPinStore(session),
            hasher=hasher,
            options=options,
            audit=SqlAuditLog(session),
        )
        await pins.set(OWNER, pin="4826")
        assert (await pins.confirm(OWNER, "4826", purpose="scribe.sign")).outcome == "confirmed"
        for _ in range(3):
            await pins.confirm(OWNER, "1357", purpose="scribe.sign")
        assert (await pins.status(OWNER)).locked
        saml = SqlSamlSettingsStore(session)
        assert await saml.get() == SamlSettings()
        await saml.save(
            TENANT,
            SamlSettings(
                enabled=True,
                idp_entity_id="https://idp.example.test",
                idp_sso_url="https://idp.example.test/sso",
                idp_certificate="-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----",
                require_saml=True,
            ),
            by=OWNER,
            now=NOW,
        )
        assert (await saml.get()).ready
        ledger = SqlAssertionLedger(session)
        assert await ledger.remember("_a1", now=NOW, until=NOW + timedelta(minutes=10))
        assert not await ledger.remember("_a1", now=NOW, until=NOW + timedelta(minutes=10))
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        phone = (
            await session.execute(text("SELECT phone_sealed FROM user_code_method"))
        ).scalar_one()
        assert b"5551234567" not in bytes(phone)
        stored = [
            row[0]
            for row in await session.execute(text("SELECT code_hash FROM user_one_time_code"))
        ]
        assert stored and all(item.startswith("$argon2") for item in stored)
        pin_hash = (
            await session.execute(text("SELECT pin_hash FROM user_digital_pin"))
        ).scalar_one()
        assert pin_hash.startswith("$argon2") and "4826" not in pin_hash
        actions = [
            row[0]
            for row in await session.execute(
                text("SELECT action FROM audit_entry ORDER BY chain_seq")
            )
        ]
        assert {"sign_in_codes.sms_on", "pin.set", "pin.confirmed", "pin.locked"} <= set(actions)
        details = " ".join(
            str(row[0]) for row in await session.execute(text("SELECT detail FROM audit_entry"))
        )
        assert "4826" not in details and sent.code() not in details and "5551234567" not in details
        # The database refuses "require" without "on".
        with pytest.raises(Exception):  # noqa: B017
            await session.execute(
                text(
                    "UPDATE identity_saml_settings SET enabled = false, require_saml = true"
                    " WHERE tenant_id = :tenant"
                ),
                {"tenant": TENANT},
            )
        await session.rollback()
