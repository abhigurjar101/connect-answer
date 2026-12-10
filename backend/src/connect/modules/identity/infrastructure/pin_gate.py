"""The digital PIN check other routes ask for (`platform/auth/digital_pin.py`), and the
adapter that sends one-time codes through the text and email ports.

The gate works in its own transaction on the organization's database and commits it before
it answers, so a wrong try is counted even though the guarded request then fails.
"""

from __future__ import annotations

from uuid import UUID

from connect.integrations.ports import EmailSender, PatientMessaging
from connect.modules.identity.application.digital_pin import DigitalPins
from connect.modules.identity.application.ports import PasswordHasher
from connect.modules.identity.domain.sign_in_codes import CodeChannel
from connect.modules.identity.infrastructure.sign_in_stores import (
    SqlDigitalPinStore,
    SqlSignInOptionsStore,
)
from connect.platform.auth.pin_verdict import PinVerdict
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases


class SqlDigitalPinGate:
    def __init__(self, settings: Settings, hasher: PasswordHasher) -> None:
        self._settings = settings
        self._hasher = hasher

    async def confirm(
        self, *, tenant_id: UUID, user_id: UUID, pin: str | None, purpose: str
    ) -> PinVerdict:
        async with get_databases(self._settings).tenant(tenant_id) as session:
            try:
                check = await DigitalPins(
                    store=SqlDigitalPinStore(session),
                    hasher=self._hasher,
                    options=SqlSignInOptionsStore(session),
                    audit=SqlAuditLog(session),
                ).confirm(user_id, pin, purpose=purpose)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return PinVerdict(answer=check.outcome, tries_left=check.tries_left)


class PortCodeSender:
    """Texts through the messaging provider, emails through the account email sender."""

    def __init__(self, *, texts: PatientMessaging | None, email: EmailSender | None) -> None:
        self._texts = texts
        self._email = email

    def send(self, *, channel: CodeChannel, to: str, text: str, reference: str) -> None:
        if channel == "sms":
            if self._texts is None:
                raise ServiceUnavailableError("text messages are not set up yet")
            self._texts.send(
                channel="sms", to=to, body=text, idempotency_key=f"sign-in-code-{reference}"
            )
            return
        if self._email is None:
            raise ServiceUnavailableError("email is not set up yet")
        self._email.send(to=to, subject="Your Connect Answer code", body=text)
