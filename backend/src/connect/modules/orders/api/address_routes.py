"""Address checks over HTTP, for any screen of the client workspace: city and state from a
ZIP code, and checking an address. Nothing is kept and no record is changed: the answer is
a suggestion a person accepts or not. Needs `contacts.see` (anyone working with people's
addresses); the organization in the path must be the signed-in person's.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.integrations.ports import AddressCheckResult, PostalAddress
from connect.modules.orders.api.dependencies import OrdersRuntime, get_orders_runtime
from connect.modules.orders.application.addresses import AddressChecks
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.security.catalog import CONTACTS_SEE, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/addresses", tags=["addresses"])

CHECK = needs(CONTACTS_SEE, Level.READ)


def get_address_checks(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    runtime: Annotated[OrdersRuntime, Depends(get_orders_runtime)],
) -> AddressChecks:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to check addresses")
    require_tenant_access(principal, tenant_id)
    if runtime.addresses is None:
        raise ServiceUnavailableError("address checks are not configured")
    return runtime.addresses


Checks = Annotated[AddressChecks, Depends(get_address_checks)]


class AddressPostalModel(BaseModel):
    line1: str = Field(min_length=1, max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=80)
    state: str = Field(default="", max_length=40)
    postal_code: str = Field(default="", max_length=20)

    def postal(self) -> PostalAddress:
        return PostalAddress(
            line1=self.line1,
            line2=self.line2,
            city=self.city,
            state=self.state,
            postal_code=self.postal_code,
        )


class AddressCityStateResponse(BaseModel):
    found: bool
    postal_code: str
    city: str
    state: str


class AddressCheckResponse(BaseModel):
    verdict: Literal["confirmed", "corrected", "ambiguous", "not_found"]
    """`ambiguous`: the building is known but more is needed (the apartment or suite)."""
    suggestion: AddressPostalModel | None
    changed: list[str]
    """The fields the suggestion changes."""
    notes: list[str]
    deliverable: bool | None = None
    """Whether mail is delivered there. None: not said."""
    simulated: bool = False
    """True when no postal service answered (the stand-in on a developer's machine)."""

    @classmethod
    def of(cls, result: AddressCheckResult) -> AddressCheckResponse:
        found = result.suggestion
        return cls(
            verdict=result.verdict,
            suggestion=(
                AddressPostalModel(
                    line1=found.line1,
                    line2=found.line2,
                    city=found.city,
                    state=found.state,
                    postal_code=found.postal_code,
                )
                if found is not None and found.line1
                else None
            ),
            changed=list(result.changed),
            notes=list(result.notes),
            deliverable=result.deliverable,
            simulated=result.simulated,
        )


class AddressStatusResponse(BaseModel):
    connected: bool


@router.get("/status", **CHECK)
async def address_check_status(checks: Checks) -> AddressStatusResponse:
    """Whether an address check is connected here."""
    return AddressStatusResponse(connected=checks.connected)


@router.get("/city-state", **CHECK)
async def address_city_state(
    checks: Checks, postal_code: Annotated[str, Query(min_length=5, max_length=10)]
) -> AddressCityStateResponse:
    """The city and state of a ZIP code; `found` is false when it is not known."""
    found = await checks.city_state(postal_code)
    if found is None:
        return AddressCityStateResponse(found=False, postal_code=postal_code, city="", state="")
    return AddressCityStateResponse(
        found=True, postal_code=found.postal_code, city=found.city, state=found.state
    )


@router.post("/check", **CHECK)
async def address_check(body: AddressPostalModel, checks: Checks) -> AddressCheckResponse:
    """Whether the address exists and how the postal service writes it. The record is not
    changed: a person takes the suggestion or keeps what they typed."""
    return AddressCheckResponse.of(await checks.check(body.postal()))
