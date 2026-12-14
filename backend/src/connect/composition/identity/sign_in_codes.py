"""Wiring for one-time sign-in codes and the digital PIN check, shared by the API and BFF.

Texts go through the messaging provider (Twilio when configured; locally the simulated
outbox, so nothing leaves a developer's machine), emails through the account email sender.
"""

from __future__ import annotations

from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.wiring import build_provider
from connect.modules.identity.application.ports import PasswordHasher
from connect.modules.identity.infrastructure.pin_gate import PortCodeSender, SqlDigitalPinGate
from connect.platform.config.settings import Settings


def build_code_sender(settings: Settings) -> PortCodeSender:
    texts, _status = build_provider(settings)
    return PortCodeSender(texts=texts, email=build_email_sender(settings))


def build_pin_gate(settings: Settings, hasher: PasswordHasher) -> SqlDigitalPinGate:
    return SqlDigitalPinGate(settings, hasher)
