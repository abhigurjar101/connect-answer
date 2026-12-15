"""Single sign-on, one-time sign-in codes and the digital PIN (final parity).

The signed-in person's own routes are under `/auth`: codes by text or email, and their PIN.
The organization's routes are under `/tenants/{tenant_id}`: which code ways are allowed and
the PIN switch (`sign-in-options`), SAML single sign-on (`single-sign-on`), both
`organization.sign_in`; and clearing a person's PIN (`organization.people`, write). The
sign-in itself (sending a code, the SAML round trip) happens in the BFF.

Answers that carry nothing secret still say `no-store`; codes and PINs never come back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from connect.modules.identity.api.dependencies import (
    IdentityRuntime,
    get_runtime,
    organization_session,
)
from connect.modules.identity.application.administration import AdminActor
from connect.modules.identity.application.digital_pin import DigitalPins, PinStatus
from connect.modules.identity.application.sign_in_codes import (
    CodeSender,
    CodeStatus,
    SignInCodes,
)
from connect.modules.identity.application.single_sign_on import (
    Editor,
    OrganizationSignInOptions,
    SingleSignOnSetup,
)
from connect.modules.identity.domain.saml import SamlSettings
from connect.modules.identity.domain.sign_in_codes import (
    PIN_LOCKOUT_MAX,
    PIN_LOCKOUT_MIN,
    SignInOptions,
)
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.modules.identity.infrastructure.saml import SignedSamlReader, sp_addresses
from connect.modules.identity.infrastructure.sign_in_stores import (
    SqlCodeMethodStore,
    SqlDigitalPinStore,
    SqlOneTimeCodeStore,
    SqlSamlSettingsStore,
    SqlSignInOptionsStore,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    ConnectError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
)
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_PEOPLE, ORGANIZATION_SIGN_IN, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(tags=["sign-in methods"])

SEE = needs(ORGANIZATION_SIGN_IN, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_SIGN_IN, Level.WRITE, staff=True)
PEOPLE_CHANGE = needs(ORGANIZATION_PEOPLE, Level.WRITE, staff=True)


def code_sender(request: Request) -> CodeSender | None:
    return cast("CodeSender | None", getattr(request.app.state, "sign_in_code_sender", None))


# ---- the signed-in person ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Me:
    user_id: UUID
    email: str
    codes: SignInCodes
    pins: DigitalPins
    commit: Callable[[], Awaitable[None]]


async def get_me(
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
) -> AsyncIterator[Me]:
    if principal.kind != "client":
        raise PermissionDeniedError("this is for people signed in to an organization")
    if len(principal.tenant_ids) != 1:
        raise UnauthorizedError("sign-in required")
    tenant_id = next(iter(principal.tenant_ids))
    async with organization_session(settings, tenant_id) as session:
        user = await SqlUserRepository(session).get(principal.user_id)
        if user is None:
            raise UnauthorizedError("sign-in required")
        options = SqlSignInOptionsStore(session)
        audit = SqlAuditLog(session)
        yield Me(
            user_id=user.id,
            email=user.email,
            codes=SignInCodes(
                methods=SqlCodeMethodStore(session),
                codes=SqlOneTimeCodeStore(session),
                sender=code_sender(request),
                hasher=runtime.hasher,
                options=options,
                audit=audit,
            ),
            pins=DigitalPins(
                store=SqlDigitalPinStore(session),
                hasher=runtime.hasher,
                options=options,
                audit=audit,
            ),
            commit=session.commit,
        )


MeDep = Annotated[Me, Depends(get_me)]


async def _keeping_count[T](me: Me, action: Awaitable[T]) -> T:
    """A wrong code or PIN is counted even though the request fails."""
    try:
        return await action
    except ConnectError:
        await me.commit()
        raise


class SignInCodeStatusModel(BaseModel):
    sms_allowed: bool
    email_allowed: bool
    channel: Literal["sms", "email"] | None
    """The person's way of getting codes; None when off."""
    phone_masked: str
    email_masked: str
    pending_channel: Literal["sms", "email"] | None

    @classmethod
    def of(cls, found: CodeStatus) -> SignInCodeStatusModel:
        return cls(
            sms_allowed=found.sms_allowed,
            email_allowed=found.email_allowed,
            channel=found.channel,
            phone_masked=found.phone_masked,
            email_masked=found.email_masked,
            pending_channel=found.pending_channel,
        )


class SignInCodeStartBody(BaseModel):
    channel: Literal["sms", "email"]
    phone: str = Field(default="", max_length=30)


class SignInCodeBody(BaseModel):
    code: str = Field(min_length=4, max_length=12)


class SignInCodeSentModel(BaseModel):
    sent_to: str


@router.get("/auth/sign-in-codes")
async def sign_in_code_status(me: MeDep) -> SignInCodeStatusModel:
    return SignInCodeStatusModel.of(await me.codes.status(me.user_id, email=me.email))


