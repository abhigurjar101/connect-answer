"""The ticket between the password step and the code step of a sign-in (D39).

After a correct password, a person with an authenticator gets this instead of a session. It
names the organization and person, is bound to the Hydra login challenge it was issued for,
lasts five minutes, and is signed with the server's key, so it cannot be made up, moved to
another sign-in, or kept for later. It proves the password only; the code step decides.

A *setup* ticket is the same for a person whose organization requires two-step sign-in and
who has no authenticator yet: it lets them add one during this sign-in, and only that. It is
signed for its own purpose, so neither kind can stand in for the other.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from connect.platform.security.secrets import SecretBox

LIFETIME = timedelta(minutes=5)
# Adding an app to a phone takes longer than typing a code.
SETUP_LIFETIME = timedelta(minutes=15)
_PURPOSE = "bff-mfa-ticket"
_SETUP_PURPOSE = "bff-mfa-setup-ticket"


@dataclass(frozen=True, slots=True)
class Ticket:
    tenant_id: UUID
    tenant_key: str
    user_id: UUID


def _challenge(login_challenge: str) -> str:
    return hashlib.sha256(login_challenge.encode("utf-8")).hexdigest()


def issue(
    box: SecretBox, ticket: Ticket, *, login_challenge: str, now: datetime, setup: bool = False
) -> str:
    expires = int((now + (SETUP_LIFETIME if setup else LIFETIME)).timestamp())
    payload = "|".join(
        (
            str(ticket.tenant_id),
            ticket.tenant_key,
            str(ticket.user_id),
            _challenge(login_challenge),
            str(expires),
        )
    )
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{encoded}.{box.sign(_SETUP_PURPOSE if setup else _PURPOSE, payload)}"


def read(
    box: SecretBox, value: str, *, login_challenge: str, now: datetime, setup: bool = False
) -> Ticket | None:
    """The ticket, or None when it is forged, expired or for another sign-in."""
    encoded, _, signature = value.partition(".")
    try:
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    except ValueError, UnicodeDecodeError:
        return None
    purpose = _SETUP_PURPOSE if setup else _PURPOSE
    if not signature or not box.verify(purpose, payload, signature):
        return None
    parts = payload.split("|")
    if len(parts) != 5:
        return None
    tenant_id, tenant_key, user_id, challenge, expires = parts
    if challenge != _challenge(login_challenge) or int(expires) < int(now.timestamp()):
        return None
    try:
        return Ticket(tenant_id=UUID(tenant_id), tenant_key=tenant_key, user_id=UUID(user_id))
    except ValueError:
        return None
