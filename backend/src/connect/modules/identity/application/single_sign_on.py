"""The organization's own sign-in options and SAML single sign-on.

- `OrganizationSignInOptions`: which one-time code ways are allowed (text, email) and the
  digital PIN switch with its lockout count. All off by default.
- `SingleSignOnSetup`: the identity provider's entity id, sign-in address and certificate,
  on/off, and "require single sign-on". The certificate is checked before it is saved.
- `SamlSignIn`: a returned assertion, checked (signature by the reader, then issuer,
  audience, recipient, request, times and replay here) and matched to an existing, active
  member by email. It never creates an account and never changes anyone's role.

Every change goes to the audit log with labels only: no certificate, no assertion, no email.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.identity.application.ports import AuthEventLog, UserRepository
from connect.modules.identity.domain.saml import (
    SamlAssertion,
    SamlSettings,
    assertion_problem,
    check_saml_settings,
    replay_until,
)
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.sign_in_codes import SignInOptions, check_options
from connect.modules.identity.domain.user import User
from connect.platform.audit import ActorKind, AuditLog, AuditRecord
from connect.platform.common.time import utcnow

SAML_PASSED = "saml_passed"
SAML_FAILED = "saml_failed"


class SignInOptionsStore(Protocol):
    async def get(self) -> SignInOptions: ...

    async def save(
        self, tenant_id: UUID, options: SignInOptions, *, by: UUID, now: datetime
    ) -> None: ...


class SamlSettingsStore(Protocol):
    async def get(self) -> SamlSettings: ...

    async def save(
        self, tenant_id: UUID, settings: SamlSettings, *, by: UUID, now: datetime
    ) -> None: ...


class AssertionLedger(Protocol):
    async def remember(self, assertion_id: str, *, now: datetime, until: datetime) -> bool:
        """False when this assertion was seen before (a replay)."""
        ...


@dataclass(frozen=True, slots=True)
class CertificateInfo:
    subject: str
    not_after: datetime


class SamlResponseReader(Protocol):
    def certificate(self, pem: str) -> CertificateInfo:
        """Raises ValidationError when it is not a usable certificate."""
        ...

    def read(self, encoded_response: str, *, certificate: str) -> SamlAssertion:
        """Decode the response, check its status and the assertion's signature with this
        certificate, and return what the signed assertion says. Raises SamlRejected."""
        ...


class SamlRejected(Exception):
    """A response that cannot be used. The reason is for the log, never the page."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Editor:
    user_id: UUID
    kind: ActorKind