@router.post("/auth/sign-in-codes/start")
async def start_sign_in_codes(body: SignInCodeStartBody, me: MeDep) -> SignInCodeSentModel:
    """Send a code to the new phone or to the account's email. Nothing changes until it
    comes back."""
    sent = await me.codes.start(me.user_id, email=me.email, channel=body.channel, phone=body.phone)
    return SignInCodeSentModel(sent_to=sent)


@router.post("/auth/sign-in-codes/confirm")
async def confirm_sign_in_codes(body: SignInCodeBody, me: MeDep) -> SignInCodeStatusModel:
    await _keeping_count(me, me.codes.confirm(me.user_id, body.code))
    return SignInCodeStatusModel.of(await me.codes.status(me.user_id, email=me.email))


@router.post("/auth/sign-in-codes/off/send")
async def send_sign_in_codes_off(me: MeDep) -> SignInCodeSentModel:
    """Turning codes off needs a code sent the same way."""
    return SignInCodeSentModel(sent_to=await me.codes.send_turn_off(me.user_id, email=me.email))


@router.post("/auth/sign-in-codes/off")
async def turn_off_sign_in_codes(body: SignInCodeBody, me: MeDep) -> SignInCodeStatusModel:
    await _keeping_count(me, me.codes.turn_off(me.user_id, body.code))
    return SignInCodeStatusModel.of(await me.codes.status(me.user_id, email=me.email))


class DigitalPinStatusModel(BaseModel):
    required: bool
    """The organization asks for the PIN before signatures."""
    is_set: bool
    locked: bool
    set_at: datetime | None

    @classmethod
    def of(cls, found: PinStatus) -> DigitalPinStatusModel:
        return cls(
            required=found.required, is_set=found.is_set, locked=found.locked, set_at=found.set_at
        )


class DigitalPinBody(BaseModel):
    pin: str = Field(min_length=4, max_length=8)
    current: str = Field(default="", max_length=8)
    """The current PIN, when changing one."""


@router.get("/auth/pin")
async def digital_pin_status(me: MeDep) -> DigitalPinStatusModel:
    return DigitalPinStatusModel.of(await me.pins.status(me.user_id))


@router.put("/auth/pin")
async def set_digital_pin(body: DigitalPinBody, me: MeDep) -> DigitalPinStatusModel:
    await _keeping_count(me, me.pins.set(me.user_id, pin=body.pin, current=body.current))
    return DigitalPinStatusModel.of(await me.pins.status(me.user_id))


# ---- the organization ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrgAdmin:
    actor: AdminActor
    tenant_id: UUID
    organization_code: str
    options: OrganizationSignInOptions
    single_sign_on: SingleSignOnSetup
    pins: DigitalPins
    pin_store: SqlDigitalPinStore
    session_members: Callable[[UUID], Awaitable[bool]]

    @property
    def editor(self) -> Editor:
        return Editor(user_id=self.actor.user_id, kind=self.actor.audit_kind)


