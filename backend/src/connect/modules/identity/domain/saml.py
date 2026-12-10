"""SAML single sign-on for one organization (service-provider initiated).

The organization's administrator enters its identity provider's entity id, its sign-in
address and its signing certificate. A person who chooses "Sign in with your organization"
is sent to that address with a request; the identity provider sends back a signed assertion.
The assertion is accepted only when every check here passes, and only for a person who
already has an account in the organization: single sign-on never creates anyone.

"Require single sign-on" is off by default. When on, passwords and passkeys stop working for
everyone except the owner, who keeps them so the organization cannot be locked out by a
broken identity provider.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

from connect.platform.common.errors import ValidationError

CLOCK_SKEW = timedelta(minutes=2)
REQUEST_LIFETIME = timedelta(minutes=10)
# An assertion is not accepted for longer than this after it was issued, whatever it says.
MAX_ASSERTION_AGE = timedelta(minutes=10)
ENTITY_ID_MAX = 300
CERTIFICATE_MAX = 10_000


@dataclass(frozen=True, slots=True)
class SamlSettings:
    enabled: bool = False
    idp_entity_id: str = ""
    idp_sso_url: str = ""
    idp_certificate: str = ""
    require_saml: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def ready(self) -> bool:
        return (
            self.enabled
            and bool(self.idp_entity_id)
            and bool(self.idp_sso_url)
            and bool(self.idp_certificate)
        )


def check_saml_settings(
    *,
    enabled: bool,
    idp_entity_id: str,
    idp_sso_url: str,
    idp_certificate: str,
    require_saml: bool,
    allow_http: bool = False,
) -> SamlSettings:
    entity = idp_entity_id.strip()
    url = idp_sso_url.strip()
    certificate = idp_certificate.strip()
    if len(entity) > ENTITY_ID_MAX:
        raise ValidationError(f"the entity id is at most {ENTITY_ID_MAX} characters")
    if len(certificate) > CERTIFICATE_MAX:
        raise ValidationError("the certificate is too long")
    if url:
        parts = urlsplit(url)
        schemes = ("https", "http") if allow_http else ("https",)
        if parts.scheme not in schemes or not parts.netloc or len(url) > 1000:
            raise ValidationError("the sign-in address must start with https://")
    if enabled and not (entity and url and certificate):
        raise ValidationError(
            "fill in the entity id, the sign-in address and the certificate before turning "
            "single sign-on on"
        )
    if require_saml and not enabled:
        raise ValidationError("turn single sign-on on before requiring it")
    return SamlSettings(
        enabled=enabled,
        idp_entity_id=entity,
        idp_sso_url=url,
        idp_certificate=certificate,
        require_saml=require_saml,
    )


@dataclass(frozen=True, slots=True)
class SamlAssertion:
    """What a verified assertion says. Read only from the signed part."""

    assertion_id: str
    issuer: str
    issue_instant: datetime | None
    name_id: str
    audiences: tuple[str, ...]
    not_before: datetime | None
    not_on_or_after: datetime | None
    # From the bearer SubjectConfirmationData.
    recipient: str
    in_response_to: str
    confirmation_not_on_or_after: datetime | None
    attributes: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])

    @property
    def email(self) -> str:
        """The NameID when it is an email address, otherwise a common email attribute."""
        if "@" in self.name_id:
            return self.name_id.strip().lower()
        for name in (
            "email",
            "mail",
            "emailaddress",
            "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
            "urn:oid:0.9.2342.19200300.100.1.3",
        ):
            for key, values in self.attributes.items():
                if key.lower() == name and values and "@" in values[0]:
                    return values[0].strip().lower()
        return ""


def assertion_problem(
    assertion: SamlAssertion,
    *,
    expected_issuer: str,
    sp_entity_id: str,
    acs_url: str,
    request_id: str,
    now: datetime,
) -> str | None:
    """Why this assertion cannot be accepted, or None. Short reasons for the log only."""
    if assertion.issuer != expected_issuer:
        return "issuer"
    if sp_entity_id not in assertion.audiences:
        return "audience"
    if assertion.recipient != acs_url:
        return "recipient"
    if assertion.in_response_to != request_id:
        return "in_response_to"
    if assertion.not_before is not None and now + CLOCK_SKEW < assertion.not_before:
        return "not_yet_valid"
    if assertion.not_on_or_after is not None and now - CLOCK_SKEW >= assertion.not_on_or_after:
        return "expired"
    if assertion.confirmation_not_on_or_after is None:
        return "no_confirmation_time"
    if now - CLOCK_SKEW >= assertion.confirmation_not_on_or_after:
        return "expired"
    if assertion.issue_instant is not None and now - assertion.issue_instant > MAX_ASSERTION_AGE:
        return "too_old"
    if not assertion.assertion_id:
        return "no_id"
    if not assertion.email:
        return "no_email"
    return None


def replay_until(assertion: SamlAssertion, now: datetime) -> datetime:
    """How long the assertion's id is remembered so it cannot be used twice."""
    ends = [
        moment
        for moment in (assertion.not_on_or_after, assertion.confirmation_not_on_or_after)
        if moment is not None
    ]
    latest = max(ends) if ends else now
    return max(latest + CLOCK_SKEW, now + MAX_ASSERTION_AGE)