class OrganizationSignInOptions:
    def __init__(
        self,
        *,
        store: SignInOptionsStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._audit = audit
        self._clock = clock or utcnow

    async def get(self) -> SignInOptions:
        return await self._store.get()

    async def save(
        self,
        editor: Editor,
        tenant_id: UUID,
        *,
        sms_codes: bool,
        email_codes: bool,
        digital_pin: bool,
        pin_lockout: int,
    ) -> SignInOptions:
        before = await self._store.get()
        wanted = check_options(
            sms_codes=sms_codes,
            email_codes=email_codes,
            digital_pin=digital_pin,
            pin_lockout=pin_lockout,
        )
        now = self._clock()
        await self._store.save(tenant_id, wanted, by=editor.user_id, now=now)
        detail: dict[str, str | int | bool | None] = {
            name: getattr(wanted, name)
            for name in ("sms_codes", "email_codes", "digital_pin", "pin_lockout")
            if getattr(before, name) != getattr(wanted, name)
        }
        if detail:
            await self._audit.record(
                AuditRecord(
                    actor_kind=editor.kind,
                    actor_id=editor.user_id,
                    action="sign_in_options.change",
                    target_type="organization",
                    target_id=str(tenant_id),
                    detail=detail,
                )
            )
        return replace(wanted, updated_at=now, updated_by=editor.user_id)


class SingleSignOnSetup:
    def __init__(
        self,
        *,
        store: SamlSettingsStore,
        reader: SamlResponseReader,
        audit: AuditLog,
        allow_http: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._reader = reader
        self._audit = audit
        self._allow_http = allow_http
        self._clock = clock or utcnow

    async def get(self) -> SamlSettings:
        return await self._store.get()

    def certificate(self, pem: str) -> CertificateInfo | None:
        return self._reader.certificate(pem) if pem.strip() else None

    async def save(
        self,
        editor: Editor,
        tenant_id: UUID,
        *,
        enabled: bool,
        idp_entity_id: str,
        idp_sso_url: str,
        idp_certificate: str,
        require_saml: bool,
    ) -> SamlSettings:
        wanted = check_saml_settings(
            enabled=enabled,
            idp_entity_id=idp_entity_id,
            idp_sso_url=idp_sso_url,
            idp_certificate=idp_certificate,
            require_saml=require_saml,
            allow_http=self._allow_http,
        )
        if wanted.idp_certificate:
            self._reader.certificate(wanted.idp_certificate)
        before = await self._store.get()
        now = self._clock()
        await self._store.save(tenant_id, wanted, by=editor.user_id, now=now)
        detail: dict[str, str | int | bool | None] = {}
        if before.enabled != wanted.enabled:
            detail["enabled"] = wanted.enabled
        if before.require_saml != wanted.require_saml:
            detail["require_saml"] = wanted.require_saml
        if before.idp_entity_id != wanted.idp_entity_id:
            detail["entity_id_changed"] = True
        if before.idp_sso_url != wanted.idp_sso_url:
            detail["sign_in_address_changed"] = True
        if before.idp_certificate != wanted.idp_certificate:
            detail["certificate_changed"] = True
        if detail:
            await self._audit.record(
                AuditRecord(
                    actor_kind=editor.kind,
                    actor_id=editor.user_id,
                    action="single_sign_on.change",
                    target_type="organization",
                    target_id=str(tenant_id),
                    detail=detail,
                )
            )
        return replace(wanted, updated_at=now, updated_by=editor.user_id)


SamlOutcome = Literal["passed", "rejected", "no_account"]


@dataclass(frozen=True, slots=True)
class SamlResult:
    outcome: SamlOutcome
    user: User | None = None
    reason: str = ""


class SamlSignIn:
    def __init__(
        self,
        *,
        settings: SamlSettingsStore,
        reader: SamlResponseReader,
        ledger: AssertionLedger,
        users: UserRepository,
        events: AuthEventLog,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._reader = reader
        self._ledger = ledger
        self._users = users
        self._events = events
        self._audit = audit
        self._clock = clock or utcnow

    async def execute(
        self,
        encoded_response: str,
        *,
        sp_entity_id: str,
        acs_url: str,
        request_id: str,
        client_key: str,
    ) -> SamlResult:
        now = self._clock()
        config = await self._settings.get()
        if not config.ready:
            return await self._fail("not_set_up", client_key, now)
        try:
            assertion = self._reader.read(encoded_response, certificate=config.idp_certificate)
        except SamlRejected as rejected:
            return await self._fail(rejected.reason, client_key, now)
        problem = assertion_problem(
            assertion,
            expected_issuer=config.idp_entity_id,
            sp_entity_id=sp_entity_id,
            acs_url=acs_url,
            request_id=request_id,
            now=now,
        )
        if problem is not None:
            return await self._fail(problem, client_key, now)
        if not await self._ledger.remember(
            assertion.assertion_id, now=now, until=replay_until(assertion, now)
        ):
            return await self._fail("replay", client_key, now)
        user = await self._users.get_by_email(assertion.email)
        if user is None or not user.is_active or not user.is_verified:
            # Never created here: an administrator invites the person first.
            await self._event(SAML_FAILED, None, assertion.email, client_key, now)
            return SamlResult("no_account", reason="no_account")
        await self._event(SAML_PASSED, user.id, assertion.email, client_key, now)
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=user.id,
                action="single_sign_on.signed_in",
                target_type="person",
                target_id=str(user.id),
            )
        )
        return SamlResult("passed", user=user)

    async def _fail(self, reason: str, client_key: str, now: datetime) -> SamlResult:
        await self._event(SAML_FAILED, None, "", client_key, now)
        return SamlResult("rejected", reason=reason)

    async def _event(
        self, kind: str, user_id: UUID | None, email: str, client_key: str, now: datetime
    ) -> None:
        await self._events.record(
            event_type=kind,
            user_id=user_id,
            subject_hash=hash_key(email) if email else "",
            client_hash=hash_key(client_key),
            occurred_at=now,
        )
