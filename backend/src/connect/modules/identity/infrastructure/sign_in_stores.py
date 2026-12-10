"""Storage for sign-in options, SAML settings and replay, one-time codes and the digital PIN,
all in the organization's own database (t_0082). Phone numbers are sealed with the
organization's field key; codes and PINs are kept only as hashes."""

from __future__ import annotations

from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.sign_in_codes import CodeMethod, StoredCode
from connect.modules.identity.domain.digital_pin import DigitalPin
from connect.modules.identity.domain.saml import SamlSettings
from connect.modules.identity.domain.sign_in_codes import (
    PIN_LOCKOUT_DEFAULT,
    CodeChannel,
    CodePurpose,
    SignInOptions,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _rowcount(result: object) -> int:
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0


class SqlSignInOptionsStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> SignInOptions:
        row = (
            await self._session.execute(
                text(
                    "SELECT sms_codes, email_codes, digital_pin, pin_lockout, updated_at,"
                    " updated_by FROM identity_sign_in_options LIMIT 1"
                )
            )
        ).first()
        if row is None:
            return SignInOptions()
        return SignInOptions(
            sms_codes=bool(row.sms_codes),
            email_codes=bool(row.email_codes),
            digital_pin=bool(row.digital_pin),
            pin_lockout=int(row.pin_lockout or PIN_LOCKOUT_DEFAULT),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def options(self) -> SignInOptions:
        return await self.get()

    async def save(
        self, tenant_id: UUID, options: SignInOptions, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO identity_sign_in_options (tenant_id, sms_codes, email_codes,"
                " digital_pin, pin_lockout, updated_at, updated_by)"
                " VALUES (:tenant, :sms, :email, :pin, :lockout, :now, :by)"
                " ON CONFLICT (tenant_id) DO UPDATE SET sms_codes = EXCLUDED.sms_codes,"
                " email_codes = EXCLUDED.email_codes, digital_pin = EXCLUDED.digital_pin,"
                " pin_lockout = EXCLUDED.pin_lockout, updated_at = EXCLUDED.updated_at,"
                " updated_by = EXCLUDED.updated_by"
            ),
            {
                "tenant": tenant_id,
                "sms": options.sms_codes,
                "email": options.email_codes,
                "pin": options.digital_pin,
                "lockout": options.pin_lockout,
                "now": now,
                "by": by,
            },
        )


class SqlSamlSettingsStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> SamlSettings:
        row = (
            await self._session.execute(
                text(
                    "SELECT enabled, idp_entity_id, idp_sso_url, idp_certificate, require_saml,"
                    " updated_at, updated_by FROM identity_saml_settings LIMIT 1"
                )
            )
        ).first()
        if row is None:
            return SamlSettings()
        return SamlSettings(
            enabled=bool(row.enabled),
            idp_entity_id=str(row.idp_entity_id),
            idp_sso_url=str(row.idp_sso_url),
            idp_certificate=str(row.idp_certificate),
            require_saml=bool(row.require_saml),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save(
        self, tenant_id: UUID, settings: SamlSettings, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO identity_saml_settings (tenant_id, enabled, idp_entity_id,"
                " idp_sso_url, idp_certificate, require_saml, updated_at, updated_by)"
                " VALUES (:tenant, :enabled, :entity, :url, :cert, :require, :now, :by)"
                " ON CONFLICT (tenant_id) DO UPDATE SET enabled = EXCLUDED.enabled,"
                " idp_entity_id = EXCLUDED.idp_entity_id, idp_sso_url = EXCLUDED.idp_sso_url,"
                " idp_certificate = EXCLUDED.idp_certificate,"
                " require_saml = EXCLUDED.require_saml, updated_at = EXCLUDED.updated_at,"
                " updated_by = EXCLUDED.updated_by"
            ),
            {
                "tenant": tenant_id,
                "enabled": settings.enabled,
                "entity": settings.idp_entity_id,
                "url": settings.idp_sso_url,
                "cert": settings.idp_certificate,
                "require": settings.require_saml,
                "now": now,
                "by": by,
            },
        )


class SqlAssertionLedger:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def remember(self, assertion_id: str, *, now: datetime, until: datetime) -> bool:
        await self._session.execute(
            text("DELETE FROM identity_saml_assertions_seen WHERE keep_until < :now"),
            {"now": now},
        )
        result = await self._session.execute(
            text(
                "INSERT INTO identity_saml_assertions_seen (assertion_id, seen_at, keep_until)"
                " VALUES (:id, :now, :until) ON CONFLICT (assertion_id) DO NOTHING"
            ),
            {"id": assertion_id[:256], "now": now, "until": until},
        )
        return _rowcount(result) == 1


def _phone_place(user_id: UUID, column: str) -> bytes:
    return place("user_code_method", column, user_id)


def _channel(value: object) -> CodeChannel | None:
    if value == "sms":
        return "sms"
    if value == "email":
        return "email"
    return None


class SqlCodeMethodStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID) -> CodeMethod | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT channel, phone_sealed, phone_verified_at, pending_channel,"
                    " pending_phone_sealed FROM user_code_method WHERE user_id = :user"
                ),
                {"user": user_id},
            )
        ).first()
        if row is None:
            return None
        phone = pending = ""
        if row.phone_sealed is not None or row.pending_phone_sealed is not None:
            cipher = await field_cipher(self._session)
            if row.phone_sealed is not None:
                phone = cipher.open(bytes(row.phone_sealed), _phone_place(user_id, "phone"))
            if row.pending_phone_sealed is not None:
                pending = cipher.open(
                    bytes(row.pending_phone_sealed), _phone_place(user_id, "pending_phone")
                )
        return CodeMethod(
            channel=_channel(row.channel),
            phone=phone,
            phone_verified_at=row.phone_verified_at,
            pending_channel=_channel(row.pending_channel),
            pending_phone=pending,
        )

    async def set_pending(
        self, user_id: UUID, *, channel: CodeChannel, phone: str, now: datetime
    ) -> None:
        sealed = None
        if phone:
            cipher = await field_cipher(self._session)
            sealed = cipher.seal(phone, _phone_place(user_id, "pending_phone"))
        await self._session.execute(
            text(
                "INSERT INTO user_code_method (user_id, pending_channel, pending_phone_sealed,"
                " updated_at) VALUES (:user, :channel, :sealed, :now)"
                " ON CONFLICT (user_id) DO UPDATE SET pending_channel = EXCLUDED.pending_channel,"
                " pending_phone_sealed = EXCLUDED.pending_phone_sealed,"
                " updated_at = EXCLUDED.updated_at"
            ),
            {"user": user_id, "channel": channel, "sealed": sealed, "now": now},
        )

    async def turn_on(self, user_id: UUID, *, now: datetime) -> None:
        found = await self.get(user_id)
        if found is None or found.pending_channel is None:
            return
        phone_sealed = None
        verified = None
        if found.pending_channel == "sms" and found.pending_phone:
            cipher = await field_cipher(self._session)
            phone_sealed = cipher.seal(found.pending_phone, _phone_place(user_id, "phone"))
            verified = now
        await self._session.execute(
            text(
                "UPDATE user_code_method SET channel = pending_channel,"
                " phone_sealed = CASE WHEN pending_channel = 'sms' THEN :phone"
                " ELSE phone_sealed END,"
                " phone_verified_at = CASE WHEN pending_channel = 'sms' THEN :verified"
                " ELSE phone_verified_at END,"
                " pending_channel = NULL, pending_phone_sealed = NULL, updated_at = :now"
                " WHERE user_id = :user"
            ),
            {"user": user_id, "phone": phone_sealed, "verified": verified, "now": now},
        )

    async def turn_off(self, user_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE user_code_method SET channel = NULL, pending_channel = NULL,"
                " pending_phone_sealed = NULL, updated_at = :now WHERE user_id = :user"
            ),
            {"user": user_id, "now": now},
        )


class SqlOneTimeCodeStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        code_id: UUID,
        user_id: UUID,
        *,
        channel: CodeChannel,
        purpose: CodePurpose,
        code_hash: str,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        await self._session.execute(
            text(
                "UPDATE user_one_time_code SET retired_at = :now WHERE user_id = :user"
                " AND purpose = :purpose AND used_at IS NULL AND retired_at IS NULL"
            ),
            {"user": user_id, "purpose": purpose, "now": now},
        )
        await self._session.execute(
            text(
                "INSERT INTO user_one_time_code (id, user_id, channel, purpose, code_hash,"
                " created_at, expires_at) VALUES (:id, :user, :channel, :purpose, :hash,"
                " :now, :expires)"
            ),
            {
                "id": code_id,
                "user": user_id,
                "channel": channel,
                "purpose": purpose,
                "hash": code_hash,
                "now": now,
                "expires": expires_at,
            },
        )

    async def latest_open(
        self, user_id: UUID, purpose: CodePurpose, *, now: datetime
    ) -> StoredCode | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT id, channel, purpose, code_hash, created_at, expires_at, attempts"
                    " FROM user_one_time_code WHERE user_id = :user AND purpose = :purpose"
                    " AND used_at IS NULL AND retired_at IS NULL AND expires_at > :now"
                    " ORDER BY created_at DESC LIMIT 1"
                ),
                {"user": user_id, "purpose": purpose, "now": now},
            )
        ).first()
        if row is None:
            return None
        return StoredCode(
            id=row.id,
            channel=cast(CodeChannel, row.channel),
            purpose=cast(CodePurpose, row.purpose),
            code_hash=str(row.code_hash),
            created_at=row.created_at,
            expires_at=row.expires_at,
            attempts=int(row.attempts),
        )

    async def count_since(self, user_id: UUID, since: datetime) -> int:
        found = await self._session.scalar(
            text(
                "SELECT count(*) FROM user_one_time_code WHERE user_id = :user"
                " AND created_at >= :since"
            ),
            {"user": user_id, "since": since},
        )
        return int(found or 0)

    async def newest_at(self, user_id: UUID) -> datetime | None:
        return await self._session.scalar(
            text("SELECT max(created_at) FROM user_one_time_code WHERE user_id = :user"),
            {"user": user_id},
        )

    async def add_attempt(self, code_id: UUID) -> int:
        found = await self._session.scalar(
            text(
                "UPDATE user_one_time_code SET attempts = attempts + 1 WHERE id = :id"
                " RETURNING attempts"
            ),
            {"id": code_id},
        )
        return int(found or 0)

    async def use(self, code_id: UUID, *, now: datetime) -> bool:
        result = await self._session.execute(
            text(
                "UPDATE user_one_time_code SET used_at = :now WHERE id = :id"
                " AND used_at IS NULL AND retired_at IS NULL"
            ),
            {"id": code_id, "now": now},
        )
        return _rowcount(result) == 1


class SqlDigitalPinStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID) -> DigitalPin | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT pin_hash, set_at, failed_count, locked_at, last_used_at"
                    " FROM user_digital_pin WHERE user_id = :user"
                ),
                {"user": user_id},
            )
        ).first()
        if row is None:
            return None
        return DigitalPin(
            pin_hash=str(row.pin_hash),
            set_at=row.set_at,
            failed_count=int(row.failed_count),
            locked_at=row.locked_at,
            last_used_at=row.last_used_at,
        )

    async def put(self, user_id: UUID, pin_hash: str, *, now: datetime) -> None:
        await self._session.execute(
            text(
                "INSERT INTO user_digital_pin (user_id, pin_hash, set_at)"
                " VALUES (:user, :hash, :now) ON CONFLICT (user_id) DO UPDATE SET"
                " pin_hash = EXCLUDED.pin_hash, set_at = EXCLUDED.set_at, failed_count = 0,"
                " locked_at = NULL"
            ),
            {"user": user_id, "hash": pin_hash, "now": now},
        )

    async def failed(self, user_id: UUID, *, lock_at: int, now: datetime) -> int:
        found = await self._session.scalar(
            text(
                "UPDATE user_digital_pin SET failed_count = failed_count + 1,"
                " locked_at = CASE WHEN failed_count + 1 >= :lock_at THEN"
                " coalesce(locked_at, :now) ELSE locked_at END"
                " WHERE user_id = :user RETURNING failed_count"
            ),
            {"user": user_id, "lock_at": lock_at, "now": now},
        )
        return int(found or 0)

    async def used(self, user_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE user_digital_pin SET failed_count = 0, last_used_at = :now"
                " WHERE user_id = :user"
            ),
            {"user": user_id, "now": now},
        )

    async def clear(self, user_id: UUID) -> bool:
        result = await self._session.execute(
            text("DELETE FROM user_digital_pin WHERE user_id = :user"), {"user": user_id}
        )
        return _rowcount(result) == 1

    async def states(self) -> dict[UUID, bool]:
        """Who has a PIN, and whether it is locked, for the Users page."""
        rows = await self._session.execute(
            text("SELECT user_id, locked_at IS NOT NULL FROM user_digital_pin")
        )
        return {user: bool(locked) for user, locked in rows}
