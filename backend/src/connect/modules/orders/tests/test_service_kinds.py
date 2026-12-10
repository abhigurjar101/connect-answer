"""An order type is for equipment or for a service, and says so (feature audit 2026-12-07,
wave 3 verification)."""

from __future__ import annotations

import pytest

from connect.modules.orders.domain.order_types import (
    SERVICE_KIND_LABEL,
    TypeProfile,
    clean_profile,
)
from connect.platform.common.errors import ValidationError


def test_a_type_is_for_equipment_or_a_service_or_not_set() -> None:
    assert clean_profile(TypeProfile(service_kind="service")).service_kind == "service"
    assert clean_profile(TypeProfile(service_kind="equipment")).service_kind == "equipment"
    assert clean_profile(TypeProfile()).service_kind == ""
    assert SERVICE_KIND_LABEL["service"] == "Service or procedure"
    assert SERVICE_KIND_LABEL["equipment"] == "Physical equipment"
    with pytest.raises(ValidationError):
        clean_profile(TypeProfile(service_kind="rental"))  # type: ignore[arg-type]
