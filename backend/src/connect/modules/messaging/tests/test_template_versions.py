"""Template version history and approval (C0345 doctor templates, C0346 patient templates),
in memory. The switch "new wording is used only once approved" is off by default: saving
works as it always did. Invented wording only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.template_versions import ApprovalSetting, TemplateVersion
from connect.modules.messaging.domain.templates import Template, TemplateDef
from connect.modules.messaging.tests.fakes import FixedReach, MemoryMessagingStore
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
WRITER = UUID("33333333-3333-4333-8333-333333333331")
APPROVER = UUID("33333333-3333-4333-8333-333333333332")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)

DOCTOR = TemplateDef(
    owner="intake",
    key="doctor_request",
    channel="fax",
    label="Request to the doctor",
    audience="doctor",
    built_in="Please send the order for {patient_name}.",
    fields=("patient_name",),
    known={"patient_name": "Patient"},
    refusal="{field} cannot go here",
    owner_name="Intake",
)
PATIENT = TemplateDef(
    owner="intake",
    key="order_received",
    channel="text",
    label="We received your order",
    audience="patient",
    built_in="{client_name}: we got your order. Reply STOP to stop.",
    fields=("client_name",),
    known={"client_name": "Business"},
    refusal="{field} cannot go here",
    owner_name="Intake",
    needs_stop=True,
)


class MemoryVersions:
    def __init__(self) -> None:
        self.kept: dict[tuple[UUID, str, str, str, int], TemplateVersion] = {}
        self.settings: dict[UUID, ApprovalSetting] = {}

    def _of(self, t: UUID, o: str, k: str, c: str) -> list[TemplateVersion]:
        return sorted(
            (
                v
                for v in self.kept.values()
                if (v.tenant_id, v.owner, v.key, v.channel) == (t, o, k, c)
            ),
            key=lambda v: -v.version,
        )

    async def latest(self, tenant_id: UUID, owner: str, key: str, channel: str):
        found = self._of(tenant_id, owner, key, channel)
        return found[0] if found else None

    async def add_version(self, version: TemplateVersion) -> None:
        ident = (version.tenant_id, version.owner, version.key, version.channel, version.version)
        assert ident not in self.kept
        self.kept[ident] = version

    async def save_version(self, version: TemplateVersion) -> None:
        ident = (version.tenant_id, version.owner, version.key, version.channel, version.version)
        assert ident in self.kept
        self.kept[ident] = version

    async def versions(self, tenant_id: UUID, owner: str, key: str, channel: str):
        return self._of(tenant_id, owner, key, channel)

    async def in_use(self, tenant_id: UUID) -> list[TemplateVersion]:
        return [v for v in self.kept.values() if v.tenant_id == tenant_id and v.state == "in_use"]

    async def setting(self, tenant_id: UUID) -> ApprovalSetting | None:
        return self.settings.get(tenant_id)

    async def save_setting(self, setting: ApprovalSetting) -> None:
        self.settings[setting.tenant_id] = setting


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


class Rig:
    def __init__(self, *, versions: bool = True) -> None:
        self.store = MemoryMessagingStore()
        self.versions = MemoryVersions()
        self.audit = Audit()
        self.service = MessagingService(
            self.store,
            FixedReach(),
            templates=(DOCTOR, PATIENT),
            now=lambda: NOW,
            versions=self.versions if versions else None,
            audit=self.audit,
        )

    async def live(self, d: TemplateDef) -> Template | None:
        return await self.service.saved_template(TENANT, d.owner, d.key, d.channel)


async def test_switch_off_every_save_is_used_at_once_and_kept_as_a_version() -> None:
    rig = Rig()
    assert not (await rig.service.template_versions.setting(TENANT)).approved_only
    await rig.service.save_template(
        TENANT, "intake", "doctor_request", "fax", "First {patient_name}", by=WRITER
    )
    view = await rig.service.save_template(
        TENANT, "intake", "doctor_request", "fax", "Second {patient_name}", by=WRITER
    )
    assert view.saved is not None and view.saved.body == "Second {patient_name}"
    live = await rig.live(DOCTOR)
    assert live is not None and (live.body, live.version) == ("Second {patient_name}", 2)
    versions = await rig.service.template_versions.versions(
        TENANT, "intake", "doctor_request", "fax"
    )
    assert [(v.version, v.state) for v in versions] == [(2, "in_use"), (1, "replaced")]
    assert versions[0].saved_by == WRITER and versions[0].saved_at == NOW


async def test_a_module_save_through_put_template_is_kept_too() -> None:
    rig = Rig()
    await rig.service.put_template(
        Template(
            TENANT, "intake", "order_received", "text", "Hi. Reply STOP to stop.", 1, NOW, WRITER
        )
    )
    versions = await rig.service.template_versions.versions(
        TENANT, "intake", "order_received", "text"
    )
    assert [v.version for v in versions] == [1]
    assert (await rig.live(PATIENT)) is not None


async def test_approval_is_by_another_person_and_is_recorded() -> None:
    rig = Rig()
    await rig.service.save_template(
        TENANT, "intake", "order_received", "text", "Hello. Reply STOP to stop.", by=WRITER
    )
    with pytest.raises(PermissionDeniedError):
        await rig.service.template_versions.approve(
            TENANT, WRITER, "intake", "order_received", "text", 1
        )
    approved = await rig.service.template_versions.approve(
        TENANT, APPROVER, "intake", "order_received", "text", 1, "Read it"
    )
    assert approved.approved_by == APPROVER and approved.approval_note == "Read it"
    with pytest.raises(ConflictError):
        await rig.service.template_versions.approve(
            TENANT, APPROVER, "intake", "order_received", "text", 1
        )
    assert rig.audit.entries[-1].action == "messaging.template.approved"


async def test_switch_on_needs_the_preview_then_a_change_waits_until_approved() -> None:
    rig = Rig()
    versions = rig.service.template_versions
    await rig.service.save_template(
        TENANT, "intake", "doctor_request", "fax", "Old {patient_name}", by=WRITER
    )
    preview = await versions.preview(TENANT)
    assert [(v.key, v.version) for v in preview.unapproved] == [("doctor_request", 1)]
    with pytest.raises(ValidationError):
        await versions.switch(TENANT, APPROVER, approved_only=True, previewed=None)
    with pytest.raises(ConflictError):
        await versions.switch(TENANT, APPROVER, approved_only=True, previewed=5)
    await versions.switch(TENANT, APPROVER, approved_only=True, previewed=1)
    assert rig.audit.entries[-1].action == "messaging.templates.approval_switched"

    view = await rig.service.save_template(
        TENANT, "intake", "doctor_request", "fax", "New {patient_name}", by=WRITER
    )
    assert view.saved is not None and view.saved.body == "Old {patient_name}"
    live = await rig.live(DOCTOR)
    assert live is not None and live.body == "Old {patient_name}"
    kept = await versions.versions(TENANT, "intake", "doctor_request", "fax")
    assert [(v.version, v.state) for v in kept] == [(2, "waiting"), (1, "in_use")]

    await versions.approve(TENANT, APPROVER, "intake", "doctor_request", "fax", 2)
    live = await rig.live(DOCTOR)
    assert live is not None and (live.body, live.version) == ("New {patient_name}", 2)
    kept = await versions.versions(TENANT, "intake", "doctor_request", "fax")
    assert [(v.version, v.state) for v in kept] == [(2, "in_use"), (1, "replaced")]


async def test_without_a_version_store_saving_is_as_before() -> None:
    rig = Rig(versions=False)
    view = await rig.service.save_template(
        TENANT, "intake", "doctor_request", "fax", "Words {patient_name}", by=WRITER
    )
    assert view.saved is not None and view.saved.version == 1
    with pytest.raises(ServiceUnavailableError):
        _ = rig.service.template_versions
    assert replace(view.saved, body="x").body == "x"