async def get_org_admin(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
) -> AsyncIterator[OrgAdmin]:
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    record = await databases.registry.by_id(tenant_id)
    async with databases.tenant(tenant_id) as session:
        try:
            if principal.kind == "staff":
                actor = AdminActor(user_id=principal.user_id, is_staff=True, role=None)
            else:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": principal.user_id},
                )
                if role is None:
                    raise PermissionDeniedError("tenant access denied")
                actor = AdminActor(user_id=principal.user_id, is_staff=False, role=str(role))
            actor.require_administrator()
            audit = SqlAuditLog(session)
            options = SqlSignInOptionsStore(session)
            pin_store = SqlDigitalPinStore(session)

            async def member(user_id: UUID) -> bool:
                found = await session.scalar(
                    text("SELECT 1 FROM user_role WHERE user_id = :user"), {"user": user_id}
                )
                return found is not None

            yield OrgAdmin(
                actor=actor,
                tenant_id=tenant_id,
                organization_code=record.code,
                options=OrganizationSignInOptions(store=options, audit=audit),
                single_sign_on=SingleSignOnSetup(
                    store=SqlSamlSettingsStore(session),
                    reader=SignedSamlReader(),
                    audit=audit,
                    allow_http=settings.env == "local",
                ),
                pins=DigitalPins(
                    store=pin_store, hasher=runtime.hasher, options=options, audit=audit
                ),
                pin_store=pin_store,
                session_members=member,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


OrgAdminDep = Annotated[OrgAdmin, Depends(get_org_admin)]


class SignInOptionsModel(BaseModel):
    sms_codes: bool
    email_codes: bool
    digital_pin: bool
    pin_lockout: int
    pin_lockout_min: int
    pin_lockout_max: int
    updated_at: datetime | None

    @classmethod
    def of(cls, found: SignInOptions) -> SignInOptionsModel:
        return cls(
            sms_codes=found.sms_codes,
            email_codes=found.email_codes,
            digital_pin=found.digital_pin,
            pin_lockout=found.pin_lockout,
            pin_lockout_min=PIN_LOCKOUT_MIN,
            pin_lockout_max=PIN_LOCKOUT_MAX,
            updated_at=found.updated_at,
        )


class SignInOptionsBody(BaseModel):
    sms_codes: bool = False
    email_codes: bool = False
    digital_pin: bool = False
    pin_lockout: int = Field(default=5, ge=PIN_LOCKOUT_MIN, le=PIN_LOCKOUT_MAX)


@router.get("/tenants/{tenant_id}/sign-in-options", **SEE)
async def get_sign_in_options(admin: OrgAdminDep) -> SignInOptionsModel:
    return SignInOptionsModel.of(await admin.options.get())


@router.put("/tenants/{tenant_id}/sign-in-options", **CHANGE)
async def save_sign_in_options(body: SignInOptionsBody, admin: OrgAdminDep) -> SignInOptionsModel:
    """Takes effect at once: a way that is switched off stops being offered at sign-in."""
    return SignInOptionsModel.of(
        await admin.options.save(
            admin.editor,
            admin.tenant_id,
            sms_codes=body.sms_codes,
            email_codes=body.email_codes,
            digital_pin=body.digital_pin,
            pin_lockout=body.pin_lockout,
        )
    )


class SingleSignOnModel(BaseModel):
    enabled: bool
    idp_entity_id: str
    idp_sso_url: str
    idp_certificate: str
    """The identity provider's public signing certificate (not a secret)."""
    certificate_subject: str
    certificate_expires_at: datetime | None
    require_saml: bool
    sp_entity_id: str
    """Ours, for the identity provider's setup."""
    acs_url: str
    metadata_url: str
    updated_at: datetime | None


class SingleSignOnBody(BaseModel):
    enabled: bool = False
    idp_entity_id: str = Field(default="", max_length=300)
    idp_sso_url: str = Field(default="", max_length=1000)
    idp_certificate: str = Field(default="", max_length=10_000)
    require_saml: bool = False


def _sso(admin: OrgAdmin, found: SamlSettings, settings: Settings) -> SingleSignOnModel:
    entity, acs, metadata = sp_addresses(settings.bff_public_url, admin.organization_code)
    info = None
    if found.idp_certificate:
        try:
            info = admin.single_sign_on.certificate(found.idp_certificate)
        except ConnectError:
            info = None
    return SingleSignOnModel(
        enabled=found.enabled,
        idp_entity_id=found.idp_entity_id,
        idp_sso_url=found.idp_sso_url,
        idp_certificate=found.idp_certificate,
        certificate_subject=info.subject if info else "",
        certificate_expires_at=info.not_after if info else None,
        require_saml=found.require_saml,
        sp_entity_id=entity,
        acs_url=acs,
        metadata_url=metadata,
        updated_at=found.updated_at,
    )


@router.get("/tenants/{tenant_id}/single-sign-on", **SEE)
async def get_single_sign_on(
    admin: OrgAdminDep, settings: Annotated[Settings, Depends(get_request_settings)]
) -> SingleSignOnModel:
    return _sso(admin, await admin.single_sign_on.get(), settings)


@router.put("/tenants/{tenant_id}/single-sign-on", **CHANGE)
async def save_single_sign_on(
    body: SingleSignOnBody,
    admin: OrgAdminDep,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> SingleSignOnModel:
    """Single sign-on never creates accounts: a person must be invited first, and their
    email at the identity provider must match their account here."""
    saved = await admin.single_sign_on.save(
        admin.editor,
        admin.tenant_id,
        enabled=body.enabled,
        idp_entity_id=body.idp_entity_id,
        idp_sso_url=body.idp_sso_url,
        idp_certificate=body.idp_certificate,
        require_saml=body.require_saml,
    )
    return _sso(admin, saved, settings)


class PersonPinModel(BaseModel):
    user_id: UUID
    locked: bool


@router.get("/tenants/{tenant_id}/people-pins", **PEOPLE_CHANGE)
async def people_pins(admin: OrgAdminDep) -> list[PersonPinModel]:
    """Who has a digital PIN and whether it is locked. Never the PIN."""
    states = await admin.pin_store.states()
    return [PersonPinModel(user_id=user, locked=locked) for user, locked in states.items()]


@router.delete("/tenants/{tenant_id}/people/{user_id}/pin", status_code=204, **PEOPLE_CHANGE)
async def clear_person_pin(user_id: UUID, admin: OrgAdminDep) -> None:
    """Clear a forgotten or locked PIN. The person sets a new one; nobody else can."""
    if not await admin.session_members(user_id):
        raise NotFoundError("person not found")
    await admin.pins.clear(by=admin.actor.user_id, by_kind=admin.actor.audit_kind, user_id=user_id)
