"""A payer's other details (the old Insurance Provider and Billing Payer fields) and the
organization's settings for the eligibility provider's payers. All names are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.coverage.application.eligibility_payers import EligibilityPayerSettings
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.domain.eligibility_payers import EligibilityPayerSetting
from connect.modules.coverage.domain.payer_details import clean_payer_details
from connect.modules.coverage.domain.payers import Payer, payer_record_id
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def test_details_keep_known_fields_of_their_kind_and_drop_empty_ones() -> None:
    kept = clean_payer_details(
        {
            "tax_type": "  EIN ",
            "edi_837p": True,
            "edi_835": False,
            "group": "",
            "status_after_days": 30,
            "par_fields": ["input:Member name", "check:Signed", "input:Member name"],
        },
        "Example Health",
    )
    assert kept == {
        "tax_type": "EIN",
        "edi_837p": True,
        "status_after_days": 30,
        "par_fields": ["input:Member name", "check:Signed"],
    }
    with pytest.raises(ValidationError):
        clean_payer_details({"favourite_colour": "blue"}, "Example Health")
    with pytest.raises(ValidationError):
        clean_payer_details({"status_after_days": "thirty"}, "Example Health")
    with pytest.raises(ValidationError):
        clean_payer_details({"par_fields": ["dropdown:Plan"]}, "Example Health")


async def test_a_change_keeps_the_details_unless_it_sends_them() -> None:
    store = MemoryPayerStore()
    payers = PayerService(store)
    await payers.add(TENANT, Payer("EXH", "Example Health", details={"tax_type": "EIN"}))
    kept = await payers.change(
        TENANT, "EXH", Payer("EXH", "Example Health Plan"), keep_details=True
    )
    assert kept.details == {"tax_type": "EIN"} and kept.name == "Example Health Plan"
    changed = await payers.change(
        TENANT, "EXH", Payer("EXH", "Example Health Plan", details={"group": "G1"})
    )
    assert changed.details == {"group": "G1"}
    (listed,) = await payers.replace_all(TENANT, [replace(changed, details={})])
    assert listed.details == {"group": "G1"}, "a list saved without details keeps them"
    assert changed.record_id == payer_record_id("EXH") == payer_record_id(" EXH ")


class MemorySettings:
    def __init__(self) -> None:
        self.rows: dict[str, EligibilityPayerSetting] = {}

    async def settings(self, tenant_id: UUID) -> list[EligibilityPayerSetting]:
        return list(self.rows.values())

    async def setting(self, tenant_id: UUID, payer_id: str) -> EligibilityPayerSetting | None:
        return self.rows.get(payer_id)

    async def save(self, tenant_id: UUID, setting: EligibilityPayerSetting) -> None:
        self.rows[setting.payer_id] = setting


async def test_eligibility_payers_are_added_once_and_their_options_saved() -> None:
    store = MemorySettings()
    service = EligibilityPayerSettings(store, now=lambda: NOW)
    added = await service.add(
        TENANT, PERSON, EligibilityPayerSetting("LOCAL1", NOW, name="Local Plan", payer_type="C")
    )
    assert added.own and added.updated_by == PERSON
    with pytest.raises(ConflictError):
        await service.add(TENANT, PERSON, EligibilityPayerSetting("LOCAL1", NOW, name="Again"))
    with pytest.raises(ValidationError):
        await service.add(TENANT, PERSON, EligibilityPayerSetting("LOCAL2", NOW))
    saved = await service.save(
        TENANT,
        PERSON,
        EligibilityPayerSetting("00192", NOW, name="ignored", patient_search="MID_DOB"),
    )
    assert not saved.own and saved.patient_search == "MID_DOB" and saved.name == ""
    assert {s.payer_id for s in await service.settings(TENANT)} == {"LOCAL1", "00192"}
