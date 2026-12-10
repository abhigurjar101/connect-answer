"""The organization's own settings for the eligibility provider's payers, and the payers it
adds (the old Insurance Payer tab). Looking needs `coverage.eligibility.see`; adding and
changing need `coverage.eligibility.settings.change`."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from connect.modules.coverage.api.permissions import ELIGIBILITY_SEE, ELIGIBILITY_SETTINGS
from connect.modules.coverage.application.eligibility_payers import EligibilityPayerSettings
from connect.modules.coverage.domain.eligibility_payers import EligibilityPayerSetting
from connect.modules.coverage.infrastructure.eligibility_payers_repository import (
    SqlEligibilityPayerStore,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(
    prefix="/tenants/{tenant_id}/coverage/eligibility/payer-settings", tags=["eligibility"]
)


class _Settings:
    def __init__(self, tenant_id: UUID, user_id: UUID, service: EligibilityPayerSettings) -> None:
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.service = service


async def get_payer_settings(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[_Settings]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use eligibility")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield _Settings(
                tenant_id,
                principal.user_id,
                EligibilityPayerSettings(SqlEligibilityPayerStore(session)),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


PayerSettings = Annotated[_Settings, Depends(get_payer_settings)]


class EligibilityPayerSettingBody(BaseModel):
    name: str = Field(default="", max_length=200)
    """The payer's description; needed for a payer the organization adds."""
    payer_type: str = Field(default="", max_length=40)
    """A code of coverage's `payer_type` list."""
    patient_search: str = Field(default="", max_length=40)
    """A code of coverage's `eligibility_patient_search` list."""
    provider_search: str = Field(default="", max_length=40)
    """A code of coverage's `eligibility_provider_search` list."""
    active: bool = True

    def setting(self, payer_id: str) -> EligibilityPayerSetting:
        return EligibilityPayerSetting(
            payer_id=payer_id,
            updated_at=utcnow(),
            name=self.name,
            payer_type=self.payer_type,
            patient_search=self.patient_search,
            provider_search=self.provider_search,
            active=self.active,
        )


class NewEligibilityPayerBody(EligibilityPayerSettingBody):
    payer_id: str = Field(min_length=1, max_length=80)


class EligibilityPayerSettingModel(BaseModel):
    payer_id: str
    name: str
    payer_type: str
    patient_search: str
    provider_search: str
    own: bool
    """Added by the organization: not (or not yet) in the provider's catalogue."""
    active: bool
    updated_at: datetime

    @classmethod
    def of(cls, setting: EligibilityPayerSetting) -> EligibilityPayerSettingModel:
        return cls(
            payer_id=setting.payer_id,
            name=setting.name,
            payer_type=setting.payer_type,
            patient_search=setting.patient_search,
            provider_search=setting.provider_search,
            own=setting.own,
            active=setting.active,
            updated_at=setting.updated_at,
        )


class EligibilityPayerSettingsResponse(BaseModel):
    settings: list[EligibilityPayerSettingModel]


@router.get("", **ELIGIBILITY_SEE)
async def list_eligibility_payer_settings(
    payers: PayerSettings,
) -> EligibilityPayerSettingsResponse:
    """Every payer the organization set something for, and every payer it added (first)."""
    found = await payers.service.settings(payers.tenant_id)
    return EligibilityPayerSettingsResponse(
        settings=[EligibilityPayerSettingModel.of(s) for s in found]
    )


@router.post("", **ELIGIBILITY_SETTINGS)
async def add_eligibility_payer(
    body: NewEligibilityPayerBody, payers: PayerSettings
) -> EligibilityPayerSettingModel:
    added = await payers.service.add(payers.tenant_id, payers.user_id, body.setting(body.payer_id))
    return EligibilityPayerSettingModel.of(added)


@router.put("/{payer_id}", **ELIGIBILITY_SETTINGS)
async def save_eligibility_payer_setting(
    payer_id: Annotated[str, Path(min_length=1, max_length=80)],
    body: EligibilityPayerSettingBody,
    payers: PayerSettings,
) -> EligibilityPayerSettingModel:
    saved = await payers.service.save(payers.tenant_id, payers.user_id, body.setting(payer_id))
    return EligibilityPayerSettingModel.of(saved)
