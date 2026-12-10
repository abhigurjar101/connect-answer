"""In-memory Voice AI calls for tests, and a `World` with calls wired as the hosts wire
them. Synthetic data only."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.integrations.ports import CallReport, OutboundCall, OutboundVoice
from connect.modules.contacts.domain.people import ChannelConsent
from connect.modules.intake.application.calls import IntakeCalls, wire_calls
from connect.modules.intake.application.ports import CallReader
from connect.modules.intake.domain.calls import CallPurpose, CallSettings, Delivered, VoiceCall
from connect.modules.intake.infrastructure.call_simulator import RuleCallExtractor, SimulatedVoice
from connect.modules.intake.tests.fakes import TENANT, World


class MemoryCalls:
    """Implements `CallStore` in memory."""

    def __init__(self) -> None:
        self.rows: dict[UUID, VoiceCall] = {}
        self.saved: dict[UUID, CallSettings] = {}

    async def add(self, call: VoiceCall) -> None:
        self.rows[call.id] = call

    async def save(self, call: VoiceCall) -> None:
        self.rows[call.id] = call

    async def get(self, tenant_id: UUID, call_id: UUID) -> VoiceCall | None:
        found = self.rows.get(call_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[VoiceCall]:
        return sorted(
            (c for c in self.rows.values() if c.tenant_id == tenant_id and c.case_id == case_id),
            key=lambda c: (c.created_at, c.attempt),
            reverse=True,
        )

    async def active(self, tenant_id: UUID) -> builtins.list[VoiceCall]:
        return sorted(
            (
                c
                for c in self.rows.values()
                if c.tenant_id == tenant_id and c.state in ("queued", "placed")
            ),
            key=lambda c: c.created_at,
        )

    async def placed_since(
        self, tenant_id: UUID, purpose: CallPurpose, key: str, since: datetime
    ) -> int:
        return sum(
            1
            for c in self.rows.values()
            if c.tenant_id == tenant_id
            and c.purpose == purpose
            and c.number_key == key
            and c.placed_at is not None
            and c.placed_at >= since
        )

    async def settings(self, tenant_id: UUID) -> CallSettings:
        return self.saved.get(tenant_id, CallSettings())

    async def save_settings(self, tenant_id: UUID, settings: CallSettings, by: UUID) -> None:
        self.saved[tenant_id] = settings


class MemoryDeliveries:
    """Implements `Deliveries` in memory: delivered orders by contact."""

    def __init__(self) -> None:
        self.rows: dict[UUID, list[Delivered]] = {}

    async def delivered(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Delivered]:
        return list(self.rows.get(contact_id, []))


class HeldVoice:
    """A voice provider whose calls stay running until a test says how they ended."""

    def __init__(self) -> None:
        self.placed: list[OutboundCall] = []
        self.reports: dict[str, CallReport] = {}

    def start(self, call: OutboundCall) -> str:
        self.placed.append(call)
        call_id = f"held-{len(self.placed)}"
        self.reports[call_id] = CallReport(progress="in_progress")
        return call_id

    def report(self, provider_call_id: str) -> CallReport:
        return self.reports[provider_call_id]


def with_calls(
    world: World,
    *,
    voice: OutboundVoice | None = None,
    reader: CallReader | None = None,
    settings: CallSettings | None = None,
    deliveries: MemoryDeliveries | None = None,
) -> tuple[IntakeCalls, MemoryCalls, OutboundVoice | None]:
    """Wire the calls on the world's engine, as the hosts do. By default the local
    simulator places the calls and fixed patterns read them; every purpose is on."""
    store = MemoryCalls()
    store.saved[TENANT] = settings or CallSettings(
        patient_schedule=True, payer_benefits=True, payer_auth_status=True
    )
    used = voice if voice is not None else SimulatedVoice()
    outside = replace(world.outside, voice=used, call_reader=reader or RuleCallExtractor())
    service = wire_calls(
        world.engine,
        world.store,
        store,
        outside,
        contacts=world.contacts,
        deliveries=deliveries,
        now=lambda: world.clock,
    )
    return service, store, used


async def phone_consent(
    world: World, patient_id: UUID, number: str = "5550100142", *, written: bool = False
) -> None:
    """The patient agreed to calls, with a phone number on file; `written`: in writing, on
    the signed form. Synthetic."""
    consent = ChannelConsent(
        call=True,
        call_written=written,
        call_written_source="signed_form" if written else "",
        call_wording_version="consent.v1" if written else "",
    )
    await world.contact_store.save_consent(TENANT, patient_id, consent)
    person = world.contact_store.rows[patient_id]
    world.contact_store.rows[patient_id] = replace(person, phone=number)
